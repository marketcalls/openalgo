"""How much a stop may still sell when an earlier exit only partly went out.

A stop that breaches closes the whole open position. When that is more than the
exchange takes in one order it goes out as several, and some can be accepted
while others are refused. The stop then stays and tries again, and this module
decides the quantity.

An accepted order that has not filled still shows in the position, and a
position book can be a moment behind a fill, so the open quantity alone would
sell the same shares twice. Two limits hold together, whichever is lower:

* **Orders.** What was open when the exit started, less every order that filled
  or still can, and less every order whose answer was lost. This one does not
  read the position, so a late position book cannot raise it.
* **Books.** What is open now, less what this exit's own orders can still fill.

The order book must be read before the position. An order that fills between the
two reads then counts against both, which sells too little and never too much.

An order whose answer was lost may be live, and nothing in an order book proves
that it is not, because many brokers answer a failed read with an empty book.
Its quantity is never sent again until the position shows it closed.
"""

from __future__ import annotations

import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import Any

from services.strategy_module.session import IST, session_day
from utils.httpx_client import UNANSWERED_ORDER_MESSAGE

#: Shortest time a record holds a stop back, for a market that trades through
#: the end of the session.
_RECORD_MIN_AGE_SECONDS = 60.0

_COMPLETE = "complete"
_REJECTED = "rejected"
_OVER = (_COMPLETE, _REJECTED, "cancelled", "canceled")
_CHECK_YOURSELF = (
    "Check your order book and positions, and close what is left yourself if this stays."
)


@dataclass(frozen=True)
class SentOrder:
    """An exit order the broker accepted."""

    orderid: str
    quantity: int


@dataclass(frozen=True)
class ExitResult:
    """What one attempt left at the broker.

    Attributes:
        orders: The orders it accepted.
        unanswered: The quantity it may hold without having said so.
    """

    orders: tuple[SentOrder, ...] = ()
    unanswered: int = 0

    @property
    def nothing_sent(self) -> bool:
        """Whether the broker holds nothing from this attempt."""
        return not self.orders and not self.unanswered


@dataclass(frozen=True)
class ExitRecord:
    """What an exit that is not finished has sent.

    Attributes:
        action: BUY or SELL, the side that closes the position.
        opened: The quantity that was open when the exit started.
        orders: The orders the broker accepted.
        unanswered: The quantity sent whose answer was lost.
        sent_at: When the last order went out, in epoch seconds.
    """

    action: str
    opened: int
    orders: tuple[SentOrder, ...] = ()
    unanswered: int = 0
    sent_at: float = field(default_factory=lambda: time.time())

    @property
    def expired(self) -> bool:
        """Whether its trading session is over, and its orders with it.

        The next session's order book no longer lists them, and an order an
        Indian exchange did not fill is gone by then.
        """
        now = time.time()
        return now - self.sent_at > _RECORD_MIN_AGE_SECONDS and _session(now) != _session(
            self.sent_at
        )

    def with_result(self, result: ExitResult) -> ExitRecord:
        """This record with another attempt's orders added."""
        return replace(
            self,
            orders=self.orders + result.orders,
            unanswered=self.unanswered + result.unanswered,
            sent_at=time.time(),
        )

    def to_dict(self) -> dict[str, Any]:
        """As stored, plain JSON types only."""
        return {
            "action": self.action,
            "opened": self.opened,
            "orders": [[order.orderid, order.quantity] for order in self.orders],
            "unanswered": self.unanswered,
            "sent_at": self.sent_at,
        }

    @classmethod
    def from_dict(cls, stored: Mapping[str, Any]) -> ExitRecord:
        """The record ``to_dict`` stored."""
        return cls(
            action=str(stored["action"]),
            opened=int(stored["opened"]),
            orders=tuple(SentOrder(str(i), int(q)) for i, q in stored["orders"]),
            unanswered=int(stored["unanswered"]),
            sent_at=float(stored["sent_at"]),
        )


@dataclass(frozen=True)
class ExitPlan:
    """What an attempt may do.

    Attributes:
        quantity: What to send now. 0 sends nothing.
        working: What this exit's earlier orders can still fill.
        record: The record to add this attempt to, or None when the position
            accounts for every earlier order and the exit starts afresh.
        finished: Whether every earlier order is known to be over.
        reason: Why less than the open quantity may be sent, for the trader.
    """

    quantity: int
    working: int = 0
    record: ExitRecord | None = None
    finished: bool = False
    reason: str = ""


def read_result(response: Any, quantity: int, doubtful: int = 0) -> ExitResult:
    """Read what an exit left at the broker.

    An answer without an order number is a refusal: some brokers send one with
    HTTP 200, and their plugin then finds no order in it.

    Args:
        response: The body ``_reducing_exit`` answered with.
        quantity: The quantity asked for, when the body does not list orders.
        doubtful: How many writes may have arrived without a proper answer. More
            than the body names means any refusal in it may be one of them.
    """
    body = response if isinstance(response, dict) else {}
    children = body.get("results")
    if not isinstance(children, list):
        children = [{**body, "quantity": quantity}]
    named = sum(child.get("message") == UNANSWERED_ORDER_MESSAGE for child in children)
    orders: list[SentOrder] = []
    unanswered = 0
    for child in children:
        child_quantity = _whole(child.get("quantity"))
        if child.get("status") == "success" and child.get("orderid"):
            orders.append(SentOrder(str(child["orderid"]), child_quantity))
        elif (
            child.get("message") == UNANSWERED_ORDER_MESSAGE
            or child.get("pending_order_id")
            or doubtful > named
        ):
            unanswered += child_quantity
    return ExitResult(tuple(orders), unanswered)


def plan_retry(
    record: ExitRecord,
    order_book: Iterable[Mapping[str, Any]],
    open_quantity: int,
    position_is_current: bool = False,
) -> ExitPlan:
    """Decide what a retry may send.

    Args:
        record: What the earlier attempts sent.
        order_book: The order book rows, read before the position.
        open_quantity: What is open now, without a sign.
        position_is_current: Whether the position book has had time to show
            every fill since the last of the earlier orders finished.
    """
    rows = {str(row.get("orderid")): row for row in order_book}
    working = closed_or_working = 0
    for order in record.orders:
        row = rows.get(order.orderid)
        if row is None:
            return ExitPlan(
                0,
                record=record,
                reason=f"Exit order {order.orderid} was accepted and is not in your order "
                f"book. {_CHECK_YOURSELF}",
            )
        if _status(row) in _OVER:
            closed_or_working += _filled(row, order.quantity)
        else:
            closed_or_working += order.quantity
            working += max(order.quantity - _whole(row.get("filled_quantity")), 0)

    allowed = record.opened - closed_or_working - record.unanswered
    finished = not working
    if finished and (open_quantity <= allowed or (position_is_current and not record.unanswered)):
        return ExitPlan(open_quantity, finished=True)
    quantity = max(min(open_quantity - working, allowed), 0)
    return ExitPlan(
        quantity, working, record, finished, _why(quantity, open_quantity, working, record)
    )


def _why(quantity: int, open_quantity: int, working: int, record: ExitRecord) -> str:
    if quantity >= open_quantity:
        return ""
    if record.unanswered:
        return (
            f"An exit order for {record.unanswered} was sent and its answer was lost, so it "
            f"may have been placed. OpenAlgo does not send that part again. {_CHECK_YOURSELF}"
        )
    if working:
        return f"Exit orders for {working} are still open in your order book."
    return "Your position does not show the exit orders that filled yet."


def _session(moment: float) -> date:
    return session_day(datetime.fromtimestamp(moment, IST))


def _whole(value: Any) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def _status(row: Mapping[str, Any]) -> str:
    return str(row.get("order_status") or "").strip().lower()


def _filled(row: Mapping[str, Any], quantity: int) -> int:
    """How much of a finished order closed the position, never too little.

    Not every broker reports the filled part of a cancelled order. One that
    does not is taken as filled in full until the position shows otherwise.
    """
    if _status(row) == _COMPLETE:
        return quantity
    if row.get("filled_quantity") is not None:
        return _whole(row["filled_quantity"])
    return 0 if _status(row) == _REJECTED else quantity
