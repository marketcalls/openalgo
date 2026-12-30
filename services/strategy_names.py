"""What a person calls the strategy, or the page of OpenAlgo, an order came from.

An order carries a tag: a strategy's name, an id that stands for one, or the name one
of OpenAlgo's own pages gives its orders. Positions, Order Book and Trade Book show
the same words for it, with the id behind a name that two strategies there share.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import NamedTuple

from database.agent_db import list_user_routines
from database.strategy_book_db import NO_STRATEGY, BookMode, position_contract
from services.agent.routine_keys import is_routine_strategy, strategy_of
from services.openscript_deployment import is_deployment_id, stem
from services.openscript_run_config import all_run_configs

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
    "AUTO_SQUARE_OFF": "Square-off",
    NO_STRATEGY: "OpenAlgo",
}

#: What the pages call a part that is no strategy's: a page's, one that no order
#: of OpenAlgo explains, and one that is not confirmed.
_NOT_A_STRATEGY = frozenset(
    name.lower() for name in (*PAGE_NAMES.values(), "Manual", "Not confirmed")
)


class Holder(NamedTuple):
    """A strategy, or a page, in one contract."""

    strategy: str
    symbol: str
    exchange: str
    product: str


def strategy_names(user_id: str, holders: Iterable[Holder], mode: BookMode) -> dict[str, str]:
    """What a person reads for each strategy among ``holders``, and for each page.

    Two strategies of one name in one contract carry their ids, because a page tells
    those who traded it apart by name.
    """
    holders = list(holders)
    names = _names(user_id, {holder.strategy for holder in holders} | PAGE_NAMES.keys())
    return _told_apart(names, holders, mode)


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


def _told_apart(names: dict[str, str], holders: list[Holder], mode: BookMode) -> dict[str, str]:
    """The names, with its id behind one that two strategies on a contract have.

    A page tells the holders of a contract apart by name.
    """
    called: dict[tuple[tuple[str, str, str], str], set[str]] = {}
    for holder in holders:
        if holder.strategy not in PAGE_NAMES:
            contract = position_contract(holder.symbol, holder.exchange, holder.product, mode)
            key = (contract, names[holder.strategy])
            called.setdefault(key, set()).add(holder.strategy)
    alike = {each for strategies in called.values() if len(strategies) > 1 for each in strategies}
    return {
        strategy: f"{name} ({strategy})" if strategy in alike and strategy != name else name
        for strategy, name in names.items()
    }


def _own_name(strategy: str, name: str) -> str:
    if strategy in PAGE_NAMES:
        return PAGE_NAMES[strategy]
    return f'"{name}" (strategy)' if name.strip().lower() in _NOT_A_STRATEGY else name
