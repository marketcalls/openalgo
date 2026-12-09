"""Process manager and lifecycle service for Nifty Two Options."""

from __future__ import annotations

import json
import os
import platform
import signal
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path
from time import monotonic, sleep
from typing import Any

import pytz

from database.auth_db import get_api_key_for_tradingview
from database.settings_db import get_analyze_mode
from services.nifty_options_config import (
    PROGRAM_SUFFIX,
    SCRIPTS_DIR,
    normalise_program_inputs,
    read_config,
    validate_config,
)
from services.nifty_options_state import (
    CMD_CLOSE,
    CMD_CLOSED,
    CMD_SQUARED_OFF,
    CMD_SQUAREOFF,
    ask_command,
    clear_command,
    read_command,
    read_state,
    write_state,
)
from services.openscript_instrument_service import get_instrument_facts
from utils import runtime
from utils.logging import get_logger
from utils.shutdown import register_shutdown_hook

logger = get_logger(__name__)
IST = pytz.timezone("Asia/Kolkata")
# Anchored to the repository: the runner is started by absolute path and writes
# its log beside the deployed copy, never beside wherever the server was
# started from.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
LOGS_DIR = PROJECT_ROOT / "log" / "strategies"
RUNNER_SCRIPT = PROJECT_ROOT / "openscript_host" / "nifty_options_runner.py"
LOG_PREFIX = "nifty_two_options"

PROCESS_LOCK = threading.RLock()
_PROCESS: subprocess.Popen | None = None
_STARTED_AT: datetime | None = None
_LOG_FILE: Path | None = None
_STARTING = False
_STOPPING = False
_CLOSING = False
_SHUTTING_DOWN = threading.Event()
_IS_WINDOWS = platform.system().lower() == "windows"


def _subprocess_kwargs() -> dict[str, Any]:
    kwargs: dict[str, Any] = {"stderr": subprocess.STDOUT}
    if _IS_WINDOWS:
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        info = subprocess.STARTUPINFO()
        info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        kwargs["startupinfo"] = info
    else:
        kwargs["start_new_session"] = True
    return kwargs


def _reap_locked() -> None:
    global _PROCESS, _STARTED_AT, _LOG_FILE
    if _PROCESS is not None and _PROCESS.poll() is not None:
        _PROCESS = None
        _STARTED_AT = None
        _LOG_FILE = None


def _is_running() -> bool:
    with PROCESS_LOCK:
        _reap_locked()
        return _PROCESS is not None


def list_logs(limit: int = 20) -> list[dict[str, Any]]:
    if not LOGS_DIR.is_dir():
        return []
    files = sorted(LOGS_DIR.glob(f"{LOG_PREFIX}_*.log"), key=lambda p: p.name, reverse=True)[:limit]
    out = []
    for f in files:
        try:
            st = f.stat()
            out.append({
                "name": f.name,
                "size_kb": round(st.st_size / 1024.0, 2),
                "modified_at": datetime.fromtimestamp(st.st_mtime, tz=IST).isoformat(),
            })
        except OSError:
            pass
    return out


def read_log_file(filename: str) -> tuple[str | None, str | None]:
    if not filename or ".." in filename or "/" in filename or "\\" in filename:
        return None, "Invalid log filename."
    if not filename.startswith(f"{LOG_PREFIX}_") or not filename.endswith(".log"):
        return None, "Log file does not belong to Nifty Two Options."
    path = LOGS_DIR / filename
    if not path.is_file():
        return None, "Log file not found."
    try:
        return path.read_text(encoding="utf-8", errors="replace"), None
    except OSError as exc:
        return None, f"Could not read log file: {exc}"


def list_oscript_strategies() -> list[dict[str, Any]]:
    if not SCRIPTS_DIR.is_dir():
        return []
    items = []
    for prog_path in sorted(SCRIPTS_DIR.glob(f"*.oscript{PROGRAM_SUFFIX}")):
        script_name = prog_path.name[: -len(PROGRAM_SUFFIX)]
        try:
            raw = json.loads(prog_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        meta = raw.get("meta") if isinstance(raw, dict) else {}
        if not isinstance(meta, dict) or meta.get("kind") != "strategy":
            continue
        inputs_raw = raw.get("inputs") if isinstance(raw, dict) else []
        items.append({
            "file": script_name,
            "title": str(meta.get("title") or script_name),
            # The compiled declaration carries its default as a tagged pair and
            # a page cannot draw that. Normalised here, once, so the page never
            # has to know the format and cannot save the pair as text.
            "inputs": normalise_program_inputs(inputs_raw),
        })
    return items


def status() -> dict[str, Any]:
    with PROCESS_LOCK:
        _reap_locked()
        running = _PROCESS is not None
        pid = _PROCESS.pid if _PROCESS is not None else None
        started_at = _STARTED_AT.isoformat() if _STARTED_AT is not None else None
        log_name = _LOG_FILE.name if _LOG_FILE is not None else None
        busy = _STARTING or _STOPPING or _CLOSING

    return {
        "running": running,
        "busy": busy,
        "pid": pid,
        "started_at": started_at,
        "log_file": log_name,
        "mode": "analyze" if get_analyze_mode() else "live",
        "config": read_config(),
        "state": read_state(),
        "logs": list_logs(),
    }


def start(user_id: str) -> tuple[bool, dict[str, Any], int]:
    global _PROCESS, _STARTED_AT, _LOG_FILE, _STARTING

    if _SHUTTING_DOWN.is_set():
        return False, {"status": "error", "message": "Server is shutting down."}, 503

    with PROCESS_LOCK:
        _reap_locked()
        if _PROCESS is not None:
            return False, {"status": "error", "message": "Nifty Two Options is already running."}, 409
        if _STARTING or _STOPPING or _CLOSING:
            return False, {"status": "error", "message": "Nifty Two Options is busy transitioning."}, 409
        _STARTING = True

    try:
        cfg, err = validate_config(read_config(), require_script_program=True)
        if err or cfg is None:
            return False, {"status": "error", "message": err or "Invalid config."}, 400

        if not RUNNER_SCRIPT.is_file():
            return False, {"status": "error", "message": f"Runner script missing: {RUNNER_SCRIPT}"}, 500

        api_key = get_api_key_for_tradingview(user_id)
        if not api_key:
            return False, {"status": "error", "message": "API key not found for current user."}, 400

        clear_command()
        LOGS_DIR.mkdir(parents=True, exist_ok=True)
        now = datetime.now(IST)
        log_path = LOGS_DIR / f"{LOG_PREFIX}_{now.strftime('%Y%m%d_%H%M%S')}_IST.log"

        env = os.environ.copy()
        env["OPENALGO_API_KEY"] = api_key
        env["OPENALGO_HOST"] = runtime.local_host_url() if hasattr(runtime, "local_host_url") else os.getenv("HOST_SERVER", "http://127.0.0.1:5000")
        env["OPENSCRIPT_INSTRUMENT"] = json.dumps(get_instrument_facts("NIFTY", "NSE_INDEX"))

        log_handle = open(log_path, "w", encoding="utf-8", buffering=1)  # noqa: SIM115
        try:
            proc = subprocess.Popen(
                [sys.executable, "-u", str(RUNNER_SCRIPT)],
                stdout=log_handle,
                env=env,
                **_subprocess_kwargs(),
            )
        finally:
            log_handle.close()

        with PROCESS_LOCK:
            _PROCESS = proc
            _STARTED_AT = now
            _LOG_FILE = log_path
        return True, {"status": "success", "pid": proc.pid, "log_file": log_path.name}, 202
    except Exception as exc:
        logger.exception("Failed to start Nifty Two Options runner: %s", exc)
        return False, {"status": "error", "message": str(exc)}, 500
    finally:
        with PROCESS_LOCK:
            _STARTING = False


def _terminate_proc(proc: subprocess.Popen, wait_sec: float = 10.0) -> bool:
    try:
        if _IS_WINDOWS:
            proc.send_signal(signal.CTRL_BREAK_EVENT)
        else:
            proc.terminate()
    except OSError:
        pass

    deadline = monotonic() + wait_sec
    while monotonic() < deadline:
        if proc.poll() is not None:
            return True
        sleep(0.1)

    try:
        proc.kill()
    except OSError:
        pass
    return proc.poll() is not None


def pause() -> tuple[bool, dict[str, Any], int]:
    global _PROCESS, _STARTED_AT, _LOG_FILE, _STOPPING
    with PROCESS_LOCK:
        _reap_locked()
        if _CLOSING:
            return False, {"status": "error", "message": "Stop & flatten is currently in progress."}, 409
        if _PROCESS is None:
            return True, {"status": "success", "message": "Already stopped."}, 200
        proc = _PROCESS
        _STOPPING = True

    try:
        _terminate_proc(proc, wait_sec=10.0)
        with PROCESS_LOCK:
            _PROCESS = None
            _STARTED_AT = None
            _LOG_FILE = None
        return True, {"status": "success", "message": "Paused. Any open option leg was left untouched."}, 200
    finally:
        with PROCESS_LOCK:
            _STOPPING = False


def stop_and_close() -> tuple[bool, dict[str, Any], int]:
    global _PROCESS, _STARTED_AT, _LOG_FILE, _CLOSING
    with PROCESS_LOCK:
        _reap_locked()
        if _PROCESS is None:
            return True, {"status": "success", "message": "Runner is already stopped."}, 200
        if _CLOSING or _STOPPING:
            return False, {"status": "error", "message": "Already stopping."}, 409
        proc = _PROCESS
        _CLOSING = True

    try:
        ask_command(CMD_CLOSE)
        deadline = monotonic() + 25.0
        while monotonic() < deadline:
            if proc.poll() is not None:
                break
            sleep(0.2)

        confirmed = read_command() == CMD_CLOSED
        if proc.poll() is None:
            _terminate_proc(proc, wait_sec=5.0)
        clear_command()

        with PROCESS_LOCK:
            _PROCESS = None
            _STARTED_AT = None
            _LOG_FILE = None

        if confirmed:
            return True, {"status": "success", "message": "Position closed and runner stopped."}, 200
        return (
            False,
            {
                "status": "error",
                "message": "Runner stopped, but close could not be confirmed. Check /positions.",
            },
            200,
        )
    finally:
        with PROCESS_LOCK:
            _CLOSING = False


def squareoff_only() -> tuple[bool, dict[str, Any], int]:
    if _is_running():
        ask_command(CMD_SQUAREOFF)
        deadline = monotonic() + 20.0
        while monotonic() < deadline:
            if read_command() == CMD_SQUARED_OFF:
                clear_command()
                return True, {"status": "success", "message": "Open option leg squared off."}, 200
            sleep(0.2)
        clear_command()
        return False, {"status": "error", "message": "Square-off timed out; check logs and /positions."}, 500

    # If runner is not running, clear/warn cleanly
    st = read_state()
    if not st.get("active_leg"):
        return True, {"status": "success", "message": "No active option leg in state."}, 200
    return False, {"status": "error", "message": "Runner is stopped. Start runner or close directly in /positions."}, 409


def _on_shutdown() -> None:
    _SHUTTING_DOWN.set()
    with PROCESS_LOCK:
        proc = _PROCESS
    if proc is not None and proc.poll() is None:
        _terminate_proc(proc, wait_sec=3.0)


register_shutdown_hook(_on_shutdown, name="nifty_options_service")
