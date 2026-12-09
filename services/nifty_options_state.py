"""Atomic state and command-file persistence for Nifty Two Options."""

from __future__ import annotations

import json
import os
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

import pytz

IST = pytz.timezone("Asia/Kolkata")

# Anchored to the repository for the same reason as the config paths: the state
# and command files are written and read by the page and by the runner
# subprocess, and both must agree on one location whatever the working
# directory is.
PROJECT_ROOT = Path(__file__).resolve().parents[1]

STATE_FILE = PROJECT_ROOT / "strategies" / "nifty_options_state.json"
COMMAND_FILE = PROJECT_ROOT / "strategies" / "nifty_options_commands.json"

CMD_CLOSE = "close"
CMD_SQUAREOFF = "squareoff"
CMD_CLOSED = "closed"
CMD_SQUARED_OFF = "squared_off"

_STATE_LOCK = threading.Lock()
_CMD_LOCK = threading.Lock()


def today_ist_str() -> str:
    return datetime.now(IST).strftime("%Y-%m-%d")


def default_state() -> dict[str, Any]:
    return {
        "trade_date": today_ist_str(),
        "active_leg": None,
        # An order that was accepted but whose fill is not yet confirmed. It is
        # kept so the next tick can settle it, and so no second order is sent
        # while the first one's fate is unknown.
        "pending_entry": None,
        "pending_exit": None,
        "trades_today": 0,
        "realized_pnl_today": 0.0,
        "last_bar_time": None,
        "eod_squared_off_date": None,
        # Where this run's orders actually went ("live" or "analyze"), learned
        # from the platform's own answer. It is the destination the open leg
        # lives at, so a later mode change is measured against it.
        "mode": None,
        "halted_code": None,
        "halted_reason": None,
        "last_signal": None,
        "updated_at": None,
    }


def read_state(path: Path = STATE_FILE) -> dict[str, Any]:
    state = default_state()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            state.update(raw)
    except (FileNotFoundError, OSError, ValueError):
        pass
    return state


def write_state(state: dict[str, Any], path: Path = STATE_FILE) -> dict[str, Any]:
    payload = default_state()
    payload.update(state)
    payload["updated_at"] = datetime.now(IST).isoformat()
    with _STATE_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    return payload


def roll_day_if_needed(state: dict[str, Any], today_str: str | None = None) -> dict[str, Any]:
    """Reset daily counters when IST date changes while preserving any NRML active_leg."""
    today = today_str or today_ist_str()
    if state.get("trade_date") == today:
        return state
    updated = dict(state)
    updated["trade_date"] = today
    updated["trades_today"] = 0
    updated["realized_pnl_today"] = 0.0
    updated["eod_squared_off_date"] = None
    updated["halted_reason"] = None
    updated["halted_code"] = None
    # The destination describes where an open leg lives. A new day with no leg
    # carries nothing over, so the run learns the platform's mode again.
    if not updated.get("active_leg"):
        updated["mode"] = None
    return updated


def ask_command(what: str, path: Path = COMMAND_FILE) -> None:
    if what not in (CMD_CLOSE, CMD_SQUAREOFF):
        return
    with _CMD_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
        tmp.write_text(
            json.dumps({"what": what, "asked_at": datetime.now(IST).isoformat()}),
            encoding="utf-8",
        )
        os.replace(tmp, path)


def read_command(path: Path = COMMAND_FILE) -> str:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return str(raw.get("what") or "")
    except (FileNotFoundError, OSError, ValueError):
        pass
    return ""


def mark_command_done(what: str, path: Path = COMMAND_FILE) -> None:
    with _CMD_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
        tmp.write_text(
            json.dumps({"what": what, "done_at": datetime.now(IST).isoformat()}),
            encoding="utf-8",
        )
        os.replace(tmp, path)


def clear_command(path: Path = COMMAND_FILE) -> None:
    with _CMD_LOCK:
        try:
            path.unlink()
        except FileNotFoundError:
            pass
