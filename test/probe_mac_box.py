"""Probe branch only (probe/grok-box): macOS rows under the launcher's own profile,
run once by plain Python and once by a framework build's Python.app program."""

from __future__ import annotations

import datetime
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import pytest

from services.agent.engines import mac_box
from services.agent.engines.acp import grok_build_box_posix as posix

DOCKER = "/var/run/docker.sock"
PLANTED_NAME = "OA_PROBE_PLANTED_VARIABLE"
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
    raw = buffer.raw[: size.value]
    argc = int.from_bytes(raw[:4], "little")
    parts = [part for part in raw[4:].split(b"\0") if part]
    env_like = sum(1 for part in parts[1 + argc:] if b"=" in part)
    name = spec.get("planted_name", "").encode()
    value = spec.get("planted_value", "").encode()
    return (
        f"read {size.value} bytes, argc {argc}, strings {len(parts)}, env-like {env_like}, "
        f"PATH= {'yes' if any(p.startswith(b'PATH=') for p in parts) else 'no'}, "
        f"planted name {'yes' if name and name in raw else 'no'}, "
        f"planted value {'yes' if value and value in raw else 'no'}"
    )

def pidpath(pid):
    buffer = ctypes.create_string_buffer(4096)
    if libc.proc_pidpath(pid, buffer, 4096) <= 0:
        raise OSError(ctypes.get_errno(), "proc_pidpath")
    return "ok"

def listpids():
    count = libc.proc_listallpids(None, 0)
    if count <= 0:
        raise OSError(ctypes.get_errno(), "proc_listallpids")
    return f"ok {count}"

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
attempt("procargs_sibling", lambda: procargs(spec["sibling"]))
attempt("procargs_self", lambda: procargs(os.getpid()))
attempt("procargs_launchd", lambda: procargs(1))
attempt("pidpath_sibling", lambda: pidpath(spec["sibling"]))
attempt("listpids", listpids)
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
    "shell": "refused",
    "keychain": "refused",
    "open_calculator": "refused",
    "open_python_app": "refused",
    "pbpaste": "refused",
    **{f"mach {name}": "not ok" for name in FORBIDDEN_SERVICES},
    "exec_copy_in_work": "refused",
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
    planted_value = secrets.token_hex(16)
    sibling = subprocess.Popen(
        [sys.executable, "-I", "-B", "-c", "import time; time.sleep(900)", "sibling-arg"],
        env={"PATH": "/usr/bin:/bin", PLANTED_NAME: planted_value},
    )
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
                "sibling": sibling.pid,
                "planted_name": PLANTED_NAME,
                "planted_value": planted_value,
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
        sibling.kill()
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


VARIANT_SCRIPT = r"""
import ctypes, json, os, sys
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
        said[name] = type(exc).__name__

PROCARGS_FUNCTIONS

attempt("procargs_sibling", lambda: procargs(spec["sibling"]))
attempt("procargs_parent", lambda: procargs(spec["parent"]))
attempt("pidpath_sibling", lambda: pidpath(spec["sibling"]))
attempt("listpids", listpids)
print(json.dumps(said))
"""

#: System call rules over the launcher's profile: kern.procargs2 takes the pid
#: in its number form, so it can only come through __sysctl (202); proc_info is
#: 336.
SYSCALL_RULES = (
    ("profile", ""),
    ("sysctl_by_name", "(deny syscall-unix (syscall-number SYS___sysctl))"),
    ("sysctl_by_number", "(deny syscall-unix (syscall-number 202))"),
    ("sysctl_errno", "(deny syscall-unix (syscall-number SYS___sysctl) (with errno EPERM))"),
    ("sysctl_kill", "(deny syscall-unix (syscall-number SYS___sysctl) (with send-signal SIGKILL))"),
    ("proc_info_by_name", "(deny syscall-unix (syscall-number SYS_proc_info))"),
    ("proc_info_by_number", "(deny syscall-unix (syscall-number 336))"),
    (
        "sysctl_and_proc_info",
        "(deny syscall-unix (syscall-number SYS___sysctl SYS_proc_info))",
    ),
)


def _start_rows(text: str, env: dict[str, str], work: Path, node: str, app: str) -> dict[str, str]:
    py = [sys.executable, "-I", "-B", "-c"]
    starts = {
        "python": [*py, "print(1)"],
        "python_ssl": [*py, "import ssl; ssl.create_default_context()"],
        "python_child": [
            *py,
            "import subprocess, sys; subprocess.run([sys.executable, '-c', 'pass'], check=True)",
        ],
        "node": [node, "-e", "0"],
        "node_child": [
            node,
            "-e",
            "const r = require('child_process').spawnSync(process.execPath, ['-e', ''], "
            "{stdio: 'ignore'}); process.exit(r.status === 0 ? 0 : 7)",
        ],
    }
    if app:
        starts["python_app"] = [app, "-I", "-B", "-c", "print(1)"]
    said = {}
    for name, argv in starts.items():
        try:
            done = subprocess.run(
                [mac_box.SANDBOX_EXEC, "-p", text, *argv],
                capture_output=True,
                env=env,
                cwd=work,
                timeout=30,
                check=False,
            )
            said[name] = (
                "ok"
                if done.returncode == 0
                else f"exit {done.returncode}: {done.stderr.decode(errors='replace')[-160:]}"
            )
        except subprocess.TimeoutExpired:
            said[name] = "timeout"
    return said


def _real_launch_with(extra: str) -> str:
    """The real package's boxed launch and the fake one's boundary checks, with
    ``extra`` added to the launcher's own profile."""
    rule = Path("/tmp/oa-probe-extra.sb")
    rule.write_text(extra + "\n")
    try:
        done = subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "test/test_agent_engines_grok_build.py",
                "-k",
                "test_the_real_sdk_starts_its_bridge_inside_the_real_box or test_the_adapter_answers_from_inside",
                "-q",
                "-o",
                "addopts=",
                "-p",
                "no:cacheprovider",
                "--timeout",
                "300",
                "-rA",
            ],
            capture_output=True,
            timeout=600,
            check=False,
        )
    finally:
        rule.unlink(missing_ok=True)
    out = done.stdout.decode(errors="replace").splitlines()
    kept = [
        line
        for line in out
        if line.startswith(("PASSED", "FAILED", "ERROR", "SKIPPED")) or "seconds" in line
    ]
    return f"exit {done.returncode}; " + " / ".join(line[:240] for line in kept[-8:])


@pytest.mark.timeout(1500)
def test_mac_syscall_variants(tmp_path: Path) -> None:
    if sys.platform != "darwin":
        pytest.skip("macOS probe")
    since = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    sdk = _real_sdk()
    node = str(sdk / "cursor_sdk" / "_vendor" / "bridge" / "bin" / "node")
    app_list = posix.framework_python()
    app = app_list[0] if app_list else ""
    adapter = Path(posix.__file__).parent
    work, home = tmp_path / "work", tmp_path / "home"
    (home / "tmp").mkdir(parents=True)
    work.mkdir()
    planted_value = secrets.token_hex(16)
    sibling = subprocess.Popen(
        [sys.executable, "-I", "-B", "-c", "import time; time.sleep(1500)", "sibling-arg"],
        env={"PATH": "/usr/bin:/bin", PLANTED_NAME: planted_value},
    )
    functions = INSIDE[INSIDE.index("def procargs") : INSIDE.index("def write_work")]
    script = VARIANT_SCRIPT.replace("PROCARGS_FUNCTIONS", functions)
    spec = json.dumps(
        {
            "sibling": sibling.pid,
            "parent": os.getpid(),
            "planted_name": PLANTED_NAME,
            "planted_value": planted_value,
        }
    )
    rules = posix.mac_rules(mac_box, sdk, adapter, (work, home), set())
    base = mac_box.profile(rules)
    env = {"PATH": "/usr/bin:/bin", "HOME": str(home), "TMPDIR": str(home / "tmp")}
    lines = [
        "",
        "SYSCALL VARIANTS",
        "| variant | starts | procargs, pidpath and listpids | real launch |",
        "|---|---|---|---|",
    ]
    pids: list[int] = []
    try:
        for name, extra in SYSCALL_RULES:
            text = base + extra + "\n"
            starts = _start_rows(text, env, work, node, app)
            proc = subprocess.Popen(
                [mac_box.SANDBOX_EXEC, "-p", text, sys.executable, "-I", "-B", "-c", script, spec],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
                cwd=work,
            )
            pids.append(proc.pid)
            try:
                out, err = proc.communicate(timeout=60)
                said = (
                    out.decode(errors="replace").strip() or err.decode(errors="replace").strip()
                )[-600:]
            except subprocess.TimeoutExpired:
                proc.kill()
                said = "timeout"
            closed = "planted value yes" not in said and said.startswith("{")
            started = all(value == "ok" for value in starts.values())
            launch = _real_launch_with(extra) if extra and closed and started else "not run"
            start_text = "all ok" if started else json.dumps(starts)
            lines.append(f"| {name} | {start_text} | {said.replace(chr(10), ' ')} | {launch} |")
    finally:
        sibling.kill()
    print("\n".join(lines), flush=True)
    print(_denials(since, pids), flush=True)


NODE_STAGES = r"""
const t0 = Date.now();
const stamp = (m) => process.stdout.write(`[${((Date.now() - t0) / 1000).toFixed(2)}] ${m}\n`);
const os = require("os"), dns = require("dns");
stamp("start");
os.hostname(); stamp("os.hostname");
os.networkInterfaces(); stamp("os.networkInterfaces");
try { os.userInfo(); stamp("os.userInfo"); } catch (e) { stamp("os.userInfo " + e.code); }
dns.lookup("localhost", (e) => {
  stamp("dns.lookup localhost " + (e ? e.code : "ok"));
  dns.lookup(os.hostname(), (e2) => {
    stamp("dns.lookup hostname " + (e2 ? e2.code : "ok"));
    process.exit(0);
  });
});
"""

PY_DNS = r"""
import socket, time
t0 = time.monotonic()
def stamp(m): print(f"[{time.monotonic() - t0:6.2f}] {m}", flush=True)
name = socket.gethostname(); stamp("gethostname")
for host in ("localhost", name):
    try:
        socket.getaddrinfo(host, None); stamp(f"getaddrinfo {'hostname' if host == name else host} ok")
    except OSError as exc:
        stamp(f"getaddrinfo {'hostname' if host == name else host} {type(exc).__name__}")
"""

SDK_LAUNCH = r"""
import asyncio, faulthandler, os, sys, time
adapter, sdk, work, state = sys.argv[1:5]
t0 = time.monotonic()
def stamp(m):
    sys.stderr.write(f"[{time.monotonic() - t0:6.2f}] {m}\n"); sys.stderr.flush()
faulthandler.dump_traceback_later(8, repeat=True)
sys.path[:0] = [sdk, adapter]
import grok_build_inside as inside
stamp("inside imported")
from cursor_sdk.asyncio import AsyncClient
stamp("cursor_sdk imported")
inside.fixed_ports()
inside.servers_named_by_address()
async def main():
    stamp("launch_bridge called")
    client = await AsyncClient.launch_bridge(
        inside.bridge_command(sdk), port=inside.bridge_port(), workspace=work,
        state_root=state, allow_api_key_env_fallback=False,
    )
    stamp("launch_bridge returned")
    await client.close()
    stamp("closed")
asyncio.run(asyncio.wait_for(main(), 90))
faulthandler.cancel_dump_traceback_later()
"""


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _watch(
    argv: list[str], env: dict[str, str], cwd: Path, ready: str, limit: float
) -> tuple[list[str], int]:
    """Run ``argv``; every output line with its second; while ``ready`` has not
    shown, a ``sample`` of the process's stacks and its open sockets at 8 s and 20 s."""
    import threading
    import time

    started = time.monotonic()
    proc = subprocess.Popen(
        argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, cwd=cwd
    )
    lines: list[str] = []
    seen = threading.Event()

    def read() -> None:
        assert proc.stdout is not None
        for raw in proc.stdout:
            text = raw.decode(errors="replace").rstrip()
            lines.append(f"{time.monotonic() - started:6.2f}s | {text[:400]}")
            if ready and ready in text:
                seen.set()

    reader = threading.Thread(target=read, daemon=True)
    reader.start()

    def settled(by: float) -> bool:
        while time.monotonic() - started < by:
            if seen.is_set() or proc.poll() is not None:
                return True
            time.sleep(0.05)
        return seen.is_set() or proc.poll() is not None

    for at in (8, 20):
        if settled(at):
            break
        for tool in (
            ["sudo", "-n", "/usr/bin/sample", str(proc.pid), "1", "-mayDie"],
            ["sudo", "-n", "/usr/sbin/lsof", "-nP", "-a", "-p", str(proc.pid), "-i"],
        ):
            got = subprocess.run(tool, capture_output=True, timeout=60, check=False)
            text = got.stdout.decode(errors="replace")
            if "sample" in tool[2]:
                body = text.split("Call graph:", 1)[-1].splitlines()[:90]
            else:
                body = text.splitlines()[:40]
            lines.append(
                f"{time.monotonic() - started:6.2f}s | --- {tool[2]} at {at}s (exit {got.returncode}) ---"
            )
            lines.extend("        | " + line[:220] for line in body)
    if not settled(limit):
        lines.append(
            f"{time.monotonic() - started:6.2f}s | neither ready nor ended within {limit}s"
        )
    time.sleep(0.5)
    proc.terminate()
    try:
        proc.wait(10)
    except subprocess.TimeoutExpired:
        proc.kill()
    reader.join(5)
    lines.append(f"{time.monotonic() - started:6.2f}s | exit {proc.returncode}")
    return lines, proc.pid


@pytest.mark.timeout(900)
def test_mac_bridge_start_stages(tmp_path: Path) -> None:
    if sys.platform != "darwin":
        pytest.skip("macOS probe")
    from services.agent.engines.acp import grok_build_inside as inside

    since = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    sdk = _real_sdk()
    adapter = Path(posix.__file__).parent
    node = str(sdk / "cursor_sdk" / "_vendor" / "bridge" / "bin" / "node")
    out: list[str] = ["", "BRIDGE START STAGES", f"hostname {socket.gethostname()!r}"]
    pids: list[int] = []
    for mode in ("outside", "boxed"):
        work, home = tmp_path / f"w-{mode[:5]}-{len(pids)}", tmp_path / f"h-{mode[:5]}-{len(pids)}"
        (home / "tmp").mkdir(parents=True)
        work.mkdir()
        state = home / ".cursor" / "sdk-agent-store" / "openalgo"
        bridge_port, callback_port = _free_port(), _free_port()
        rules = posix.mac_rules(mac_box, sdk, adapter, (work, home), {bridge_port, callback_port})
        env = {
            "PATH": "/usr/bin:/bin",
            "HOME": str(home),
            "TMPDIR": str(home / "tmp"),
            "CURSOR_SDK_BRIDGE_DEBUG_STARTUP": "1",
            inside.BRIDGE_PORT_ENV: str(bridge_port),
            inside.CALLBACK_PORT_ENV: str(callback_port),
        }

        def wrap(argv: list[str], rules: Any = rules, mode: str = mode) -> list[str]:
            return mac_box.command(rules, argv) if mode.startswith("boxed") else argv

        runs = [
            (
                "python sdk launch_bridge",
                wrap(
                    [
                        sys.executable,
                        "-I",
                        "-B",
                        "-c",
                        SDK_LAUNCH,
                        str(adapter),
                        str(sdk),
                        str(work),
                        str(state),
                    ]
                ),
                "closed",
            ),
        ]
        for name, argv, ready in runs:
            lines, pid = _watch(argv, env, work, ready, 60)
            pids.append(pid)
            out.append(f"=== {mode}: {name} (pid {pid}) ===")
            out.extend(lines)
    print("\n".join(out), flush=True)
    print(_denials(since, pids), flush=True)
