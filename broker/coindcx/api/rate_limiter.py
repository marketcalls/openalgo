"""Pacing for CoinDCX REST calls.

What CoinDCX publishes: about 4 order writes a second, 10 calls a second in
aggregate against api.coindcx.com (API call limits), 16/s and 960/min in the
FAQ, and per-minute ceilings for a few spot calls (Cancel All 30, Active Order
300). public.coindcx.com publishes nothing and sits behind Cloudflare, which
answers a burst with HTTP 429 and then blocks the address for a while, so it is
paced well under what api.coindcx.com allows.

Three layers:

* Each clock spaces its calls and caps them per minute.
* Every api.coindcx.com clock also passes through one aggregate clock, so
  orders and reads together stay inside the 10 a second.
* A 429 puts the whole host on a cooldown that grows with each repeat. Calls
  made during it are refused at once with a sentence a trader can act on,
  instead of each caller retrying into the block and extending it.

State is module-level because the services build a fresh object per request.
Under gthread a wait also has the shared ceiling (``check_queue_wait``).
"""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass, field

from utils.broker_backpressure import BrokerBusyError, check_queue_wait
from utils.logging import get_logger

logger = get_logger(__name__)

#: What a trader reads when CoinDCX has limited this computer.
LIMITED_MESSAGE = (
    "CoinDCX is limiting requests from this computer. Wait about a minute, "
    "close extra option chain or tool pages, and try again."
)

#: A cooldown longer than this is refused at once instead of slept through.
MAX_COOLDOWN_WAIT = 10.0

#: Cooldown after the first, second and later 429s in a row, seconds.
COOLDOWNS = (5.0, 20.0, 60.0)

#: Strikes are forgotten after this long without a 429, seconds.
STRIKE_MEMORY = 120.0

MAX_RETRIES = 2


@dataclass(frozen=True)
class _Spec:
    interval: float  # seconds between calls
    per_minute: int | None  # ceiling in any 60 seconds
    host: str  # "api" or "public": which block it shares
    kind: str  # "order" or "data": which gthread ceiling applies


_SPECS: dict[str, _Spec] = {
    # api.coindcx.com: 10 a second in aggregate, 960 a minute (FAQ); kept under both.
    "api": _Spec(0.1, 900, "api", "data"),
    "private": _Spec(0.1, None, "api", "data"),
    "order": _Spec(0.25, None, "api", "order"),  # about 4 order writes a second
    "active_orders": _Spec(0.25, 280, "api", "data"),  # 300 a minute
    "cancel_all": _Spec(2.0, 28, "api", "order"),  # 30 a minute
    # public.coindcx.com: unpublished, Cloudflare-fronted: two a second, 100 a minute.
    "public": _Spec(0.5, 100, "public", "data"),
}
_AGGREGATE = {"api": "api"}


@dataclass
class _State:
    next_free: float = 0.0
    stamps: deque[float] = field(default_factory=deque)
    blocked_until: float = 0.0
    strikes: int = 0
    last_strike: float = 0.0


_lock = threading.Lock()
_state: dict[str, _State] = {name: _State() for name in _SPECS}


def _chain(clock: str) -> tuple[str, ...]:
    """The clocks a call passes through: its own, then the host aggregate."""
    spec = _SPECS[clock]
    aggregate = _AGGREGATE.get(spec.host)
    return (clock,) if aggregate is None or aggregate == clock else (clock, aggregate)


def _host_state(clock: str) -> _State:
    return _state[_SPECS[clock].host]


def consume(clock: str = "private") -> None:
    """Wait for this clock's next slot.

    Raises:
        BrokerBusyError: the host is cooling down after a 429 for longer than
            MAX_COOLDOWN_WAIT, or (under gthread) the slot is too far out.
    """
    chain = _chain(clock)
    kind = _SPECS[clock].kind
    with _lock:
        now = time.monotonic()
        blocked = _host_state(clock).blocked_until - now
        if blocked > MAX_COOLDOWN_WAIT:
            raise BrokerBusyError(LIMITED_MESSAGE, retry_after=blocked)
        slot = max(now, _host_state(clock).blocked_until)
        for name in chain:
            spec, st = _SPECS[name], _state[name]
            slot = max(slot, st.next_free)
            while st.stamps and st.stamps[0] <= slot - 60.0:
                st.stamps.popleft()
            if spec.per_minute is not None and len(st.stamps) >= spec.per_minute:
                slot = max(slot, st.stamps[0] + 60.0)
        wait = slot - now
        check_queue_wait(wait, kind)  # refuse before booking
        for name in chain:
            _state[name].next_free = slot + _SPECS[name].interval
            _state[name].stamps.append(slot)
    if wait > 0:
        time.sleep(wait)


def penalize(clock: str) -> float:
    """CoinDCX answered 429: cool the whole host down. Returns the cooldown in seconds.

    Repeats within STRIKE_MEMORY escalate, so a limit that is still in force is
    not retried into.
    """
    st = _host_state(clock)
    with _lock:
        now = time.monotonic()
        if now - st.last_strike > STRIKE_MEMORY:
            st.strikes = 0
        st.strikes += 1
        st.last_strike = now
        cooldown = COOLDOWNS[min(st.strikes, len(COOLDOWNS)) - 1]
        st.blocked_until = max(st.blocked_until, now + cooldown)
    logger.warning(
        "CoinDCX limited this host: pausing %s calls for %.0fs", _SPECS[clock].host, cooldown
    )
    return cooldown


def reset_strikes(clock: str) -> None:
    """A call went through: the next 429 starts from the shortest cooldown."""
    st = _host_state(clock)
    with _lock:
        st.strikes = 0


def reset_for_tests() -> None:
    """Forget all pacing state (tests only)."""
    with _lock:
        for name in _state:
            _state[name] = _State()
