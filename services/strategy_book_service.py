"""Strategy Book aggregation, deployment routing config, and per-strategy actions.

Brings together hosted Python strategies, configured deployment rules, and
strategy-attributed positions, orders, and trades across both Live and Sandbox
modes so a trader running 8-10 concurrent strategies can inspect, promote
(Sandbox <-> Live), cancel orders, and close positions per strategy.
"""

import re
from pathlib import Path
from typing import Any

from database.settings_db import get_analyze_mode
from database.strategy_book_db import (
    VALID_DEPLOYMENT_MODES,
    StrategyBookUnavailable,
    delete_strategy_deployment,
    get_order_tags_for_user,
    get_strategy_legs,
    list_strategy_deployment_details,
    normalize_book_mode,
    reset_strategy,
    set_strategy_deployment_mode,
)
from services.strategy_pnl_service import pnl_from_book
from utils.logging import get_logger

logger = get_logger(__name__)

UNTAGGED_STRATEGY = "Untagged"
_OPEN_ORDER_STATUSES = frozenset({"open", "trigger pending", "trigger_pending", "pending"})
_VALID_VIEW_MODES = frozenset({"all", "live", "sandbox", "current"})
_SCRIPT_SCAN_LIMIT_BYTES = 262_144

_RE_ENV_STRATEGY_NAME = re.compile(
    r"""STRATEGY_NAME\s*=\s*os\.(?:getenv|environ\.get)\(\s*["']STRATEGY_NAME["']"""
)
_RE_ENV_OTHER_DEFAULT = re.compile(
    r"""STRATEGY_NAME\s*=\s*os\.(?:getenv|environ\.get)\(\s*["'][^"']+["']\s*,\s*["']([^"']+)["']"""
)
_RE_LITERAL_STRATEGY_NAME = re.compile(r"""^\s*STRATEGY_NAME\s*=\s*["']([^"']+)["']""", re.M)
_RE_PARAM_STRATEGY_NAME = re.compile(
    r"""strategy_name\s*(?::\s*str)?\s*=\s*["']([A-Za-z0-9_.\- ]{2,80})["']"""
)
_RE_CALL_STRATEGY_KW = re.compile(r"""\bstrategy\s*=\s*["']([A-Za-z0-9_.\- ]{2,80})["']""")


def _to_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _is_open_status(status: Any) -> bool:
    normalized = str(status or "").strip().lower().replace("_", " ")
    return normalized in _OPEN_ORDER_STATUSES


def _display_mode(book_mode: str) -> str:
    return "sandbox" if normalize_book_mode(book_mode) == "analyze" else "live"


def _format_broker_name(broker: str | None) -> str:
    if not broker:
        return "Live Broker"
    clean = broker.strip()
    if not clean:
        return "Live Broker"
    return clean.replace("_", " ").title()


def detect_script_order_tag(file_path: str | None, fallback_name: str) -> str:
    """Detect the ``strategy`` string a hosted Python script passes to OpenAlgo APIs."""
    if not file_path:
        return fallback_name
    path = Path(file_path)
    if not path.is_file():
        return fallback_name
    try:
        with path.open("r", encoding="utf-8", errors="ignore") as handle:
            source = handle.read(_SCRIPT_SCAN_LIMIT_BYTES)
    except OSError:
        return fallback_name

    # If the script reads OpenAlgo's injected STRATEGY_NAME env var, Python Strategy Host
    # sets STRATEGY_NAME = config["name"], so the display name is the active order tag.
    if _RE_ENV_STRATEGY_NAME.search(source):
        return fallback_name

    for pattern in (
        _RE_ENV_OTHER_DEFAULT,
        _RE_LITERAL_STRATEGY_NAME,
        _RE_PARAM_STRATEGY_NAME,
        _RE_CALL_STRATEGY_KW,
    ):
        match = pattern.search(source)
        if match:
            candidate = match.group(1).strip()
            if candidate:
                return candidate

    return fallback_name


def _load_hosted_python_strategies(user_id: str) -> list[dict[str, Any]]:
    """Return hosted Python Strategy Host configs owned by this user."""
    try:
        from blueprints.python_strategy import (
            snapshot_running_strategies,
            snapshot_strategy_configs,
        )
    except ImportError:
        logger.debug("Strategy Book: Python Strategy Host module not available")
        return []

    try:
        configs = snapshot_strategy_configs()
        running_ids = {sid for sid, _name in snapshot_running_strategies()}
    except Exception:
        logger.exception("Strategy Book: could not snapshot hosted Python strategies")
        return []

    hosted: list[dict[str, Any]] = []
    for sid, cfg in configs:
        if not isinstance(cfg, dict):
            continue
        owner = str(cfg.get("user_id") or "")
        if user_id and owner and owner != user_id:
            continue
        display_name = str(cfg.get("name") or sid).strip()
        is_running = sid in running_ids or bool(cfg.get("is_running"))
        is_scheduled = bool(cfg.get("is_scheduled"))
        runtime_status = "running" if is_running else ("scheduled" if is_scheduled else "stopped")
        detected_tag = detect_script_order_tag(cfg.get("file_path"), display_name)
        hosted.append(
            {
                "python_id": sid,
                "display_name": display_name,
                "file_name": cfg.get("file_name") or "",
                "exchange": cfg.get("exchange") or "NSE",
                "created_at": cfg.get("created_at"),
                "runtime_status": runtime_status,
                "is_running": is_running,
                "is_scheduled": is_scheduled,
                "schedule": {
                    "start": cfg.get("schedule_start") or "",
                    "stop": cfg.get("schedule_stop") or "",
                    "days": cfg.get("schedule_days") or [],
                },
                "detected_order_tag": detected_tag,
            }
        )
    return hosted


def _fetch_live_books(
    auth_token: str | None, broker: str | None
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    """Fetch Live broker orderbook, tradebook, and positionbook."""
    warnings: list[str] = []
    if not auth_token or not broker:
        return [], [], [], ["Broker session is not connected; Live book data is unavailable."]

    from services.orderbook_service import get_orderbook_with_auth
    from services.positionbook_service import get_positionbook_with_auth
    from services.tradebook_service import get_tradebook_with_auth

    orders: list[dict[str, Any]] = []
    trades: list[dict[str, Any]] = []
    positions: list[dict[str, Any]] = []

    try:
        ok, resp, _ = get_orderbook_with_auth(auth_token=auth_token, broker=broker)
        if ok and isinstance(resp.get("data"), dict):
            raw_orders = resp["data"].get("orders")
            if isinstance(raw_orders, list):
                orders = raw_orders
        else:
            msg = (
                resp.get("message", "Could not load Live orders")
                if isinstance(resp, dict)
                else "Could not load Live orders"
            )
            warnings.append(f"Live orders unavailable: {msg}")
    except Exception:
        logger.exception("Strategy Book: failed to fetch Live orderbook")
        warnings.append("Live orders could not be loaded; refresh to try again.")

    try:
        ok, resp, _ = get_tradebook_with_auth(auth_token=auth_token, broker=broker)
        if ok and isinstance(resp.get("data"), list):
            trades = resp["data"]
        elif not ok:
            msg = (
                resp.get("message", "Could not load Live trades")
                if isinstance(resp, dict)
                else "Could not load Live trades"
            )
            warnings.append(f"Live trades unavailable: {msg}")
    except Exception:
        logger.exception("Strategy Book: failed to fetch Live tradebook")
        warnings.append("Live trades could not be loaded; refresh to try again.")

    try:
        ok, resp, _ = get_positionbook_with_auth(auth_token=auth_token, broker=broker)
        if ok and isinstance(resp.get("data"), list):
            positions = resp["data"]
        elif not ok:
            msg = (
                resp.get("message", "Could not load Live positions")
                if isinstance(resp, dict)
                else "Could not load Live positions"
            )
            warnings.append(f"Live positions unavailable: {msg}")
    except Exception:
        logger.exception("Strategy Book: failed to fetch Live positionbook")
        warnings.append("Live positions could not be loaded; refresh to try again.")

    return orders, trades, positions, warnings


def _fetch_sandbox_books(
    api_key: str | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    """Fetch Sandbox orderbook, tradebook, and positionbook regardless of global switch."""
    warnings: list[str] = []
    if not api_key:
        return (
            [],
            [],
            [],
            [
                "No API key found for this account; create an API key in API Key settings to view Sandbox books."
            ],
        )

    from services.sandbox_service import (
        sandbox_get_orderbook,
        sandbox_get_positions,
        sandbox_get_tradebook,
    )

    req = {"apikey": api_key}
    orders: list[dict[str, Any]] = []
    trades: list[dict[str, Any]] = []
    positions: list[dict[str, Any]] = []

    try:
        ok, resp, _ = sandbox_get_orderbook(api_key, req)
        if ok and isinstance(resp.get("data"), dict):
            raw_orders = resp["data"].get("orders")
            if isinstance(raw_orders, list):
                orders = raw_orders
    except Exception:
        logger.exception("Strategy Book: failed to fetch Sandbox orderbook")
        warnings.append("Sandbox orders could not be loaded; refresh to try again.")

    try:
        ok, resp, _ = sandbox_get_tradebook(api_key, req)
        if ok and isinstance(resp.get("data"), list):
            trades = resp["data"]
    except Exception:
        logger.exception("Strategy Book: failed to fetch Sandbox tradebook")
        warnings.append("Sandbox trades could not be loaded; refresh to try again.")

    try:
        ok, resp, _ = sandbox_get_positions(api_key, req)
        if ok and isinstance(resp.get("data"), list):
            positions = resp["data"]
    except Exception:
        logger.exception("Strategy Book: failed to fetch Sandbox positionbook")
        warnings.append("Sandbox positions could not be loaded; refresh to try again.")

    return orders, trades, positions, warnings


def _derive_legs_from_trades(
    trades: list[dict[str, Any]],
    existing_keys: set[tuple[str, str, str, str]],
    book_mode: str,
) -> list[dict[str, Any]]:
    """Reconstruct weighted-average per-strategy legs for Sandbox trades not yet in StrategyPosition."""
    state: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    for trade in reversed(trades):
        strategy = (str(trade.get("strategy") or "").strip()) or UNTAGGED_STRATEGY
        symbol = str(trade.get("symbol") or "").strip()
        exchange = str(trade.get("exchange") or "").strip()
        product = str(trade.get("product") or "").strip()
        if not symbol:
            continue
        key = (strategy, symbol, exchange, product)
        if key in existing_keys:
            continue

        qty_delta = abs(_to_float(trade.get("quantity")))
        price = _to_float(trade.get("average_price") or trade.get("price"))
        action = str(trade.get("action") or "").upper()
        if qty_delta <= 0 or action not in ("BUY", "SELL"):
            continue
        signed = qty_delta if action == "BUY" else -qty_delta

        leg = state.setdefault(
            key,
            {
                "strategy": strategy,
                "mode": book_mode,
                "symbol": symbol,
                "exchange": exchange,
                "product": product,
                "quantity": 0.0,
                "average_price": 0.0,
                "realized_pnl": 0.0,
                "today_realized_pnl": 0.0,
                "updated_at": trade.get("timestamp"),
            },
        )
        cur_qty = leg["quantity"]
        cur_avg = leg["average_price"]
        if cur_qty == 0 or (cur_qty > 0) == (signed > 0):
            total = abs(cur_qty) + abs(signed)
            leg["average_price"] = ((cur_avg * abs(cur_qty)) + (price * abs(signed))) / total
            leg["quantity"] = cur_qty + signed
        else:
            closing = min(abs(signed), abs(cur_qty))
            direction = 1.0 if cur_qty > 0 else -1.0
            realized = closing * (price - cur_avg) * direction
            leg["realized_pnl"] += realized
            leg["today_realized_pnl"] += realized
            remaining = abs(signed) - closing
            leg["quantity"] = cur_qty + signed
            if abs(leg["quantity"]) < 1e-9:
                leg["quantity"] = 0.0
                leg["average_price"] = 0.0
            elif remaining > 0:
                leg["average_price"] = price
        leg["updated_at"] = trade.get("timestamp")

    return list(state.values())


def _build_order_strategy_map(user_id: str, book_mode: str) -> dict[str, str]:
    tags = get_order_tags_for_user(user_id=user_id, mode=book_mode)
    if user_id:
        tags.extend(get_order_tags_for_user(user_id="", mode=book_mode))
    return {
        str(t["orderid"]): t["strategy"] for t in tags if t.get("orderid") and t.get("strategy")
    }


def _tag_rows(
    rows: list[dict[str, Any]],
    order_strategy_map: dict[str, str],
    ui_mode: str,
    alias_to_canonical: dict[str, str],
) -> list[dict[str, Any]]:
    tagged: list[dict[str, Any]] = []
    for row in rows:
        orderid = str(row.get("orderid") or "")
        explicit = str(row.get("strategy") or "").strip()
        raw_strategy = explicit or order_strategy_map.get(orderid) or UNTAGGED_STRATEGY
        canonical = alias_to_canonical.get(raw_strategy, raw_strategy)
        item = dict(row)
        item["strategy"] = canonical
        item["raw_strategy"] = raw_strategy
        item["mode"] = ui_mode
        tagged.append(item)
    return tagged


def _load_persisted_legs(user_id: str, book_mode: str) -> list[dict[str, Any]]:
    try:
        legs = get_strategy_legs(user_id=user_id, mode=book_mode)
        if not user_id:
            return legs
        seen = {(leg["strategy"], leg["symbol"], leg["exchange"], leg["product"]) for leg in legs}
        for leg in get_strategy_legs(user_id="", mode=book_mode):
            key = (leg["strategy"], leg["symbol"], leg["exchange"], leg["product"])
            if key not in seen:
                legs.append(leg)
        return legs
    except StrategyBookUnavailable:
        return []


def _append_untagged_positions(
    tagged_positions: list[dict[str, Any]],
    raw_positions: list[dict[str, Any]],
    ui_mode: str,
) -> None:
    covered = {(p["symbol"], p["exchange"], p["product"]) for p in tagged_positions}
    for pos in raw_positions:
        symbol = str(pos.get("symbol") or "")
        exchange = str(pos.get("exchange") or "")
        product = str(pos.get("product") or "")
        if not symbol or (symbol, exchange, product) in covered:
            continue
        qty = _to_float(pos.get("quantity"))
        avg = _to_float(pos.get("average_price"))
        ltp_val = pos.get("ltp") if pos.get("ltp") is not None else pos.get("last_price")
        ltp = _to_float(ltp_val) if ltp_val is not None else None
        raw_pnl = _to_float(pos.get("pnl"))
        unrealized = qty * (ltp - avg) if (abs(qty) > 1e-9 and ltp is not None) else 0.0
        realized = raw_pnl - unrealized if abs(qty) > 1e-9 else raw_pnl
        value = round(abs(qty) * (ltp if ltp is not None else avg), 2) if abs(qty) > 1e-9 else 0.0
        tagged_positions.append(
            {
                "strategy": UNTAGGED_STRATEGY,
                "raw_strategy": UNTAGGED_STRATEGY,
                "mode": ui_mode,
                "symbol": symbol,
                "exchange": exchange,
                "product": product,
                "quantity": round(qty, 4),
                "average_price": round(avg, 4),
                "ltp": ltp,
                "value": value,
                "realized_pnl": round(realized, 2),
                "today_realized_pnl": round(realized, 2),
                "unrealized_pnl": round(unrealized, 2),
                "total_pnl": round(realized + unrealized, 2),
                "today_total_pnl": round(realized + unrealized, 2),
            }
        )


def _build_mode_section(
    *,
    user_id: str,
    book_mode: str,
    raw_orders: list[dict[str, Any]],
    raw_trades: list[dict[str, Any]],
    raw_positions: list[dict[str, Any]],
    alias_to_canonical: dict[str, str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Attach strategy tags and compute per-strategy positions for one execution mode."""
    ui_mode = _display_mode(book_mode)
    order_strategy_map = _build_order_strategy_map(user_id, book_mode)

    tagged_orders = _tag_rows(raw_orders, order_strategy_map, ui_mode, alias_to_canonical)
    tagged_trades = _tag_rows(raw_trades, order_strategy_map, ui_mode, alias_to_canonical)

    persisted_legs = _load_persisted_legs(user_id, book_mode)
    if book_mode == "analyze":
        existing_keys = {
            (leg["strategy"], leg["symbol"], leg["exchange"], leg["product"])
            for leg in persisted_legs
        }
        persisted_legs.extend(_derive_legs_from_trades(tagged_trades, existing_keys, book_mode))

    grouped_pnl = pnl_from_book(persisted_legs, raw_positions)
    tagged_positions: list[dict[str, Any]] = []
    for raw_strat_name, info in grouped_pnl.items():
        canonical = alias_to_canonical.get(raw_strat_name, raw_strat_name)
        for leg in info.get("legs", []):
            qty = _to_float(leg.get("quantity"))
            avg = _to_float(leg.get("average_price"))
            ltp = leg.get("ltp")
            realized = _to_float(leg.get("realized"))
            unrealized = _to_float(leg.get("unrealized"))
            today_realized = _to_float(leg.get("today_realized"))
            mark_price = _to_float(ltp) if ltp is not None else avg
            value = round(abs(qty) * mark_price, 2) if abs(qty) > 1e-9 else 0.0
            tagged_positions.append(
                {
                    "strategy": canonical,
                    "raw_strategy": raw_strat_name,
                    "mode": ui_mode,
                    "symbol": leg.get("symbol", ""),
                    "exchange": leg.get("exchange", ""),
                    "product": leg.get("product", ""),
                    "quantity": qty,
                    "average_price": avg,
                    "ltp": ltp,
                    "value": value,
                    "realized_pnl": round(realized, 2),
                    "today_realized_pnl": round(today_realized, 2),
                    "unrealized_pnl": round(unrealized, 2),
                    "total_pnl": round(realized + unrealized, 2),
                    "today_total_pnl": round(today_realized + unrealized, 2),
                }
            )

    _append_untagged_positions(tagged_positions, raw_positions, ui_mode)
    return tagged_positions, tagged_orders, tagged_trades


def _build_strategy_catalog(
    hosted_python: list[dict[str, Any]],
    deployment_details: dict[str, dict[str, Any]],
) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    """Build hosted Python strategy metadata lookup and order_tag -> display_name aliases."""
    python_by_name: dict[str, dict[str, Any]] = {}
    alias_to_canonical: dict[str, str] = {}

    for item in hosted_python:
        name = item["display_name"]
        python_by_name[name] = item
        saved_meta = deployment_details.get(name, {})
        effective_tag = saved_meta.get("order_tag") or item["detected_order_tag"]
        item["order_tag"] = effective_tag
        if effective_tag and effective_tag != name:
            alias_to_canonical[effective_tag] = name
        if item["detected_order_tag"] and item["detected_order_tag"] != name:
            alias_to_canonical.setdefault(item["detected_order_tag"], name)
        alias_to_canonical[item["python_id"]] = name

    for strat_name, meta in deployment_details.items():
        tag = meta.get("order_tag")
        if tag and tag != strat_name:
            alias_to_canonical.setdefault(tag, strat_name)

    return python_by_name, alias_to_canonical


def _aggregate_strategy_summaries(
    *,
    strategy_names: set[str],
    catalog: dict[str, Any],
    books: dict[str, list[dict[str, Any]]],
    global_mode: str,
    broker_name: str,
) -> list[dict[str, Any]]:
    deployment_details: dict[str, dict[str, Any]] = catalog["deployments"]
    python_by_name: dict[str, dict[str, Any]] = catalog["python"]
    positions = books["positions"]
    orders = books["orders"]
    trades = books["trades"]
    per_strategy: dict[str, dict[str, Any]] = {}
    for name in sorted(
        strategy_names,
        key=lambda s: (s == UNTAGGED_STRATEGY, s not in python_by_name, s.lower()),
    ):
        dep = deployment_details.get(name, {})
        py = python_by_name.get(name)
        dep_mode = dep.get("mode", "default")
        effective_mode = global_mode if dep_mode == "default" else dep_mode
        order_tag = dep.get("order_tag") or (py["order_tag"] if py else name)
        capital = dep.get("capital")
        multiplier = dep.get("multiplier", 1)

        per_strategy[name] = {
            "strategy": name,
            "order_tag": order_tag,
            "source": "untagged" if name == UNTAGGED_STRATEGY else ("python" if py else "custom"),
            "python_id": py["python_id"] if py else None,
            "file_name": py["file_name"] if py else None,
            "exchange": py["exchange"] if py else None,
            "deployed_on": (py["created_at"] if py else dep.get("updated_at")),
            "runtime_status": py["runtime_status"] if py else None,
            "schedule": py["schedule"] if py else None,
            "capital": capital,
            "multiplier": multiplier,
            "broker_label": broker_name if effective_mode == "live" else "OpenAlgo Sandbox",
            "deployment_mode": dep_mode,
            "effective_mode": effective_mode,
            "open_positions": 0,
            "total_positions": 0,
            "open_orders": 0,
            "total_orders": 0,
            "total_trades": 0,
            "total_value": 0.0,
            "realized_pnl": 0.0,
            "today_realized_pnl": 0.0,
            "unrealized_pnl": 0.0,
            "total_pnl": 0.0,
            "today_total_pnl": 0.0,
            "roi_percent": None,
            "modes_present": set(),
            "live_open_positions": 0,
            "sandbox_open_positions": 0,
            "live_open_orders": 0,
            "sandbox_open_orders": 0,
        }

    for pos in positions:
        entry = per_strategy[pos["strategy"]]
        entry["total_positions"] += 1
        entry["modes_present"].add(pos["mode"])
        entry["total_value"] += _to_float(pos.get("value"))
        if abs(_to_float(pos["quantity"])) > 1e-9:
            entry["open_positions"] += 1
            key = "live_open_positions" if pos["mode"] == "live" else "sandbox_open_positions"
            entry[key] += 1
        for field in (
            "realized_pnl",
            "today_realized_pnl",
            "unrealized_pnl",
            "total_pnl",
            "today_total_pnl",
        ):
            entry[field] += _to_float(pos[field])

    for order in orders:
        entry = per_strategy[order["strategy"]]
        entry["total_orders"] += 1
        entry["modes_present"].add(order["mode"])
        if _is_open_status(order.get("order_status")):
            entry["open_orders"] += 1
            key = "live_open_orders" if order["mode"] == "live" else "sandbox_open_orders"
            entry[key] += 1

    for trade in trades:
        entry = per_strategy[trade["strategy"]]
        entry["total_trades"] += 1
        entry["modes_present"].add(trade["mode"])

    result: list[dict[str, Any]] = []
    for entry in per_strategy.values():
        entry["modes_present"] = sorted(entry["modes_present"])
        entry["total_value"] = round(entry["total_value"], 2)
        for field in (
            "realized_pnl",
            "today_realized_pnl",
            "unrealized_pnl",
            "total_pnl",
            "today_total_pnl",
        ):
            entry[field] = round(entry[field], 2)
        cap = entry.get("capital")
        if isinstance(cap, (int, float)) and cap > 0:
            entry["roi_percent"] = round((entry["total_pnl"] / cap) * 100.0, 2)
        result.append(entry)
    return result


def get_strategy_book_snapshot(
    *,
    user_id: str,
    auth_token: str | None,
    broker: str | None,
    api_key: str | None,
    view_mode: str = "all",
    strategy_filter: str | None = None,
) -> dict[str, Any]:
    """Build the unified Strategy Book response for the React dashboard."""
    if view_mode not in _VALID_VIEW_MODES:
        return {
            "status": "error",
            "message": f"Invalid view mode {view_mode!r}. Use one of: all, live, sandbox, current.",
        }

    global_mode = "sandbox" if get_analyze_mode() else "live"
    effective_view = global_mode if view_mode == "current" else view_mode
    broker_name = _format_broker_name(broker)

    deployment_details = list_strategy_deployment_details(user_id=user_id)
    hosted_python = _load_hosted_python_strategies(user_id)
    python_by_name, alias_to_canonical = _build_strategy_catalog(hosted_python, deployment_details)

    all_positions: list[dict[str, Any]] = []
    all_orders: list[dict[str, Any]] = []
    all_trades: list[dict[str, Any]] = []
    warnings: list[str] = []

    if effective_view in ("all", "live"):
        lo, lt, lp, lw = _fetch_live_books(auth_token, broker)
        warnings.extend(lw)
        pos, ords, trds = _build_mode_section(
            user_id=user_id,
            book_mode="live",
            raw_orders=lo,
            raw_trades=lt,
            raw_positions=lp,
            alias_to_canonical=alias_to_canonical,
        )
        all_positions.extend(pos)
        all_orders.extend(ords)
        all_trades.extend(trds)

    if effective_view in ("all", "sandbox"):
        so, st, sp, sw = _fetch_sandbox_books(api_key)
        warnings.extend(sw)
        pos, ords, trds = _build_mode_section(
            user_id=user_id,
            book_mode="analyze",
            raw_orders=so,
            raw_trades=st,
            raw_positions=sp,
            alias_to_canonical=alias_to_canonical,
        )
        all_positions.extend(pos)
        all_orders.extend(ords)
        all_trades.extend(trds)

    strategy_names: set[str] = set(deployment_details.keys()) | set(python_by_name.keys())
    strategy_names.update(p["strategy"] for p in all_positions)
    strategy_names.update(o["strategy"] for o in all_orders)
    strategy_names.update(t["strategy"] for t in all_trades)

    clean_filter = (strategy_filter or "").strip()
    if clean_filter:
        all_positions = [p for p in all_positions if p["strategy"] == clean_filter]
        all_orders = [o for o in all_orders if o["strategy"] == clean_filter]
        all_trades = [t for t in all_trades if t["strategy"] == clean_filter]
        strategy_names = {s for s in strategy_names if s == clean_filter}

    strategies_list = _aggregate_strategy_summaries(
        strategy_names=strategy_names,
        catalog={"deployments": deployment_details, "python": python_by_name},
        books={"positions": all_positions, "orders": all_orders, "trades": all_trades},
        global_mode=global_mode,
        broker_name=broker_name,
    )

    summary = {
        "total_strategies": len(strategies_list),
        "live_deployed_count": sum(
            1
            for s in strategies_list
            if s["effective_mode"] == "live" and s["strategy"] != UNTAGGED_STRATEGY
        ),
        "sandbox_deployed_count": sum(
            1
            for s in strategies_list
            if s["effective_mode"] == "sandbox" and s["strategy"] != UNTAGGED_STRATEGY
        ),
        "open_positions": sum(s["open_positions"] for s in strategies_list),
        "open_orders": sum(s["open_orders"] for s in strategies_list),
        "total_orders": len(all_orders),
        "total_trades": len(all_trades),
        "realized_pnl": round(sum(s["realized_pnl"] for s in strategies_list), 2),
        "unrealized_pnl": round(sum(s["unrealized_pnl"] for s in strategies_list), 2),
        "total_pnl": round(sum(s["total_pnl"] for s in strategies_list), 2),
    }

    return {
        "status": "success",
        "broker": broker_name,
        "global_mode": global_mode,
        "view_mode": effective_view,
        "strategies": strategies_list,
        "positions": all_positions,
        "orders": all_orders,
        "trades": all_trades,
        "summary": summary,
        "warnings": warnings,
    }


def _resolve_python_order_tag(user_id: str, strategy_name: str) -> str | None:
    for item in _load_hosted_python_strategies(user_id):
        if item["display_name"] == strategy_name or item["python_id"] == strategy_name:
            tag = item["detected_order_tag"]
            return tag if tag != strategy_name else None
    return None


def update_strategy_deployment(
    user_id: str,
    strategy: str,
    mode: str,
    *,
    metadata: dict[str, Any] | None = None,
) -> tuple[bool, dict[str, Any], int]:
    """Save a strategy's Live / Sandbox / Default routing rule and optional metadata."""
    meta = metadata or {}
    capital: float | None = meta.get("capital")
    multiplier: int | None = meta.get("multiplier")
    order_tag: str | None = meta.get("order_tag")
    update_metadata: bool = bool(meta.get("update_metadata", False))
    clean_strategy = strategy.strip()
    if not clean_strategy:
        return (
            False,
            {
                "status": "error",
                "message": "Enter a strategy name before saving its deployment mode.",
            },
            400,
        )
    if clean_strategy == UNTAGGED_STRATEGY:
        return (
            False,
            {
                "status": "error",
                "message": "Untagged orders do not have a strategy name and always follow the global mode switch.",
            },
            400,
        )
    if mode not in VALID_DEPLOYMENT_MODES:
        return (
            False,
            {
                "status": "error",
                "message": "Choose Live, Sandbox, or Default (Global) for the strategy deployment mode.",
            },
            400,
        )
    if capital is not None and capital < 0:
        return (
            False,
            {"status": "error", "message": "Capital must be zero or a positive amount."},
            400,
        )
    if multiplier is not None and multiplier < 1:
        return (
            False,
            {"status": "error", "message": "Multiplier must be at least 1."},
            400,
        )

    effective_tag = order_tag
    if effective_tag is None and not update_metadata:
        effective_tag = _resolve_python_order_tag(user_id, clean_strategy)

    try:
        saved = set_strategy_deployment_mode(
            user_id=user_id,
            strategy=clean_strategy,
            mode=mode,
            capital=capital,
            multiplier=multiplier,
            order_tag=effective_tag,
            update_metadata=update_metadata,
        )
    except StrategyBookUnavailable as exc:
        return False, {"status": "error", "message": str(exc)}, 503

    global_mode = "sandbox" if get_analyze_mode() else "live"
    effective_mode = global_mode if saved == "default" else saved
    return (
        True,
        {
            "status": "success",
            "strategy": clean_strategy,
            "deployment_mode": saved,
            "effective_mode": effective_mode,
            "message": f"Strategy {clean_strategy} is now set to {saved} mode.",
        },
        200,
    )


def remove_strategy(
    *,
    user_id: str,
    auth_token: str | None,
    broker: str | None,
    api_key: str | None,
    strategy: str,
) -> tuple[bool, dict[str, Any], int]:
    """Remove a strategy's deployment override and flat book history.

    Refuses removal while the strategy still holds open positions or open
    orders so active exposure cannot lose its attribution.
    """
    clean_strategy = strategy.strip()
    if not clean_strategy or clean_strategy == UNTAGGED_STRATEGY:
        return (
            False,
            {"status": "error", "message": "Select a named strategy to remove."},
            400,
        )

    snapshot = get_strategy_book_snapshot(
        user_id=user_id,
        auth_token=auth_token,
        broker=broker,
        api_key=api_key,
        view_mode="all",
        strategy_filter=clean_strategy,
    )
    if snapshot.get("status") != "success":
        return False, snapshot, 500

    matching = next(
        (s for s in snapshot.get("strategies", []) if s.get("strategy") == clean_strategy),
        None,
    )
    if matching and (matching.get("open_positions", 0) > 0 or matching.get("open_orders", 0) > 0):
        return (
            False,
            {
                "status": "error",
                "message": (
                    f"Cannot remove {clean_strategy} while it has open positions or open orders. "
                    "Close positions and cancel open orders first."
                ),
            },
            409,
        )

    order_tag = matching.get("order_tag") if matching else None
    try:
        delete_strategy_deployment(user_id=user_id, strategy=clean_strategy)
        reset_strategy(user_id=user_id, strategy=clean_strategy)
        if order_tag and order_tag != clean_strategy:
            reset_strategy(user_id=user_id, strategy=order_tag)
    except StrategyBookUnavailable as exc:
        return False, {"status": "error", "message": str(exc)}, 503

    return (
        True,
        {
            "status": "success",
            "strategy": clean_strategy,
            "message": f"Removed strategy {clean_strategy} from Strategy Book.",
        },
        200,
    )


def close_strategy_positions(
    *,
    user_id: str,
    auth_token: str | None,
    broker: str | None,
    api_key: str | None,
    strategy: str,
    target_mode: str,
) -> tuple[bool, dict[str, Any], int]:
    """Square off every open leg belonging to one strategy in the specified mode."""
    clean_strategy = strategy.strip()
    if not clean_strategy or clean_strategy == UNTAGGED_STRATEGY:
        return (
            False,
            {"status": "error", "message": "Select a named strategy to close its positions."},
            400,
        )
    if target_mode not in ("live", "sandbox"):
        return (
            False,
            {"status": "error", "message": "Target mode must be either live or sandbox."},
            400,
        )

    book_mode = normalize_book_mode(target_mode)
    if book_mode == "live" and (not auth_token or not broker):
        return (
            False,
            {
                "status": "error",
                "message": "Broker session is not connected. Sign in to your broker before closing Live positions.",
            },
            400,
        )
    if book_mode == "analyze" and not api_key:
        return (
            False,
            {
                "status": "error",
                "message": "No API key is configured for Sandbox execution. Generate an API key first.",
            },
            400,
        )

    snapshot = get_strategy_book_snapshot(
        user_id=user_id,
        auth_token=auth_token,
        broker=broker,
        api_key=api_key,
        view_mode=target_mode,
        strategy_filter=clean_strategy,
    )
    if snapshot.get("status") != "success":
        return False, snapshot, 500

    open_legs = [
        p
        for p in snapshot.get("positions", [])
        if p.get("mode") == target_mode and abs(_to_float(p.get("quantity"))) > 1e-9
    ]
    if not open_legs:
        return (
            True,
            {
                "status": "success",
                "strategy": clean_strategy,
                "mode": target_mode,
                "closed": 0,
                "failed": 0,
                "results": [],
                "message": f"No open {target_mode} positions found for {clean_strategy}.",
            },
            200,
        )

    from services.place_order_service import place_order_with_auth

    results: list[dict[str, Any]] = []
    closed_count = 0
    failed_count = 0

    for leg in open_legs:
        qty = _to_float(leg["quantity"])
        abs_qty = int(round(abs(qty)))
        if abs_qty <= 0:
            continue
        action = "SELL" if qty > 0 else "BUY"
        order_tag = leg.get("raw_strategy") or clean_strategy
        order_data: dict[str, Any] = {
            "strategy": order_tag,
            "symbol": leg["symbol"],
            "exchange": leg["exchange"],
            "action": action,
            "quantity": str(abs_qty),
            "pricetype": "MARKET",
            "product": leg["product"],
            "price": "0",
            "trigger_price": "0",
            "disclosed_quantity": "0",
        }
        original_data = dict(order_data)
        if api_key:
            original_data["apikey"] = api_key
            order_data["apikey"] = api_key

        ok, resp, _ = place_order_with_auth(
            order_data=order_data,
            auth_token=auth_token or "",
            broker=broker or "",
            original_data=original_data,
            force_live=(book_mode == "live"),
            force_analyze=(book_mode == "analyze"),
        )
        if ok:
            closed_count += 1
        else:
            failed_count += 1
        results.append(
            {
                "symbol": leg["symbol"],
                "exchange": leg["exchange"],
                "product": leg["product"],
                "action": action,
                "quantity": abs_qty,
                "status": "success" if ok else "error",
                "orderid": resp.get("orderid") if isinstance(resp, dict) else None,
                "message": resp.get("message") if isinstance(resp, dict) else "",
            }
        )

    status_code = 200 if failed_count == 0 else 207
    return (
        failed_count == 0,
        {
            "status": "success" if failed_count == 0 else "partial",
            "strategy": clean_strategy,
            "mode": target_mode,
            "closed": closed_count,
            "failed": failed_count,
            "results": results,
            "message": (
                f"Submitted {closed_count} closing order(s) for {clean_strategy} ({target_mode})."
                if failed_count == 0
                else f"Submitted {closed_count} closing order(s); {failed_count} failed for {clean_strategy}."
            ),
        },
        status_code,
    )


def cancel_strategy_orders(
    *,
    user_id: str,
    auth_token: str | None,
    broker: str | None,
    api_key: str | None,
    strategy: str,
    target_mode: str,
) -> tuple[bool, dict[str, Any], int]:
    """Cancel every open or trigger-pending order belonging to one strategy in the specified mode."""
    clean_strategy = strategy.strip()
    if not clean_strategy or clean_strategy == UNTAGGED_STRATEGY:
        return (
            False,
            {"status": "error", "message": "Select a named strategy to cancel its orders."},
            400,
        )
    if target_mode not in ("live", "sandbox"):
        return (
            False,
            {"status": "error", "message": "Target mode must be either live or sandbox."},
            400,
        )

    book_mode = normalize_book_mode(target_mode)
    if book_mode == "live" and (not auth_token or not broker):
        return (
            False,
            {
                "status": "error",
                "message": "Broker session is not connected. Sign in to your broker before cancelling Live orders.",
            },
            400,
        )
    if book_mode == "analyze" and not api_key:
        return (
            False,
            {
                "status": "error",
                "message": "No API key is configured for Sandbox execution. Generate an API key first.",
            },
            400,
        )

    snapshot = get_strategy_book_snapshot(
        user_id=user_id,
        auth_token=auth_token,
        broker=broker,
        api_key=api_key,
        view_mode=target_mode,
        strategy_filter=clean_strategy,
    )
    if snapshot.get("status") != "success":
        return False, snapshot, 500

    open_orders = [
        o
        for o in snapshot.get("orders", [])
        if o.get("mode") == target_mode
        and _is_open_status(o.get("order_status"))
        and o.get("orderid")
    ]
    if not open_orders:
        return (
            True,
            {
                "status": "success",
                "strategy": clean_strategy,
                "mode": target_mode,
                "cancelled": 0,
                "failed": 0,
                "results": [],
                "message": f"No open {target_mode} orders found for {clean_strategy}.",
            },
            200,
        )

    from services.cancel_order_service import cancel_order_with_auth

    results: list[dict[str, Any]] = []
    cancelled_count = 0
    failed_count = 0

    for order in open_orders:
        orderid = str(order["orderid"])
        original_data: dict[str, Any] = {
            "orderid": orderid,
            "strategy": order.get("raw_strategy") or clean_strategy,
        }
        if api_key:
            original_data["apikey"] = api_key

        ok, resp, _ = cancel_order_with_auth(
            orderid=orderid,
            auth_token=auth_token or "",
            broker=broker or "",
            original_data=original_data,
            force_live=(book_mode == "live"),
            force_analyze=(book_mode == "analyze"),
        )
        if ok:
            cancelled_count += 1
        else:
            failed_count += 1
        results.append(
            {
                "orderid": orderid,
                "symbol": order.get("symbol", ""),
                "status": "success" if ok else "error",
                "message": resp.get("message") if isinstance(resp, dict) else "",
            }
        )

    status_code = 200 if failed_count == 0 else 207
    return (
        failed_count == 0,
        {
            "status": "success" if failed_count == 0 else "partial",
            "strategy": clean_strategy,
            "mode": target_mode,
            "cancelled": cancelled_count,
            "failed": failed_count,
            "results": results,
            "message": (
                f"Cancelled {cancelled_count} open order(s) for {clean_strategy} ({target_mode})."
                if failed_count == 0
                else f"Cancelled {cancelled_count} order(s); {failed_count} failed for {clean_strategy}."
            ),
        },
        status_code,
    )
