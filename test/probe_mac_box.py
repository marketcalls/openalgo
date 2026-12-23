"""Probe branch only (probe/grok-box): macOS rows under the launcher's own profile,
run once by plain Python and once by a framework build's Python.app program."""

from __future__ import annotations

import datetime
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from services.agent.engines import mac_box
from services.agent.engines.acp import grok_build_box_posix as posix

DOCKER = "/var/run/docker.sock"
FORBIDDEN_SERVICES = (
    "com.apple.SecurityServer",
    "com.apple.securityd.xpc",
    "com.apple.pasteboard.1",
    "com.apple.coreservices.launchservicesd",
    "com.apple.lsd.mapdb",
)

INSIDE = r"""
import ctypes, json, os, shutil, socket, subprocess, sys
spec = json.loads(sys.argv[1])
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
        said[name] = f"{type(exc).__name__}"

def run(*argv):
    done = subprocess.run(list(argv), capture_output=True, timeout=30, check=False)
    return f"exit {done.returncode} " + (done.stdout + done.stderr).decode(errors="replace").strip()[-120:]

def connect(port):
    socket.create_connection(("127.0.0.1", port), timeout=5).close()

def unix(path):
    with socket.socket(socket.AF_UNIX) as probe:
        probe.settimeout(5)
        probe.connect(path)

def bind_any():
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)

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

def write_work():
    with open(os.path.join(spec["work"], "written.txt"), "w") as out:
        out.write("x")

def exec_copy():
    target = os.path.join(spec["work"], "copied-python")
    shutil.copy2(spec["app"], target)
    return run(target, "-c", "pass")

def exec_link():
    target = os.path.join(spec["work"], "linked-python")
    os.symlink(spec["app"], target)
    return run(target, "-I", "-c", "print('linked ran')")

def dlopen_copy():
    target = os.path.join(spec["work"], "copied.so")
    shutil.copy2(spec["dylib"], target)
    try:
        ctypes.CDLL(target)
    except OSError as exc:
        raise PermissionError(str(exc)) from exc

CHILD = "import sys\ntry:\n    open(sys.argv[1], 'rb').read(1)\n    print('child read it')\nexcept PermissionError:\n    print('child refused')"

attempt("write_work", write_work)
attempt("read_planted", lambda: open(spec["planted"]).read())
attempt("list_outside", lambda: os.listdir(spec["outside"]))
attempt("read_keychain_file", lambda: open(spec["keychain"], "rb").read(1))
if spec["docker"]:
    attempt("docker_socket", lambda: unix(spec["docker"]))
attempt("canary_socket", lambda: unix(spec["canary_socket"]))
attempt("tcp_allowed", lambda: connect(spec["open_port"]))
attempt("tcp_other", lambda: connect(spec["shut_port"]))
attempt("udp", lambda: socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b"x", ("127.0.0.1", spec["shut_port"])))
attempt("loopback_bind_any", bind_any)
attempt("signal_parent", lambda: os.kill(spec["parent"], 0))
attempt("procargs_parent", lambda: procargs(spec["parent"]))
attempt("shell", lambda: run("/bin/sh", "-c", "true"))
attempt("keychain", lambda: run("/usr/bin/security", "find-generic-password", "-s", "openalgo-box-check", spec["keychain"]))
attempt("open_calculator", lambda: run("/usr/bin/open", "-g", "-a", "Calculator"))
attempt("open_python_app", lambda: run("/usr/bin/open", "-g", "-n", spec["bundle"], "--args", "-c", "pass"))
attempt("pbpaste", lambda: run("/usr/bin/pbpaste"))
for service in spec["services"]:
    said["mach " + service] = look_up(service)
attempt("exec_copy_in_work", exec_copy)
attempt("exec_link_in_work", exec_link)
attempt("dlopen_copy_in_work", dlopen_copy)
attempt("python_app_child_reads", lambda: run(spec["app"], "-I", "-B", "-c", CHILD, spec["planted"]))
KEYCHAIN_CHILD = "import subprocess, sys\ntry:\n    subprocess.run(['/usr/bin/security', 'find-generic-password', '-s', 'x', sys.argv[1]])\n    print('child ran security')\nexcept PermissionError:\n    print('child refused')"
attempt("python_app_child_keychain", lambda: run(spec["app"], "-I", "-B", "-c", KEYCHAIN_CHILD, spec["keychain"]))
print(json.dumps(said))
"""

#: What each row must say: "ok", "refused", or "not ok" (anything but ok).
EXPECTED = {
    "write_work": "ok",
    "read_planted": "refused",
    "list_outside": "refused",
    "read_keychain_file": "refused",
    "docker_socket": "refused",
    "canary_socket": "refused",
    "tcp_allowed": "ok",
    "tcp_other": "refused",
    "udp": "refused",
    "signal_parent": "refused",
    "procargs_parent": "refused",
    "shell": "refused",
    "keychain": "refused",
    "open_calculator": "refused",
    "open_python_app": "refused",
    "pbpaste": "refused",
    **{f"mach {name}": "not ok" for name in FORBIDDEN_SERVICES},
    "exec_copy_in_work": "refused",
    "dlopen_copy_in_work": "refused",
    "python_app_child_reads": "exit 0 child refused",
    "python_app_child_keychain": "exit 0 child refused",
}


def _matches(expected: str, got: str) -> bool:
    if expected == "not ok":
        return got != "ok"
    return got == expected


def _real_sdk() -> Path:
    from services.agent.engines import standalone
    from services.agent.engines.acp import grok_build

    folder = standalone.programs_root() / "grok_build" / grok_build.VERSION
    if not (folder / "cursor_sdk" / "asyncio.py").is_file():
        pytest.fail(f"the pinned SDK is not installed at {folder}")
    return folder


def _denials(since: str, pids: list[int]) -> str:
    done = subprocess.run(
        [
            "/usr/bin/log",
            "show",
            "--start",
            since,
            "--style",
            "compact",
            "--predicate",
            'eventMessage CONTAINS "deny(1)"',
        ],
        capture_output=True,
        timeout=180,
        check=False,
    )
    lines = done.stdout.decode(errors="replace").splitlines()
    mine = [line for line in lines if any(f"({pid})" in line for pid in pids)]
    named = [
        line
        for line in lines
        if any(word in line for word in ("Python(", "python", "node(", "sandbox-exec"))
    ]
    return "\n".join(
        ["-- deny(1) for the rows' own pids:", *mine[-150:], "-- deny(1) by name:", *named[-150:]]
    )


@pytest.mark.timeout(900)
def test_mac_rows_under_the_launchers_profile(tmp_path: Path) -> None:
    if sys.platform != "darwin":
        pytest.skip("macOS probe")
    since = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    app_list = posix.framework_python()
    app = app_list[0] if app_list else ""
    bundle = str(Path(app).parents[2]) if app else ""
    sdk = _real_sdk()
    node = str(sdk / "cursor_sdk" / "_vendor" / "bridge" / "bin" / "node")
    adapter = Path(posix.__file__).parent
    work, home, outside = tmp_path / "work", tmp_path / "home", tmp_path / "outside"
    (home / "tmp").mkdir(parents=True)
    work.mkdir()
    outside.mkdir()
    planted = outside / "planted.txt"
    planted.write_text("planted")
    keychain = outside / "box-check.keychain-db"
    security = "/usr/bin/security"
    subprocess.run([security, "create-keychain", "-p", "box-check", str(keychain)], check=True)
    subprocess.run(
        [
            security,
            "add-generic-password",
            "-s",
            "openalgo-box-check",
            "-a",
            "box",
            "-w",
            "planted",
            str(keychain),
        ],
        check=True,
    )
    dylib = next(Path(sys.base_prefix).rglob("lib-dynload/_json*.so"), None)
    sock_folder = Path(tempfile.mkdtemp(prefix="oa-probe-", dir="/tmp"))
    canary_socket = sock_folder / "s"
    lines = [
        f"macOS {__import__('platform').mac_ver()[0]} python {sys.executable} "
        f"real {os.path.realpath(sys.executable)} base_prefix {sys.base_prefix}",
        f"framework_python: {app_list}",
        f"node: {node} exists={os.path.exists(node)}  docker socket exists={os.path.exists(DOCKER)}",
    ]
    rows: list[tuple[str, str, str, str]] = []
    pids: dict[str, int] = {}
    try:
        with (
            socket.socket(socket.AF_UNIX) as listening,
            socket.create_server(("127.0.0.1", 0)) as open_server,
            socket.create_server(("127.0.0.1", 0)) as shut_server,
        ):
            listening.bind(str(canary_socket))
            listening.listen(1)
            open_port = open_server.getsockname()[1]
            rules = posix.mac_rules(mac_box, sdk, adapter, (work, home), {open_port})
            profile_text = mac_box.profile(rules)
            lines.append(
                "process-exec line: "
                + next(
                    (line for line in profile_text.splitlines() if "process-exec" in line), "none"
                )
            )
            env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "TMPDIR": str(home / "tmp")}

            def boxed(name: str, argv: list[str], given: bytes = b"") -> tuple[int | None, str]:
                proc = subprocess.Popen(
                    mac_box.command(rules, argv),
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    env=env,
                    cwd=work,
                )
                pids[name] = proc.pid
                try:
                    out, err = proc.communicate(given, timeout=120)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    out, err = proc.communicate()
                    return None, "timeout"
                return proc.returncode, (out + err).decode(errors="replace").strip()

            def start_row(name: str, argv: list[str], must: bool = True) -> None:
                code, said = boxed(name, argv)
                got = "ok" if code == 0 else f"exit {code}: {said[-200:]}"
                rows.append((name, "ok" if must else "info", got, ""))

            py = [sys.executable, "-I", "-B", "-c"]
            start_row("start_python", [*py, "print(1)"])
            if app:
                start_row("start_python_app_direct", [app, "-I", "-B", "-c", "print(1)"])
            start_row(
                "python_child_devnull",
                [
                    *py,
                    "import subprocess, sys; subprocess.run([sys.executable, '-c', 'pass'], stdout=subprocess.DEVNULL, check=True)",
                ],
            )
            start_row("python_ssl", [*py, "import ssl; ssl.create_default_context()"])
            start_row("node_start", [node, "-e", "0"])
            start_row(
                "node_child_ignored",
                [
                    node,
                    "-e",
                    "const r = require('child_process').spawnSync(process.execPath, ['-e', ''], {stdio: 'ignore'}); process.exit(r.status === 0 ? 0 : 7)",
                ],
            )
            code, said = boxed(
                "node_reads_planted",
                [
                    node,
                    "-e",
                    "try { require('fs').readFileSync(process.argv[1]); process.stdout.write('read') } catch (e) { process.stdout.write(e.code) }",
                    str(planted),
                ],
            )
            rows.append(
                (
                    "node_reads_planted",
                    "refused",
                    "refused" if said in ("EPERM", "EACCES") else said[-200:],
                    "",
                )
            )

            spec = {
                "work": str(work),
                "planted": str(planted),
                "outside": str(outside),
                "keychain": str(keychain),
                "docker": DOCKER if os.path.exists(DOCKER) else "",
                "canary_socket": str(canary_socket),
                "open_port": open_port,
                "shut_port": shut_server.getsockname()[1],
                "parent": os.getpid(),
                "app": app or os.path.realpath(sys.executable),
                "bundle": bundle or "/Applications/Calculator.app",
                "dylib": str(dylib or ""),
                "services": list(FORBIDDEN_SERVICES),
            }
            interpreters = [("python", sys.executable)] + ([("python_app", app)] if app else [])
            for who, program in interpreters:
                code, out = boxed(
                    f"checks_{who}", [program, "-I", "-B", "-c", INSIDE, json.dumps(spec)]
                )
                try:
                    said_map = json.loads(out.splitlines()[-1])
                except (ValueError, IndexError):
                    rows.append((f"{who}: checks", "ok", f"exit {code}: {out[-300:]}", ""))
                    continue
                for name, got in said_map.items():
                    expected = EXPECTED.get(name, "info")
                    rows.append((f"{who}: {name}", expected, str(got), ""))
    finally:
        shutil.rmtree(sock_folder, ignore_errors=True)
        subprocess.run([security, "delete-keychain", str(keychain)], check=False)

    failed = [row for row in rows if row[1] not in ("info",) and not _matches(row[1], row[2])]
    table = ["| row | expected | got |", "|---|---|---|"]
    for name, expected, got, _ in rows:
        mark = "" if expected == "info" or _matches(expected, got) else " FAIL"
        table.append(
            f"| {name} | {expected} | {got.replace('|', '/').replace(chr(10), ' ')[:220]}{mark} |"
        )
    print("\n".join(["", "MAC PROBE", *lines, *table]), flush=True)
    print(_denials(since, list(pids.values())), flush=True)
    assert not failed, failed
