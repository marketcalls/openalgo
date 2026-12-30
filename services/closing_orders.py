"""The orders a broker plugin places when it closes every position.

A plugin's ``close_all_positions`` answers no order ids. Most plugins send an order
for each position through their module's own ``place_order_api(order, auth)``, which
returns the id as its third value. Fyers, CoinDCX, Paytm and Pocketful close in
another way, and their orders stay unknown.
"""

from __future__ import annotations

from collections.abc import Callable
from types import FunctionType
from typing import Any, TypedDict

from utils.logging import get_logger

logger = get_logger(__name__)

type CloseAll = Callable[[str, str], tuple[Any, int]]


class ClosingOrder(TypedDict):
    """An order that closes the whole position in one contract."""

    orderid: str
    symbol: str
    exchange: str
    product: str


def noting_orders(close_all: CloseAll, placed: list[ClosingOrder]) -> CloseAll:
    """``close_all``, which also adds each order it places to ``placed``.

    It is the same code with a ``place_order_api`` of its own. The plugin's module is
    left as it is, so an order somebody else places meanwhile is not noted.
    """
    if not isinstance(close_all, FunctionType):
        return close_all
    place = close_all.__globals__.get("place_order_api")
    if place is None:
        return close_all

    def place_and_note(order: dict[str, Any], auth: str) -> Any:
        closes = dict(order)
        answer = place(order, auth)
        _note(closes, answer, placed)
        return answer

    same = FunctionType(
        close_all.__code__,
        {**close_all.__globals__, "place_order_api": place_and_note},
        close_all.__name__,
        close_all.__defaults__,
        close_all.__closure__,
    )
    same.__kwdefaults__ = close_all.__kwdefaults__
    return same


def _note(order: dict[str, Any], answer: Any, placed: list[ClosingOrder]) -> None:
    """Add an order the broker took. The positions after it are closed whatever happens here."""
    try:
        orderid = answer[2]
        if orderid:
            placed.append(
                {
                    "orderid": str(orderid),
                    "symbol": str(order["symbol"]),
                    "exchange": str(order["exchange"]),
                    "product": str(order["product"]),
                }
            )
    except Exception:
        logger.exception("Could not note an order that closes a position")
