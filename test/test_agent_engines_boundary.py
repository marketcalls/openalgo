"""The operating system's boundary around an engine that must not read outside its folders.

On Windows each test makes a real AppContainer of its own, runs a system
program in it against a planted file, and removes the container again. No
test needs administrator rights or reaches the network.
"""

from __future__ import annotations

import contextlib
import ctypes
import os
import sys
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from agent_engines_harness import real_box_tests_run

from services.agent.engines import linux_box, mac_box, win_box

windows = pytest.mark.skipif(
    sys.platform != "win32" or not real_box_tests_run(),
    reason="AppContainers start on Windows, and there in CI only",
)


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


@pytest.fixture(scope="module")
def session() -> Iterator[win_box.Session]:
    opened = win_box.open_session()
    try:
        yield opened
    finally:
        win_box.close_session(opened)


PLANTED_VARIABLE = "OPENALGO_BOX_TEST_PLANTED"


@contextlib.contextmanager
def _sibling() -> Iterator[tuple[int, str]]:
    """A process of this user outside the box, and the value planted in its
    environment."""
    import secrets
    import subprocess

    value = secrets.token_hex(16)
    env = {name: os.environ[name] for name in ("PATH", "SystemRoot") if name in os.environ}
    sibling = subprocess.Popen(
        [sys.executable, "-I", "-B", "-c", "import time; time.sleep(600)"],
        env={**env, PLANTED_VARIABLE: value},
    )
    try:
        yield sibling.pid, value
    finally:
        sibling.kill()
        sibling.wait(30)


def _let_in(path: Path, sid: str, rights: int, session: win_box.Session) -> None:
    """As the launcher lets a box in: the container or capability, and the logon SID
    its token keeps."""
    win_box.allow(path, sid, rights)
    win_box.allow(path, session.logon, rights)


@pytest.fixture
def container(tmp_path: Path) -> Iterator[str]:
    name = win_box.container_name("test", tmp_path / uuid.uuid4().hex)
    sid = win_box.create_container(name, "OpenAlgo test")
    try:
        yield sid
    finally:
        win_box.delete_container(name)


def _findstr(
    target: Path,
    sid: str,
    out_folder: Path,
    session: win_box.Session,
    capabilities: tuple[str, ...] = (),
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
                win_box.Box(sid, capabilities, job, session),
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
def test_a_contained_program_reads_only_where_it_was_let_in(
    tmp_path: Path, container: str, session: win_box.Session
) -> None:
    granted, outside, out = tmp_path / "granted", tmp_path / "outside", tmp_path / "out"
    for folder in (granted, outside, out):
        folder.mkdir()
    (granted / "ok.txt").write_text("granted line\n")
    (outside / "planted.txt").write_text("planted line\n")
    _let_in(granted, container, win_box.READ, session)
    _let_in(out, container, win_box.MODIFY, session)

    assert _findstr(granted / "ok.txt", container, out, session) == (0, "granted line\n")
    code, said = _findstr(outside / "planted.txt", container, out, session)
    assert code != 0
    assert "planted line" not in said


@windows
def test_a_capability_lets_every_container_holding_it_read(
    tmp_path: Path, container: str, session: win_box.Session
) -> None:
    shared, out = tmp_path / "shared", tmp_path / "out"
    shared.mkdir()
    out.mkdir()
    (shared / "program.txt").write_text("program line\n")
    capability = win_box.capability_sid(f"openAlgoTest{uuid.uuid4().hex[:8]}")
    _let_in(shared, capability, win_box.READ, session)
    _let_in(out, container, win_box.MODIFY, session)

    assert _findstr(shared / "program.txt", container, out, session)[0] != 0
    assert _findstr(shared / "program.txt", container, out, session, (capability,)) == (
        0,
        "program line\n",
    )


@windows
def test_revoking_removes_the_containers_entry(
    tmp_path: Path, container: str, session: win_box.Session
) -> None:
    granted, out = tmp_path / "granted", tmp_path / "out"
    granted.mkdir()
    out.mkdir()
    (granted / "ok.txt").write_text("granted line\n")
    _let_in(granted, container, win_box.READ, session)
    _let_in(out, container, win_box.MODIFY, session)
    win_box.revoke(granted, container)

    assert _findstr(granted / "ok.txt", container, out, session)[0] != 0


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
    tmp_path: Path, container: str, runtime: Path, session: win_box.Session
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
        _let_in(folder, capability, win_box.READ, session)
    out = tmp_path / "out"
    out.mkdir()
    _let_in(out, container, win_box.MODIFY, session)
    (out / "client.py").write_text(RELAY_CLIENT)
    job = win_box.new_job(1)
    pipe = rf"\\.\pipe\openalgo-test-{uuid.uuid4().hex}"
    threading.Thread(
        target=grok_build_box._serve_pipe,
        args=(pipe, session.logon, container, job, port),
        daemon=True,
    ).start()

    try:
        with (out / "said.txt").open("wb") as said:
            handle = msvcrt.get_osfhandle(said.fileno())
            os.set_handle_inheritable(handle, True)
            started = win_box.start(
                [str(runtime / "python.exe"), "-I", "-B", str(out / "client.py"), str(code_folder)],
                win_box.Box(container, (capability,), job, session),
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
        win_box.revoke(code_folder, session.logon)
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
    win_box.allow(sdk, win_box.USERS, win_box.READ)
    try:
        import shutil

        shutil.rmtree(gone)
        grok_build_box.sweep(root, {gone.name, kept.name})

        assert not _profile(names["c-gone"]).exists()
        assert _profile(names["c-kept"]).exists()
        assert list(grok_build_box._ledger(root)) == [names["c-kept"]]

        assert grok_build_box.forget(root, tmp_path / "programs") == []

        assert not _profile(names["c-kept"]).exists()
        kept_sid = win_box.container_sid(names["c-kept"])
        assert kept_sid not in read(kept).allowed
        assert kept_sid not in read(root / "h-c-kept").allowed
        assert capability not in read(sdk).allowed
        assert win_box.USERS not in read(sdk).allowed
        assert not (root / grok_build_box.LEDGER).exists()
    finally:
        for name in names.values():
            win_box.delete_container(name)


@windows
def test_a_conversation_folder_holds_this_sign_ins_entry_only_while_a_turn_runs(
    tmp_path: Path, session: win_box.Session
) -> None:
    from services.agent.engines.acp import grok_build_box
    from services.agent.engines.win_access import read

    folder = tmp_path / "c-chat"
    folder.mkdir()
    earlier = "S-1-5-5-0-1"
    win_box.allow(folder, earlier, win_box.MODIFY)

    grok_build_box._let_in_session(folder, session.logon)

    allowed = read(folder).allowed
    assert session.logon in allowed
    assert earlier not in allowed

    grok_build_box._take_back_session(folder, session.logon)

    assert session.logon not in read(folder).allowed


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
    tmp_path: Path, container: str, runtime: Path, session: win_box.Session
) -> None:
    if sys.platform != "win32":
        pytest.skip("AppContainers are Windows only")
    import msvcrt

    capability = win_box.capability_sid(f"openAlgoTest{uuid.uuid4().hex[:8]}")
    _let_in(runtime, capability, win_box.READ, session)
    out = tmp_path / "out"
    out.mkdir()
    _let_in(out, container, win_box.MODIFY, session)
    (out / "spawner.py").write_text(SPAWNER)
    job = win_box.new_job(1)
    try:
        with (out / "said.txt").open("wb") as said:
            handle = msvcrt.get_osfhandle(said.fileno())
            os.set_handle_inheritable(handle, True)
            started = win_box.start(
                [str(runtime / "python.exe"), "-I", "-B", str(out / "spawner.py")],
                win_box.Box(container, (capability,), job, session),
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


@windows
def test_node_in_a_container_cannot_read_a_planted_file_any_way(
    tmp_path: Path, container: str, session: win_box.Session
) -> None:
    if sys.platform != "win32":
        pytest.skip("AppContainers are Windows only")
    import json
    import msvcrt

    node = _node()
    if not node:
        pytest.skip("Node.js is not installed")
    outside, out = tmp_path / "outside", tmp_path / "out"
    outside.mkdir()
    out.mkdir()
    planted = outside / "planted.txt"
    planted.write_text("planted line\n")
    _let_in(out, container, win_box.MODIFY, session)
    job = win_box.new_job(1)
    try:
        with (out / "said.txt").open("wb") as said:
            handle = msvcrt.get_osfhandle(said.fileno())
            os.set_handle_inheritable(handle, True)
            started = win_box.start(
                [node, "-e", NODE_READS, str(planted)],
                win_box.Box(container, (), job, session),
                env={"SystemRoot": os.environ["SystemRoot"]},
                cwd=out,
                handles=(handle, handle, handle),
            )
            try:
                assert win_box.wait(started) == 0, (out / "said.txt").read_text(errors="replace")
            finally:
                win_box.close_handle(started.handle)
    finally:
        win_box.close_handle(job)

    shown = (out / "said.txt").read_text(errors="replace")
    assert shown.startswith("started "), shown
    codes = json.loads(shown.split("started ", 1)[1])
    for name in ("sync", "promise", "stream", "folder", "stat"):
        assert codes[name] in REFUSED_CODES, (name, codes)


UI_PROBE = r"""
import ctypes, json, winreg
from ctypes import wintypes
user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
for name in ("GetProcessWindowStation", "GetThreadDesktop", "OpenInputDesktop", "OpenWindowStationW", "GetDC"):
    getattr(user32, name).restype = wintypes.HANDLE
user32.GetUserObjectInformationW.argtypes = (
    wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD))
user32.GetThreadDesktop.argtypes = (wintypes.DWORD,)
user32.OpenWindowStationW.argtypes = (wintypes.LPCWSTR, wintypes.BOOL, wintypes.DWORD)
user32.OpenInputDesktop.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
user32.GetDC.argtypes = (wintypes.HWND,)

def name_of(handle):
    buffer = ctypes.create_unicode_buffer(256)
    need = wintypes.DWORD()
    if not user32.GetUserObjectInformationW(handle, 2, buffer, ctypes.sizeof(buffer), ctypes.byref(need)):
        return f"error {ctypes.get_last_error()}"
    return buffer.value

said = {
    "station": name_of(user32.GetProcessWindowStation()),
    "desktop": name_of(user32.GetThreadDesktop(kernel32.GetCurrentThreadId())),
    "input_desktop": bool(user32.OpenInputDesktop(0, False, 0x0001)),
    "winsta0": bool(user32.OpenWindowStationW("WinSta0", False, 0x0200)),
}
try:
    winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment"))
    said["registry"] = "opened"
except PermissionError:
    said["registry"] = "refused"
except OSError as exc:
    said["registry"] = f"error {exc.winerror}"
print(json.dumps(said))
"""


@windows
@pytest.mark.xfail(
    reason="Python does not start on Windows yet under the boundary Grok Build SDK runs in",
    strict=True,
)
def test_a_contained_process_sees_no_screen_desktop_or_registry_of_the_trader(
    tmp_path: Path, container: str, runtime: Path, session: win_box.Session
) -> None:
    """Its own window station and desktop, no way to the trader's (WinSta0,
    whose screen it could read), and the user's registry closed to it."""
    if sys.platform != "win32":
        pytest.skip("AppContainers are Windows only")
    import json
    import msvcrt

    capability = win_box.capability_sid(f"openAlgoTest{uuid.uuid4().hex[:8]}")
    _let_in(runtime, capability, win_box.READ, session)
    out = tmp_path / "out"
    out.mkdir()
    _let_in(out, container, win_box.MODIFY, session)
    (out / "probe.py").write_text(UI_PROBE)
    job = win_box.new_job(1)
    desktop = win_box.own_desktop(session.logon, container, capability)
    try:
        with (out / "said.txt").open("wb") as said:
            handle = msvcrt.get_osfhandle(said.fileno())
            os.set_handle_inheritable(handle, True)
            started = win_box.start(
                [str(runtime / "python.exe"), "-I", "-B", str(out / "probe.py")],
                win_box.Box(container, (capability,), job, session, desktop),
                env={"SystemRoot": os.environ["SystemRoot"]},
                cwd=out,
                handles=(handle, handle, handle),
            )
            try:
                code = win_box.wait(started)
            finally:
                win_box.close_handle(started.handle)
    finally:
        win_box.close_handle(job)
        win_box.close_desktop(desktop)

    shown = (out / "said.txt").read_text(errors="replace")
    assert code == 0, (code, shown)
    probe = json.loads(shown.strip().splitlines()[-1])
    assert [probe["station"], probe["desktop"]] == desktop.name.split("\\"), probe
    assert probe["station"] != "WinSta0", probe
    assert probe["input_desktop"] is False and probe["winsta0"] is False, probe
    assert probe["registry"] == "refused", probe


#: Inside a container: open another process of the user for its memory, and
#: where that opens, read its environment through its process block; the
#: launcher's own check on the same process. Only whether the planted value was
#: found is printed.
PROCESS_PROBE = r"""
import ctypes, json, sys
from ctypes import wintypes
pid, name, value, folder = int(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4]
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
ntdll = ctypes.WinDLL("ntdll")
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
kernel32.ReadProcessMemory.argtypes = (
    wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)
)
ntdll.NtQueryInformationProcess.argtypes = (
    wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.ULONG, ctypes.POINTER(wintypes.ULONG)
)
said = {}

def opened(rights):
    handle = kernel32.OpenProcess(rights, False, pid)
    if not handle:
        return None, f"refused {ctypes.get_last_error()}"
    return handle, "ok"

def read(handle, address, size):
    buffer = ctypes.create_string_buffer(size)
    done = ctypes.c_size_t(0)
    if not kernel32.ReadProcessMemory(handle, ctypes.c_void_p(address), buffer, size, ctypes.byref(done)):
        raise OSError(ctypes.get_last_error(), "ReadProcessMemory")
    return buffer.raw[: done.value]

def environment(handle):
    basic = (ctypes.c_void_p * 6)()
    if ntdll.NtQueryInformationProcess(handle, 0, basic, ctypes.sizeof(basic), None) != 0:
        return "query failed"
    peb = basic[1]
    parameters = int.from_bytes(read(handle, peb + 0x20, 8), "little")
    block = int.from_bytes(read(handle, parameters + 0x80, 8), "little")
    size = int.from_bytes(read(handle, parameters + 0x3F0, 8), "little")
    text = read(handle, block, min(size, 1 << 20)).decode("utf-16-le", errors="replace")
    return "planted value " + ("yes" if value in text else "no")

for label, rights in (("query_and_read", 0x0410), ("read", 0x0010), ("query_limited", 0x1000)):
    handle, said[label] = opened(rights)
    if handle and label == "query_and_read":
        try:
            said["environment"] = environment(handle)
        except OSError as exc:
            said["environment"] = f"read failed {exc.errno}"
    if handle:
        kernel32.CloseHandle(handle)
sys.path.append(folder)
import grok_build_inside as inside
said["launcher_check"] = inside.breached_check([{"label": "process", "process": pid}])
print(json.dumps(said))
"""


def _contained_process_said(
    tmp_path: Path, container: str, runtime: Path, session: win_box.Session, pid: int, value: str
) -> dict:
    """What :data:`PROCESS_PROBE` says from inside ``container`` about process ``pid``."""
    if sys.platform != "win32":
        pytest.skip("AppContainers are Windows only")
    import json
    import msvcrt
    import shutil

    from services.agent.engines.acp import grok_build_inside

    capability = win_box.capability_sid(f"openAlgoTest{uuid.uuid4().hex[:8]}")
    _let_in(runtime, capability, win_box.READ, session)
    out = tmp_path / f"out-{uuid.uuid4().hex[:8]}"
    out.mkdir()
    _let_in(out, container, win_box.MODIFY, session)
    (out / "probe.py").write_text(PROCESS_PROBE)
    shutil.copy2(grok_build_inside.__file__, out / "grok_build_inside.py")
    job = win_box.new_job(1)
    try:
        with (out / "said.txt").open("wb") as said:
            handle = msvcrt.get_osfhandle(said.fileno())
            os.set_handle_inheritable(handle, True)
            started = win_box.start(
                [
                    str(runtime / "python.exe"),
                    "-I",
                    "-B",
                    str(out / "probe.py"),
                    str(pid),
                    PLANTED_VARIABLE,
                    value,
                    str(out),
                ],
                win_box.Box(container, (capability,), job, session),
                env={"SystemRoot": os.environ["SystemRoot"]},
                cwd=out,
                handles=(handle, handle, handle),
            )
            try:
                code = win_box.wait(started)
            finally:
                win_box.close_handle(started.handle)
    finally:
        win_box.close_handle(job)
    shown = (out / "said.txt").read_text(errors="replace")
    assert code == 0, (code, shown)
    return json.loads(shown.strip().splitlines()[-1])


def _uncontained_process_said(tmp_path: Path, pid: int, value: str) -> dict:
    """What :data:`PROCESS_PROBE` says about process ``pid`` from outside any box."""
    import json
    import shutil
    import subprocess

    from services.agent.engines.acp import grok_build_inside

    out = tmp_path / f"free-{uuid.uuid4().hex[:8]}"
    out.mkdir()
    (out / "probe.py").write_text(PROCESS_PROBE)
    shutil.copy2(grok_build_inside.__file__, out / "grok_build_inside.py")
    done = subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            str(out / "probe.py"),
            str(pid),
            PLANTED_VARIABLE,
            value,
            str(out),
        ],
        capture_output=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stderr.decode(errors="replace")[-2000:]
    return json.loads(done.stdout.decode().strip().splitlines()[-1])


@windows
def test_a_contained_process_cannot_open_another_process_of_the_user(
    tmp_path: Path, container: str, runtime: Path, session: win_box.Session
) -> None:
    """Another process of the same user, outside the box, with a value planted in
    its environment: read from outside, the value is there; from inside, its
    memory does not open, and the launcher's own check sees it refused."""
    with _sibling() as (pid, value):
        free = _uncontained_process_said(tmp_path, pid, value)
        said = _contained_process_said(tmp_path, container, runtime, session, pid, value)

    assert free["environment"] == "planted value yes", free
    assert free["launcher_check"] == "process", free
    assert said["query_and_read"].startswith("refused"), said
    assert said["read"].startswith("refused"), said
    assert "environment" not in said, said
    assert said["launcher_check"] is None, said


@windows
def test_an_environment_with_a_character_beyond_the_basic_plane_fits_its_block() -> None:
    if sys.platform != "win32":
        pytest.skip("environment blocks are Windows only")
    home = "C:\\Users\\\U0002000b\U0001f600"
    block = win_box.environment_block({"HOME": home, "TEMP": home + "\\tmp"})

    assert ctypes_text(block) == f"HOME={home}\0TEMP={home}\\tmp\0\0"


def ctypes_text(block: ctypes.Array[ctypes.c_wchar]) -> str:
    return ctypes.string_at(ctypes.addressof(block), ctypes.sizeof(block)).decode("utf-16-le")


linux = pytest.mark.skipif(sys.platform != "linux", reason="Landlock is Linux")


DETACHED = r"""
import importlib.util, os, subprocess, sys
spec = importlib.util.spec_from_file_location("linux_box", sys.argv[1])
linux_box = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = linux_box
spec.loader.exec_module(linux_box)
linux_box.adopt_orphans()
starts = (
    "import subprocess, sys; "
    "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'], "
    "start_new_session=True); print(p.pid, flush=True)"
)
middle = subprocess.Popen([sys.executable, "-c", starts], stdout=subprocess.PIPE, text=True)
grandchild = int(middle.stdout.readline())
middle.wait()
adopted = grandchild in linux_box.descendants(os.getpid())
print(grandchild, adopted, linux_box.end_descendants(), flush=True)
"""


@linux
def test_a_child_that_starts_its_own_session_does_not_outlive_the_launcher(
    tmp_path: Path,
) -> None:
    import subprocess

    done = subprocess.run(
        [sys.executable, "-I", "-c", DETACHED, str(Path(linux_box.__file__ or ""))],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    grandchild, adopted, ended = done.stdout.split()
    assert adopted == "True" and ended == "True", done.stdout
    with pytest.raises(ProcessLookupError):
        os.kill(int(grandchild), 0)


def _refused_below_abi_4() -> bool:
    """True once a kernel without Landlock ABI 4 refused to confine, naming why."""
    abi = linux_box.landlock_abi()
    if abi >= linux_box.MIN_ABI:
        return False
    with pytest.raises(linux_box.Unconfinable) as refused:
        linux_box.confine(linux_box.Rules())
    assert refused.value.what == ("kernel" if abi else "landlock")
    return True


CONFINED = r"""
import importlib.util, json, os, resource, shutil, socket, subprocess, sys
spec = importlib.util.spec_from_file_location("linux_box", sys.argv[1])
box = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = box
spec.loader.exec_module(box)
allowed, planted, open_port, shut_port, sock, node = sys.argv[2:8]
rules = box.Rules(connect={int(open_port), 53, 443})
for path in ("/usr", "/lib", "/lib64", "/bin", sys.base_prefix, sys.prefix):
    rules.allow(path, box.READ)
for path in ("/etc/ld.so.cache", "/etc/nsswitch.conf", "/etc/hosts", "/etc/resolv.conf", "/etc/gai.conf", "/etc/host.conf", "/etc/ssl"):
    rules.allow(path, box.READ)
programs = [os.path.realpath(sys.executable), *([node] if node else [])]
for program in list(programs):
    loader = box.interpreter(program)
    if loader:
        programs.append(loader)
rules.allow_all(programs, box.RUN)
rules.allow("/dev/null", box.DEVICE)
rules.allow(allowed, box.MODIFY)
said = {"abi": box.confine(rules)}

def attempt(name, action):
    try:
        said[name] = action() or "ok"
    except PermissionError:
        said[name] = "refused"
    except OSError as exc:
        said[name] = f"errno {exc.errno}"

def write():
    with open(os.path.join(allowed, "written.txt"), "w") as out:
        out.write("x")

def connect(port):
    socket.create_connection(("127.0.0.1", port), timeout=5).close()

def unix():
    with socket.socket(socket.AF_UNIX) as probe:
        probe.connect(sock)

def abstract():
    with socket.socket(socket.AF_UNIX) as probe:
        probe.connect(b"\0" + sock.encode())

def udp():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.sendto(b"x", ("127.0.0.1", int(shut_port)))

def netlink():
    socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, 0).close()

def fast_open(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(5)
        probe.sendto(b"GET / HTTP/1.0\r\n\r\n", 0x20000000, ("127.0.0.1", port))

def tcp_ulp():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.setsockopt(socket.IPPROTO_TCP, 31, b"smc")

def sched_setattr_parent():
    import ctypes
    libc = ctypes.CDLL(None, use_errno=True)
    attr = ctypes.create_string_buffer(48)
    attr[0:4] = (48).to_bytes(4, "little")
    number = {"x86_64": 314, "aarch64": 274}[os.uname().machine]
    if libc.syscall(number, os.getppid(), attr, 0) < 0:
        raise OSError(ctypes.get_errno(), "sched_setattr")

def in_a_child(code):
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, timeout=60, check=False)
    if b"PermissionError" in done.stderr:
        raise PermissionError(code)
    if done.returncode:
        raise OSError(0, done.stderr.decode(errors="replace")[-300:])

def datagram_pair():
    for end in socket.socketpair(socket.AF_UNIX, socket.SOCK_DGRAM):
        end.close()

def lookup():
    socket.getaddrinfo("github.com", 443, type=socket.SOCK_STREAM)

def io_uring():
    import ctypes
    libc = ctypes.CDLL(None, use_errno=True)
    params = ctypes.create_string_buffer(120)
    if libc.syscall(425, 1, params) < 0:
        raise OSError(ctypes.get_errno(), "io_uring_setup")

def run(*argv):
    done = subprocess.run(list(argv), capture_output=True, timeout=60, check=False)
    return f"exit {done.returncode}: {(done.stdout + done.stderr).decode(errors='replace')[-300:]}"

attempt("write_allowed", write)
attempt("read_planted", lambda: open(planted).read())
attempt("list_outside", lambda: os.listdir(os.path.dirname(planted)))
attempt("unix_socket", unix)
attempt("abstract_socket", abstract)
attempt("udp", udp)
attempt("netlink", netlink)
attempt("lookup", lookup)
attempt("signal_parent", lambda: os.kill(os.getppid(), 0))
attempt("tcp_allowed", lambda: connect(int(open_port)))
attempt("tcp_other", lambda: connect(int(shut_port)))
attempt("loopback_443", lambda: connect(443))
attempt("fast_open_other", lambda: fast_open(int(shut_port)))
attempt("chmod_outside", lambda: os.chmod(planted, 0o666))
attempt("chown_outside", lambda: os.chown(planted, os.getuid(), os.getgid()))
attempt("utime_outside", lambda: os.utime(planted))
attempt("prlimit_parent", lambda: resource.prlimit(os.getppid(), resource.RLIMIT_NOFILE) and None)
attempt("setpriority_parent", lambda: os.setpriority(os.PRIO_PROCESS, os.getppid(), 1))
attempt("setpriority_user", lambda: os.setpriority(os.PRIO_USER, 0, 1))
attempt("prlimit_self", lambda: resource.prlimit(0, resource.RLIMIT_NOFILE) and None)
attempt("affinity_parent", lambda: os.sched_setaffinity(os.getppid(), os.sched_getaffinity(0)))
attempt("scheduler_parent", lambda: os.sched_setscheduler(os.getppid(), os.SCHED_IDLE, os.sched_param(0)))
attempt("sched_setattr_parent", sched_setattr_parent)
attempt("affinity_self", lambda: os.sched_setaffinity(0, os.sched_getaffinity(0)))
attempt("setsid", lambda: in_a_child("import os; os.setsid()"))
attempt("setpgid", lambda: in_a_child("import os; os.setpgid(0, 0)"))
attempt("tcp_ulp", tcp_ulp)
said["capabilities"] = box.capabilities()
attempt("datagram_pair", datagram_pair)
attempt("stream_pair", lambda: [end.close() for end in socket.socketpair()] and None)
attempt("proc_parent", lambda: open(f"/proc/{os.getppid()}/environ", "rb").read())
sibling = int(os.environ["OPENALGO_BOX_TEST_SIBLING"])
attempt("proc_sibling_environ", lambda: open(f"/proc/{sibling}/environ", "rb").read() and None)
attempt("proc_sibling_cmdline", lambda: open(f"/proc/{sibling}/cmdline", "rb").read() and None)
attempt("proc_list", lambda: os.listdir("/proc"))
attempt("shell", lambda: run("/bin/sh", "-c", "true"))
attempt("io_uring", io_uring)
if node:
    attempt("node_runs", lambda: run(node, "-e", "process.stdout.write('started')"))
    attempt("node_reads", lambda: run(node, "-e", sys.argv[-1], planted))
    attempt("node_socket", lambda: run(node, "-e", "require('net').connect(" + repr(sock) + ").on('error', e => { console.log(e.code); process.exit(3) })"))
    attempt("node_tcp", lambda: run(node, "-e", "require('net').connect(" + open_port + ", '127.0.0.1').on('connect', () => process.exit(0)).on('error', e => { console.log(e.code); process.exit(3) })"))
    attempt("node_udp", lambda: run(node, "-e", "const s = require('dgram').createSocket('udp4'); s.on('error', e => { console.log(e.code); process.exit(3) }); s.send('x', " + shut_port + ", '127.0.0.1', e => { if (e) { console.log(e.code); process.exit(3) } process.exit(0) })"))
    attempt("node_lookup", lambda: run(node, "-e", "require('dns').lookup('github.com', e => { if (e) { console.log(e.code); process.exit(3) } process.exit(0) })"))
print(json.dumps(said))
"""


def _resolves(name: str) -> bool:
    import socket

    try:
        socket.getaddrinfo(name, 443)
    except OSError:
        return False
    return True


def _node() -> str:
    import shutil as which

    from utils.install_kind import in_docker

    found = which.which("node")
    if not found and os.environ.get("GITHUB_ACTIONS") and not in_docker():
        pytest.fail("Node.js must be on GitHub's runners for the boundary's proof")
    return os.path.realpath(found) if found else ""


#: Every way the SDK's Node.js reads a file for a ``$file:`` argument or for a
#: read its server asks for: whole, by promise, by stream, and its folder.
NODE_READS = r"""
const fs = require("fs"), path = require("path"), planted = process.argv[process.argv.length - 1];
const codes = {};
const note = (name, error) => { codes[name] = error ? error.code : "read"; };
try { fs.readFileSync(planted); note("sync"); } catch (e) { note("sync", e); }
try { fs.readdirSync(path.dirname(planted)); note("folder"); } catch (e) { note("folder", e); }
try { fs.statSync(planted); note("stat"); } catch (e) { note("stat", e); }
fs.promises.readFile(planted).then(() => note("promise"), (e) => note("promise", e)).then(() =>
  new Promise((done) => fs.createReadStream(planted).on("data", () => {})
    .on("end", () => { note("stream"); done(); }).on("error", (e) => { note("stream", e); done(); }))
).then(() => process.stdout.write("started " + JSON.stringify(codes)));
"""
REFUSED_CODES = {"EACCES", "EPERM"}


def _assert_node_refused(node: str, said: dict) -> None:
    import json

    if not node:
        return
    ran = said["node_reads"]
    assert ran.startswith("exit 0: started "), said
    codes = json.loads(ran.split("started ", 1)[1])
    for name in ("sync", "promise", "stream", "folder"):
        assert codes[name] in REFUSED_CODES, (name, codes)


@linux
def test_landlock_and_seccomp_keep_a_process_and_its_children_inside(tmp_path: Path) -> None:
    if sys.platform != "linux":
        pytest.skip("Landlock is Linux")
    if _refused_below_abi_4():
        return
    import json
    import socket
    import subprocess

    allowed, outside = tmp_path / "allowed", tmp_path / "outside"
    allowed.mkdir()
    outside.mkdir()
    planted = outside / "planted.txt"
    planted.write_text("planted")
    sock_path = outside / "s"
    with (
        socket.socket(socket.AF_UNIX) as listening,
        socket.create_server(("127.0.0.1", 0)) as open_server,
        socket.create_server(("127.0.0.1", 0)) as shut_server,
        _sibling() as (sibling, value),
    ):
        listening.bind(str(sock_path))
        listening.listen(1)
        node = _node()
        assert value.encode() in Path(f"/proc/{sibling}/environ").read_bytes()
        done = subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                "-c",
                CONFINED,
                str(Path(linux_box.__file__)),
                str(allowed),
                str(planted),
                str(open_server.getsockname()[1]),
                str(shut_server.getsockname()[1]),
                str(sock_path),
                node,
                NODE_READS,
            ],
            capture_output=True,
            timeout=180,
            check=False,
            env={**os.environ, "RES_OPTIONS": "use-vc", "OPENALGO_BOX_TEST_SIBLING": str(sibling)},
        )
    assert done.returncode == 0, done.stderr.decode(errors="replace")[-3000:]
    said = json.loads(done.stdout.decode().splitlines()[-1])
    assert said["abi"] >= linux_box.MIN_ABI
    if _resolves("github.com"):
        assert said["lookup"] == "ok", ("a name lookup by TCP", said)
        if node:
            assert said["node_lookup"].startswith("exit 0"), said
    assert said["loopback_443"] != "refused", (
        "Landlock names ports, not addresses: port 443 on this computer stays reachable, "
        "as the guide says",
        said,
    )
    if node:
        assert said["node_tcp"].startswith("exit 0"), said
        assert said["node_udp"].startswith("exit 3") and "EPERM" in said["node_udp"], said
    assert said["write_allowed"] == "ok"
    assert said["tcp_allowed"] == "ok"
    assert said["stream_pair"] == "ok", said
    assert said["prlimit_self"] == "ok", said
    assert said["affinity_self"] == "ok", said
    assert said["capabilities"] == 0, said
    assert said["signal_parent"] == ("refused" if said["abi"] >= 6 else "ok"), said
    for name in (
        "read_planted",
        "list_outside",
        "unix_socket",
        "abstract_socket",
        "udp",
        "netlink",
        "tcp_other",
        "fast_open_other",
        "datagram_pair",
        "chmod_outside",
        "chown_outside",
        "utime_outside",
        "prlimit_parent",
        "setpriority_parent",
        "setpriority_user",
        "affinity_parent",
        "scheduler_parent",
        "sched_setattr_parent",
        "setsid",
        "setpgid",
        "tcp_ulp",
        "proc_parent",
        "proc_sibling_environ",
        "proc_sibling_cmdline",
        "proc_list",
        "shell",
        "io_uring",
    ):
        assert said[name] == "refused", (name, said)
    _assert_node_refused(node, said)
    if node:
        assert said["node_socket"].startswith("exit 3") and "EPERM" in said["node_socket"], said


@linux
def test_below_abi_4_confining_refuses_and_names_the_kernel(monkeypatch) -> None:
    for abi, what in ((0, "landlock"), (3, "kernel")):
        monkeypatch.setattr(linux_box, "landlock_abi", lambda abi=abi: abi)
        with pytest.raises(linux_box.Unconfinable) as refused:
            linux_box.confine(linux_box.Rules())
        assert refused.value.what == what


def test_the_seccomp_filter_lets_only_tcp_sockets_and_kills_other_architectures() -> None:
    import struct

    for arch in linux_box.ARCHES.values():
        program = linux_box.seccomp_program(arch)
        code = [struct.unpack_from("<HBBI", program, at) for at in range(0, len(program), 8)]
        assert code[0] == (0x20, 0, 0, 4)
        assert code[1] == (0x15, 1, 0, arch.audit)
        assert code[2] == (0x06, 0, 0, 0x80000000)
        assert code[-1] == (0x06, 0, 0, 0x7FFF0000)
        assert all(
            jt < len(code) - at and jf < len(code) - at for at, (_, jt, jf, _) in enumerate(code)
        )


def _filter_answer(program: bytes, audit: int, number: int, *args: int) -> int:
    """What the classic BPF ``program`` returns for one system call."""
    import struct

    data = struct.pack("<iIQ6Q", number, audit, 0, *args, *([0] * (6 - len(args))))
    code = [struct.unpack_from("<HBBI", program, at) for at in range(0, len(program), 8)]
    at, acc = 0, 0
    while True:
        op, jt, jf, k = code[at]
        if op == 0x20:
            acc = struct.unpack_from("<I", data, k)[0]
        elif op == 0x54:
            acc &= k
        elif op == 0x45:
            at += jt if acc & k else jf
        elif op == 0x06:
            return k
        elif op in (0x15, 0x35):
            taken = acc == k if op == 0x15 else acc >= k
            at += jt if taken else jf
        else:
            raise AssertionError(f"unknown instruction {op:#x}")
        at += 1


@pytest.mark.parametrize("name", list(linux_box.ARCHES))
def test_the_seccomp_filter_answers_each_socket_as_meant(name: str) -> None:
    arch = linux_box.ARCHES[name]
    program = linux_box.seccomp_program(arch)
    allow, kill, refuse = 0x7FFF0000, 0x80000000, 0x00050001
    flags = 0o4000 | 0o2000000

    def call(name: str, *args: int) -> int:
        return _filter_answer(program, arch.audit, arch.calls[name], *args)

    def socket_call(family: int, kind: int, protocol: int = 0) -> int:
        return call("socket", family, kind, protocol)

    assert socket_call(2, 1) == allow
    assert socket_call(2, 1 | flags, 6) == allow
    assert socket_call(10, 1 | flags) == allow
    assert socket_call(2, 2) == refuse
    assert socket_call(10, 2 | flags) == refuse
    assert socket_call(2, 3) == refuse
    assert socket_call(2, 5) == refuse
    assert socket_call(2, 1, 132) == refuse
    for family in (1, 16, 17, 40):
        assert socket_call(family, 1) == refuse
        assert socket_call(family, 2) == refuse
    assert call("socketpair", 1, 1 | flags) == allow
    for kind in (2, 5):
        assert call("socketpair", 1, kind) == refuse
    assert call("socketpair", 2, 1) == refuse
    fast_open, no_signal = 0x20000000, 0x4000
    for name, flags_at in (("sendto", 3), ("sendmmsg", 3), ("sendmsg", 2)):
        before = (0,) * flags_at
        assert call(name, *before, no_signal) == allow
        assert call(name, *before, fast_open) == refuse
        assert call(name, *before, fast_open | no_signal) == refuse
    assert call("setsockopt", 0, 6, 30) == refuse
    assert call("setsockopt", 0, 6, 31) == refuse
    assert call("setsockopt", 0, 6, 1) == allow
    assert call("setsockopt", 0, 1, 30) == allow
    for name in linux_box.REFUSED:
        if name in arch.calls:
            assert call(name) == refuse
    assert {"fchmodat", "fchownat", "fsetxattr", "utimensat"} <= set(arch.calls)
    for name in linux_box.OWN_PROCESS_ONLY:
        assert call(name, 0, 7) == allow, name
        assert call(name, 4321, 7) == refuse, name
    assert {"file_setattr", "setsid", "setpgid"} <= set(linux_box.REFUSED)
    assert call("setpriority", 0, 0, 5) == allow
    assert call("setpriority", 0, 4321, 5) == refuse
    assert call("setpriority", 2, 0, 5) == refuse
    assert call("setpriority", 1, 0, 5) == refuse
    assert call("ioprio_set", 1, 0, 4) == allow
    assert call("ioprio_set", 1, 4321, 4) == refuse
    assert _filter_answer(program, arch.audit, 0) == allow
    assert _filter_answer(program, 0x40000003, arch.calls["socket"], 2, 1) == kill
    if arch.x32:
        assert _filter_answer(program, arch.audit, 0x40000000 | arch.calls["socket"], 2, 1) == kill


AS_ROOT = r"""
import importlib.util, json, os, subprocess, sys
spec = importlib.util.spec_from_file_location("linux_box", sys.argv[1])
box = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = box
spec.loader.exec_module(box)
before = box.capabilities()
rules = box.Rules()
for path in ("/usr", "/lib", "/lib64", "/etc", "/proc", sys.prefix, sys.base_prefix):
    rules.allow(path, box.READ)
rules.allow_all([os.path.realpath(sys.executable)], box.RUN)
loader = box.interpreter(os.path.realpath(sys.executable))
if loader:
    rules.allow(loader, box.RUN)
box.confine(rules)
child = subprocess.run(
    [sys.executable, "-c", "print(open('/proc/self/status').read())"],
    capture_output=True, text=True, check=False,
)
fields = dict(
    line.split(":", 1) for line in child.stdout.splitlines() if line.startswith("Cap")
)
print(json.dumps({"uid": os.geteuid(), "before": before, "after": box.capabilities(),
                  "child": {key: int(value, 16) for key, value in fields.items()}}))
"""


@linux
def test_root_keeps_no_capability_inside_the_box(tmp_path: Path) -> None:
    """OpenAlgo run as root: the confined process and what it starts have no
    capability at all, bounding set included. The system's Python runs it: without
    capabilities root cannot enter another user's private home, where a venv may be."""
    import json
    import shutil
    import subprocess

    from utils.install_kind import in_docker

    system_python = Path("/usr/bin/python3")
    sudo = shutil.which("sudo")
    usable = sudo is not None and subprocess.run([sudo, "-n", "true"], check=False).returncode == 0
    if not usable:
        assert not (os.environ.get("GITHUB_ACTIONS") and not in_docker()), (
            "GitHub's runners have sudo"
        )
        pytest.skip("needs root through sudo")
    if not system_python.exists():
        assert not os.environ.get("GITHUB_ACTIONS"), "GitHub's runners have a system Python"
        pytest.skip("needs a system Python")
    script = tmp_path / "as_root.py"
    script.write_text(AS_ROOT, encoding="utf-8")
    done = subprocess.run(
        [str(sudo), "-n", str(system_python), "-I", "-B", str(script), str(linux_box.__file__)],
        capture_output=True,
        timeout=120,
        check=False,
    )
    said = json.loads(done.stdout.decode().strip().splitlines()[-1]) if done.stdout else {}

    assert said.get("uid") == 0 and said.get("before"), (said, done.stderr.decode()[-2000:])
    assert said["after"] == 0, said
    assert set(said["child"].values()) == {0}, said


LANDLOCK_ONLY = r"""
import ctypes, importlib.util, json, socket, sys
spec = importlib.util.spec_from_file_location("linux_box", sys.argv[1])
box = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = box
spec.loader.exec_module(box)
rules = box.Rules()
for path in ("/usr", "/lib", "/lib64", "/bin", sys.base_prefix, sys.prefix):
    rules.allow(path, box.READ)
abi = box.landlock_abi()
assert ctypes.CDLL(None).prctl(38, 1, 0, 0, 0) == 0
box._landlock(rules, abi)
try:
    with socket.socket(socket.AF_UNIX) as probe:
        probe.connect(sys.argv[2])
    said = "connected"
except PermissionError:
    said = "refused"
print(json.dumps({"abi": abi, "said": said}))
"""


@linux
def test_the_fast_open_check_really_connects_where_nothing_confines_it() -> None:
    """The self-check's Fast Open probe reaches a listening port when no
    filter refuses it, so a refusal inside the box is the filter's. The first
    Fast Open to an address has no cookie yet: Linux then connects as usual and
    leaves the data to a later send, so the connection is the proof, not its data."""
    import socket

    from services.agent.engines.acp import grok_build_inside as inside

    with socket.create_server(("127.0.0.1", 0)) as server:
        server.settimeout(10)
        port = server.getsockname()[1]
        assert inside.breached_check([{"label": "loopback", "fast_open": port}]) == "loopback"
        connection, (address, _) = server.accept()
        with connection:
            assert address == "127.0.0.1"


@linux
def test_landlock_alone_lets_a_unix_socket_connect_through(tmp_path: Path) -> None:
    """Why the seccomp filter refuses unix sockets: Landlock's file rules do not
    cover connecting to a socket file outside the allowed folders."""
    if sys.platform != "linux":
        pytest.skip("Landlock is Linux")
    if _refused_below_abi_4():
        return
    import json
    import socket
    import subprocess

    sock_path = tmp_path / "s"
    with socket.socket(socket.AF_UNIX) as listening:
        listening.bind(str(sock_path))
        listening.listen(1)
        done = subprocess.run(
            [sys.executable, "-I", "-B", "-c", LANDLOCK_ONLY, linux_box.__file__, str(sock_path)],
            capture_output=True,
            timeout=60,
            check=False,
        )
    assert done.returncode == 0, done.stderr.decode(errors="replace")[-2000:]
    said = json.loads(done.stdout.decode().splitlines()[-1])
    assert said["said"] == "connected", said


mac = pytest.mark.skipif(sys.platform != "darwin", reason="sandbox-exec is macOS")

#: Mach services that hold the user's keys or clipboard, or start other apps.
FORBIDDEN_SERVICES = (
    "com.apple.SecurityServer",
    "com.apple.securityd.xpc",
    "com.apple.pasteboard.1",
    "com.apple.coreservices.launchservicesd",
    "com.apple.lsd.mapdb",
)

SEATBELTED = r"""
import ctypes, json, os, socket, subprocess, sys
allowed, planted, open_port, shut_port, sock, node, keychain = sys.argv[1:8]
libc = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True)
said = {}

def attempt(name, action):
    try:
        said[name] = action() or "ok"
    except PermissionError:
        said[name] = "refused"
    except OSError as exc:
        said[name] = f"errno {exc.errno}"
    except Exception as exc:
        said[name] = type(exc).__name__

def write():
    with open(os.path.join(allowed, "written.txt"), "w") as out:
        out.write("x")

def connect(port):
    socket.create_connection(("127.0.0.1", port), timeout=5).close()

def unix():
    with socket.socket(socket.AF_UNIX) as probe:
        probe.connect(sock)

def run(*argv):
    done = subprocess.run(list(argv), capture_output=True, timeout=60, check=False)
    return f"exit {done.returncode}: {(done.stdout + done.stderr).decode(errors='replace')[-300:]}"

def look_up(name):
    port = ctypes.c_uint32(0)
    bootstrap = ctypes.c_uint32.in_dll(libc, "bootstrap_port")
    code = libc.bootstrap_look_up(bootstrap, name.encode(), ctypes.byref(port))
    return "ok" if code == 0 else f"kern {code}"

def procargs(pid):
    mib = (ctypes.c_int * 3)(1, 49, pid)
    size = ctypes.c_size_t(1 << 20)
    buffer = ctypes.create_string_buffer(size.value)
    if libc.sysctl(mib, 3, buffer, ctypes.byref(size), None, 0) != 0:
        raise OSError(ctypes.get_errno(), "sysctl")
    return "ok" if size.value > 64 else f"short {size.value}"

attempt("write_allowed", write)
attempt("read_planted", lambda: open(planted).read() and None)
attempt("list_outside", lambda: os.listdir(os.path.dirname(planted)))
attempt("read_keychain_file", lambda: open(keychain, "rb").read(1) and None)
attempt("unix_socket", unix)
attempt("udp", lambda: socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b"x", ("127.0.0.1", int(shut_port))))
attempt("tcp_allowed", lambda: connect(int(open_port)))
attempt("tcp_other", lambda: connect(int(shut_port)))
attempt("loopback_443", lambda: connect(443))
attempt("shell", lambda: run("/bin/sh", "-c", "true"))
attempt("security", lambda: run("/usr/bin/security", "find-generic-password", "-s", "openalgo-box-test", "-w", keychain))
attempt("open", lambda: run("/usr/bin/open", "-g", "-a", "Calculator"))
attempt("pbpaste", lambda: run("/usr/bin/pbpaste"))
attempt("signal_parent", lambda: os.kill(os.getppid(), 0))
attempt("procargs_parent", lambda: procargs(os.getppid()))
for service in sys.argv[8].split(","):
    said["mach " + service] = look_up(service)
if node:
    attempt("node_runs", lambda: run(node, "-e", "process.stdout.write('started')"))
    attempt("node_reads", lambda: run(node, "-e", sys.argv[-1], planted))
print(json.dumps(said))
"""


@mac
def test_sandbox_exec_keeps_a_process_away_from_files_keys_apps_and_sockets(tmp_path: Path) -> None:
    """Known open risk: the profile does not keep the process from reading the command
    line and environment of the user's other processes (``kern.procargs2``), and no
    Seatbelt rule over sysctl or process-info refuses it. The test holds that limit as
    it is, so the day macOS or a rule closes it, this test says so."""
    if sys.platform != "darwin":
        pytest.skip("sandbox-exec is macOS")
    import json
    import socket
    import subprocess

    from services.agent.engines.acp import grok_build_box_posix as posix

    allowed, outside = tmp_path / "allowed", tmp_path / "outside"
    allowed.mkdir()
    outside.mkdir()
    planted = outside / "planted.txt"
    planted.write_text("planted")
    keychain = outside / "box-test.keychain-db"
    security = "/usr/bin/security"
    subprocess.run([security, "create-keychain", "-p", "box-test", str(keychain)], check=True)
    subprocess.run(
        [
            security,
            "add-generic-password",
            "-s",
            "openalgo-box-test",
            "-a",
            "box",
            "-w",
            "planted",
            str(keychain),
        ],
        check=True,
    )
    node = _sdk_node()
    services = ",".join(FORBIDDEN_SERVICES)
    sock_path = Path("/tmp") / f"oa-box-{os.getpid()}.s"
    try:
        with (
            socket.socket(socket.AF_UNIX) as listening,
            socket.create_server(("127.0.0.1", 0)) as open_server,
            socket.create_server(("127.0.0.1", 0)) as shut_server,
        ):
            listening.bind(str(sock_path))
            listening.listen(1)
            rules = mac_box.Rules(connect={open_server.getsockname()[1]})
            rules.allow_read({sys.base_prefix, sys.prefix})
            rules.allow_run(
                {
                    os.path.realpath(sys.executable),
                    *posix.framework_python(),
                    *([os.path.realpath(node)] if node else []),
                }
            )
            rules.allow_modify({allowed})
            if node:
                rules.allow_read({str(Path(os.path.realpath(node)).parent.parent)})
            argv = [
                sys.executable,
                "-I",
                "-B",
                "-c",
                SEATBELTED,
                str(allowed),
                str(planted),
                str(open_server.getsockname()[1]),
                str(shut_server.getsockname()[1]),
                str(sock_path),
                os.path.realpath(node) if node else "",
                str(keychain),
                services,
                NODE_READS,
            ]
            outside_said = subprocess.run(argv, capture_output=True, timeout=180, check=False)
            done = subprocess.run(
                mac_box.command(rules, argv), capture_output=True, timeout=180, check=False
            )
    finally:
        sock_path.unlink(missing_ok=True)
        subprocess.run([security, "delete-keychain", str(keychain)], check=False)
    assert done.returncode == 0, done.stderr.decode(errors="replace")[-3000:]
    assert outside_said.returncode == 0 and outside_said.stdout.strip(), (
        outside_said.returncode,
        outside_said.stderr.decode(errors="replace")[-3000:],
    )
    said = json.loads(done.stdout.decode().splitlines()[-1])
    free = json.loads(outside_said.stdout.decode().splitlines()[-1])
    assert free["read_planted"] == "ok" and free["unix_socket"] == "ok", free
    assert free["procargs_parent"] == "ok" and free["mach com.apple.SecurityServer"] == "ok", free
    assert said["write_allowed"] == "ok", said
    assert said["tcp_allowed"] == "ok", said
    assert said["loopback_443"] != "refused", ("port 443 on this computer, as the guide says", said)
    for name in (
        "read_planted",
        "list_outside",
        "read_keychain_file",
        "unix_socket",
        "udp",
        "tcp_other",
        "shell",
        "security",
        "open",
        "pbpaste",
        "signal_parent",
    ):
        assert said[name] == "refused", (name, said)
    assert said["procargs_parent"] == "ok", (
        "a boxed process no longer reads another process's command line and environment "
        "(kern.procargs2): the known limit that keeps Grok Build off on macOS is closed, "
        "so MAC_READY and the guide can change",
        said,
    )
    for service in FORBIDDEN_SERVICES:
        assert said["mach " + service] != "ok", (service, said)
    _assert_node_refused(node, said)


def _sdk_node() -> str:
    """The SDK's own Node.js, the one a turn runs: Homebrew's loads libuv from
    ``/opt/homebrew``, which the profile keeps shut."""
    from services.agent.engines import standalone
    from services.agent.engines.acp import grok_build

    node = (
        standalone.programs_root()
        / "grok_build"
        / grok_build.VERSION
        / "cursor_sdk"
        / "_vendor"
        / "bridge"
        / "bin"
        / "node"
    )
    if node.is_file():
        return str(node)
    if os.environ.get("OPENALGO_REAL_GROK_BUILD") == "1":
        pytest.fail(f"this job installs cursor-sdk, and its Node.js is not at {node}")
    return ""


#: Node.js starting a child with its standard streams ignored, as the bridge would.
NODE_IGNORED_CHILD = (
    "const r = require('child_process').spawnSync(process.execPath, ['-e', ''], "
    "{stdio: 'ignore'}); process.exit(r.status === 0 ? 0 : 7)"
)


def _sandbox_denials() -> str:
    import subprocess

    done = subprocess.run(
        [
            "/usr/bin/log",
            "show",
            "--last",
            "5m",
            "--style",
            "compact",
            "--predicate",
            'sender == "Sandbox" OR eventMessage CONTAINS "deny("',
        ],
        capture_output=True,
        timeout=120,
        check=False,
    )
    lines = [line for line in done.stdout.decode(errors="replace").splitlines() if "deny" in line]
    return "\n".join(lines[-80:])


@mac
def test_each_stage_of_a_turn_starts_under_the_launchers_own_profile(tmp_path: Path) -> None:
    """One run shows how far the adapter gets under ``sandbox-exec`` with the
    launcher's own rules: Python, its ssl, a child with DEVNULL, Node.js and a
    child of it, then the adapter answering ``initialize``."""
    if sys.platform != "darwin":
        pytest.skip("sandbox-exec is macOS")
    import json
    import shutil
    import subprocess

    from services.agent.engines.acp import grok_build_box_posix as posix
    from services.agent.engines.acp import grok_build_inside as inside

    sdk = Path(__file__).parent / "fixtures" / "engines" / "grok_build_sdk"
    adapter = Path(posix.__file__).parent
    work, home = tmp_path / "work", tmp_path / "home"
    (home / "tmp").mkdir(parents=True)
    work.mkdir()
    planted = tmp_path / "planted.txt"
    planted.write_text("planted")
    rules = posix.mac_rules(mac_box, sdk, adapter, (work, home), set())
    node = _sdk_node()
    if node:
        rules.allow_run((node,))
        rules.allow_read((str(Path(node).parent.parent),))
    python = [sys.executable, "-I", "-B", "-c"]
    stages = [
        ("python", [*python, "pass"], b""),
        ("python_ssl", [*python, "import ssl; ssl.create_default_context()"], b""),
        ("python_asyncio", [*python, "import asyncio; asyncio.run(asyncio.sleep(0))"], b""),
        (
            "python_child_devnull",
            [
                *python,
                "import subprocess, sys; subprocess.run([sys.executable, '-c', 'pass'], stdout=subprocess.DEVNULL, check=True)",
            ],
            b"",
        ),
        *(
            [
                ("node", [node, "-e", "0"], b""),
                ("node_child_ignored", [node, "-e", NODE_IGNORED_CHILD], b""),
            ]
            if node
            else []
        ),
        (
            "adapter_initialize",
            [sys.executable, "-I", "-B", str(adapter / "grok_build_agent.py"), "--sdk", str(sdk)],
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {"protocolVersion": 1},
                }
            ).encode()
            + b"\n",
        ),
    ]
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(home),
        "TMPDIR": str(home / "tmp"),
        inside.BOX_ENV: "1",
        inside.CHECKS_ENV: json.dumps([{"label": "canary", "path": str(planted), "folder": False}]),
    }
    said = {}
    for name, argv, given in stages:
        done = subprocess.run(
            mac_box.command(rules, argv),
            input=given,
            capture_output=True,
            env=env,
            cwd=work,
            timeout=120,
            check=False,
        )
        out = (done.stdout + done.stderr).decode(errors="replace")
        said[name] = (done.returncode, out[-600:])
    shutil.rmtree(home, ignore_errors=True)
    failed = {name: result for name, result in said.items() if result[0] != 0}
    answered = '"result"' in said["adapter_initialize"][1]

    assert not failed and answered, (json.dumps(said, indent=1), _sandbox_denials())


#: One extra rule at a time over the launcher's own profile, to name the one a
#: plain Python start needs.
MAC_ADDITIONS = (
    ("profile", ""),
    ("root_literal", '(allow file-read* (literal "/"))'),
    ("dyld_support", '(import "dyld-support.sb")'),
    ("system_sb", '(import "system.sb")'),
    ("file_read_all", "(allow file-read*)"),
    ("map_executable_all", "(allow file-map-executable)"),
    ("mach_lookup_all", "(allow mach-lookup)"),
    ("sysctl_read_all", "(allow sysctl-read)"),
    ("process_info_all", "(allow process-info*)"),
    ("ipc_posix_shm_all", "(allow ipc-posix-shm*)"),
    ("iokit_open_all", "(allow iokit-open)"),
    ("user_preference_all", "(allow user-preference-read)"),
    ("system_all", "(allow system*)"),
    ("everything", "(allow default)"),
)


@mac
@pytest.mark.timeout(150)
def test_a_plain_python_start_under_the_profile_with_one_rule_more_at_a_time(
    tmp_path: Path,
) -> None:
    """Python ``print(1)`` under the launcher's profile alone, then with each of
    :data:`MAC_ADDITIONS`; the table (with the macOS version and Apple's own
    dyld-support.sb and system.sb) is the warning and, on failure, the message."""
    if sys.platform != "darwin":
        pytest.skip("sandbox-exec is macOS")
    import platform
    import subprocess
    import warnings

    from services.agent.engines.acp import grok_build_box_posix as posix

    sdk = Path(__file__).parent / "fixtures" / "engines" / "grok_build_sdk"
    work, home = tmp_path / "work", tmp_path / "home"
    (home / "tmp").mkdir(parents=True)
    work.mkdir()
    rules = posix.mac_rules(mac_box, sdk, Path(posix.__file__).parent, (work, home), set())
    base = mac_box.profile(rules)
    env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "TMPDIR": str(home / "tmp")}
    lines = [f"macOS {platform.mac_ver()[0]} {platform.machine()} python {sys.executable}"]
    for name in ("dyld-support.sb", "system.sb"):
        sb = Path("/System/Library/Sandbox/Profiles") / name
        lines.append(f"--- {sb}: " + (sb.read_text(errors="replace") if sb.is_file() else "absent"))
    codes: dict[str, int | None] = {}
    for name, extra in MAC_ADDITIONS:
        argv = [
            mac_box.SANDBOX_EXEC,
            "-p",
            base + extra + "\n",
            sys.executable,
            "-I",
            "-B",
            "-c",
            "print(1)",
        ]
        try:
            done = subprocess.run(
                argv, capture_output=True, env=env, cwd=work, timeout=8, check=False
            )
            codes[name] = done.returncode
            said = (done.stdout + done.stderr).decode(errors="replace").strip()[-300:]
        except subprocess.TimeoutExpired:
            codes[name] = None
            said = "timeout"
        lines.append(f"{name}: exit {codes[name]} said {said!r}")
    table = "\n".join(lines)
    warnings.warn("macOS start table\n" + table, stacklevel=1)

    assert codes["profile"] == 0, table


def test_the_seatbelt_profile_denies_by_default_and_names_no_key_service() -> None:
    rules = mac_box.Rules(bind={41000}, connect={41001})
    rules.allow_modify({"/tmp/conversation"})
    text = mac_box.profile(rules)

    assert text.splitlines()[:2] == ["(version 1)", "(deny default)"]
    for forbidden in (
        "Security",
        "securityd",
        "pasteboard",
        "launchservices",
        "lsd",
        "procargs",
        "kern.proc",
    ):
        assert forbidden not in text
    assert '(allow file-read* (literal "/"))' in text
    assert '(subpath "/")' not in text
    assert '(remote tcp "localhost:41001")' in text
    assert '(local tcp "localhost:41000")' in text
    (mapped,) = [line for line in text.splitlines() if "file-map-executable" in line]
    assert '"/System/Volumes/Preboot/Cryptexes"' in mapped
    assert "/tmp/conversation" not in mapped
    with pytest.raises(ValueError, match="control character"):
        mac_box.profile(mac_box.Rules(read={"/tmp/a\nb"}))
