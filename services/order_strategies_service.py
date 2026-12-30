"""Which strategy, or which of OpenAlgo's own pages, sent each order.

The Order Book and the Trade Book ask for it by order id, the only thing a broker's
order and OpenAlgo's record of it have in common. In Live that record is the order's
tag in the strategy book, and an order without one is not known to be OpenAlgo's. In
Sandbox every order is, and carries the strategy itself.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from itertools import batched
from typing import Any, TypedDict

from database import sandbox_db
from database.sandbox_db import SandboxOrders
from database.strategy_book_db import (
    LIVE,
    NO_STRATEGY,
    BookMode,
    StrategyBookUnavailable,
    get_order_tags,
)
from services.openscript_deployment import is_deployment_id
from services.strategy_names import PAGE_NAMES, Holder, strategy_names
from utils.logging import get_logger

logger = get_logger(__name__)

#: SQLite takes a limited number of values in one statement, 999 before 3.32.
_IDS_PER_QUERY = 500

#: Brokers whose trade book numbers a trade by the exchange's order id. 5paisa's
#: TradeBook answer has ExchOrderID and no BrokerOrderId, which is what it returns
#: for an order that is placed.
_TRADES_BY_EXCHANGE_ID = frozenset({"fivepaisa"})


class OrderOrigin(TypedDict):
    """Who sent one order. ``manual`` is as in `position_strategies_service.PositionLeg`."""

    orderid: str
    strategy: str
    name: str
    manual: bool


def order_origins(user_id: str, mode: BookMode, orderids: Collection[str]) -> list[OrderOrigin]:
    """The strategy or page behind each order that OpenAlgo has a record of sending.

    A filter on a name spans the whole book, so two strategies of one name carry their
    ids whatever they trade. A script deployed on several symbols is one strategy.

    Raises:
        StrategyBookUnavailable: the record could not be read.
    """
    sent: dict[str, Holder] = {}
    for asked in batched(orderids, _IDS_PER_QUERY):
        if mode == LIVE:
            tags = get_order_tags(user_id, mode, asked)
            sent.update((orderid, Holder(*tag)) for orderid, tag in tags.items())
        else:
            sent.update(_sandbox_orders(user_id, asked))
    holders = {
        order if is_deployment_id(order.strategy) else Holder(order.strategy, "", "", "")
        for order in sent.values()
    }
    names = strategy_names(user_id, holders, mode)
    return [
        {
            "orderid": orderid,
            "strategy": order.strategy,
            "name": names[order.strategy],
            "manual": order.strategy in PAGE_NAMES,
        }
        for orderid, order in sent.items()
    ]


def _sandbox_orders(user_id: str, orderids: Iterable[str]) -> dict[str, Holder]:
    try:
        rows: list[Any] = (
            sandbox_db.db_session.query(SandboxOrders)
            .filter(SandboxOrders.user_id == user_id, SandboxOrders.orderid.in_(orderids))
            .all()
        )
        return {
            row.orderid: Holder(
                (row.strategy or "").strip() or NO_STRATEGY, row.symbol, row.exchange, row.product
            )
            for row in rows
        }
    except Exception as exc:
        sandbox_db.db_session.rollback()
        logger.exception("Could not read the strategies of sandbox orders")
        raise StrategyBookUnavailable("Could not read the sandbox's orders") from exc


def names_orders_of_trades(broker: str | None, mode: BookMode) -> bool:
    """Whether a trade carries the id its order was placed under."""
    return mode != LIVE or broker not in _TRADES_BY_EXCHANGE_ID
