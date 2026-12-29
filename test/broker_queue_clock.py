"""A clock that only moves when every caller is asleep, for broker pacing tests.

Each caller is a greenlet, so code under test runs unchanged: its
``time.sleep`` parks the caller, and the clock jumps to the next one due.
A minute of polling and orders takes milliseconds and gives the same answer on
every machine.

Only the thread that built the clock sees it. Threads left running by other
tests share the ``time`` module and keep the real one.
"""

from __future__ import annotations

import heapq
import itertools
import threading
import time
from collections.abc import Callable
from typing import Any

import greenlet
import pytest


class BrokerQueueClock:
    """Runs callers in virtual time. Build it once per test."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.now = 1_800_000_000.0
        self._due: list[tuple[float, int, Any]] = []
        self._order = itertools.count()
        self._main = greenlet.getcurrent()
        self._thread = threading.get_ident()
        for name, virtual in (
            ("time", lambda: self.now),
            ("monotonic", lambda: self.now),
            ("sleep", self.sleep),
        ):
            monkeypatch.setattr(time, name, self._here(virtual, getattr(time, name)))

    def sleep(self, seconds: float) -> None:
        """Park the calling greenlet for ``seconds`` of virtual time."""
        caller = greenlet.getcurrent()
        assert caller is not self._main, "only a caller started with at() may sleep"
        self._wake(self.now + seconds, caller)
        self._main.switch()

    def at(self, delay: float, work: Callable[[], Any]) -> None:
        """Start ``work`` as a caller of its own, ``delay`` seconds from now."""
        self._wake(self.now + delay, greenlet.greenlet(work, self._main))

    def run(self, seconds: float) -> None:
        """Let everything due in the next ``seconds`` happen."""
        end = self.now + seconds
        while self._due and self._due[0][0] <= end:
            when, _, caller = heapq.heappop(self._due)
            self.now = max(self.now, when)
            caller.switch()
        self.now = end

    def _here(self, virtual: Callable[..., Any], real: Callable[..., Any]) -> Callable[..., Any]:
        def call(*args: float) -> Any:
            return (virtual if threading.get_ident() == self._thread else real)(*args)

        return call

    def _wake(self, when: float, caller: Any) -> None:
        heapq.heappush(self._due, (when, next(self._order), caller))


def most_in_any(times: list[float], window: float) -> int:
    """The most entries of ``times`` that fall within any one ``window``."""
    times = sorted(times)
    most = start = 0
    for end, when in enumerate(times):
        while when - times[start] >= window - 1e-6:
            start += 1
        most = max(most, end - start + 1)
    return most
