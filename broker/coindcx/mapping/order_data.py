# CoinDCX raw order / trade / position rows -> OpenAlgo format.
#
# Raw rows carry `_kind` ("spot" or "futures"), set by order_api. Spot rows are
# keyed by market name (BTCINR, the symtoken brsymbol); futures rows by pair
# (B-BTC_USDT, the symtoken token).

from datetime import datetime
from decimal import Decimal

import pytz

from broker.coindcx.mapping.numbers import to_number
from database.token_db import get_oa_symbol, get_symbol
from utils.logging import get_logger

logger = get_logger(__name__)

IST = pytz.timezone("Asia/Kolkata")
EXCHANGE = "CRYPTO"

_STATUS = {
    "init": "open",
    "initial": "open",
    "open": "open",
    "partially_filled": "open",
    "untriggered": "trigger pending",
    "filled": "complete",
    "cancelled": "cancelled",
    "canceled": "cancelled",
    "partially_cancelled": "cancelled",
    "partially_canceled": "cancelled",
    "rejected": "rejected",
}

# CoinDCX order_type -> OpenAlgo pricetype
_PRICETYPE = {
    "market_order": "MARKET",
    "limit_order": "LIMIT",
    "market": "MARKET",
    "limit": "LIMIT",
    "stop_limit": "SL",
    "stop_market": "SL-M",
    "take_profit_limit": "SL",
    "take_profit_market": "SL-M",
}


def _symbol_for(row):
    """OpenAlgo symbol for a spot market or a futures pair, else the raw name."""
    if row.get("_kind") == "spot":
        name = row.get("market") or row.get("symbol") or ""
        return get_oa_symbol(name, EXCHANGE) or name
    pair = row.get("pair") or ""
    return get_symbol(pair, EXCHANGE) or pair


def _to_ist(value):
    """Epoch milliseconds or an ISO-8601 string -> 'YYYY-MM-DD HH:MM:SS' IST."""
    if value is None or value == "":
        return ""
    try:
        if isinstance(value, (int, float)):
            dt = datetime.fromtimestamp(float(value) / 1000.0, tz=pytz.UTC)
        else:
            dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = pytz.UTC.localize(dt)
        return dt.astimezone(IST).strftime("%Y-%m-%d %H:%M:%S")
    except (ValueError, OSError, OverflowError):
        return ""


def map_order_data(order_data):
    """Normalise raw orders. Returns [] for an empty book; an error dict passes through."""
    if isinstance(order_data, dict) and order_data.get("status") == "error":
        return order_data
    if not isinstance(order_data, list):
        logger.warning(f"Expected a list of orders, got {type(order_data).__name__}")
        return []

    for order in order_data:
        if not isinstance(order, dict):
            continue
        spot = order.get("_kind") == "spot"
        order["orderId"] = str(order.get("id", ""))
        order["tradingSymbol"] = _symbol_for(order)
        order["exchangeSegment"] = EXCHANGE
        order["productType"] = "CNC" if spot else "NRML"
        order["transactionType"] = str(order.get("side", "")).upper()
        order["orderType"] = _PRICETYPE.get(str(order.get("order_type", "")).lower(), "")
        status = str(order.get("status", "")).lower()
        order["orderStatus"] = _STATUS.get(status, status)
        order["price"] = to_number(order.get("price_per_unit" if spot else "price"))
        order["triggerPrice"] = to_number(order.get("stop_price"))
        order["averagePrice"] = to_number(order.get("avg_price"))
        total, remaining = (
            to_number(order.get("total_quantity")),
            to_number(order.get("remaining_quantity")),
        )
        order["quantity"] = total
        order["pendingQuantity"] = remaining
        order["filledQuantity"] = (
            float(Decimal(str(total)) - Decimal(str(remaining)))
            if total is not None and remaining is not None
            else None
        )
        order["updateTime"] = _to_ist(order.get("created_at"))
    return order_data


def calculate_order_statistics(order_data):
    stats = {
        "total_buy_orders": 0,
        "total_sell_orders": 0,
        "total_completed_orders": 0,
        "total_open_orders": 0,
        "total_rejected_orders": 0,
    }
    if not isinstance(order_data, list):
        return stats
    for order in order_data:
        if not isinstance(order, dict):
            continue
        if order.get("transactionType") == "BUY":
            stats["total_buy_orders"] += 1
        elif order.get("transactionType") == "SELL":
            stats["total_sell_orders"] += 1
        status = order.get("orderStatus")
        if status == "complete":
            stats["total_completed_orders"] += 1
        elif status in ("open", "trigger pending"):
            stats["total_open_orders"] += 1
        elif status == "rejected":
            stats["total_rejected_orders"] += 1
    return stats


def transform_order_data(orders):
    if isinstance(orders, dict):
        orders = [orders]
    if not isinstance(orders, list):
        return []
    out = []
    for order in orders:
        if not isinstance(order, dict):
            continue
        status = order.get("orderStatus", "")
        row = {
            "symbol": order.get("tradingSymbol", ""),
            "exchange": order.get("exchangeSegment", ""),
            "action": order.get("transactionType", ""),
            "quantity": order.get("quantity"),
            "price": order.get("price"),
            "trigger_price": order.get("triggerPrice"),
            "pricetype": order.get("orderType", ""),
            "product": order.get("productType", ""),
            "orderid": order.get("orderId", ""),
            "order_status": "open" if status == "trigger pending" else status,
            "timestamp": order.get("updateTime", ""),
        }
        if order.get("filledQuantity") is not None:
            row["filled_quantity"] = order["filledQuantity"]
        if order.get("pendingQuantity") is not None:
            row["pending_quantity"] = order["pendingQuantity"]
        out.append(row)
    return out


def map_trade_data(trade_data):
    if isinstance(trade_data, dict) and trade_data.get("status") == "error":
        return trade_data
    if not isinstance(trade_data, list):
        return []
    for trade in trade_data:
        if not isinstance(trade, dict):
            continue
        spot = trade.get("_kind") == "spot"
        trade["tradingSymbol"] = _symbol_for(
            {"_kind": "spot", "market": trade.get("symbol")} if spot else trade
        )
        trade["exchangeSegment"] = EXCHANGE
        trade["productType"] = "CNC" if spot else "NRML"
        trade["orderId"] = str(trade.get("order_id", ""))
        trade["tradedQuantity"] = to_number(trade.get("quantity"))
        trade["tradedPrice"] = to_number(trade.get("price"))
        trade["transactionType"] = str(trade.get("side", "")).upper()
        trade["updateTime"] = _to_ist(trade.get("timestamp"))
    return trade_data


def transform_tradebook_data(tradebook_data):
    if not isinstance(tradebook_data, list):
        return []
    out = []
    for trade in tradebook_data:
        if not isinstance(trade, dict):
            continue
        quantity = trade.get("tradedQuantity")
        price = trade.get("tradedPrice")
        out.append(
            {
                "symbol": trade.get("tradingSymbol", ""),
                "exchange": trade.get("exchangeSegment", ""),
                "product": trade.get("productType", ""),
                "action": trade.get("transactionType", ""),
                "quantity": quantity,
                "average_price": price,
                "trade_value": quantity * price
                if quantity is not None and price is not None
                else None,
                "orderid": trade.get("orderId", ""),
                "timestamp": trade.get("updateTime", ""),
            }
        )
    return out


def map_position_data(position_data):
    """Normalise positions. `_ltp` (set by order_api) feeds ltp and pnl."""
    if isinstance(position_data, dict) and position_data.get("status") == "error":
        return position_data
    if not isinstance(position_data, list):
        return []
    out = []
    for position in position_data:
        if not isinstance(position, dict):
            continue
        spot = position.get("_kind") == "spot"
        qty = to_number(position.get("size" if spot else "active_pos")) or 0.0
        avg = 0.0 if spot else to_number(position.get("avg_price")) or 0.0
        ltp = position.get("_ltp")
        position["tradingSymbol"] = _symbol_for(position)
        position["exchangeSegment"] = EXCHANGE
        position["productType"] = "CNC" if spot else "NRML"
        position["netQty"] = qty
        position["avgCostPrice"] = avg
        position["lastTradedPrice"] = ltp
        # Spot balances carry no entry price, so no P&L can be derived.
        position["pnlAbsolute"] = (
            (ltp - avg) * qty if (not spot and ltp is not None and avg) else 0.0
        )
        out.append(position)
    return out


def transform_positions_data(positions_data):
    if not isinstance(positions_data, list):
        return []
    out = []
    for p in positions_data:
        if not isinstance(p, dict):
            continue
        out.append(
            {
                "symbol": p.get("tradingSymbol", ""),
                "exchange": p.get("exchangeSegment", ""),
                "product": p.get("productType", ""),
                "quantity": p.get("netQty", 0),
                "average_price": p.get("avgCostPrice", 0.0),
                "ltp": p.get("lastTradedPrice") if p.get("lastTradedPrice") is not None else 0.0,
                "pnl": p.get("pnlAbsolute", 0.0),
            }
        )
    return out


def map_portfolio_data(portfolio_data):
    return []


def calculate_portfolio_statistics(holdings_data):
    return {
        "totalholdingvalue": 0,
        "totalinvvalue": 0,
        "totalprofitandloss": 0,
        "totalpnlpercentage": 0,
    }


def transform_holdings_data(holdings_data):
    return []
