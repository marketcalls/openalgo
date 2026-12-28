"""Which strategy holds what, for the Positions page.

The broker reports one net position per contract and names no strategy. The
strategy book knows what each strategy bought and sold through OpenAlgo, and this
module turns it into an answer a page can put beside the broker's positions.

It reads only. Where the broker sends no order updates the book sees no fills, so
the day's orders are settled against the order book for the answer alone:
the book itself is fed by order events and nothing else, or a fill could be
counted twice.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, NamedTuple, TypedDict

from database.agent_db import list_user_routines
from database.auth_db import get_auth_token
from database.strategy_book_db import (
    LIVE,
    NO_STRATEGY,
    BookMode,
    StrategyLeg,
    UnfilledOrder,
    get_open_book,
    net_fill,
    new_part,
    position_contract,
    without_speck,
)
from services.agent.routine_keys import is_routine_strategy, strategy_of
from services.openscript_deployment import is_deployment_id, stem
from services.openscript_run_config import all_run_configs
from services.order_update_service import get_order_update_status
from services.orderbook_service import get_orderbook
from services.positionbook_service import get_positionbook
from utils.logging import get_logger

logger = get_logger(__name__)

#: The page of OpenAlgo behind each name its own pages give an order, as a person reads
#: it. Any other name is a strategy's. A page that places orders under a new name adds
#: it here. An order sent without a strategy's name is OpenAlgo's.
PAGE_NAMES = {
    "calendar_arbitrage": "Calendar Arbitrage",
    "chart-trading": "Charts",
    "GTT": "GTT",
    "GTT Modify": "GTT",
    "Holdings": "Holdings",
    "OptionChain": "Option Chain",
    "Scalping": "Scalping",
    "UI Exit Position": "Positions",
    NO_STRATEGY: "OpenAlgo",
}

#: What the Positions page calls a part that is no strategy's: a page's, one that no order
#: of OpenAlgo explains, and one that is not confirmed.
_NOT_A_STRATEGY = frozenset(
    name.lower() for name in (*PAGE_NAMES.values(), "Manual", "Not confirmed")
)

#: Order book statuses of an order that holds nothing beyond what it has filled.
_KNOWN_STATUSES = frozenset({"open", "trigger pending", "rejected", "cancelled"})
_SIDES = {"BUY": 1, "SELL": -1}


class PositionLeg(TypedDict):
    """One strategy's part of one contract's position.

    ``average_price`` None says that OpenAlgo does not know what was paid, so no
    P&L can be worked out from it. ``today_realized_pnl`` is None too when it is not
    known which fill came first. ``manual`` True is a page of OpenAlgo's, which ``name``
    names, and not a strategy. ``confirmed`` False is an order whose fill was not
    seen, or delivery shares that OpenAlgo cannot tell from the holdings: it may hold
    something or nothing.
    """

    symbol: str
    exchange: str
    product: str
    strategy: str
    name: str
    manual: bool
    quantity: float
    average_price: float | None
    today_realized_pnl: float | None
    confirmed: bool


class UndecidedLeg(TypedDict):
    """A leg from before Live and Sandbox were counted apart."""

    strategy: str
    name: str
    symbol: str
    exchange: str
    product: str
    quantity: float


class StrategyPositions(TypedDict):
    """What the strategies hold in one mode."""

    legs: list[PositionLeg]
    undecided: list[UndecidedLeg]


class _Holder(NamedTuple):
    strategy: str
    symbol: str
    exchange: str
    product: str


@dataclass
class _Share:
    quantity: float = 0.0
    average: float | None = 0.0
    realized: float = 0.0
    #: Whether every fill that closed a part had a price, and that part a cost.
    priced: bool = True
    #: When the book took in the last fill of it that it saw.
    booked_at: str = ""
    in_order: bool = True

    def add(self, leg: StrategyLeg) -> None:
        """Take in one of the book's legs. A contract has a second where one names no owner."""
        if leg["quantity"]:
            self.trade(leg["quantity"], leg["average_price"] or None)
        self.realized += leg["today_realized_pnl"]
        self.booked_at = max(self.booked_at, leg["updated_at"] or "")

    def trade(self, signed: float, price: float | None) -> None:
        """Net ``signed`` more in. One unknown price leaves the whole share's P&L unknown."""
        closes = self.quantity * signed < 0
        self.quantity, average, realized = net_fill(
            self.quantity, self.average or 0.0, signed, price or 0.0
        )
        if price is None or self.average is None:
            self.average = None
            self.priced = self.priced and not closes
            return
        self.average = average
        self.realized += realized

    def recover(self, signed: float, price: float | None, placed_at: str, only_added: bool) -> None:
        """Net in a fill the book never saw, of an order placed at ``placed_at``.

        It may have come before the ones booked since. That changes the average price
        and what was realized, unless each of them only added to the position.
        """
        adds = only_added and self.quantity * signed >= 0 and not self.realized
        if placed_at > self.booked_at:
            self.in_order = self.known
        elif not adds:
            self.in_order = False
        self.trade(signed, price)

    @property
    def known(self) -> bool:
        """Whether the figures are right. With nothing held, they are the same in any order.

        A flat share without an average may be the day's part of shares still held.
        """
        return self.in_order or (not self.quantity and self.average is not None)

    @property
    def today_realized(self) -> float | None:
        return self.realized if self.known and self.priced else None


class _Fill(NamedTuple):
    signed: float
    price: float | None
    complete: bool


#: Symbol, exchange and product, as the live position book tells positions apart.
_Contract = tuple[str, str, str]
#: An order, and what the order book says it filled, or None when it says nothing.
_Settled = tuple[UnfilledOrder, _Fill | None]


def strategy_positions(user_id: str, mode: BookMode, broker: str | None) -> StrategyPositions:
    """What each of a user's strategies holds in one mode, by contract.

    It adds up to the position book, so delivery shares count on the day that
    traded them. From the next one on they are holdings.

    Args:
        user_id: The trader, from their session.
        mode: The book to read.
        broker: The broker they are logged in to, whose order book settles the
            orders it sends no updates for.

    Raises:
        StrategyBookUnavailable: The book cannot be read. An empty answer would
            say that no position came from OpenAlgo.
    """
    book = get_open_book(user_id, mode)
    shares: dict[_Holder, _Share] = {}
    for leg in book["legs"]:
        shares.setdefault(_holder(leg), _Share()).add(leg)
    carried = {holder: deepcopy(share) for holder, share in shares.items()}
    for leg in book["legs"]:
        if leg["traded_today"]:
            carried.pop(_holder(leg), None)
    unconfirmed = [_holder(leg) for leg in book["unknown_legs"]]
    if mode == LIVE and book["unfilled_orders"] and not _feed_is_up(user_id):
        unconfirmed += _settle(shares, book["unfilled_orders"], user_id, broker)
    for holder in _closed_earlier(shares, carried, mode):
        del shares[holder]

    # An order without a product, which the sandbox's Close left in books before
    # it was recognised as a close, belongs to no position.
    undecided = [leg for leg in book["undecided_legs"] if leg["product"]]
    names = _names(
        user_id,
        {holder.strategy for holder in [*shares, *unconfirmed]}
        | {leg["strategy"] for leg in undecided},
    )
    return {
        "legs": [_leg(holder, names, share) for holder, share in shares.items() if holder.product]
        + [_leg(holder, names, None) for holder in dict.fromkeys(unconfirmed)],
        "undecided": [
            {
                "strategy": leg["strategy"],
                "name": names[leg["strategy"]],
                "symbol": leg["symbol"],
                "exchange": leg["exchange"],
                "product": leg["product"],
                "quantity": leg["quantity"],
            }
            for leg in undecided
        ],
    }


def _closed_earlier(
    shares: dict[_Holder, _Share], carried: dict[_Holder, _Share], mode: BookMode
) -> list[_Holder]:
    """The pages whose parts of a contract cancelled out before today.

    What was bought from one page and sold from another stays with both in the book.
    The position is closed and what it made is not in today's position book.

    Args:
        shares: What each holder has now.
        carried: What those had that the book saw no trade of today.
        mode: The mode they are in, which tells its contracts apart.
    """
    pages: dict[_Contract, list[_Holder]] = {}
    for holder in shares:
        if holder.strategy in PAGE_NAMES:
            contract = position_contract(holder.symbol, holder.exchange, holder.product, mode)
            pages.setdefault(contract, []).append(holder)
    return [
        holder
        for own in pages.values()
        if all(shares[each] == carried.get(each) for each in own)
        and not without_speck(sum(shares[each].quantity for each in own))
        for holder in own
    ]


def _feed_is_up(user_id: str) -> bool:
    """Whether the broker is telling the book about fills now."""
    return bool(get_order_update_status().get(user_id, {}).get("connected"))


def _holder(row: StrategyLeg | UnfilledOrder) -> _Holder:
    return _Holder(row["strategy"], row["symbol"], row["exchange"], row["product"])


def _contract(holder: _Holder) -> _Contract:
    return position_contract(holder.symbol, holder.exchange, holder.product, LIVE)


def _leg(holder: _Holder, names: dict[str, str], share: _Share | None) -> PositionLeg:
    return {
        "symbol": holder.symbol,
        "exchange": holder.exchange,
        "product": holder.product,
        "strategy": holder.strategy,
        "name": names[holder.strategy],
        "manual": holder.strategy in PAGE_NAMES,
        "quantity": share.quantity if share else 0.0,
        "average_price": share.average if share and share.known else None,
        "today_realized_pnl": share.today_realized if share else 0.0,
        "confirmed": share is not None,
    }


def _settle(
    shares: dict[_Holder, _Share], orders: list[UnfilledOrder], user_id: str, broker: str | None
) -> list[_Holder]:
    """Net into ``shares`` what the order book says of orders the book saw no fill for.

    An order that rested when a Close was pressed may have filled before the Close
    did, and been closed with the rest, or after it, and be open. The order book
    does not say which. If the broker's position is what is left when all of them
    were closed, they were; if not, they are not confirmed.

    Returns:
        Who sent the orders it says nothing about.
    """
    todays = any(order["placed_today"] for order in orders)
    rows = _order_book(user_id, broker) if todays else {}
    fills = [
        (order, _fill_of(rows.get(order["orderid"])) if order["placed_today"] else None)
        for order in orders
    ]
    one_way = _traded_one_way(rows.values())
    doubtful = _beside_a_close(fills)
    if doubtful:
        all_closed = deepcopy(shares)
        _replay(all_closed, fills, {}, one_way)
        left: dict[_Contract, float] = {}
        for holder, share in all_closed.items():
            contract = _contract(holder)
            left[contract] = left.get(contract, 0.0) + share.quantity
        positions = _position_book(user_id, broker)
        doubtful = {
            contract: close
            for contract, close in doubtful.items()
            if positions is None
            or without_speck(positions.get(contract, 0.0) - left.get(contract, 0.0))
        }
    return _replay(shares, fills, doubtful, one_way)


def _traded_one_way(rows: Iterable[dict[str, Any]]) -> set[_Contract]:
    """The contracts that every order of the day only bought, or only sold."""
    sides: dict[_Contract, set[float]] = {}
    for row in rows:
        symbol, exchange = row.get("symbol", ""), row.get("exchange", "")
        contract = position_contract(symbol, exchange, row.get("product", ""), LIVE)
        fill = _fill_of(row)
        if fill is None or fill.signed:
            side = math.copysign(1.0, fill.signed) if fill else 0.0
            sides.setdefault(contract, set()).add(side)
    return {contract for contract, found in sides.items() if len(found) == 1}


def _beside_a_close(fills: list[_Settled]) -> dict[_Contract, int]:
    """The contracts in which an order of today was placed before a Close that filled.

    Returns:
        For each, where in ``fills`` the last such Close is.
    """
    placed: set[_Contract] = set()
    found: dict[_Contract, int] = {}
    for place, (order, fill) in enumerate(fills):
        contract = _contract(_holder(order))
        if order["closes_position"]:
            if fill and fill.signed and contract in placed:
                found[contract] = place
        elif order["placed_today"] and (fill is None or fill.signed):
            placed.add(contract)
    return found


def _replay(
    shares: dict[_Holder, _Share],
    fills: list[_Settled],
    doubtful: dict[_Contract, int],
    one_way: set[_Contract],
) -> list[_Holder]:
    """Net the fills into ``shares`` in the order they were placed.

    What was placed before the Close that ``doubtful`` names is left out of them.

    Returns:
        Whose orders are not confirmed.
    """
    unconfirmed: dict[_Holder, None] = {}
    traded: dict[_Holder, float] = {}
    for place, (order, fill) in enumerate(fills):
        holder = _holder(order)
        contract = _contract(holder)
        if order["closes_position"]:
            if fill and fill.signed:
                _close(shares, order, fill, traded)
            if fill and fill.complete and contract not in doubtful:
                unconfirmed = {key: None for key in unconfirmed if _contract(key) != contract}
        elif fill is None or (fill.signed and place < doubtful.get(contract, -1)):
            unconfirmed[holder] = None
        elif fill.signed:
            share = shares.setdefault(holder, _Share())
            share.recover(fill.signed, fill.price, order["placed_at"], contract in one_way)
            traded[holder] = traded.get(holder, 0.0) + fill.signed
    return list(unconfirmed)


def _close(
    shares: dict[_Holder, _Share], order: UnfilledOrder, fill: _Fill, traded: dict[_Holder, float]
) -> None:
    """End what a Close closed: what the book held then, and what was ``traded`` before it.

    ``traded`` is what the book does not know of, earlier Closes included.

    A price is taken only for as much as the Close filled. A part of one is taken
    only from a strategy that had the position alone, as the book does.
    """
    contract = _contract(_holder(order))
    filled, price = new_part(
        order["booked_quantity"], order["booked_notional"], abs(fill.signed), fill.price or 0.0
    )
    recorded = {
        holder: order["to_end"].get((holder.strategy, holder.product), 0.0)
        for holder in shares
        if _contract(holder) == contract
    }
    pressed = {
        holder: without_speck(part + traded.get(holder, 0.0)) for holder, part in recorded.items()
    }
    held = {holder.strategy for holder, part in pressed.items() if part}
    held |= {strategy for (strategy, _product), part in order["to_end"].items() if not part}
    if not fill.complete and len(held) != 1:
        return
    unspent = filled
    ending = []
    for holder, part in pressed.items():
        share = shares[holder]
        ended = _within(part, share.quantity)
        if fill.complete:
            known = _within(recorded[holder], ended)
        else:
            known = ended = _within(-math.copysign(unspent, fill.signed), ended)
            unspent = without_speck(unspent - abs(ended))
        traded[holder] = traded.get(holder, 0.0) - ended
        ending.append((share, known, without_speck(ended - known)))
    booked = abs(sum(known for _share, known, _rest in ending))
    everything = abs(sum(known + rest for _share, known, rest in ending))
    for share, known, rest in ending:
        for ended, total in ((known, min(booked, everything)), (rest, everything)):
            if ended:
                covered = price if price and without_speck(total - filled) <= 0 else None
                share.recover(-ended, covered, order["placed_at"], only_added=False)


def _within(wanted: float, held: float) -> float:
    """As much of ``wanted`` as is held on the same side."""
    return min(wanted, held, key=abs) if wanted * held > 0 else 0.0


def _position_book(user_id: str, broker: str | None) -> dict[_Contract, float] | None:
    """The live net positions by contract; None when they cannot be read."""
    auth_token = get_auth_token(user_id)
    if not auth_token or not broker:
        return None
    ok, answer, _status = get_positionbook(auth_token=auth_token, broker=broker)
    if not ok:
        logger.warning(f"Strategy positions: no positions to check by: {answer.get('message')}")
        return None
    positions: dict[_Contract, float] = {}
    try:
        for row in answer.get("data") or []:
            contract = position_contract(row["symbol"], row["exchange"], row["product"], LIVE)
            positions[contract] = positions.get(contract, 0.0) + float(row["quantity"] or 0)
    except (KeyError, TypeError, ValueError):
        logger.warning("Strategy positions: a position the broker listed cannot be read")
        return None
    return positions


def _order_book(user_id: str, broker: str | None) -> dict[str, dict[str, Any]]:
    """The live order book by order id; empty when it cannot be read."""
    auth_token = get_auth_token(user_id)
    if not auth_token or not broker:
        return {}
    ok, answer, _status = get_orderbook(auth_token=auth_token, broker=broker)
    if not ok:
        logger.warning(f"Strategy positions: no order book to settle by: {answer.get('message')}")
        return {}
    rows = (answer.get("data") or {}).get("orders") or []
    return {str(row.get("orderid")): row for row in rows if isinstance(row, dict)}


def _fill_of(row: dict[str, Any] | None) -> _Fill | None:
    """What an order in the order book has filled; None when the book does not say."""
    if row is None:
        return None
    status = str(row.get("order_status") or "").strip().lower()
    complete = status == "complete"
    filled = _number(row.get("filled_quantity")) or (
        _number(row.get("quantity")) if complete else 0.0
    )
    if filled:
        side = _SIDES.get(str(row.get("action") or "").strip().upper())
        price = _number(row.get("average_price")) or None
        return _Fill(side * filled, price, complete) if side else None
    return _Fill(0.0, None, complete=False) if status in _KNOWN_STATUSES else None


def _number(value: Any) -> float:
    try:
        return abs(float(value or 0))
    except (TypeError, ValueError):
        return 0.0


def _names(user_id: str, strategies: Iterable[str]) -> dict[str, str]:
    """What a person calls each strategy: its own name, or what its id stands for.

    A strategy that is called what a page is, or "Manual", says that it is a strategy.
    """
    names = {strategy: strategy for strategy in strategies}
    if any(is_deployment_id(strategy) for strategy in names):
        for deployment, saved in all_run_configs().items():
            if deployment in names and saved["script"]:
                interval = f" ({saved['interval']})" if saved["interval"] else ""
                names[deployment] = f"{stem(saved['script'])}{interval}"
    if any(is_routine_strategy(strategy) for strategy in names):
        for routine in list_user_routines(user_id) or []:
            if strategy_of(routine["id"]) in names:
                names[strategy_of(routine["id"])] = routine["name"]
    return {strategy: _own_name(strategy, name) for strategy, name in names.items()}


def _own_name(strategy: str, name: str) -> str:
    if strategy in PAGE_NAMES:
        return PAGE_NAMES[strategy]
    return f'"{name}" (strategy)' if name.strip().lower() in _NOT_A_STRATEGY else name
