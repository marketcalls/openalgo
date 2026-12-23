"""Shared set-up for the agent engine tests: an isolated HOME, PATH and scratch root,
and the offline CLI fakes from ``test/fixtures/engines`` installed under their
real names.

No test here runs a real vendor CLI or touches the real profile: HOME,
USERPROFILE, APPDATA and LOCALAPPDATA all point into the test's own folder,
``PATH`` holds only the test's own folders (the launchers call this
interpreter by its absolute path), the system install folders are switched
off, and :func:`isolate` refuses to start any program that is not one of the
test's own launchers.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shlex
import stat
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "engines"
BIN = FIXTURES / "bin"
SHIMS = FIXTURES / "shims"
FAKE_NAMES = ("claude", "codex", "grok", "opencode", "agy")
IS_WINDOWS = os.name == "nt"

#: A product deadline in a test that is not about it. On Windows a fake starts
#: through PowerShell and then this interpreter, which a loaded CI runner has
#: taken more than the eight seconds discovery allows. A test about a deadline
#: sets its own small one and uses a fake that hangs; everything else waits for
#: the answer, bounded only by pytest's own ``--timeout=120``.
DEADLINE_NOT_UNDER_TEST_S = 60.0

_FAKE_SCRIPTS = {
    "claude": ("fake_claude.py", ()),
    "codex": ("fake_codex_app_server.py", ()),
    "grok": ("fake_acp_agent.py", ("--oa-profile=grok",)),
    "opencode": ("fake_acp_agent.py", ("--oa-profile=opencode",)),
    "agy": ("fake_acp_agent.py", ("--oa-profile=antigravity",)),
}


#: Windows PowerShell 5.1 drops an empty argument when it calls a native
#: program, so ``--tools ""`` would reach a fake as ``--tools`` alone; passed
#: as ``'""'`` it arrives as the empty string. It also passes an argument's
#: double quotes through unescaped, so the program's C runtime takes them as
#: grouping and drops them: ``-c web_search="disabled"`` would arrive as
#: ``web_search=disabled``. Escaped as ``\"`` they arrive whole.
_PS_KEEP_EMPTY_ARGS = (
    "$a = @($args | ForEach-Object { if ($_ -eq '') { '\"\"' } else { $_ -replace '\"', '\\\"' } })"
)


#: Set to 1 by CI alone: the tests that start a real box, a real Windows
#: container or the real Grok Build package run only there.
REAL_BOX_ENV = "OPENALGO_REAL_BOX_TESTS"


def real_box_tests_run() -> bool:
    """True where the real-box tests run; on GitHub without the variable, an
    error, so that CI never skips them by mistake."""
    if os.environ.get(REAL_BOX_ENV) == "1":
        return True
    if os.environ.get("GITHUB_ACTIONS") == "true":
        raise RuntimeError(f"CI runs the real-box tests: set {REAL_BOX_ENV}=1")
    return False


real_box = pytest.mark.skipif(
    not real_box_tests_run(), reason=f"real boxes start only where {REAL_BOX_ENV}=1 (CI)"
)


def write_launcher(bin_dir: Path, name: str, script: str, args: tuple[str, ...] = ()) -> Path:
    """A launcher called ``name`` in ``bin_dir`` that runs a fixture script with this
    interpreter: an ``sh`` script on POSIX, a ``.cmd`` and ``.ps1`` pair on Windows,
    in the same shape as the committed ``bin/`` launchers."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    target = FIXTURES / script
    if IS_WINDOWS:
        cmd = (BIN / "claude.cmd").read_bytes().replace(b"claude.ps1", f"{name}.ps1".encode())
        (bin_dir / f"{name}.cmd").write_bytes(cmd)
        quoted = " ".join([f"'{sys.executable}'", f"'{target}'", *(f"'{a}'" for a in args)])
        (bin_dir / f"{name}.ps1").write_text(
            f"{_PS_KEEP_EMPTY_ARGS}\r\n& {quoted} @a\r\nexit $LASTEXITCODE\r\n", encoding="utf-8"
        )
        return bin_dir / f"{name}.cmd"
    words = shlex.join([sys.executable, str(target), *args])
    path = bin_dir / name
    path.write_text(f'#!/bin/sh\nexec {words} "$@"\n', encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def install_fakes(bin_dir: Path, names=FAKE_NAMES) -> Path:
    """Launchers for the engine fakes in ``names``, so a test controls which CLIs exist."""
    for name in names:
        script, args = _FAKE_SCRIPTS[name]
        write_launcher(bin_dir, name, script, args)
    return bin_dir


def launcher(bin_dir: Path, name: str) -> Path:
    """The file discovery should find for ``name`` in ``bin_dir``."""
    return bin_dir / (f"{name}.cmd" if IS_WINDOWS else name)


def set_knobs(home: Path, cli: str, **knobs) -> None:
    folder = home / ".oa-fake"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{cli}.json").write_text(json.dumps(knobs), encoding="utf-8")


def finished_lines(path: Path) -> list[Any]:
    """The JSON lines a process has finished writing to ``path``: a line still
    being written has no newline yet and is left for the next read. A finished
    line that is not JSON raises."""
    if not path.exists():
        return []
    data = path.read_bytes()
    finished = data[: data.rfind(b"\n") + 1].decode("utf-8")
    return [json.loads(line) for line in finished.splitlines() if line]


def calls(home: Path, cli: str) -> list[dict]:
    return finished_lines(home / ".oa-fake" / f"{cli}-calls.jsonl")


def sample_env_names() -> set[str]:
    """Every key name ``.sample.env`` defines. Names only; no value is read."""
    sample = Path(__file__).resolve().parent.parent / ".sample.env"
    names = set()
    for line in sample.read_text(encoding="utf-8").splitlines():
        match = re.match(r"\s*([A-Za-z_][A-Za-z0-9_]*)\s*=", line)
        if match:
            names.add(match.group(1))
    return names


#: Provider keys and switches no child may see, whatever the engine.
PROVIDER_KEYS = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "CLAUDE_CODE_OAUTH_TOKEN",
    "CLAUDE_CODE_USE_BEDROCK",
    "OPENAI_API_KEY",
    "CODEX_API_KEY",
    "OPENAI_BASE_URL",
    "XAI_API_KEY",
    "AWS_SECRET_ACCESS_KEY",
)


def engine_sign_in_script() -> ModuleType:
    """``scripts/engine_sign_in_command.py``, which ``install-docker.sh`` runs in the container."""
    import importlib.util

    path = FIXTURES.parents[2] / "scripts" / "engine_sign_in_command.py"
    loaded = importlib.util.spec_from_file_location("engine_sign_in_command_under_test", path)
    assert loaded is not None and loaded.loader is not None
    module = importlib.util.module_from_spec(loaded)
    loaded.loader.exec_module(module)
    return module


#: This install's engine name in a test (``services.agent.engines.instance``).
TEST_INSTANCE = "0a1b2c3d4e5f"


@dataclass
class Isolated:
    root: Path
    home: Path
    bin: Path
    scratch: Path
    #: argv of every child the code under test tried to start that was not a
    #: launcher of this test or a fixture; each was refused before it started.
    foreign: list[list[str]] = field(default_factory=list)


def _norm(path: str) -> str:
    return os.path.normcase(os.path.normpath(path))


def _is_fixture_child(argv: list[str], purpose: str, roots: tuple[str, ...]) -> bool:
    if purpose == "kill":
        return True
    for word in argv:
        if not os.path.isabs(word):
            continue
        target = _norm(word)
        if any(target == root or target.startswith(root + os.sep) for root in roots):
            return True
    return False


def guard_children(monkeypatch, root: Path) -> list[list[str]]:
    """Refuse every child that is not a launcher under ``root`` or a fixture.

    A refused child raises FileNotFoundError, as a missing program would, so
    the code under test carries on and a real vendor CLI on the machine never
    runs. Returns the list the refused argvs are recorded in.
    """
    from services.agent.engines import procs

    roots = (_norm(str(root)), _norm(str(FIXTURES)))
    foreign: list[list[str]] = []
    real_spawn = procs.spawn

    def spawn(argv, **kwargs):
        args = list(argv)
        if not _is_fixture_child(args, kwargs.get("purpose", ""), roots):
            foreign.append(args)
            raise FileNotFoundError(args[0] if args else "")
        return real_spawn(args, **kwargs)

    monkeypatch.setattr(procs, "spawn", spawn)
    return foreign


def settle_engine_checks(timeout: float = 60.0) -> None:
    """Wait for every engine check an earlier test left on the ``engine-probe`` thread.

    Clearing discovery does not stop a check already queued or running, and
    one that ends after the clear publishes the earlier test's programs as
    this test's.
    """
    from services.agent.engines import discovery, procs

    ran = threading.Event()
    procs.probe_worker.submit(ran.set)
    assert ran.wait(timeout), "an earlier engine check is still running"
    assert discovery.wait_for_refresh(timeout), "an earlier engine check is still running"


def isolate(
    monkeypatch, tmp_path: Path, *, fakes=FAKE_NAMES, extra_path: tuple[Path, ...] = ()
) -> Isolated:
    """Point every home and search variable into ``tmp_path``, reset discovery and
    what the safety Test and its automatic run after an update remember, and lift
    the version, status and model-list deadlines out of the way of a slow start."""
    from services.agent.engines import (
        confinement,
        discovery,
        instance,
        models,
        procs,
        retest,
        status,
    )
    from services.agent.engines.acp import sessions

    home = tmp_path / "home"
    home.mkdir()
    bin_dir = install_fakes(tmp_path / "bin", fakes)
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(home))
    monkeypatch.setenv("APPDATA", str(home / "AppData" / "Roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(home / "AppData" / "Local"))
    for name in (
        "SHELL",
        "CLAUDE_CONFIG_DIR",
        "CODEX_HOME",
        "GROK_HOME",
        "INVOCATION_ID",
        "XDG_CONFIG_HOME",
        "XDG_DATA_HOME",
        "XDG_CACHE_HOME",
        "XDG_STATE_HOME",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PATH", os.pathsep.join([str(bin_dir), *(str(p) for p in extra_path)]))
    monkeypatch.setattr(discovery, "SYSTEM_FOLDERS", ())
    monkeypatch.setattr(sessions, "after_check", lambda _states: None)
    monkeypatch.setattr(sessions, "_live", set())
    monkeypatch.setattr(sessions, "_held", {})
    monkeypatch.setattr(sessions, "_tries", {})
    monkeypatch.setattr(sessions, "SETTLE_TIMEOUT_S", DEADLINE_NOT_UNDER_TEST_S)
    monkeypatch.setattr(procs, "SCRATCH_BASE", scratch)
    monkeypatch.setattr(instance, "_known", TEST_INSTANCE)
    monkeypatch.setattr(discovery, "VERSION_TIMEOUT_S", DEADLINE_NOT_UNDER_TEST_S)
    monkeypatch.setattr(status, "STATUS_TIMEOUT_S", DEADLINE_NOT_UNDER_TEST_S)
    monkeypatch.setattr(models, "MODELS_TIMEOUT_S", DEADLINE_NOT_UNDER_TEST_S)
    foreign = guard_children(monkeypatch, tmp_path)
    settle_engine_checks()
    discovery.reset_state()
    retest.reset_state()
    confinement.reset_tested()
    return Isolated(root=tmp_path, home=home, bin=bin_dir, scratch=scratch, foreign=foreign)


def scratch_agent_db(monkeypatch, tmp_path: Path):
    """Every agent table in a scratch SQLite file, as ``agent_db``'s session.

    Returns:
        ``(session, cleanup)``.
    """
    from sqlalchemy import create_engine
    from sqlalchemy.orm import scoped_session, sessionmaker
    from sqlalchemy.pool import NullPool

    from database import agent_db
    from services.agent import settings as agent_settings
    from services.agent.engines import keys as engine_keys

    engine = create_engine(f"sqlite:///{(tmp_path / 'agent.db').as_posix()}", poolclass=NullPool)
    agent_db.Base.metadata.create_all(engine)
    session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
    monkeypatch.setattr(agent_db, "db_session", session)
    monkeypatch.setattr(agent_db, "engine", engine)
    agent_settings.invalidate_cache()
    engine_keys.forget()
    agent_db.clear_agent_cache()

    def cleanup() -> None:
        delivery = sys.modules.get("services.agent.report_delivery")
        if delivery is not None:
            delivery.forget_waiting()
        agent_settings.invalidate_cache()
        agent_db.clear_agent_cache()
        session.remove()
        engine.dispose()

    return session, cleanup


def agent_app():
    """A Flask app with the agent blueprint and a stub ``auth.login`` for its redirect."""
    from flask import Blueprint, Flask

    import blueprints.agent as agent_routes

    app = Flask(__name__)
    app.config.update(TESTING=True, SECRET_KEY="agent-engines-tests", WTF_CSRF_ENABLED=False)
    app.register_blueprint(agent_routes.agent_bp)
    auth_stub = Blueprint("auth", __name__)
    auth_stub.add_url_rule("/login", "login", lambda: "login")
    app.register_blueprint(auth_stub)
    return app


def signed_in(app, user: str):
    """A test client whose session cookie is signed in as ``user``, stamped with the real
    clock; only under the ``rollover_half_a_day_away`` fixture, so the daily session
    rollover cannot end the sign-in partway through a test."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    if "SESSION_EXPIRY_TIME" not in os.environ:
        raise RuntimeError("Sign in under the rollover_half_a_day_away fixture")
    client = app.test_client()
    with client.session_transaction() as cookie:
        cookie["logged_in"] = True
        cookie["user"] = user
        cookie["login_time"] = datetime.now(ZoneInfo("Asia/Kolkata")).isoformat()
    return client


def bound_marker_walk(monkeypatch, stop: Path) -> None:
    """Stop the project-marker walk at ``stop``: the folders above a pytest
    temporary folder belong to the person running the tests."""
    from services.agent.engines import procs

    stop_at = Path(os.path.normcase(str(stop)))

    def walk(folder):
        for candidate in (folder, *folder.parents):
            yield candidate
            if Path(os.path.normcase(str(candidate))) == stop_at:
                return

    monkeypatch.setattr(procs, "_ancestor_dirs", walk)


#: BUILTIN\Users: every account that signs in to the machine is in it, as Codex's
#: Windows sandbox accounts are in the group it lets into AppData.
STRANGER_SID = "S-1-5-32-545"


def let_in(path: Path, sid: str = STRANGER_SID, *, passed_down: bool = False) -> None:
    """Windows: let ``sid`` read ``path`` (icacls), and with ``passed_down`` what is made
    in it later too."""
    rights = "(OI)(CI)(RX)" if passed_down else "(RX)"
    subprocess.run(
        ["icacls", str(path), "/grant", f"*{sid}:{rights}"], check=True, capture_output=True
    )


def lists_out_of_reach(path: Path) -> None:
    """Windows: a folder whose list this process may not change, though it may read and
    write what the folder holds: modify for its owner, which takes away the owner's
    right to change the list (OWNER RIGHTS), full control for SYSTEM, and read for
    the stranger, each passed down (icacls)."""
    subprocess.run(
        [
            "icacls",
            str(path),
            "/inheritance:r",
            "/grant:r",
            "*S-1-3-4:(OI)(CI)(M)",
            "*S-1-5-18:(OI)(CI)(F)",
            f"*{STRANGER_SID}:(OI)(CI)(RX)",
        ],
        check=True,
        capture_output=True,
    )


def take_from_parent(path: Path) -> None:
    """Windows: let ``path`` take its parent's entries again, as a folder made under
    ``%LOCALAPPDATA%`` does (icacls)."""
    subprocess.run(["icacls", str(path), "/inheritance:e"], check=True, capture_output=True)


def _as_sid(account: str) -> str:
    """Windows: an SDDL account, a SID or an alias such as ``SY``, ``BU`` or ``LA`` (the
    built-in Administrator, which a CI runner can run as), as a SID string."""
    import ctypes
    from ctypes import wintypes

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    binary = ctypes.c_void_p()
    text = wintypes.LPWSTR()
    if not advapi32.ConvertStringSidToSidW(wintypes.LPCWSTR(account), ctypes.byref(binary)):
        raise OSError(ctypes.get_last_error(), f"not an SDDL account: {account}")
    try:
        if not advapi32.ConvertSidToStringSidW(binary, ctypes.byref(text)):
            raise OSError(ctypes.get_last_error(), "ConvertSidToStringSidW")
        found = str(text.value)
        kernel32.LocalFree(ctypes.cast(text, ctypes.c_void_p))
        return found
    finally:
        kernel32.LocalFree(binary)


def access_entries(path: Path, spare: Path) -> tuple[bool, set[str]]:
    """Windows: whether ``path``'s access list is its own, and the SID of each entry, as
    icacls saves them, read without OpenAlgo's own reader. ``spare`` is a folder for
    icacls's file."""
    saved = spare / f"acl-{secrets.token_hex(4)}.txt"
    subprocess.run(["icacls", str(path), "/save", str(saved)], check=True, capture_output=True)
    sddl = saved.read_bytes().decode("utf-16-le").splitlines()[1]
    saved.unlink()
    dacl = sddl[sddl.index("D:") + 2 :]
    flags = dacl.split("(", 1)[0]
    entries = re.findall(r"\(([^()]*)\)", dacl)
    return "P" in flags, {_as_sid(entry.split(";")[5]) for entry in entries}


SYSTEM_SID = "S-1-5-18"


def my_sid() -> str:
    """Windows: this account's SID, as ``whoami`` says it."""
    found = subprocess.run(
        ["whoami", "/user", "/fo", "csv", "/nh"], check=True, capture_output=True, text=True
    )
    return found.stdout.strip().rsplit(",", 1)[-1].strip('"')


def confine(kind: str = "claude_code") -> str:
    """Save ``kind`` as having passed the safety Test for the program discovery found.

    For tests about something other than the Test itself. Returns the fingerprint.
    """
    from database import agent_engines_db
    from services.agent.engines import confinement

    fingerprint = confinement.current_fingerprint(kind)
    assert fingerprint is not None, f"{kind} has no program to fingerprint"
    assert agent_engines_db.record_confined(kind, fingerprint)
    return fingerprint


def its_default_row(kind: str = "claude_code") -> dict:
    """The model row of ``kind``'s own default, which switching it on for chats adds."""
    from database import agent_db
    from services.agent.engines import chat as engine_chat

    name = engine_chat.EngineModelName(kind, None).model_name
    (row,) = [
        found
        for found in agent_db.list_models()
        if found["provider_kind"] == agent_db.ENGINE_PROVIDER_KIND and found["model_name"] == name
    ]
    return row


def statuses_of(frames) -> list[tuple[str, str]]:
    """The ``(phrase, step)`` a turn's frames show on its live line, a second apart."""
    from services.agent.live_status import TurnStatus

    seconds = iter(range(1, 1_000_000))
    status = TurnStatus(1, clock=lambda: float(next(seconds)), publish=lambda *_: None)
    said = []
    for frame in frames:
        chunk = status.observe(frame)
        if chunk is not None:
            payload = json.loads(chunk[len("data: ") :])
            said.append((payload["phrase"], payload["step"]))
    return said


def wait_until(predicate, timeout: float = 30.0, poll: float = 0.05) -> bool:
    import time

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(poll)
    return bool(predicate())


#: The one item ``make_picture`` in :func:`drawing_toolkit` shows.
PICTURE = {
    "id": "p" * 22,
    "kind": "image",
    "mime": "image/png",
    "alt": "A cat",
    "state": "ready",
    "url": f"/agent/api/media/1/{'p' * 22}",
    "bytes": 68,
}


def refusing_toolkit(said):
    """A stand-in for the ``viz`` toolkit whose ``refuse_stub`` returns ``said``, as
    the toolkit that refused a call returned it."""
    from services.agent.tools.base import OpenAlgoToolkit

    class Refusing(OpenAlgoToolkit):
        def __init__(self, context):
            super().__init__(context, name="viz", tools=[self.refuse_stub])

        def refuse_stub(self, symbol: str) -> str:
            """Refuse a stub order.

            Args:
                symbol: The symbol.
            """
            return said

    return Refusing


def decline_when_asked(timeout: float = 30.0) -> threading.Thread:
    """Declines, as the trader would from the card, the first approval a call opens."""
    from services.agent.engines import approvals

    def decline() -> None:
        if wait_until(lambda: bool(approvals.pending()), timeout):
            (waiting,) = approvals.pending()
            approvals.answer(
                waiting.run_id, waiting.request_id, user_id=waiting.user_id, allow=False
            )

    thread = threading.Thread(target=decline, name="trader-declines", daemon=True)
    thread.start()
    return thread


def asking_session():
    """A bridge session for conversation 1 whose orders wait for the trader. Use
    with ``test_agent_engines_approvals``'s ``switches`` and ``placed``."""
    from services.agent.engines import bridge_host
    from services.agent.tools import ToolContext

    return bridge_host.open_session(
        ToolContext(
            api_key="k",
            conversation_id=1,
            user_id="trader",
            trading_enabled=True,
            web_search_enabled=False,
        ),
        ask_trader=True,
    )


def drawing_toolkit(drawn=None, hold=None):
    """A stand-in for the ``viz`` toolkit: ``plot_stub`` draws a chart (for the
    symbol ``SLOW`` it then sets the event ``drawn`` and waits for ``hold``), and
    ``make_picture`` shows :data:`PICTURE`."""
    from services.agent.frames import Media
    from services.agent.tools.base import OpenAlgoToolkit
    from services.agent.viz_sink import emit, emit_frame, sink_of

    class Drawing(OpenAlgoToolkit):
        def __init__(self, context):
            self._sink = sink_of(context)
            super().__init__(context, name="viz", tools=[self.plot_stub, self.make_picture])

        def plot_stub(self, symbol: str) -> str:
            """Draw a stub chart.

            Args:
                symbol: The symbol.
            """
            emit(self._sink, tool="plot_stub", kind="candles", spec={"s": symbol}, title=symbol)
            if symbol == "SLOW":
                drawn.set()
                assert hold.wait(30)
            return "Drew it."

        def make_picture(self, prompt: str) -> str:
            """Make a stub picture.

            Args:
                prompt: What to draw.
            """
            emit_frame(self._sink, tool="make_picture", frame=Media(items=(PICTURE,)))
            return "Made it."

    return Drawing
