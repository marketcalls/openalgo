# services/seconds_recorder_service.py
"""
Automatic Live Seconds Recorder Service.

Runs inside the OpenAlgo server and streams live ticks from OpenAlgo's
WebSocket proxy (127.0.0.1:WEBSOCKET_PORT), aggregates them into 1-second
OHLCV + OI bars in memory, and batch-flushes them to Historify's DuckDB
store (`interval='1s'`).

Because 1s bars are stored in `market_data`, any seconds timeframe
(`1s`, `5s`, `10s`, `15s`, `30s`, `45s`) can be queried and charted
natively across Historify Charts, the Trading terminal, Homework, and
OpenScript backtesting.
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd
import pytz

from database.auth_db import (
    get_broker_name,
    get_first_available_api_key,
    get_session_identity,
)
from database.historify_db import (
    get_seconds_recorder_config,
    save_seconds_recorder_config,
    upsert_market_data,
)
from services.websocket_client import WebSocketClient, get_websocket_client
from utils import real_threading
from utils.logging import get_logger

logger = get_logger(__name__)

_IST = pytz.timezone("Asia/Kolkata")
_WS_HOST = os.getenv("WEBSOCKET_HOST", "127.0.0.1")
_WS_PORT = int(os.getenv("WEBSOCKET_PORT", "8765"))
_FLUSH_INTERVAL_SEC = 5.0
_LOOP_POLL_SEC = 1.0
_MAX_FILL_GAP_SEC = 300  # Do not synthesize more than 5 min of flat bars across outages
_RAW_TICKS_DIR = Path("data") / "raw_ticks"


# Known broker WebSocket Quote-mode capacity hints for UI display
_BROKER_WS_LIMITS: dict[str, dict[str, Any]] = {
    "groww": {"max_quote_symbols": 1000, "max_per_request": 100, "note": "Groww NATS feed supports up to 1,000 instruments"},
    "dhan": {"max_quote_symbols": 5000, "max_per_request": 100, "note": "Dhan v2 supports up to 5,000 Quote instruments"},
    "dhan_sandbox": {"max_quote_symbols": 5000, "max_per_request": 100, "note": "Dhan Sandbox supports up to 5,000 Quote instruments"},
    "zerodha": {"max_quote_symbols": 3000, "max_per_request": 3000, "note": "Kite Ticker supports up to 3,000 instruments per socket"},
    "angel": {"max_quote_symbols": 1000, "max_per_request": 1000, "note": "SmartAPI WS supports up to 1,000 instruments"},
    "fyers": {"max_quote_symbols": 200, "max_per_request": 200, "note": "Fyers WS supports up to 200 symbols"},
    "upstox": {"max_quote_symbols": 1000, "max_per_request": 100, "note": "Upstox market feed supports 1,000+ instruments"},
}


def default_recorder_symbols() -> list[dict[str, Any]]:
    """
    Default seconds-recorder preset:
    - NIFTY 50 & BANKNIFTY spot indices
    - Nearest NIFTY & BANKNIFTY futures (with volume + OI)
    - 10 closest 100-point NIFTY option strikes (CE + PE = 20 contracts), pinned all day
    - 10 closest 500-point BANKNIFTY option strikes (CE + PE = 20 contracts), pinned all day
    """
    entries: list[dict[str, Any]] = [
        {
            "id": "nifty-spot",
            "kind": "symbol",
            "symbol": "NIFTY",
            "exchange": "NSE_INDEX",
            "label": "NIFTY 50 Index",
            "mode": "Quote",
            "enabled": True,
        },
        {
            "id": "banknifty-spot",
            "kind": "symbol",
            "symbol": "BANKNIFTY",
            "exchange": "NSE_INDEX",
            "label": "BANK NIFTY Index",
            "mode": "Quote",
            "enabled": True,
        },
        {
            "id": "nifty-fut",
            "kind": "auto_fut",
            "underlying": "NIFTY",
            "symbol": "",
            "exchange": "NFO",
            "label": "NIFTY Current Future",
            "mode": "Quote",
            "enabled": True,
        },
        {
            "id": "banknifty-fut",
            "kind": "auto_fut",
            "underlying": "BANKNIFTY",
            "symbol": "",
            "exchange": "NFO",
            "label": "BANKNIFTY Current Future",
            "mode": "Quote",
            "enabled": True,
        },
    ]

    for underlying, step, count in (("NIFTY", 100, 10), ("BANKNIFTY", 500, 10)):
        prefix = underlying.lower()
        for idx in range(count):
            for opt_type in ("CE", "PE"):
                entries.append(
                    {
                        "id": f"{prefix}-step{step}-{idx}-{opt_type.lower()}",
                        "kind": "auto_strike",
                        "underlying": underlying,
                        "strike_step": step,
                        "ladder_count": count,
                        "ladder_index": idx,
                        "option_type": opt_type,
                        "symbol": "",
                        "exchange": "NFO",
                        "label": f"{underlying} {step}-pt #{idx + 1} {opt_type}",
                        "mode": "Quote",
                        "enabled": True,
                    }
                )

    return entries


def default_recorder_config() -> dict[str, Any]:
    return {
        "auto_enabled": True,
        "market_hours_only": True,
        "market_start": "09:15",
        "market_end": "15:30",
        "fill_empty_seconds": True,
        "save_raw_ticks": False,
        "symbols": default_recorder_symbols(),
    }


def _parse_hhmm(spec: str, fallback: tuple[int, int]) -> int:
    try:
        hh, mm = (int(x) for x in spec.strip().split(":"))
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            return hh * 60 + mm
    except Exception:
        pass
    return fallback[0] * 60 + fallback[1]


def _is_within_market_window(start_hhmm: str, end_hhmm: str) -> bool:
    now = datetime.now(_IST)
    if now.weekday() >= 5:
        return False
    cur_min = now.hour * 60 + now.minute
    start_min = _parse_hhmm(start_hhmm, (9, 15))
    end_min = _parse_hhmm(end_hhmm, (15, 30))
    return start_min <= cur_min < end_min


def _parse_expiry_date(exp_str: str) -> datetime | None:
    for fmt in ("%d-%b-%y", "%d%b%y", "%d-%b-%Y", "%d%b%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(exp_str.strip().upper(), fmt)
        except ValueError:
            continue
    return None


def _pick_nearest_expiry(expiries: list[str], expiry_offset: int = 0) -> str | None:
    today = datetime.now(_IST).date()
    parsed: list[tuple[datetime, str]] = []
    for raw in expiries:
        dt = _parse_expiry_date(raw)
        if dt and dt.date() >= today:
            parsed.append((dt, raw))
    if not parsed:
        if not expiries:
            return None
        return expiries[min(max(expiry_offset, 0), len(expiries) - 1)]
    parsed.sort(key=lambda item: item[0])
    idx = max(0, expiry_offset)
    if idx >= len(parsed):
        return parsed[-1][1]
    return parsed[idx][1]


def _resolve_nearest_future(underlying: str, exchange: str = "NFO") -> tuple[str | None, str | None]:
    try:
        from database.symbol import SymToken
        from services.expiry_service import get_expiry_dates

        ok, resp, _ = get_expiry_dates(underlying, exchange, "futures")
        expiries = resp.get("data", []) if ok else []
        nearest = _pick_nearest_expiry(expiries)

        query = SymToken.query.filter(
            SymToken.exchange == exchange.upper(),
            SymToken.name == underlying.upper(),
            SymToken.instrumenttype.in_(["FUTIDX", "FUTSTK", "FUT"]),
        )
        if nearest:
            row = query.filter(SymToken.expiry == nearest).first()
            if row:
                return row.symbol, None

        rows = query.all()
        if not rows:
            return None, f"No futures found for {underlying} in master contracts"
        # Pick row with earliest upcoming expiry
        best = min(
            rows,
            key=lambda r: _parse_expiry_date(r.expiry or "") or datetime.max,
        )
        return best.symbol, None
    except Exception as exc:
        return None, str(exc)


def _lookup_today_open_spot(underlying: str, spot_exchange: str) -> float | None:
    """Return today's first recorded post-09:15:05 IST spot close so mid-day restarts keep morning strikes."""
    try:
        from database.historify_db import get_connection

        now_ist = datetime.now(_IST)
        open_anchor = _IST.localize(
            datetime(now_ist.year, now_ist.month, now_ist.day, 9, 15, 5)
        )
        end_anchor = _IST.localize(
            datetime(now_ist.year, now_ist.month, now_ist.day, 23, 59, 59)
        )
        start_ts = int(open_anchor.timestamp())
        end_ts = int(end_anchor.timestamp())
        with get_connection() as conn:
            for iv in ("1s", "1m"):
                row = conn.execute(
                    """
                    SELECT close FROM market_data
                    WHERE symbol = ? AND exchange = ? AND interval = ?
                      AND timestamp BETWEEN ? AND ?
                    ORDER BY timestamp ASC
                    LIMIT 1
                    """,
                    [underlying.upper(), spot_exchange.upper(), iv, start_ts, end_ts],
                ).fetchone()
                if row and row[0] and float(row[0]) > 0:
                    return float(row[0])
    except Exception:
        pass
    return None


def _lookup_spot_ltp(
    underlying: str,
    spot_exchange: str,
    api_key: str | None,
    cached_spot_ltp: float | None = None,
    prefer_today_open: bool = True,
) -> float | None:
    if prefer_today_open:
        today_open = _lookup_today_open_spot(underlying, spot_exchange)
        if today_open and today_open > 0:
            return today_open

    if cached_spot_ltp and cached_spot_ltp > 0:
        return cached_spot_ltp

    if api_key:
        try:
            from services.quotes_service import get_quotes

            ok, resp, _ = get_quotes(underlying, spot_exchange, api_key=api_key)
            if ok:
                ltp = float((resp.get("data") or {}).get("ltp") or 0)
                if ltp > 0:
                    return ltp
        except Exception:
            pass

    # Fallback: latest stored bar in Historify DuckDB (useful after market hours)
    try:
        from database.historify_db import get_ohlcv

        for iv in ("1s", "1m", "D"):
            df = get_ohlcv(underlying, spot_exchange, iv)
            if df is not None and not df.empty:
                last_close = float(df.iloc[-1]["close"])
                if last_close > 0:
                    return last_close
    except Exception:
        pass

    return None


def _nearest_strike_multiples(
    spot: float,
    step: int,
    count: int,
    available_strikes: list[int] | None = None,
) -> list[int]:
    """Return `count` multiples of `step` nearest to `spot`, sorted ascending."""
    if step <= 0 or count <= 0 or spot <= 0:
        return []
    if available_strikes:
        candidates = sorted({s for s in available_strikes if s > 0 and s % step == 0})
    else:
        center = int(round(spot / step))
        candidates = [(center + offset) * step for offset in range(-count - 2, count + 3) if (center + offset) * step > 0]
    if not candidates:
        return []
    closest = sorted(candidates, key=lambda s: (abs(s - spot), s))[:count]
    return sorted(closest)


def _resolve_option_ladder(
    underlying: str,
    exchange: str,
    step: int,
    count: int,
    api_key: str | None,
    spot_ltp_map: dict[str, float],
    prefer_today_open: bool = True,
    expiry_offset: int = 0,
) -> tuple[list[dict[str, str | int]], str | None]:
    """Resolve the `count` closest `step`-multiple strikes (CE + PE) for `underlying`."""
    spot_exchange = "BSE_INDEX" if underlying in ("SENSEX", "BANKEX", "SENSEX50") else "NSE_INDEX"
    try:
        from database.symbol import SymToken
        from services.expiry_service import get_expiry_dates

        ok, resp, _ = get_expiry_dates(underlying, exchange, "options")
        expiries = resp.get("data", []) if ok else []
        nearest = _pick_nearest_expiry(expiries, expiry_offset=expiry_offset)
        if not nearest:
            return [], f"No option expiries found for {underlying} (download master contracts)"

        ltp = _lookup_spot_ltp(
            underlying,
            spot_exchange,
            api_key,
            cached_spot_ltp=spot_ltp_map.get(f"{spot_exchange}:{underlying}"),
            prefer_today_open=prefer_today_open,
        )
        if not ltp or ltp <= 0:
            return [], f"Waiting for {underlying} price to resolve {step}-pt strike ladder"

        rows = SymToken.query.filter(
            SymToken.exchange == exchange.upper(),
            SymToken.name == underlying.upper(),
            SymToken.expiry == nearest,
            SymToken.instrumenttype.in_(["CE", "PE", "OPTIDX"]),
        ).all()

        by_strike: dict[int, dict[str, str]] = {}
        for row in rows:
            if row.strike is None:
                continue
            try:
                strike_int = int(round(float(row.strike)))
            except (TypeError, ValueError):
                continue
            if abs(float(row.strike) - strike_int) > 1e-4 or strike_int % step != 0:
                continue
            inst = str(row.instrumenttype or "").upper()
            opt_side = inst if inst in ("CE", "PE") else ("CE" if str(row.symbol).upper().endswith("CE") else "PE" if str(row.symbol).upper().endswith("PE") else "")
            if opt_side in ("CE", "PE") and row.symbol:
                by_strike.setdefault(strike_int, {})[opt_side] = str(row.symbol)

        complete_strikes = [s for s, pair in by_strike.items() if "CE" in pair and "PE" in pair]
        candidate_strikes = complete_strikes or list(by_strike.keys())
        chosen = _nearest_strike_multiples(ltp, step, count, candidate_strikes)
        if not chosen:
            return [], f"No {step}-pt option strikes found for {underlying} {nearest}"

        slots: list[dict[str, str | int]] = []
        for strike in chosen:
            pair = by_strike.get(strike, {})
            slots.append(
                {
                    "strike": strike,
                    "CE": pair.get("CE", ""),
                    "PE": pair.get("PE", ""),
                }
            )
        return slots, None
    except Exception as exc:
        return [], str(exc)


def _resolve_option_entry(
    entry: dict[str, Any],
    api_key: str | None,
    spot_ltp_map: dict[str, float],
) -> tuple[str | None, str | None]:
    underlying = str(entry.get("underlying") or "NIFTY").upper()
    exchange = str(entry.get("exchange") or "NFO").upper()
    offset = str(entry.get("offset") or "ATM").upper()
    opt_type = str(entry.get("option_type") or "CE").upper()
    spot_exchange = "BSE_INDEX" if underlying in ("SENSEX", "BANKEX", "SENSEX50") else "NSE_INDEX"

    try:
        from services.expiry_service import get_expiry_dates
        from services.option_symbol_service import get_option_symbol

        ok, resp, _ = get_expiry_dates(underlying, exchange, "options")
        expiries = resp.get("data", []) if ok else []
        expiry_offset = int(entry.get("expiry_offset") or 0)
        nearest = _pick_nearest_expiry(expiries, expiry_offset=expiry_offset)
        if not nearest:
            return None, f"No option expiries found for {underlying} (download master contracts)"

        # option_symbol_service expects DDMMMYY without hyphens (e.g., "08DEC26")
        exp_dt = _parse_expiry_date(nearest)
        expiry_ddmmmyy = exp_dt.strftime("%d%b%y").upper() if exp_dt else nearest.replace("-", "").upper()

        ltp = _lookup_spot_ltp(
            underlying,
            spot_exchange,
            api_key,
            cached_spot_ltp=spot_ltp_map.get(f"{spot_exchange}:{underlying}"),
        )
        if not ltp or ltp <= 0:
            return None, f"Waiting for {underlying} price to resolve {offset} {opt_type}"

        if not api_key:
            return None, "Waiting for active API key / broker session"

        sym_ok, sym_resp, _ = get_option_symbol(
            underlying=underlying,
            exchange=spot_exchange,
            expiry_date=expiry_ddmmmyy,
            strike_int=None,
            offset=offset,
            option_type=opt_type,
            api_key=api_key,
            underlying_ltp=ltp,
        )
        if sym_ok and sym_resp.get("symbol"):
            return str(sym_resp["symbol"]), None
        return None, sym_resp.get("message") or f"Failed to resolve {underlying} {offset} {opt_type}"
    except Exception as exc:
        return None, str(exc)


class SecondsRecorderService:
    """Singleton server-side 1-second live bar collector."""

    def __init__(self) -> None:
        self._lock = real_threading.Lock()
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._started = False

        self._manual_override: bool | None = None  # True=force start, False=force stop, None=follow auto_enabled
        self._ws_client: WebSocketClient | None = None
        self._ws_api_key: str | None = None
        self._subscribed_keys: set[tuple[str, str, str]] = set()  # (exchange, symbol, mode)

        # Open bars per (exchange, symbol) -> {timestamp, open, high, low, close, volume, oi, ticks}
        self._open_bars: dict[tuple[str, str], dict[str, Any]] = {}
        self._completed_bars: dict[tuple[str, str], list[dict[str, Any]]] = {}
        self._last_cum_vol: dict[tuple[str, str], int] = {}
        self._last_closed_bar: dict[tuple[str, str], dict[str, Any]] = {}
        self._raw_tick_buffer: dict[tuple[str, str], list[dict[str, Any]]] = {}

        # Live telemetry
        self._symbol_stats: dict[tuple[str, str], dict[str, Any]] = {}
        self._resolved_entries: dict[str, dict[str, Any]] = {}
        self._recent_tick_times: deque[float] = deque(maxlen=5000)
        self._total_ticks = 0
        self._total_bars_written = 0
        self._last_flush_at: str | None = None
        self._recording_started_at: str | None = None
        self._flush_errors = 0
        self._last_error: str | None = None
        self._state = "stopped"
        self._state_reason = "Initializing"
        self._last_resolve_date: str | None = None
        self._morning_atm_resolved_date: str | None = None
        self._cached_config: dict[str, Any] | None = None

    def start_coordinator(self) -> None:
        """Start the background coordinator loop once at server boot."""
        with self._lock:
            if self._started:
                return
            self._started = True

        # Seed default config if DB has none yet
        if get_seconds_recorder_config() is None:
            try:
                save_seconds_recorder_config(default_recorder_config())
            except Exception as exc:
                logger.warning(f"Could not seed default seconds recorder config: {exc}")

        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run_loop,
            daemon=True,
            name="openalgo-seconds-recorder",
        )
        self._thread.start()
        logger.info("Live Seconds Recorder coordinator started")

    def shutdown(self) -> None:
        self._stop_event.set()
        self._flush_all(force_open=True)
        self._unsubscribe_all()

    def get_config(self) -> dict[str, Any]:
        with self._lock:
            if self._cached_config is not None:
                return dict(self._cached_config)

        cfg = get_seconds_recorder_config()
        if cfg is None:
            cfg = default_recorder_config()
            try:
                cfg = save_seconds_recorder_config(cfg)
            except Exception:
                pass

        with self._lock:
            self._cached_config = dict(cfg)
        return dict(cfg)

    def update_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        current = self.get_config()
        merged = {
            "auto_enabled": bool(patch.get("auto_enabled", current.get("auto_enabled", True))),
            "market_hours_only": bool(
                patch.get("market_hours_only", current.get("market_hours_only", True))
            ),
            "market_start": str(patch.get("market_start") or current.get("market_start") or "09:15"),
            "market_end": str(patch.get("market_end") or current.get("market_end") or "15:30"),
            "fill_empty_seconds": bool(
                patch.get("fill_empty_seconds", current.get("fill_empty_seconds", False))
            ),
            "save_raw_ticks": bool(
                patch.get("save_raw_ticks", current.get("save_raw_ticks", False))
            ),
            "symbols": patch["symbols"] if isinstance(patch.get("symbols"), list) else current.get("symbols", []),
        }
        saved = save_seconds_recorder_config(merged)
        with self._lock:
            self._cached_config = dict(saved)
            self._resolved_entries.clear()
        return dict(saved)

    def reset_defaults(self) -> dict[str, Any]:
        current = dict(self.get_config())
        current["symbols"] = default_recorder_symbols()
        saved = save_seconds_recorder_config(current)
        with self._lock:
            self._cached_config = dict(saved)
            self._resolved_entries.clear()
        self.resolve_all_entries()
        return dict(saved)

    def start_manual(self) -> dict[str, Any]:
        with self._lock:
            self._manual_override = True
            self._last_error = None
        return self.get_status()

    def stop_manual(self) -> dict[str, Any]:
        with self._lock:
            self._manual_override = False
        self._flush_all(force_open=True)
        self._unsubscribe_all()
        with self._lock:
            self._state = "stopped"
            self._state_reason = "Stopped manually"
        return self.get_status()

    def clear_manual_override(self) -> dict[str, Any]:
        with self._lock:
            self._manual_override = None
        return self.get_status()

    def resolve_all_entries(self, prefer_today_open: bool = True) -> list[dict[str, Any]]:
        """Resolve any dynamic (auto_fut / auto_opt / auto_strike) entries where possible."""
        cfg = self.get_config()
        api_key = get_first_available_api_key()
        with self._lock:
            spot_ltp_map = {
                f"{exch}:{sym}": float(st["last_ltp"])
                for (exch, sym), st in self._symbol_stats.items()
                if st.get("last_ltp")
            }

        ladder_cache: dict[tuple[str, str, int, int, int], tuple[list[dict[str, str | int]], str | None]] = {}
        results = []
        for raw_entry in cfg.get("symbols", []):
            entry = dict(raw_entry)
            eid = str(entry.get("id") or f"{entry.get('exchange')}:{entry.get('symbol')}")
            kind = entry.get("kind", "symbol")

            resolved_sym = entry.get("symbol") or ""
            resolved_exch = (entry.get("exchange") or "NFO").upper()
            err = None

            if kind == "auto_fut":
                underlying = str(entry.get("underlying") or "NIFTY").upper()
                sym, err = _resolve_nearest_future(underlying, resolved_exch)
                if sym:
                    resolved_sym = sym
            elif kind == "auto_opt":
                sym, err = _resolve_option_entry(entry, api_key, spot_ltp_map)
                if sym:
                    resolved_sym = sym
            elif kind == "auto_strike":
                underlying = str(entry.get("underlying") or "NIFTY").upper()
                step = int(entry.get("strike_step") or (500 if underlying == "BANKNIFTY" else 100))
                count = int(entry.get("ladder_count") or 10)
                idx = int(entry.get("ladder_index") or 0)
                expiry_offset = int(entry.get("expiry_offset") or 0)
                opt_type = str(entry.get("option_type") or "CE").upper()
                cache_key = (underlying, resolved_exch, step, count, expiry_offset)
                if cache_key not in ladder_cache:
                    ladder_cache[cache_key] = _resolve_option_ladder(
                        underlying,
                        resolved_exch,
                        step,
                        count,
                        api_key,
                        spot_ltp_map,
                        prefer_today_open=prefer_today_open,
                        expiry_offset=expiry_offset,
                    )
                slots, err = ladder_cache[cache_key]
                if not err and 0 <= idx < len(slots):
                    resolved_sym = str(slots[idx].get(opt_type) or "")
                    if not resolved_sym:
                        err = f"Missing {opt_type} contract at strike {slots[idx].get('strike')}"
                elif not err:
                    err = f"Ladder index {idx} out of range ({len(slots)} strikes)"

            info = {
                "id": eid,
                "resolved_symbol": resolved_sym,
                "exchange": resolved_exch,
                "resolve_error": err,
            }
            with self._lock:
                self._resolved_entries[eid] = info
            results.append(info)

        try:
            from utils.db_sessions import remove_all_scoped_sessions

            remove_all_scoped_sessions()
        except Exception:
            pass

        return results

    def get_status(self) -> dict[str, Any]:
        cfg = self.get_config()
        api_key = get_first_available_api_key()
        broker = get_broker_name(api_key) if api_key else None
        limit_info = _BROKER_WS_LIMITS.get(
            (broker or "").lower(),
            {"max_quote_symbols": 1000, "max_per_request": 100, "note": "Standard WebSocket Quote limit"},
        )

        now = time.time()
        with self._lock:
            while self._recent_tick_times and now - self._recent_tick_times[0] > 5.0:
                self._recent_tick_times.popleft()
            ticks_per_sec = round(len(self._recent_tick_times) / 5.0, 1)

            subscribed_pairs = {(ex, sym) for ex, sym, _ in self._subscribed_keys}
            pending_bars = sum(len(v) for v in self._completed_bars.values()) + len(self._open_bars)

            entries_status = []
            for raw_entry in cfg.get("symbols", []):
                eid = str(raw_entry.get("id") or f"{raw_entry.get('exchange')}:{raw_entry.get('symbol')}")
                res = self._resolved_entries.get(eid, {})
                sym = (res.get("resolved_symbol") or raw_entry.get("symbol") or "").upper()
                exch = (res.get("exchange") or raw_entry.get("exchange") or "").upper()
                st = self._symbol_stats.get((exch, sym), {}) if sym else {}
                entries_status.append(
                    {
                        **raw_entry,
                        "id": eid,
                        "resolved_symbol": sym,
                        "exchange": exch,
                        "subscribed": (exch, sym) in subscribed_pairs,
                        "resolve_error": res.get("resolve_error"),
                        "last_ltp": st.get("last_ltp"),
                        "last_volume": st.get("last_volume"),
                        "last_oi": st.get("last_oi"),
                        "last_tick_at": st.get("last_tick_at"),
                        "ticks_today": st.get("ticks_today", 0),
                        "bars_written_today": st.get("bars_written_today", 0),
                    }
                )

            return {
                "running": self._state == "recording",
                "state": self._state,
                "state_reason": self._state_reason,
                "manual_override": self._manual_override,
                "broker": broker,
                "has_api_key": bool(api_key),
                "ws_connected": bool(self._ws_client and self._ws_client.connected and self._ws_client.authenticated),
                "broker_limits": limit_info,
                "config": cfg,
                "entries": entries_status,
                "stats": {
                    "total_ticks": self._total_ticks,
                    "total_bars_written": self._total_bars_written,
                    "pending_bars": pending_bars,
                    "ticks_per_sec": ticks_per_sec,
                    "subscribed_count": len(subscribed_pairs),
                    "enabled_count": sum(1 for e in cfg.get("symbols", []) if e.get("enabled", True)),
                    "last_flush_at": self._last_flush_at,
                    "started_at": self._recording_started_at,
                    "flush_errors": self._flush_errors,
                    "last_error": self._last_error,
                },
            }

    # ------------------------------------------------------------------
    # Internal coordinator & tick aggregation
    # ------------------------------------------------------------------

    def _run_loop(self) -> None:
        last_flush = time.monotonic()
        last_resolve = 0.0

        while not self._stop_event.is_set():
            try:
                cfg = self.get_config()
                today_str = datetime.now(_IST).strftime("%Y-%m-%d")
                if self._last_resolve_date != today_str:
                    # New trading day: reset daily counters & clear yesterday's spot/resolved cache
                    with self._lock:
                        self._last_resolve_date = today_str
                        self._morning_atm_resolved_date = None
                        self._resolved_entries.clear()
                        self._last_cum_vol.clear()
                        for st in self._symbol_stats.values():
                            st["last_ltp"] = None
                            st["ticks_today"] = 0
                            st["bars_written_today"] = 0

                if not self._resolved_entries and cfg.get("symbols"):
                    # Resolve preview symbols right away on startup / new day
                    self.resolve_all_entries()

                with self._lock:
                    override = self._manual_override

                should_record = False
                if override is True:
                    should_record = True
                elif override is False:
                    should_record = False
                elif cfg.get("auto_enabled", False):
                    if not cfg.get("market_hours_only", True) or _is_within_market_window(
                        cfg.get("market_start", "09:15"),
                        cfg.get("market_end", "15:30"),
                    ):
                        should_record = True
                    else:
                        with self._lock:
                            self._state = "armed"
                            self._state_reason = (
                                f"Scheduled for market hours ({cfg.get('market_start', '09:15')}-"
                                f"{cfg.get('market_end', '15:30')} IST)"
                            )
                else:
                    with self._lock:
                        self._state = "stopped"
                        self._state_reason = "Auto-record is disabled"

                if should_record:
                    self._ensure_recording(cfg, now_mono=time.monotonic(), last_resolve=last_resolve)
                    if time.monotonic() - last_resolve >= 15.0:
                        last_resolve = time.monotonic()
                else:
                    if self._subscribed_keys:
                        self._flush_all(force_open=True)
                        self._unsubscribe_all()

                now_mono = time.monotonic()
                if now_mono - last_flush >= _FLUSH_INTERVAL_SEC:
                    self._flush_all(force_open=False)
                    last_flush = now_mono

            except Exception as exc:
                logger.exception(f"Seconds recorder loop error: {exc}")
                with self._lock:
                    self._last_error = str(exc)
            finally:
                try:
                    from utils.db_sessions import remove_all_scoped_sessions

                    remove_all_scoped_sessions()
                except Exception:
                    pass

            time.sleep(_LOOP_POLL_SEC)

    def _ensure_recording(self, cfg: dict[str, Any], now_mono: float, last_resolve: float) -> None:
        api_key = get_first_available_api_key()
        if not api_key:
            with self._lock:
                self._state = "waiting_auth"
                self._state_reason = "Waiting for active broker login & API key"
            return

        # Verify broker session has a non-revoked auth token
        try:
            token, _broker, _acct = get_session_identity(api_key)
            if not token:
                with self._lock:
                    self._state = "waiting_auth"
                    self._state_reason = "Broker session not logged in yet"
                return
        except Exception:
            pass

        # Connect WebSocket client if needed
        if (
            self._ws_client is None
            or not self._ws_client.alive
            or self._ws_api_key != api_key
        ):
            try:
                client = get_websocket_client(api_key, _WS_HOST, _WS_PORT)
                if not client.has_callback("market_data", self._on_market_data):
                    client.register_callback("market_data", self._on_market_data)
                self._ws_client = client
                self._ws_api_key = api_key
            except Exception as exc:
                with self._lock:
                    self._state = "waiting_auth"
                    self._state_reason = f"Connecting to WebSocket proxy: {exc}"
                return

        if not self._ws_client.connected or not self._ws_client.authenticated:
            with self._lock:
                self._state = "waiting_auth"
                self._state_reason = "Waiting for WebSocket proxy authentication"
            return

        # Resolve dynamic ATM/Ladder/Future entries once after 09:15:05 IST on market open
        # so the morning strikes lock cleanly for the full day, and retry if any failed.
        now_ist = datetime.now(_IST)
        today_str = now_ist.strftime("%Y-%m-%d")
        after_open = (now_ist.hour, now_ist.minute, now_ist.second) >= (9, 15, 5)
        needs_morning_refresh = after_open and self._morning_atm_resolved_date != today_str

        unresolved_exists = any(
            e.get("enabled", True)
            and e.get("kind", "symbol") in ("auto_fut", "auto_opt", "auto_strike")
            and not (self._resolved_entries.get(str(e.get("id") or ""), {}).get("resolved_symbol") or e.get("symbol"))
            for e in cfg.get("symbols", [])
        )
        if needs_morning_refresh or not self._resolved_entries or (unresolved_exists and now_mono - last_resolve >= 30.0):
            resolved_list = self.resolve_all_entries(prefer_today_open=True)
            if after_open and all(not r.get("resolve_error") for r in resolved_list):
                self._morning_atm_resolved_date = today_str

        # Hold option strike subscriptions during 09:15:00-09:15:04 until post-open spot locks
        in_preopen_buffer = now_ist.weekday() < 5 and (9, 15, 0) <= (now_ist.hour, now_ist.minute, now_ist.second) < (9, 15, 5)

        # Reconcile active subscriptions against enabled resolved entries
        desired: set[tuple[str, str, str]] = set()
        for raw_entry in cfg.get("symbols", []):
            if not raw_entry.get("enabled", True):
                continue
            if in_preopen_buffer and raw_entry.get("kind") in ("auto_opt", "auto_strike"):
                continue
            eid = str(raw_entry.get("id") or f"{raw_entry.get('exchange')}:{raw_entry.get('symbol')}")
            res = self._resolved_entries.get(eid, {})
            sym = (res.get("resolved_symbol") or raw_entry.get("symbol") or "").strip().upper()
            exch = (res.get("exchange") or raw_entry.get("exchange") or "").strip().upper()
            mode = str(raw_entry.get("mode") or "Quote")
            if sym and exch:
                desired.add((exch, sym, mode))

        to_sub = desired - self._subscribed_keys
        to_unsub = self._subscribed_keys - desired

        if to_unsub and self._ws_client:
            by_mode: dict[str, list[dict[str, str]]] = {}
            for exch, sym, mode in to_unsub:
                by_mode.setdefault(mode, []).append({"symbol": sym, "exchange": exch})
            for mode, items in by_mode.items():
                try:
                    self._ws_client.unsubscribe(items, mode=mode)
                except Exception as exc:
                    logger.debug(f"Seconds recorder unsubscribe error: {exc}")
            self._subscribed_keys -= to_unsub

        if to_sub and self._ws_client:
            by_mode = {}
            for exch, sym, mode in to_sub:
                by_mode.setdefault(mode, []).append({"symbol": sym, "exchange": exch})
            for mode, items in by_mode.items():
                try:
                    resp = self._ws_client.subscribe(items, mode=mode)
                    if resp.get("status") in ("success", "partial"):
                        self._subscribed_keys |= {(i["exchange"], i["symbol"], mode) for i in items}
                except Exception as exc:
                    logger.warning(f"Seconds recorder subscribe error: {exc}")

        with self._lock:
            self._state = "recording"
            self._state_reason = f"Recording {len(self._subscribed_keys)} instruments at 1s"
            if self._recording_started_at is None:
                self._recording_started_at = datetime.now(_IST).isoformat(timespec="seconds")

    def _unsubscribe_all(self) -> None:
        if not self._subscribed_keys or not self._ws_client:
            self._subscribed_keys.clear()
            return
        by_mode: dict[str, list[dict[str, str]]] = {}
        for exch, sym, mode in self._subscribed_keys:
            by_mode.setdefault(mode, []).append({"symbol": sym, "exchange": exch})
        for mode, items in by_mode.items():
            try:
                if self._ws_client.connected and self._ws_client.authenticated:
                    self._ws_client.unsubscribe(items, mode=mode)
            except Exception:
                pass
        self._subscribed_keys.clear()

    def _on_market_data(self, msg: dict[str, Any]) -> None:
        try:
            symbol = str(msg.get("symbol") or "").upper()
            exchange = str(msg.get("exchange") or "").upper()
            payload = msg.get("data") if isinstance(msg.get("data"), dict) else msg
            if not symbol or not exchange:
                return

            key = (exchange, symbol)
            # Only record ticks for symbols we actively manage
            if not any(ex == exchange and sy == symbol for ex, sy, _ in self._subscribed_keys):
                return

            raw_ts = payload.get("timestamp") or msg.get("timestamp") or time.time()
            ts_num = float(raw_ts)
            ts_sec = int(ts_num // 1000) if ts_num > 1e11 else int(ts_num)

            ltp_val = payload.get("ltp")
            ltp = float(ltp_val) if ltp_val is not None else 0.0
            vol_val = payload.get("volume")
            cum_vol = int(float(vol_val)) if vol_val is not None else None
            ltq_val = payload.get("last_quantity") if payload.get("last_quantity") is not None else payload.get("ltq")
            ltq = int(float(ltq_val)) if ltq_val is not None else 0
            oi_val = payload.get("oi")
            oi = int(float(oi_val)) if oi_val is not None else None

            now_wall = time.time()
            cfg = self.get_config()
            fill_empty = bool(cfg.get("fill_empty_seconds", False))
            save_raw = bool(cfg.get("save_raw_ticks", False))

            with self._lock:
                self._total_ticks += 1
                self._recent_tick_times.append(now_wall)

                st = self._symbol_stats.setdefault(
                    key,
                    {
                        "last_ltp": None,
                        "last_volume": 0,
                        "last_oi": 0,
                        "last_tick_at": None,
                        "ticks_today": 0,
                        "bars_written_today": 0,
                    },
                )
                st["ticks_today"] += 1
                st["last_tick_at"] = datetime.now(_IST).strftime("%H:%M:%S")
                if oi is not None:
                    st["last_oi"] = oi
                if cum_vol is not None:
                    st["last_volume"] = cum_vol

                if save_raw:
                    self._raw_tick_buffer.setdefault(key, []).append(
                        {
                            "ts": ts_num,
                            "ltp": ltp,
                            "volume": cum_vol,
                            "ltq": ltq,
                            "oi": oi,
                        }
                    )

                # Some adapters emit separate OI-only packets without LTP
                if ltp <= 0:
                    cur_bar = self._open_bars.get(key)
                    if cur_bar is not None and oi is not None:
                        cur_bar["oi"] = oi
                    return

                st["last_ltp"] = ltp

                # Compute delta volume for this tick
                delta_vol = 0
                if cum_vol is not None:
                    prev_cum = self._last_cum_vol.get(key)
                    if prev_cum is None:
                        self._last_cum_vol[key] = cum_vol
                        delta_vol = max(0, ltq)
                    else:
                        if cum_vol >= prev_cum:
                            delta_vol = cum_vol - prev_cum
                        else:
                            # Day reset
                            delta_vol = cum_vol
                        self._last_cum_vol[key] = cum_vol
                elif ltq > 0:
                    delta_vol = ltq

                cur = self._open_bars.get(key)
                if cur is None:
                    self._open_bars[key] = {
                        "timestamp": ts_sec,
                        "open": ltp,
                        "high": ltp,
                        "low": ltp,
                        "close": ltp,
                        "volume": delta_vol,
                        "oi": oi if oi is not None else st["last_oi"],
                    }
                    return

                if ts_sec == cur["timestamp"]:
                    if ltp > cur["high"]:
                        cur["high"] = ltp
                    if ltp < cur["low"]:
                        cur["low"] = ltp
                    cur["close"] = ltp
                    cur["volume"] += delta_vol
                    if oi is not None:
                        cur["oi"] = oi
                elif ts_sec > cur["timestamp"]:
                    # Close previous bucket
                    closed = dict(cur)
                    completed = self._completed_bars.setdefault(key, [])
                    completed.append(closed)
                    self._last_closed_bar[key] = closed

                    # Optionally synthesize quiet intermediate seconds
                    if fill_empty:
                        gap = ts_sec - closed["timestamp"] - 1
                        if 0 < gap <= _MAX_FILL_GAP_SEC:
                            for g in range(1, gap + 1):
                                completed.append(
                                    {
                                        "timestamp": closed["timestamp"] + g,
                                        "open": closed["close"],
                                        "high": closed["close"],
                                        "low": closed["close"],
                                        "close": closed["close"],
                                        "volume": 0,
                                        "oi": closed["oi"],
                                    }
                                )

                    self._open_bars[key] = {
                        "timestamp": ts_sec,
                        "open": ltp,
                        "high": ltp,
                        "low": ltp,
                        "close": ltp,
                        "volume": delta_vol,
                        "oi": oi if oi is not None else st["last_oi"],
                    }
                else:
                    # Out-of-order tick for an older second: ignore safely
                    pass

        except Exception as exc:
            logger.debug(f"Seconds recorder tick error: {exc}")

    def _flush_all(self, force_open: bool = False) -> None:
        now_sec = int(time.time())
        to_write: dict[tuple[str, str], list[dict[str, Any]]] = {}
        raw_to_write: dict[tuple[str, str], list[dict[str, Any]]] = {}

        with self._lock:
            # Close any open bar whose second has already passed (or on shutdown/stop)
            for key, cur in list(self._open_bars.items()):
                if force_open or cur["timestamp"] < now_sec:
                    self._completed_bars.setdefault(key, []).append(dict(cur))
                    self._last_closed_bar[key] = dict(cur)
                    del self._open_bars[key]

            for key, bars in list(self._completed_bars.items()):
                if bars:
                    to_write[key] = bars
                    self._completed_bars[key] = []

            for key, ticks in list(self._raw_tick_buffer.items()):
                if ticks:
                    raw_to_write[key] = ticks
                    self._raw_tick_buffer[key] = []

        if to_write:
            written_total = 0
            for (exchange, symbol), bars in to_write.items():
                try:
                    df = pd.DataFrame(bars)
                    count = upsert_market_data(df, symbol, exchange, "1s")
                    written_total += count
                    with self._lock:
                        st = self._symbol_stats.setdefault(
                            (exchange, symbol),
                            {
                                "last_ltp": None,
                                "last_volume": 0,
                                "last_oi": 0,
                                "last_tick_at": None,
                                "ticks_today": 0,
                                "bars_written_today": 0,
                            },
                        )
                        st["bars_written_today"] += count
                except Exception as exc:
                    logger.warning(f"Failed flushing 1s bars for {exchange}:{symbol}: {exc}")
                    with self._lock:
                        self._flush_errors += 1
                        self._last_error = str(exc)

            if written_total > 0:
                with self._lock:
                    self._total_bars_written += written_total
                    self._last_flush_at = datetime.now(_IST).strftime("%H:%M:%S")

        if raw_to_write:
            day_dir = _RAW_TICKS_DIR / datetime.now(_IST).strftime("%Y-%m-%d")
            try:
                day_dir.mkdir(parents=True, exist_ok=True)
                for (exchange, symbol), ticks in raw_to_write.items():
                    safe_sym = "".join(c if c.isalnum() or c in "-_" else "_" for c in symbol)
                    path = day_dir / f"{exchange}_{safe_sym}.jsonl"
                    with path.open("a", encoding="utf-8") as fh:
                        for t in ticks:
                            fh.write(json.dumps(t) + "\n")
            except Exception as exc:
                logger.debug(f"Raw tick flush failed: {exc}")


_recorder_service: SecondsRecorderService | None = None
_recorder_lock = real_threading.Lock()


def get_seconds_recorder() -> SecondsRecorderService:
    global _recorder_service
    if _recorder_service is None:
        with _recorder_lock:
            if _recorder_service is None:
                _recorder_service = SecondsRecorderService()
    return _recorder_service


def init_seconds_recorder() -> SecondsRecorderService:
    svc = get_seconds_recorder()
    svc.start_coordinator()
    return svc
