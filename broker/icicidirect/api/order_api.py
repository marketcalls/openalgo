"""Orders, books, positions and holdings through ICICI Direct's Breeze API.

Rules this module keeps:

- A book, position or holdings read that fails is refused, never reported as
  empty. Cancel-all and close-all act only on a book they have read.
- Breeze needs the exchange to cancel or modify an order. The exchange is
  recorded when the order is placed, and read from today's order book when it
  was placed elsewhere.
- Every call that sends an order takes an order slot from the pacer. A call
  refused for pacing sends nothing and says so.
"""

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from broker.icicidirect.api.baseurl import signed_request
from broker.icicidirect.api.data import read_quote
from broker.icicidirect.api.errors import (
    BAD_REPLY,
    ORDER_NOT_TODAY,
    ORDER_NUMBER_MISSING,
    UNREACHABLE,
    BreezeError,
)
from broker.icicidirect.api.instruments import resolve_instrument, symbol_for_row
from broker.icicidirect.mapping.instrument import Instrument
from broker.icicidirect.mapping.order_data import (
    holding_rows,
    keep_today,
    order_rows,
    position_rows,
    reply_rows,
    trade_rows,
)
from broker.icicidirect.mapping.transform_data import (
    action_text,
    build_modify_body,
    build_place_body,
    plan_order,
    sanitise_remark,
    validity_text,
    whole_quantity,
)
from utils.broker_backpressure import BrokerBusyError, busy_response
from utils.logging import get_logger
from utils.position_read import read_position_book, refuse_smart_order_on_read_failure
from utils.smart_order_guard import PositionBookCache, SymbolLocks
from utils.thread_safe_cache import LockedTTLCache

logger = get_logger(__name__)

BROKER = "icicidirect"
IST = timezone(timedelta(hours=5, minutes=30))
ORDER_PRODUCTS = ("MIS", "CNC", "NRML")
BOOK_EXCHANGES = ("NSE", "NFO")
_WHOLE_NUMBER = re.compile(r"-?[0-9]+")
_NOT_SENT_HINT = (
    " The order may already have reached ICICI Direct, so check the order book "
    "before you try again."
)

# Exchange of each order placed here, so a cancel or modify needs no book read.
# Bounded: an order older than a day is found in the order book instead.
_ORDER_EXCHANGE: LockedTTLCache = LockedTTLCache(maxsize=4096, ttl=86400.0)
_SMART_ORDER_LOCKS = SymbolLocks(name="icicidirect-smart-order")
_POSITION_BOOK = PositionBookCache()


class OrderReply:
    """The status the order service reads from a placement response."""

    def __init__(self, status_code: int) -> None:
        self.status_code = status_code
        self.status = status_code


def _window() -> tuple[str, str]:
    """Two days of IST dates, so an order from late yesterday is still in the book."""
    today = datetime.now(IST).date()
    start = today - timedelta(days=1)
    return f"{start.isoformat()}T00:00:00.000Z", f"{today.isoformat()}T23:59:59.000Z"


def _today_label() -> str:
    return datetime.now(IST).strftime("%d-%b-%Y")


def _order_book_rows(auth: str) -> list[dict[str, Any]]:
    """Today's orders on both exchanges. A failed read raises; it is never an empty book."""
    start, end = _window()
    rows: list[dict[str, Any]] = []
    for exchange in BOOK_EXCHANGES:
        reply = signed_request(
            "GET", "order", auth, {"exchange_code": exchange, "from_date": start, "to_date": end}
        )
        rows.extend(order_rows(reply.get("Success"), symbol_for_row))
    return keep_today(rows, _today_label())


def _position_rows(auth: str) -> list[dict[str, Any]]:
    reply = signed_request("GET", "portfoliopositions", auth, {})
    return position_rows(reply.get("Success"), symbol_for_row)


def _trade_rows(auth: str) -> list[dict[str, Any]]:
    start, end = _window()
    rows: list[dict[str, Any]] = []
    for exchange in BOOK_EXCHANGES:
        reply = signed_request(
            "GET",
            "trades",
            auth,
            {
                "exchange_code": exchange,
                "from_date": start,
                "to_date": end,
                "product_type": "",
                "action": "",
                "stock_code": "",
            },
        )
        rows.extend(trade_rows(reply.get("Success"), symbol_for_row))
    return keep_today(rows, _today_label())


def _holding_rows(auth: str) -> list[dict[str, Any]]:
    today = datetime.now(IST).date()
    start = today - timedelta(days=365)
    reply = signed_request(
        "GET",
        "portfolioholdings",
        auth,
        {
            "exchange_code": "NSE",
            "from_date": f"{start.isoformat()}T00:00:00.000Z",
            "to_date": f"{today.isoformat()}T23:59:59.000Z",
            "stock_code": "",
            "portfolio_type": "",
        },
    )
    return holding_rows(reply.get("Success"), symbol_for_row)


def _book(rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {"status": "success", "data": rows}


def get_order_book(auth: str) -> dict[str, Any]:
    try:
        return _book(_order_book_rows(auth))
    except BreezeError as exc:
        return {"status": "error", "message": str(exc)}


def get_trade_book(auth: str) -> dict[str, Any]:
    try:
        return _book(_trade_rows(auth))
    except BreezeError as exc:
        return {"status": "error", "message": str(exc)}


def get_positions(auth: str) -> dict[str, Any]:
    try:
        return _book(_position_rows(auth))
    except BreezeError as exc:
        return {"status": "error", "message": str(exc)}


def get_holdings(auth: str) -> dict[str, Any]:
    try:
        return _book(_holding_rows(auth))
    except BreezeError as exc:
        return {"status": "error", "message": str(exc)}


def _positions_for_smart_order(auth: str) -> dict[str, Any]:
    """The position book for a smart order: raises on a failed read, so the order is refused."""
    return _POSITION_BOOK.get(
        auth,
        lambda: read_position_book(BROKER, lambda: _book(_position_rows(auth)), _is_success),
    )


def _is_success(response: Any) -> bool:
    return isinstance(response, dict) and response.get("status") == "success"


def _quantity_text(quantity: float) -> str:
    return str(int(quantity)) if float(quantity).is_integer() else str(quantity)


def get_open_position(tradingsymbol: str, exchange: str, product: str, auth: str) -> str:
    """The signed net quantity held in one contract, as text.

    Breeze keeps one net position per contract, so the product does not split
    it: an intraday and a delivery equity order land on the same position.
    A failed read raises, so the caller never sizes an order against flat.
    """
    book = _positions_for_smart_order(auth)
    for row in book.get("data", []):
        if row.get("tradingsymbol") == tradingsymbol and row.get("exchange") == exchange:
            return _quantity_text(row["quantity"])
    return "0"


def _order_id(success: Any) -> str | None:
    rows = reply_rows(success)
    if not rows:
        return None
    value = str(rows[0].get("order_id") or "").strip()
    return value or None


def _check_product(product: str, instrument: Instrument) -> None:
    if product not in ORDER_PRODUCTS:
        raise BreezeError("The product must be MIS, CNC or NRML.")
    if instrument.is_derivative and product == "CNC":
        raise BreezeError(f"{instrument.symbol} is an F&O contract. Use NRML or MIS for it.")
    if not instrument.is_derivative and product == "NRML":
        raise BreezeError(f"{instrument.symbol} is an equity. Use CNC or MIS for it.")


def _ltp_for(instrument: Instrument, auth: str, pricetype: str) -> float | None:
    """The last price a MARKET order is protected from; other price types read none."""
    if pricetype != "MARKET":
        return None
    return read_quote(auth, instrument)["ltp"]


def _placement_message(exc: BreezeError) -> str:
    text = str(exc)
    if text in (UNREACHABLE, BAD_REPLY):
        return text + _NOT_SENT_HINT
    return text


def _place_body(data: dict[str, Any], instrument: Instrument, auth: str) -> dict[str, str]:
    action = str(data.get("action") or "")
    action_text(action)
    quantity = whole_quantity(data.get("quantity"))
    product = str(data.get("product") or "").strip().upper()
    _check_product(product, instrument)
    pricetype = str(data.get("pricetype") or "MARKET").strip().upper()
    ltp = _ltp_for(instrument, auth, pricetype)
    plan = plan_order(
        pricetype,
        action.strip().upper(),
        data.get("price"),
        data.get("trigger_price"),
        instrument,
        ltp,
    )
    validity = validity_text(data.get("validity"))
    remark = sanitise_remark(data.get("strategy"))
    return build_place_body(instrument, action, quantity, plan, validity, remark)


def place_order_api(data: dict[str, Any], auth: str) -> tuple[Any, dict[str, Any], str | None]:
    """Place one order. Returns ``(reply, response data, order id or None)``."""
    try:
        instrument = resolve_instrument(
            str(data.get("symbol") or ""), str(data.get("exchange") or "").upper()
        )
        body = _place_body(data, instrument, auth)
        reply = signed_request("POST", "order", auth, body, kind="order")
        order_id = _order_id(reply.get("Success"))
        if order_id is None:
            raise BreezeError(ORDER_NUMBER_MISSING)
        _ORDER_EXCHANGE[order_id] = instrument.exchange
        return (
            OrderReply(200),
            {"status": "success", "message": "Order placed", "data": {"order_id": order_id}},
            order_id,
        )
    except BrokerBusyError as exc:
        return busy_response(str(exc))
    except BreezeError as exc:
        return OrderReply(400), {"status": "error", "message": _placement_message(exc)}, None
    except Exception:
        logger.exception("Unexpected error placing an ICICI Direct order")
        return (
            OrderReply(500),
            {"status": "error", "message": "The order could not be placed. Try again shortly."},
            None,
        )


@refuse_smart_order_on_read_failure
def place_smartorder_api(data: dict[str, Any], auth: str) -> tuple[Any, dict[str, Any], str | None]:
    """Place the difference between the target position and the open one."""
    symbol = str(data.get("symbol") or "")
    exchange = str(data.get("exchange") or "").upper()
    product = str(data.get("product") or "")
    with _SMART_ORDER_LOCKS.hold(symbol, exchange, product) as held:
        if not held:
            return SymbolLocks.busy(symbol)
        try:
            return _smart_order(data, auth, symbol, exchange, product)
        except BrokerBusyError as exc:
            return busy_response(str(exc))
        finally:
            _POSITION_BOOK.invalidate(auth)


def _signed_whole(value: Any) -> int:
    if isinstance(value, bool):
        raise BreezeError("The position size must be a whole number.")
    if isinstance(value, int):
        return value
    text = str(value if value is not None else "0").strip()
    if not _WHOLE_NUMBER.fullmatch(text):
        raise BreezeError("The position size must be a whole number.")
    return int(text)


def _smart_order(
    data: dict[str, Any],
    auth: str,
    symbol: str,
    exchange: str,
    product: str,
) -> tuple[Any, dict[str, Any], str | None]:
    target = _signed_whole(data.get("position_size", "0"))
    current = int(get_open_position(symbol, exchange, product, auth))
    quantity = _signed_whole(data.get("quantity", 0))
    if target == 0 and current == 0 and quantity != 0:
        return place_order_api(data, auth)
    if target == current:
        message = "No action needed. Position size matches current position."
        if quantity == 0:
            message = "No open position found. Not placing exit order."
        return None, {"status": "success", "message": message}, None
    action, difference = (
        ("BUY", target - current) if target > current else ("SELL", current - target)
    )
    order_data = dict(data)
    order_data["action"] = action
    order_data["quantity"] = str(abs(difference))
    return place_order_api(order_data, auth)


def modify_order(data: dict[str, Any], auth: str) -> tuple[dict[str, Any], int]:
    """Change an open order's quantity, price or trigger."""
    try:
        order_id = str(data.get("orderid") or "").strip()
        if not order_id:
            raise BreezeError("The order to modify was not named. Choose the order again.")
        instrument = resolve_instrument(
            str(data.get("symbol") or ""), str(data.get("exchange") or "").upper()
        )
        quantity = whole_quantity(data.get("quantity"))
        pricetype = str(data.get("pricetype") or "LIMIT").strip().upper()
        ltp = _ltp_for(instrument, auth, pricetype)
        plan = plan_order(
            pricetype,
            str(data.get("action") or "").strip().upper(),
            data.get("price"),
            data.get("trigger_price"),
            instrument,
            ltp,
        )
        body = build_modify_body(
            order_id, instrument, quantity, plan, validity_text(data.get("validity"))
        )
        signed_request("PUT", "order", auth, body, kind="order")
        return {"status": "success", "orderid": order_id}, 200
    except BrokerBusyError as exc:
        return {"status": "error", "message": str(exc)}, 429
    except BreezeError as exc:
        return {"status": "error", "message": str(exc)}, 400
    except Exception:
        logger.exception("Unexpected error modifying an ICICI Direct order")
        return {
            "status": "error",
            "message": "The order could not be modified. Try again shortly.",
        }, 500


def _exchange_of(order_id: str, auth: str) -> str:
    recorded = _ORDER_EXCHANGE.get(order_id)
    if recorded:
        return str(recorded)
    for row in _order_book_rows(auth):
        if row["order_id"] == order_id:
            return str(row["exchange"])
    raise BreezeError(ORDER_NOT_TODAY)


def _cancel(order_id: str, exchange: str, auth: str) -> None:
    signed_request(
        "DELETE",
        "order",
        auth,
        {"order_id": order_id, "exchange_code": exchange},
        kind="order",
    )
    _ORDER_EXCHANGE.pop(order_id, None)


def cancel_order(orderid: str, auth: str) -> tuple[dict[str, Any], int]:
    """Cancel one open order."""
    order_id = str(orderid or "").strip()
    try:
        _cancel(order_id, _exchange_of(order_id, auth), auth)
        return {"status": "success", "orderid": order_id}, 200
    except BrokerBusyError as exc:
        return {"status": "error", "message": str(exc)}, 429
    except BreezeError as exc:
        return {"status": "error", "message": str(exc)}, 400
    except Exception:
        logger.exception("Unexpected error cancelling an ICICI Direct order")
        return {
            "status": "error",
            "message": "The order could not be cancelled. Try again shortly.",
        }, 500


def cancel_all_orders_api(data: dict[str, Any], auth: str) -> tuple[list[str], list[str]]:
    """Cancel every open order. Raises when today's order book cannot be read."""
    open_orders = [row for row in _order_book_rows(auth) if row["status"] == "open"]
    canceled: list[str] = []
    failed: list[str] = []
    for row in open_orders:
        order_id = str(row["order_id"])
        try:
            _cancel(order_id, str(row["exchange"]), auth)
            canceled.append(order_id)
        except BreezeError:
            logger.warning("An ICICI Direct order was not cancelled in cancel-all")
            failed.append(order_id)
        except BrokerBusyError:
            failed.append(order_id)
    return canceled, failed


def close_all_positions(current_api_key: str, auth: str) -> tuple[dict[str, Any], int]:
    """Square off every open position at market. Raises through the position read's refusal."""
    try:
        open_positions = [row for row in _position_rows(auth) if row["quantity"] != 0]
        if not open_positions:
            return {"message": "No Open Positions Found"}, 200
        failed: list[str] = []
        for position in open_positions:
            quantity = whole_quantity(abs(position["quantity"]))
            _, _, order_id = place_order_api(
                {
                    "apikey": current_api_key,
                    "strategy": "Squareoff",
                    "symbol": position["tradingsymbol"],
                    "exchange": position["exchange"],
                    "action": "SELL" if position["quantity"] > 0 else "BUY",
                    "pricetype": "MARKET",
                    "product": position["product"],
                    "quantity": str(quantity),
                },
                auth,
            )
            if order_id is None:
                failed.append(position["tradingsymbol"])
        if failed:
            return {
                "status": "error",
                "message": (
                    f"{len(failed)} of {len(open_positions)} open positions could not be squared off: "
                    f"{', '.join(failed)}. Check them in ICICI Direct and square them off again."
                ),
            }, 500
        return {"status": "success", "message": "All Open Positions SquaredOff"}, 200
    except BrokerBusyError:
        raise
    except BreezeError as exc:
        return {"status": "error", "message": str(exc)}, 400
    except Exception:
        logger.exception("An error occurred while closing all ICICI Direct positions")
        return {"status": "error", "message": "Failed to close all positions"}, 500
