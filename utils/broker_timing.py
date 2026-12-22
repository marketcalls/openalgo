"""Where a tracked request's time went: at the broker, or waiting its turn.

The latency monitor times a whole request. This adds up two parts of it: the
time spent in every broker call, and the time spent waiting because the
broker's request limit was used up. What is left is OpenAlgo's own time.

Only calls made on the tracked request's own thread are added, so the parts
never overlap and never exceed the whole. Anywhere else this does nothing.
"""

from __future__ import annotations

from dataclasses import dataclass

from flask import g, has_request_context


@dataclass
class BrokerTime:
    """Totals for one request, in milliseconds."""

    calls: int = 0
    broker_ms: float = 0.0
    queue_wait_ms: float = 0.0


def start() -> BrokerTime:
    """Begin counting for the current request."""
    g.broker_time = BrokerTime()
    return g.broker_time


def _current() -> BrokerTime | None:
    return g.get("broker_time") if has_request_context() else None


def add_broker_call(seconds: float) -> None:
    """Count one broker call, answered or not."""
    current = _current()
    if current is not None:
        current.calls += 1
        current.broker_ms += seconds * 1000


def add_queue_wait(seconds: float) -> None:
    """Count time spent waiting for the broker's request limit."""
    current = _current()
    if current is not None:
        current.queue_wait_ms += seconds * 1000
