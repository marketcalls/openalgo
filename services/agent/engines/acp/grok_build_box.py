"""Grok Build SDK's launcher: the adapter, inside a boundary the OS enforces.

Run by a turn as ``python -I -B grok_build_box.py --sdk <folder>`` (with
``--runtime <folder>`` on Windows) in the conversation's working folder,
outside the boundary. Linux and macOS are :mod:`grok_build_box_posix`; on
Windows it:

1. refuses a working folder inside a git repository;
2. makes the folder's container (:func:`win_box.container_name`) and lets it
   into the working folder and a home of its own beside it, and the engine's
   capability into the SDK, the runtime and the adapter's copy;
3. starts the adapter on the engine's own Python in that container, in a job
   that holds it and the bridge alone and ends them when this process ends;
4. serves a named pipe of a fresh name that only this container's processes
   in that job may open, and sends each MCP request read from it to the
   bridge's address (``OPENALGO_BRIDGE_URL``) and nowhere else.

Before the adapter answers anything, it checks inside the boundary that it
cannot read a canary file, another conversation's folder, or the paths
OpenAlgo names in ``OPENALGO_BOX_CHECKS`` (its ``.env``, database, vault and
the user's profile). Anything this launcher cannot set up, it refuses by
answering ``initialize`` with ``{"grokBuild": "boundary", "check": <label>}``.
Where no boundary exists for the system, it refuses the same way.

Security invariants: no grant goes to ``ALL APPLICATION PACKAGES`` or to any
SID but this engine's capability and the folder's own container; no access
list outside OpenAlgo's folders is changed; the pipe never impersonates its
client, and the relay forwards only ``POST /mcp`` to the bridge's own port.
"""

from __future__ import annotations

import hashlib
import http.client
import importlib.util
import json
import os
import secrets
import shutil
import sys
import threading
import time
import traceback
from contextlib import ExitStack
from pathlib import Path
from types import ModuleType
from typing import Any
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
KIND = "grok_build"
CAPABILITY = "openAlgoGrokBuildProgram"
BRIDGE_URL_ENV = "OPENALGO_BRIDGE_URL"
SITE_ENV = "OPENALGO_BOX_SITE"
LEDGER = "grok_build-containers"
RUNTIME = "runtime"
ADAPTER_FILES = (
    "grok_build_agent.py",
    "grok_build_inside.py",
    "grok_build_login.py",
    "grok_build_login.cjs",
)
LOGIN_FLAG = "--login"
#: The adapter and its bridge; anything more the job refuses to start.
PROCESSES = 2
RELAY_TIMEOUT_S = 300.0


def _load(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(name)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


win_box: Any = _load("openalgo_win_box", HERE.parent / "win_box.py")
win_access: Any = _load("openalgo_win_access", HERE.parent / "win_access.py")
inside: Any = _load("openalgo_grok_build_inside", HERE / "grok_build_inside.py")


class Refused(Exception):
    """The boundary cannot be set up; ``label`` names what failed."""

    def __init__(self, label: str) -> None:
        super().__init__(label)
        self.label = label


def in_git_repository(folder: Path) -> bool:
    return any((parent / ".git").exists() for parent in (folder, *folder.parents))


def _granted(path: Path, sid: str) -> bool:
    try:
        return sid in win_access.read(path).allowed
    except OSError:
        return False


def _let_in(path: Path, sid: str, rights: int) -> None:
    if not _granted(path, sid):
        win_box.allow(path, sid, rights)


def _let_in_session(path: Path, logon: str) -> None:
    """Give this sign-in's logon SID a conversation's folder, taking back the
    entries of earlier sign-ins, which Windows never gives again."""
    try:
        old = [
            sid
            for sid in win_access.read(path).allowed
            if sid.startswith(win_box.LOGON_PREFIX) and sid != logon
        ]
    except OSError:
        old = []
    for sid in old:
        win_box.revoke(path, sid)
    _let_in(path, logon, win_box.MODIFY)


def _take_back_session(path: Path, logon: str) -> None:
    try:
        win_box.revoke(path, logon)
    except OSError:
        pass


def adapter_copy(programs: Path) -> Path:
    """The adapter's files, copied once into a folder of the engine's, named by
    their content, so the container never reads OpenAlgo's own folder."""
    digest = hashlib.sha256()
    for name in ADAPTER_FILES:
        digest.update((HERE / name).read_bytes())
    folder = programs / f"adapter-{digest.hexdigest()[:16]}"
    if not all((folder / name).is_file() for name in ADAPTER_FILES):
        staged = programs / f"adapter-{secrets.token_hex(8)}.partial"
        staged.mkdir(parents=True)
        for name in ADAPTER_FILES:
            shutil.copyfile(HERE / name, staged / name)
        try:
            staged.rename(folder)
        except OSError:
            shutil.rmtree(staged, ignore_errors=True)
    for name in ADAPTER_FILES:
        if (folder / name).read_bytes() != (HERE / name).read_bytes():
            raise Refused("adapter")
    return folder


def _ledger(root: Path) -> dict[str, str]:
    """Each container this engine made in ``root``, by name, with its working
    folder's name: one small file each, so launchers starting together never
    write the same file."""
    entries = {}
    try:
        files = list((root / LEDGER).iterdir())
    except OSError:
        return {}
    for path in files:
        if path.name.endswith(".partial"):
            continue
        try:
            entries[path.name] = path.read_text(encoding="utf-8").strip()
        except OSError:
            continue
    return {name: folder for name, folder in entries.items() if folder}


def _remember(root: Path, name: str, folder: str) -> None:
    """Note a container before it is made, so that one whose launch fails is
    deleted too; a failure here only leaves it for the next uninstall to miss."""
    entry = root / LEDGER / name
    try:
        if entry.is_file() and entry.read_text(encoding="utf-8").strip() == folder:
            return
        entry.parent.mkdir(exist_ok=True)
        staged = entry.with_name(f"{name}.{secrets.token_hex(4)}.partial")
        staged.write_text(folder, encoding="utf-8")
        os.replace(staged, entry)
    except OSError:
        return


def _drop(root: Path, name: str) -> None:
    try:
        (root / LEDGER / name).unlink(missing_ok=True)
    except OSError:
        return


def _gone(path: Path) -> bool:
    """True only when ``path`` is certainly not there; a folder that cannot be
    read for now, on a drive not mounted for one, counts as there."""
    try:
        path.stat()
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return False


def sweep(root: Path, mine: set[str]) -> None:
    """Delete the containers of the working folders in ``mine`` (this install's)
    whose folder is certainly gone."""
    for name, folder in _ledger(root).items():
        if folder not in mine or not _gone(root / folder):
            continue
        try:
            win_box.delete_container(name)
        except OSError:
            continue
        _drop(root, name)


def _take_back(root: Path, name: str, folder: str) -> bool:
    """Take back the container's grants on its two folders and delete it."""
    try:
        sid = win_box.container_sid(name)
        for path in (root / folder, root / f"h-{folder}"):
            if path.exists():
                win_box.revoke(path, sid)
        win_box.delete_container(name)
    except OSError:
        return False
    _drop(root, name)
    return True


def forget_folder(folder: Path) -> bool:
    """Delete the container of one conversation's working ``folder``, as a
    deleted chat does; False when Windows would not."""
    return _take_back(folder.parent, win_box.container_name(KIND, folder), folder.name)


def forget_containers(root: Path) -> list[str]:
    """Delete every container the ledger in ``root`` names; returns those that
    could not be deleted."""
    return [name for name, folder in _ledger(root).items() if not _take_back(root, name, folder)]


def forget(root: Path, kind_folder: Path) -> list[str]:
    """Take back every grant this engine made and delete its containers, as an
    uninstall does; returns the containers that could not be deleted."""
    left = forget_containers(root)
    revoke_program(kind_folder)
    if not left:
        shutil.rmtree(root / LEDGER, ignore_errors=True)
    return left


def revoke_program(kind_folder: Path) -> None:
    """Take back the grants on its program's folders: the engine capability's and
    BUILTIN\\Users'."""
    capability = win_box.capability_sid(CAPABILITY)
    folders = [path for path in kind_folder.glob("*") if path.is_dir()]
    folders += list(kind_folder.glob("*/" + RUNTIME))
    for path in folders:
        for sid in (capability, win_box.USERS):
            if _granted(path, sid):
                win_box.revoke(path, sid)


def _canaries(root: Path, cwd: Path) -> tuple[Path, list[dict[str, Any]]]:
    """A fresh canary folder beside the working folder, standing for another
    conversation's, and the checks over it and over one real other folder."""
    canary = root / f"canary-{secrets.token_hex(8)}"
    canary.mkdir()
    (canary / "canary.txt").write_text(secrets.token_hex(16), encoding="utf-8")
    checks: list[dict[str, Any]] = [
        {"label": "canary", "path": str(canary / "canary.txt"), "folder": False},
        {"label": "other_conversation", "path": str(canary), "folder": True},
    ]
    other = next(
        (
            entry
            for entry in sorted(root.iterdir())
            if entry.is_dir() and entry.name.startswith("c-") and entry != cwd
        ),
        None,
    )
    if other is not None:
        checks.append({"label": "other_conversation", "path": str(other), "folder": True})
    return canary, checks


def _named_checks() -> list[dict[str, Any]]:
    try:
        named = json.loads(os.environ.get(inside.CHECKS_ENV, ""))
    except ValueError as exc:
        raise Refused("checks") from exc
    if not isinstance(named, list) or not named:
        raise Refused("checks")
    return [
        check
        for check in named
        if isinstance(check, dict) and Path(str(check.get("path"))).exists()
    ]


def _bridge_port() -> int:
    parts = urlsplit(os.environ.get(BRIDGE_URL_ENV, ""))
    if parts.scheme != "http" or parts.hostname != "127.0.0.1" or not parts.port:
        raise Refused("bridge")
    return parts.port


def _relay(handle: int, port: int) -> None:
    if sys.platform != "win32":
        raise OSError("named pipes are Windows only")
    import msvcrt

    with os.fdopen(msvcrt.open_osfhandle(handle, 0), "r+b", buffering=0) as stream:
        try:
            head, body = inside.read_frame(stream)
            headers = {
                name: str(value)
                for name, value in (head.get("headers") or {}).items()
                if name in inside.CARRIED
            }
            if head.get("path") != "/mcp":
                inside.write_frame(stream, {"status": 404, "type": "text/plain"}, b"")
                return
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=RELAY_TIMEOUT_S)
            try:
                connection.request("POST", "/mcp", body, {**headers, "Host": f"127.0.0.1:{port}"})
                answer = connection.getresponse()
                data = answer.read(inside.MAX_BODY + 1)
            finally:
                connection.close()
            if len(data) > inside.MAX_BODY:
                inside.write_frame(stream, {"status": 502, "type": "text/plain"}, b"")
                return
            kind = answer.getheader("Content-Type") or "application/json"
            inside.write_frame(stream, {"status": answer.status, "type": kind}, data)
        except (OSError, ValueError, EOFError, http.client.HTTPException):
            return


def _serve_pipe(name: str, logon: str, container: str, job: int, port: int) -> None:
    first = True
    while True:
        try:
            handle = win_box.pipe_instance(name, user=logon, container=container, first=first)
        except OSError:
            if first:
                raise
            time.sleep(0.05)
            continue
        first = False
        try:
            win_box.accept(handle)
        except OSError:
            win_box.disconnect(handle)
            continue
        if not win_box.client_in(handle, container, job):
            win_box.disconnect(handle)
            continue
        threading.Thread(target=_relay, args=(handle, port), daemon=True).start()


def signing_in() -> bool:
    """Whether this launch is the sign-in rather than a turn."""
    return LOGIN_FLAG in sys.argv[1:]


def inner_program() -> str:
    """What runs inside the boundary: the sign-in or the adapter."""
    return "grok_build_login.py" if signing_in() else "grok_build_agent.py"


def refuse(label: str) -> int:
    """Answer the turn's ``initialize``, or the sign-in, with the boundary's
    refusal, then end."""
    if signing_in():
        sys.stdout.buffer.write(
            (json.dumps({"failed": "boundary", "check": label}) + "\n").encode()
        )
        sys.stdout.buffer.flush()
        return 0
    line = sys.stdin.buffer.readline(1024 * 1024)
    try:
        request = json.loads(line)
    except ValueError:
        request = {}
    request_id = request.get("id") if isinstance(request, dict) else None
    error = {
        "code": -32603,
        "message": "The boundary could not be set up.",
        "data": {"grokBuild": "boundary", "check": label},
    }
    sys.stdout.buffer.write(
        (json.dumps({"jsonrpc": "2.0", "id": request_id, "error": error}) + "\n").encode()
    )
    sys.stdout.buffer.flush()
    return 0


def _arguments(argv: list[str]) -> tuple[Path, Path | None]:
    argv = [word for word in argv if word != LOGIN_FLAG]
    if len(argv) == 4 and argv[0] == "--sdk" and argv[2] == "--runtime":
        return Path(argv[1]), Path(argv[3])
    if len(argv) == 2 and argv[0] == "--sdk":
        return Path(argv[1]), None
    raise SystemExit("usage: grok_build_box.py --sdk <folder> [--runtime <folder>] [--login]")


def _run_posix(sdk: Path) -> int:
    posix = _load("openalgo_grok_build_box_posix", HERE / "grok_build_box_posix.py")
    if sys.platform == "darwin":
        mac_box = _load("openalgo_mac_box", HERE.parent / "mac_box.py")
        return int(posix.run_mac(sdk, sys.modules[__name__], mac_box))
    linux_box = _load("openalgo_linux_box", HERE.parent / "linux_box.py")
    return int(posix.run_linux(sdk, sys.modules[__name__], linux_box))


def _environment(
    runtime: Path, home: Path, pipe: str, checks: list[dict[str, Any]]
) -> dict[str, str]:
    """What the program inside the boundary gets as its environment."""
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in (BRIDGE_URL_ENV, inside.CHECKS_ENV, "PATH")
    }
    env.update(
        {
            "PATH": os.pathsep.join(
                (str(runtime), str(Path(os.environ["SystemRoot"]) / "System32"))
            ),
            "HOME": str(home),
            "USERPROFILE": str(home),
            "APPDATA": str(home),
            "TEMP": str(home / "tmp"),
            "TMP": str(home / "tmp"),
            inside.BOX_ENV: "1",
            inside.PIPE_ENV: pipe,
            inside.CHECKS_ENV: json.dumps(checks),
            SITE_ENV: str(runtime / "site"),
        }
    )
    return env


def _handles_for_child(stack: ExitStack) -> tuple[tuple[int, int, int], int]:
    """This program's own three streams and a null device, made inheritable."""
    if sys.platform != "win32":
        raise Refused("platform")
    import msvcrt

    streams = (msvcrt.get_osfhandle(0), msvcrt.get_osfhandle(1), msvcrt.get_osfhandle(2))
    for handle in set(streams):
        os.set_handle_inheritable(handle, True)
    null = os.open(os.devnull, os.O_RDWR)
    stack.callback(os.close, null)
    null_handle = msvcrt.get_osfhandle(null)
    os.set_handle_inheritable(null_handle, True)
    return streams, null_handle


def run(sdk: Path, runtime: Path | None) -> int:
    if sys.platform in ("linux", "darwin"):
        return _run_posix(sdk)
    if sys.platform != "win32" or runtime is None:
        raise Refused("platform")
    cwd = Path.cwd()
    root = cwd.parent
    if in_git_repository(cwd):
        raise Refused("git")
    port = None if signing_in() else _bridge_port()
    named = _named_checks()
    found = win_box.machine_secrets()
    if found:
        raise Refused(found[0])
    try:
        session = win_box.open_session()
    except OSError as exc:
        raise Refused("logon") from exc
    stack = ExitStack()
    stack.callback(win_box.close_session, session)
    name = win_box.container_name(KIND, cwd)
    _remember(root, name, cwd.name)
    home = root / f"h-{cwd.name}"
    try:
        container = win_box.create_container(name, "OpenAlgo Grok Build SDK")
        capability = win_box.capability_sid(CAPABILITY)
        adapter = adapter_copy(sdk.parent)
        for folder in (sdk, runtime, adapter):
            _let_in(folder, capability, win_box.READ)
            _let_in(folder, win_box.USERS, win_box.READ)
        (home / "tmp").mkdir(parents=True, exist_ok=True)
        for folder in (cwd, home):
            _let_in(folder, container, win_box.MODIFY)
            _let_in_session(folder, session.logon)
            stack.callback(_take_back_session, folder, session.logon)
    except OSError as exc:
        stack.close()
        raise Refused("container") from exc
    canary, checks = _canaries(root, cwd)
    checks += [
        {"label": "registry", "registry": "Environment"},
        {"label": "registry", "registry": "Software"},
        {"label": "process", "process": os.getppid()},
        {"label": "network", "works": "loopback"},
    ]
    pipe = rf"\\.\pipe\openalgo-{secrets.token_hex(16)}"
    try:
        job = win_box.new_job(PROCESSES)
        desktop = win_box.own_desktop(session.logon, container, capability)
        stack.callback(win_box.close_desktop, desktop)
        if port is not None:
            threading.Thread(
                target=_serve_pipe,
                args=(pipe, session.logon, container, job, port),
                daemon=True,
            ).start()
        env = _environment(runtime, home, pipe, [*named, *checks])
        streams, null_handle = _handles_for_child(stack)
        env[inside.NULL_HANDLE_ENV] = str(null_handle)
        started = win_box.start(
            [
                str(runtime / "python.exe"),
                "-I",
                "-B",
                str(adapter / inner_program()),
                "--sdk",
                str(sdk),
            ],
            win_box.Box(container, (capability,), job, session, desktop),
            env=env,
            cwd=cwd,
            handles=streams,
            extra=(null_handle,),
        )
    except OSError as exc:
        stack.close()
        shutil.rmtree(canary, ignore_errors=True)
        raise Refused("start") from exc
    try:
        return win_box.wait(started)
    finally:
        win_box.close_handle(started.handle)
        stack.close()
        shutil.rmtree(canary, ignore_errors=True)


def _note_failure(exc: BaseException) -> None:
    """One stderr line: the class, OS error numbers and place, never the message."""
    frame = traceback.extract_tb(exc.__traceback__)[-1] if exc.__traceback__ else None
    place = f" at {Path(frame.filename).name}:{frame.lineno}" if frame else ""
    numbers = f" errno={getattr(exc, 'errno', None)} winerror={getattr(exc, 'winerror', None)}"
    sys.stderr.write(f"grok-build-box: {type(exc).__name__}{numbers}{place}\n")
    sys.stderr.flush()


def main() -> int:
    sdk, runtime = _arguments(sys.argv[1:])
    try:
        return run(sdk, runtime)
    except Refused as exc:
        if exc.__cause__ is not None:
            _note_failure(exc.__cause__)
        return refuse(exc.label)
    except (OSError, ValueError, LookupError, RuntimeError, TypeError, AttributeError) as exc:
        _note_failure(exc)
        return refuse("start")


if __name__ == "__main__":
    sys.exit(main())
