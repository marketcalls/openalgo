"""ICICI Direct order, trade, position and holding rows -> OpenAlgo's normalised rows.

The service layer calls these in the order the other plugins use: the book
functions in ``api/order_api`` return ``{"status": "success", "data": rows}``,
and the ``map_*`` and ``transform_*`` functions here turn those rows into the
OpenAlgo shape. A row whose meaning cannot be read raises instead of being
guessed (a position with no direction is refused, not treated as flat).
"""

from collections.abc import Callable
from typing import Any

from broker.icicidirect.api.errors import BreezeError
from broker.icicidirect.mapping import expiry
from broker.icicidirect.mapping.numbers import parse_number

# Symbol resolver: (stock_code, exchange, expiry DD-MMM-YY or "", strike, instrument type) -> symbol.
SymbolResolver = Callable[[str, str, str, float | None, str], str]

_STATUS_MAP = {
    "ORDERED": "open",
    "REQUESTED": "open",
    "QUEUED": "open",
    "FREEZED": "open",
    "PARTIALLY EXECUTED": "open",
    "EXECUTED": "complete",
    "REJECTED": "rejected",
    "CANCELLED": "cancelled",
    "EXPIRED": "cancelled",
    "PARTIALLY EXECUTED AND CANCELLED": "cancelled",
    "PARTIALLY EXECUTED AND EXPIRED": "cancelled",
}

_PRODUCT_MAP = {"cash": "CNC", "futures": "NRML", "options": "NRML"}


def normalise_status(raw: Any) -> str:
    """Map an ICICI Direct order status to open, complete, rejected or cancelled."""
    key = " ".join(str(raw or "").split()).upper()
    return _STATUS_MAP.get(key, key.lower() or "unknown")


def _product_from(product_type: Any, exchange: str) -> str:
    """OpenAlgo's product. Breeze reports equity as ``cash`` whether MIS or CNC."""
    text = str(product_type or "").strip().lower()
    if text in _PRODUCT_MAP:
        return _PRODUCT_MAP[text]
    return "NRML" if exchange == "NFO" else "CNC"


def _order_type_from(raw: Any, stoploss: float | None) -> str:
    text = str(raw or "").strip().lower()
    if text == "limit":
        return "LIMIT"
    if text in ("stoploss", "stop loss", "stop-loss") or stoploss is not None:
        return "SL"
    return "MARKET" if text == "market" else text.upper()


def reply_rows(payload: Any) -> list[dict[str, Any]]:
    """The list of rows in a Breeze reply's ``Success`` field; an empty book is an empty list."""
    if payload is None:
        return []
    if isinstance(payload, dict):
        return [payload]
    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, dict)]
    raise BreezeError("ICICI Direct sent a book this server could not read. Try again shortly.")


def order_rows(success: Any, resolve: SymbolResolver) -> list[dict[str, Any]]:
    """Normalise the rows of the order list into OpenAlgo's raw order shape."""
    rows: list[dict[str, Any]] = []
    for row in reply_rows(success):
        exchange = str(row.get("exchange_code") or "").strip().upper()
        product_type = str(row.get("product_type") or "")
        expiry_text = str(row.get("expiry_date") or "")
        strike = parse_number(row.get("strike_price"))
        instrument_type = _instrument_type(product_type, row.get("right"))
        stoploss = parse_number(row.get("stoploss"))
        rows.append(
            {
                "order_id": str(row.get("order_id") or ""),
                "exchange": exchange,
                "tradingsymbol": resolve(
                    str(row.get("stock_code") or ""),
                    exchange,
                    _expiry_master(expiry_text),
                    strike,
                    instrument_type,
                ),
                "transaction_type": str(row.get("action") or "").strip().upper(),
                "quantity": parse_number(row.get("quantity")) or 0,
                "price": parse_number(row.get("price")) or 0.0,
                "trigger_price": stoploss or 0.0,
                "order_type": _order_type_from(row.get("order_type"), stoploss),
                "product": _product_from(product_type, exchange),
                "status": normalise_status(row.get("status")),
                "order_timestamp": str(row.get("order_datetime") or ""),
            }
        )
    return rows


def _instrument_type(product_type: str, right: Any) -> str:
    text = product_type.strip().lower()
    if text == "futures":
        return "FUT"
    if text == "options":
        return "CE" if str(right or "").strip().lower() == "call" else "PE"
    return "EQ"


def _expiry_master(text: str) -> str:
    """``27-Feb-2025`` -> ``27-FEB-25``; blank stays blank."""
    if not text.strip():
        return ""
    return expiry.to_master(text)


def trade_rows(success: Any, resolve: SymbolResolver) -> list[dict[str, Any]]:
    """Normalise the rows of the trade list."""
    rows: list[dict[str, Any]] = []
    for row in reply_rows(success):
        exchange = str(row.get("exchange_code") or "").strip().upper()
        expiry_text = str(row.get("expiry_date") or "")
        strike = parse_number(row.get("strike_price"))
        product_type = str(row.get("product_type") or "")
        if product_type.strip().lower() not in _PRODUCT_MAP:
            raise BreezeError(
                "A trade could not be read, so the trade book is not shown. Try again shortly."
            )
        rows.append(
            {
                "tradingsymbol": resolve(
                    str(row.get("stock_code") or ""),
                    exchange,
                    _expiry_master(expiry_text),
                    strike,
                    _instrument_type(product_type, row.get("right")),
                ),
                "exchange": exchange,
                "product": _product_from(product_type, exchange),
                "transaction_type": str(row.get("action") or "").strip().upper(),
                "quantity": parse_number(row.get("quantity")) or 0,
                "average_price": parse_number(row.get("average_cost")) or 0.0,
                "order_id": str(row.get("order_id") or ""),
                "order_timestamp": str(row.get("trade_date") or ""),
            }
        )
    return rows


def signed_quantity(row: dict[str, Any]) -> float:
    """The net quantity of a position row: positive long, negative short, zero flat.

    ICICI Direct sends an unsigned ``quantity`` with an ``action`` of Buy or Sell
    (``NA`` on a flat row). A non-zero row with no direction is refused.
    """
    quantity = parse_number(row.get("quantity"))
    if quantity is None:
        raise BreezeError(
            f"The position in {row.get('stock_code', 'an instrument')} could not be read, "
            "so the position list is not shown. Try again shortly."
        )
    if quantity == 0:
        return 0.0
    action = str(row.get("action") or "").strip().lower()
    if action == "buy":
        return abs(quantity)
    if action == "sell":
        return -abs(quantity)
    raise BreezeError(
        f"The direction of the position in {row.get('stock_code', 'an instrument')} could not be "
        "read, so the position list is not shown. Check the position in ICICI Direct."
    )


def position_rows(success: Any, resolve: SymbolResolver) -> list[dict[str, Any]]:
    """Normalise the rows of the position list."""
    rows: list[dict[str, Any]] = []
    for row in reply_rows(success):
        exchange = str(row.get("exchange_code") or "").strip().upper()
        expiry_text = str(row.get("expiry_date") or "")
        strike = parse_number(row.get("strike_price"))
        product_type = str(row.get("product_type") or "")
        quantity = signed_quantity(row)
        pnl = parse_number(row.get("pnl"))
        if pnl is None and quantity != 0:
            pnl = parse_number(row.get("unrealized_profit"))
        rows.append(
            {
                "tradingsymbol": resolve(
                    str(row.get("stock_code") or ""),
                    exchange,
                    _expiry_master(expiry_text),
                    strike,
                    _instrument_type(product_type, row.get("right")),
                ),
                "exchange": exchange,
                "product": _product_from(product_type, exchange),
                "quantity": quantity,
                "average_price": parse_number(row.get("average_price")) or 0.0,
                "last_price": parse_number(row.get("ltp")) or 0.0,
                # Breeze sends null P&L on a flat row; zero is the true value there.
                "pnl": pnl or 0.0,
            }
        )
    return rows


def holding_rows(success: Any, resolve: SymbolResolver) -> list[dict[str, Any]]:
    """Normalise the rows of the portfolio holdings (equity)."""
    rows: list[dict[str, Any]] = []
    for row in reply_rows(success):
        quantity = parse_number(row.get("quantity"))
        if quantity is None:
            raise BreezeError("A holding could not be read, so the holdings list is not shown.")
        rows.append(
            {
                "tradingsymbol": resolve(str(row.get("stock_code") or ""), "NSE", "", None, "EQ"),
                "exchange": "NSE",
                "product": "CNC",
                "quantity": quantity,
                "average_price": parse_number(row.get("average_price")),
                "last_price": parse_number(row.get("current_market_price")),
                "pnl": parse_number(row.get("unrealized_profit")) or 0.0,
            }
        )
    return rows


def keep_today(rows: list[dict[str, Any]], today_ist: str) -> list[dict[str, Any]]:
    """Keep the rows dated today (``DD-Mon-YYYY`` or ``DD-MON-YYYY HH:MM``), as IST.

    The order window spans two days so that an order placed late yesterday IST is
    still found; a row whose date cannot be read stays in, so no order is hidden.
    """
    kept: list[dict[str, Any]] = []
    for row in rows:
        stamp = str(row.get("order_timestamp") or "")[:11]
        if not stamp or stamp.upper() == today_ist.upper():
            kept.append(row)
    return kept


def map_order_data(order_data: dict[str, Any]) -> list[dict[str, Any]]:
    """The rows of an order-book payload (``{"status", "data"}``), or an empty list when there are none."""
    data = order_data.get("data") if isinstance(order_data, dict) else None
    return list(data) if isinstance(data, list) else []


def calculate_order_statistics(order_data: list[dict[str, Any]]) -> dict[str, int]:
    """Counts of buy and sell orders and of completed, open and rejected orders."""
    stats = {
        "total_buy_orders": 0,
        "total_sell_orders": 0,
        "total_completed_orders": 0,
        "total_open_orders": 0,
        "total_rejected_orders": 0,
    }
    for order in order_data:
        action = order.get("transaction_type")
        if action == "BUY":
            stats["total_buy_orders"] += 1
        elif action == "SELL":
            stats["total_sell_orders"] += 1
        status = order.get("status")
        if status == "complete":
            stats["total_completed_orders"] += 1
        elif status == "open":
            stats["total_open_orders"] += 1
        elif status == "rejected":
            stats["total_rejected_orders"] += 1
    return stats


def transform_order_data(orders: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Raw order rows -> the OpenAlgo order-book shape."""
    return [
        {
            "symbol": order.get("tradingsymbol", ""),
            "exchange": order.get("exchange", ""),
            "action": order.get("transaction_type", ""),
            "quantity": order.get("quantity", 0),
            "price": order.get("price", 0.0),
            "trigger_price": order.get("trigger_price", 0.0),
            "pricetype": order.get("order_type", ""),
            "product": order.get("product", ""),
            "orderid": order.get("order_id", ""),
            "order_status": order.get("status", ""),
            "timestamp": order.get("order_timestamp", ""),
        }
        for order in orders
    ]


def map_trade_data(trade_data: dict[str, Any]) -> list[dict[str, Any]]:
    return map_order_data(trade_data)


def transform_tradebook_data(trades: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "symbol": trade.get("tradingsymbol", ""),
            "exchange": trade.get("exchange", ""),
            "product": trade.get("product", ""),
            "action": trade.get("transaction_type", ""),
            "quantity": trade.get("quantity", 0),
            "average_price": trade.get("average_price", 0.0),
            "trade_value": trade.get("quantity", 0) * trade.get("average_price", 0.0),
            "orderid": trade.get("order_id", ""),
            "timestamp": trade.get("order_timestamp", ""),
        }
        for trade in trades
    ]


def map_position_data(position_data: dict[str, Any]) -> list[dict[str, Any]]:
    return map_order_data(position_data)


def transform_positions_data(positions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "symbol": position.get("tradingsymbol", ""),
            "exchange": position.get("exchange", ""),
            "product": position.get("product", ""),
            "quantity": position.get("quantity", 0),
            "average_price": position.get("average_price", 0.0),
            "pnl": position.get("pnl", 0.0),
            "ltp": position.get("last_price", 0.0),
        }
        for position in positions
    ]


def map_portfolio_data(portfolio_data: dict[str, Any]) -> list[dict[str, Any]]:
    return map_order_data(portfolio_data)


def transform_holdings_data(holdings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    transformed: list[dict[str, Any]] = []
    for holding in holdings:
        average = holding.get("average_price")
        last = holding.get("last_price")
        pnl = holding.get("pnl", 0.0)
        if average and last is not None and average > 0:
            pnlpercent = round((last - average) / average * 100, 2)
        else:
            pnlpercent = 0.0
        transformed.append(
            {
                "symbol": holding.get("tradingsymbol", ""),
                "exchange": holding.get("exchange", ""),
                "quantity": holding.get("quantity", 0),
                "product": holding.get("product", ""),
                "average_price": average or 0.0,
                "ltp": last or 0.0,
                "pnl": round(float(pnl or 0.0), 2),
                "pnlpercent": pnlpercent,
            }
        )
    return transformed


def calculate_portfolio_statistics(holdings: list[dict[str, Any]]) -> dict[str, float]:
    priced = [h for h in holdings if h.get("last_price") is not None]
    costed = [h for h in holdings if h.get("average_price") is not None]
    totalholdingvalue = sum(float(h["last_price"]) * h["quantity"] for h in priced)
    totalinvvalue = sum(float(h["average_price"]) * h["quantity"] for h in costed)
    totalprofitandloss = sum(float(h.get("pnl") or 0.0) for h in costed)
    totalpnlpercentage = (totalprofitandloss / totalinvvalue * 100) if totalinvvalue else 0.0
    return {
        "totalholdingvalue": totalholdingvalue,
        "totalinvvalue": totalinvvalue,
        "totalprofitandloss": totalprofitandloss,
        "totalpnlpercentage": totalpnlpercentage,
    }
