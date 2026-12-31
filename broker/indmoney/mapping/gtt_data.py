# IndMoney (INDstocks) GTT payload transforms (OpenAlgo <-> smart orders).
# Docs: broker-api-docs/indstocks-api-docs/10-smart-orders.md
#
# INDstocks has no separate GTT book. A GTT is a smart order:
#   - SINGLE: a standalone TRIGGER smart order. It gets a GTT- id and stays
#     active until it triggers, is cancelled, or the contract expires (up to
#     365 days, docs 17-faq). BUY needs a trigger above the live price and SELL
#     one below it; INDstocks refuses the other direction.
#   - OCO: INDstocks creates a stop-loss + target pair only as the child leg of
#     an entry order (sl_*/tgt_* fields on /smart/order). There is no standalone
#     two-leg GTT on an existing holding, so placing an OCO is refused. Child
#     legs that already exist are listed, modified and cancelled like any GTT.
#
# Smart orders run on NSE (EQUITY / DERIVATIVE) and MCX (COMMODITY) only.

from broker.indmoney.mapping.order_data import map_product_to_openalgo, resolve_exchange
from broker.indmoney.mapping.transform_data import (
    SMART_ORDER_EXCHANGES,
    map_exchange_type,
    map_product_type,
    map_segment,
)
from database.token_db import get_symbol, get_token

OCO_NOT_SUPPORTED = (
    "IndMoney does not offer a stand-alone two-leg (OCO) GTT. Its stop-loss and "
    "target pair is created only together with an entry order. Place a single "
    "GTT, or place the order with a stop-loss and target instead."
)

# Order book status -> OpenAlgo GTT status.
_STATUS_MAP = {
    "SL-PENDING": "active",
    "PENDING": "active",
    "O-PENDING": "active",
    "QUEUED": "active",
    "INITIATED": "active",
    "CREATED": "active",
    "MODIFIED": "active",
    "PROCESSING": "active",
    "SUCCESS": "triggered",
    "PARTIALLY FILLED": "triggered",
    "CANCELLED": "cancelled",
    "PARTIALLY FILLED - CANCELLED": "cancelled",
    "EXPIRED": "expired",
    "PARTIALLY FILLED - EXPIRED": "expired",
    "FAILED": "rejected",
    "REJECTED": "rejected",
    "ABORTED": "rejected",
}

# Order types the order book reports for a GTT- row (a standalone TRIGGER comes
# back as GTT_LIMIT / GTT_MARKET; a stop-loss + target leg as OCO).
_GTT_ORDER_TYPES = {"TRIGGER", "GTT_LIMIT", "GTT_MARKET", "OCO", "STOP_LOSS", "TARGET"}


def _num(value):
    """Parse a price field that the order book may send as "" or a string."""
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def single_trigger_price(data):
    """The trigger of a SINGLE GTT: trigger_price, else whichever leg is set."""
    for key in ("trigger_price", "triggerprice_sl", "triggerprice_tg"):
        value = _num(data.get(key))
        if value > 0:
            return value
    return 0.0


def algo_id_for(api_exchange):
    """algo_id: 99999 for NSE and MCX, 9999999999999999 for BSE."""
    return "9999999999999999" if api_exchange == "BSE" else "99999"


def gtt_venue(exchange):
    """
    (api_exchange, segment) for an OpenAlgo exchange, or raise ValueError when
    smart orders do not run there.
    """
    exchange = str(exchange or "").upper()
    api_exchange = map_exchange_type(exchange)
    if exchange not in ("NSE", "NFO", "MCX") or api_exchange not in SMART_ORDER_EXCHANGES:
        raise ValueError(f"IndMoney offers GTT on NSE, NFO and MCX only, not on {exchange}.")
    return api_exchange, map_segment(exchange)


def transform_place_gtt(data, limit_price):
    """
    Build the /smart/order body for a SINGLE GTT.

    Args:
        data: OpenAlgo flat place-GTT payload.
        limit_price: Limit the order goes out at once triggered. For a LIMIT
            GTT this is the caller's price; for a MARKET GTT the caller works
            out a protective limit (INDstocks has no market-on-trigger).
    """
    api_exchange, segment = gtt_venue(data["exchange"])
    token = get_token(data["symbol"], data["exchange"])
    if not token:
        raise ValueError(f"Symbol {data['symbol']} was not found on {data['exchange']}.")

    trigger = single_trigger_price(data)
    if trigger <= 0:
        raise ValueError("A trigger price is required for a single GTT.")

    body = {
        "txn_type": str(data["action"]).upper(),
        "exchange": api_exchange,
        "segment": segment,
        "product": map_product_type(data["product"]),
        "order_type": "TRIGGER",
        "validity": "DAY",  # the only validity smart orders accept
        "security_id": str(token),
        "qty": int(float(data["quantity"])),
        "algo_id": algo_id_for(api_exchange),
        "trigger_price": trigger,
    }
    if limit_price and float(limit_price) > 0:
        body["trigger_limit_price"] = float(limit_price)
    if data.get("strategy"):
        # Carried onto the order created when the trigger fires (max 100 chars).
        body["remarks"] = str(data["strategy"])[:100]
    return body


def transform_modify_gtt(data, order, limit_price):
    """
    Build the /smart/order/modify body for an existing GTT- order.

    INDstocks works out the order type from the prices sent, and it must match
    the order's own type: a TRIGGER takes trigger_price (+ trigger_limit_price),
    an OCO leg takes all four sl_/tgt_ prices even when one of them changes.

    Args:
        data: OpenAlgo flat modify-GTT payload.
        order: The order book row of the GTT being modified.
        limit_price: Limit for a SINGLE GTT (see transform_place_gtt).
    """
    exchange = resolve_exchange(
        order.get("security_id"), order.get("exchange", ""), order.get("segment", "")
    )
    api_exchange = map_exchange_type(exchange)
    body = {
        "order_id": str(order.get("id")),
        "segment": str(order.get("segment") or map_segment(exchange)).upper(),
        "algo_id": algo_id_for(api_exchange),
        "qty": int(float(data["quantity"])),
    }

    if is_oco_row(order):
        for key in ("triggerprice_sl", "stoploss", "triggerprice_tg", "target"):
            if _num(data.get(key)) <= 0:
                raise ValueError(
                    "This GTT has a stop-loss and a target leg. Send both trigger "
                    "prices and both limit prices (triggerprice_sl, stoploss, "
                    "triggerprice_tg, target)."
                )
        body.update(
            {
                "sl_trigger_price": _num(data["triggerprice_sl"]),
                "sl_limit_price": _num(data["stoploss"]),
                "tgt_trigger_price": _num(data["triggerprice_tg"]),
                "tgt_limit_price": _num(data["target"]),
            }
        )
        return body

    trigger = single_trigger_price(data)
    if trigger <= 0:
        raise ValueError("A trigger price is required to modify a single GTT.")

    if order.get("parent_order_id"):
        # A one-sided leg of an entry order (stop-loss only or target only):
        # INDstocks reads sl_trigger_price alone as a stop-loss and
        # tgt_trigger_price alone as a target, and each needs its limit.
        leg = "sl" if _num(order.get("sl_trigger_price")) > 0 else "tgt"
        if not limit_price or float(limit_price) <= 0:
            raise ValueError("A limit price is required to modify a stop-loss or target leg.")
        body[f"{leg}_trigger_price"] = trigger
        body[f"{leg}_limit_price"] = float(limit_price)
        return body

    # A standalone TRIGGER order.
    body["trigger_price"] = trigger
    if limit_price and float(limit_price) > 0:
        body["trigger_limit_price"] = float(limit_price)
    return body


def is_gtt_row(order):
    """True for an order book row that is a GTT (standalone trigger or OCO leg)."""
    if not isinstance(order, dict):
        return False
    order_id = str(order.get("id", "") or "")
    order_type = str(order.get("order_type", "") or "").upper()
    return order_id.startswith("GTT-") and (
        order_type in _GTT_ORDER_TYPES or order_type.startswith("GTT_")
    )


def is_oco_row(order):
    """True when the GTT carries both a stop-loss and a target leg."""
    order_type = str(order.get("order_type", "") or "").upper()
    if order_type == "OCO":
        return True
    return _num(order.get("sl_trigger_price")) > 0 and _num(order.get("tgt_trigger_price")) > 0


def map_gtt_book(order_book, include_history=False):
    """
    OpenAlgo GTT book entries from the INDstocks order book.

    A standalone TRIGGER is reported with its trigger in tgt_trigger_price and
    its limit in tgt_limit_price (confirmed live 2026-08-06), so a single GTT
    reads whichever leg is set.
    """
    result = []
    for order in order_book or []:
        if not is_gtt_row(order):
            continue
        raw_status = str(order.get("status", "") or "").upper()
        status = _STATUS_MAP.get(raw_status, raw_status.lower())
        if not include_history and status != "active":
            continue

        exchange = resolve_exchange(
            order.get("security_id"), order.get("exchange", ""), order.get("segment", "")
        )
        token = order.get("security_id")
        symbol = (get_symbol(token, exchange) if token else None) or order.get("name", "")
        action = str(order.get("txn_type", "") or "").upper()
        product = map_product_to_openalgo(order.get("product", ""), exchange)
        quantity = order.get("requested_qty", 0)

        if is_oco_row(order):
            legs = [
                ("sl_trigger_price", "sl_limit_price"),
                ("tgt_trigger_price", "tgt_limit_price"),
            ]
            trigger_type = "two-leg"
        else:
            # Whichever leg carries the standalone trigger.
            legs = [
                ("sl_trigger_price", "sl_limit_price")
                if _num(order.get("sl_trigger_price")) > 0
                else ("tgt_trigger_price", "tgt_limit_price")
            ]
            trigger_type = "single"

        trigger_prices = [_num(order.get(t)) for t, _ in legs]
        out_legs = []
        for _, limit_key in legs:
            limit = _num(order.get(limit_key)) or _num(order.get("requested_price"))
            out_legs.append(
                {
                    "action": action,
                    "quantity": quantity,
                    "price": limit,
                    "pricetype": "LIMIT",
                    "product": product,
                }
            )

        result.append(
            {
                "trigger_id": str(order.get("id")),
                "trigger_type": trigger_type,
                "status": status,
                "symbol": symbol,
                "exchange": exchange,
                "trigger_prices": trigger_prices,
                "last_price": 0,  # the order book carries no live price
                "legs": out_legs,
                "created_at": order.get("created_at", "") or "",
                "updated_at": order.get("updated_at", "") or "",
                "expires_at": "",
                "parent_order_id": order.get("parent_order_id", "") or "",
            }
        )
    return result
