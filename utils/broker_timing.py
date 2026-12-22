"""Where a tracked request's time went: at the broker, or waiting its turn.

The latency monitor times a whole request. This adds up two parts of it: the
time in which a broker call was in flight, and the time in which none was and
the request waited because the broker's request limit was used up. What is left
is OpenAlgo's own time.

A request that works on several threads at once has overlapping calls and waits.
Each moment is counted once, so the parts never exceed the whole. A pool thread
is counted only when its work was handed over with :func:`carry`. Outside a
tracked request everything here does nothing.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from flask import g, has_request_context

from utils.real_threading import Lock

Span = tuple[float, float]


class BrokerTime:
    """The broker calls and queue waits of one request."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._calls: list[Span] = []
        self._waits: list[Span] = []

    def add_call(self, span: Span) -> None:
        with self._lock:
            self._calls.append(span)

    def add_wait(self, span: Span) -> None:
        with self._lock:
            self._waits.append(span)

    @property
    def calls(self) -> int:
        """How many broker calls were made."""
        return len(self._calls)

    @property
    def broker_ms(self) -> float:
        """Milliseconds with at least one broker call in flight."""
        return _covered(self._calls) * 1000

    @property
    def queue_wait_ms(self) -> float | None:
        """Milliseconds spent only waiting, or None when no limiter reported a wait.

        Not every broker plugin measures its wait. None says so, where 0 would
        claim that there was none.
        """
        if not self._waits:
            return None
        return (_covered(self._calls + self._waits) - _covered(self._calls)) * 1000


_carried: ContextVar[BrokerTime | None] = ContextVar("broker_time", default=None)


def _covered(spans: list[Span]) -> float:
    """Seconds covered by at least one of ``spans``."""
    total = 0.0
    reached = float("-inf")
    for start, end in sorted(spans):
        total += max(end - max(start, reached), 0.0)
        reached = max(reached, end)
    return total


def start() -> BrokerTime:
    """Begin counting for the current request."""
    g.broker_time = BrokerTime()
    return g.broker_time


def _current() -> BrokerTime | None:
    carried = _carried.get()
    if carried is not None:
        return carried
    return g.get("broker_time") if has_request_context() else None


def carry[**P, R](work: Callable[P, R]) -> Callable[P, R]:
    """``work`` for a pool thread, counted in the request that hands it over."""
    current = _current()

    def counted(*args: P.args, **kwargs: P.kwargs) -> R:
        token = _carried.set(current)
        try:
            return work(*args, **kwargs)
        finally:
            _carried.reset(token)

    return counted


@contextmanager
def broker_call() -> Iterator[None]:
    """Count the block as one broker call, answered or not."""
    started = time.monotonic()
    try:
        yield
    finally:
        current = _current()
        if current is not None:
            current.add_call((started, time.monotonic()))


def add_queue_wait(seconds: float) -> None:
    """Count a wait for the broker's request limit that has just ended.

    A limiter calls this for every request it lets through, also for one that
    did not wait, because that is what tells no wait from an unmeasured one.
    """
    current = _current()
    if current is not None:
        now = time.monotonic()
        current.add_wait((now - seconds, now))
