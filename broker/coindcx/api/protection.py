"""Full-position CoinDCX futures exits. Never synthesize opposite-side orders."""

from decimal import Decimal
from typing import Any

from broker.coindcx.api import order_api as orders
from broker.coindcx.api.client import private_request
from broker.coindcx.mapping.numbers import to_plain_string

OPEN = orders.FUTURES_OPEN_STATUSES
TERMINAL = ("filled", "cancelled", "partially_cancelled", "rejected")
LEGS = {"stop_loss": "stop_market", "take_profit": "take_profit_market"}


class UnsafePosition(Exception):
    """The broker snapshot does not identify an isolated, protectable entry."""


def number(value: object) -> Decimal:
    try:
        result = Decimal(str(value))
    except ArithmeticError as exc:
        raise UnsafePosition("Missing broker quantity or price.") from exc
    if not result.is_finite():
        raise UnsafePosition("Unusable broker quantity or price.")
    return result


def snapshot(auth: str, pair: str) -> tuple[dict | None, dict]:
    positions = orders._futures_positions(auth)
    book = orders._futures_orders(auth)
    if any(not row.get("pair") for row in positions + book):
        raise UnsafePosition("Incomplete CoinDCX snapshot.")
    matching = [p for p in positions if p["pair"] == pair]
    if len(matching) > 1:
        raise UnsafePosition("Ambiguous futures position.")
    rows = [o for o in book if o["pair"] == pair]
    if any(not o.get("id") or o.get("status") not in (*OPEN, *TERMINAL) for o in rows):
        raise UnsafePosition("Incomplete CoinDCX order book.")
    by_id = {str(o["id"]): o for o in rows}
    if len(by_id) != len(rows):
        raise UnsafePosition("Duplicate orders in CoinDCX snapshot.")
    return matching[0] if matching else None, by_id


def check_prices(data: dict, reference: object) -> None:
    stop, target = number(data["stop_loss"]), number(data["take_profit"])
    low, high = (stop, target) if data["action"] == "BUY" else (target, stop)
    if not low < number(reference) < high:
        raise UnsafePosition("Stop and target must bracket the price for this side.")


def preflight(auth: str, info: Any, data: dict) -> None:
    from broker.coindcx.api.data import _snapshot

    tick = number(info.tick_size)
    if tick <= 0 or any(number(data[key]) % tick for key in LEGS):
        raise UnsafePosition("Use positive, tick-aligned trigger prices.")
    position, book = snapshot(auth, info.brsymbol)
    if position and (
        any(number(position[k]) for k in ("active_pos", "inactive_pos_buy", "inactive_pos_sell"))
        or any(number(position[k + "_trigger"] or 0) for k in LEGS)
    ):
        raise UnsafePosition("An existing position or pending quantity would share protection.")
    if any(row["status"] in OPEN for row in book.values()):
        raise UnsafePosition("Pending orders already exist for this pair.")
    check_prices(data, _snapshot("futures")[info.brsymbol]["ls"])


def entry_fill(entry: dict, data: dict) -> Decimal:
    total = number(entry["total_quantity"])
    remaining = number(entry["remaining_quantity"])
    cancelled = number(entry["cancelled_quantity"])
    filled = total - remaining - cancelled
    if (
        entry["side"] != data["action"].lower()
        or entry["order_type"] not in ("market", "market_order")
        or total != number(data["quantity"])
        or min(remaining, cancelled, filled) < 0
        or (entry["status"] in TERMINAL and remaining)
        or (entry["status"] == "filled" and filled != total)
    ):
        raise UnsafePosition("Inconsistent entry order. Check CoinDCX.")
    return filled


def attach(auth: str, position_id: str, data: dict) -> dict:
    # The position ID scopes both exits to the entire current position. No
    # quantity or independent sell/buy orders, even for a partial fill.
    payload: dict = {"id": position_id}
    for leg, kind in LEGS.items():
        payload[leg] = {"order_type": kind, "stop_price": to_plain_string(data[leg])}
    status, body, _ = private_request(
        "POST",
        "/exchange/v1/derivatives/futures/positions/create_tpsl",
        auth,
        payload,
        clock="order",
        is_order_write=True,
    )
    # HTTP 200 can include a failure for just one leg.
    return body if status == 200 and isinstance(body, dict) else {}


def matches(row: Any, pair: str, leg: str, data: dict) -> bool:
    return (
        isinstance(row, dict)
        and bool(row.get("id"))
        and row.get("stage") == "tpsl_exit"
        and row.get("pair") == pair
        and row.get("side") == ("sell" if data["action"] == "BUY" else "buy")
        and row.get("order_type") == LEGS[leg]
        and number(row.get("stop_price")) == number(data[leg])
    )
