"""Pacing for the Breeze limits: 100 calls a minute, 5,000 a day and 10 orders a second.

Every call takes a slot here before it is sent. Under the gthread worker a wait
longer than the ceiling is refused as busy (``BrokerBusyError``) and books
nothing. Under eventlet and the development server the caller waits, as the
other plugins do. The lock guards in-memory bookkeeping only and is never held
across a sleep or a request.
"""

import threading
import time
from collections import deque

from broker.icicidirect.api.errors import DAILY_LIMIT, BreezeError
from utils.broker_backpressure import check_queue_wait

MINUTE_LIMIT = 100
MINUTE_SECONDS = 60.0
DAY_LIMIT = 5000
DAY_SECONDS = 86400.0
ORDER_LIMIT = 10
ORDER_SECONDS = 1.0

_LOCK = threading.Lock()
_minute: deque[float] = deque()
_day: deque[float] = deque()
_orders: deque[float] = deque()


def _trim(window: deque[float], now: float, span: float) -> None:
    while window and now - window[0] >= span:
        window.popleft()


def _wait_locked(kind: str, now: float) -> float:
    """Seconds until a call of ``kind`` may be booked; 0.0 when it may now."""
    _trim(_day, now, DAY_SECONDS)
    if len(_day) >= DAY_LIMIT:
        raise BreezeError(DAILY_LIMIT)
    _trim(_minute, now, MINUTE_SECONDS)
    waits = [0.0]
    if len(_minute) >= MINUTE_LIMIT:
        waits.append(_minute[0] + MINUTE_SECONDS - now)
    if kind == "order":
        _trim(_orders, now, ORDER_SECONDS)
        if len(_orders) >= ORDER_LIMIT:
            waits.append(_orders[0] + ORDER_SECONDS - now)
    return max(waits)


def _book_locked(kind: str, now: float) -> None:
    _minute.append(now)
    _day.append(now)
    if kind == "order":
        _orders.append(now)


def acquire_slot(kind: str = "data") -> None:
    """Book one call of ``kind`` (``"data"`` or ``"order"``), waiting for a free slot.

    Raises:
        BreezeError: the daily budget is used up.
        BrokerBusyError: the wait is longer than the gthread ceiling for ``kind``.
    """
    if kind not in ("data", "order"):
        raise ValueError(f"unknown pacing kind: {kind}")
    while True:
        with _LOCK:
            now = time.monotonic()
            wait = _wait_locked(kind, now)
            if wait <= 0:
                _book_locked(kind, now)
                return
        check_queue_wait(wait, kind)
        time.sleep(wait)
