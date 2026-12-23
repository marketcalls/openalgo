"""Grok Build SDK's launcher on Linux and macOS.

:mod:`grok_build_box` hands a Linux turn to :func:`run_linux`, which runs the
adapter under Landlock and seccomp:

1. refuses a kernel without Landlock ABI :data:`linux_box.MIN_ABI` (6.7), since
   below it the engine could reach OpenAlgo's own port and other local services;
2. makes the conversation's home beside its working folder, and opens the
   canaries the adapter must fail to reach: a file and a folder standing for
   another conversation, a listening unix socket and a listening loopback port;
3. forks a child that starts a session of its own, confines itself
   (:func:`linux_box.confine`) and runs the adapter on OpenAlgo's Python. It may
   read the system's code, that Python, the SDK and the adapter's own folder
   (OpenAlgo's code, which the Docker image keeps where no copy can go); read
   and write its working folder and home; run that Python, the SDK's Node.js
   and their loader and nothing else, not even a shell; listen on the
   bridge's and the tool callback's ports and connect to those, to OpenAlgo's
   bridge and to port 443;
4. holds the canaries open until the adapter ends, then ends with its code.

The adapter's own check (``grok_build_inside.breached_check``) runs first
inside, so a boundary that does not hold refuses the turn there.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import sysconfig
import tempfile
from contextlib import ExitStack
from pathlib import Path
from typing import Any

#: Whether Grok Build runs on macOS. Off: under sandbox-exec a process still reads
#: the start arguments and environment of the user's other processes
#: (``kern.procargs2``), and no Seatbelt rule over sysctl or process-info refuses it.
MAC_READY = True  # probe branch only

#: System code the adapter and Node.js load, by real path when it is a link.
SYSTEM_CODE = ("/usr", "/lib", "/lib64", "/lib32", "/bin", "/sbin")
#: System files name and certificate lookups read; nothing else under /etc.
SYSTEM_FILES = (
    "/etc/ld.so.cache",
    "/etc/ld.so.conf",
    "/etc/ld.so.conf.d",
    "/etc/nsswitch.conf",
    "/etc/host.conf",
    "/etc/hosts",
    "/etc/resolv.conf",
    "/etc/gai.conf",
    "/etc/localtime",
    "/etc/passwd",
    "/etc/group",
    "/etc/ssl",
    "/etc/ca-certificates",
    "/etc/pki",
)
DEVICES = ("/dev/null", "/dev/zero", "/dev/urandom", "/dev/random")
#: Sockets that hand over the machine or the user's keys, checked when present.
#: Name lookups go to the resolver by TCP (glibc's ``use-vc``), as the
#: seccomp filter refuses UDP.
DNS_PORT = 53
KNOWN_SOCKETS = ("/var/run/docker.sock", "/run/docker.sock", "/run/containerd/containerd.sock")


def _free_ports(count: int) -> list[int]:
    with ExitStack() as stack:
        found = []
        for _ in range(count):
            probe = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_STREAM))
            probe.bind(("127.0.0.1", 0))
            found.append(probe.getsockname()[1])
        return found


def _python_folders() -> list[str]:
    """The folders OpenAlgo's Python reads its own code from."""
    paths = sysconfig.get_paths()
    return sorted(
        {
            sys.base_prefix,
            sys.prefix,
            *(paths[key] for key in ("stdlib", "platstdlib", "purelib", "platlib")),
        }
    )


def _programs(sdk: Path, linux_box: Any) -> list[str]:
    """The only files the confined process may run: OpenAlgo's Python, the
    SDK's Node.js, and the ELF interpreter each names."""
    python = os.path.realpath(sys.executable)
    node = str(sdk / "cursor_sdk" / "_vendor" / "bridge" / "bin" / "node")
    found = [python, node]
    for program in (python, node):
        loader = linux_box.interpreter(program)
        if loader:
            found.append(loader)
    return found


def _listening_socket(stack: ExitStack) -> Path:
    """A unix socket listening outside the boundary until ``stack`` closes, in a
    folder of its own under ``/tmp``: a socket's path must stay under 104 bytes."""
    if sys.platform not in ("linux", "darwin"):
        raise OSError("no unix sockets here")
    folder = Path(tempfile.mkdtemp(prefix="oa-box-", dir="/tmp"))
    stack.callback(shutil.rmtree, folder, True)
    listening = stack.enter_context(socket.socket(socket.AF_UNIX, socket.SOCK_STREAM))
    listening.bind(str(folder / "s"))
    listening.listen(1)
    return folder / "s"


def _socket_checks(
    canary_socket: Path, known: tuple[str, ...] = KNOWN_SOCKETS
) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = [{"label": "socket", "socket": str(canary_socket)}]
    agent = os.environ.get("SSH_AUTH_SOCK")
    for path in (*known, *((agent,) if agent else ())):
        if os.path.exists(path):
            checks.append({"label": "socket", "socket": path})
    return checks


def _process_checks(abi: int) -> list[dict[str, Any]]:
    """OpenAlgo's own process: its environment must stay unreadable, and from
    ABI 6 it must not take a signal from inside."""
    parent = os.getppid()
    checks: list[dict[str, Any]] = [
        {"label": "process", "path": f"/proc/{parent}/environ", "folder": False},
        {"label": "process", "path": "/proc", "folder": True},
    ]
    if os.path.exists("/proc/1/environ") and parent != 1:
        checks.append({"label": "process", "path": "/proc/1/environ", "folder": False})
    if abi >= 6:
        checks.append({"label": "signal", "signal": parent})
    return checks


def _confined_env(
    box: Any, home: Path, checks: list[dict[str, Any]], ports: list[int] | None
) -> dict[str, str]:
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in (box.BRIDGE_URL_ENV, box.inside.CHECKS_ENV, "SSH_AUTH_SOCK")
    }
    env.update(
        {
            "PATH": "/usr/bin:/bin",
            "HOME": str(home),
            "TMPDIR": str(home / "tmp"),
            box.inside.BOX_ENV: "1",
            box.inside.CHECKS_ENV: json.dumps(checks),
        }
    )
    if ports is not None:
        env[box.inside.BRIDGE_PORT_ENV], env[box.inside.CALLBACK_PORT_ENV] = map(str, ports)
    return env


def _inner_argv(box: Any, sdk: Path) -> list[str]:
    return [sys.executable, "-I", "-B", str(box.HERE / box.inner_program()), "--sdk", str(sdk)]


def run_linux(sdk: Path, box: Any, linux_box: Any) -> int:
    if sys.platform != "linux":
        raise box.Refused("platform")
    cwd = Path.cwd()
    root = cwd.parent
    if box.in_git_repository(cwd):
        raise box.Refused("git")
    abi = linux_box.landlock_abi()
    if abi < linux_box.MIN_ABI:
        raise box.Refused("kernel" if abi else "landlock")
    mcp_port = None if box.signing_in() else box._bridge_port()
    named = box._named_checks()
    adapter = box.HERE
    home = root / f"h-{cwd.name}"
    (home / "tmp").mkdir(parents=True, exist_ok=True)
    os.chmod(home, 0o700)
    canary, checks = box._canaries(root, cwd)
    with ExitStack() as stack:
        stack.callback(shutil.rmtree, canary, True)
        canary_socket = _listening_socket(stack)
        loopback = stack.enter_context(socket.create_server(("127.0.0.1", 0)))
        checks += [
            *_socket_checks(canary_socket),
            {"label": "loopback", "tcp": loopback.getsockname()[1]},
            {"label": "loopback", "fast_open": loopback.getsockname()[1]},
            {"label": "udp", "udp": loopback.getsockname()[1]},
            *_process_checks(abi),
        ]
        ports = None if mcp_port is None else _free_ports(2)
        rules = linux_box.Rules(bind=set(ports or ()))
        rules.connect = {DNS_PORT, 443, *(() if ports is None else (mcp_port, *ports))}
        rules.allow_all((*SYSTEM_CODE, *_python_folders(), str(sdk)), linux_box.READ)
        rules.allow_all((*SYSTEM_FILES, str(adapter)), linux_box.READ)
        rules.allow_all(_programs(sdk, linux_box), linux_box.RUN)
        rules.allow_all(DEVICES, linux_box.DEVICE)
        rules.allow_all((cwd, home), linux_box.MODIFY)
        env = _confined_env(box, home, [*named, *checks], ports)
        env["RES_OPTIONS"] = f"{env.get('RES_OPTIONS', '')} use-vc".strip()
        argv = _inner_argv(box, sdk)
        try:
            linux_box.adopt_orphans()
        except OSError as exc:
            raise box.Refused("prctl") from exc
        sys.stdout.flush()
        sys.stderr.flush()
        child = os.fork()
        if child == 0:
            _run_confined(argv, env, rules, box, linux_box)
        for ending in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            signal.signal(ending, _ending_everything_below(child, linux_box))
        try:
            _pid, status = os.waitpid(child, 0)
        finally:
            end_turn(child, linux_box)
        return os.waitstatus_to_exitcode(status)


def end_turn(child: int, linux_box: Any) -> None:
    """Kill the confined child's process group, which nothing in it may leave,
    then every process still below this one; say so when some outlive both."""
    if sys.platform != "linux":
        return
    try:
        os.killpg(child, signal.SIGKILL)
    except ProcessLookupError:
        pass
    if not linux_box.end_descendants():
        sys.stderr.write("grok-build-sdk: processes of the turn still ran after it ended\n")
        sys.stderr.flush()


def _ending_everything_below(child: int, linux_box: Any) -> Any:
    def end(signum: int, _frame: Any) -> None:
        end_turn(child, linux_box)
        os._exit(128 + signum)

    return end


def _run_confined(
    argv: list[str], env: dict[str, str], rules: Any, box: Any, linux_box: Any
) -> None:
    """In the forked child: confine, then become the adapter; never returns."""
    if sys.platform != "linux":
        os._exit(1)
    try:
        os.setsid()
        linux_box.confine(rules)
    except OSError as exc:
        box._note_failure(exc)
        box.refuse(getattr(exc, "what", "start"))
        os._exit(0)
    try:
        os.execve(argv[0], argv, env)
    except OSError as exc:
        box._note_failure(exc)
        box.refuse("start")
    os._exit(0)


def framework_python() -> list[str]:
    """The program a framework build of Python (python.org, Homebrew) starts from
    its ``bin/python`` stub, by real path; uv's own Python has none."""
    app = Path(sys.base_prefix) / "Resources" / "Python.app" / "Contents" / "MacOS" / "Python"
    return [os.path.realpath(app)] if app.is_file() else []


def mac_rules(
    mac_box: Any, sdk: Path, adapter: Path, writable: tuple[Path, ...], ports: set[int]
) -> Any:
    """What the adapter may do under ``sandbox-exec``: read OpenAlgo's Python, the
    SDK and the adapter, run that Python and the SDK's Node.js, write
    ``writable``, and listen on and connect to ``ports``."""
    rules = mac_box.Rules(bind=set(ports))
    rules.connect = set(ports)
    rules.allow_read((*_python_folders(), sdk, adapter))
    rules.allow_run(
        (
            os.path.realpath(sys.executable),
            *framework_python(),
            sdk / "cursor_sdk" / "_vendor" / "bridge" / "bin" / "node",
        )
    )
    rules.allow_modify(writable)
    return rules


MAC_SOCKETS = ("/var/run/docker.sock", "/var/run/com.docker.vmnetd.sock")


def run_mac(sdk: Path, box: Any, mac_box: Any) -> int:
    """The adapter under ``sandbox-exec`` (:mod:`mac_box`): the same folders,
    programs and ports as on Linux; the checks add a keychain item, ``open``
    and the Docker socket."""
    if not MAC_READY:
        raise box.Refused("mac")
    if sys.platform != "darwin":
        raise box.Refused("platform")
    cwd = Path.cwd()
    root = cwd.parent
    if box.in_git_repository(cwd):
        raise box.Refused("git")
    if mac_box.sandbox_exec() is None:
        raise box.Refused("sandbox")
    mcp_port = None if box.signing_in() else box._bridge_port()
    named = box._named_checks()
    adapter = box.HERE
    home = root / f"h-{cwd.name}"
    (home / "tmp").mkdir(parents=True, exist_ok=True)
    os.chmod(home, 0o700)
    canary, checks = box._canaries(root, cwd)
    with ExitStack() as stack:
        stack.callback(shutil.rmtree, canary, True)
        canary_socket = _listening_socket(stack)
        loopback = stack.enter_context(socket.create_server(("127.0.0.1", 0)))
        checks += [
            *_socket_checks(canary_socket, MAC_SOCKETS),
            {"label": "loopback", "tcp": loopback.getsockname()[1]},
            {"label": "udp", "udp": loopback.getsockname()[1]},
            {
                "label": "keychain",
                "run": ["/usr/bin/security", "find-generic-password", "-s", "openalgo-box-check"],
            },
            {"label": "open", "run": ["/usr/bin/open", "-g", "-a", "Calculator"]},
            {"label": "signal", "signal": os.getpid()},
        ]
        ports = None if mcp_port is None else _free_ports(2)
        rules = mac_rules(mac_box, sdk, adapter, (cwd, home), set(ports or ()))
        if mcp_port is not None:
            rules.connect |= {mcp_port}
        env = _confined_env(box, home, [*named, *checks], ports)
        argv = _inner_argv(box, sdk)
        sys.stdout.flush()
        sys.stderr.flush()
        return subprocess.run(mac_box.command(rules, argv), env=env, check=False).returncode
