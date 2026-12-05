"""
Trading Homework Blueprint

Provides session persistence (db/homework.db), Historify 1-minute candle
retrieval with automatic broker download fallback, and live/sandbox
orderbook+tradebook synchronization for the /homework workspace.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from flask import Blueprint, jsonify, request, session

from database.auth_db import get_api_key_for_tradingview, get_auth_token
from database.homework_db import (
    bulk_upsert_sessions,
    clear_all_sessions,
    delete_session,
    list_sessions,
    upsert_session,
)
from database.settings_db import get_analyze_mode
from services.orderbook_service import get_orderbook
from services.tradebook_service import get_tradebook
from utils.logging import get_logger
from utils.session import check_session_validity

logger = get_logger(__name__)

homework_bp = Blueprint("homework_bp", __name__, url_prefix="/homework")

IST_TZ = timezone(timedelta(hours=5, minutes=30))

# Canonical OpenAlgo symbol + exchange mapping for common display names
_SYMBOL_ALIASES: dict[str, tuple[str, str]] = {
    "NIFTY 50": ("NIFTY", "NSE_INDEX"),
    "NIFTY50": ("NIFTY", "NSE_INDEX"),
    "NIFTY": ("NIFTY", "NSE_INDEX"),
    "NIFTY BANK": ("BANKNIFTY", "NSE_INDEX"),
    "BANKNIFTY": ("BANKNIFTY", "NSE_INDEX"),
    "BANK NIFTY": ("BANKNIFTY", "NSE_INDEX"),
    "FINNIFTY": ("FINNIFTY", "NSE_INDEX"),
    "NIFTY FIN SERVICE": ("FINNIFTY", "NSE_INDEX"),
    "MIDCPNIFTY": ("MIDCPNIFTY", "NSE_INDEX"),
    "NIFTY MID SELECT": ("MIDCPNIFTY", "NSE_INDEX"),
    "NIFTYNXT50": ("NIFTYNXT50", "NSE_INDEX"),
    "SENSEX": ("SENSEX", "BSE_INDEX"),
    "BSE SENSEX": ("SENSEX", "BSE_INDEX"),
    "BANKEX": ("BANKEX", "BSE_INDEX"),
}

_DEFAULT_LOT_SIZES: dict[str, int] = {
    "NIFTY": 65,
    "BANKNIFTY": 30,
    "FINNIFTY": 65,
    "MIDCPNIFTY": 120,
    "SENSEX": 20,
    "BANKEX": 30,
}

_PRESET_SYMBOLS: list[dict[str, str]] = [
    {"symbol": "NIFTY", "exchange": "NSE_INDEX", "label": "NIFTY (NSE_INDEX)"},
    {"symbol": "BANKNIFTY", "exchange": "NSE_INDEX", "label": "BANKNIFTY (NSE_INDEX)"},
    {"symbol": "FINNIFTY", "exchange": "NSE_INDEX", "label": "FINNIFTY (NSE_INDEX)"},
    {"symbol": "MIDCPNIFTY", "exchange": "NSE_INDEX", "label": "MIDCPNIFTY (NSE_INDEX)"},
    {"symbol": "SENSEX", "exchange": "BSE_INDEX", "label": "SENSEX (BSE_INDEX)"},
]

_FNO_UNDERLYING_RE = re.compile(
    r"^([A-Z&\-]+?)\d{2}(?:JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC|\d{2}|[OND]\d{2})",
    re.IGNORECASE,
)


def _resolve_symbol_exchange(raw_symbol: str, raw_exchange: str = "") -> tuple[str, str]:
    """Resolve user/vault symbol + optional exchange to OpenAlgo broker symbol & exchange."""
    sym_clean = (raw_symbol or "").strip().upper()
    exch_clean = (raw_exchange or "").strip().upper()

    # Strip "(DEMO)" or whitespace artifacts cleanly
    if sym_clean in _SYMBOL_ALIASES:
        broker_sym, default_exch = _SYMBOL_ALIASES[sym_clean]
        return broker_sym, (exch_clean or default_exch)

    if exch_clean:
        return sym_clean, exch_clean

    # Check Historify catalog for an existing match
    try:
        from services.historify_service import get_data_catalog

        ok, catalog_resp, _ = get_data_catalog()
        if ok:
            for row in catalog_resp.get("data", []) or []:
                if str(row.get("symbol", "")).upper() == sym_clean:
                    return sym_clean, str(row.get("exchange", "NSE")).upper()
    except Exception:
        pass

    # Check token_db master contract
    try:
        from database.token_db_enhanced import get_symbol_info

        for candidate_exch in ("NSE", "NSE_INDEX", "NFO", "BSE", "BSE_INDEX", "BFO", "MCX"):
            if get_symbol_info(sym_clean, candidate_exch) is not None:
                return sym_clean, candidate_exch
    except Exception:
        pass

    return sym_clean, "NSE"


def _epoch_to_ist_date_and_hhmm(ts_val: Any, include_seconds: bool = False) -> tuple[str, str]:
    """Convert epoch seconds/ms or timestamp string to (YYYY-MM-DD, HH:MM[:SS]) in IST."""
    time_fmt = "%H:%M:%S" if include_seconds else "%H:%M"
    if isinstance(ts_val, (int, float)):
        sec = float(ts_val)
        if sec > 1e12:
            sec /= 1000.0
        dt = datetime.fromtimestamp(sec, tz=IST_TZ)
        return dt.strftime("%Y-%m-%d"), dt.strftime(time_fmt)

    text = str(ts_val or "").strip()
    if text.isdigit():
        sec = float(text)
        if sec > 1e12:
            sec /= 1000.0
        dt = datetime.fromtimestamp(sec, tz=IST_TZ)
        return dt.strftime("%Y-%m-%d"), dt.strftime(time_fmt)

    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%d-%b-%Y %H:%M:%S"):
        try:
            dt = datetime.strptime(text[:19], fmt)
            return dt.strftime("%Y-%m-%d"), dt.strftime(time_fmt)
        except ValueError:
            continue

    m = re.search(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", text)
    today_str = datetime.now(IST_TZ).strftime("%Y-%m-%d")
    if m:
        hh = f"{int(m.group(1)):02d}:{int(m.group(2)):02d}"
        if include_seconds:
            ss = int(m.group(3) or 0)
            return today_str, f"{hh}:{ss:02d}"
        return today_str, hh
    return today_str, "09:15:00" if include_seconds else "09:15"


def _parse_order_timestamp(raw_ts: Any) -> tuple[str, str, str]:
    """Return (dateISO, HH:MM[:SS], hh:mm AM/PM) from an OpenAlgo order timestamp."""
    text = str(raw_ts or "").strip()
    today_iso = datetime.now(IST_TZ).strftime("%Y-%m-%d")

    def _fmt_24(dt_obj: datetime) -> str:
        return dt_obj.strftime("%H:%M:%S") if dt_obj.second else dt_obj.strftime("%H:%M")

    if text:
        # Epoch seconds/ms
        if re.fullmatch(r"\d{10,13}", text):
            sec = int(text) / (1000.0 if len(text) == 13 else 1.0)
            dt = datetime.fromtimestamp(sec, tz=IST_TZ)
            return dt.strftime("%Y-%m-%d"), _fmt_24(dt), dt.strftime("%I:%M %p")

        # Common datetime formats returned by brokers / OpenAlgo
        for fmt in (
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%dT%H:%M:%S",
            "%d-%b-%Y %H:%M:%S",
            "%d-%m-%Y %H:%M:%S",
            "%d/%m/%Y %H:%M:%S",
            "%Y-%m-%d %H:%M",
            "%d-%b-%Y %H:%M",
        ):
            try:
                dt = datetime.strptime(text[:20], fmt)
                return dt.strftime("%Y-%m-%d"), _fmt_24(dt), dt.strftime("%I:%M %p")
            except ValueError:
                continue

        # Time-only string ("09:24:15" or "09:24 AM")
        m12 = re.search(r"(\d{1,2}):(\d{2})(?::(\d{2}))?\s*(AM|PM)", text, re.IGNORECASE)
        if m12:
            h = int(m12.group(1))
            mm = int(m12.group(2))
            ss = min(59, int(m12.group(3) or 0))
            ap = m12.group(4).upper()
            if ap == "PM" and h < 12:
                h += 12
            if ap == "AM" and h == 12:
                h = 0
            dt = datetime.strptime(f"{today_iso} {h:02d}:{mm:02d}:{ss:02d}", "%Y-%m-%d %H:%M:%S")
            return today_iso, _fmt_24(dt), dt.strftime("%I:%M %p")

        m24 = re.search(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", text)
        if m24:
            h = min(23, int(m24.group(1)))
            mm = min(59, int(m24.group(2)))
            ss = min(59, int(m24.group(3) or 0))
            dt = datetime.strptime(f"{today_iso} {h:02d}:{mm:02d}:{ss:02d}", "%Y-%m-%d %H:%M:%S")
            return today_iso, _fmt_24(dt), dt.strftime("%I:%M %p")

    now_dt = datetime.now(IST_TZ)
    return now_dt.strftime("%Y-%m-%d"), _fmt_24(now_dt), now_dt.strftime("%I:%M %p")


def _extract_underlying(symbol: str, exchange: str) -> tuple[str, str]:
    """Derive chart underlying symbol + exchange from a traded contract."""
    sym = (symbol or "").strip().upper()
    exch = (exchange or "NSE").strip().upper()

    if exch in ("NFO", "BFO"):
        m = _FNO_UNDERLYING_RE.match(sym)
        if m:
            base = m.group(1).upper()
            if base in ("NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYNXT50"):
                return base, "NSE_INDEX"
            if base in ("SENSEX", "BANKEX"):
                return base, "BSE_INDEX"
            return base, ("BSE" if exch == "BFO" else "NSE")

    if sym in _SYMBOL_ALIASES:
        return _SYMBOL_ALIASES[sym]

    return sym, exch


def _format_contract_label(symbol: str, underlying: str) -> str:
    """Turn e.g. NIFTY28NOV2625850CE into readable '25850 CE' when obvious, else symbol."""
    sym = (symbol or "").strip().upper()
    m = re.match(
        rf"^{re.escape(underlying)}\d{{2}}(?:[A-Z]{{3}}|\d{{3}})(?:\d{{2}})?(\d+(?:\.\d+)?)(CE|PE)$",
        sym,
    )
    if m:
        return f"{m.group(1)} {m.group(2)}"
    return sym


def _normalize_order_type(pricetype: str) -> str:
    pt = (pricetype or "MARKET").strip().upper()
    if pt == "MARKET":
        return "Market"
    if pt == "LIMIT":
        return "Limit"
    if pt in ("SL", "SL-M"):
        return "SL"
    return pt.title()


# =============================================================================
# Session Persistence Routes (db/homework.db)
# =============================================================================


@homework_bp.route("/api/sessions", methods=["GET"])
@check_session_validity
def api_list_sessions():
    """Return all saved Homework sessions (orders + psychology notes)."""
    try:
        sessions_list = list_sessions()
        return jsonify({"status": "success", "data": sessions_list, "count": len(sessions_list)}), 200
    except Exception as exc:
        logger.exception(f"Error listing homework sessions: {exc}")
        return jsonify({"status": "error", "message": str(exc)}), 500


@homework_bp.route("/api/sessions", methods=["POST"])
@check_session_validity
def api_save_session():
    """Create or update a single Homework session."""
    try:
        payload = request.get_json(silent=True) or {}
        saved = upsert_session(payload)
        return jsonify({"status": "success", "data": saved}), 200
    except ValueError as exc:
        return jsonify({"status": "error", "message": str(exc)}), 400
    except Exception as exc:
        logger.exception(f"Error saving homework session: {exc}")
        return jsonify({"status": "error", "message": str(exc)}), 500


@homework_bp.route("/api/sessions/bulk", methods=["POST"])
@check_session_validity
def api_bulk_save_sessions():
    """Bulk upsert Homework sessions (used for backup restore or initial sync)."""
    try:
        payload = request.get_json(silent=True) or {}
        items = payload.get("sessions")
        if not isinstance(items, list):
            return jsonify({"status": "error", "message": "sessions list is required"}), 400
        saved = bulk_upsert_sessions(items)
        return jsonify({"status": "success", "data": saved, "count": len(saved)}), 200
    except Exception as exc:
        logger.exception(f"Error bulk saving homework sessions: {exc}")
        return jsonify({"status": "error", "message": str(exc)}), 500


@homework_bp.route("/api/sessions/<path:session_id>", methods=["DELETE"])
@check_session_validity
def api_delete_session(session_id: str):
    """Delete a Homework session by ID."""
    try:
        deleted = delete_session(session_id)
        return jsonify({"status": "success", "deleted": deleted}), 200
    except Exception as exc:
        logger.exception(f"Error deleting homework session {session_id}: {exc}")
        return jsonify({"status": "error", "message": str(exc)}), 500


@homework_bp.route("/api/sessions/clear", methods=["POST"])
@check_session_validity
def api_clear_sessions():
    """Clear all Homework sessions from db/homework.db."""
    try:
        count = clear_all_sessions()
        return jsonify({"status": "success", "deleted_count": count}), 200
    except Exception as exc:
        logger.exception(f"Error clearing homework sessions: {exc}")
        return jsonify({"status": "error", "message": str(exc)}), 500


# =============================================================================
# Historify Candle Fetch + Auto-Download
# =============================================================================


@homework_bp.route("/api/symbols", methods=["GET"])
@check_session_validity
def api_list_symbols():
    """Return preset indices, latest-expiry ATM options, Historify catalog symbols, and watchlist symbols."""
    try:
        from services.historify_service import get_historify_search_suggestions, get_watchlist

        query = request.args.get("query", "")
        seen: set[tuple[str, str]] = set()
        items: list[dict[str, Any]] = []

        ok_sug, sug_resp, _ = get_historify_search_suggestions(
            query=query, include_atm=True, atm_range=3
        )
        sug_data = sug_resp.get("data", {}) if ok_sug else {}
        historify_rows = sug_data.get("historify", []) or []
        atm_rows = sug_data.get("atm_options", []) or []

        hist_by_key = {(r["symbol"], r["exchange"]): r for r in historify_rows}

        # 1. NIFTY & preset indices at the very top
        for p in _PRESET_SYMBOLS:
            key = (p["symbol"], p["exchange"])
            seen.add(key)
            h = hist_by_key.get(key)
            items.append(
                {
                    **p,
                    "source": "historify" if h else "preset",
                    "intervals": h.get("intervals", []) if h else [],
                    "first_date": h.get("first_date") if h else None,
                    "last_date": h.get("last_date") if h else None,
                }
            )

        # 2. Latest-expiry ATM options
        for row in atm_rows:
            sym = str(row.get("symbol", "")).upper()
            exch = str(row.get("exchange", "NFO")).upper()
            if not sym or (sym, exch) in seen:
                continue
            seen.add((sym, exch))
            items.append(
                {
                    "symbol": sym,
                    "exchange": exch,
                    "label": f"{sym} ({exch})",
                    "source": "historify" if row.get("in_historify") else "atm",
                    "intervals": row.get("intervals", []),
                    "first_date": row.get("first_date"),
                    "last_date": row.get("last_date"),
                    "is_atm": row.get("is_atm", False),
                    "expiry": row.get("expiry"),
                }
            )

        # 3. All remaining Historify catalog symbols & options
        for row in historify_rows:
            sym = str(row.get("symbol", "")).upper()
            exch = str(row.get("exchange", "NSE")).upper()
            if not sym or (sym, exch) in seen:
                continue
            seen.add((sym, exch))
            items.append(
                {
                    "symbol": sym,
                    "exchange": exch,
                    "label": f"{sym} ({exch})",
                    "source": "historify",
                    "intervals": row.get("intervals", []),
                    "first_date": row.get("first_date"),
                    "last_date": row.get("last_date"),
                }
            )

        # 4. Watchlist symbols
        ok_wl, wl_resp, _ = get_watchlist()
        if ok_wl:
            for row in wl_resp.get("data", []) or []:
                sym = str(row.get("symbol", "")).upper()
                exch = str(row.get("exchange", "NSE")).upper()
                if sym and (sym, exch) not in seen:
                    seen.add((sym, exch))
                    items.append(
                        {
                            "symbol": sym,
                            "exchange": exch,
                            "label": f"{sym} ({exch})",
                            "source": "watchlist",
                        }
                    )

        return jsonify({"status": "success", "data": items}), 200
    except Exception as exc:
        logger.exception(f"Error listing homework symbols: {exc}")
        return jsonify({"status": "error", "message": str(exc)}), 500


@homework_bp.route("/api/candles", methods=["GET"])
@check_session_validity
def api_get_or_download_candles():
    """
    Fetch 1-minute candles for (symbol, exchange, date or start_date..end_date)
    from Historify DuckDB.

    If candles for the requested period are missing in Historify (or force_refresh=1)
    and auto_download=1, downloads them from the connected broker via Historify
    (updating Historify's DuckDB store at the same time) and returns them grouped by date.
    """
    try:
        from datetime import datetime as _dt

        from services.historify_service import download_data, get_chart_data

        raw_symbol = (request.args.get("symbol") or "").strip()
        raw_exchange = (request.args.get("exchange") or "").strip()
        req_interval = (request.args.get("interval") or "1m").strip()
        is_seconds_interval = bool(re.match(r"^\d+s$", req_interval))
        single_date = (request.args.get("date") or "").strip()
        start_date = (request.args.get("start_date") or single_date).strip()
        end_date = (request.args.get("end_date") or start_date).strip()
        auto_download = request.args.get("auto_download", "1").lower() in ("1", "true", "yes")
        force_refresh = request.args.get("force_refresh", "0").lower() in ("1", "true", "yes")
        if is_seconds_interval:
            # Seconds bars come from local DuckDB (recorded live), never broker REST download
            auto_download = False

        if not raw_symbol or not start_date:
            return (
                jsonify({"status": "error", "message": "symbol and date/start_date are required"}),
                400,
            )

        try:
            start_dt = _dt.strptime(start_date, "%Y-%m-%d").date()
            end_dt = _dt.strptime(end_date, "%Y-%m-%d").date()
        except ValueError:
            return (
                jsonify({"status": "error", "message": "Dates must be in YYYY-MM-DD format"}),
                400,
            )

        if start_dt > end_dt:
            return (
                jsonify({"status": "error", "message": "start_date must be on or before end_date"}),
                400,
            )

        broker_sym, resolved_exch = _resolve_symbol_exchange(raw_symbol, raw_exchange)

        # 1. Check Historify DuckDB first (unless caller explicitly requests a fresh broker pull)
        ok = True
        chart_resp: dict[str, Any] = {}
        status_code = 200
        raw_rows: list[dict[str, Any]] = []
        source = "historify"
        download_note = None

        if not force_refresh or is_seconds_interval:
            ok, chart_resp, status_code = get_chart_data(
                symbol=broker_sym,
                exchange=resolved_exch,
                interval=req_interval if is_seconds_interval else "1m",
                start_date=start_date,
                end_date=end_date,
            )
            raw_rows = chart_resp.get("data", []) if ok else []
            if not raw_rows and not is_seconds_interval:
                # Fallback: if only 1s bars exist in DuckDB (e.g. live-recorded options),
                # aggregate 1s -> 60s so Homework can open the symbol without 1m download.
                ok_sec, sec_resp, _ = get_chart_data(
                    symbol=broker_sym,
                    exchange=resolved_exch,
                    interval="60s",
                    start_date=start_date,
                    end_date=end_date,
                )
                if ok_sec and sec_resp.get("data"):
                    raw_rows = sec_resp.get("data", [])
                    source = "historify"

        # 2. If missing in Historify (or force_refresh) and auto_download enabled, trigger Historify download
        if (force_refresh or not raw_rows) and auto_download:
            user = session.get("user")
            api_key = get_api_key_for_tradingview(user)
            if not api_key:
                return (
                    jsonify(
                        {
                            "status": "error",
                            "message": "No OpenAlgo API key found. Generate an API key in Profile/API Key to auto-download candles.",
                        }
                    ),
                    400,
                )

            dl_ok, dl_resp, dl_status = download_data(
                symbol=broker_sym,
                exchange=resolved_exch,
                interval="1m",
                start_date=start_date,
                end_date=end_date,
                api_key=api_key,
            )
            if not dl_ok:
                return (
                    jsonify(
                        {
                            "status": "error",
                            "message": dl_resp.get("message")
                            or f"Auto-download failed for {broker_sym}:{resolved_exch} ({start_date} to {end_date})",
                        }
                    ),
                    dl_status if dl_status >= 400 else 502,
                )

            source = "auto_downloaded"
            download_note = dl_resp.get("message")
            ok, chart_resp, status_code = get_chart_data(
                symbol=broker_sym,
                exchange=resolved_exch,
                interval="1m",
                start_date=start_date,
                end_date=end_date,
            )
            raw_rows = chart_resp.get("data", []) if ok else []

        # 3. Convert to Homework compact tuples grouped by IST trading date:
        #    days[YYYY-MM-DD] = [["HH:MM" or "HH:MM:SS", o, h, l, c, v], ...]
        by_date: dict[str, dict[str, list[Any]]] = {}
        for row in raw_rows:
            row_date, hhmm = _epoch_to_ist_date_and_hhmm(
                row.get("timestamp"), include_seconds=is_seconds_interval
            )
            if not (start_date <= row_date <= end_date):
                continue
            o = float(row.get("open") or 0)
            h = float(row.get("high") or 0)
            l = float(row.get("low") or 0)
            c = float(row.get("close") or 0)
            v = float(row.get("volume") or 0)
            day_map = by_date.setdefault(row_date, {})
            day_map[hhmm] = [hhmm, o, h, l, c, v]

        sorted_dates = sorted(by_date.keys())
        candles_by_date: dict[str, list[list[Any]]] = {
            d: [by_date[d][k] for k in sorted(by_date[d].keys())] for d in sorted_dates
        }
        flat_candles = [bar for d in sorted_dates for bar in candles_by_date[d]]

        return (
            jsonify(
                {
                    "status": "success",
                    "source": source,
                    "message": download_note,
                    "symbol": raw_symbol,
                    "resolved_symbol": broker_sym,
                    "exchange": resolved_exch,
                    "date": end_date,
                    "start_date": start_date,
                    "end_date": end_date,
                    "dates": sorted_dates,
                    "days": candles_by_date,
                    "candles": flat_candles,
                    "count": len(flat_candles),
                }
            ),
            200 if ok or flat_candles else status_code,
        )
    except Exception as exc:
        logger.exception(f"Error fetching homework candles: {exc}")
        return jsonify({"status": "error", "message": str(exc)}), 500


# =============================================================================
# OpenAlgo Today's Orderbook + Tradebook Sync
# =============================================================================


@homework_bp.route("/api/trades/today", methods=["GET"])
@check_session_validity
def api_sync_today_trades():
    """
    Fetch today's orders & trades from the connected broker (or Sandbox in Analyze mode),
    combine orderbook + tradebook execution prices, and format into Homework order tuples
    grouped by underlying symbol.
    """
    try:
        login_username = session.get("user")
        broker = session.get("broker")
        analyze_mode = bool(get_analyze_mode())

        if analyze_mode:
            api_key = get_api_key_for_tradingview(login_username)
            if not api_key:
                return (
                    jsonify(
                        {
                            "status": "error",
                            "message": "API key required to fetch sandbox trades in Analyze mode.",
                        }
                    ),
                    400,
                )
            ob_ok, ob_resp, ob_status = get_orderbook(api_key=api_key)
            tb_ok, tb_resp, _ = get_tradebook(api_key=api_key)
        else:
            auth_token = get_auth_token(login_username)
            if not auth_token or not broker:
                return (
                    jsonify(
                        {
                            "status": "error",
                            "message": "Broker session not active. Please sign in to your broker first.",
                        }
                    ),
                    401,
                )
            ob_ok, ob_resp, ob_status = get_orderbook(auth_token=auth_token, broker=broker)
            tb_ok, tb_resp, _ = get_tradebook(auth_token=auth_token, broker=broker)

        if not ob_ok:
            return (
                jsonify(
                    {
                        "status": "error",
                        "message": ob_resp.get("message", "Failed to fetch orderbook from broker"),
                    }
                ),
                ob_status if ob_status >= 400 else 502,
            )

        raw_orders = (ob_resp.get("data") or {}).get("orders") or []
        raw_trades = (tb_resp.get("data") or []) if tb_ok else []

        # Map orderid -> weighted average execution price from tradebook (crucial for MARKET orders)
        exec_price_by_orderid: dict[str, float] = {}
        trade_qty_acc: dict[str, tuple[float, float]] = {}
        for tr in raw_trades:
            oid = str(tr.get("orderid") or "").strip()
            if not oid:
                continue
            qty = float(tr.get("quantity") or 0)
            avg_p = float(tr.get("average_price") or tr.get("price") or 0)
            if avg_p > 0:
                prev_q, prev_v = trade_qty_acc.get(oid, (0.0, 0.0))
                q_use = qty if qty > 0 else 1.0
                trade_qty_acc[oid] = (prev_q + q_use, prev_v + q_use * avg_p)

        for oid, (tq, tv) in trade_qty_acc.items():
            if tq > 0:
                exec_price_by_orderid[oid] = round(tv / tq, 2)

        # Normalize & sort orders chronologically
        parsed_entries: list[dict[str, Any]] = []
        for idx, o in enumerate(raw_orders):
            raw_sym = str(o.get("symbol") or "").strip().upper()
            raw_exch = str(o.get("exchange") or "NSE").strip().upper()
            if not raw_sym:
                continue

            date_iso, t24, t12 = _parse_order_timestamp(o.get("timestamp"))
            action = str(o.get("action") or "BUY").strip().upper()
            pricetype = _normalize_order_type(str(o.get("pricetype") or "MARKET"))
            qty = int(float(o.get("quantity") or 0))
            oid = str(o.get("orderid") or f"ord_{idx + 1}")
            raw_status = str(o.get("order_status") or "complete").strip().upper()

            is_exec = raw_status in ("COMPLETE", "COMPLETED", "EXECUTED", "FILLED", "TRADED")
            status_norm = "EXECUTED" if is_exec else raw_status

            price = float(o.get("price") or 0)
            if oid in exec_price_by_orderid:
                price = exec_price_by_orderid[oid]
            elif price <= 0 and float(o.get("trigger_price") or 0) > 0:
                price = float(o.get("trigger_price") or 0)

            underlying, chart_exch = _extract_underlying(raw_sym, raw_exch)
            parsed_entries.append(
                {
                    "raw_symbol": raw_sym,
                    "raw_exchange": raw_exch,
                    "underlying": underlying,
                    "chart_exchange": chart_exch,
                    "dateISO": date_iso,
                    "time24": t24,
                    "time12": t12,
                    "action": action,
                    "orderType": pricetype,
                    "qty": qty,
                    "price": round(price, 2),
                    "status": status_norm,
                    "is_exec": is_exec,
                    "orderid": oid,
                    "seq": idx,
                }
            )

        parsed_entries.sort(key=lambda item: (item["dateISO"], item["time24"], item["seq"]))

        # Group by (underlying, chart_exchange, dateISO) and infer LE/LX/SE/SX
        groups_map: dict[tuple[str, str, str], dict[str, Any]] = {}
        contract_net_pos: dict[str, int] = {}

        for item in parsed_entries:
            gkey = (item["underlying"], item["chart_exchange"], item["dateISO"])
            if gkey not in groups_map:
                lot_sz = _DEFAULT_LOT_SIZES.get(item["underlying"], 1)
                if item["raw_exchange"] in ("NFO", "BFO"):
                    try:
                        from database.token_db_enhanced import get_symbol_info

                        info = get_symbol_info(item["raw_symbol"], item["raw_exchange"])
                        if info and info.get("lotsize"):
                            lot_sz = int(info["lotsize"])
                    except Exception:
                        pass
                groups_map[gkey] = {
                    "symbol": item["underlying"],
                    "exchange": item["chart_exchange"],
                    "dateISO": item["dateISO"],
                    "lotSize": lot_sz,
                    "orders": [],
                    "execCount": 0,
                    "cancCount": 0,
                }

            grp = groups_map[gkey]
            lot_sz = max(1, grp["lotSize"])
            contract_label = _format_contract_label(item["raw_symbol"], item["underlying"])
            is_pe = item["raw_symbol"].endswith("PE")
            is_ce = item["raw_symbol"].endswith("CE")

            net_q = contract_net_pos.get(item["raw_symbol"], 0)
            action = item["action"]
            qty = item["qty"]

            if is_pe:
                # Option buyer: BUY PE = bearish on chart (SE), SELL PE = exit (SX)
                if action == "BUY":
                    trade_type = "LX" if net_q < 0 else "SE"
                    if item["is_exec"]:
                        contract_net_pos[item["raw_symbol"]] = net_q + qty
                else:
                    trade_type = "SX" if net_q > 0 else "LE"
                    if item["is_exec"]:
                        contract_net_pos[item["raw_symbol"]] = net_q - qty
            elif is_ce:
                # Option buyer: BUY CE = bullish (LE), SELL CE = exit (LX)
                if action == "BUY":
                    trade_type = "SX" if net_q < 0 else "LE"
                    if item["is_exec"]:
                        contract_net_pos[item["raw_symbol"]] = net_q + qty
                else:
                    trade_type = "LX" if net_q > 0 else "SE"
                    if item["is_exec"]:
                        contract_net_pos[item["raw_symbol"]] = net_q - qty
            else:
                # Equities / Futures
                if action == "BUY":
                    trade_type = "SX" if net_q < 0 else "LE"
                    if item["is_exec"]:
                        contract_net_pos[item["raw_symbol"]] = net_q + qty
                else:
                    trade_type = "LX" if net_q > 0 else "SE"
                    if item["is_exec"]:
                        contract_net_pos[item["raw_symbol"]] = net_q - qty

            lots = round(qty / lot_sz, 2) if lot_sz > 1 else qty
            if isinstance(lots, float) and lots.is_integer():
                lots = int(lots)

            ord_no = len(grp["orders"]) + 1
            grp["orders"].append(
                [
                    ord_no,
                    item["time24"],
                    item["time12"],
                    action,
                    item["orderType"],
                    contract_label,
                    qty,
                    lots,
                    item["price"],
                    trade_type,
                    item["status"],
                ]
            )
            if item["is_exec"]:
                grp["execCount"] += 1
            else:
                grp["cancCount"] += 1

        today_iso = datetime.now(IST_TZ).strftime("%Y-%m-%d")
        groups = list(groups_map.values())
        return (
            jsonify(
                {
                    "status": "success",
                    "dateISO": today_iso,
                    "mode": "analyze" if analyze_mode else "live",
                    "totalOrders": len(parsed_entries),
                    "groups": groups,
                }
            ),
            200,
        )
    except Exception as exc:
        logger.exception(f"Error syncing today's trades for homework: {exc}")
        return jsonify({"status": "error", "message": str(exc)}), 500
