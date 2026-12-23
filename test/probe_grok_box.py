"""Probe branch only: which Windows box lets the engine's Python and the real
cursor-sdk start. Prints one table: variant, step, exit code, stderr, and for a
direct start the job's count of processes it terminated."""

from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path
from typing import Any

import pytest
from test_agent_engines_grok_build import (  # noqa: F401
    KEY,
    REAL_SDK,
    Grok,
    _copy_runtime,
    grok,
)

from services.agent.engines import discovery, procs, win_box
from services.agent.engines.acp import grok_build, grok_build_box
from services.agent.engines.spec import get_spec

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows probe")

HERE = Path(__file__).resolve().parent
WRAPPER = HERE / "probe_box_variant.py"
RESTRICTED = "S-1-15-2-2"

VARIANTS: list[tuple[str, dict[str, Any]]] = [
    ("a0 ordinary, no desktop, no UI limits (base)", {"lpac": False, "desktop": False, "ui": False}),
    ("a ordinary, no desktop", {"lpac": False, "desktop": False, "ui": True}),
    ("b ordinary, own desktop", {"lpac": False, "desktop": True, "ui": True}),
    ("c LPAC, no desktop", {"lpac": True, "desktop": False, "ui": True}),
    ("d LPAC, own desktop (product)", {"lpac": True, "desktop": True, "ui": True}),
    ("e1 d without UI limits", {"lpac": True, "desktop": True, "ui": False}),
    ("e2 b without UI limits", {"lpac": False, "desktop": True, "ui": False}),
    ("f1 c + registryRead", {"lpac": True, "desktop": False, "ui": True, "caps": ["registryRead"]}),
    ("f5 d + registryRead", {"lpac": True, "desktop": True, "ui": True, "caps": ["registryRead"]}),
    ("f2 c + lpacCom", {"lpac": True, "desktop": False, "ui": True, "caps": ["lpacCom"]}),
    ("f3 c + restricted packages read", {"lpac": True, "desktop": False, "ui": True, "restricted": True}),
    (
        "f4 c + registryRead + lpacCom + restricted",
        {"lpac": True, "desktop": False, "ui": True, "caps": ["registryRead", "lpacCom"], "restricted": True},
    ),
]

ROWS: list[dict[str, Any]] = []

REGISTRY_KEYS = [
    "HKCU\\Environment",
    "HKCU\\Volatile Environment",
    "HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings",
    "HKCU\\Software\\Microsoft\\IdentityCRL",
    "HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Explorer\\RunMRU",
    "HKCU\\Software",
    "HKLM\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Uninstall",
    "HKLM\\SOFTWARE\\Microsoft\\Windows NT\\CurrentVersion\\Winlogon",
    "HKLM\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Internet Settings",
    "HKLM\\SYSTEM\\CurrentControlSet\\Services\\WinSock2\\Parameters",
]

REGISTRY_PROBE = r"""
import json, sys, winreg
roots = {"HKCU": winreg.HKEY_CURRENT_USER, "HKLM": winreg.HKEY_LOCAL_MACHINE}
said = {}
for name in json.loads(sys.argv[1]):
    root, _, path = name.partition("\\")
    try:
        key = winreg.OpenKey(roots[root], path)
    except OSError as exc:
        said[name] = f"refused winerror={exc.winerror}"
        continue
    try:
        subkeys, values, _ = winreg.QueryInfoKey(key)
        said[name] = f"OPEN: {subkeys} subkeys, {values} values"
    finally:
        winreg.CloseKey(key)
print(json.dumps(said))
"""

SOCKET_PROBE = "import socket; s = socket.socket(); s.close(); print('socket ok')"


class _Accounting(ctypes.Structure):
    _fields_ = [
        ("TotalUserTime", ctypes.c_int64),
        ("TotalKernelTime", ctypes.c_int64),
        ("ThisPeriodTotalUserTime", ctypes.c_int64),
        ("ThisPeriodTotalKernelTime", ctypes.c_int64),
        ("TotalPageFaultCount", wintypes.DWORD),
        ("TotalProcesses", wintypes.DWORD),
        ("ActiveProcesses", wintypes.DWORD),
        ("TotalTerminatedProcesses", wintypes.DWORD),
    ]


def _accounting(job: int) -> dict[str, int]:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    info = _Accounting()
    ok = kernel32.QueryInformationJobObject(
        wintypes.HANDLE(job), 1, ctypes.byref(info), ctypes.sizeof(info), None
    )
    if not ok:
        return {"error": ctypes.get_last_error()}
    return {
        "processes": info.TotalProcesses,
        "terminated_by_job": info.TotalTerminatedProcesses,
        "cpu_ms": (info.TotalUserTime + info.TotalKernelTime) // 10_000,
    }


def _variant_module(variant: dict[str, Any]) -> dict[str, Any]:
    """Patch this process's win_box as the wrapper patches the launcher's; return what to undo."""
    saved = {
        "opt": win_box._ALL_APPLICATION_PACKAGES_OPT_OUT,
        "ui": win_box._JOB_UILIMIT_ALL,
    }
    win_box._ALL_APPLICATION_PACKAGES_OPT_OUT = 1 if variant.get("lpac", True) else 0
    win_box._JOB_UILIMIT_ALL = 0xFF if variant.get("ui", True) else 0
    return saved


def _undo(saved: dict[str, Any]) -> None:
    win_box._ALL_APPLICATION_PACKAGES_OPT_OUT = saved["opt"]
    win_box._JOB_UILIMIT_ALL = saved["ui"]


def _icacls(path: Path) -> str:
    done = subprocess.run(["icacls", str(path)], capture_output=True, timeout=30, check=False)
    return done.stdout.decode(errors="replace").strip()


def _direct(name: str, variant: dict[str, Any], argv: list[str], root: Path, runtime: Path) -> dict[str, Any]:
    """``argv`` started straight in a container of this variant, as the launcher starts the adapter."""
    folder = root / f"c-probe-{abs(hash(name)) % 10**8}"
    home = root / f"h-{folder.name}"
    (home / "tmp").mkdir(parents=True, exist_ok=True)
    folder.mkdir(exist_ok=True)
    container_name = win_box.container_name("probe", folder)
    saved = _variant_module(variant)
    out_path = home / "tmp" / "out.txt"
    result: dict[str, Any] = {}
    desktop = None
    job = None
    try:
        container = win_box.create_container(container_name, "OpenAlgo probe")
        capability = win_box.capability_sid(grok_build_box.CAPABILITY)
        win_box.allow(runtime, capability, win_box.READ)
        for each in (folder, home):
            win_box.allow(each, container, win_box.MODIFY)
        caps = tuple(win_box.capability_sid(cap) for cap in variant.get("caps") or [])
        job = win_box.new_job(grok_build_box.PROCESSES)
        if variant.get("desktop", True):
            from services.agent.engines.win_access import this_account

            desktop = win_box.own_desktop(this_account(), container, capability)
        with out_path.open("wb") as out:
            import msvcrt

            handle = msvcrt.get_osfhandle(out.fileno())
            os.set_handle_inheritable(handle, True)
            began = time.monotonic()
            started = win_box.start(
                argv,
                win_box.Box(container, (capability, *caps), job, desktop),
                env={
                    "SystemRoot": os.environ["SystemRoot"],
                    "TEMP": str(home / "tmp"),
                    "TMP": str(home / "tmp"),
                    "PATH": os.pathsep.join((str(runtime), str(Path(os.environ["SystemRoot"]) / "System32"))),
                },
                cwd=folder,
                handles=(handle, handle, handle),
            )
            try:
                code = win_box.wait(started)
            finally:
                win_box.close_handle(started.handle)
            result["exit"] = f"{code} ({code:#010x})"
            result["seconds"] = round(time.monotonic() - began, 2)
        result.update(_accounting(job))
        result["said"] = out_path.read_text(errors="replace")[-1500:]
    except OSError as exc:
        result["exit"] = f"{type(exc).__name__} winerror={getattr(exc, 'winerror', None)} {exc}"
    finally:
        _undo(saved)
        if desktop is not None:
            win_box.close_desktop(desktop)
        if job is not None:
            win_box.close_handle(job)
        try:
            win_box.delete_container(container_name)
        except OSError:
            pass
    return result


def _launch(variant: dict[str, Any], sdk: Path, runtime: Path, cwd: Path, lines: list[dict], env: dict[str, str]) -> dict[str, Any]:
    """The launcher, through the wrapper that applies the variant, fed ``lines``."""
    env = {**env, "OA_PROBE_VARIANT": json.dumps(variant)}
    argv = [sys.executable, "-I", "-B", str(WRAPPER), str(grok_build.BOX), "--sdk", str(sdk), "--runtime", str(runtime)]
    began = time.monotonic()
    proc = subprocess.Popen(
        argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=cwd, env=env
    )
    try:
        out, err = proc.communicate(
            "".join(json.dumps(line) + "\n" for line in lines).encode(), timeout=30
        )
        code: object = proc.returncode
    except subprocess.TimeoutExpired:
        procs.kill_tree(proc, grace=2)
        out, err = proc.communicate()
        code = "timeout 30 s"
    answers = []
    for line in out.decode(errors="replace").splitlines():
        try:
            answers.append(json.loads(line))
        except ValueError:
            answers.append(line[:200])
    shown = code if not isinstance(code, int) else f"{code} ({code & 0xFFFFFFFF:#010x})"
    return {
        "exit": shown,
        "seconds": round(time.monotonic() - began, 2),
        "answers": json.dumps(answers)[:1200],
        "said": err.decode(errors="replace")[-1500:],
    }


def _turn_lines(cwd: Path, real: bool) -> list[dict]:
    last = (
        {"jsonrpc": "2.0", "id": 3, "method": "_openalgo/launch", "params": {"cwd": str(cwd)}}
        if real
        else {"jsonrpc": "2.0", "id": 3, "method": "session/new", "params": {"cwd": str(cwd), "mcpServers": []}}
    )
    key = "not-a-real-key-for-a-test" if real else KEY
    return [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": 1}},
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "authenticate",
            "params": {"methodId": grok_build.AUTH_METHOD, "_meta": {"apiKey": key}},
        },
        last,
    ]


def test_every_box_variant(grok: Grok) -> None:
    fake_runtime = grok_build.runtime_folder(grok.folder)
    if not (fake_runtime / "Lib").is_dir():
        _copy_runtime(fake_runtime)
    real_runtime = grok_build.runtime_folder(REAL_SDK) if REAL_SDK is not None else None
    root = procs.conversation_dir("probe-root").parent
    base_env = {
        name: os.environ[name] for name in ("SystemRoot", "LOCALAPPDATA", "USERNAME") if name in os.environ
    }
    base_env[grok_build.BRIDGE_URL_ENV] = "http://127.0.0.1:9/mcp"
    base_env[grok_build.CHECKS_ENV] = "[]"
    ROWS.append({"variant": "-", "step": "real package", "exit": str(REAL_SDK), "said": str(real_runtime)})
    for index, (name, variant) in enumerate(VARIANTS):
        if variant.get("restricted"):
            for each in filter(None, (fake_runtime, real_runtime, grok.folder, REAL_SDK)):
                win_box.allow(each, RESTRICTED, win_box.READ)
            ROWS.append({"variant": name, "step": "icacls fake runtime", "said": _icacls(fake_runtime)})
            if real_runtime is not None:
                ROWS.append({"variant": name, "step": "icacls real runtime", "said": _icacls(real_runtime)})
        system32 = Path(os.environ["SystemRoot"]) / "System32"
        steps: list[tuple[str, Any]] = [
            ("cmd /c exit 7", lambda: _direct(name + "cmd", variant, [str(system32 / "cmd.exe"), "/c", "exit 7"], root, fake_runtime)),
            ("print(1) copied runtime", lambda: _direct(name + "pc", variant, [str(fake_runtime / "python.exe"), "-I", "-B", "-c", "print(1)"], root, fake_runtime)),
        ]
        steps.append(
            ("socket() copied runtime", lambda: _direct(name + "sk", variant, [str(fake_runtime / "python.exe"), "-I", "-B", "-c", SOCKET_PROBE], root, fake_runtime))
        )
        if name[:2] in ("a ", "b ", "c ", "d ", "f1", "f5", "f4"):
            steps.append(
                ("registry read", lambda: _direct(name + "rg", variant, [str(fake_runtime / "python.exe"), "-I", "-B", "-c", REGISTRY_PROBE, json.dumps(REGISTRY_KEYS)], root, fake_runtime))
            )
        if real_runtime is not None:
            steps.append(
                ("socket() pinned runtime", lambda: _direct(name + "sr", variant, [str(real_runtime / "python.exe"), "-I", "-B", "-c", SOCKET_PROBE], root, real_runtime))
            )
            steps.append(
                ("print(1) pinned runtime", lambda: _direct(name + "pr", variant, [str(real_runtime / "python.exe"), "-I", "-B", "-c", "print(1)"], root, real_runtime))
            )
        cwd_fake = procs.conversation_dir(f"probe-fake-{index}")
        steps.append(
            ("fake SDK launch", lambda: _launch(variant, grok.folder, fake_runtime, cwd_fake, _turn_lines(cwd_fake, False), base_env))
        )
        if REAL_SDK is not None and real_runtime is not None:
            cwd_real = procs.conversation_dir(f"probe-real-{index}")
            tmp = grok.root / f"real tmp {index}"
            tmp.mkdir(exist_ok=True)
            env = discovery.env_for(get_spec("grok_build"), "turn", tmp_dir=tmp)
            env.update(grok_build.turn_env(env, None, False, None))
            env.update(base_env)
            steps.append(
                ("REAL package launch", lambda: _launch(variant, REAL_SDK, real_runtime, cwd_real, _turn_lines(cwd_real, True), env))
            )
        for step, run in steps:
            try:
                row = run()
            except Exception as exc:  # noqa: BLE001
                row = {"exit": f"probe error {type(exc).__name__}: {exc}"}
            ROWS.append({"variant": name, "step": step, **row})
            print(json.dumps(ROWS[-1]), flush=True)
        if variant.get("restricted"):
            for each in filter(None, (fake_runtime, real_runtime, grok.folder, REAL_SDK)):
                win_box.revoke(each, RESTRICTED)
    table = ["| variant | step | exit | seconds | job | stdout or answers | stderr |", "|---|---|---|---|---|---|---|"]
    for row in ROWS:
        job = {k: row[k] for k in ("processes", "terminated_by_job", "cpu_ms") if k in row}
        cell = lambda text: str(text).replace("|", "/").replace("\r", " ").replace("\n", " ")[:600]
        table.append(
            f"| {cell(row.get('variant'))} | {cell(row.get('step'))} | {cell(row.get('exit'))} | {row.get('seconds', '')} | {cell(job)} | {cell(row.get('answers', row.get('said', '')))} | {cell(row.get('said', '')) if 'answers' in row else ''} |"
        )
    text = "\n".join(table)
    print("\nPROBE TABLE\n" + text, flush=True)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write("## Windows box probe\n\n" + text + "\n")
