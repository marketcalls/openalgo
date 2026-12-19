"""Execution evidence supplied by a broker's order book and trade book."""

from decimal import Decimal
from math import isfinite


def confirmed_quantity(value, ordered):
    """Kite and Groww report integer unit counts, including an explicit zero."""
    return type(value) is int and type(ordered) is int and 0 <= value <= ordered


def positive_price(value):
    if isinstance(value, bool):
        return None
    try:
        price = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return price if isfinite(price) and price > 0 else None


def order_execution_fields(order, average_key="average_price"):
    """Carry only broker-reported quantities and a usable cumulative fill price."""
    fields = {}
    ordered = order.get("quantity")
    filled = order.get("filled_quantity")
    if confirmed_quantity(filled, ordered):
        fields["filled_quantity"] = filled
    cancelled = order.get("cancelled_quantity")
    if confirmed_quantity(cancelled, ordered) and cancelled <= ordered - fields.get(
        "filled_quantity", 0
    ):
        fields["cancelled_quantity"] = cancelled
    price = positive_price(order.get(average_key))
    if price is not None and fields.get("filled_quantity") != 0:
        fields["average_price"] = price
    return fields


def average_from_fills(trades, order_id, filled):
    """Return a VWAP only when distinct matching fills cover the confirmed count."""
    quantity = 0
    value = Decimal(0)
    trade_ids = set()
    for trade in trades:
        if str(trade.get("orderid")) != str(order_id):
            continue
        units = trade.get("quantity")
        price = positive_price(trade.get("average_price"))
        # The normalized trade book can represent integral quantities as floats.
        if (
            type(units) not in (float, int)
            or not 0 < units <= filled
            or units != int(units)
            or price is None
        ):
            return None
        trade_id = trade.get("tradeid")
        if type(trade_id) not in (str, int):
            return None
        key = str(trade_id).strip()
        if not key or key == "0" or key in trade_ids:
            return None
        trade_ids.add(key)
        quantity += int(units)
        value += int(units) * Decimal(str(price))
    return float(value / quantity) if quantity == filled and quantity else None
