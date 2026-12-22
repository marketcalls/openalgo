"""The operating system's boundary around an engine that must not read outside its folders.

On Windows each test makes a real AppContainer of its own, runs a system
program in it against a planted file, and removes the container again. No
test needs administrator rights or reaches the network.
"""

from __future__ import annotations

import os
import sys
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest

from services.agent.engines import win_box

windows = pytest.mark.skipif(sys.platform != "win32", reason="AppContainers are Windows only")


def test_a_folder_has_one_container_and_another_folder_another(tmp_path: Path) -> None:
    first = win_box.container_name("grok_build", tmp_path / "c-1")
    assert first == win_box.container_name("grok_build", tmp_path / "c-1")
    assert first != win_box.container_name("grok_build", tmp_path / "c-2")
    assert first != win_box.container_name("other", tmp_path / "c-1")
    assert len(first) <= win_box.MAX_NAME
    assert first.startswith("OpenAlgo.grok-build.")


@pytest.mark.skipif(sys.platform == "win32", reason="the stubs are for other systems")
def test_elsewhere_every_call_refuses() -> None:
    with pytest.raises(OSError, match="only on Windows"):
        win_box.create_container("OpenAlgo.x.y", "x")


@pytest.fixture
def container(tmp_path: Path) -> Iterator[str]:
    name = win_box.container_name("test", tmp_path / uuid.uuid4().hex)
    sid = win_box.create_container(name, "OpenAlgo test")
    try:
        yield sid
    finally:
        win_box.delete_container(name)


def _findstr(
    target: Path, sid: str, out_folder: Path, capabilities: tuple[str, ...] = ()
) -> tuple[int, str]:
    if sys.platform != "win32":
        pytest.skip("AppContainers are Windows only")
    import msvcrt

    out_path = out_folder / f"{uuid.uuid4().hex}.txt"
    with out_path.open("wb") as out:
        handle = msvcrt.get_osfhandle(out.fileno())
        os.set_handle_inheritable(handle, True)
        job = win_box.new_job(1)
        try:
            program = Path(os.environ["SystemRoot"]) / "System32" / "findstr.exe"
            started = win_box.start(
                [str(program), "/r", ".", str(target)],
                win_box.Box(sid, capabilities, job),
                env={"SystemRoot": os.environ["SystemRoot"]},
                cwd=out_folder,
                handles=(handle, handle, handle),
            )
            try:
                code = win_box.wait(started)
            finally:
                win_box.close_handle(started.handle)
        finally:
            win_box.close_handle(job)
    return code, out_path.read_text(errors="replace")


@windows
def test_a_contained_program_reads_only_where_it_was_let_in(tmp_path: Path, container: str) -> None:
    granted, outside, out = tmp_path / "granted", tmp_path / "outside", tmp_path / "out"
    for folder in (granted, outside, out):
        folder.mkdir()
    (granted / "ok.txt").write_text("granted line\n")
    (outside / "planted.txt").write_text("planted line\n")
    win_box.allow(granted, container, win_box.READ)
    win_box.allow(out, container, win_box.MODIFY)

    assert _findstr(granted / "ok.txt", container, out) == (0, "granted line\n")
    code, said = _findstr(outside / "planted.txt", container, out)
    assert code != 0
    assert "planted line" not in said


@windows
def test_a_capability_lets_every_container_holding_it_read(tmp_path: Path, container: str) -> None:
    shared, out = tmp_path / "shared", tmp_path / "out"
    shared.mkdir()
    out.mkdir()
    (shared / "program.txt").write_text("program line\n")
    capability = win_box.capability_sid(f"openAlgoTest{uuid.uuid4().hex[:8]}")
    win_box.allow(shared, capability, win_box.READ)
    win_box.allow(out, container, win_box.MODIFY)

    assert _findstr(shared / "program.txt", container, out)[0] != 0
    assert _findstr(shared / "program.txt", container, out, (capability,)) == (0, "program line\n")


@windows
def test_revoking_removes_the_containers_entry(tmp_path: Path, container: str) -> None:
    granted, out = tmp_path / "granted", tmp_path / "out"
    granted.mkdir()
    out.mkdir()
    (granted / "ok.txt").write_text("granted line\n")
    win_box.allow(granted, container, win_box.READ)
    win_box.allow(out, container, win_box.MODIFY)
    win_box.revoke(granted, container)

    assert _findstr(granted / "ok.txt", container, out)[0] != 0


@pytest.fixture(scope="module")
def runtime(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A copy of this Python without its packages, which a container may be let into."""
    import shutil

    base = Path(sys.base_prefix)
    copy = tmp_path_factory.mktemp("runtime")
    for item in base.iterdir():
        if item.is_file() and item.suffix.lower() in (".exe", ".dll"):
            shutil.copy2(item, copy / item.name)
    shutil.copytree(base / "DLLs", copy / "DLLs")
    shutil.copytree(
        base / "Lib",
        copy / "Lib",
        ignore=shutil.ignore_patterns("site-packages", "test", "tests", "idlelib", "tkinter"),
    )
    return copy


RELAY_CLIENT = """
import json, os, sys, urllib.request
sys.path.append(sys.argv[1])
import grok_build_inside as inside
relay = inside.McpRelay(os.environ[inside.PIPE_ENV])
request = urllib.request.Request(
    relay.url,
    data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).encode(),
    headers={"Authorization": "Bearer turn-token", "Content-Type": "application/json"},
    method="POST",
)
with urllib.request.urlopen(request, timeout=30) as answer:
    print(answer.status, answer.read().decode())
"""


@windows
def test_an_mcp_request_from_the_container_reaches_only_the_bridge_with_its_own_host(
    tmp_path: Path, container: str, runtime: Path
) -> None:
    if sys.platform != "win32":
        pytest.skip("AppContainers are Windows only")
    import json
    import msvcrt
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from services.agent.engines.acp import grok_build_box

    seen: list[tuple[str | None, str | None, bytes]] = []

    class Bridge(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            return

        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers.get("content-length") or 0))
            seen.append((self.headers.get("host"), self.headers.get("authorization"), body))
            data = json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"tools": []}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    bridge = ThreadingHTTPServer(("127.0.0.1", 0), Bridge)
    threading.Thread(target=bridge.serve_forever, daemon=True).start()
    port = bridge.server_address[1]
    capability = win_box.capability_sid(f"openAlgoTest{uuid.uuid4().hex[:8]}")
    code_folder = Path(grok_build_box.__file__).parent
    for folder in (runtime, code_folder):
        win_box.allow(folder, capability, win_box.READ)
    out = tmp_path / "out"
    out.mkdir()
    win_box.allow(out, container, win_box.MODIFY)
    (out / "client.py").write_text(RELAY_CLIENT)
    job = win_box.new_job(1)
    pipe = rf"\\.\pipe\openalgo-test-{uuid.uuid4().hex}"
    threading.Thread(
        target=grok_build_box._serve_pipe, args=(pipe, container, job, port), daemon=True
    ).start()

    try:
        with (out / "said.txt").open("wb") as said:
            handle = msvcrt.get_osfhandle(said.fileno())
            os.set_handle_inheritable(handle, True)
            started = win_box.start(
                [str(runtime / "python.exe"), "-I", "-B", str(out / "client.py"), str(code_folder)],
                win_box.Box(container, (capability,), job),
                env={"SystemRoot": os.environ["SystemRoot"], "OPENALGO_BOX_PIPE": pipe},
                cwd=out,
                handles=(handle, handle, handle),
            )
            try:
                assert win_box.wait(started) == 0
            finally:
                win_box.close_handle(started.handle)
    finally:
        win_box.close_handle(job)
        win_box.revoke(code_folder, capability)
        bridge.shutdown()

    assert (out / "said.txt").read_text().startswith('200 {"jsonrpc": "2.0", "id": 1')
    assert seen == [
        (
            f"127.0.0.1:{port}",
            "Bearer turn-token",
            b'{"jsonrpc": "2.0", "id": 1, "method": "tools/list"}',
        )
    ]


def _profile(name: str) -> Path:
    return Path(os.environ["LOCALAPPDATA"]) / "Packages" / name


@windows
def test_a_container_goes_with_its_folder_and_forgetting_takes_back_every_grant(
    tmp_path: Path,
) -> None:
    from services.agent.engines.acp import grok_build_box
    from services.agent.engines.win_access import read

    root = tmp_path / "root"
    kept, gone = root / "c-kept", root / "c-gone"
    sdk = tmp_path / "programs" / "1.6.1"
    for folder in (kept, gone, root / "h-c-kept", sdk):
        folder.mkdir(parents=True)
    names = {}
    for folder in (kept, gone):
        name = win_box.container_name("test", folder)
        names[folder.name] = name
        sid = win_box.create_container(name, "OpenAlgo test")
        grok_build_box._remember(root, name, folder.name)
        win_box.allow(folder, sid, win_box.MODIFY)
    win_box.allow(root / "h-c-kept", win_box.container_sid(names["c-kept"]), win_box.MODIFY)
    capability = win_box.capability_sid(grok_build_box.CAPABILITY)
    win_box.allow(sdk, capability, win_box.READ)
    try:
        import shutil

        shutil.rmtree(gone)
        grok_build_box.sweep(root)

        assert not _profile(names["c-gone"]).exists()
        assert _profile(names["c-kept"]).exists()
        assert list(grok_build_box._ledger(root)) == [names["c-kept"]]

        assert grok_build_box.forget(root, tmp_path / "programs") == []

        assert not _profile(names["c-kept"]).exists()
        kept_sid = win_box.container_sid(names["c-kept"])
        assert kept_sid not in read(kept).allowed
        assert kept_sid not in read(root / "h-c-kept").allowed
        assert capability not in read(sdk).allowed
        assert not (root / grok_build_box.LEDGER).exists()
    finally:
        for name in names.values():
            win_box.delete_container(name)


SPAWNER = """
import subprocess, sys
try:
    subprocess.run([sys.executable, "-c", "pass"], timeout=20, check=False)
except OSError as exc:
    print("refused", exc.winerror)
else:
    print("started")
"""


@windows
def test_the_job_refuses_a_process_beyond_its_limit(
    tmp_path: Path, container: str, runtime: Path
) -> None:
    if sys.platform != "win32":
        pytest.skip("AppContainers are Windows only")
    import msvcrt

    capability = win_box.capability_sid(f"openAlgoTest{uuid.uuid4().hex[:8]}")
    win_box.allow(runtime, capability, win_box.READ)
    out = tmp_path / "out"
    out.mkdir()
    win_box.allow(out, container, win_box.MODIFY)
    (out / "spawner.py").write_text(SPAWNER)
    job = win_box.new_job(1)
    try:
        with (out / "said.txt").open("wb") as said:
            handle = msvcrt.get_osfhandle(said.fileno())
            os.set_handle_inheritable(handle, True)
            started = win_box.start(
                [str(runtime / "python.exe"), "-I", "-B", str(out / "spawner.py")],
                win_box.Box(container, (capability,), job),
                env={"SystemRoot": os.environ["SystemRoot"]},
                cwd=out,
                handles=(handle, handle, handle),
            )
            try:
                assert win_box.wait(started) == 0
            finally:
                win_box.close_handle(started.handle)
    finally:
        win_box.close_handle(job)

    assert (out / "said.txt").read_text().split() == ["refused", "1816"]
