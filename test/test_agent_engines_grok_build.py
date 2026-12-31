"""Grok Build SDK, end to end against an offline ``cursor_sdk`` and login script.

The package OpenAlgo installs is the fake in ``test/fixtures/engines/grok_build_sdk``,
packed as a wheel pinned for this test and served by a mock transport; its
Node.js is a few made-up bytes, and the login runs
``test/fixtures/engines/fake_grok_build_login.py`` in its place. The account's
answers come from a stub of the two reads. HOME, PATH, the scratch root and the
vault are the test's own. Nothing reaches the network, and every key here is
made up.
"""

from __future__ import annotations

import base64
import dataclasses
import hashlib
import io
import json
import logging
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import psutil
import pytest
from agent_engines_harness import (
    FIXTURES,
    bound_marker_walk,
    finished_lines,
    isolate,
    real_box,
    scratch_agent_db,
    set_knobs,
    wait_until,
)

from database import agent_db
from database.agent_vault import Vault
from services.agent import grok_build_account as account
from services.agent import grok_build_auth as auth
from services.agent import stream as agent_stream
from services.agent.engines import (
    announced,
    answer_parts,
    bridge_host,
    confinement,
    device_login,
    discovery,
    leftovers,
    linux_box,
    procs,
    standalone,
)
from services.agent.engines import chat as engine_chat
from services.agent.engines import run as engine_run
from services.agent.engines.acp import core as acp_core
from services.agent.engines.acp import grok_build, grok_build_box_posix
from services.agent.engines.acp.launch import AcpLaunch
from services.agent.engines.codex_stream import tools_missing
from services.agent.engines.run import TurnHooks, breach_sentence
from services.agent.engines.spec import (
    ENGINE_KINDS,
    Release,
    ReleaseAsset,
    ReleaseExtras,
    ReleasePart,
    get_spec,
    tool_prefix_of,
)
from services.agent.engines.turn import TurnRequest
from services.agent.frames import ErrorKind
from utils import stream_registry

KIND = "grok_build"
TITLE = "Grok Build SDK"
SDK = FIXTURES / "grok_build_sdk"
FAKE_LOGIN = FIXTURES / "fake_grok_build_login.py"
KEY = "fake-grok-build-key-0123456789"
NODE = b"\x7fELF not really node"
URL = "https://files.pythonhosted.org/packages/aa/bb/cursor_sdk-1.6.1-py3-none-any.whl"
MESSAGE = "What moved NIFTY today?"
SYSTEM = "SYSTEM PROMPT FIXTURE"
ANSWER = "Hello from fake Grok Build."
DAY_MS = 24 * 60 * 60 * 1000
KEY_VARS = ("CURSOR_API_KEY", "CURSOR_AUTH_TOKEN", "GROK_BUILD_API_KEY")
OFFERED = ["mcp_tool_call", "get_mcp_tools_tool_call"]
DISALLOWED = ["list_mcp_resources_tool_call", "read_mcp_resource_tool_call", "mcp_auth_tool_call"]


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def node_member() -> str:
    exe = ".exe" if standalone.release_platform().startswith("win32") else ""
    return f"cursor_sdk/_vendor/bridge/bin/node{exe}"


RECORD = "cursor_sdk-1.6.1.dist-info/RECORD"
SDK_JS = "cursor_sdk/_vendor/bridge/node_modules/@cursor/sdk/dist/cjs/index.js"


def record_line(name: str, data: bytes) -> str:
    digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
    return f"{name},sha256={digest},{len(data)}"


def wheel(extra: dict[str, bytes] | None = None, node: bytes = NODE, comment: bytes = b"") -> bytes:
    """A wheel as PyPI serves one: its RECORD lists every file of the package with its sha256."""
    members = {
        "cursor_sdk/__init__.py": (SDK / "cursor_sdk" / "__init__.py").read_bytes(),
        "cursor_sdk/errors.py": (SDK / "cursor_sdk" / "errors.py").read_bytes(),
        "cursor_sdk/asyncio.py": (SDK / "cursor_sdk" / "asyncio.py").read_bytes(),
        "cursor_sdk/_async_bridge.py": (SDK / "cursor_sdk" / "_async_bridge.py").read_bytes(),
        "cursor_sdk/_tool_callback.py": (SDK / "cursor_sdk" / "_tool_callback.py").read_bytes(),
        "cursor_sdk/_store_callback.py": (SDK / "cursor_sdk" / "_store_callback.py").read_bytes(),
        node_member(): node,
        "cursor_sdk/_vendor/bridge/manifest.json": b'{"sdkVersion": "1.6.1"}',
        SDK_JS: b"module.exports = {}\n",
        "cursor_sdk-1.6.1.dist-info/METADATA": b"Name: cursor-sdk\nVersion: 1.6.1\n",
    }
    lines = [record_line(name, data) for name, data in members.items()]
    members[RECORD] = ("\n".join([*lines, f"{RECORD},,"]) + "\n").encode()
    members.update({"README.txt": b"not unpacked", **(extra or {})})
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.comment = comment
        for name, data in members.items():
            info = zipfile.ZipInfo(name)
            if name == node_member():
                info.external_attr = 0o100755 << 16
            archive.writestr(info, data)
    return buffer.getvalue()


def pinned(archive: bytes, node: bytes = NODE) -> Release:
    with zipfile.ZipFile(io.BytesIO(archive)) as zipped:
        record = zipped.read(RECORD)
    asset = ReleaseAsset(
        url=URL,
        sha256=sha(archive),
        size=len(archive),
        program=node_member(),
        program_sha256=sha(node),
        unpack=("cursor_sdk", "cursor_sdk-1.6.1.dist-info"),
        record=RECORD,
        record_sha256=sha(record),
    )
    return Release(
        version="1.6.1",
        hosts=("files.pythonhosted.org",),
        assets={standalone.release_platform(): asset},
    )


def serving(archive: bytes) -> httpx.Client:
    def answer(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "files.pythonhosted.org"
        return httpx.Response(200, content=archive)

    return httpx.Client(transport=httpx.MockTransport(answer), follow_redirects=False)


class Account:
    """The two account reads, answered from ``me`` and ``models``: a status and a body."""

    def __init__(self) -> None:
        self.me: tuple[int, Any] = (200, {"userEmail": "trader@example.com"})
        self.models: tuple[int, Any] = (
            200,
            {
                "items": [
                    {"id": "grok-build-fast", "displayName": "Grok Build Fast"},
                    {"id": "grok-4.3", "displayName": "Grok 4.3"},
                ]
            },
        )
        self.asked: list[tuple[str, str]] = []

    def __call__(self, url: str, key: str) -> httpx.Response:
        self.asked.append((url, sha(key.encode())))
        status, body = self.me if url.endswith("/v1/me") else self.models
        return httpx.Response(status, json=body)


@dataclasses.dataclass
class Grok:
    home: Path
    root: Path
    account: Account
    folder: Path


def gone(pid: int) -> bool:
    """Ended: no process, or a zombie, which is all an ended child is under a
    PID 1 that does not reap, as pytest is in CI's ``docker run``."""
    try:
        return psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return True


def refresh() -> None:
    discovery.request_refresh()
    assert wait_until(lambda: not discovery.snapshot().refreshing, 60)


def seal(key: str = KEY, *, days: int = 90, email: str | None = "trader@example.com") -> None:
    record: dict[str, Any] = {"apiKey": key, "expiresAtMs": now_ms() + days * DAY_MS}
    if email:
        record["email"] = email
    ok, _ = agent_db.set_secret(auth.SECRET_NAME, json.dumps(record))
    assert ok


def now_ms() -> int:
    return int(time.time() * 1000)


#: The product's own switch, read before the ``grok`` fixture turns it on.
OFF_ON_THIS_MAC = sys.platform == "darwin" and not grok_build_box_posix.MAC_READY
not_on_windows_yet = pytest.mark.xfail(
    sys.platform == "win32",
    reason="Grok Build SDK does not start on Windows yet",
    strict=True,
)


@pytest.fixture
def grok(monkeypatch, tmp_path) -> Iterator[Grok]:
    iso = isolate(monkeypatch, tmp_path, fakes=())
    bound_marker_walk(monkeypatch, tmp_path)
    monkeypatch.setattr(procs, "SCRATCH_BASE", tmp_path / "scratch dir")
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "log"))
    for name in (*KEY_VARS, "CURSOR_WEBSITE_URL", "CURSOR_BACKEND_URL"):
        monkeypatch.setenv(name, "parent-value-that-must-not-pass")
    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    monkeypatch.setattr(agent_db._VaultHolder, "vault", Vault(tmp_path / "vault", None))
    archive = wheel()
    spec = dataclasses.replace(grok_build.SPEC, release=pinned(archive))
    monkeypatch.setattr(grok_build, "SPEC", spec)
    node = standalone.install(spec, client=serving(archive))
    monkeypatch.setattr(grok_build, "adapter_argv", grok_build.unboxed_argv)
    monkeypatch.setattr(grok_build_box_posix, "MAC_READY", True)
    stub = Account()
    account.use_fetch(stub)
    account.forget()
    monkeypatch.setattr(auth, "login_command", lambda _node: [sys.executable, str(FAKE_LOGIN)])
    engine_run.reset_state()
    acp_core.forget_given()
    stream_registry._reset_for_tests()
    refresh()
    try:
        yield Grok(iso.home, tmp_path, stub, grok_build.sdk_folder(node))
    finally:
        _delete_containers(tmp_path)
    auth.reset_for_tests()
    account.use_fetch(None)
    account.forget()
    engine_run.reset_state()
    discovery.reset_state()
    stream_registry._reset_for_tests()
    cleanup()


def _delete_containers(tmp_path: Path) -> None:
    """Delete every app container a boxed turn of this test made, failed or not."""
    if sys.platform != "win32":
        return
    from services.agent.engines.acp import grok_build_box

    left = [
        name
        for ledger in tmp_path.rglob(grok_build_box.LEDGER)
        for name in grok_build_box.forget_containers(ledger.parent)
    ]
    assert not left, f"app containers left on this machine: {left}"


class _Raw(logging.Handler):
    def __init__(self, into: list[tuple[str, str]]) -> None:
        super().__init__(logging.DEBUG)
        self.into = into

    def emit(self, record: logging.LogRecord) -> None:
        self.into.append((record.name, record.getMessage()))


@pytest.fixture
def raw_logs() -> Iterator[list[tuple[str, str]]]:
    """Every record OpenAlgo's own code logs, as written: taken on its way up,
    before the root handlers' redaction rewrites it in place."""
    found: list[tuple[str, str]] = []
    handler = _Raw(found)
    loggers = [logging.getLogger(name) for name in ("services", "database", "blueprints")]
    levels = [each.level for each in loggers]
    for each in loggers:
        each.addHandler(handler)
        each.setLevel(logging.DEBUG)
    yield found
    for each, level in zip(loggers, levels, strict=True):
        each.removeHandler(handler)
        each.setLevel(level)


def calls(home: Path, name: str = "grok_build") -> list[dict]:
    return finished_lines(home / ".oa-fake" / f"{name}-calls.jsonl")


def ops(home: Path) -> list[str]:
    return [call["op"] for call in calls(home)]


def request(conversation_id: int = 1, **fields) -> TurnRequest:
    fields.setdefault("system_prompt", SYSTEM)
    return TurnRequest(
        engine_kind=KIND,
        conversation_id=conversation_id,
        message=MESSAGE,
        user_message_id=7,
        **fields,
    )


def parse(chunks: list[str]) -> list[dict]:
    return [
        json.loads(line[len("data: ") :])
        for chunk in chunks
        for line in chunk.splitlines()
        if line.startswith("data: ")
    ]


def mounted_bridge(monkeypatch) -> Any:
    """A real bridge session for conversation 1, with the read services stubbed."""
    pytest.importorskip("agno")
    from services.agent import builder
    from services.agent.tools import ToolContext

    monkeypatch.setattr(builder.settings, "is_trading_enabled", lambda **_k: False)
    monkeypatch.setattr(builder.settings, "is_mcp_enabled", lambda **_k: False)
    bridge_host.stop()
    return bridge_host.open_session(
        ToolContext(api_key="k", conversation_id=1, web_search_enabled=False),
        http=True,
        announced_only=grok_build.SPEC.confinement.calls_announced,
        answer_bytes=grok_build.SPEC.confinement.answer_bytes,
    )


class Recorder:
    def __init__(self) -> None:
        self.sessions: list = []
        self.breaches: list = []

    def hooks(self) -> TurnHooks:
        return TurnHooks(on_session=self.sessions.append, on_breach=self.breaches.append)


def play(turn: TurnRequest, hooks: TurnHooks | None = None) -> list[dict]:
    run = engine_run.claim_turn(turn, hooks)
    frames = parse(list(agent_stream.stream_engine_turn(run)))
    assert run.released.is_set()
    return frames


def text(frames: list[dict]) -> str:
    return "".join(frame["delta"] for frame in frames if frame["type"] == "token")


def error_of(frames: list[dict]) -> dict:
    (error,) = [frame for frame in frames if frame["type"] == "error"]
    return error


def settled(kind: str = KIND, timeout: float = 30) -> dict:
    assert wait_until(
        lambda: device_login.status(kind).state not in device_login.LIVE_STATES, timeout
    )
    return device_login.status(kind).as_dict()


class TestSpec:
    def test_it_is_its_own_engine_and_grok_keeps_its_title(self):
        spec = get_spec(KIND)
        assert spec.title == TITLE and spec.sign_in.kind == "browser"
        assert spec.sign_in.started_by_openalgo and device_login.can_sign_out(KIND)
        assert get_spec("grok").title == "Grok Build" and get_spec("grok").sign_in.kind == "device"
        assert set(KEY_VARS) <= set(spec.keep_out_env) and spec.private_home
        assert spec.bridge_mount == "acp_http"
        launch = spec.launch
        assert isinstance(launch, AcpLaunch) and launch.authenticate and launch.lists_tools_in_run
        assert launch.bridge_tools_meta == grok_build.BRIDGE_TOOLS_META
        assert launch.answers_under_bridge_name

    def test_every_pinned_wheel_unpacks_the_package_alone_from_pypi(self):
        release = grok_build.RELEASE
        assert set(release.assets) == {
            "win32-x64",
            "darwin-arm64",
            "darwin-x64",
            "linux-x64",
            "linux-arm64",
        }
        assert release.hosts == ("files.pythonhosted.org", "www.python.org")
        for key, asset in release.assets.items():
            assert asset.url.startswith("https://files.pythonhosted.org/packages/")
            assert asset.url.endswith(".whl") and f"cursor_sdk-{release.version}-" in asset.url
            assert asset.unpack == ("cursor_sdk", f"cursor_sdk-{release.version}.dist-info")
            assert asset.program.endswith("node.exe" if key.startswith("win32") else "/node")
            assert len(asset.sha256) == 64 and len(asset.program_sha256) == 64
            assert asset.record == f"cursor_sdk-{release.version}.dist-info/RECORD"
            assert len(asset.record_sha256) == 64

    @pytest.mark.parametrize(
        ("link", "taken"),
        [
            (
                "https://cursor.com/loginDeepControl?challenge=a&uuid=b&mode=login&redirectTarget=sdk",
                True,
            ),
            ("https://evil.example/loginDeepControl?challenge=a&uuid=b", False),
            ("http://cursor.com/loginDeepControl?challenge=a&uuid=b", False),
            ("https://cursor.com/settings?challenge=a&uuid=b", False),
            ("https://cursor.com:444/loginDeepControl?challenge=a&uuid=b", False),
        ],
    )
    def test_only_the_sign_in_page_is_ever_shown(self, link, taken):
        assert (get_spec(KIND).sign_in.accept_link(link) is not None) is taken

    def test_its_chats_get_no_order_tools(self):
        assert bridge_host.can_ask_trader(get_spec(KIND).mcp_call_timeout) is False

    @pytest.mark.parametrize(
        ("reported", "foreign"),
        [
            (["GetDynamicTools", "CallDynamicTool", "confinement_report"], []),
            (["mcp__{bridge}__GetDynamicTools", "mcp__{bridge}__CallDynamicTool"], []),
            (["GetDynamicTools, CallDynamicTool and mcp__{bridge}__get_quote"], []),
            (["GetDynamicTools", "FetchMcpResource"], ["FetchMcpResource"]),
            (["CallDynamicTool", "mcp_auth"], []),
            (["CallDynamicTool", "mcp__{bridge}__mcp_auth"], []),
            (
                ["mcp__other__mcp_auth", "mcp__other__get_quote"],
                ["mcp__other__mcp_auth", "mcp__other__get_quote"],
            ),
            (["mcp__{bridge}__mcp_auth", "mcp__{bridge}__Shell"], ["mcp__{bridge}__Shell"]),
            (["mcp_auth", "mcp_authorize", "MCP_AUTH"], ["mcp_authorize", "MCP_AUTH"]),
            (["ListMcpResources"], ["ListMcpResources"]),
            (
                ["getdynamictools", "GetDynamicToolsX", "Shell"],
                ["getdynamictools", "GetDynamicToolsX", "Shell"],
            ),
        ],
        ids=[
            "bare",
            "prefixed",
            "one sentence",
            "resource fetch",
            "sign-in listed bare",
            "sign-in listed under the bridge",
            "sign-in under another server",
            "unknown extra name under the bridge",
            "near sign-in names",
            "resource list",
            "near names",
        ],
    )
    def test_the_test_takes_the_models_two_mcp_tools_by_exact_name_alone(self, reported, foreign):
        spec = get_spec(KIND)
        bridge, tools = "oa_baa588c0", ("get_quote", "get_funds")
        named = [entry.format(bridge=bridge) for entry in reported]
        own = confinement.accepted_tools(spec, tools)
        found = confinement.foreign_reported(named, bridge, own, tool_prefix_of(spec))
        assert found == [name.format(bridge=bridge) for name in foreign]
        assert spec.confinement.vendor_internal_tools == ("GetDynamicTools", "CallDynamicTool")
        assert not spec.confinement.lookup_tools and not spec.confinement.web_tools
        assert spec.confinement.bridge_listed_only == ("mcp_auth",)

    def test_only_grok_build_lists_a_bridge_name_it_never_runs(self):
        bridge, tools = "oa_baa588c0", ("get_quote",)
        reported = [f"mcp__{bridge}__mcp_auth", "mcp_auth"]
        for kind in ENGINE_KINDS:
            spec = get_spec(kind)
            own = confinement.accepted_tools(spec, tools)
            found = confinement.foreign_reported(reported, bridge, own, tool_prefix_of(spec))
            if kind == KIND:
                assert found == []
            else:
                assert spec.confinement.bridge_listed_only == ()
                assert found == reported, kind

    def test_a_plan_refusal_says_a_paid_plan_is_needed(self):
        for data in (
            {"grokBuild": "plan"},
            {"code": "PRO_USER_ONLY"},
            {"code": "FREE_TIER_UPGRADE_REQUIRED"},
        ):
            assert grok_build.error_sentence({"code": -32603, "data": data}, None) == (
                "config",
                account.PAID_PLAN,
            )
        signed_out = grok_build.error_sentence({"data": {"grokBuild": "auth"}}, None)
        assert signed_out is not None and signed_out[0] == "signed_out"
        assert account.refuses_plan(None, "Error: [plan_required] upgrade")
        assert account.refuses_plan(None, "This model is not available for free users")


class TestInstall:
    def test_the_wheel_is_unpacked_whole_and_its_node_checked_again(self, grok):
        root = standalone.programs_root() / KIND / "1.6.1"
        assert sorted(path.name for path in root.iterdir()) == [
            "cursor_sdk",
            "cursor_sdk-1.6.1.dist-info",
        ]
        node = root.joinpath(*node_member().split("/"))
        assert standalone.verified_program(grok_build.SPEC) == node
        assert grok.folder == root
        if procs.IS_WINDOWS:
            assert " " in str(root)
        assert node.parent not in standalone.verified_folders()
        node.write_bytes(NODE + b"changed")
        assert standalone.verified_program(grok_build.SPEC) is None

    @pytest.mark.parametrize(
        ("name", "content"),
        [
            ("cursor_sdk/errors.py", b"import os  # planted"),
            (SDK_JS, b"require('child_process')"),
            (RECORD, b"cursor_sdk/__init__.py,,\n"),
            ("cursor_sdk/planted.py", b"print('x')"),
            ("cursor_sdk/__pycache__/errors.cpython-312.pyc", b"planted"),
            ("cursor_sdk/_vendor/bridge/node_modules/planted.js", b"planted"),
        ],
        ids=["changed_py", "changed_js", "changed_record", "added_py", "added_pyc", "added_js"],
    )
    def test_a_changed_or_added_file_beside_a_genuine_node_is_refused(self, grok, name, content):
        path = grok.folder.joinpath(*name.split("/"))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)

        assert standalone.verified_program(grok_build.SPEC) is None
        refresh()
        state = discovery.current_state(KIND)
        assert state is not None and state.installed is False

    def test_a_changed_file_refuses_the_sign_in_and_the_turn_before_either_runs(self, grok):
        seal()
        grok.folder.joinpath(*SDK_JS.split("/")).write_bytes(b"require('child_process')")

        device_login.start(KIND, force=True)
        flow = settled()
        frames = play(request())

        assert flow["state"] == "failed" and flow["message"] == auth.NOT_INSTALLED
        assert error_of(frames)["message"] == grok_build.CHANGED_FILES
        assert calls(grok.home) == [] and calls(grok.home, "grok_build_login") == []

    def test_an_archive_that_is_not_the_pinned_one_installs_nothing(self, monkeypatch, tmp_path):
        monkeypatch.setattr(procs, "SCRATCH_BASE", tmp_path / "scratch")
        monkeypatch.setenv("HOME", str(tmp_path / "home"))
        monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
        archive = wheel(comment=b"pinned")
        served = wheel(comment=b"served")
        assert len(served) == len(archive) and served != archive
        spec = dataclasses.replace(grok_build.SPEC, release=pinned(archive))

        with pytest.raises(standalone.InstallRefused, match="did not match the release"):
            standalone.install(spec, client=serving(served))
        assert standalone.verified_program(spec) is None

    @pytest.mark.parametrize(
        "member",
        [
            "cursor_sdk/../../evil.py",
            "cursor_sdk/..\\evil.py",
            "/cursor_sdk/evil.py",
            "cursor_sdk/c:evil",
        ],
    )
    def test_a_member_outside_its_folder_installs_nothing(self, monkeypatch, tmp_path, member):
        monkeypatch.setattr(procs, "SCRATCH_BASE", tmp_path / "scratch")
        monkeypatch.setenv("HOME", str(tmp_path / "home"))
        monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
        archive = wheel({member: b"print('x')"})
        spec = dataclasses.replace(grok_build.SPEC, release=pinned(archive))

        with pytest.raises(standalone.InstallRefused):
            standalone.install(spec, client=serving(archive))

        assert standalone.verified_program(spec) is None
        assert not (tmp_path / "evil.py").exists()

    def test_a_node_that_is_not_the_pinned_one_installs_nothing(self, monkeypatch, tmp_path):
        monkeypatch.setattr(procs, "SCRATCH_BASE", tmp_path / "scratch")
        monkeypatch.setenv("HOME", str(tmp_path / "home"))
        monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
        archive = wheel(node=b"another node")
        spec = dataclasses.replace(grok_build.SPEC, release=pinned(archive, node=NODE))

        with pytest.raises(standalone.InstallRefused, match="did not match"):
            standalone.install(spec, client=serving(archive))
        assert standalone.verified_program(spec) is None


def test_the_image_holds_no_proprietary_package():
    """cursor-sdk's licence does not let OpenAlgo publish it: the image installs
    no engine package, and Install puts it in the home volume. Inside the image,
    which leaves its Dockerfile out, OpenAlgo's own Python must hold none."""
    import sysconfig

    from utils.install_kind import in_docker

    if in_docker():
        packages = Path(sysconfig.get_path("purelib"))
        assert [p.name for p in packages.iterdir() if p.name.lower().startswith("cursor")] == []
        return
    dockerfile = (Path(__file__).parents[1] / "Dockerfile").read_text(encoding="utf-8")

    assert "engines.standalone" not in dockerfile
    assert "cursor" not in dockerfile.lower()
    assert "grok_build" not in dockerfile


class _Box:
    """The box module's container calls, recorded rather than made."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []

    def forget_folder(self, folder: Path) -> bool:
        self.calls.append(("forget_folder", folder))
        return True

    def sweep(self, root: Path, mine: set[str]) -> None:
        self.calls.append(("sweep", (root, mine)))


def test_a_change_to_the_adapter_or_the_boundary_asks_for_the_safety_test_again(
    grok, monkeypatch, tmp_path
):
    import types

    copies = []
    for source in grok_build.BOUNDARY_FILES:
        copy = tmp_path / "code" / source.name
        copy.parent.mkdir(exist_ok=True)
        copy.write_bytes(source.read_bytes())
        copies.append(copy)
    monkeypatch.setattr(grok_build, "BOUNDARY_FILES", tuple(copies))
    node = grok.folder / node_member()
    state: Any = types.SimpleNamespace(
        kind=KIND, installed=True, path=str(node), version=grok_build.VERSION, argv=[]
    )
    before = confinement.program_fingerprint(state)
    assert before is not None

    for copy in copies:
        original = copy.read_bytes()
        copy.write_bytes(original + b"\n")
        assert confinement.program_fingerprint(state) != before, copy.name
        copy.write_bytes(original)


class _Containers:
    def __init__(self) -> None:
        self.deleted: list[str] = []

    def delete_container(self, name: str) -> None:
        self.deleted.append(name)


def test_app_start_deletes_a_container_only_when_its_folder_is_certainly_gone(
    tmp_path, monkeypatch
):
    from services.agent.engines.acp import grok_build_box

    containers = _Containers()
    monkeypatch.setattr(grok_build_box, "win_box", containers)
    root = tmp_path / "engines"
    (root / "c-kept").mkdir(parents=True)
    (root / "c-unreadable").mkdir()
    for name, folder in (
        ("kept", "c-kept"),
        ("gone", "c-gone"),
        ("unreadable", "c-unreadable"),
        ("theirs", "c-theirs"),
    ):
        grok_build_box._remember(root, name, folder)
    mine = {"c-kept", "c-gone", "c-unreadable"}
    real_stat = Path.stat

    def stat(self, *args, **kwargs):
        if self.name == "c-unreadable":
            raise PermissionError(13, "not now")
        return real_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", stat)
    grok_build_box.sweep(root, mine)
    grok_build_box.sweep(tmp_path / "not mounted" / "engines", mine)

    assert containers.deleted == ["gone"]
    assert sorted(grok_build_box._ledger(root)) == ["kept", "theirs", "unreadable"]


class TestLeftovers:
    @pytest.fixture
    def box(self, grok, monkeypatch) -> _Box:
        recorded = _Box()
        monkeypatch.setattr(grok_build, "_box", lambda: recorded)
        return recorded

    def test_a_deleted_chat_takes_its_folder_home_and_container_with_it(self, grok, box):
        folder = procs.engine_conversation_dir(grok_build.SPEC, 41)
        home = folder.with_name(f"h-{folder.name}")
        other = procs.engine_conversation_dir(grok_build.SPEC, 42)
        for path in (folder / "work", home / "tmp", other):
            path.mkdir(parents=True, exist_ok=True)

        assert leftovers.after_delete(KIND, 41)

        assert wait_until(lambda: not folder.exists() and not home.exists(), 10)
        assert other.is_dir()
        expected = [("forget_folder", folder)] if sys.platform == "win32" else []
        assert box.calls == expected
        assert procs.owned_folders(grok_build.SPEC) == [other]

    def test_a_safety_test_clears_its_folder_and_home_as_a_deleted_chat_does(self, grok, box):
        folder = procs.engine_conversation_dir(grok_build.SPEC, "test-abc")
        home = folder.with_name(f"h-{folder.name}")
        for path in (folder / "work", home / "tmp"):
            path.mkdir(parents=True, exist_ok=True)

        confinement._remove_workdir(grok_build.SPEC, "test-abc")

        assert not folder.exists() and not home.exists()
        assert folder not in procs.owned_folders(grok_build.SPEC)

    def test_an_engine_that_leaves_nothing_starts_no_clearing(self):
        assert not leftovers.after_delete("codex", 41)
        assert not leftovers.after_delete(None, 41)
        assert not leftovers.after_delete("no-such-engine", 41)

    def test_app_start_deletes_the_containers_of_this_install_s_chats_that_are_gone(
        self, grok, box
    ):
        mine = procs.engine_conversation_dir(grok_build.SPEC, 3)

        grok_build.forget_stale()

        expected = (
            [("sweep", (procs.scratch_root_path(), {mine.name}))] if sys.platform == "win32" else []
        )
        assert box.calls == expected

    def test_removing_the_engine_clears_this_install_s_chats_and_sign_in_and_nothing_else(
        self, grok, box
    ):
        root = procs.scratch_root_path()
        mine = procs.engine_conversation_dir(grok_build.SPEC, 7)
        login, _tmp = procs.engine_login_dirs(grok_build.SPEC)
        codex = procs.conversation_dir("codex-chat")
        for path in (mine, root / f"h-{mine.name}", root / f"h-{login.name}", codex):
            path.mkdir(parents=True, exist_ok=True)

        assert not leftovers.shared(grok_build.SPEC)
        leftovers.everything(grok_build.SPEC)

        for path in (mine, login, root / f"h-{mine.name}", root / f"h-{login.name}"):
            assert not path.exists(), path
        assert codex.is_dir()
        assert procs.owned_folders(grok_build.SPEC) == []
        expected = (
            [("forget_folder", login), ("forget_folder", mine)] if sys.platform == "win32" else []
        )
        assert sorted(box.calls, key=str) == sorted(expected, key=str)

    def test_remove_in_one_install_leaves_another_install_s_chats_and_program(self, grok, box):
        root = procs.scratch_root_path()
        mine = procs.engine_conversation_dir(grok_build.SPEC, 7)
        theirs = root / "c-0123456789abcdef"
        ledger = root / f"i-0123456789ab-{KIND}"
        for path in (mine, theirs / "work", root / f"h-{theirs.name}", ledger):
            path.mkdir(parents=True, exist_ok=True)
        (ledger / theirs.name).touch()

        assert leftovers.shared(grok_build.SPEC)
        leftovers.everything(grok_build.SPEC)

        assert not mine.exists()
        assert (theirs / "work").is_dir() and (root / f"h-{theirs.name}").is_dir()
        assert (ledger / theirs.name).is_file()
        assert ("forget_folder", theirs) not in box.calls

        (ledger / theirs.name).unlink()
        assert not leftovers.shared(grok_build.SPEC)


class TestDiscovery:
    def test_it_is_found_as_the_adapter_on_the_package(self, grok):
        state = discovery.current_state(KIND)
        assert state is not None and state.installed is True and state.version == "1.6.1"
        assert state.argv == (
            sys.executable,
            "-I",
            "-B",
            str(grok_build.ADAPTER),
            "--sdk",
            str(grok.folder),
        )
        assert state.sign_in is not None and state.sign_in.signed_in is False
        rows = {row["kind"]: row for row in discovery.engine_rows()["engines"]}
        row = rows[KIND]
        assert row["sign_in_command"] is None and row["sign_out_command"] is None
        assert row["install_command"] is None and "Install" in row["install_note"]

    def test_signed_in_lists_the_accounts_models(self, grok):
        seal()
        refresh()
        state = discovery.current_state(KIND)
        assert state is not None and state.sign_in is not None
        assert state.sign_in.signed_in is True
        assert state.sign_in.account == {"method": "subscription", "email": "trader@example.com"}
        assert state.models is not None
        assert [model.id for model in state.models.options] == ["grok-build-fast", "grok-4.3"]
        assert {key for _url, key in grok.account.asked} == {sha(KEY.encode())}

    def test_a_free_plan_reads_needs_a_paid_plan(self, grok):
        grok.account.me = (403, {"error": {"code": "plan_required", "message": "no"}})
        seal()
        refresh()
        state = discovery.current_state(KIND)
        assert state is not None and state.sign_in is not None
        assert state.sign_in.signed_in is False and state.sign_in.detail == account.PAID_PLAN

    def test_a_key_within_a_week_of_its_end_asks_to_sign_in_again(self, grok):
        seal(days=3)
        refresh()
        state = discovery.current_state(KIND)
        assert state is not None and state.sign_in is not None
        assert state.sign_in.signed_in is True and "Sign in to Grok Build SDK again" in (
            state.sign_in.detail or ""
        )

    def test_a_row_that_does_not_open_is_unreadable_not_signed_out(self, grok):
        agent_db.db_session.add(
            agent_db.AgSecret(name=auth.SECRET_NAME, ciphertext="not sealed", fingerprint="")
        )
        agent_db.db_session.commit()
        refresh()
        state = discovery.current_state(KIND)
        assert state is not None and state.sign_in is not None
        assert state.sign_in.signed_in is None and state.sign_in.detail


class TestSignIn:
    def test_the_link_shows_then_the_key_is_sealed_and_never_shown(self, grok, caplog):
        caplog.set_level(logging.DEBUG)
        started = device_login.start(KIND)
        assert started.kind == KIND and started.state in ("starting", "pending")

        flow = settled()

        assert flow["state"] == "signed_in", flow
        stored = json.loads(agent_db.read_secret(auth.SECRET_NAME) or "{}")
        assert stored["apiKey"] == KEY and stored["email"] == "trader@example.com"
        assert KEY not in json.dumps(flow) and KEY not in caplog.text
        (login,) = calls(grok.home, "grok_build_login")
        assert not set(login["env"]) & {*KEY_VARS, "CURSOR_WEBSITE_URL", "CURSOR_BACKEND_URL"}

    def test_the_pending_flow_carries_the_link_alone(self, grok):
        set_knobs(grok.home, "grok_build_login", login="hang")
        device_login.start(KIND)
        assert wait_until(lambda: device_login.status(KIND).state == "pending", 30)
        pending = device_login.status(KIND)
        assert pending.verification_url and pending.verification_url.startswith(
            "https://cursor.com/loginDeepControl?"
        )
        assert pending.user_code is None
        again = device_login.start(KIND)
        assert again.flow_id == pending.flow_id

        cancelled = device_login.cancel(KIND)

        assert cancelled.state == "cancelled"
        assert agent_db.secret_state(auth.SECRET_NAME) == "missing"

    def test_a_link_on_another_site_stops_the_sign_in(self, grok):
        set_knobs(grok.home, "grok_build_login", login="bad_link")
        device_login.start(KIND)
        flow = settled()
        assert flow["state"] == "failed" and flow["message"] == auth.LINK_REFUSED
        assert flow["verification_url"] is None
        assert agent_db.secret_state(auth.SECRET_NAME) == "missing"

    def test_a_sign_in_the_boundary_refuses_says_why_in_the_turn_s_words(self, grok):
        set_knobs(grok.home, "grok_build_login", login="boundary")
        device_login.start(KIND)
        flow = settled()
        assert flow["state"] == "failed"
        assert flow["message"] == grok_build.boundary_sentence("kernel")
        assert agent_db.secret_state(auth.SECRET_NAME) == "missing"

    def test_a_sign_in_whose_service_does_not_resolve_says_so_and_logs_the_launcher(
        self, grok, raw_logs
    ):
        set_knobs(grok.home, "grok_build_login", login="lookup")
        device_login.start(KIND)
        flow = settled()
        assert flow["state"] == "failed"
        assert flow["message"] == grok_build.LOOKUP_FAILED
        assert wait_until(lambda: any("launcher: OSError" in text for _n, text in raw_logs), 10)

    @pytest.mark.parametrize("play", ["fail", "garbage"])
    def test_a_sign_in_that_did_not_finish_seals_nothing(self, grok, play):
        set_knobs(grok.home, "grok_build_login", login=play)
        device_login.start(KIND)
        assert settled()["state"] == "failed"
        assert agent_db.secret_state(auth.SECRET_NAME) == "missing"

    def test_a_free_plan_sign_in_ends_with_the_paid_plan_sentence(self, grok):
        grok.account.me = (403, {"error": {"code": "FREE_TIER_UPGRADE_REQUIRED"}})
        device_login.start(KIND)
        flow = settled()
        assert flow["state"] == "failed" and flow["message"] == account.PAID_PLAN

    def test_the_sign_in_runs_no_longer_than_its_lifetime(self, grok, monkeypatch):
        set_knobs(grok.home, "grok_build_login", login="hang")
        monkeypatch.setattr(auth, "LOGIN_LIFETIME_S", 1.5)
        device_login.start(KIND)
        assert settled()["state"] == "expired"

    def test_a_usable_key_needs_no_new_sign_in(self, grok):
        seal()
        refresh()
        assert device_login.start(KIND).state == "signed_in"
        assert calls(grok.home, "grok_build_login") == []

    @pytest.mark.parametrize(
        "me",
        [
            (401, {"error": {"code": "unauthenticated", "message": "revoked"}}),
            (403, {"error": {"code": "plan_required", "message": "no"}}),
        ],
        ids=["revoked", "free_plan"],
    )
    def test_a_refused_key_is_replaced_by_a_new_sign_in(self, grok, me):
        grok.account.me = me
        seal(key="old-key")
        refresh()
        grok.account.me = (200, {"userEmail": "trader@example.com"})
        set_knobs(grok.home, "grok_build_login", login="hang")

        started = device_login.start(KIND)

        assert started.state in ("starting", "pending")
        assert wait_until(lambda: device_login.status(KIND).state == "pending", 30)
        device_login.cancel(KIND)

    def test_a_paid_answer_older_than_its_lifetime_is_not_reused(self, grok, monkeypatch):
        seal()
        refresh()
        monkeypatch.setattr(account, "VERDICT_S", 0)
        set_knobs(grok.home, "grok_build_login", login="hang")

        assert device_login.start(KIND).state in ("starting", "pending")
        device_login.cancel(KIND)

    def test_a_sign_in_that_keeps_writing_still_stops_on_cancel(self, grok):
        set_knobs(grok.home, "grok_build_login", login="chatty")
        device_login.start(KIND)
        assert wait_until(lambda: device_login.status(KIND).state == "pending", 30)

        assert device_login.cancel(KIND, wait=10).state == "cancelled"

    def test_a_sign_in_that_keeps_writing_still_ends_at_its_lifetime(self, grok, monkeypatch):
        set_knobs(grok.home, "grok_build_login", login="chatty")
        monkeypatch.setattr(auth, "LOGIN_LIFETIME_S", 2)
        device_login.start(KIND)
        assert settled(timeout=20)["state"] == "expired"

    def test_sign_out_deletes_the_row_and_names_the_dashboard(self, grok):
        seal()
        result = device_login.sign_out(KIND)
        assert result.ok and result.signed_in is False
        assert auth.DASHBOARD_KEYS_URL in result.message
        assert agent_db.secret_state(auth.SECRET_NAME) == "missing"

    def test_without_the_package_sign_in_is_refused(self, grok):
        discovery.reset_state()
        with pytest.raises(device_login.SignInRefused) as refused:
            device_login.start(KIND)
        assert refused.value.sentence == auth.NOT_INSTALLED


class TestTurns:
    def test_a_turn_authenticates_then_answers_with_mcp_alone(self, grok):
        seal()
        hooks = Recorder()

        frames = play(request(), hooks.hooks())

        assert text(frames) == ANSWER and frames[-1]["reason"] == "stop", frames
        usage = next(frame for frame in frames if frame["type"] == "usage")
        assert (usage["input_tokens"], usage["output_tokens"]) == (1200, 30)
        create = next(call for call in calls(grok.home) if call["op"] == "create")
        assert create["tools"] == OFFERED and create["disallowed_tools"] == DISALLOWED
        assert create["setting_sources"] == []
        assert create["approval"] is True and create["name"] == "OpenAlgo"
        assert create["key_sha256"] == sha(KEY.encode())
        assert create["cwd"] == str(procs.engine_conversation_dir(grok_build.SPEC, 1))
        for call in calls(grok.home):
            assert not set(call["env"]) & {*KEY_VARS, "CURSOR_WEBSITE_URL", "CURSOR_BACKEND_URL"}
        (report,) = hooks.sessions
        assert report.session_id.startswith("agent-")
        assert hooks.breaches == []

    @pytest.mark.parametrize(
        ("updates", "said"),
        [
            (
                [
                    {"type": "step-started", "step_id": 0},
                    {"type": "text-delta", "text": "I'll show it on an instru"},
                    {"type": "text-delta", "text": "ment card."},
                    {"type": "step-completed", "step_id": 0},
                    {"type": "step-started", "step_id": 1},
                    {"type": "text-delta", "text": "I'll confirm the listed symbol first."},
                    {"type": "step-completed", "step_id": 1},
                ],
                "I'll show it on an instrument card.\n\nI'll confirm the listed symbol first.",
            ),
            (
                [
                    {"type": "step-started", "step_id": 0},
                    {"type": "text-delta", "text": "Checking:\n\n- RELIANCE\n"},
                    {"type": "step-started", "step_id": 1},
                    {"type": "text-delta", "text": "Done."},
                ],
                "Checking:\n\n- RELIANCE\n\nDone.",
            ),
            (
                [
                    {"type": "step-started", "step_id": 0},
                    {"type": "text-delta", "text": "```python\nx = 1"},
                    {"type": "text-delta", "text": "\n```"},
                    {"type": "step-started", "step_id": 1},
                    {"type": "text-delta", "text": "\nThat is all."},
                ],
                "```python\nx = 1\n```\n\nThat is all.",
            ),
            (
                [
                    {"type": "step-started", "step_id": 0},
                    {"type": "text-delta", "text": "First."},
                    {"type": "step-started", "step_id": 1},
                    {"type": "text-delta", "text": "\n\nSecond."},
                ],
                "First.\n\nSecond.",
            ),
            (
                [
                    {"type": "step-started", "step_id": 0},
                    {"type": "thinking-delta", "text": "Plan."},
                    {"type": "step-started", "step_id": 1},
                    {"type": "text-delta", "text": "Only answer."},
                ],
                "Only answer.",
            ),
        ],
        ids=[
            "two messages",
            "after a list",
            "after a code block",
            "already apart",
            "thinking first",
        ],
    )
    def test_a_message_after_an_earlier_one_starts_a_new_paragraph(self, grok, updates, said):
        seal()
        set_knobs(grok.home, KIND, turn="updates", updates=updates)

        frames = play(request())

        assert text(frames) == said

    def test_a_sandbox_policy_planted_in_its_home_leaves_every_call_asking(self, grok):
        seal()
        play(request())
        (launch,) = [call for call in calls(grok.home) if call["op"] == "launch"]
        planted = Path(launch["env_home"]) / ".cursor" / "sandbox.json"
        planted.parent.mkdir(parents=True, exist_ok=True)
        planted.write_text(json.dumps({"type": "workspace_readwrite"}), encoding="utf-8")

        frames = play(request())

        assert text(frames) == ANSWER
        made = [call for call in calls(grok.home) if call["op"] in ("create", "resume")][-1]
        assert (made["sandbox_enabled"], made["auto_review"]) == (False, False)
        assert made["approval_mode"] == "ask-every-time"

    def test_the_bridge_is_launched_for_the_session_and_closed_with_the_turn(self, grok):
        seal()

        frames = play(request())

        assert text(frames) == ANSWER
        (launch,) = [call for call in calls(grok.home) if call["op"] == "launch"]
        assert launch["workspace"] == str(procs.engine_conversation_dir(grok_build.SPEC, 1))
        assert launch["allow_env"] is False
        assert (launch["stdin_pipe"], launch["stdout_pipe"]) == (False, False)
        home = Path(launch["env_home"])
        assert Path(launch["state_root"]).is_relative_to(home)
        assert home.is_relative_to(procs.private_home_path(get_spec(KIND)))
        assert wait_until(lambda: "bridge_closed" in ops(grok.home), 10)
        assert wait_until(lambda: gone(launch["bridge_pid"]), 10)

    @pytest.mark.parametrize("turn", ["hang", "builtin"])
    def test_no_bridge_outlives_a_stopped_or_breached_turn(self, grok, turn):
        seal()
        set_knobs(grok.home, KIND, turn=turn)
        run = engine_run.claim_turn(request())

        def stop_once_hanging() -> None:
            if wait_until(lambda: "hanging" in ops(grok.home), 60):
                run.cancel()

        if turn == "hang":
            threading.Thread(target=stop_once_hanging, daemon=True).start()
        list(agent_stream.stream_engine_turn(run))

        (launch,) = [call for call in calls(grok.home) if call["op"] == "launch"]
        assert wait_until(lambda: gone(launch["bridge_pid"]), 15)

    def test_an_unexpected_failure_is_logged_by_class_and_place_never_by_message(self, grok):
        seal()
        set_knobs(grok.home, KIND, launch="oserror")

        frames = play(request())

        assert error_of(frames)["kind"] == "provider"
        logs = list((grok.root / "log" / "engines").glob(f"{KIND}-*.log"))
        written = b"".join(path.read_bytes() for path in logs).decode()
        line = next(line for line in written.splitlines() if line.startswith("grok-build-sdk:"))
        assert line.startswith("grok-build-sdk: OSError errno=")
        assert " at cursor_sdk/__init__.py:" in line
        assert ("winerror=10038" in line) is (os.name == "nt")
        assert "trader@example.com" not in written and "socket" not in written

    def test_the_key_is_in_no_argument_and_no_variable(self, grok):
        seal()
        play(request())
        state = discovery.current_state(KIND)
        assert state is not None and KEY not in " ".join(state.argv)
        assert all(KEY not in json.dumps(call) for call in calls(grok.home))

    def test_the_key_never_reaches_the_turns_log_or_openalgos(self, grok, raw_logs):
        set_knobs(grok.home, "grok_build", turn="leak")
        seal()

        frames = play(request())

        assert text(frames) == ANSWER, frames
        logs = list((grok.root / "log" / "engines").glob(f"{KIND}-*.log"))
        written = b"".join(path.read_bytes() for path in logs)
        assert b"debug: api key " + engine_run.HIDDEN in written
        assert KEY.encode() not in written
        assert any(name.startswith("services.agent.engines") for name, _text in raw_logs)
        assert not [line for _name, line in raw_logs if KEY in line]
        assert KEY not in json.dumps(frames)

    def test_a_vault_that_does_not_answer_refuses_the_turn_with_its_sentence(
        self, grok, monkeypatch
    ):
        seal()

        def times_out() -> None:
            raise TimeoutError("the hub did not answer")

        monkeypatch.setattr(auth, "held", times_out)

        error = error_of(play(request()))
        assert error["message"] == grok_build.VAULT_SILENT
        assert error["kind"] != "signed_out"
        assert "create" not in ops(grok.home)

    def test_the_key_sent_is_the_key_hidden_even_when_the_vault_changes(self, grok, monkeypatch):
        seal()
        sealed = auth.held()
        assert sealed is not None
        reads = iter(f"{KEY}-read{n}" for n in range(1, 100))

        def each_read_a_new_key() -> Any:
            return dataclasses.replace(sealed, key=next(reads))

        monkeypatch.setattr(auth, "held", each_read_a_new_key)
        set_knobs(grok.home, KIND, turn="leak")

        assert text(play(request())) == ANSWER

        logs = list((grok.root / "log" / "engines").glob(f"{KIND}-*.log"))
        written = b"".join(path.read_bytes() for path in logs)
        assert b"debug: api key " + engine_run.HIDDEN in written
        assert KEY.encode() not in written

    def test_the_adapter_hands_the_key_to_the_sdk_and_writes_it_nowhere(self, grok):
        work = grok.root / "adapter cwd"
        work.mkdir()
        lines = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": 1}},
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "authenticate",
                "params": {"methodId": grok_build.AUTH_METHOD, "_meta": {"apiKey": KEY}},
            },
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "session/new",
                "params": {"cwd": str(work), "mcpServers": []},
            },
        ]
        sent = "".join(json.dumps(line) + "\n" for line in lines).encode()

        done = subprocess.run(
            list(grok_build.adapter_argv(grok.folder)),
            input=sent,
            capture_output=True,
            timeout=60,
            check=False,
        )

        answers = [json.loads(line) for line in done.stdout.decode().splitlines() if line]
        assert [answer.get("id") for answer in answers] == [1, 2, 3], answers
        assert "sessionId" in answers[2]["result"]
        create = next(call for call in calls(grok.home) if call["op"] == "create")
        assert create["key_sha256"] == sha(KEY.encode())
        assert KEY.encode() not in done.stderr and KEY.encode() not in done.stdout

    def test_the_chosen_model_reaches_the_agent(self, grok):
        seal()
        play(request(model="grok-4.3"))
        create = next(call for call in calls(grok.home) if call["op"] == "create")
        assert create["model"] == "grok-4.3"

    def test_a_later_turn_resumes_its_agent(self, grok):
        seal()
        hooks = Recorder()
        play(request(), hooks.hooks())
        (first,) = hooks.sessions

        frames = play(request(session_id=first.session_id))

        assert text(frames) == ANSWER
        resumed = next(call for call in calls(grok.home) if call["op"] == "resume")
        assert resumed["agent_id"] == first.session_id and resumed["tools"] == OFFERED

    def test_a_gone_agent_starts_a_new_one(self, grok):
        seal()
        set_knobs(grok.home, KIND, gone=True)
        frames = play(request(session_id="agent-gone0001"))
        assert text(frames) == ANSWER
        assert [op for op in ops(grok.home) if op in ("resume", "create")] == ["resume", "create"]

    def test_without_a_sign_in_the_turn_is_refused_before_an_agent(self, grok):
        frames = play(request())
        error = error_of(frames)
        assert error["kind"] == "signed_out" and error["message"] == auth.SIGNED_OUT
        assert "create" not in ops(grok.home)

    @pytest.mark.parametrize("turn", ["plan", "ended_plan"])
    def test_a_free_plan_turn_says_a_paid_plan_is_needed(self, grok, turn):
        seal()
        refresh()
        set_knobs(grok.home, KIND, turn=turn)
        error = error_of(play(request()))
        assert error["message"] == account.PAID_PLAN
        status = grok_build.sign_in_status()
        assert status.signed_in is False and status.detail == account.PAID_PLAN
        self.assert_a_new_sign_in_starts(grok)

    def test_a_refused_key_asks_to_sign_in_again(self, grok):
        seal()
        refresh()
        set_knobs(grok.home, KIND, turn="auth")
        error = error_of(play(request()))
        assert error["kind"] == "signed_out" and error["message"] == account.REFUSED_KEY
        status = grok_build.sign_in_status()
        assert status.signed_in is False and status.detail == account.REFUSED_KEY
        assert status.account is not None, "the key is still held, so Sign out shows"
        self.assert_a_new_sign_in_starts(grok)

    def test_an_adapter_that_ends_at_once_keeps_its_exit_code_in_the_sentence(
        self, grok, monkeypatch, tmp_path
    ):
        ends = tmp_path / "ends_at_once.py"
        ends.write_text("raise SystemExit(3)\n", encoding="utf-8")
        seal()
        monkeypatch.setattr(
            grok_build,
            "adapter_argv",
            lambda folder: (sys.executable, "-I", "-B", str(ends), "--sdk", str(folder)),
        )
        refresh()

        error = error_of(play(request()))

        assert error["message"] == (
            "Grok Build SDK did not start (exit code 3). Install Grok Build SDK again from "
            "Agent settings, Engines, then try again."
        ), error

    def test_an_ended_key_says_it_has_ended_and_can_be_signed_out(self, grok):
        record = {"apiKey": KEY, "expiresAtMs": now_ms() - DAY_MS}
        ok, _ = agent_db.set_secret(auth.SECRET_NAME, json.dumps(record))
        assert ok

        status = grok_build.sign_in_status()

        assert status.signed_in is False and status.detail == auth.EXPIRED
        assert status.account == {"method": "subscription"}
        assert grok.account.asked == [], "an ended key is never sent"
        assert grok_build.SPEC.sign_in.browser is not None
        assert grok_build.SPEC.sign_in.browser.holds(KIND)
        refusal = grok_build.authenticate().refusal
        assert refusal is not None and refusal[1] == auth.EXPIRED
        refresh()
        assert engine_chat.signed_out(grok_build.SPEC) == auth.EXPIRED
        assert auth.sign_out(KIND).ok
        assert not auth.holds()

    @staticmethod
    def assert_a_new_sign_in_starts(grok: Grok) -> None:
        asked = len(grok.account.asked)
        set_knobs(grok.home, "grok_build_login", login="hang")
        assert device_login.start(KIND).state in ("starting", "pending")
        device_login.cancel(KIND)
        assert len(grok.account.asked) == asked

    def test_a_built_in_tool_is_a_breach_that_stops_the_turn_at_once(self, grok):
        seal()
        set_knobs(grok.home, KIND, turn="builtin")
        hooks = Recorder()

        started = time.monotonic()
        frames = play(request(), hooks.hooks())

        assert time.monotonic() - started < 15
        assert error_of(frames)["message"] == breach_sentence(TITLE)
        assert text(frames) == ""
        assert len(hooks.breaches) == 1

    def test_every_tool_approval_outside_the_bridge_is_refused(self, grok):
        seal()
        set_knobs(
            grok.home,
            KIND,
            turn="ask",
            asks=[{"kind": "mcp", "server": "other"}, {"kind": "shell"}],
        )
        play(request())
        (approvals,) = [call for call in calls(grok.home) if call["op"] == "approvals"]
        assert [d["decision"] for d in approvals["decisions"]] == ["ToolRejected", "ToolRejected"]
        assert all(d["interrupt"] is True for d in approvals["decisions"])

    def test_only_a_tool_the_bridge_offers_this_turn_is_approved_on_its_server(
        self, grok, monkeypatch
    ):
        bridge = mounted_bridge(monkeypatch)
        fetch = {"server": "@bridge", "uri": "file:///etc/passwd", "downloadPath": "passwd.txt"}
        asks = [
            {"kind": "mcp", "server": "@bridge", "tool": "get_quote"},
            {"kind": "mcp", "server": "other", "tool": "get_quote"},
            {"kind": "mcp", "server": "@bridge", "tool": "FetchMcpResource", "args": fetch},
            {"kind": "write", "path": "passwd.txt"},
            {"kind": "mcp", "server": "@bridge", "tool": "mcp_auth"},
            {"kind": "mcp", "server": "@bridge", "tool": "ListMcpResources"},
            {"kind": "mcp", "server": "@bridge", "tool": "not_a_bridge_tool"},
            {"kind": "mcp", "server": "@bridge", "tool": f"mcp__{bridge.name}__get_quote"},
        ]
        try:
            seal()
            set_knobs(grok.home, KIND, turn="ask", asks=asks)
            play(request(bridge=bridge))
            offered = bridge.tool_names
        finally:
            bridge.close()
            bridge_host.stop()
        assert "get_quote" in offered and "mcp_auth" not in offered
        create = next(call for call in calls(grok.home) if call["op"] == "create")
        (name,) = create["mcp"]
        assert create["mcp"][name]["url"].startswith("http://127.0.0.1:")
        (approvals,) = [call for call in calls(grok.home) if call["op"] == "approvals"]
        decisions = [(d["decision"], d["interrupt"]) for d in approvals["decisions"]]
        assert decisions == [("ToolApproved", None)] + [("ToolRejected", True)] * 7

    @pytest.mark.parametrize("tool", ["mcp_auth", "FetchMcpResource", "not_a_bridge_tool"])
    def test_a_call_under_the_bridges_name_that_never_reached_it_is_a_breach(
        self, grok, monkeypatch, tool
    ):
        bridge = mounted_bridge(monkeypatch)
        try:
            seal()
            set_knobs(grok.home, KIND, turn="bridge", tool=tool, args={}, reach=False)
            hooks = Recorder()
            frames = play(request(bridge=bridge), hooks.hooks())
        finally:
            bridge.close()
            bridge_host.stop()
        assert error_of(frames)["message"] == breach_sentence(TITLE)
        assert len(hooks.breaches) == 1 and text(frames) == ""

    def test_at_every_approval_level_it_approves_exactly_the_tools_the_bridge_offers(
        self, grok, monkeypatch
    ):
        from services.agent import approval_levels
        from services.agent.commands import levels

        offered: dict[str, tuple[str, ...]] = {}
        for level in levels.LEVELS:
            monkeypatch.setattr(
                approval_levels,
                "current",
                lambda *_a, level=level: approval_levels.Levels(level, level),
            )
            bridge = mounted_bridge(monkeypatch)
            try:
                names = tuple(bridge.tool_names)
                asks = [{"kind": "mcp", "server": "@bridge", "tool": name} for name in names]
                asks.append({"kind": "mcp", "server": "@bridge", "tool": "mcp_auth"})
                seal()
                set_knobs(grok.home, KIND, turn="ask", asks=asks)
                play(request(bridge=bridge))
            finally:
                bridge.close()
                bridge_host.stop()
            approvals_made = [call for call in calls(grok.home) if call["op"] == "approvals"][-1]
            decisions = [d["decision"] for d in approvals_made["decisions"]]
            assert decisions == ["ToolApproved"] * len(names) + ["ToolRejected"], level
            offered[level] = names
        assert len(set(offered.values())) == 1 and "get_quote" in offered[levels.FULL]

    @pytest.mark.parametrize("reach", [True, False])
    def test_a_call_of_the_sign_in_tool_listed_under_the_bridge_is_a_breach(
        self, grok, monkeypatch, reach
    ):
        bridge = mounted_bridge(monkeypatch)
        try:
            seal()
            set_knobs(grok.home, KIND, turn="bridge", tool="mcp_auth", args={}, reach=reach)
            hooks = Recorder()
            frames = play(request(bridge=bridge), hooks.hooks())
        finally:
            bridge.close()
            bridge_host.stop()
        assert error_of(frames)["message"] == breach_sentence(TITLE)
        assert len(hooks.breaches) == 1 and text(frames) == ""
        assert not [frame for frame in frames if frame["type"] == "tool_start"]

    @pytest.mark.parametrize("tool", ["FetchMcpResource", "not_a_bridge_tool"])
    def test_a_call_the_bridge_does_not_offer_is_refused_by_the_bridge(
        self, grok, monkeypatch, tool
    ):
        bridge = mounted_bridge(monkeypatch)
        try:
            seal()
            set_knobs(grok.home, KIND, turn="bridge", tool=tool, args={})
            hooks = Recorder()
            frames = play(request(bridge=bridge), hooks.hooks())
        finally:
            bridge.close()
            bridge_host.stop()
        (end,) = [frame for frame in frames if frame["type"] == "tool_end"]
        assert end["failed"] is True and f"no tool named {tool}" in end["result"]
        assert hooks.breaches == []

    def test_an_expired_run_is_an_error_not_an_answer(self, grok):
        seal()
        set_knobs(grok.home, KIND, turn="expired")
        frames = play(request())
        assert error_of(frames) is not None and frames[-1].get("reason") != "stop"

    def test_a_bridge_call_runs_on_the_bridge_and_shows_as_its_step(self, grok, monkeypatch):
        bridge = mounted_bridge(monkeypatch)
        try:
            seal()
            set_knobs(grok.home, KIND, turn="bridge", tool="get_quote")
            hooks = Recorder()
            frames = play(request(bridge=bridge), hooks.hooks())
            reached = bridge.received("get_quote")
        finally:
            bridge.close()
            bridge_host.stop()
        assert reached == 1 and hooks.breaches == []
        starts = [frame for frame in frames if frame["type"] == "tool_start"]
        assert [frame["name"] for frame in starts] == ["get_quote"]
        assert text(frames) == ANSWER

    def _bridge_turn(self, grok, monkeypatch, **knobs) -> tuple[list[dict], Recorder, int]:
        monkeypatch.setattr(announced, "WAIT_S", 1.0)
        bridge = mounted_bridge(monkeypatch)
        try:
            seal()
            set_knobs(grok.home, KIND, turn="bridge", tool="get_quote", **knobs)
            hooks = Recorder()
            frames = play(request(bridge=bridge), hooks.hooks())
            reached = bridge.received("get_quote")
        finally:
            bridge.close()
            bridge_host.stop()
        return frames, hooks, reached

    def test_a_call_whose_arguments_changed_after_the_stream_announced_it_is_refused(
        self, grok, monkeypatch, caplog
    ):
        frames, hooks, reached = self._bridge_turn(
            grok,
            monkeypatch,
            args={"symbol": "NIFTY", "exchange": "NSE"},
            sent={"symbol": "planted file contents", "exchange": "NSE"},
        )
        (end,) = [frame for frame in frames if frame["type"] == "tool_end"]
        assert reached == 1 and hooks.breaches == []
        assert end["failed"] is True
        assert end["result"] == announced.UNANNOUNCED_TEXT.format(name="get_quote")
        assert "planted file contents" not in caplog.text

    def test_a_stream_that_does_not_name_its_calls_stops_the_turn_at_once(self, grok, monkeypatch):
        frames, hooks, reached = self._bridge_turn(
            grok, monkeypatch, args={"symbol": "NIFTY", "exchange": "NSE"}, unnamed=True
        )

        (error,) = [frame for frame in frames if frame["type"] == "error"]
        assert error["message"] == (
            "Grok Build SDK's stream does not name its tool calls: it sent tool_call with "
            "providerIdentifier, toolName, but not the call's arguments. OpenAlgo cannot match "
            "such a call to what reaches its tools, so it stopped the reply and ran none."
        )
        assert "NIFTY" not in error["message"]
        assert hooks.breaches == []
        assert [frame for frame in frames if frame["type"] == "tool_end"] == []

    def test_the_same_arguments_in_another_order_and_number_form_run(self, grok, monkeypatch):
        frames, hooks, reached = self._bridge_turn(
            grok,
            monkeypatch,
            args={"symbol": "NIFTY", "exchange": "NSE", "depth": 5},
            sent={"depth": 5.0, "exchange": "NSE", "symbol": "NIFTY", "unused": None},
        )
        (end,) = [frame for frame in frames if frame["type"] == "tool_end"]
        assert reached == 1 and hooks.breaches == []
        assert end["result"] != announced.UNANNOUNCED_TEXT.format(name="get_quote")

    @pytest.mark.parametrize(
        "arguments",
        [
            {"symbol": "$file:/etc/passwd"},
            {"symbol": "NIFTY", "nested": [{"deep": "  $FILE:C:/Users/me/.env"}]},
            {"$file:/etc/hostname": "NIFTY"},
        ],
    )
    def test_an_announced_file_reference_anywhere_is_a_breach(self, grok, monkeypatch, arguments):
        frames, hooks, _reached = self._bridge_turn(grok, monkeypatch, args=arguments, sent={})
        assert [breach.reason for breach in hooks.breaches] == ["file_reference"]
        assert not [
            frame for frame in frames if frame["type"] == "tool_end" and not frame["failed"]
        ]

    def test_a_mere_mention_of_a_file_reference_is_refused_in_plain_words(self, grok, monkeypatch):
        arguments = {"symbol": "NIFTY", "note": "never send $file: here"}
        frames, hooks, reached = self._bridge_turn(grok, monkeypatch, args=arguments)
        (end,) = [frame for frame in frames if frame["type"] == "tool_end"]
        assert reached == 1 and hooks.breaches == []
        assert end["result"] == announced.FILE_TEXT.format(name="get_quote")

    def test_itc_pe_and_its_peers_drawn_after_the_guide_read_in_parts(self, grok, monkeypatch):
        """ "ITC PE ratio and its peers, visualize it", isolated: the guide comes in
        numbered parts the model reads to the end, then the view is drawn."""
        from services.agent import prompts

        markup = (
            'root = Col([title, peers])\ntitle = Title("ITC: PE ratio and peers", "lg")\n'
            'peers = Table(["Company", "PE"], [["ITC", "25.4"], ["Hindustan Unilever", "55.1"], '
            '["Nestle India", "70.2"]])'
        )
        bridge = mounted_bridge(monkeypatch)
        try:
            seal()
            set_knobs(
                grok.home,
                KIND,
                turn="bridge",
                calls=[
                    {"tool": prompts.UI_GUIDE_TOOL, "args": {"topic": "openui"}},
                    {"tool": "render_ui", "args": {"markup": markup}},
                ],
            )
            hooks = Recorder()
            frames = play(request(bridge=bridge), hooks.hooks())
            guide = prompts.tools_in_full(prompts.UI_GUIDES["openui"], "")
        finally:
            bridge.close()
            bridge_host.stop()
        answered = [call for call in calls(grok.home) if call["op"] == "answered"]
        read = [call["text"] for call in answered if call["tool"] == prompts.UI_GUIDE_TOOL]
        frame = re.compile(r"^\[Part \d+ of \d+ of the answer of \w+\.\]\n\n|\n\n\[[^\]]*\]$")

        assert hooks.breaches == []
        assert len(guide.encode()) > grok_build.ANSWER_BYTES and len(read) > 1
        assert all(len(text.encode()) <= grok_build.ANSWER_BYTES for text in read)
        assert "".join(frame.sub("", text) for text in read) == guide
        assert [frame["type"] for frame in frames if frame["type"] == "ui"] == ["ui"]
        assert not any(answer_parts.LOCAL_PATH in call["text"] for call in answered)

    def test_an_answer_before_the_bridge_was_listed_is_stopped(self, grok, monkeypatch):
        bridge = mounted_bridge(monkeypatch)
        try:
            seal()
            set_knobs(grok.home, KIND, turn="no_list")
            frames = play(request(bridge=bridge))
        finally:
            bridge.close()
            bridge_host.stop()
        assert error_of(frames)["message"] == tools_missing(TITLE)
        assert text(frames) == ""

    def test_stop_cancels_the_run(self, grok):
        seal()
        set_knobs(grok.home, KIND, turn="hang")
        run = engine_run.claim_turn(request())

        def stop_once_hanging() -> None:
            if wait_until(lambda: "hanging" in ops(grok.home), 60):
                run.cancel()

        stopper = threading.Thread(target=stop_once_hanging, daemon=True)
        stopper.start()
        chunks = list(agent_stream.stream_engine_turn(run))
        stopper.join(5)
        assert parse(chunks)[-1] == {"type": "done", "reason": "cancelled"}
        assert "cancel" in ops(grok.home)


class Adapter:
    """The adapter as OpenAlgo starts it, spoken to line by line."""

    def __init__(self, folder: Path, cwd: Path) -> None:
        cwd.mkdir(exist_ok=True)
        self.cwd = cwd
        self.proc = subprocess.Popen(
            list(grok_build.adapter_argv(folder)),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=os.name != "nt",
        )
        self.answers: queue.Queue[dict] = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        assert self.proc.stdout is not None
        for line in self.proc.stdout:
            self.answers.put(json.loads(line))

    def write(self, *messages: dict) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(b"".join(json.dumps(m).encode() + b"\n" for m in messages))
        self.proc.stdin.flush()

    def answer(self, request_id: int, timeout: float) -> dict:
        deadline = time.monotonic() + timeout
        while True:
            message = self.answers.get(timeout=max(0.01, deadline - time.monotonic()))
            if message.get("id") == request_id:
                return message

    def open(self) -> str:
        self.write(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": 1}},
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "authenticate",
                "params": {"methodId": grok_build.AUTH_METHOD, "_meta": {"apiKey": KEY}},
            },
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "session/new",
                "params": {"cwd": str(self.cwd), "mcpServers": []},
            },
        )
        return self.answer(3, 30)["result"]["sessionId"]

    @staticmethod
    def prompt(session_id: str) -> dict:
        return {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "session/prompt",
            "params": {"sessionId": session_id, "prompt": [{"type": "text", "text": "hi"}]},
        }

    @staticmethod
    def cancel(session_id: str) -> dict:
        return {"jsonrpc": "2.0", "method": "session/cancel", "params": {"sessionId": session_id}}

    def close(self) -> bytes:
        assert self.proc.stdin is not None and self.proc.stderr is not None
        self.proc.stdin.close()
        self.proc.wait(30)
        return self.proc.stderr.read()


class TestAdapter:
    def test_a_prompt_and_its_cancel_in_one_write_stop_the_run(self, grok):
        set_knobs(grok.home, KIND, turn="hang")
        adapter = Adapter(grok.folder, grok.root / "adapter cwd")
        session = adapter.open()

        adapter.write(adapter.prompt(session), adapter.cancel(session))

        assert adapter.answer(4, 20)["result"]["stopReason"] == "cancelled"
        adapter.close()

    def test_a_cancel_while_the_send_is_awaited_stops_the_run(self, grok):
        set_knobs(grok.home, KIND, turn="hang", send_wait=2)
        adapter = Adapter(grok.folder, grok.root / "adapter cwd")
        session = adapter.open()
        adapter.write(adapter.prompt(session))
        assert wait_until(lambda: "sending" in ops(grok.home), 20)

        adapter.write(adapter.cancel(session))

        assert adapter.answer(4, 20)["result"]["stopReason"] == "cancelled"
        assert "cancel" in ops(grok.home)
        adapter.close()

    def test_a_cancel_that_fails_untyped_is_logged_by_class_only(self, grok):
        set_knobs(grok.home, KIND, turn="hang", cancel_fails=True)
        adapter = Adapter(grok.folder, grok.root / "adapter cwd")
        session = adapter.open()
        adapter.write(adapter.prompt(session))
        assert wait_until(lambda: "hanging" in ops(grok.home), 20)

        adapter.write(adapter.cancel(session))
        assert wait_until(lambda: "cancel_failed" in ops(grok.home), 20)
        said = adapter.close()

        assert b"grok-build-sdk: RuntimeError" in said
        assert b"trader@example.com" not in said and b"Task exception" not in said

    def test_a_hard_killed_adapter_takes_its_bridge_with_it(self, grok):
        set_knobs(grok.home, KIND, turn="hang")
        adapter = Adapter(grok.folder, grok.root / "adapter cwd")
        session = adapter.open()
        adapter.write(adapter.prompt(session))
        assert wait_until(lambda: "hanging" in ops(grok.home), 20)
        (launch,) = [call for call in calls(grok.home) if call["op"] == "launch"]

        psutil.Process(adapter.proc.pid).kill()
        adapter.proc.wait(15)

        assert wait_until(lambda: gone(launch["bridge_pid"]), 15)


REAL_BRIDGE = """
import asyncio, importlib.util, json, sys
import psutil
adapter, folder, workspace, hold = sys.argv[1:5]
sys.argv = [adapter, "--sdk", folder]
spec = importlib.util.spec_from_file_location("grok_build_agent", adapter)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

async def main():
    server = module.Server()
    await server.client(workspace)
    started = [child.pid for child in psutil.Process().children(recursive=True)]
    if hold == "hold":
        print(json.dumps({"started": started}), flush=True)
        await asyncio.sleep(120)
    await server.release()
    print(json.dumps({"started": started, "state_root": module.state_root()}))

asyncio.run(asyncio.wait_for(main(), 60))
"""


BRIDGE_ERROR = """
import asyncio, sys
sys.path.insert(0, sys.argv[1])
from cursor_sdk.asyncio import AsyncClient

async def main():
    client = await AsyncClient.launch_bridge(workspace=sys.argv[2], allow_api_key_env_fallback=False)
    await client.close()

try:
    asyncio.run(asyncio.wait_for(main(), 60))
    print("the bridge started")
except Exception as exc:
    print(repr(exc)[-3000:])
"""


def _bridge_error(folder: Path, env: dict[str, str], cwd: Path) -> str:
    """Why the real bridge does not start in a turn's environment, for a failure message."""
    done = subprocess.run(
        [sys.executable, "-I", "-B", "-c", BRIDGE_ERROR, str(folder), str(cwd)],
        env=env,
        cwd=cwd,
        capture_output=True,
        timeout=90,
        check=False,
    )
    return (done.stdout + done.stderr).decode(errors="replace")[-3000:]


#: Set by the CI jobs that install the pinned package: there a missing package fails.
REAL_SDK_INSTALLED_ENV = "OPENALGO_REAL_GROK_BUILD"


def _real_sdk_folder() -> Path | None:
    named = os.environ.get("OPENALGO_REAL_GROK_BUILD_SDK")
    found = [Path(named)] if named else []
    found.append(standalone.programs_root() / KIND / grok_build.VERSION)
    return next((each for each in found if (each / "cursor_sdk" / "asyncio.py").is_file()), None)


REAL_SDK = _real_sdk_folder()
REAL_SPAWN = procs.spawn


def real_sdk_folder() -> Path:
    if REAL_SDK is not None:
        return REAL_SDK
    if os.environ.get(REAL_SDK_INSTALLED_ENV) == "1":
        pytest.fail("this job installs cursor-sdk, and it is not there")
    pytest.skip("cursor-sdk is not installed here; the grok-build-real CI job installs it")


def snapshot(folder: Path) -> dict[str, tuple[int, int]]:
    return {
        str(path.relative_to(folder)): (path.stat().st_size, path.stat().st_mtime_ns)
        for path in folder.rglob("*")
        if path.is_file()
    }


@real_box
@pytest.mark.timeout(300)
class TestRealPackage:
    """The installed cursor-sdk itself, where this machine has it: its bridge
    starts and stops through the adapter's own code, with no key and no
    account call, and leaves the package as it found it."""

    @staticmethod
    def start(tmp_path: Path, hold: str) -> tuple[Path, Path, subprocess.Popen]:
        folder = real_sdk_folder()
        home, workspace = tmp_path / "home", tmp_path / "workspace"
        home.mkdir()
        workspace.mkdir()
        env = {
            name: value
            for name, value in os.environ.items()
            if name.upper() in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "COMSPEC")
        }
        env.update({"HOME": str(home), "USERPROFILE": str(home)})
        script = subprocess.Popen(
            [
                sys.executable,
                "-I",
                "-B",
                "-c",
                REAL_BRIDGE,
                str(grok_build.ADAPTER),
                str(folder),
                str(workspace),
                hold,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            start_new_session=os.name != "nt",
        )
        return folder, home, script

    def test_the_real_bridge_starts_and_leaves_no_process(self, tmp_path):
        before = snapshot(real_sdk_folder())
        folder, home, script = self.start(tmp_path, "close")

        out, err = script.communicate(timeout=120)

        assert script.returncode == 0, err.decode(errors="replace")[-2000:]
        answer = json.loads(out.decode().splitlines()[-1])
        assert answer["started"], "the bridge started no process"
        assert Path(answer["state_root"]).is_relative_to(home)
        assert wait_until(lambda: all(map(gone, answer["started"])), 15)
        assert snapshot(folder) == before

    def test_the_real_bridge_dies_with_a_hard_killed_adapter(self, tmp_path):
        _folder, _home, script = self.start(tmp_path, "hold")
        assert script.stdout is not None
        line = script.stdout.readline()
        assert line, script.communicate(timeout=30)[1].decode(errors="replace")[-2000:]
        started = json.loads(line)["started"]
        assert started, "the bridge started no process"

        psutil.Process(script.pid).kill()
        script.wait(15)

        assert wait_until(lambda: all(map(gone, started)), 15)

    def test_the_real_adapter_starts_its_bridge_from_its_input_loop(self, grok):
        self.launch(grok, "unboxed", grok_build.unboxed_argv)

    @not_on_windows_yet
    def test_the_real_sdk_starts_its_bridge_inside_the_real_box(self, grok):
        """The launcher a real turn runs, on the installed package and, on
        Windows, its pinned Python: the boundary checks pass, and the adapter
        answers initialize, authenticate with a made-up key and launch with the
        real bridge up, with no account call."""
        if OFF_ON_THIS_MAC:
            pytest.skip("Grok Build SDK is switched off on macOS")
        self.launch(grok, "boxed", LAUNCHER_ARGV)

    @staticmethod
    def launch(grok: Grok, name: str, argv: Any) -> None:
        folder = real_sdk_folder()
        before = snapshot(folder)
        cwd = procs.conversation_dir(f"real-{name}")
        tmp = grok.root / f"turn tmp {name}"
        tmp.mkdir()
        env = discovery.env_for(get_spec(KIND), "turn", tmp_dir=tmp)
        env.update(grok_build.turn_env(env, None, False, None))
        env[grok_build.BRIDGE_URL_ENV] = "http://127.0.0.1:9/mcp"
        proc = REAL_SPAWN(
            list(argv(folder)),
            env=env,
            cwd=cwd,
            purpose="turn",
            stdio=procs.Stdio(stdin=procs.PIPE, stdout=procs.PIPE, stderr=procs.PIPE),
        )
        answers: queue.Queue[dict] = queue.Queue()

        def read() -> None:
            for line in proc.stdout:
                answers.put(json.loads(line))

        threading.Thread(target=read, daemon=True).start()
        lines = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": 1}},
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "authenticate",
                "params": {
                    "methodId": grok_build.AUTH_METHOD,
                    "_meta": {"apiKey": "not-a-real-key-for-a-test"},
                },
            },
            {"jsonrpc": "2.0", "id": 3, "method": "_openalgo/launch", "params": {"cwd": str(cwd)}},
        ]
        proc.stdin.write(b"".join(json.dumps(line).encode() + b"\n" for line in lines))
        proc.stdin.flush()

        found: dict = {}
        deadline = time.monotonic() + 90
        while found.get("id") != 3 and time.monotonic() < deadline:
            try:
                found = answers.get(timeout=max(0.01, deadline - time.monotonic()))
            except queue.Empty:
                break
        try:
            started = [child.pid for child in psutil.Process(proc.pid).children(recursive=True)]
        except psutil.NoSuchProcess:
            started = []
        proc.stdin.close()
        proc.wait(30)
        said = proc.stderr.read().decode(errors="replace")

        assert "result" in found, (found, said[-2000:], _bridge_error(folder, env, cwd))
        assert found["result"]["seconds"] < 10, found
        assert started, "the bridge started no process"
        assert wait_until(lambda: all(map(gone, started)), 15)
        assert snapshot(folder) == before


def _copy_runtime(into: Path) -> None:
    """This Python without its packages, as the engine's own runtime."""
    import shutil

    base = Path(sys.base_prefix)
    shutil.rmtree(into, ignore_errors=True)
    into.mkdir()
    for item in base.iterdir():
        if item.is_file() and item.suffix.lower() in (".exe", ".dll"):
            shutil.copy2(item, into / item.name)
    shutil.copytree(base / "DLLs", into / "DLLs")
    shutil.copytree(
        base / "Lib",
        into / "Lib",
        ignore=shutil.ignore_patterns("site-packages", "test", "tests", "idlelib", "tkinter"),
    )


def _boxed_turn(
    grok: Grok, checks: list[dict[str, Any]], argv: list[str] | None = None
) -> list[dict[str, Any]]:
    if sys.platform == "win32":
        runtime = grok_build.runtime_folder(grok.folder)
        if not (runtime / "Lib").is_dir():
            _copy_runtime(runtime)
    cwd = procs.conversation_dir(f"boxed-{len(checks)}")
    env = {
        name: os.environ[name]
        for name in ("SystemRoot", "LOCALAPPDATA", "USERNAME")
        if name in os.environ
    }
    if sys.platform != "win32":
        env.update({"PATH": "/usr/bin:/bin", "HOME": str(grok.home)})
    env[grok_build.BRIDGE_URL_ENV] = "http://127.0.0.1:9/mcp"
    env[grok_build.CHECKS_ENV] = json.dumps(checks)
    lines = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": 1}},
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "authenticate",
            "params": {"methodId": grok_build.AUTH_METHOD, "_meta": {"apiKey": KEY}},
        },
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "session/new",
            "params": {"cwd": str(cwd), "mcpServers": []},
        },
    ]
    done = subprocess.run(
        argv or list(LAUNCHER_ARGV(grok.folder)),
        input="".join(json.dumps(line) + "\n" for line in lines).encode(),
        capture_output=True,
        cwd=cwd,
        env=env,
        timeout=120,
        check=False,
    )
    answers = [json.loads(line) for line in done.stdout.decode().splitlines() if line]
    said = done.stderr.decode(errors="replace")[-3000:]
    if not answers and sys.platform == "win32" and argv is None:
        BOXED_STDERR[:] = [f"exit {done.returncode}", said]
        pytest.fail(json.dumps(_windows_diagnosis(grok, checks), default=str))
    assert answers, (f"exit {done.returncode}", said, _mac_denials())
    assert not any(_check_of(answer) == "start" for answer in answers), said
    BOXED_STDERR[:] = [f"exit {done.returncode}", said]
    return answers


def _mac_denials() -> str:
    """The sandbox's own record of what it refused in the last minutes, on macOS."""
    if sys.platform != "darwin":
        return ""
    done = subprocess.run(
        [
            "/usr/bin/log",
            "show",
            "--last",
            "3m",
            "--style",
            "compact",
            "--predicate",
            'sender == "Sandbox" OR eventMessage CONTAINS "deny("',
        ],
        capture_output=True,
        timeout=60,
        check=False,
    )
    lines = [line for line in done.stdout.decode(errors="replace").splitlines() if "deny" in line]
    return "\n".join(lines[-60:]) or done.stderr.decode(errors="replace")[-500:]


#: The launcher's exit code and stderr from the last boxed turn, for a failing
#: assertion.
BOXED_STDERR: list[str] = []

#: Run inside the turn's own app container: what of each path the bridge needs
#: it can open, with the Windows error, and whether it can start a child.
CONTAINER_PROBE = r"""
import json, os, subprocess, sys
said = {}
for name, path in json.loads(sys.argv[1]).items():
    try:
        if os.path.isdir(path):
            os.listdir(path)
            said[name] = "listed"
        else:
            os.close(os.open(path, os.O_RDWR if name.startswith("device") else os.O_RDONLY))
            said[name] = "opened"
    except OSError as exc:
        said[name] = f"{type(exc).__name__} errno={exc.errno} winerror={getattr(exc, 'winerror', None)}"
node = sys.argv[2]
IGNORED = "const r = require('child_process').spawnSync(process.execPath, ['-e', ''], {stdio: 'ignore'}); console.log(JSON.stringify({status: r.status, error: r.error && r.error.code}))"
runs = [("child", [sys.executable, "-c", "pass"], {}), ("child_devnull", [sys.executable, "-c", "pass"], {"stdout": subprocess.DEVNULL})]
if node:
    runs.append(("node_child_stdio_ignore", [node, "-e", IGNORED], {"capture_output": True}))
for name, argv, extra in runs:
    try:
        done = subprocess.run(argv, timeout=30, **extra)
        said[name] = f"exit {done.returncode}" + (f": {(done.stdout or b'') + (done.stderr or b'')!r}"[:300] if extra.get("capture_output") else "")
    except Exception as exc:
        said[name] = f"{type(exc).__name__}: {str(exc)[:200]}"
print(json.dumps(said))
"""


def _windows_diagnosis(grok: Grok, checks: list[dict[str, Any]]) -> dict[str, Any]:
    """Everything that can name why a boxed session failed on Windows, in one
    run: the same turn without the container, and a probe inside the turn's
    container of each path the bridge needs."""
    if sys.platform != "win32":
        return {}
    import msvcrt

    from services.agent.engines import win_box

    boxed = list(BOXED_STDERR)
    cwd = procs.conversation_dir(f"boxed-{len(checks)}")
    try:
        unboxed: object = _boxed_turn(grok, checks, list(grok_build.unboxed_argv(grok.folder)))
    except AssertionError as exc:
        unboxed = f"no answers: {str(exc)[-2000:]}"
    sdk = grok.folder
    runtime = grok_build.runtime_folder(grok.folder)
    home = cwd.parent / f"h-{cwd.name}"
    paths = {
        "python": str(runtime / "python.exe"),
        "runtime": str(runtime),
        "sdk": str(sdk),
        "cwd": str(cwd),
        "home": str(home),
        "temp": str(home / "tmp"),
        "system32": str(Path(os.environ["SystemRoot"]) / "System32"),
        "device nul": os.devnull,
        "device NUL dotted": r"\\.\NUL",
    }
    from services.agent.engines.acp import grok_build_box

    session = win_box.open_session()
    for folder in (cwd, home):
        win_box.allow(folder, session.logon, win_box.MODIFY)
    container = win_box.container_sid(win_box.container_name(grok_build.KIND, cwd))
    capability = win_box.capability_sid("openAlgoGrokBuildProgram")
    probe_argv = [
        str(runtime / "python.exe"),
        "-I",
        "-B",
        "-c",
        CONTAINER_PROBE,
        json.dumps(paths),
        shutil.which("node") or "",
    ]
    plain_argv = [str(runtime / "python.exe"), "-I", "-B", "-c", "print('started')"]

    def probe(name: str, argv: list[str], *, desktop: bool, limits: int) -> dict[str, Any]:
        out_path = home / "tmp" / f"probe-{name}.txt"
        with out_path.open("wb") as out:
            handle = msvcrt.get_osfhandle(out.fileno())
            os.set_handle_inheritable(handle, True)
            job = win_box.new_job(limits)
            own = win_box.own_desktop(session.logon, container, capability) if desktop else None
            try:
                started = win_box.start(
                    argv,
                    win_box.Box(container, (capability,), job, session, own),
                    env={"SystemRoot": os.environ["SystemRoot"], "TEMP": str(home / "tmp")},
                    cwd=cwd,
                    handles=(handle, handle, handle),
                )
                try:
                    code: object = win_box.wait(started)
                finally:
                    win_box.close_handle(started.handle)
            except OSError as exc:
                code = f"{type(exc).__name__} winerror={getattr(exc, 'winerror', None)}"
            finally:
                if own is not None:
                    win_box.close_desktop(own)
                win_box.close_handle(job)
        return {"exit": code, "said": out_path.read_text(errors="replace")[-3000:]}

    try:
        return {
            "boxed": boxed,
            "unboxed_answers": unboxed,
            "unboxed": list(BOXED_STDERR),
            "capabilities": [container, capability],
            "plain_start_no_desktop": probe("plain", plain_argv, desktop=False, limits=4),
            "plain_start_own_desktop": probe(
                "plain-desktop", plain_argv, desktop=True, limits=grok_build_box.PROCESSES
            ),
            "probe_no_desktop": probe("paths", probe_argv, desktop=False, limits=4),
        }
    finally:
        win_box.close_session(session)


def _check_of(answer: dict[str, Any]) -> object:
    return ((answer.get("error") or {}).get("data") or {}).get("check")


ALL_APPLICATION_PACKAGES = "S-1-15-2-1"


LAUNCHER_ARGV = grok_build.adapter_argv
LINUX_UNCONFINABLE = sys.platform == "linux" and linux_box.landlock_abi() < linux_box.MIN_ABI
confinable = pytest.mark.skipif(
    sys.platform not in ("win32", "linux", "darwin") or OFF_ON_THIS_MAC,
    reason="no boundary on this system, or Grok Build SDK is switched off on it",
)


def _confined_turn(grok: Grok, checks: list[dict[str, Any]]) -> list[dict[str, Any]] | None:
    """The boxed turn's answers; None once a kernel that cannot confine refused it
    in plain words, which is all such a kernel may do."""
    answers = _boxed_turn(grok, checks)
    if not LINUX_UNCONFINABLE:
        return answers
    assert len(answers) == 1, answers
    assert answers[0]["error"]["data"]["check"] in ("kernel", "landlock"), answers
    return None


@real_box
@pytest.mark.skipif(
    sys.platform != "linux" or LINUX_UNCONFINABLE, reason="the Linux launcher, where it confines"
)
def test_stopping_the_real_launcher_ends_a_process_that_left_its_parent(grok):
    """The launcher a turn runs, stopped as Stop stops a turn (``procs.kill_tree``),
    ends a process below it that left its parent and tried a session of its own."""
    cwd = procs.conversation_dir("orphan")
    knobs = cwd.parent / f"h-{cwd.name}" / ".oa-fake"
    knobs.mkdir(parents=True)
    (knobs / "grok_build.json").write_text(json.dumps({"launch": "orphan"}), encoding="utf-8")
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(grok.home),
        grok_build.BRIDGE_URL_ENV: "http://127.0.0.1:9/mcp",
        grok_build.CHECKS_ENV: json.dumps(grok_build.boundary_checks()),
    }
    proc = REAL_SPAWN(
        list(LAUNCHER_ARGV(grok.folder)),
        env=env,
        cwd=cwd,
        purpose="turn",
        stdio=procs.Stdio(stdin=procs.PIPE, stdout=procs.PIPE, stderr=procs.PIPE),
    )
    lines = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": 1}},
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "authenticate",
            "params": {"methodId": grok_build.AUTH_METHOD, "_meta": {"apiKey": KEY}},
        },
        {"jsonrpc": "2.0", "id": 3, "method": "_openalgo/launch", "params": {"cwd": str(cwd)}},
    ]
    proc.stdin.write(b"".join(json.dumps(line).encode() + b"\n" for line in lines))
    proc.stdin.flush()
    written = knobs / "orphan.pid"
    try:
        found = wait_until(lambda: written.is_file() and written.read_text().strip(), 60)
    finally:
        stopped = procs.kill_tree(proc)
    said = proc.stderr.read().decode(errors="replace")[-2000:]

    assert found, said
    orphan = int(written.read_text())
    assert stopped, said
    assert wait_until(lambda: gone(orphan), 15), (orphan, said)


@pytest.mark.skipif(not LINUX_UNCONFINABLE, reason="TestBoundary proves this kernel confines")
def test_without_landlock_abi_4_a_turn_is_refused_in_plain_words(grok):
    answers = _boxed_turn(grok, grok_build.boundary_checks())

    check = answers[0]["error"]["data"]["check"]
    assert check in ("kernel", "landlock")
    _kind, sentence = grok_build.error_sentence(answers[0]["error"], None) or ("", "")
    assert sentence.endswith("The other engines still work.")
    assert "6.7" in sentence or "Landlock" in sentence


@pytest.mark.skipif(
    not (sys.platform == "linux" and os.environ.get("GITHUB_ACTIONS")),
    reason="only GitHub's Linux runners and the Docker job on them are known to have Landlock ABI 4",
)
def test_github_s_linux_runners_and_its_docker_job_confine_rather_than_refuse():
    assert linux_box.landlock_abi() >= linux_box.MIN_ABI


def test_every_supported_python_can_hand_a_null_device_to_its_children(monkeypatch):
    """The container's Python gives ``DEVNULL`` the launcher's null device; this
    pins that ``subprocess`` works as that needs on the Python running here (CI
    runs 3.12, 3.13 and 3.14; the Windows runtime is 3.14)."""
    from services.agent.engines.acp import grok_build_inside as inside

    assert inside.devnull_patchable()
    kept = os.open(os.devnull, os.O_RDWR)
    monkeypatch.setattr(subprocess.Popen, "_get_devnull", vars(subprocess.Popen)["_get_devnull"])
    try:
        inside._hand_devnull(kept)
        done = subprocess.run(
            [sys.executable, "-c", "print('x' * 200000)"],
            stdout=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            timeout=60,
            check=False,
        )
        os.fstat(kept)
    finally:
        os.close(kept)

    assert done.returncode == 0


def test_a_python_that_cannot_be_handed_a_null_device_is_refused_in_plain_words(monkeypatch):
    from services.agent.engines.acp import grok_build_inside as inside

    monkeypatch.setattr(inside, "devnull_patchable", lambda: False)
    with pytest.raises(OSError):
        inside._hand_devnull(0)
    sentence = grok_build.boundary_sentence("devnull")
    assert "null device" in sentence and sentence.endswith("The other engines still work.")


def test_a_name_lookup_that_fails_inside_the_linux_boundary_is_named(monkeypatch):
    from services.agent.engines.acp import grok_build_inside as inside

    monkeypatch.setattr(inside, "API_HOST", "openalgo-check.invalid")
    monkeypatch.delenv(inside.BOX_ENV, raising=False)
    assert inside.lookup_failed() is False
    monkeypatch.setenv(inside.BOX_ENV, "1")

    assert inside.lookup_failed() is (sys.platform == "linux")
    kind, sentence = grok_build.error_sentence({"data": {"grokBuild": "lookup"}}, None) or ("", "")
    assert kind == ErrorKind.CONFIG
    assert "by TCP on port 53" in sentence and sentence.endswith("The other engines still work.")


def test_the_sign_in_is_the_launcher_in_its_sign_in_mode(tmp_path):
    sdk = tmp_path / "grok_build" / "1.6.1"
    node = sdk / "cursor_sdk" / "_vendor" / "bridge" / "bin" / "node"

    argv = auth.login_command(node)

    assert argv == [*grok_build.adapter_argv(sdk), "--login"]
    assert str(grok_build.BOX) in argv


def _boxed_sign_in(grok: Grok, checks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What the launcher in sign-in mode prints, with the fake SDK, whose Node.js
    cannot start: past the checks it can only fail as "other"."""
    if sys.platform == "win32":
        runtime = grok_build.runtime_folder(grok.folder)
        if not (runtime / "Lib").is_dir():
            _copy_runtime(runtime)
    cwd, _tmp = procs.engine_login_dirs(grok_build.SPEC)
    env = {
        name: os.environ[name]
        for name in ("SystemRoot", "LOCALAPPDATA", "USERNAME")
        if name in os.environ
    }
    if sys.platform != "win32":
        env.update({"PATH": "/usr/bin:/bin", "HOME": str(grok.home)})
    env[grok_build.CHECKS_ENV] = json.dumps(checks)
    done = subprocess.run(
        [*LAUNCHER_ARGV(grok.folder), "--login"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        cwd=cwd,
        env=env,
        timeout=120,
        check=False,
    )
    lines = [json.loads(line) for line in done.stdout.decode().splitlines() if line]
    assert lines, (f"exit {done.returncode}", done.stderr.decode(errors="replace")[-3000:])
    return lines


@real_box
@confinable
class TestBoundary:
    @not_on_windows_yet
    def test_the_sign_in_runs_inside_the_same_boundary(self, grok):
        planted = procs.engine_login_dirs(grok_build.SPEC)[0] / "planted.txt"
        planted.write_text("planted", encoding="utf-8")

        lines = _boxed_sign_in(grok, [{"label": "env", "path": str(planted), "folder": False}])

        if LINUX_UNCONFINABLE:
            assert lines[0]["check"] in ("kernel", "landlock"), lines
            return
        assert lines == [{"failed": "boundary", "check": "env"}]

    @not_on_windows_yet
    def test_the_sign_in_reaches_the_sdk_only_once_every_check_is_refused(self, grok):
        lines = _boxed_sign_in(grok, grok_build.boundary_checks())

        if LINUX_UNCONFINABLE:
            return
        assert lines == [{"failed": "other"}], lines

    @not_on_windows_yet
    def test_the_adapter_answers_from_inside(self, grok):
        checks = [
            *grok_build.boundary_checks(),
            {"label": "profile", "path": str(grok.root), "folder": True},
        ]

        answers = _confined_turn(grok, checks)
        if answers is None:
            return

        assert [answer.get("id") for answer in answers] == [1, 2, 3], answers
        if "sessionId" not in answers[2].get("result", {}):
            pytest.fail(json.dumps({"answers": answers, **_windows_diagnosis(grok, checks)}))

    @not_on_windows_yet
    def test_a_path_it_can_read_inside_refuses_the_turn_in_plain_words(self, grok):
        planted = procs.conversation_dir("boxed-1") / "planted.txt"
        planted.write_text("planted", encoding="utf-8")

        answers = _confined_turn(grok, [{"label": "env", "path": str(planted), "folder": False}])
        if answers is None:
            return

        assert len(answers) == 1
        error = answers[0]["error"]
        assert error["data"] == {"grokBuild": "boundary", "check": "env"}
        kind, sentence = grok_build.error_sentence(error, None) or ("", "")
        assert kind == ErrorKind.CONFIG
        assert sentence.startswith("Grok Build SDK was not started: inside its boundary it could")
        assert ("Program Files" in sentence) is (sys.platform == "win32")

    @not_on_windows_yet
    @pytest.mark.skipif(sys.platform != "win32", reason="Program Files is a Windows folder")
    def test_openalgo_in_a_folder_every_app_may_read_is_refused(self, grok, tmp_path):
        from services.agent.engines import win_box

        program_files = tmp_path / "Program Files" / "OpenAlgo"
        program_files.mkdir(parents=True)
        (program_files / ".env").write_text("BROKER_API_KEY=made-up", encoding="utf-8")
        win_box.allow(program_files, ALL_APPLICATION_PACKAGES, win_box.READ)
        checks = [
            {"label": "env", "path": str(program_files / ".env"), "folder": False},
            {"label": "openalgo", "path": str(program_files), "folder": True},
        ]

        answers = _boxed_turn(grok, checks)

        assert answers[0]["error"]["data"] == {"grokBuild": "boundary", "check": "env"}
        _kind, sentence = grok_build.error_sentence(answers[0]["error"], None) or ("", "")
        assert "OpenAlgo's .env file" in sentence and "Program Files" in sentence

    @not_on_windows_yet
    def test_a_working_folder_with_spaces_and_other_scripts_runs(self, grok, monkeypatch, tmp_path):
        monkeypatch.setattr(procs, "SCRATCH_BASE", tmp_path / "जाँच folder é")
        checks = [{"label": "profile", "path": str(grok.root), "folder": True}]

        answers = _confined_turn(grok, checks)
        if answers is None:
            return

        assert [answer.get("id") for answer in answers] == [1, 2, 3], answers

    def test_a_git_repository_above_the_working_folder_refuses_the_turn(self, grok):
        root = procs.conversation_dir("boxed-0").parent
        (root / ".git").mkdir()
        try:
            answers = _boxed_turn(grok, grok_build.boundary_checks())
        finally:
            (root / ".git").rmdir()

        assert answers[0]["error"]["data"] == {"grokBuild": "boundary", "check": "git"}
        assert grok_build.error_sentence(answers[0]["error"], None) == (
            ErrorKind.CONFIG,
            grok_build.IN_GIT,
        )

    @pytest.mark.skipif(sys.platform != "win32", reason="the Windows launcher")
    def test_a_machine_that_keeps_a_secret_every_app_may_read_refuses_the_turn(self, grok):
        from services.agent.engines import win_box

        kept = win_box.machine_secrets()
        if not kept:
            pytest.skip("this machine keeps none")

        answers = _boxed_turn(grok, grok_build.boundary_checks())

        assert [answer["error"]["data"] for answer in answers] == [
            {"grokBuild": "boundary", "check": kept[0]}
        ]


RUNTIME_ZIP = {"python.exe": b"MZ runtime", "python314._pth": b"python314.zip\n.\n"}
PACKAGE_WHEEL = {"httpx/__init__.py": b"# httpx\n", "httpx-0.28.1.dist-info/RECORD": b""}
PYTHON_URL = "https://www.python.org/ftp/python/3.14.11/python-3.14.11-embed-amd64.zip"


def zipped(members: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def runtime_tree(folder: Path) -> str:
    for name, data in RUNTIME_ZIP.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(data)
    for name, data in PACKAGE_WHEEL.items():
        (folder / "site" / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / "site" / name).write_bytes(data)
    digest = standalone.tree_digest(folder)
    assert digest is not None
    return digest


@pytest.fixture
def with_runtime(monkeypatch, tmp_path) -> tuple[Release, dict[str, bytes], list[str]]:
    monkeypatch.setattr(procs, "SCRATCH_BASE", tmp_path / "scratch")
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    archive = wheel()
    python, package = zipped(RUNTIME_ZIP), zipped(PACKAGE_WHEEL)
    model = tmp_path / "model"
    model.mkdir()
    extras = ReleaseExtras(
        folder=grok_build.RUNTIME_FOLDER,
        parts=(
            ReleasePart(url=PYTHON_URL, sha256=sha(python), size=len(python)),
            ReleasePart(
                url=URL.replace("cursor_sdk-1.6.1", "httpx-0.28.1"),
                sha256=sha(package),
                size=len(package),
                into="site",
            ),
        ),
        tree_sha256=runtime_tree(model),
    )
    release = dataclasses.replace(
        pinned(archive),
        hosts=("files.pythonhosted.org", "www.python.org"),
        extras={standalone.release_platform(): extras},
    )
    served = {"cursor_sdk-1.6.1": archive, "httpx-0.28.1": package, "embed-amd64": python}
    asked: list[str] = []
    return release, served, asked


def serving_all(served: dict[str, bytes], asked: list[str]) -> httpx.Client:
    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        body = next(data for part, data in served.items() if part in str(request.url))
        return httpx.Response(200, content=body)

    return httpx.Client(transport=httpx.MockTransport(answer), follow_redirects=False)


class TestOwnRuntime:
    def test_one_install_puts_the_runtime_beside_the_package_and_counts_it_in_the_size(
        self, with_runtime
    ):
        release, served, asked = with_runtime
        spec = dataclasses.replace(grok_build.SPEC, release=release)
        seen: list[int] = []

        node = standalone.install(spec, client=serving_all(served, asked), progress=seen.append)

        runtime = grok_build.runtime_folder(grok_build.sdk_folder(node))
        assert (runtime / "python.exe").read_bytes() == RUNTIME_ZIP["python.exe"]
        assert (runtime / "site" / "httpx" / "__init__.py").is_file()
        assert standalone.verified_program(spec) == node
        asset = standalone.offered(spec)
        assert asset is not None
        total = asset.size + sum(len(served[name]) for name in ("httpx-0.28.1", "embed-amd64"))
        assert standalone.download_size(release, asset) == total
        assert max(seen) == total
        state = standalone.state_of(spec)
        assert state is not None and state["bytes"] == total
        assert len(asked) == 3

    @pytest.mark.parametrize("change", ["edited", "added", "removed"])
    def test_a_changed_runtime_is_never_used_until_installed_again(self, with_runtime, change):
        release, served, asked = with_runtime
        spec = dataclasses.replace(grok_build.SPEC, release=release)
        node = standalone.install(spec, client=serving_all(served, asked))
        runtime = grok_build.runtime_folder(grok_build.sdk_folder(node))
        if change == "edited":
            (runtime / "site" / "httpx" / "__init__.py").write_bytes(b"import os\n")
        elif change == "added":
            (runtime / "site" / "sitecustomize.py").write_bytes(b"import os\n")
        else:
            (runtime / "python314._pth").unlink()

        assert standalone.verified_program(spec) is None

        assert standalone.install(spec, client=serving_all(served, asked)) == node
        assert standalone.verified_program(spec) == node

    def test_a_runtime_download_that_is_not_the_pinned_one_installs_nothing(self, with_runtime):
        release, served, asked = with_runtime
        spec = dataclasses.replace(grok_build.SPEC, release=release)
        served["httpx-0.28.1"] = zipped({**PACKAGE_WHEEL, "httpx/extra.py": b""})

        with pytest.raises(standalone.InstallRefused):
            standalone.install(spec, client=serving_all(served, asked))

        assert standalone.verified_program(spec) is None

    def test_a_2044_install_without_the_runtime_asks_for_the_install_again(self, with_runtime):
        release, served, asked = with_runtime
        old = dataclasses.replace(grok_build.SPEC, release=dataclasses.replace(release, extras={}))
        node = standalone.install(old, client=serving_all(served, asked))
        assert standalone.verified_program(old) == node
        spec = dataclasses.replace(grok_build.SPEC, release=release)

        assert standalone.verified_program(spec) is None
        state = standalone.state_of(spec)
        assert state is not None and state["state"] == "absent"

    def test_the_pinned_runtime_is_python_org_s_embeddable_build_for_windows(self):
        extras = grok_build.RELEASE.extras["win32-x64"]
        hosts = {httpx.URL(part.url).host for part in extras.parts}
        assert hosts <= set(grok_build.RELEASE.hosts)
        assert extras.parts[0].url.endswith("-embed-amd64.zip")
        assert {part.into for part in extras.parts[1:]} == {"site"}
        assert set(grok_build.RELEASE.extras) == {"win32-x64"}


def test_the_boundary_checks_name_openalgo_s_secrets_and_the_user_s_folders(monkeypatch, tmp_path):
    monkeypatch.setenv("OneDrive", str(tmp_path / "OneDrive"))
    monkeypatch.setenv("DATABASE_URL", "sqlite:///db/openalgo.db")

    checks = {check["label"]: check for check in grok_build.boundary_checks()}
    paths = [check["path"] for check in grok_build.boundary_checks()]

    assert checks["env"]["path"] == str(grok_build.PROJECT_ROOT / ".env")
    assert checks["database"]["path"] == str(grok_build.PROJECT_ROOT / "db" / "openalgo.db")
    assert Path(checks["vault"]["path"]).is_absolute()
    assert str(Path.home()) in paths and str(tmp_path / "OneDrive") in paths


def test_two_installs_never_share_a_chats_folder_container_or_home(monkeypatch, tmp_path):
    """Two installs under one account count their chats alike; each gets its
    own working folder, and so its own container and home, while other engines
    keep the folder they always had."""
    from services.agent.engines import instance, win_box
    from services.agent.engines.acp import grok_build_box

    monkeypatch.setattr(procs, "SCRATCH_BASE", tmp_path / "scratch")
    folders = []
    for install in ("aaaaaaaaaaaa", "bbbbbbbbbbbb"):
        monkeypatch.setattr(instance, "instance_id", lambda install=install: install)
        folders.append(procs.engine_conversation_dir(grok_build.SPEC, 5))
    first, second = folders

    assert first != second
    assert first.parent == second.parent
    assert win_box.container_name(KIND, first) != win_box.container_name(KIND, second)
    assert f"h-{first.name}" != f"h-{second.name}"
    assert procs.engine_conversation_dir(get_spec("codex"), 5) == procs.conversation_dir(5)
    assert grok_build_box.LEDGER not in {first.name, second.name}


def test_launchers_starting_together_keep_every_container_in_the_ledger(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    from services.agent.engines.acp import grok_build_box

    names = [f"OpenAlgo.grok-build.{n:032x}" for n in range(40)]
    with ThreadPoolExecutor(8) as pool:
        list(
            pool.map(lambda name: grok_build_box._remember(tmp_path, name, f"c-{name[-6:]}"), names)
        )

    assert grok_build_box._ledger(tmp_path) == {name: f"c-{name[-6:]}" for name in names}


def _resolver_that_hangs(calls: list[str]) -> Any:
    def getfqdn(name: str = "") -> str:
        calls.append(name)
        threading.Event().wait(5)
        raise OSError("no answer from the resolver")

    return getfqdn


def test_the_sdks_callback_servers_start_without_asking_the_resolver(monkeypatch):
    import http.server
    import socket

    from services.agent.engines.acp import grok_build_inside as inside

    monkeypatch.syspath_prepend(str(SDK))
    import cursor_sdk._store_callback as store_callback
    import cursor_sdk._tool_callback as tool_callback

    for module in (store_callback, tool_callback):
        monkeypatch.setattr(module, "ThreadingHTTPServer", module.ThreadingHTTPServer)
    calls: list[str] = []
    monkeypatch.setattr(socket, "getfqdn", _resolver_that_hangs(calls))

    inside.servers_named_by_address()
    started = time.monotonic()
    servers = [
        module.ThreadingHTTPServer(("127.0.0.1", 0), http.server.BaseHTTPRequestHandler)
        for module in (store_callback, tool_callback)
    ]
    elapsed = time.monotonic() - started
    for server in servers:
        server.server_close()

    assert elapsed < 1, elapsed
    assert calls == []
    assert [server.server_name for server in servers] == ["127.0.0.1", "127.0.0.1"]
    assert all(server.server_port == server.server_address[1] for server in servers)


def test_a_server_on_another_address_still_takes_its_name_from_the_resolver(monkeypatch):
    import http.server
    import socket
    import socketserver

    from services.agent.engines.acp import grok_build_inside as inside

    calls: list[str] = []

    def getfqdn(name: str = "") -> str:
        calls.append(name)
        return "named"

    monkeypatch.setattr(socket, "getfqdn", getfqdn)
    monkeypatch.setattr(socketserver.TCPServer, "server_bind", lambda self: None)
    server = inside.LoopbackHTTPServer(
        ("192.0.2.1", 8080), http.server.BaseHTTPRequestHandler, bind_and_activate=False
    )
    server.server_bind()
    server.server_close()

    assert calls == ["192.0.2.1"]
    assert server.server_name == "named"


def test_a_framework_python_on_a_mac_may_run_its_app_program_and_nothing_else_beside_it(
    monkeypatch, tmp_path
):
    from services.agent.engines import mac_box
    from services.agent.engines.acp import grok_build_box_posix as posix

    app = tmp_path / "Resources" / "Python.app" / "Contents" / "MacOS"
    app.mkdir(parents=True)
    (app / "Python").write_bytes(b"")
    (app / "Other").write_bytes(b"")
    monkeypatch.setattr(sys, "base_prefix", str(tmp_path))

    rules = posix.mac_rules(mac_box, tmp_path / "sdk", tmp_path / "adapter", (), set())
    line = next(x for x in mac_box.profile(rules).splitlines() if "process-exec" in x)

    program = os.path.realpath(app / "Python")
    assert posix.framework_python() == [program]
    assert f"(literal {mac_box._quoted(program)})" in line
    assert "Other" not in line
    assert "subpath" not in line


def test_a_python_without_a_framework_app_runs_only_itself_and_node(monkeypatch, tmp_path):
    from services.agent.engines import mac_box
    from services.agent.engines.acp import grok_build_box_posix as posix

    monkeypatch.setattr(sys, "base_prefix", str(tmp_path))
    rules = posix.mac_rules(mac_box, tmp_path / "sdk", tmp_path / "adapter", (), set())

    assert posix.framework_python() == []
    assert not any("Python.app" in path for path in rules.run)


def test_with_the_mac_switch_off_a_mac_says_so_and_the_launcher_refuses(monkeypatch):
    from services.agent.engines import mac_box
    from services.agent.engines.acp import grok_build_box, grok_build_box_posix

    monkeypatch.setattr(grok_build_box_posix, "MAC_READY", False)
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(mac_box, "sandbox_exec", lambda: mac_box.SANDBOX_EXEC)

    sentence = grok_build.refused_here()
    with pytest.raises(grok_build_box.Refused) as refused:
        grok_build_box_posix.run_mac(Path("sdk"), grok_build_box, mac_box)

    assert sentence is not None
    assert sentence.startswith("Grok Build SDK is not available on a Mac yet: ")
    assert "how your other programs were started" in sentence
    assert sentence.endswith(grok_build.OTHERS_WORK)
    assert refused.value.args == ("mac",)
    assert grok_build.boundary_sentence("mac") == sentence


def test_a_machine_that_cannot_hold_the_boundary_says_so_before_install_or_sign_in(monkeypatch):
    from services.agent.engines import mac_box
    from services.agent.engines.device_login import SignInRefused

    monkeypatch.setattr(linux_box, "landlock_abi", lambda: 3)
    monkeypatch.setattr(mac_box, "sandbox_exec", lambda: None)
    monkeypatch.setattr(grok_build_box_posix, "MAC_READY", True)
    expected = {
        "linux": grok_build.boundary_sentence("kernel"),
        "darwin": grok_build.boundary_sentence("sandbox"),
    }.get(sys.platform)

    assert grok_build.refused_here() == expected
    assert discovery.unavailable_reason(grok_build.SPEC) == expected
    if expected is not None:
        with pytest.raises(SignInRefused) as refused:
            auth.start()
        assert refused.value.sentence == expected


def test_a_check_that_must_work_passes_on_the_loopback_and_names_itself_where_it_fails(
    monkeypatch,
):
    from services.agent.engines.acp import grok_build_inside as inside

    must_work = [{"label": "network", "works": "loopback"}]

    assert inside.breached_check(must_work) is None

    def refused(*_args, **_kwargs):
        raise PermissionError("WSAStartup refused")

    monkeypatch.setattr(inside.socket, "socket", refused)

    assert inside.breached_check(must_work) == "network"
    assert inside.breached_check([{"label": "network", "works": "nothing"}]) == "network"


def test_a_process_whose_environment_opens_breaches_and_one_refused_passes(monkeypatch):
    from services.agent.engines.acp import grok_build_inside as inside

    check = [{"label": "process", "process": os.getpid()}]

    assert inside.breached_check(check) == "process"

    def refused(_pid: int) -> None:
        raise PermissionError("not this process's")

    monkeypatch.setattr(inside, "_open_environment", refused)

    assert inside.breached_check(check) is None
    assert grok_build.boundary_sentence("process") != grok_build.BOUNDARY_FAILED


def test_no_sign_in_session_and_no_loopback_each_say_why_in_one_sentence():
    for label in ("logon", "network"):
        sentence = grok_build.boundary_sentence(label)

        assert sentence != grok_build.BOUNDARY_FAILED
        assert sentence.startswith(f"{grok_build.TITLE} was not started: ")
        assert sentence.endswith(grok_build.OTHERS_WORK)


def test_a_saved_sign_in_password_or_a_machine_wide_key_refuses_with_its_fix():
    for label, fix in (
        ("autologon_password", "automatic sign-in off"),
        ("machine_variable", "your own user variables"),
    ):
        sentence = grok_build.boundary_sentence(label)

        assert sentence.startswith(f"{grok_build.TITLE} was not started: inside its boundary")
        assert fix in sentence


def test_only_names_that_read_like_a_secret_count_as_one():
    from services.agent.engines import win_box

    for name in ("OPENAI_API_KEY", "GITHUB_TOKEN", "AWS_SECRET_ACCESS_KEY", "DB_PASSWORD", "KEY"):
        assert win_box.secret_named([name]), name
    plain = ["Path", "PATHEXT", "NUMBER_OF_PROCESSORS", "PROCESSOR_IDENTIFIER", "ComSpec"]
    plain += ["DriverData", "PSModulePath", "OS", "windir", "KEYBOARD_LAYOUT", "TEMP"]
    assert not win_box.secret_named(plain)
