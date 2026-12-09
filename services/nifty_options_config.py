"""Hot-reloadable runtime configuration store for Nifty Two Options.

Stores configuration in ``strategies/nifty_options_config.json`` using atomic
temp-file + ``os.replace`` writes so the running subprocess can safely poll
``mtime_ns`` and hot-reload parameters without restarting.
"""

from __future__ import annotations

import json
import math
import os
import re
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

import pytz

IST = pytz.timezone("Asia/Kolkata")

# Anchored to the repository, not to the process's working directory. A server
# started from anywhere else used to read and write a different strategies
# folder, so a saved strategy appeared to have vanished and a runner started by
# the page could not find its script.
PROJECT_ROOT = Path(__file__).resolve().parents[1]

CONFIG_FILE = PROJECT_ROOT / "strategies" / "nifty_options_config.json"
SCRIPTS_DIR = PROJECT_ROOT / "strategies" / "openscript"
PROGRAM_SUFFIX = ".program.json"

ALLOWED_INTERVALS = ("1s", "2s", "3s", "5s", "10s", "15s", "1m", "3m", "5m", "15m")
ALLOWED_PRODUCTS = ("MIS", "NRML")
ALLOWED_EXPIRY_RANKS = ("current_week", "next_week", "monthly")
ALLOWED_DIRECTIONS = ("BOTH", "CE_ONLY", "PE_ONLY")

_SCRIPT_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\.oscript$")
_OFFSET_RE = re.compile(r"^(ATM|ITM([1-9]|[1-4]\d|50)|OTM([1-9]|[1-4]\d|50))$")
_TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_WINDOW_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)-([01]\d|2[0-3]):([0-5]\d)$")
_INPUT_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]{0,63}$")

MAX_INPUTS = 64
MAX_TEXT_LEN = 256

DEFAULT_CONFIG: dict[str, Any] = {
    "strategy_name": "nifty_two_options",
    "script_file": "EMA50_EMA5_ADX.oscript",
    "script_inputs": {},
    "underlying": "NIFTY",
    "underlying_exchange": "NSE_INDEX",
    "option_exchange": "NFO",
    "interval": "5m",
    "lots": 1,
    "product": "MIS",
    "expiry_rank": "current_week",
    "ce_offset": "ATM",
    "pe_offset": "ATM",
    "trade_direction": "BOTH",
    "entry_window": "09:15-15:10",
    "eod_squareoff_time": "15:15",
    "pause_new_entries": False,
    "option_sl_pct": None,
    "option_target_pct": None,
    "option_trail_activate_pct": None,
    "option_trail_step_pct": None,
    "max_trades_per_day": 0,
    "daily_max_loss_inr": None,
    "cooldown_seconds": 5,
    "poll_seconds": 2.0,
    "history_days": 5,
    "updated_at": None,
    "user_id": None,
}

_WRITE_LOCK = threading.Lock()


def _now_ist_iso() -> str:
    return datetime.now(IST).isoformat()


#: How a compiled program tags an input's default. The pair is
#: ``[tag, value]`` - ``["b", true]``, ``["n", 100]``, ``["s", "0000-1530"]`` -
#: and the tag is what fixes the input's type, not the value.
_INPUT_TAGS: dict[str, str] = {"b": "bool", "n": "number", "s": "string"}
_INPUT_TYPES = ("bool", "number", "string")


def _input_type(raw: dict[str, Any], default: Any) -> str:
    kind = str(raw.get("kind") or "").strip().lower()
    if kind in _INPUT_TYPES:
        return kind
    declared = str(raw.get("type") or "").strip().lower()
    if declared in _INPUT_TYPES:
        return declared
    if isinstance(default, bool):
        return "bool"
    if isinstance(default, (int, float)):
        return "number"
    return "string"


def normalise_program_inputs(raw_inputs: Any) -> list[dict[str, Any]]:
    """Turn a compiled program's input declarations into fields a page can draw.

    The default arrives tagged, and a page that prints the pair into a text box
    saves ``"b,false"`` instead of a boolean. The engine refuses that with
    ``OS6019`` and names no field, so the strategy never runs and the reason is
    invisible on the page. Unwrapping it here means the live run and the
    backtest are both fed a value of the declared type.
    """
    fields: list[dict[str, Any]] = []
    for raw in raw_inputs if isinstance(raw_inputs, list) else []:
        if not isinstance(raw, dict):
            continue
        key = str(raw.get("key") or raw.get("name") or "").strip()
        if not key:
            continue
        default = raw.get("default")
        if isinstance(default, (list, tuple)) and len(default) == 2:
            tag = str(default[0] or "").strip().lower()
            default = default[1]
            if tag in _INPUT_TAGS:
                raw = {**raw, "kind": _INPUT_TAGS[tag]}
        fields.append(
            {
                "key": key,
                "label": str(raw.get("label") or key),
                "type": _input_type(raw, default),
                "default": default,
                "min": raw.get("min"),
                "max": raw.get("max"),
                "step": raw.get("step"),
                "options": raw.get("options") if isinstance(raw.get("options"), list) else None,
                "group": str(raw.get("group") or ""),
                "tooltip": raw.get("tooltip"),
            }
        )
    return fields


def _number_value(value: Any) -> float | None:
    """A finite number from a number or a numeric string, else None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        return number if math.isfinite(number) else None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            number = float(text)
        except ValueError:
            return None
        return number if math.isfinite(number) else None
    return None


def check_inputs_against_program(
    script_file: str, inputs: dict[str, Any]
) -> tuple[dict[str, Any] | None, str | None]:
    """Hold saved values to the declarations in the compiled program.

    Two failures this catches, both of which used to reach the engine and come
    back as ``OS6019`` with no hint of which field was wrong: a value of the
    wrong type, and a value outside the range the program declared. The message
    names the field the way the page labels it, because that is the only name a
    trader can find on the screen.
    """
    program_path = SCRIPTS_DIR / f"{script_file}{PROGRAM_SUFFIX}"
    try:
        raw = json.loads(program_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        # A missing or unreadable program is reported where it is required.
        return inputs, None

    declared = {
        field["key"]: field
        for field in normalise_program_inputs(raw.get("inputs") if isinstance(raw, dict) else None)
    }

    cleaned: dict[str, Any] = {}
    for key, value in inputs.items():
        field = declared.get(key)
        if field is None:
            return None, (
                f"{script_file} has no setting called {key!r}. "
                "Choose the strategy again to load the settings it does have."
            )
        label = field.get("label") or key
        kind = field["type"]

        if kind == "bool":
            if not isinstance(value, bool):
                return None, f"{label} is on or off, so it must be true or false."
            cleaned[key] = value
            continue

        if kind == "number":
            number = _number_value(value)
            if number is None:
                return None, f"{label} must be a number."
            low, high = field.get("min"), field.get("max")
            if isinstance(low, (int, float)) and number < float(low):
                return None, f"{label} must be at least {low:g}."
            if isinstance(high, (int, float)) and number > float(high):
                return None, f"{label} must be at most {high:g}."
            whole = isinstance(field.get("default"), int) and not isinstance(
                field.get("default"), bool
            )
            if whole and not number.is_integer():
                return None, f"{label} must be a whole number."
            cleaned[key] = int(number) if whole else number
            continue

        text = value if isinstance(value, str) else str(value)
        if len(text) > MAX_TEXT_LEN:
            return None, f"{label} is longer than {MAX_TEXT_LEN} characters."
        cleaned[key] = text

    return cleaned, None


def _validate_inputs(raw: Any) -> tuple[dict[str, Any] | None, str | None]:
    if raw is None or raw == "":
        return {}, None
    if not isinstance(raw, dict):
        return None, "script_inputs must be a JSON object."
    if len(raw) > MAX_INPUTS:
        return None, f"script_inputs may contain at most {MAX_INPUTS} keys."

    cleaned: dict[str, Any] = {}
    for key, val in raw.items():
        if not isinstance(key, str) or not _INPUT_KEY_RE.match(key):
            return None, f"Invalid script input key: {key!r}"
        if isinstance(val, bool):
            cleaned[key] = val
        elif isinstance(val, (int, float)):
            num = float(val)
            if not math.isfinite(num):
                return None, f"script_inputs[{key!r}] must be a finite number."
            cleaned[key] = val
        elif isinstance(val, str):
            if len(val) > MAX_TEXT_LEN:
                return None, f"script_inputs[{key!r}] exceeds {MAX_TEXT_LEN} characters."
            cleaned[key] = val
        else:
            return None, f"script_inputs[{key!r}] has unsupported type."
    return cleaned, None


def _opt_pos_float(
    val: Any, name: str, *, max_val: float | None = None
) -> tuple[float | None, str | None]:
    if val is None or val == "":
        return None, None
    if isinstance(val, bool):
        return None, f"{name} must be a number or null."
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None, f"{name} must be a number or null."
    if not math.isfinite(num) or num <= 0:
        return None, f"{name} must be greater than 0."
    if max_val is not None and num > max_val:
        return None, f"{name} must be <= {max_val}."
    return num, None


def validate_config(
    payload: dict[str, Any],
    *,
    require_script_program: bool = True,
) -> tuple[dict[str, Any] | None, str | None]:
    """Validate and normalize a full or merged configuration dictionary."""
    if not isinstance(payload, dict):
        return None, "Configuration must be a JSON object."

    cfg = dict(DEFAULT_CONFIG)
    cfg.update(payload)

    script_file = str(cfg.get("script_file") or "").strip()
    if not _SCRIPT_NAME_RE.match(script_file):
        return None, f"Invalid script_file: {script_file!r}."
    if require_script_program:
        program_path = SCRIPTS_DIR / f"{script_file}{PROGRAM_SUFFIX}"
        if not program_path.is_file():
            return (
                None,
                f"Compiled program not found for {script_file}. Open it in /trading and save it first.",
            )
    cfg["script_file"] = script_file

    inputs, err = _validate_inputs(cfg.get("script_inputs"))
    if err:
        return None, err
    if require_script_program:
        inputs, err = check_inputs_against_program(script_file, inputs or {})
        if err:
            return None, err
    cfg["script_inputs"] = inputs

    cfg["strategy_name"] = (
        str(cfg.get("strategy_name") or "nifty_two_options").strip() or "nifty_two_options"
    )
    cfg["underlying"] = "NIFTY"
    cfg["underlying_exchange"] = "NSE_INDEX"
    cfg["option_exchange"] = "NFO"

    interval = str(cfg.get("interval") or "").strip()
    if interval not in ALLOWED_INTERVALS:
        return None, f"interval must be one of {', '.join(ALLOWED_INTERVALS)}."
    cfg["interval"] = interval

    lots_raw = cfg.get("lots")
    if isinstance(lots_raw, bool) or not isinstance(lots_raw, int):
        try:
            if isinstance(lots_raw, bool) or float(lots_raw) != int(lots_raw):
                return None, "lots must be a whole integer."
            lots = int(lots_raw)
        except (TypeError, ValueError):
            return None, "lots must be a whole integer."
    else:
        lots = lots_raw
    if lots < 1 or lots > 100:
        return None, "lots must be between 1 and 100."
    cfg["lots"] = lots

    product = str(cfg.get("product") or "").strip().upper()
    if product not in ALLOWED_PRODUCTS:
        return None, f"product must be one of {', '.join(ALLOWED_PRODUCTS)}."
    cfg["product"] = product

    expiry_rank = str(cfg.get("expiry_rank") or "").strip()
    if expiry_rank not in ALLOWED_EXPIRY_RANKS:
        return None, f"expiry_rank must be one of {', '.join(ALLOWED_EXPIRY_RANKS)}."
    cfg["expiry_rank"] = expiry_rank

    for key in ("ce_offset", "pe_offset"):
        offset = str(cfg.get(key) or "").strip().upper()
        if not _OFFSET_RE.match(offset):
            return None, f"{key} must be ATM, ITM1-ITM50, or OTM1-OTM50."
        cfg[key] = offset

    direction = str(cfg.get("trade_direction") or "").strip().upper()
    if direction not in ALLOWED_DIRECTIONS:
        return None, f"trade_direction must be one of {', '.join(ALLOWED_DIRECTIONS)}."
    cfg["trade_direction"] = direction

    entry_window = str(cfg.get("entry_window") or "").strip()
    m_win = _WINDOW_RE.match(entry_window)
    if not m_win:
        return None, "entry_window must be in HH:MM-HH:MM format (IST)."
    start_m = int(m_win.group(1)) * 60 + int(m_win.group(2))
    end_m = int(m_win.group(3)) * 60 + int(m_win.group(4))
    if start_m >= end_m:
        return None, "entry_window start must be earlier than end."
    cfg["entry_window"] = entry_window

    eod_time = str(cfg.get("eod_squareoff_time") or "").strip()
    if not _TIME_RE.match(eod_time):
        return None, "eod_squareoff_time must be in HH:MM format (IST)."
    cfg["eod_squareoff_time"] = eod_time

    cfg["pause_new_entries"] = bool(cfg.get("pause_new_entries", False))

    sl_pct, err = _opt_pos_float(cfg.get("option_sl_pct"), "option_sl_pct", max_val=99.0)
    if err:
        return None, err
    cfg["option_sl_pct"] = sl_pct

    tgt_pct, err = _opt_pos_float(cfg.get("option_target_pct"), "option_target_pct", max_val=500.0)
    if err:
        return None, err
    cfg["option_target_pct"] = tgt_pct

    trail_act, err = _opt_pos_float(
        cfg.get("option_trail_activate_pct"), "option_trail_activate_pct", max_val=500.0
    )
    if err:
        return None, err
    cfg["option_trail_activate_pct"] = trail_act

    trail_step, err = _opt_pos_float(
        cfg.get("option_trail_step_pct"), "option_trail_step_pct", max_val=99.0
    )
    if err:
        return None, err
    cfg["option_trail_step_pct"] = trail_step

    daily_loss, err = _opt_pos_float(cfg.get("daily_max_loss_inr"), "daily_max_loss_inr")
    if err:
        return None, err
    cfg["daily_max_loss_inr"] = daily_loss

    try:
        max_trades = int(cfg.get("max_trades_per_day", 0))
    except (TypeError, ValueError):
        return None, "max_trades_per_day must be an integer >= 0."
    if max_trades < 0:
        return None, "max_trades_per_day must be >= 0."
    cfg["max_trades_per_day"] = max_trades

    try:
        cooldown = int(cfg.get("cooldown_seconds", 5))
    except (TypeError, ValueError):
        return None, "cooldown_seconds must be an integer between 0 and 300."
    if cooldown < 0 or cooldown > 300:
        return None, "cooldown_seconds must be between 0 and 300."
    cfg["cooldown_seconds"] = cooldown

    try:
        poll_sec = float(cfg.get("poll_seconds", 2.0))
    except (TypeError, ValueError):
        return None, "poll_seconds must be a number between 0.5 and 30."
    if not math.isfinite(poll_sec) or poll_sec < 0.5 or poll_sec > 30.0:
        return None, "poll_seconds must be between 0.5 and 30."
    cfg["poll_seconds"] = poll_sec

    try:
        history_days = int(cfg.get("history_days", 5))
    except (TypeError, ValueError):
        return None, "history_days must be an integer between 1 and 30."
    if history_days < 1 or history_days > 30:
        return None, "history_days must be between 1 and 30."
    cfg["history_days"] = history_days

    return cfg, None


def read_config() -> dict[str, Any]:
    """Read current config merged with defaults."""
    cfg = dict(DEFAULT_CONFIG)
    try:
        raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            cfg.update(raw)
    except FileNotFoundError:
        pass
    except (OSError, ValueError):
        pass
    return cfg


def write_config(
    patch_or_full: dict[str, Any],
    *,
    user_id: str | None = None,
    require_script_program: bool = True,
) -> tuple[dict[str, Any] | None, str | None]:
    """Merge, validate, and atomically write configuration."""
    if not isinstance(patch_or_full, dict):
        return None, "Request body must be a JSON object."

    with _WRITE_LOCK:
        current = read_config()
        merged = dict(current)
        merged.update(patch_or_full)
        if user_id is not None:
            merged["user_id"] = user_id

        validated, err = validate_config(merged, require_script_program=require_script_program)
        if err or validated is None:
            return None, err

        validated["updated_at"] = _now_ist_iso()
        CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = CONFIG_FILE.with_name(f"{CONFIG_FILE.name}.{uuid.uuid4().hex}.tmp")
        tmp_path.write_text(json.dumps(validated, indent=2), encoding="utf-8")
        os.replace(tmp_path, CONFIG_FILE)
        return validated, None


def config_fingerprint(path: Path = CONFIG_FILE) -> tuple[int, int] | None:
    """Return (mtime_ns, size) for fast hot-reload detection, or None if missing."""
    try:
        st = path.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None
