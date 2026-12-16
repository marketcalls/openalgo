"""
Pacing for CoinDCX REST calls.

The docs give no weights, only ceilings: about 4 orders a second, 10 calls a
second in aggregate against api.coindcx.com (API call limits), and 16/s,
960/min in the FAQ. Spot Cancel All is capped at 30 a minute. public.coindcx.com
is a separate host and is paced on its own clock.

State is module-level because the services build a fresh object per request.
A pacer refuses instead of sleeping past the gthread ceiling
(``check_queue_wait``): the refusal is a BrokerBusyError, never data.
"""

import threading
import time

from utils.broker_backpressure import check_queue_wait
from utils.logging import get_logger

logger = get_logger(__name__)

# Conservative spacing, seconds between calls on a clock.
_INTERVALS = {
    "order": 0.25,  # ~4 order writes a second
    "private": 0.1,  # 10 calls a second to api.coindcx.com
    "public": 0.1,  # public.coindcx.com market data
}
_KIND_FOR_WAIT = {"order": "order", "private": "data", "public": "data"}

_lock = threading.Lock()
_next_free = dict.fromkeys(_INTERVALS, 0.0)


def consume(clock: str = "private") -> None:
    """Wait for this clock's next slot, or raise BrokerBusyError if it is too far out."""
    interval = _INTERVALS[clock]
    with _lock:
        now = time.monotonic()
        slot = max(now, _next_free[clock])
        wait = slot - now
        check_queue_wait(wait, _KIND_FOR_WAIT[clock])  # refuse before booking
        _next_free[clock] = slot + interval
    if wait > 0:
        time.sleep(wait)


def retry_delay(attempt: int) -> float:
    """Backoff for HTTP 429: 1s, 2s, 4s (CoinDCX sends no Retry-After)."""
    return float(2**attempt)


MAX_RETRIES = 3
