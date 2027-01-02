"""Closing a scalping position, for a stop that fires and for the trader's Close.

An exit above the exchange's freeze limit goes out as several orders, and some
can be accepted while others are refused or get no clear answer. The rule is
that no part is ever sent twice: only a part that was refused may go again,
because only then is nothing at the broker. A position read can lower what is
sent and never raise it.
"""

from __future__ import annotations

import json
import sys
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from typing import NamedTuple

from utils.db_sessions import session_cleanup
from utils.httpx_client import watch_for_answers
from utils.logging import get_logger
from utils.order_outcome import (
    OrderOutcome,
    Outcome,
    failed_position_read,
    watch_order_outcomes,
)

logger = get_logger(__name__)

#: Longest a Close waits for the position book. A broker that hangs holds a read
#: for minutes, and while a Close is under way no stop of its positions sends.
CLOSE_READ_SEC = 5.0

#: Outcomes that prove there is nothing at the broker.
NOT_THERE = (Outcome.REFUSED, Outcome.NOT_SENT)

#: (api_key, auth_token, broker), as the services take them.
Auth = tuple[str, str | None, str | None]


class Leg(NamedTuple):
    """One position of the account."""

    symbol: str
    exchange: str
    product: str


CLOSE_THE_REST = "Check the order book, and close what is left yourself."
ARM_AGAIN = (
    "The stop sends nothing more by itself. Check the order book, then press Close or Arm "
    "again. If the price is beyond the stop, Arm again closes the position at once."
)
#: A try that reads a late position book would sell what was closed elsewhere.
REMOVE_IT_FIRST = "If you close it in your broker's app, remove the stop here first."


def _total(orders: Sequence[OrderOutcome], *outcomes: Outcome) -> int:
    """The quantity of the orders, or of those among them with one of ``outcomes``."""
    return sum(order.quantity for order in orders if not outcomes or order.outcome in outcomes)


@dataclass(frozen=True)
class ExitAnswer:
    """What became of one attempt to close a position.

    Attributes:
        orders: Every order of it, in the order they were sent.
        response: What the order service answered with.
        status_code: Its HTTP status.
        queued: It waits for the trader's approval in Semi-Auto mode.
        advice: What the trader is told to do about an order that did not go out.
    """

    orders: tuple[OrderOutcome, ...]
    response: dict
    status_code: int
    queued: bool = False
    advice: str = CLOSE_THE_REST

    @property
    def complete(self) -> bool:
        return self.queued or self.accepted

    @property
    def accepted(self) -> bool:
        """Whether the broker took every order. One that waits for approval is not taken."""
        return not self.queued and len(self.of(Outcome.ACCEPTED)) == len(self.orders)

    @property
    def has_sent(self) -> bool:
        """Whether anything was sent, or waits for approval."""
        return self.queued or bool(self.orders)

    @property
    def is_shown_in_analyze(self) -> bool:
        """Whether Analyze mode shows this answer by itself: the sandbox refused the order.

        A split order is shown as placed there, whatever became of its parts.
        """
        return self.response.get("mode") == "analyze" and self.response.get("status") == "error"

    @property
    def all_refused(self) -> bool:
        return not self.queued and not self.of(Outcome.ACCEPTED, Outcome.UNKNOWN)

    def of(self, *outcomes: Outcome) -> tuple[OrderOutcome, ...]:
        return tuple(order for order in self.orders if order.outcome in outcomes)

    def for_trader(self, symbol: str) -> tuple[bool, dict, int]:
        """(success, body, HTTP status), a success only when every order was accepted."""
        if self.complete:
            return True, self.response, self.status_code
        if self.all_refused and self.response.get("status") == "error":
            return False, self.response, self.status_code
        message = f"{symbol}: {describe(self.orders)} {self.advice}"
        return False, {**self.response, "status": "error", "message": message}, 502


@dataclass(frozen=True)
class StopExit:
    """What an unfinished exit of a stop has sent, and what may still go.

    Attributes:
        action: BUY or SELL, the side that closes the position.
        gone: Orders accepted, or whose outcome is unknown. Never sent again.
        refused: Orders the broker does not have, refused or held back, which may
            be sent again.
        sending: Quantities on their way, with no answer yet.
        added: How much the position has grown beyond what this exit covers.
        problem: Why the last try could not send anything, or empty.
        failures: Tries in a row that closed nothing.
        failing_since: ``time.monotonic()`` of the first of them.
        told: The :attr:`news` the trader was last told.
        told_to_wait: The trader has heard that the broker does not answer. Told
            once for each exit, and not saved.
        close_message: What the trader's own Close ended with, when it did not
            finish. The stop then sends nothing more.
        repeated: How much the trader's Close has sent again that had no clear
            answer before, so that it may be closed twice.
    """

    action: str
    gone: tuple[OrderOutcome, ...] = ()
    refused: tuple[OrderOutcome, ...] = ()
    sending: tuple[int | float, ...] = ()
    added: int | float = 0
    problem: str = ""
    failures: int = 0
    failing_since: float = 0.0
    told: str = ""
    told_to_wait: bool = False
    close_message: str = ""
    repeated: int = 0

    @property
    def unknown(self) -> tuple[OrderOutcome, ...]:
        return tuple(order for order in self.gone if order.outcome is Outcome.UNKNOWN)

    @property
    def accepted(self) -> int:
        return _total(self.gone, Outcome.ACCEPTED)

    @property
    def stopped(self) -> bool:
        """Whether nothing more may be sent, so the trader has to look."""
        return bool(self.close_message or (self.unknown and not self.refused and not self.sending))

    @property
    def state(self) -> str:
        if self.stopped:
            return "needs_you"
        if self.unknown:
            return "needs_you_retrying"
        return "retrying" if self.refused or self.problem else ""

    @property
    def covered(self) -> int:
        """The quantity this exit set out to close. It never closes more."""
        return _total(self.gone + self.refused) + sum(self.sending)

    @property
    def news(self) -> str:
        """What the trader is told about once, and again when it changes."""
        extra = [name for name in ("added", "repeated") if getattr(self, name)]
        return " ".join([self.state, str(len(self.unknown)), *extra])

    @property
    def unclear(self) -> int:
        """How much had no clear answer, so that it may be at the broker."""
        return _total(self.unknown)

    def seeing(self, open_quantity: int | float) -> StopExit:
        """This exit once a read has shown ``open_quantity`` still open.

        With nothing at the broker it starts over from that. Later it only
        keeps in mind what was added, which is not its to sell.
        """
        if not self.gone:
            return replace(self, refused=())
        return replace(self, added=max(0, open_quantity - self.covered))

    def sendable(self, open_quantity: int | float) -> int | float:
        """How much the stop may send now, with ``open_quantity`` shown open.

        The position book can be late, so once a part has gone out it only
        lowers this. An order without a clear answer is not sent again.
        """
        gone = _total(self.gone)
        return min(self.covered - gone, open_quantity) if gone else open_quantity

    def start(self, quantities: Sequence[int | float]) -> StopExit:
        return replace(self, refused=(), problem="", sending=tuple(quantities))

    def and_more(self, quantity: int | float) -> StopExit:
        """This exit with ``quantity`` more to close, for which nothing was sent."""
        if quantity <= 0:
            return self
        return replace(self, refused=(*self.refused, OrderOutcome(quantity, Outcome.NOT_SENT)))

    def answered(self, orders: Sequence[OrderOutcome]) -> StopExit:
        """This exit once the first of the orders on their way have their outcomes."""
        return replace(
            self,
            gone=self.gone + tuple(o for o in orders if o.outcome not in NOT_THERE),
            refused=self.refused + tuple(o for o in orders if o.outcome in NOT_THERE),
            sending=self.sending[len(orders) :],
        )

    def settle(self, orders: Sequence[OrderOutcome], now: float) -> StopExit:
        """This exit once an attempt that sent ``orders`` is over."""
        settled = replace(self, refused=()).answered(orders)
        progressed = any(order.outcome is Outcome.ACCEPTED for order in orders)
        failures = 0 if progressed else self.failures
        return replace(settled, sending=(), failures=failures).failed(now)

    def after_close(self, orders: Sequence[OrderOutcome], fresh: int, now: float) -> StopExit:
        """This exit once the trader's own Close has sent ``orders`` for it.

        They close the ``fresh`` part of it, for which nothing was sent before,
        and beyond that what had no clear answer. The Close stood for all that
        was left, so of the exit's own refused part nothing remains.
        """
        there = tuple(order for order in orders if order.outcome not in NOT_THERE)
        refused = tuple(order for order in orders if order.outcome in NOT_THERE)
        repeated = max(0, _total(there) - fresh)
        after = replace(
            self,
            gone=_without_unclear(self.gone, repeated) + there,
            refused=_first(refused, max(0, fresh - _total(there))),
            sending=(),
            close_message="",
            repeated=self.repeated + repeated,
            failures=0 if _total(orders, Outcome.ACCEPTED) else self.failures,
        ).failed(now)
        if _total(orders, Outcome.UNKNOWN) or (refused and after.unknown):
            message = f"Your Close did not finish. {describe(orders)}"
            return replace(after, close_message=message)
        return after

    def failed(self, now: float, problem: str = "") -> StopExit:
        """This exit after a try at ``now`` that left something open."""
        return replace(
            self,
            problem=problem,
            failures=self.failures + 1,
            failing_since=self.failing_since if self.failures else now,
        )

    def interrupted(self) -> StopExit:
        """This exit after the attempt that was sending broke off.

        What was on its way may be at the broker.
        """
        lost = tuple(OrderOutcome(quantity, Outcome.UNKNOWN) for quantity in self.sending)
        return replace(self, gone=self.gone + lost, sending=())

    @property
    def message(self) -> str:
        """Where this exit stands, for the row and the alert."""
        if self.close_message:
            left = self.covered - self.accepted
            rest = f"{left} may still be open." if left > 0 else ""
            return " ".join(filter(None, (self.close_message, rest, self.said_twice, ARM_AGAIN)))
        orders = self.gone + self.refused
        grown = (
            f"The position has grown by {self.added} since then, and that part has no stop."
            if self.added
            else ""
        )
        said = (describe(orders) if orders else "", self.said_twice, grown, self.problem)
        text = " ".join(filter(None, said))
        if self.stopped:
            return f"{text} {ARM_AGAIN}"
        if self.unknown:
            return (
                f"{text} Check the order book for it. What was refused is tried again while "
                f"the price is beyond the stop. {REMOVE_IT_FIRST}"
            )
        return f"{text} It is tried again while the price is beyond the stop. {REMOVE_IT_FIRST}"

    @property
    def said_twice(self) -> str:
        """What the trader hears about :attr:`repeated`, empty when nothing was."""
        if not self.repeated:
            return ""
        return (
            f"{self.repeated} had no clear answer before your Close sent it again, so "
            f"{self.repeated} may have been closed twice."
        )

    def to_json(self) -> str:
        return json.dumps(
            {
                "action": self.action,
                "gone": [[o.quantity, o.outcome, o.reason] for o in self.gone],
                "refused": [[o.quantity, o.outcome, o.reason] for o in self.refused],
                "sending": self.sending,
                "added": self.added,
                "told": self.told,
                "close_message": self.close_message,
                "repeated": self.repeated,
            }
        )

    @classmethod
    def after_restart(cls, saved: str) -> StopExit:
        """The exit another run of OpenAlgo saved.

        A record that cannot be read still proves that an exit was started, so
        it stops the stop from sending one again.
        """
        try:
            data = json.loads(saved)
            return cls(
                action=data["action"],
                gone=_orders(data["gone"]),
                refused=_orders(data["refused"]),
                sending=tuple(as_quantity(quantity) for quantity in data["sending"]),
                added=as_quantity(data["added"]),
                told=data["told"],
                close_message=data["close_message"],
                repeated=int(data.get("repeated", 0)),
            ).interrupted()
        except (ValueError, KeyError, TypeError):
            logger.exception("The record of an unfinished stop exit could not be read")
            return cls("", close_message="An earlier exit may have sent orders.")


def _without_unclear(
    orders: Sequence[OrderOutcome], quantity: int | float
) -> tuple[OrderOutcome, ...]:
    """``orders`` without the first ``quantity`` of those that had no clear answer."""
    kept = []
    for order in orders:
        cut = min(quantity, order.quantity) if order.outcome is Outcome.UNKNOWN else 0
        quantity -= cut
        if order.quantity > cut:
            kept.append(replace(order, quantity=order.quantity - cut))
    return tuple(kept)


def _first(orders: Sequence[OrderOutcome], quantity: int | float) -> tuple[OrderOutcome, ...]:
    """The first of ``orders`` that make up ``quantity``, the last one cut to fit."""
    kept = []
    for order in orders:
        size = min(quantity, order.quantity)
        quantity -= size
        if size > 0:
            kept.append(replace(order, quantity=size))
    return tuple(kept)


def _orders(rows: Sequence[Sequence]) -> tuple[OrderOutcome, ...]:
    return tuple(
        OrderOutcome(as_quantity(quantity), Outcome(outcome), reason)
        for quantity, outcome, reason in rows
    )


def describe(orders: Sequence[OrderOutcome]) -> str:
    """How many of the orders the broker confirmed, and what became of the others."""
    accepted = [order for order in orders if order.outcome is Outcome.ACCEPTED]
    refused = [order for order in orders if order.outcome is Outcome.REFUSED]
    unknown = [order for order in orders if order.outcome is Outcome.UNKNOWN]
    held_back = [order for order in orders if order.outcome is Outcome.NOT_SENT]
    total = _total(orders)
    reason = next((f": {order.reason}" for order in refused if order.reason), "").rstrip(". ")
    if len(orders) == 1:
        if refused:
            return f"The order to close {total} was refused{reason}."
        if unknown:
            return (
                f"The broker gave no clear answer to the order to close {total}, "
                "so it may have been placed."
            )
        return f"The broker confirmed the order to close {total}."
    sentences = [f"The broker confirmed none of the {len(orders)} orders to close {total}."]
    if accepted:
        sentences = [
            f"The broker confirmed {len(accepted)} of {len(orders)} orders to close {total}, "
            f"for {_total(accepted)}."
        ]
    if refused:
        sentences.append(f"{len(refused)} refused, for {_total(refused)}{reason}.")
    if unknown:
        sentences.append(
            f"{len(unknown)} got no clear answer, for {_total(unknown)}, and may have been placed."
        )
    if held_back:
        sentences.append(f"{len(held_back)} not sent, for {_total(held_back)}.")
    return " ".join(sentences)


def send_exit(
    leg: Leg,
    action: str,
    quantity: int | float,
    auth: Auth,
    before_sending: Callable[[Sequence[int | float], Sequence[OrderOutcome]], bool] | None = None,
    may_go_on: Callable[[], bool] | None = None,
) -> ExitAnswer:
    """Send the orders that close ``quantity``, and find out what became of each.

    Args:
        leg: What to close.
        action: BUY or SELL, the side that closes it.
        quantity: How much to close.
        auth: How to reach the services.
        before_sending: Called once, right before the first order goes out, with
            the size of each and a list that gets an entry as each is answered.
            Nothing is sent when it returns False.
        may_go_on: Asked before each order after the first. The rest is held back
            once it returns False.
    """
    from blueprints.scalping import _reducing_exit

    api_key, auth_token, broker = auth
    sizes: list[int] = []
    is_held_back = False

    def starting(parts: Sequence[int]) -> bool:
        nonlocal is_held_back
        sizes.extend(parts)
        is_held_back = before_sending is not None and not before_sending(parts, sent)
        return not is_held_back

    def going_on() -> bool:
        nonlocal is_held_back
        is_held_back = may_go_on is not None and not may_go_on()
        return not is_held_back

    with watch_order_outcomes() as sent:
        try:
            _ok, response, status_code = _reducing_exit(
                *leg, action, quantity, auth_token, broker, api_key, starting, going_on
            )
        except Exception:
            logger.exception("Closing %s failed", leg.symbol)
            response = {"status": "error", "message": "The order could not be sent."}
            status_code = 500
    if response.get("pending_order_id"):
        return ExitAnswer((), response, status_code, queued=True)
    was_asked = bool(sent) or not is_held_back
    orders = _outcomes(sizes or [quantity], sent, response) if was_asked else []
    rest = (sizes or [quantity])[len(orders) :]
    outcome = Outcome.NOT_SENT if is_held_back else Outcome.REFUSED
    reason = "" if is_held_back else str(response.get("message") or "")
    orders += [OrderOutcome(size, outcome, reason) for size in rest]
    return ExitAnswer(tuple(orders), response, status_code)


def _outcomes(
    sizes: Sequence[int], sent: Sequence[OrderOutcome], response: dict
) -> list[OrderOutcome]:
    """What became of each order that was made, or of all when none was."""
    if sent:
        return list(sent)
    if response.get("status") != "success":
        reason = str(response.get("message") or "")
        return [OrderOutcome(size, Outcome.REFUSED, reason) for size in sizes]
    outcome = Outcome.ACCEPTED if response.get("orderid") else Outcome.UNKNOWN
    return [OrderOutcome(size, outcome) for size in sizes]


def read_positions(auth: Auth) -> tuple[list[dict], str]:
    """Read the position book.

    Returns:
        The rows, and why a leg missing from them may still be open: empty only
        when the read succeeded. Several plugins answer a failed read with an
        empty book, and a stop that took that for flat would leave its position
        unprotected.
    """
    from services.positionbook_service import get_positionbook

    api_key, auth_token, broker = auth
    try:
        with watch_for_answers() as answers:
            ok, response, _code = get_positionbook(
                api_key=api_key, auth_token=auth_token, broker=broker
            )
    except Exception:
        logger.exception("The position book could not be read")
        return [], "the read failed"
    if not ok or not isinstance(response, dict):
        message = response.get("message") if isinstance(response, dict) else None
        return [], str(message or "the read failed")
    rows = response.get("data") or []
    if answers and failed_position_read(answers, broker or _broker_of(api_key)):
        return rows, "the broker did not answer with a position book"
    return rows, ""


def _in_time[T](read: Callable[[], T], otherwise: T) -> T:
    """What ``read`` returns, or ``otherwise`` when that takes longer than a Close may wait.

    It runs in a thread of its own, and an answer that comes later goes nowhere.
    """
    answers: list[T] = []
    has_ended = threading.Event()

    def run() -> None:
        try:
            with session_cleanup():
                answers.append(read())
        finally:
            has_ended.set()

    try:
        threading.Thread(target=run, name="scalping-close-read", daemon=True).start()
        has_ended.wait(CLOSE_READ_SEC)
    except (Exception, _eventlet_timeout()):
        logger.exception("The positions could not be read for a Close")
        return otherwise
    return answers[0] if answers else otherwise


def _eventlet_timeout() -> type[BaseException]:
    """What a wait can raise under eventlet, where ``Timeout`` is no ``Exception``."""
    timeouts = sys.modules.get("eventlet.timeout")
    return timeouts.Timeout if timeouts else TimeoutError


def read_positions_in_time(auth: Auth) -> tuple[list[dict], str]:
    """:func:`read_positions` for the trader's Close, given up on after :data:`CLOSE_READ_SEC`."""
    too_late: tuple[list[dict], str] = (
        [],
        f"no answer from the broker within {CLOSE_READ_SEC:.0f} seconds",
    )
    return _in_time(lambda: read_positions(auth), too_late)


def read_open_quantity_in_time(leg: Leg, auth: Auth) -> int | float | None:
    """:func:`read_open_quantity` for the trader's Close, None after :data:`CLOSE_READ_SEC`."""
    return _in_time(lambda: read_open_quantity(leg, auth), None)


def _broker_of(api_key: str) -> str:
    from database.auth_db import get_auth_token_broker

    _token, broker = get_auth_token_broker(api_key)
    return broker or ""


def read_open_quantity(leg: Leg, auth: Auth) -> int | float | None:
    """The leg's signed open quantity, or None when it could not be read.

    None is not flat, and neither is a fraction: 0.5 of a coin is an open
    position, so it is reported as it is rather than floored to a flat 0.
    """
    rows, problem = read_positions(auth)
    wanted = (leg.symbol, leg.exchange.upper(), leg.product.upper())
    for row in rows:
        if wanted == (
            row.get("symbol"),
            str(row.get("exchange") or "").upper(),
            str(row.get("product") or "").upper(),
        ):
            try:
                return as_quantity(row.get("quantity"))
            except (TypeError, ValueError):
                return None
    return None if problem else 0


def as_quantity(value) -> int | float:
    """A quantity as a position book or a saved exit record holds it.

    Whole quantities come back as an int, so the messages keep saying "closed
    75" for equity and F&O. A fractional one comes back as it is: flooring 0.5
    to 0 read as a flat position, which removed a stop whose position was
    still open (issue #2969).
    """
    quantity = float(value or 0)
    return int(quantity) if quantity.is_integer() else quantity
