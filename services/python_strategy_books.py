"""What each hosted Python strategy holds, has made and has resting at the broker.

The host passes every script its own name as ``STRATEGY_NAME``, and a script that
sends that name as ``strategy`` on its orders is already kept apart from the rest
of the account by ``database/strategy_book_db.py``. This joins that book to the
order, trade and position books, so no script has to report anything.

Nothing here places, changes or cancels an order. The books are read the way the
Positions, Orderbook and Tradebook pages read them, so in Sandbox a position read
also marks its positions and settles expired ones, as opening those pages does.

Everything is of one mode, Live or Sandbox: the one the account's books answered
from, which follows the platform's switch as a script's orders do. A leg from
before the strategy book kept the two apart counts in both, as it does in the
book's other figures, until the trader says on the Positions page which it was.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import datetime
from typing import Any

import pytz

from database.strategy_book_db import (
    LIVE,
    SANDBOX,
    BookMode,
    StrategyBookUnavailable,
    get_counted_legs,
    get_order_strategies,
)
from database.token_db import get_symbol_info
from services.strategy_pnl_service import pnl_from_book
from utils.logging import get_logger

logger = get_logger(__name__)

_WORKING = {"open", "trigger pending"}
_EXIT_KINDS = {"SL": "stop", "SL-M": "stop", "LIMIT": "limit"}
_FLAT = 1e-9
IST = pytz.timezone("Asia/Kolkata")
_EXPIRY = re.compile(r"\d{2}[A-Z]{3}\d{2}")

Row = dict[str, Any]
Contract = tuple[str, str, str]


class BooksUnavailable(RuntimeError):
    """A book could not be read. The message is written for the trader."""


def summary(names: set[str], api_key: str, user_id: str) -> dict[str, Row]:
    """Today's profit and the open legs of every named strategy."""
    legs = _legs_of_each_mode(user_id)
    mode, (positions,) = _account(api_key, _positions)
    return {name: _figures(name, legs[mode], positions) for name in names}


def detail(name: str, api_key: str, user_id: str) -> Row:
    """One strategy's profit, legs, orders and trades."""
    all_legs = _legs_of_each_mode(user_id)
    mode, (positions, orders, trades) = _account(api_key, _positions, _orders, _trades)
    _own_legs, undecided = _strategy_legs(mode, user_id, name)
    try:
        placed_by = get_order_strategies(
            [_text(row.get("orderid")) for row in [*orders, *trades]], user_id, mode
        )
    except StrategyBookUnavailable as exc:
        raise _book_unreadable() from exc

    own_orders = [row for row in orders if placed_by.get(_text(row.get("orderid"))) == name]
    own_trades = [row for row in trades if placed_by.get(_text(row.get("orderid"))) == name]
    traded_today = {_contract(row) for row in own_trades}

    figures = _figures(name, all_legs[mode], positions)
    figures["legs"] = [
        {**leg, "working_exits": _working_exits(leg, own_orders)}
        for leg in figures["legs"]
        if leg["quantity"] or leg["today_realized"] or _contract(leg) in traded_today
    ]
    return {
        **figures,
        "mode": mode,
        "undecided_legs": undecided,
        "orders": own_orders,
        "trades": own_trades,
    }


def _figures(name: str, all_legs: list[Row], positions: list[Row]) -> Row:
    """A strategy's profit, with every leg checked against what the broker holds.

    The broker keeps one position per contract however many strategies trade it,
    so the check is on the total of every strategy's book. The broker holding more
    is a trade placed by hand and says nothing about a strategy. The book claiming
    more means a closing trade never reached it: a position closed by hand or by
    expiry, or an order update that was missed. A leg of which nothing is left is
    not valued, because that would report profit on something that is gone.
    """
    held: dict[Contract, float] = {}
    for row in positions:
        held[_contract(row)] = held.get(_contract(row), 0.0) + _number(row.get("quantity"))
    booked: dict[Contract, float] = {}
    for leg in all_legs:
        booked[_contract(leg)] = booked.get(_contract(leg), 0.0) + _number(leg.get("quantity"))

    # A position row without a price would otherwise value the leg at zero.
    priced = [
        {**row, "ltp": price}
        for row in positions
        if (price := _number(row.get("ltp")) or _number(row.get("last_price"))) > 0
    ]
    legs = []
    for leg in pnl_from_book(all_legs, priced, strategy=name)["legs"]:
        contract = _contract(leg)
        broker = held.get(contract, 0.0)
        overclaimed = bool(leg["quantity"]) and _claims_more(booked[contract], broker)
        gone = overclaimed and abs(broker) <= _FLAT
        listed = get_symbol_info(leg["symbol"], leg["exchange"])
        if gone and not leg["today_realized"] and _expired(leg["symbol"]):
            continue
        # What one unit of quantity is worth: 0.01 ETH on a crypto contract, else 1.
        multiplier = _number(getattr(listed, "contract_value", None))
        if not multiplier and leg["exchange"] != "CRYPTO":
            multiplier = 1.0
        if gone or not multiplier:
            leg = {**leg, "ltp": None, "unrealized": 0.0}
        legs.append(
            {
                **leg,
                "unrealized": leg["unrealized"] * multiplier,
                "today_realized": leg["today_realized"] * multiplier,
                "multiplier": multiplier,
                "closed_at_broker": gone,
                "broker_quantity": broker if overclaimed and not gone else None,
            }
        )

    unrealized = round(sum(leg["unrealized"] for leg in legs), 2)
    today_realized = round(sum(leg["today_realized"] for leg in legs), 2)
    return {
        "today_realized": today_realized,
        "unrealized": unrealized,
        "today_total": round(today_realized + unrealized, 2),
        "open_legs": sum(bool(leg["quantity"]) and not leg["closed_at_broker"] for leg in legs),
        "unpriced_legs": sum(
            not leg["multiplier"]
            or (bool(leg["quantity"]) and not leg["closed_at_broker"] and leg["ltp"] is None)
            for leg in legs
        ),
        "unmatched_legs": sum(
            leg["closed_at_broker"] or leg["broker_quantity"] is not None for leg in legs
        ),
        "legs": legs,
    }


def _claims_more(booked: float, held: float) -> bool:
    """Whether the strategies together claim a position the broker does not hold."""
    if abs(booked) <= _FLAT:
        return False
    return booked * held <= 0 or abs(booked) - abs(held) > _FLAT


def _expired(symbol: str) -> bool:
    """Whether the date in a derivative's symbol, 29DEC26 in NIFTY29DEC2625400CE, is past."""
    found = _EXPIRY.search(symbol)
    try:
        expiry = datetime.strptime(found.group(), "%d%b%y") if found else None
    except ValueError:
        return False
    return expiry is not None and expiry.date() < datetime.now(IST).date()


def _working_exits(leg: Row, orders: list[Row]) -> list[Row]:
    """This strategy's resting stop and limit orders that would close the leg."""
    if not leg["quantity"] or leg["closed_at_broker"]:
        return []
    closing = "SELL" if leg["quantity"] > 0 else "BUY"
    return [
        {
            "orderid": _text(row.get("orderid")),
            "kind": _EXIT_KINDS[_text(row.get("pricetype")).upper()],
            "trigger_price": _number(row.get("trigger_price")),
            "price": _number(row.get("price")),
            "quantity": _number(row.get("quantity")) - _number(row.get("filled_quantity")),
        }
        for row in orders
        if _contract(row) == _contract(leg)
        and _text(row.get("action")).upper() == closing
        and _text(row.get("order_status")).lower() in _WORKING
        and _text(row.get("pricetype")).upper() in _EXIT_KINDS
    ]


def _legs_of_each_mode(user_id: str) -> dict[BookMode, list[Row]]:
    """Every strategy's legs by mode, read before the account's books.

    Which mode is wanted is known only once the account has answered. A leg opened
    in between is then missing for one read; read afterwards, it would be there
    without its position and be reported as closed outside the strategy.
    """
    return {mode: _strategy_legs(mode, user_id)[0] for mode in (LIVE, SANDBOX)}


def _strategy_legs(
    mode: BookMode, user_id: str, strategy: str | None = None
) -> tuple[list[Row], int]:
    """The legs that count in this mode, and how many may be the other mode's."""
    try:
        legs, undecided = get_counted_legs(mode, user_id=user_id, strategy=strategy)
        return [dict(leg) for leg in legs], undecided
    except StrategyBookUnavailable as exc:
        raise _book_unreadable() from exc


def _book_unreadable() -> BooksUnavailable:
    return BooksUnavailable(
        "OpenAlgo could not read its strategy book. Reload this page, and restart "
        "OpenAlgo if it happens again."
    )


def _account(
    api_key: str, *reads: Callable[[str], tuple[list[Row], bool]]
) -> tuple[BookMode, list[list[Row]]]:
    """Several account books and their mode, refused unless all came from the same one."""
    books = [read(api_key) for read in reads]
    if len({sandbox for _rows, sandbox in books}) > 1:
        raise BooksUnavailable(
            "Live and Sandbox were switched while this was being read. It will be read again."
        )
    mode: BookMode = SANDBOX if books[0][1] else LIVE
    return mode, [rows for rows, _sandbox in books]


def _positions(api_key: str) -> tuple[list[Row], bool]:
    from services.positionbook_service import get_positionbook

    return _read(get_positionbook, api_key, "positions")


def _orders(api_key: str) -> tuple[list[Row], bool]:
    from services.orderbook_service import get_orderbook

    return _read(get_orderbook, api_key, "orders")


def _trades(api_key: str) -> tuple[list[Row], bool]:
    from services.tradebook_service import get_tradebook

    return _read(get_tradebook, api_key, "trades")


def _read(
    get: Callable[..., tuple[bool, Row, int]], api_key: str, what: str
) -> tuple[list[Row], bool]:
    """One account book's rows, and whether the Sandbox answered.

    An unreadable book is refused, never shown as empty.
    """
    ok, response, _status = get(api_key=api_key)
    data = response.get("data") if ok else None
    # The order book nests its rows beside its statistics; the others are the rows.
    rows = data.get("orders") if isinstance(data, dict) else data
    if not isinstance(rows, list):
        logger.error("Could not read the account's %s: %s", what, response.get("message"))
        raise BooksUnavailable(
            f"Your broker did not send the account's {what}. Check that you are logged in "
            "to your broker; this page tries again on its own."
        )
    return rows, response.get("mode") == "analyze"


def _contract(row: Row) -> Contract:
    return _text(row.get("symbol")), _text(row.get("exchange")), _text(row.get("product"))


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _number(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0
