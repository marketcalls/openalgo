"""One broker request allowance shared by polling and by the reads orders need.

Some brokers meter quotes, books, funds and history together, per second and per
minute. A market order may first need a quote (to price its protection) and an
exit a position read, and those reads count against the same allowance as the
pages that poll. Served in arrival order, a trader's exit waits behind an option
chain that asked first.

:class:`OrderPriorityLimiter` keeps both windows and adds two lanes:

* **Order reads go first.** A read made inside :func:`order_read` takes the next
  free slot, ahead of every polling request still waiting.
* **Polling never fills a window.** It leaves a small share of each window free,
  so an order read finds a slot even when polling has used all of its own. It
  may borrow most of the minute's free share, but only while older requests are
  leaving the window fast enough to give it back: the first few order reads
  still go at once, and each one after them within a moment of the last.
* **Order reads never take a whole minute.** Polling keeps a share too, so a
  burst of orders slows it down and cannot stop it.

A request is counted when it is let through, never earlier: a waiting request
holds a place in its lane, not a time. That is what lets an order read pass the
queue without any window going over its cap.

No lock is held while a caller sleeps, and waiting uses ``time.sleep`` alone,
so a request made on a green thread, a pool thread or a real thread is woken by
its own timer and never by another thread.
"""

from __future__ import annotations

import asyncio
import time
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

from utils import broker_timing
from utils.broker_backpressure import BrokerBusyError, check_queue_wait
from utils.logging import get_logger
from utils.real_threading import Lock

logger = get_logger(__name__)

_SECOND = 1.0
_MINUTE = 60.0

#: Shares are ratios, so they follow a cap the broker lowers. At the usual 9 a
#: second and 110 a minute polling leaves 2 and 16 free, of which it may borrow
#: 12 of the 16, and keeps 33 a minute.
_FREE_SECOND_SHARE = 5
_FREE_MINUTE_SHARE = 7
_NEVER_BORROWED_SHARE = 4
_POLLING_MINUTE_PERCENT = 30

#: How much slower than an evenly used minute borrowed slots may come back.
_BORROW_SLACK = 1.1

#: Longest a polling request waits under any worker. Asked for faster than the
#: broker allows, the queue would grow for as long as OpenAlgo runs. Ten minutes
#: still lets about a thousand quotes asked for at once all be answered.
LONGEST_POLLING_WAIT_SECONDS = 600.0

#: A wait that rounds to nothing still has to let the clock move.
_SHORTEST_SLEEP = 0.001

_order_read: ContextVar[bool] = ContextVar("broker_order_read", default=False)


@contextmanager
def order_read() -> Iterator[None]:
    """Mark the broker reads made in this block as ones an order is waiting for.

    Only for a read whose answer decides or prices an order about to be sent.
    A page, a chart or a report that uses it would take the slots orders need.
    """
    token = _order_read.set(True)
    try:
        yield
    finally:
        _order_read.reset(token)


def in_order_read() -> bool:
    """Whether the caller is inside :func:`order_read`."""
    return _order_read.get()


def _share(cap: int, divisor: int) -> int:
    """``cap`` over ``divisor``, rounded up, leaving at least one for the rest."""
    return min(cap - 1, -(-cap // divisor))


def _opens_at(sent: list[float], cap: int, window: float) -> float:
    """When a window holding ``cap`` of ``sent`` next has room."""
    return sent[-cap] + window if len(sent) >= cap else float("-inf")


@dataclass(eq=False)
class _Waiting:
    for_order: bool
    since: float


@dataclass
class _Sent:
    """When requests were let through, oldest first, in total and per lane."""

    every: list[float] = field(default_factory=list)
    orders: list[float] = field(default_factory=list)
    polling: list[float] = field(default_factory=list)

    def add(self, when: float, for_order: bool) -> None:
        self.every.append(when)
        (self.orders if for_order else self.polling).append(when)

    def since(self, oldest: float) -> _Sent:
        return _Sent(*([t for t in lane if t > oldest] for lane in self.lanes()))

    def lanes(self) -> tuple[list[float], list[float], list[float]]:
        return self.every, self.orders, self.polling


class OrderPriorityLimiter:
    """Two rolling windows shared by order reads and polling. See the module.

    Args:
        name: What the allowance covers, for logs.
        max_per_second: Most requests in any one second.
        max_per_minute: Most requests in any 60 seconds.
        kind: Which wait ceiling applies under the gthread worker
            (``utils.broker_backpressure``).
    """

    def __init__(self, name: str, max_per_second: int, max_per_minute: int, kind: str = "data"):
        self.name = name
        self.max_per_second = max_per_second
        self.max_per_minute = max_per_minute
        self.kind = kind
        self._lock = Lock()
        self._sent = _Sent()
        self._orders: deque[_Waiting] = deque()
        self._polling: deque[_Waiting] = deque()

    def acquire(self) -> None:
        """Wait for this caller's turn.

        Raises:
            BrokerBusyError: The turn is further away than the ceiling of the
                gthread worker, or for polling than
                LONGEST_POLLING_WAIT_SECONDS. Nothing is counted.
        """
        waiting = self._join()
        try:
            while (wait := self._turn(waiting)) > 0:
                time.sleep(wait)
        finally:
            self._leave(waiting)

    async def acquire_async(self) -> None:
        """The same wait for the dev server's asyncio quote path."""
        waiting = self._join()
        try:
            while (wait := self._turn(waiting)) > 0:
                await asyncio.sleep(wait)
        finally:
            self._leave(waiting)

    def clamp_per_second(self, limit: int) -> bool:
        """Lower the per-second cap, never raise it. Returns True if it moved."""
        with self._lock:
            previous = self.max_per_second
            if not 1 <= limit < previous:
                return False
            self.max_per_second = limit
        self._log_lowered("second", previous, limit)
        return True

    def clamp_per_minute(self, limit: int) -> bool:
        """Lower the per-minute cap, never raise it. Returns True if it moved."""
        with self._lock:
            previous = self.max_per_minute
            if not 1 <= limit < previous:
                return False
            self.max_per_minute = limit
        self._log_lowered("minute", previous, limit)
        return True

    def _log_lowered(self, window: str, previous: int, limit: int) -> None:
        logger.warning(
            f"The broker reported a limit of {limit} {self.name} requests a {window}; "
            f"lowering OpenAlgo's from {previous} until it restarts."
        )

    def _join(self) -> _Waiting:
        waiting = _Waiting(for_order=in_order_read(), since=time.monotonic())
        with self._lock:
            (self._orders if waiting.for_order else self._polling).append(waiting)
        return waiting

    def _leave(self, waiting: _Waiting) -> None:
        """Give up the place in the lane; a caller let through has none left."""
        lane = self._orders if waiting.for_order else self._polling
        with self._lock:
            if waiting in lane:
                lane.remove(waiting)
        broker_timing.add_queue_wait(time.monotonic() - waiting.since)

    def _turn(self, waiting: _Waiting) -> float:
        """Let the caller through and return 0, or return the seconds to sleep."""
        with self._lock:
            now = time.monotonic()
            self._sent = self._sent.since(now - _MINUTE)
            wait = self._planned(waiting, now) - now
            if wait <= 0:
                self._sent.add(now, waiting.for_order)
                (self._orders if waiting.for_order else self._polling).remove(waiting)
                return 0.0
        whole_wait = now - waiting.since + wait
        check_queue_wait(whole_wait, self.kind)
        if whole_wait > LONGEST_POLLING_WAIT_SECONDS and not waiting.for_order:
            raise BrokerBusyError(retry_after=whole_wait)
        return max(wait, _SHORTEST_SLEEP)

    def _planned(self, waiting: _Waiting, now: float) -> float:
        """When ``waiting`` goes if nobody else joins, given everyone ahead."""
        plan = self._sent.since(now - _MINUTE)
        orders, polling = deque(self._orders), deque(self._polling)
        when = now
        while True:
            open_at = max(
                when,
                _opens_at(plan.every, self.max_per_second, _SECOND),
                _opens_at(plan.every, self.max_per_minute, _MINUTE),
            )
            order_at = max(open_at, self._order_share_opens(plan)) if orders else float("inf")
            polling_at = (
                max(open_at, self._polling_share_opens(plan, open_at)) if polling else float("inf")
            )
            for_order = order_at <= polling_at
            when = order_at if for_order else polling_at
            if (orders if for_order else polling).popleft() is waiting:
                return when
            plan.add(when, for_order)

    def _order_share_opens(self, sent: _Sent) -> float:
        kept = min(
            self.max_per_minute - 1, -(-self.max_per_minute * _POLLING_MINUTE_PERCENT // 100)
        )
        return _opens_at(sent.orders, self.max_per_minute - kept, _MINUTE)

    def _polling_share_opens(self, sent: _Sent, when: float) -> float:
        per_second = self.max_per_second - _share(self.max_per_second, _FREE_SECOND_SHARE)
        opens = _opens_at(sent.polling, per_second, _SECOND)

        free = _share(self.max_per_minute, _FREE_MINUTE_SHARE)
        never_borrowed = -(-free // _NEVER_BORROWED_SHARE)
        used = sum(when - _MINUTE < t for t in sent.orders)
        for nth_order in range(1, free - used + 1):
            borrowed = max(nth_order - never_borrowed, 0)
            may_wait = borrowed * _MINUTE / self.max_per_minute * _BORROW_SLACK
            still_free = _opens_at(sent.every, self.max_per_minute - nth_order, _MINUTE)
            opens = max(opens, still_free - may_wait)
        return opens
