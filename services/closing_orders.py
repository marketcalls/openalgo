"""The orders a broker plugin places when it closes every position.

A plugin's ``close_all_positions`` answers no order ids. Most plugins send an order
for each position through their module's own ``place_order_api(order, auth)``, which
returns the id as its third value. Fyers, CoinDCX, Paytm and Pocketful close in
another way, and their orders stay unknown.
"""

from __future__ import annotations

import copy
import importlib
from collections.abc import Callable, Mapping
from types import FunctionType
from typing import Any, NamedTuple

from utils.logging import get_logger

logger = get_logger(__name__)

type CloseAll = Callable[[str, str], tuple[Any, int]]
type Note = Callable[[str, Mapping[str, Any]], None]


class Contract(NamedTuple):
    """What a position is in, as OpenAlgo's own position book names it."""

    symbol: str
    exchange: str
    product: str


def noting_orders(close_all: CloseAll, note: Note) -> CloseAll:
    """``close_all``, which also gives ``note`` the id of each order once it is placed.

    It is the same code with a ``place_order_api`` of its own. The plugin's module is
    left as it is, so an order somebody else places meanwhile is not noted. ``note``
    gets the order as the plugin wrote it, and must not take long: the next position
    is closed after it.
    """
    if not isinstance(close_all, FunctionType):
        return close_all
    place = close_all.__globals__.get("place_order_api")
    if place is None:
        return close_all

    def place_and_note(order: Any, auth: str) -> Any:
        as_written = copy.copy(order)
        answer = place(order, auth)
        try:
            if answer[2]:
                note(str(answer[2]), as_written)
        except Exception:
            logger.exception("Could not note an order that closes a position")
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


def contract_closed_by(order: Mapping[str, Any], broker: str) -> Contract | None:
    """The contract a noted order closes the position in, or None when it cannot be told.

    The XTS plugins and IIFL Capital write the order in the broker's terms. Their own
    reader of the position book says what those are here.
    """
    if "symbol" in order:
        named = order
    else:
        if "exchangeInstrumentID" in order:
            token = str(order["exchangeInstrumentID"])
            position = {
                "ExchangeInstrumentId": token,
                "ExchangeInstrumentID": token,
                "ExchangeSegment": order["exchangeSegment"],
                "ProductType": order["productType"],
            }
            book: Any = {"positionList": [position]}
        else:
            book = [dict(order)]
        reader = importlib.import_module(f"broker.{broker}.mapping.order_data")
        (named,) = reader.transform_positions_data(book)
    contract = Contract(*(str(named.get(part) or "") for part in Contract._fields))
    return contract if all(contract) else None
