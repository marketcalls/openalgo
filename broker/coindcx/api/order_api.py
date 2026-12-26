from datetime import datetime
from decimal import Decimal

import pytz

from broker.coindcx.api.client import CoinDCXError, error_message, private_request
from broker.coindcx.mapping.numbers import to_number, to_plain_string
from broker.coindcx.mapping.transform_data import (
    FUTURES_MARGIN_CURRENCY,
    OrderRefused,
    build_futures_order,
    build_spot_order,
    is_spot_order_id,
    map_product_type,
    resolve_instrument,
)
from database.token_db import get_symbol_info
from utils.broker_backpressure import BrokerBusyError
from utils.logging import get_logger
from utils.position_read import (
    PositionReadError,
    read_position_book,
    refuse_smart_order_on_read_failure,
)
from utils.smart_order_guard import PositionBookCache, SymbolLocks
from utils.thread_safe_cache import LockedTTLCache

logger = get_logger(__name__)

IST = pytz.timezone("Asia/Kolkata")
PAGE_SIZE = 100
MAX_PAGES = 20

FUTURES_OPEN_STATUSES = ("open", "partially_filled", "untriggered")
FUTURES_ALL_STATUSES = (
    "open,filled,partially_filled,partially_cancelled,cancelled,rejected,untriggered"
)
SPOT_CASH = ("INR", "USDT")  # cash legs, never reported as spot holdings

# Spot has no call that lists every open order: active_orders needs a market.
# Markets this process has traded are remembered so the order book and cancel
# all can look at them.
_touched_spot_markets = LockedTTLCache(maxsize=256, ttl=7 * 24 * 3600)


class _Resp:
    """Minimal response shim: callers read .status / .status_code."""

    def __init__(self, code):
        self.status_code = code
        self.status = code


def _ok(data) -> bool:
    """CoinDCX acknowledges cancel/edit-style calls with {message, status, code}."""
    if not isinstance(data, dict):
        return False
    if data.get("code") not in (None, 200, "200"):
        return False
    if str(data.get("status", "")).lower() in ("error", "failed", "failure"):
        return False
    return True


def _failure(status, data, text):
    return CoinDCXError(error_message(data, status, text), status)


# ---------------------------------------------------------------------------
# Raw reads
# ---------------------------------------------------------------------------


def _paged(endpoint, auth, body, clock="private"):
    """Read every page of a futures list endpoint, or raise CoinDCXError."""
    out = []
    for page in range(1, MAX_PAGES + 1):
        payload = dict(body)
        payload["page"] = str(page)
        payload["size"] = str(PAGE_SIZE)
        status, data, text = private_request("POST", endpoint, auth, payload, clock)
        if status != 200 or not isinstance(data, list):
            raise _failure(status, data, text)
        out.extend(d for d in data if isinstance(d, dict))
        if len(data) < PAGE_SIZE:
            return out
    raise CoinDCXError(f"CoinDCX {endpoint} returned more than {MAX_PAGES} pages")


def _futures_orders(auth, statuses=FUTURES_ALL_STATUSES):
    """Futures orders on both sides (CoinDCX requires `side`)."""
    orders = []
    for side in ("buy", "sell"):
        orders.extend(
            _paged(
                "/exchange/v1/derivatives/futures/orders",
                auth,
                {
                    "status": statuses,
                    "side": side,
                    "margin_currency_short_name": [FUTURES_MARGIN_CURRENCY],
                },
            )
        )
    for o in orders:
        o["_kind"] = "futures"
    return orders


def _spot_balances(auth):
    status, data, text = private_request("POST", "/exchange/v1/users/balances", auth)
    if status != 200 or not isinstance(data, list):
        raise _failure(status, data, text)
    return [b for b in data if isinstance(b, dict)]


def _spot_markets_to_check(auth, balances=None, trades=None):
    """Spot markets that may hold open orders.

    Union of: markets this process traded, markets whose coin has a locked
    balance (a resting sell locks the coin), and markets from today's trades.
    """
    markets = set(_touched_spot_markets.keys())
    if balances is None:
        balances = _spot_balances(auth)
    locked_coins = {
        str(b.get("currency", "")).upper()
        for b in balances
        if (to_number(b.get("locked_balance")) or 0) > 0
    }
    from database.symbol import SymToken, db_session

    if locked_coins:
        with db_session() as session:
            rows = (
                session.query(SymToken.brsymbol)
                .filter(
                    SymToken.exchange == "CRYPTO",
                    SymToken.instrumenttype == "SPOT",
                    SymToken.name.in_(sorted(locked_coins)),
                )
                .all()
            )
            markets.update(r[0] for r in rows)
    if trades is None:
        trades = _spot_trades_today(auth)
    for t in trades:
        if t.get("symbol"):
            markets.add(t["symbol"])
    return sorted(markets)


def _start_of_ist_day_ms():
    now = datetime.now(IST)
    return int(now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp() * 1000)


def _spot_trades_today(auth):
    status, data, text = private_request(
        "POST",
        "/exchange/v1/orders/trade_history",
        auth,
        {"limit": 500, "sort": "asc", "from_timestamp": _start_of_ist_day_ms()},
    )
    if status != 200 or not isinstance(data, list):
        raise _failure(status, data, text)
    return [t for t in data if isinstance(t, dict)]


def _spot_open_orders(auth, markets):
    out = []
    for market in markets:
        status, data, text = private_request(
            "POST",
            "/exchange/v1/orders/active_orders",
            auth,
            {"market": market},
            clock="active_orders",
        )
        if status != 200 or not isinstance(data, dict):
            raise _failure(status, data, text)
        for o in data.get("orders") or []:
            if isinstance(o, dict):
                o["_kind"] = "spot"
                out.append(o)
    return out


def _spot_orders_by_ids(auth, ids):
    out = []
    ids = [int(i) for i in ids]
    for i in range(0, len(ids), 50):
        status, data, text = private_request(
            "POST", "/exchange/v1/orders/status_multiple", auth, {"ids": ids[i : i + 50]}
        )
        if status != 200:
            raise _failure(status, data, text)
        rows = data.get("orders") if isinstance(data, dict) else data
        for o in rows or []:
            if isinstance(o, dict):
                o["_kind"] = "spot"
                out.append(o)
    return out


# ---------------------------------------------------------------------------
# Order book / trade book
# ---------------------------------------------------------------------------


def _created_ms(order):
    raw = order.get("created_at")
    if isinstance(raw, (int, float)):
        return int(raw)
    if isinstance(raw, str):
        try:
            return int(datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp() * 1000)
        except ValueError:
            return None
    return None


def get_order_book(auth):
    """Today's futures orders plus spot orders (open, and filled today)."""
    try:
        start = _start_of_ist_day_ms()
        orders = [o for o in _futures_orders(auth) if (_created_ms(o) or 0) >= start]

        balances = _spot_balances(auth)
        trades = _spot_trades_today(auth)
        markets = _spot_markets_to_check(auth, balances, trades)
        spot = _spot_open_orders(auth, markets)
        seen = {str(o.get("id")) for o in spot}
        today_ids = {
            str(t["order_id"])
            for t in trades
            if t.get("order_id") is not None and str(t["order_id"]).isdigit()
        } - seen
        if today_ids:
            spot.extend(_spot_orders_by_ids(auth, sorted(today_ids)))
        return orders + spot
    except BrokerBusyError:
        raise
    except Exception as e:
        logger.exception("CoinDCX get_order_book failed")
        return {"status": "error", "message": str(e)}


def get_trade_book(auth):
    """Today's fills: futures trades per traded pair, spot trade history."""
    try:
        trades = []
        today = datetime.now(IST).strftime("%Y-%m-%d")
        pairs = sorted(
            {
                o["pair"]
                for o in _futures_orders(auth, "filled,partially_filled,partially_cancelled")
                if o.get("pair") and (_created_ms(o) or 0) >= _start_of_ist_day_ms()
            }
        )
        for pair in pairs:
            for t in _paged(
                "/exchange/v1/derivatives/futures/trades",
                auth,
                {
                    "pair": pair,
                    "from_date": today,
                    "to_date": today,
                    "margin_currency_short_name": [FUTURES_MARGIN_CURRENCY],
                },
            ):
                t["_kind"] = "futures"
                trades.append(t)
        for t in _spot_trades_today(auth):
            t["_kind"] = "spot"
            trades.append(t)
        return trades
    except BrokerBusyError:
        raise
    except Exception as e:
        logger.exception("CoinDCX get_trade_book failed")
        return {"status": "error", "message": str(e)}


# ---------------------------------------------------------------------------
# Positions / holdings
# ---------------------------------------------------------------------------


def _futures_positions(auth):
    return _paged(
        "/exchange/v1/derivatives/futures/positions",
        auth,
        {"margin_currency_short_name": [FUTURES_MARGIN_CURRENCY]},
    )


def _spot_market_for_coin(coin):
    """The OpenAlgo spot symbol to carry a coin's holding: INR market first."""
    for quote in ("INR", "USDT"):
        info = get_symbol_info(f"{coin}{quote}", "CRYPTO")
        if info and info.instrumenttype == "SPOT":
            return info
    return None


def get_positions(auth, strict=False):
    """Open futures positions plus spot holdings read from balances.

    A half that cannot be read is an error, never a flat book: the position book
    gets {"status": "error"}; the smart order path (strict=True) raises
    PositionReadError.
    """
    positions = []
    try:
        for p in _futures_positions(auth):
            if (
                (to_number(p.get("active_pos")) or 0) != 0
                or (to_number(p.get("inactive_pos_buy")) or 0)
                or (to_number(p.get("inactive_pos_sell")) or 0)
            ):
                p["_kind"] = "futures"
                positions.append(p)
        for b in _spot_balances(auth):
            coin = str(b.get("currency", "")).upper()
            if not coin or coin in SPOT_CASH:
                continue
            total = (to_number(b.get("balance")) or 0) + (to_number(b.get("locked_balance")) or 0)
            if total <= 0:
                continue
            info = _spot_market_for_coin(coin)
            if info is None:
                continue
            positions.append(
                {"_kind": "spot", "market": info.brsymbol, "size": total, "currency": coin}
            )
    except BrokerBusyError:
        raise
    except Exception as e:
        if strict:
            raise PositionReadError("coindcx", str(e)) from e
        logger.exception("CoinDCX get_positions failed")
        return {"status": "error", "message": str(e)}
    return positions if strict else attach_prices(positions)


def attach_prices(positions):
    """Set `_ltp` on each position from the live snapshots.

    A price that cannot be read leaves `_ltp` unset: the position still shows,
    without a last price, and the failure is logged. Used by the position book
    and funds, never by the smart-order read.
    """
    from broker.coindcx.api.data import _snapshot

    try:
        futures = _snapshot("futures") if any(p.get("_kind") != "spot" for p in positions) else {}
        spot = _snapshot("spot") if any(p.get("_kind") == "spot" for p in positions) else {}
    except BrokerBusyError:
        raise
    except Exception as e:
        logger.warning(f"CoinDCX last prices unavailable: {e}")
        return positions
    for p in positions:
        if p.get("_kind") == "spot":
            p["_ltp"] = to_number((spot.get(p.get("market")) or {}).get("last_price"))
        else:
            p["_ltp"] = to_number((futures.get(p.get("pair")) or {}).get("ls"))
    return positions


def get_holdings(auth):
    """CoinDCX has no equity holdings book; spot balances appear in positions."""
    return []


# ---------------------------------------------------------------------------
# Smart-order guard plumbing
# ---------------------------------------------------------------------------

_symbol_locks = SymbolLocks(name="coindcx smart orders")
_position_cache = PositionBookCache()


def _position_book_ok(positions_data):
    return isinstance(positions_data, list)


def _get_cached_positions(auth):
    return _position_cache.get(
        auth,
        lambda: read_position_book(
            "coindcx", lambda: get_positions(auth, strict=True), _position_book_ok
        ),
    )


def _invalidate_position_cache(auth):
    _position_cache.invalidate(auth)


def get_open_position(tradingsymbol, exchange, product, auth):
    """Net quantity (str) for a symbol: positive long, negative short, "0" flat."""
    info = resolve_instrument(tradingsymbol, exchange)
    positions = _get_cached_positions(auth)
    if not isinstance(positions, list):
        raise PositionReadError("coindcx", "positions came back in an unexpected shape")
    for pos in positions:
        if not isinstance(pos, dict):
            continue
        if (
            info.instrumenttype == "SPOT"
            and pos.get("_kind") == "spot"
            and pos.get("market") == info.brsymbol
        ):
            return to_plain_string(pos.get("size") or 0)
        if (
            info.instrumenttype == "PERPFUT"
            and pos.get("_kind") == "futures"
            and pos.get("pair") == info.brsymbol
        ):
            return to_plain_string(to_number(pos.get("active_pos")) or 0)
    return "0"


# ---------------------------------------------------------------------------
# Order placement
# ---------------------------------------------------------------------------


def _leverage_for(data):
    """Order payload, then the leverage config, then COINDCX_DEFAULT_LEVERAGE."""
    import os

    leverage = str(data.get("leverage", "")).strip()
    if not leverage:
        try:
            from database.leverage_db import get_leverage

            configured = get_leverage()
            if configured and int(configured) > 0:
                leverage = str(int(configured))
        except Exception as e:
            logger.warning(f"Could not read leverage config: {e}")
    if not leverage:
        leverage = os.getenv("COINDCX_DEFAULT_LEVERAGE", "").strip()
    return leverage if leverage and leverage != "0" else ""


def _set_leverage(pair, leverage, auth):
    """Set a position's leverage before the order, as the docs advise.

    A failure is logged and the order still goes out with `leverage` in its
    payload: CoinDCX rejects an order whose leverage does not match the
    position, so a mismatch fails loudly at the broker instead of trading at
    a leverage nobody chose.
    """
    status, data, text = private_request(
        "POST",
        "/exchange/v1/derivatives/futures/positions/update_leverage",
        auth,
        {
            "leverage": str(int(float(leverage))),
            "pair": pair,
            "margin_currency_short_name": FUTURES_MARGIN_CURRENCY,
        },
    )
    if status != 200 or not _ok(data):
        logger.warning(
            f"CoinDCX leverage update for {pair} not applied: {error_message(data, status, text)}"
        )


def place_order_api(data, auth):
    """Place a spot or perpetual futures order. Returns (response, response_data, orderid)."""
    try:
        info = resolve_instrument(data["symbol"], data["exchange"])
        if info.instrumenttype == "SPOT":
            payload = build_spot_order(data, info)
            status, body, text = private_request(
                "POST",
                "/exchange/v1/orders/create",
                auth,
                payload,
                clock="order",
                is_order_write=True,
            )
            orders = body.get("orders") if isinstance(body, dict) else None
            first = (
                orders[0]
                if isinstance(orders, list) and orders and isinstance(orders[0], dict)
                else None
            )
            if status == 200 and first and first.get("id"):
                _touched_spot_markets[info.brsymbol] = True
                orderid = str(first["id"])
                return _Resp(200), {"status": "success", "orderid": orderid}, orderid
            return (
                _Resp(status if status != 200 else 400),
                {
                    "status": "error",
                    "message": error_message(body, status, text),
                },
                None,
            )

        leverage = _leverage_for(data)
        if leverage:
            _set_leverage(info.brsymbol, leverage, auth)
        order = build_futures_order(data, info, leverage)
        status, body, text = private_request(
            "POST",
            "/exchange/v1/derivatives/futures/orders/create",
            auth,
            {"order": order},
            clock="order",
            is_order_write=True,
        )
        rows = (
            body
            if isinstance(body, list)
            else (body.get("orders") if isinstance(body, dict) else None)
        )
        first = rows[0] if isinstance(rows, list) and rows and isinstance(rows[0], dict) else None
        if status == 200 and first and first.get("id"):
            orderid = str(first["id"])
            return _Resp(200), {"status": "success", "orderid": orderid}, orderid
        return (
            _Resp(status if status != 200 else 400),
            {
                "status": "error",
                "message": error_message(body, status, text),
            },
            None,
        )

    except BrokerBusyError:
        raise
    except OrderRefused as e:
        return _Resp(400), {"status": "error", "message": str(e)}, None
    except Exception as e:
        logger.exception("CoinDCX place_order failed")
        return _Resp(500), {"status": "error", "message": str(e)}, None


@refuse_smart_order_on_read_failure
def place_smartorder_api(data, auth):
    """Move the position to `position_size`. 0 means flatten."""
    res = None
    symbol = data.get("symbol")
    exchange = data.get("exchange")
    product = data.get("product")

    try:
        resolve_instrument(symbol, exchange)
    except OrderRefused as e:
        return res, {"status": "error", "message": str(e)}, None

    with _symbol_locks.hold(symbol, exchange, product) as acquired:
        if not acquired:
            return SymbolLocks.busy(symbol)

        # Subtract in decimal so an exact lot increment stays on the broker's grid.
        position_size = Decimal(str(data.get("position_size", "0")))
        current_position = Decimal(
            get_open_position(symbol, exchange, map_product_type(product), auth)
        )

        if position_size == 0 and current_position == 0 and float(data["quantity"]) != 0:
            result = place_order_api(data, auth)
            _invalidate_position_cache(auth)
            return result

        if position_size == current_position:
            msg = (
                "No OpenPosition Found. Not placing Exit order."
                if float(data["quantity"]) == 0
                else "No action needed. Position size matches current position"
            )
            return res, {"status": "success", "message": msg}, None

        if position_size == 0:
            action, quantity = ("SELL" if current_position > 0 else "BUY"), abs(current_position)
        elif current_position == 0:
            action, quantity = ("BUY" if position_size > 0 else "SELL"), abs(position_size)
        elif position_size > current_position:
            action, quantity = "BUY", position_size - current_position
        else:
            action, quantity = "SELL", current_position - position_size

        order_data = data.copy()
        order_data["action"] = action
        order_data["quantity"] = to_plain_string(quantity)
        res, response, order_id = place_order_api(order_data, auth)
        _invalidate_position_cache(auth)
        if order_id:
            # A target or flatten request can differ from the actual order sent.
            response = {
                **response,
                "placed_action": action,
                "placed_quantity": order_data["quantity"],
            }
        return res, response, order_id


# ---------------------------------------------------------------------------
# Cancel
# ---------------------------------------------------------------------------


def cancel_order(orderid, auth):
    """Cancel one order. Numeric ids are spot, UUIDs are futures."""
    orderid = str(orderid).strip()
    try:
        if is_spot_order_id(orderid):
            endpoint = "/exchange/v1/orders/cancel"
            body = {"id": int(orderid)}
        else:
            endpoint = "/exchange/v1/derivatives/futures/orders/cancel"
            body = {"id": orderid}
        status, data, text = private_request(
            "POST", endpoint, auth, body, clock="order", is_order_write=True
        )
        if status == 200 and _ok(data):
            return {"status": "success", "orderid": orderid}, 200
        return {"status": "error", "message": error_message(data, status, text)}, 400
    except BrokerBusyError:
        raise
    except Exception as e:
        logger.exception("CoinDCX cancel_order failed")
        return {"status": "error", "message": str(e)}, 500


def cancel_all_orders_api(data, auth):
    """Cancel every open order. Returns (canceled_ids, failed_ids).

    A read that fails, or a market or product that cannot be cancelled, lists
    its orders as failed; success is reported only when every order went.
    """
    canceled, failed = [], []

    # Futures: read the open orders, then one bulk cancel.
    try:
        open_futures = _futures_orders(auth, ",".join(FUTURES_OPEN_STATUSES))
    except BrokerBusyError:
        raise
    except Exception as e:
        logger.error(f"CoinDCX cancel all: futures read failed: {e}")
        return canceled, ["futures orders (read failed)"]
    if open_futures:
        ids = [str(o["id"]) for o in open_futures if o.get("id")]
        status, resp, text = private_request(
            "POST",
            "/exchange/v1/derivatives/futures/positions/cancel_all_open_orders",
            auth,
            {"margin_currency_short_name": [FUTURES_MARGIN_CURRENCY]},
            clock="order",
            is_order_write=True,
        )
        (canceled if status == 200 and _ok(resp) else failed).extend(ids)

    # Spot: per market, list then cancel_all for that market.
    try:
        markets = _spot_markets_to_check(auth)
        open_spot = _spot_open_orders(auth, markets)
    except BrokerBusyError:
        raise
    except Exception as e:
        logger.error(f"CoinDCX cancel all: spot read failed: {e}")
        failed.append("spot orders (read failed)")
        return canceled, failed
    by_market = {}
    for o in open_spot:
        by_market.setdefault(o.get("market"), []).append(str(o["id"]))
    for market, ids in by_market.items():
        status, resp, text = private_request(
            "POST",
            "/exchange/v1/orders/cancel_all",
            auth,
            {"market": market},
            clock="cancel_all",
            is_order_write=True,
        )
        (canceled if status == 200 and _ok(resp) else failed).extend(ids)
    return canceled, failed


# ---------------------------------------------------------------------------
# Modify
# ---------------------------------------------------------------------------


def modify_order(data, auth):
    """Modify a resting order.

    Spot (POST /orders/edit) changes the price only. Futures
    (POST .../orders/edit, USDT margined) changes price and quantity of a
    limit order. A change CoinDCX cannot make is refused, not ignored.
    """
    orderid = str(data["orderid"]).strip()
    pricetype = str(data.get("pricetype", "")).upper()
    try:
        if pricetype not in ("LIMIT",):
            return {
                "status": "error",
                "message": "CoinDCX can modify the price of LIMIT orders only",
            }, 400
        price = to_number(data.get("price"))
        if price is None or price <= 0:
            return {"status": "error", "message": "price must be a positive number"}, 400

        if is_spot_order_id(orderid):
            status, cur, text = private_request(
                "POST", "/exchange/v1/orders/status", auth, {"id": orderid}, clock="order"
            )
            if status != 200 or not isinstance(cur, dict):
                return {"status": "error", "message": error_message(cur, status, text)}, 400
            requested = to_number(data.get("quantity"))
            current = to_number(cur.get("total_quantity"))
            if requested is not None and current is not None and abs(requested - current) > 1e-12:
                return {
                    "status": "error",
                    "message": "CoinDCX spot orders can change price only, not quantity",
                }, 400
            endpoint = "/exchange/v1/orders/edit"
            body = {"id": orderid, "price_per_unit": to_plain_string(price)}
        else:
            quantity = to_number(data.get("quantity"))
            if quantity is None or quantity <= 0:
                return {"status": "error", "message": "quantity must be a positive number"}, 400
            endpoint = "/exchange/v1/derivatives/futures/orders/edit"
            body = {
                "id": orderid,
                "total_quantity": to_plain_string(quantity),
                "price": to_plain_string(price),
            }
        status, resp, text = private_request(
            "POST", endpoint, auth, body, clock="order", is_order_write=True
        )
        if status == 200 and (isinstance(resp, list) or _ok(resp)):
            return {"status": "success", "orderid": orderid}, 200
        return {"status": "error", "message": error_message(resp, status, text)}, 400
    except BrokerBusyError:
        raise
    except Exception as e:
        logger.exception("CoinDCX modify_order failed")
        return {"status": "error", "message": str(e)}, 500


# ---------------------------------------------------------------------------
# Close all positions
# ---------------------------------------------------------------------------


def close_all_positions(current_api_key, auth):
    """Exit every open futures position with CoinDCX's Exit Position call.

    Spot holdings are not positions and are left alone: squaring off would
    sell coins the trader holds as investments. Success is reported only when
    the read and every exit went through; failures are listed.
    """
    try:
        positions = [
            p for p in _futures_positions(auth) if (to_number(p.get("active_pos")) or 0) != 0
        ]
    except BrokerBusyError:
        raise
    except Exception as e:
        logger.error(f"CoinDCX close all: positions read failed: {e}")
        return {"status": "error", "message": f"Could not read positions: {e}"}, 500

    if not positions:
        return {"message": "No Open Positions Found"}, 200

    closed, failed = [], []
    for pos in positions:
        label = pos.get("pair") or pos.get("id")
        try:
            status, resp, text = private_request(
                "POST",
                "/exchange/v1/derivatives/futures/positions/exit",
                auth,
                {"id": pos["id"]},
                clock="order",
                is_order_write=True,
            )
        except BrokerBusyError:
            left = len(positions) - len(closed) - len(failed)
            return {
                "status": "error",
                "message": f"Broker busy: {len(closed)} closed, {left} left open",
            }, 429
        if status == 200 and _ok(resp):
            closed.append(label)
        else:
            failed.append(f"{label}: {error_message(resp, status, text)}")

    if failed:
        return {
            "status": "error",
            "message": f"Closed {len(closed)}; failed: " + "; ".join(failed),
        }, 500
    return {"status": "success", "message": "All Open Positions SquaredOff"}, 200
