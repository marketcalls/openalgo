"""
Scalping Risk Monitor — server-side, EVENT-DRIVEN stop-loss / target / trailing-SL.

The /scalping terminal lets a trader attach an SL, a target (TP) and an optional
trailing stop to each leg. These used to be evaluated in the browser, so they
stopped the moment the user left /scalping or closed the tab. This service runs
the engine server-side and is fully event-driven — there is NO polling:

  * Prices arrive as live ticks from the unified WebSocket proxy
    (services/websocket_client.py), and each tick drives one evaluation.
  * The watched-symbol set changes only when an SL is saved/deleted or the trading
    mode is switched, so the monitor never polls the DB either. Only while a stop
    has no prices does it look again, after 5, 10, 30 and then every 60 seconds.
  * Trailing updates and auto-clears are pushed to the browser via a SocketIO
    'scalping_sl_update' event, so the UI is event-driven too (no interval polling).

On breach the monitor fires a freeze-safe, whole-lot risk-reducing exit
(services.scalping_exit.send_exit) sized to the CURRENT live position, then
clears the SL only when the broker accepted every order of it, or a successful
read shows the position flat. Otherwise the SL stays with a record of what was
sent (services.scalping_exit.StopExit): a refused part is tried again while the
price is beyond the stop, and a part whose outcome is unknown never is. Once the
trader closes the position or removes the stop, an exit under way sends no
further part, unless that Close sent nothing. A stop the trader saves forgets
that record and fires in full, unless an exit of the same position is under way,
or has sold a part and is tried again: then it takes the new level and nothing
else.

FD / thread hygiene:
  * One shared WebSocket connection via the websocket_client singleton (subscribe
    LTP mode); re-subscribed automatically on reconnect via the auth callback.
  * Exit placement runs in a short-lived daemon worker so a slow broker call
    never blocks tick processing; the worker removes every scoped_session it
    touches (background threads have no Flask teardown).
  * stop() unsubscribes, disconnects the client and is registered with atexit.

Threading:
  * _on_tick() and _on_auth() run on the websocket client's dispatch thread,
    which also delivers ticks to the sandbox execution engine, the strategy
    tick feed and Flow. Under the gthread worker (and the development server)
    that is a real thread running in parallel with the request threads, the
    sync worker and the exit workers; under eventlet it is a greenlet.
  * exit_writes is held while a stop or its exit record changes in the
    database, so an exit under way cannot undo a stop the trader just saved.
    Taken before self._lock, never inside it.
  * self._lock is a real RLock (utils.real_threading), so it excludes for real
    under gthread. No critical section holds it across I/O: the websocket
    subscribe and unsubscribe (which wait up to 12s for the proxy), the SQLite
    writes and the Socket.IO emits all happen after it is released. Held across
    any of those, one slow proxy ack would stall every tick subscriber in the
    process.
"""

from __future__ import annotations

import atexit
import enum
import math
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from enum import Enum, auto
from functools import partial
from typing import NamedTuple

from events.scalping_events import StopExitEvent
from services.scalping_exit import (
    ARM_AGAIN,
    CLOSE_THE_REST,
    NOT_THERE,
    Auth,
    ExitAnswer,
    Leg,
    StopExit,
    describe,
    read_open_quantity,
    read_open_quantity_in_time,
    send_exit,
)
from utils import real_threading as _real_threading
from utils.event_bus import bus
from utils.logging import get_logger
from utils.order_outcome import OrderOutcome, Outcome

logger = get_logger(__name__)

FEED_WAITS_SEC = (5.0, 10.0, 30.0, 60.0)  # between looks for missing prices, the last one repeats
CONNECT_EVERY = 30  # of the looks nobody asked for, the ones that connect though logged out
QUIET_SEC = 120.0  # after this long without trouble, the waits start small again
CHANGED_LOOK_SEC = 1.0  # wait before stops that changed during a read are read again
LEVEL_FIELDS = ("current_sl", "highest_price", "lowest_price")
#: In a watched stop: the levels its row can hold that no trader set.
OWN_LEVELS = "_own_levels"

MIN_TRAIL_PROFIT = 1.0  # don't trail until >= 1 in profit (matches the UI engine)
PERSIST_THROTTLE_SEC = 1.5  # rate-limit trailing-SL writes (latest value, bounds restart staleness)
EMIT_THROTTLE_SEC = 1.0  # debounce browser SL-update pushes
EXIT_RETRY_COOLDOWN_SEC = 3.0  # wait after an exit before the leg's next, doubled per refusal
EXIT_RETRY_LONGEST_SEC = 60.0  # up to this
EXIT_QUIET_SEC = 120.0  # after this long without a try, the waits start small again
NO_ANSWER_SEC = 10.0  # how long an order may go without an answer before the trader is told
TELL_AFTER_SEC = 90.0  # how long an exit may keep failing before the trader is told
REMIND_AFTER_SEC = (300.0, 600.0)  # waits before an exit that needs the trader is told again
FILL_WAIT_SEC = 3.0  # time an order gets to show in the position
EXIT_WRITES_WAIT_SEC = 0.5  # longest an exit waits for exit_writes before it goes out anyway
CLOSE_POLL_SEC = 0.05  # how often an exit looks whether the trader's Close is over
UNCLEAR_CLOSE_SEC = 30.0  # wait of an armed stop after a Close without a clear answer
HEARD_SEC = 3.0  # after hearing of an unclear order this long, a Close may repeat it
JUST_CLOSED_SEC = 3.0  # what was closed counts this long for a Close, whatever the book shows
READ_GOOD_SEC = 3.0  # how long a Close all goes by its read of the positions
DELETE_AGAIN_SEC = (5.0, 30.0, 120.0, 600.0)  # waits before a removed stop is deleted again
LOAD_AGAIN_SEC = 5.0  # wait before unfinished exits that could not be read are read again
SUBSCRIBE_MODE = "LTP"
#: What a restart finds on record while the trader's Close is under way.
CLOSE_CUT_OFF = "OpenAlgo stopped while your Close was under way."
CLOSE_UNDER_WAY = "Your Close is already under way. Nothing was sent for this one."
ALL_WENT_OUT = "Every order to close the position has gone out."
NOTHING_SENT = "Nothing was sent."
PRESS_AGAIN = "Look in your order book, and press Close again if it is not there."
HAS_NO_STOP = "What is open has no stop."
LOST_ITS_STOP = "The stop was taken off while your order was on its way."
ADDED_TO_IT = "If you added to the position after the stop fired, that part has no stop."
STOP_WAITS = f"The stop stays on, and sends nothing for {UNCLEAR_CLOSE_SEC:.0f} seconds."


def _slkey(symbol: str, exchange: str, product: str) -> str:
    return f"{exchange}:{symbol}:{product}"


def _leg_of(slkey: str) -> Leg:
    exchange, symbol, product = slkey.split(":")
    return Leg(symbol, exchange, product)


def _symkey(symbol: str, exchange: str) -> str:
    return f"{exchange}:{symbol}"


def _client_usable(ws) -> bool:
    """Whether a websocket client can still deliver ticks, now or after it reconnects.

    ``alive`` (running, loop thread up) rather than ``connected``: a client
    between reconnects is still the one to use, and one whose loop has ended
    never comes back, so it must be fetched again (get_websocket_client
    replaces it). A client without ``alive`` falls back to ``connected``.
    """
    if ws is None:
        return False
    alive = getattr(ws, "alive", None)
    if alive is None:
        return bool(getattr(ws, "connected", False))
    return bool(alive)


def _has_callback(ws, event_type: str, callback) -> bool:
    """Whether ``callback`` is already registered on ``ws`` for ``event_type``."""
    return callback in (getattr(ws, "callbacks", None) or {}).get(event_type, ())


def _is_signed_in(ws) -> bool:
    """Whether a usable client is signed in. One without ``authenticated`` counts as signed in."""
    return _client_usable(ws) and bool(getattr(ws, "authenticated", True))


def _symkeys(stops) -> set[str]:
    return {_symkey(s["symbol"], s["exchange"]) for s in stops}


def _level(stop: dict) -> tuple:
    return tuple(stop.get(field) for field in LEVEL_FIELDS)


def _says_nothing_new(row: dict, state: dict) -> bool:
    """Whether the row of a watched stop holds only what the monitor read or wrote itself."""
    settings = row.keys() - set(LEVEL_FIELDS)
    return all(row[field] == state.get(field) for field in settings) and (
        _level(row) == _level(state) or _level(row) in state.get(OWN_LEVELS, ())
    )


def _read_answer(answer: dict, asked: set[str]) -> tuple[set[str], set[str]]:
    """The symbols of ``asked`` that a subscribe answer accepts, and those it refuses.

    An answer that names no symbol, such as one for a lost connection, refuses none.
    """
    if answer.get("status") == "success":
        return asked, set()
    named = {
        _symkey(s.get("symbol"), s.get("exchange")): s.get("status") == "success"
        for s in answer.get("subscriptions") or ()
    }
    return {k for k in asked if named.get(k)}, {k for k in asked if named.get(k) is False}


class _LookAgain(enum.Enum):
    """Why a sync has to be followed by another one."""

    READ = enum.auto()  # the mode, the stops or their unfinished exits could not be read
    PRICES = enum.auto()  # an active stop gets no prices
    CHANGED = enum.auto()  # a stop was saved or removed during the read, so its row was left out


class _Waits:
    """The waits between looks for missing prices, longer each time."""

    def __init__(self) -> None:
        self._taken = 0
        self._last = 0.0

    def start_again(self) -> None:
        self._taken = 0

    def next(self) -> float:
        now = time.monotonic()
        if now - self._last > QUIET_SEC:
            self.start_again()
        wait = FEED_WAITS_SEC[min(self._taken, len(FEED_WAITS_SEC) - 1)]
        self._taken += 1
        self._last = now
        return wait


def evaluate_trail(state: dict, ltp: float) -> dict:
    """Pure trail evaluation (mirrors the browser's evaluateTrail).

    Long (BUY): stop sits below price and only rises. Short (SELL): stop sits
    above price and only falls. Returns updated highest/lowest/current_sl and
    whether the stop or target was breached this tick.
    """
    side = (state.get("side") or "BUY").upper()
    entry = state.get("entry_price") or 0.0
    trailing = bool(state.get("trailing_enabled"))
    step = state.get("trailing_step") or 0.0
    target = state.get("target") or 0.0
    current_sl = state.get("current_sl")
    if current_sl is None:
        current_sl = state.get("initial_sl")
    if current_sl is None:
        current_sl = entry

    if side == "SELL":
        prev_low = state.get("lowest_price")
        lowest = min(prev_low if prev_low is not None else entry, ltp)
        if trailing and step > 0 and (entry - ltp) >= MIN_TRAIL_PROFIT:
            candidate = lowest + step
            if candidate < current_sl:
                current_sl = candidate
        sl_hit = ltp >= current_sl  # short: stop ABOVE price
        target_hit = target > 0 and ltp <= target  # short: target BELOW price
        return {
            "highest_price": state.get("highest_price"),
            "lowest_price": lowest,
            "current_sl": current_sl,
            "breached": sl_hit or target_hit,
            "reason": "sl" if sl_hit else ("target" if target_hit else None),
        }

    # Long leg (BUY)
    prev_high = state.get("highest_price")
    highest = max(prev_high if prev_high is not None else entry, ltp)
    if trailing and step > 0 and (ltp - entry) >= MIN_TRAIL_PROFIT:
        candidate = highest - step
        if candidate > current_sl:
            current_sl = candidate
    sl_hit = ltp <= current_sl  # long: stop BELOW price
    target_hit = target > 0 and ltp >= target  # long: target ABOVE price
    return {
        "highest_price": highest,
        "lowest_price": state.get("lowest_price"),
        "current_sl": current_sl,
        "breached": sl_hit or target_hit,
        "reason": "sl" if sl_hit else ("target" if target_hit else None),
    }


def _says_less(left: _Left, wanted: int) -> str:
    """What the trader hears whose Close sends less than they asked for."""
    if left.is_flat:
        return "The position book shows nothing open here, so your Close sent nothing."
    sends = f"your Close sends {left.sends} of the {wanted}"
    if left.just_closed:
        if left.sends:
            said = f"A part of this position was just closed, so {sends}."
        else:
            said = "This position was just closed, so your Close sent nothing."
        said += " Press Close again if it is still open in a few seconds."
    elif left.sends:
        said = f"The stop was closing this position already, so {sends}."
    elif left.on_its_way or left.unclear:
        said = "This position is being closed already, so your Close sent nothing."
    else:
        said = "The stop has closed this position already, so your Close sent nothing."
        if left.shown:
            said += (
                f" The position book still shows {left.shown} open; it may be late. If it is "
                "still there in a few seconds, press Close again."
            )
    if left.on_its_way:
        said += f" {left.on_its_way} of the stop is still on its way."
    if left.unclear:
        said += f" {left.unclear} has no clear answer. {PRESS_AGAIN}"
    return said


def _not_closed(unfinished: StopExit) -> str:
    return f"The stop has not closed it. {unfinished.message}"


def _of_another_mode(answer: ExitAnswer) -> ExitAnswer:
    """The answer to a Close during which OpenAlgo was switched between Live and Analyze."""
    switched = "OpenAlgo was switched between Live and Analyze mode, so {} was not sent."
    if answer.all_refused:
        response = {"status": "error", "message": switched.format("your Close")}
        return replace(answer, response=response, status_code=409)
    return replace(answer, advice=switched.format("the rest"))


class _StopNow(Enum):
    """What the trader did with a stop while its position was being closed."""

    UNCHANGED = auto()
    SAVED = auto()
    REMOVED = auto()


class _ByHand(NamedTuple):
    """What a Close of the trader has sent beside an exit.

    Attributes:
        orders: What became of its orders.
        fresh: How much was left to close for which nothing had been sent.
        beside: Which order of the exit it left out, because that was on its way,
            or None.
    """

    orders: tuple[OrderOutcome, ...]
    fresh: int
    beside: int | None


@dataclass
class _ExitRun:
    """One attempt to close a position, of its stop or of the trader's own Close.

    Attributes:
        key: The stop's in-memory key.
        leg: The position it protects.
        mode: The trading mode, ``live`` or ``analyze``.
        revision: The stop's revision when this attempt started. A newer one
            means the stop is another one now, and this attempt is void.
        is_by_trader: It is the trader's Close.
        stop_now: What became of the stop while this attempt was under way. A
            stop saved meanwhile is for the same position, so it belongs to
            this attempt.
        is_sending: Its orders are on their way.
        is_held: The next one waits until the trader's Close is over.
        is_called_off: The trader's Close has closed what this would still send,
            or has read that nothing is open. It sends nothing more.
        told_to_wait: The trader has heard that an order of it is on its way, so
            how it ends is told whatever they do meanwhile.
        telling: Held while they are told, so that the end comes after it.
        before: What was on record when it was about to send.
        started: Its exit when the first order went out, None before that.
        answers: What became of its orders, growing as each is answered.
        released: How many orders were let out.
        released_at: ``time.monotonic()`` when the last one was.
        is_waiting: It is waiting for the answer to the last of them.
        by_hand: What each Close beside it has sent.
        is_concluded: What it did is on record, so a Close goes by that.
        seen_at: ``time.monotonic()`` when what it closes was known. What the
            trader opens after that is not part of it.
        seen: How much that was. A Close beside it can cover more.
        left_over: How much more was known to be open, which the trader did not ask for.
        shown_beside: How much more a later read has shown.
        took_off_at: ``time.monotonic()`` when it took the stop off, 0 while it has not.
        said: What the trader heard then, beside how it ended.
        told_open: How much a look at the position has told them is open since.
    """

    key: str
    leg: Leg
    mode: str
    revision: int
    is_by_trader: bool = False
    stop_now: _StopNow = _StopNow.UNCHANGED
    is_sending: bool = False
    is_held: bool = False
    is_called_off: bool = False
    told_to_wait: bool = False
    telling: threading.Lock = field(default_factory=lambda: threading.Lock(), repr=False)
    before: StopExit | None = None
    started: StopExit | None = None
    answers: Sequence[OrderOutcome] = ()
    released: int = 0
    released_at: float = 0.0
    is_waiting: bool = False
    by_hand: tuple[_ByHand, ...] = ()
    is_concluded: bool = False
    seen_at: float = 0.0
    seen: int = 0
    left_over: int = 0
    shown_beside: int = 0
    took_off_at: float = 0.0
    said: str = ""
    told_open: int = 0

    @property
    def exit_key(self) -> tuple[str, str]:
        return self.key, self.mode

    @property
    def order_on_its_way(self) -> int | None:
        """Which of its orders has no answer yet, None when none is on its way."""
        if self.is_waiting and len(self.answers) < self.released:
            return self.released - 1
        return None

    def ended_with(self, orders: Sequence[OrderOutcome], now: float) -> StopExit:
        """Its exit when ``orders`` became of it, and with what each Close beside it sent.

        Of what it did not get closed, a Close stood for all but the order that
        was on its way then.
        """
        after = (self.started or StopExit("")).settle(orders, now)
        for close in self.by_hand:
            after = after.after_close(close.orders, close.fresh, now)
        beside = self.by_hand[-1].beside if self.by_hand else None
        if beside is not None and orders[beside].outcome in NOT_THERE:
            after = replace(after, refused=(*after.refused, orders[beside]))
        return after

    def so_far(self) -> StopExit:
        """:meth:`ended_with` when nothing more of it went out. An order on its way is refused."""
        answers = tuple(self.answers)
        sizes = self.started.sending[len(answers) :] if self.started else ()
        rest = (OrderOutcome(size, Outcome.NOT_SENT) for size in sizes)
        return self.ended_with((*answers, *rest), 0.0)


@dataclass(frozen=True)
class _Ended:
    """What closed a position last, in full or in part.

    Attributes:
        run: The attempt.
        sent: What it sent, and what was left.
        when: ``time.monotonic()`` when it was over.
    """

    run: _ExitRun
    sent: StopExit
    when: float

    def for_stop(self, before: StopExit, opened: int) -> StopExit:
        """``before`` when the stop goes on where a Close has ended, with ``opened`` since.

        It may send all that Close did not get accepted for certain.
        """
        accepted = tuple(o for o in self.sent.gone if o.outcome is Outcome.ACCEPTED)
        rest = self.sent.covered + opened - self.sent.accepted
        return replace(before, gone=accepted, refused=(OrderOutcome(rest, Outcome.NOT_SENT),))


class _Entry(NamedTuple):
    """An order of the Scalping page that the broker took.

    Attributes:
        quantity: How much it bought, below zero when it sold.
        asked_at: ``time.monotonic()`` when the trader pressed.
        answered_at: The same when the answer was there.
    """

    quantity: int
    asked_at: float
    answered_at: float


class BookRead(NamedTuple):
    """The read of the positions that a Close all goes by.

    Attributes:
        asked_at: ``time.monotonic()`` when it began.
        answered_at: The same when it was over.
        shown_later: How much another read shows open, None without one.
    """

    asked_at: float
    answered_at: float
    shown_later: int | None = None


class _Left(NamedTuple):
    """What a Close of the trader sends, and what it leaves out.

    Attributes:
        sends: How much it sends.
        fresh: How much is left for which nothing was sent before.
        shown: How much is shown open.
        known: What was sent for the position before, None when nothing counts.
        on_its_way: What it leaves out because the stop's order for it has no
            answer yet.
        order: Which order of the stop's exit that is, or None.
        unclear: What it leaves out because the answer was not clear.
        just_closed: It leaves out what a Close a moment ago has closed.
        is_flat: A read showed nothing open.
    """

    sends: int
    fresh: int = 0
    shown: int = 0
    known: StopExit | None = None
    on_its_way: int = 0
    order: int | None = None
    unclear: int = 0
    just_closed: bool = False
    is_flat: bool = False


@dataclass
class _Closing:
    """A request of the trader that has a position for itself.

    Attributes:
        has_fired: The stop was closing it when that began, or would have since.
        run: The Close, once it sends.
    """

    has_fired: bool
    run: _ExitRun | None = None


class Closes(NamedTuple):
    """The positions a request of the trader has for itself, and those another Close has."""

    legs: tuple[Leg, ...]
    left_out: tuple[Leg, ...]


class ScalpingRiskMonitor:
    """Singleton event-driven monitor for scalping SL / target / trailing stops."""

    _instance: ScalpingRiskMonitor | None = None
    _singleton_lock = threading.Lock()

    def __new__(cls) -> ScalpingRiskMonitor:
        with cls._singleton_lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
                cls._instance._init_once()
            return cls._instance

    def _init_once(self) -> None:
        # Real, not green: _on_tick() and _on_auth() run on the websocket
        # client's dispatch thread (a real thread under gthread and the dev
        # server), while sync(), _clear_state() and the exit workers take this
        # from their own threads. Held for in-memory bookkeeping only; see the
        # Threading note at the top of this module and utils/real_threading.
        self._lock = _real_threading.RLock()
        self._states: dict[str, dict] = {}  # slkey -> state (in-memory source of truth)
        self._subscribed: set[str] = set()  # symkey currently subscribed on the feed
        self._ws = None
        self._callbacks_registered = False
        self._last_exit_attempt: dict[str, float] = {}
        # Keyed by (slkey, mode): the exit under way, exits that are not
        # finished, how often the stop became another one, and the revision the
        # trader is being reminded of. A database that cannot be written does not
        # hold them up, so this is the truth while the process lives.
        self._exit_inflight: dict[tuple[str, str], _ExitRun] = {}
        self._exits: dict[tuple[str, str], StopExit] = {}
        self._revisions: dict[tuple[str, str], int] = {}
        self._reminding: dict[tuple[str, str], int] = {}
        # The same key: what the trader is closing, what closed the position last,
        # what took a stop off last, the page's own orders of the last minutes,
        # until when an armed stop waits, when they heard of how much without a
        # clear answer, and removed stops the database may still have.
        self._closing: dict[tuple[str, str], _Closing] = {}
        self._last: dict[tuple[str, str], _Ended] = {}
        self._taken_off: dict[tuple[str, str], _ExitRun] = {}
        self._entries: dict[tuple[str, str], tuple[_Entry, ...]] = {}
        self._waits_until: dict[tuple[str, str], float] = {}
        self._named_unclear: dict[tuple[str, str], tuple[float, int]] = {}
        self._to_delete: set[tuple[str, str]] = set()
        self._modes_with_exits_loaded: set[str] = set()
        self._exits_loaded_at = 0.0
        self._modes_loading_again: set[str] = set()
        self.exit_writes = threading.Lock()
        self._last_persist: dict[str, float] = {}
        self._last_emit: dict[str, float] = {}
        # A stop cleared while sync() was reading the database must not be
        # brought back by the rows it read. Each clear bumps _clear_gen and,
        # while a sync is in flight, records the key it cleared; a sync drops
        # every row cleared after it started. Entries are kept only while some
        # sync that predates them is still running, so this stays tiny.
        self._clear_gen = 0
        self._cleared: dict[str, int] = {}
        self._sync_token = 0
        self._syncs_in_flight: dict[int, int] = {}
        # Background sync coalescing — sync() does blocking WS subscribe calls (up to
        # ~12s for the proxy ack), so it must NEVER run on a request thread.
        # request_sync() schedules it on a single daemon worker and coalesces repeats.
        self._sync_lock = threading.Lock()
        self._sync_pending = False
        self._trader_waits = False
        self._sync_thread: threading.Thread | None = None
        self._prices_lost = False
        self._stopped = False
        self._wake = threading.Event()
        self._waits = _Waits()
        self._needs_login = False
        self._is_asked_for = False
        #: Clients of an earlier API key that still deliver prices.
        self._former: list = []
        self._refused: set[str] = set()
        #: When another part of the app last unsubscribed the symbol of a stop.
        self._taken_at: dict[str, float] = {}
        self._watched_mode: str | None = None
        #: The stops of the mode that is off, by (slkey, mode), and their symbols.
        self._resting: dict[tuple[str, str | None], dict] = {}
        self._resting_syms: set[str] = set()
        atexit.register(self.stop)

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> None:
        """Initial reconcile at boot (non-blocking). Idles when nothing is set."""
        from database.settings_db import on_analyze_mode_set
        from extensions import connect_listeners

        on_analyze_mode_set(notify_sl_changed)
        if self.show_unfinished not in connect_listeners:
            connect_listeners.append(self.show_unfinished)
        self.request_sync()

    def request_sync(self) -> None:
        """Schedule a reconcile on the background worker (NEVER blocks the caller).

        Coalesces bursts: if a sync is already running, just flag that another is
        needed so it re-runs once. Safe to call from request threads. For what
        the trader did: it connects although the broker seems logged out, and
        has a feed client that was refused try again.
        """
        with self._sync_lock:
            self._trader_waits = True
            self._stopped = False
            self._sync_soon()

    def _sync_soon(self) -> None:
        """Have the worker sync without a wait. Takes ``_sync_lock`` held."""
        self._sync_pending = True
        self._wake.set()
        self._ensure_worker()

    def _look_later(self) -> None:
        """Have a stop that lost its prices looked after, once the next wait is over."""
        with self._sync_lock:
            self._prices_lost = True
            self._ensure_worker()

    def _ensure_worker(self) -> None:
        """Start the worker unless it runs. Takes ``_sync_lock`` held."""
        if self._sync_thread is not None and self._sync_thread.is_alive():
            return
        self._sync_thread = threading.Thread(
            target=self._sync_worker, name="scalping-sync", daemon=True
        )
        self._sync_thread.start()

    def _sync_worker(self) -> None:
        """Sync when asked, and again until every active stop is watched."""
        left: _LookAgain | None = None
        told: _LookAgain | None = None
        named: set[str] = set()
        looks = 0
        while True:
            with self._sync_lock:
                asked, self._sync_pending = self._sync_pending, False
                if self._prices_lost and left is None:
                    left = _LookAgain.PRICES
                self._wake.clear()
                if self._is_stopping() or not (asked or left):
                    self._sync_thread = None
                    return
            if asked:
                self._waits.start_again()
            elif self._wake.wait(
                CHANGED_LOOK_SEC if left is _LookAgain.CHANGED else self._waits.next()
            ):
                continue
            if self._is_stopping():
                continue
            self._prices_lost = False
            with self._sync_lock:
                self._is_asked_for, self._trader_waits = self._trader_waits, False
            looks = 0 if self._is_asked_for else looks + 1
            self._needs_login = looks % CONNECT_EVERY != 0
            error: Exception | None = None
            try:
                left = self.sync()
            except Exception as e:
                left, error = _LookAgain.READ, e
                with self._sync_lock:
                    self._trader_waits = self._trader_waits or self._is_asked_for
            if left is _LookAgain.CHANGED:
                continue
            with self._lock:
                missing = self._without_prices() if left is _LookAgain.PRICES else set()
            if left is not told or not missing <= named:
                self._log_watching(left, missing, error)
            told, named = left, named | missing if left else set()

    def _is_stopping(self) -> bool:
        from utils import stream_registry

        return self._stopped or stream_registry.should_stop()

    def _log_watching(
        self, left: _LookAgain | None, missing: set[str], error: Exception | None
    ) -> None:
        """Log that the stops are watched, or why not."""
        if left is None:
            logger.info("No scalping stop is without live prices any more")
        elif left is _LookAgain.READ:
            logger.error(
                "The scalping stops or their unfinished exits could not be read. "
                "Those watched so far stay on; trying again.",
                exc_info=error,
            )
        else:
            logger.warning(
                "No live prices for the scalping stops on %s, so they cannot fire. "
                "Trying again until the prices come.",
                ", ".join(sorted(missing)),
            )

    def stop(self) -> None:
        """Tear down the feed subscription/connection (FD hygiene)."""
        self._stopped = True
        self._wake.set()
        ws = self._ws
        if ws is not None:
            try:
                ws.unsubscribe_all()
            except Exception:
                pass
            try:
                ws.disconnect()
            except Exception:
                pass
        self._leave_former_clients()
        with self._lock:
            self._ws = None
            self._subscribed.clear()
            self._callbacks_registered = False

    def is_running(self) -> bool:
        return self._ws is not None and getattr(self._ws, "connected", False)

    def protected_count(self) -> int:
        """How many positions a stop or target is watching now."""
        with self._lock:
            return len(self._states)

    # ------------------------------------------------------------------ sync (event)
    def sync(self) -> _LookAgain | None:
        """Reconcile watched symbols with the active SL states of the current mode.

        Called at startup, by the SL save/delete endpoints and on every switch of
        the mode. A stop whose row says nothing new keeps the state it has.

        Returns:
            What is left to do, None when every active stop is watched.

        Raises:
            Exception: The mode or the stops could not be read. Those watched so
                far stay as they are.
        """
        with self._lock:
            self._sync_token += 1
            token = self._sync_token
            self._syncs_in_flight[token] = self._clear_gen
        try:
            self._sync_from(self._read_stops, token)
            return self._what_is_left(token)
        finally:
            with self._lock:
                self._syncs_in_flight.pop(token, None)
                if self._syncs_in_flight:
                    oldest = min(self._syncs_in_flight.values())
                    self._cleared = {k: g for k, g in self._cleared.items() if g > oldest}
                else:
                    self._cleared.clear()

    def _read_stops(self, mode: str | None) -> list[dict]:
        """The active stops of ``mode``. Notes the symbols that only the other mode's need."""
        from database.scalping_db import get_active_sl_states

        if mode is None:
            raise RuntimeError("The trading mode could not be read")
        rows = get_active_sl_states()
        self._watched_mode = mode
        self._resting_syms = _symkeys(r for r in rows if r.get("mode") != mode)
        return [r for r in rows if r.get("mode") == mode]

    def _keep_known(self, before: dict[str, dict]) -> None:
        """Put back the state of every stop whose row says nothing new. Takes the lock held.

        It can hold a trailed level that is not saved yet, and an exit that a
        tick has just decided on goes out only while this state is in place.
        """
        known = self._resting | {(k, s.get("mode")): s for k, s in before.items()}
        for key, row in self._states.items():
            state = known.get((key, row.get("mode")))
            if state is not None and _says_nothing_new(row, state):
                self._states[key] = state
        self._resting = {k: s for k, s in known.items() if k[1] != self._watched_mode}

    def _without_prices(self) -> set[str]:
        """The symbols of active stops that get no prices. Takes the lock held."""
        wanted = _symkeys(self._states.values())
        return wanted - self._subscribed if _is_signed_in(self._ws) else wanted

    def _what_is_left(self, token: int) -> _LookAgain | None:
        with self._lock:
            if self._without_prices():
                return _LookAgain.PRICES
            # Only the leg is on record, so this can be a stop of the other mode.
            if any(g > self._syncs_in_flight[token] for g in self._cleared.values()):
                return _LookAgain.CHANGED
            exits_are_read = self._modes_with_exits_loaded | self._modes_loading_again
            if self._watched_mode not in exits_are_read:
                return _LookAgain.READ
        return None

    def _sync_from(self, get_active_sl_states, token: int) -> None:
        """The body of sync(), registered as in flight under ``token``."""
        try:
            # Only watch SLs for the CURRENT trading mode so sandbox SLs never
            # drive live exits (and vice-versa).
            mode = self._mode()
            self._load_exits(mode)
            rows = get_active_sl_states(mode=mode)
        finally:
            self._remove_session("database.scalping_db")

        # Update in-memory state + compute the subscription diff under the lock; the
        # actual subscribe/unsubscribe (blocking WS calls) happen OUTSIDE the lock so
        # they never block tick processing (_on_tick).
        with self._lock:
            before = self._states
            # Rows cleared by an exit after this sync started are stale: the
            # read may have happened before the delete. Reinstalling one would
            # breach again on the next tick with no cooldown left, and a
            # positionbook that does not yet show the first exit would send a
            # second, full-size one.
            started_at = self._syncs_in_flight.get(token, self._clear_gen)
            cleared = {k for k, g in self._cleared.items() if g > started_at}
            rows = [
                r for r in rows if _slkey(r["symbol"], r["exchange"], r["product"]) not in cleared
            ]
            # One the trader saved while the rows were read is newer than its row.
            self._states = {k: s for k, s in self._states.items() if k in cleared} | {
                _slkey(r["symbol"], r["exchange"], r["product"]): dict(r) for r in rows
            }
            wanted_syms = {_symkey(s["symbol"], s["exchange"]) for s in self._states.values()}
            to_remove = self._subscribed - wanted_syms
            self._keep_known(before)

        # Another part of the app may have come to need the symbol of a stop of
        # the other mode, and the shared feed does not count who does.
        to_remove -= self._resting_syms
        if not wanted_syms:
            if to_remove:
                self._unsubscribe(to_remove)
            return

        if not self._ensure_ws():
            return

        with self._lock:
            to_add = wanted_syms - self._subscribed
            to_remove = self._subscribed - wanted_syms - self._resting_syms
        if to_add:
            self._subscribe(to_add)
        with self._lock:
            has_all_prices = self._without_prices() <= self._refused
        if has_all_prices:
            self._leave_former_clients()
        if to_remove:
            self._unsubscribe(to_remove)

    # ------------------------------------------------------------------ ws plumbing
    def _ensure_ws(self) -> bool:
        """Have the feed client of the current API key. Returns whether there is one to use.

        The client of an earlier key stays until the new one is there, and still
        delivers prices until the stops are subscribed on that one. It is not
        closed: other parts of the app may hold it.
        """
        before = self._ws
        is_usable = _client_usable(before)
        api_key = self._resolve_api_key()
        if is_usable and getattr(before, "api_key", api_key) == api_key:
            if self._is_asked_for and not _is_signed_in(before):
                before.sign_in_soon()
            return True
        if not api_key or (self._needs_login and self._is_logged_out()):
            return is_usable
        try:
            from services.websocket_client import get_websocket_client

            ws = get_websocket_client(api_key)
        except Exception as e:
            logger.debug("Scalping risk monitor: feed not available yet: %s", e)
            return is_usable
        # Its key can change after it was compared above: then it is the same client.
        is_former = is_usable and ws is not before
        with self._lock:
            if ws is not self._ws:
                # A replacement client holds none of our subscriptions, so none
                # may be skipped as already made. At worst one is made twice.
                self._subscribed.clear()
            self._ws = ws
        # Checked on the client itself, not remembered here: the shared client
        # is replaced when it stops for good, and the replacement may or may
        # not already carry these (it adopts the old client's callbacks).
        for kind, callback in (
            ("market_data", self._on_tick),
            ("auth", self._on_auth),
            ("unsubscribe", self._on_unsubscribe),
            ("error", self._on_error),
        ):
            if not _has_callback(ws, kind, callback):
                ws.register_callback(kind, callback)
            if is_former and kind != "market_data":
                before.unregister_callback(kind, callback)
        if is_former:
            self._former.append(before)
        self._callbacks_registered = True
        return True

    def _leave_former_clients(self) -> None:
        former, self._former = self._former, []
        for ws in former:
            ws.unregister_callback("market_data", self._on_tick)

    def _subscribe(self, symkeys: set[str]) -> None:
        ws = self._ws
        asked = {k for k in symkeys if k not in self._refused or self._is_listed(k)}
        if not symkeys or ws is None:
            return
        symbols = [{"exchange": k.split(":", 1)[0], "symbol": k.split(":", 1)[1]} for k in asked]
        asked_at = time.monotonic()
        answer = {}
        if asked:
            try:
                answer = ws.subscribe(symbols, mode=SUBSCRIBE_MODE) or {}  # blocking (off-lock)
            except Exception as e:
                logger.debug("Scalping risk monitor subscribe failed: %s", e)
        accepted, refused = _read_answer(answer, asked)
        with self._lock:
            self._refused = (self._refused | refused) - accepted
            if ws is self._ws:
                # Taken away again while the answer was on its way: not subscribed.
                self._subscribed |= {k for k in accepted if self._taken_at.get(k, 0.0) < asked_at}
            is_missing = not self._without_prices().isdisjoint(symkeys)
        if is_missing:
            self._look_later()

    def _is_listed(self, symkey: str) -> bool:
        """Whether the broker's contract list has the symbol. An expired contract is not in it."""
        from database.token_db import get_token

        exchange, symbol = symkey.split(":", 1)
        try:
            return get_token(symbol, exchange) is not None
        finally:
            self._remove_session("database.symbol")

    def _unsubscribe(self, symkeys: set[str]) -> None:
        if not symkeys or self._ws is None:
            return
        symbols = [{"exchange": k.split(":", 1)[0], "symbol": k.split(":", 1)[1]} for k in symkeys]
        try:
            self._ws.unsubscribe(symbols, mode=SUBSCRIBE_MODE)  # blocking (off-lock)
        except Exception as e:
            logger.debug("Scalping risk monitor unsubscribe failed: %s", e)
        with self._lock:
            self._subscribed -= symkeys

    def _on_auth(self, data: dict) -> None:
        if data.get("status") != "success":
            return
        # Re-subscribe after a (re)connect. Snapshot + clear under the lock, then do
        # the blocking subscribe OUTSIDE the lock so ticks aren't blocked. Every
        # symbol an active stop needs, not only the ones that were subscribed: a
        # subscribe attempted while the feed was reconnecting failed, and would
        # otherwise wait for the next save or delete of a stop.
        with self._lock:
            syms = set(self._subscribed)
            syms |= {_symkey(s["symbol"], s["exchange"]) for s in self._states.values()}
            self._subscribed.clear()
        if syms:
            self._subscribe(syms)

    def _on_error(self, _data: dict) -> None:
        """Look after the stops when the client was refused, such as for an old API key."""
        with self._lock:
            is_missing = bool(self._without_prices())
        if is_missing:
            self._look_later()

    def _on_unsubscribe(self, data: dict) -> None:
        """Get back the prices of a stop that another part of the app unsubscribed.

        The connection is shared and does not count who needs a symbol. Taken
        away a second time soon after, they are asked for again after a wait.
        """
        gone = {
            _symkey(s.get("symbol"), s.get("exchange"))
            for s in data.get("successful") or ()
            if s.get("mode", SUBSCRIBE_MODE) == SUBSCRIBE_MODE
        }
        now = time.monotonic()
        with self._lock:
            self._subscribed -= gone
            lost = gone & _symkeys(self._states.values())
            if not lost:
                return
            recently = {k: t for k, t in self._taken_at.items() if now - t <= QUIET_SEC}
            self._taken_at = recently | dict.fromkeys(lost, now)
        if lost.isdisjoint(recently):
            with self._sync_lock:
                self._sync_soon()
        else:
            self._look_later()

    # ------------------------------------------------------------------ tick handler
    def _on_tick(self, data: dict) -> None:
        try:
            symbol = data.get("symbol")
            exchange = data.get("exchange")
            inner = data.get("data") or {}
            ltp = inner.get("ltp")
            if ltp is None:
                ltp = inner.get("last_price")
            if symbol is None or exchange is None or ltp is None:
                return
            ltp = float(ltp)
            if ltp <= 0:
                return
        except (TypeError, ValueError):
            return

        # The mode is read before the lock: it may touch the settings database,
        # and nothing that can wait belongs inside the lock (see the module note).
        current_mode = self._mode()
        exits: list[tuple[str, dict, str | None]] = []
        persists: list[tuple[str, dict]] = []
        with self._lock:
            # A symbol can carry both an MIS and an NRML leg.
            matches = [
                (k, s)
                for k, s in self._states.items()
                if s.get("symbol") == symbol and s.get("exchange") == exchange
            ]
            for key, state in matches:
                # Skip SLs whose mode no longer matches (user flipped mode without
                # a resync) — never act on a sandbox SL while live, or vice-versa.
                # If mode is unknown (current_mode None), don't skip; the exit
                # worker's live-position check is the backstop.
                if current_mode and state.get("mode") and state.get("mode") != current_mode:
                    continue
                has_sl = state.get("current_sl") is not None or state.get("initial_sl") is not None
                has_target = (state.get("target") or 0) > 0
                if not has_sl and not has_target:
                    continue
                result = evaluate_trail(state, ltp)
                if result["breached"]:
                    exits.append((key, state, result["reason"]))
                    continue
                moved = (
                    result["current_sl"] != state.get("current_sl")
                    or result["highest_price"] != state.get("highest_price")
                    or result["lowest_price"] != state.get("lowest_price")
                )
                if moved:
                    state.setdefault(OWN_LEVELS, {_level(state)})
                    state["current_sl"] = result["current_sl"]
                    state["highest_price"] = result["highest_price"]
                    state["lowest_price"] = result["lowest_price"]
                    # A copy: the write and the emit happen after the release,
                    # and must carry the values this tick produced.
                    persists.append((key, dict(state)))
        # The decisions were made under the lock; the work they call for (an
        # exit thread, a SQLite write, a Socket.IO emit) is done after it.
        for key, state, reason in exits:
            self._dispatch_exit(key, state, reason, ltp)
        for key, snapshot in persists:
            self._maybe_persist(key, snapshot)

    def _maybe_persist(self, key: str, state: dict) -> None:
        # Persist the LATEST trailed stop, rate-limited so a fast market can't storm
        # SQLite writes (which would contend the shared DB and slow every request).
        # The write always uses the current in-memory state, so staleness on a
        # restart is bounded to <= PERSIST_THROTTLE_SEC (then it re-trails on the next
        # tick). MUST carry `mode` or the upsert would write the wrong row.
        # Called without the lock held; only the throttle bookkeeping takes it.
        now = time.monotonic()
        own_levels = state.get(OWN_LEVELS, set())
        with self._lock:
            if key not in self._states or now - self._last_persist.get(key, 0.0) < PERSIST_THROTTLE_SEC:
                return
            self._last_persist[key] = now
            own_levels.add(_level(state))
        try:
            from database.scalping_db import upsert_sl_state

            saved = upsert_sl_state(
                {
                    "symbol": state["symbol"],
                    "exchange": state["exchange"],
                    "product": state["product"],
                    "mode": state.get("mode"),
                    "current_sl": state["current_sl"],
                    "highest_price": state.get("highest_price"),
                    "lowest_price": state.get("lowest_price"),
                }
            )
            with self._lock:
                if saved is None:
                    own_levels.discard(_level(state))
                elif not self._syncs_in_flight:
                    own_levels.intersection_update({_level(state)})
        except Exception as e:
            logger.debug("Trailing persist failed for %s: %s", key, e)
        finally:
            self._remove_session("database.scalping_db")
        self._emit_update(key, state, throttled=True)

    # ------------------------------------------------------------------ exit
    def _dispatch_exit(self, key: str, state: dict, reason: str | None, ltp: float) -> None:
        now = time.monotonic()
        # The in-flight check and its marker are one decision, made under the
        # lock: exit workers clear the marker from their own threads.
        with self._lock:
            if self._states.get(key) is not state:
                # Cleared (or replaced by a sync) since the tick decided: an
                # exit already completed for it, or the next tick re-decides.
                return
            run = self._new_run(key, state)
            if run.exit_key in self._to_delete or run.exit_key in self._exit_inflight:
                return
            unfinished = self._exits.get(run.exit_key)
            if unfinished is not None and unfinished.stopped:
                return
            if self._is_held(run.exit_key):
                self._closing[run.exit_key].has_fired = True
                return
            last = self._last_exit_attempt.get(key)
            if last is not None and now - last < self._retry_wait(unfinished):
                return
            if now < self._waits_until.get(run.exit_key, 0.0):
                return
            if unfinished is not None and last is not None and now - last > EXIT_QUIET_SEC:
                self._exits[run.exit_key] = replace(unfinished, failures=0, told_to_wait=False)
            self._last_exit_attempt[key] = now
            self._exit_inflight[run.exit_key] = run
            snapshot = dict(state)
        worker = threading.Thread(
            target=self._exit_worker,
            args=(key, snapshot, reason, ltp, run),
            name=f"scalping-exit-{snapshot.get('symbol')}",
            daemon=True,
        )
        try:
            worker.start()
        except RuntimeError:
            logger.exception("The exit of %s could not start, the next price tries again", key)
            with self._lock:
                del self._exit_inflight[run.exit_key]
                if last is None:
                    del self._last_exit_attempt[key]
                else:
                    self._last_exit_attempt[key] = last

    def _exit_worker(
        self,
        key: str,
        state: dict,
        reason: str | None,
        ltp: float,
        run: _ExitRun | None = None,
    ) -> None:
        symbol = state["symbol"]
        run = run or self._new_run(key, state)
        look_later: Callable[[], None] | None = None
        try:
            # Guard the detection->exit race: only act if the GLOBAL mode still matches
            # this SL's mode. Exit routing (place_order/positionbook) follows the live
            # get_analyze_mode(); if the user toggled analyze/live since detection, this
            # SL now belongs to the other mode — skip (don't clear) so we never act on,
            # or wrongly clear, the wrong mode's position. It'll be re-evaluated on a
            # tick once the mode matches again.
            sl_mode = state.get("mode")
            cur_mode = self._mode()
            if sl_mode and cur_mode is not None and sl_mode != cur_mode:
                logger.info(
                    "Scalping auto-exit for %s skipped — mode changed (SL=%s, current=%s)",
                    symbol,
                    sl_mode,
                    cur_mode,
                )
                return
            auth = self._resolve_auth()
            if auth is None:
                logger.error(
                    "Scalping auto-exit for %s: no auth (not logged in) — will retry", symbol
                )
                return
            net_qty = self._live_net_qty(run, auth)
            run.seen_at = time.monotonic()
            if not self._is_mode(run.mode):
                logger.info("Scalping auto-exit for %s skipped, the mode changed", symbol)
            elif net_qty is None:
                logger.error(
                    "Scalping auto-exit for %s: the position could not be read, "
                    "the stop stays on and is tried again",
                    symbol,
                )
                self._note_failure(run, "The position could not be read, so nothing was sent.")
            elif net_qty == 0:
                self._finish_flat(run, spare_new_stop=True)
                logger.info("Scalping SL for %s already flat, cleared", symbol)
            else:
                look_later = self._close(run, net_qty, auth, reason or "sl", ltp)
        except Exception as e:
            logger.exception("Scalping auto-exit error for %s: %s", symbol, e)
        finally:
            # Not in the middle of a save, which has to see that this ran.
            with self.exit_writes, self._lock:
                self._end_run(run)
            self._remove_sessions()
        self._tell(run)
        if look_later is not None:
            look_later()
            self._tell(run)
        self._remind(run)

    def _close(
        self, run: _ExitRun, net_qty: int | float, auth: Auth, reason: str, ltp: float
    ) -> Callable[[], None] | None:
        """Send what may go out for ``run``, and keep a record of what became of it.

        Returns:
            A look at the position to take once the orders had time to fill, or None.
        """
        symbol, exchange, product = run.leg
        action = "SELL" if net_qty > 0 else "BUY"
        before = self._so_far(run, action, abs(net_qty))
        if before is None:
            self._end_reversed(run)
            return None
        quantity = before.sendable(abs(net_qty))
        if quantity == 0:
            return None
        run.told_to_wait = before.told_to_wait

        def starting(sizes: Sequence[int], answered: Sequence[OrderOutcome]) -> bool:
            started = before.start(sizes)
            if not self._keep(run, before, started) or not self._may_send(run, started, answered):
                self._put_back(run, started)
                return False
            if not run.told_to_wait:
                self._watch_for_silence(run, answered)
            return True

        answer = send_exit(run.leg, action, quantity, auth, starting, partial(self._may_send, run))
        with run.telling:
            run.is_sending = False
        with self._lock:
            has_started = run.started is not None
            if has_started and run.told_to_wait and not before.told_to_wait:
                run.started = replace(run.started, told="", told_to_wait=True)
        if not has_started:
            logger.info("Scalping auto-exit for %s called off", symbol)
            return None
        if answer.queued:
            self._finish(run, "The exit waits for your approval.")
            logger.info("Scalping auto-exit for %s waits for approval", symbol)
            return None
        after = self._conclude(run, answer.orders)
        if not after.state:
            if not self._finish(run, ALL_WENT_OUT, has_sent=True):
                self._tell_removed(run, after)
            logger.info(
                "Scalping auto-exit (%s) %s %s %s @~%.2f", reason, action, symbol, quantity, ltp
            )
            has_more = before.gone or run.by_hand or self._has_new_entries(run.exit_key)
            texts = f"The stop sent orders for the {after.covered} it covered.", ADDED_TO_IT
            return partial(self._look_for_more, run, action, texts) if has_more else None
        logger.error("Scalping auto-exit for %s not finished: %s", symbol, after.message)
        if self._is_removed(run):
            self._tell_removed(run, after)
            return None
        self._write_down(run.exit_key, run.leg)
        self._emit_update(run.key, None, symbol=symbol, exchange=exchange, product=product)
        is_unclear = len(after.unknown) > len(before.unknown)
        return partial(self._look_again, run) if is_unclear or run.is_called_off else None

    def _so_far(
        self, run: _ExitRun, action: str, open_quantity: int | float
    ) -> StopExit | None:
        """What was sent before ``run`` for a position a read has shown with ``open_quantity``.

        None when that is on the other side now.
        """
        with self._lock:
            before = self._exits.get(run.exit_key) or StopExit(action)
            last = self._last.get(run.exit_key)
            close = self._unfinished_close(run.exit_key, action)
            if before.action not in ("", action):
                return None
            if close is not None and not before.gone:
                before = close.for_stop(before, self._opened_beside(close))
            before = replace(before, action=action).seeing(open_quantity)
            run.seen = before.covered if before.gone else open_quantity
            if before.gone and last is not None:
                run.seen_at, run.seen = last.run.seen_at, last.run.seen
            return before

    def _may_send(
        self,
        run: _ExitRun,
        started: StopExit | None = None,
        answers: Sequence[OrderOutcome] = (),
    ) -> bool:
        """Whether the next order of an exit may go out.

        While the trader's Close is under way this waits, and it goes on when
        that has sent nothing: then nothing else protects the position. Orders
        go to the account of the mode OpenAlgo is in now, so nothing is sent
        once that is not the stop's. The first order brings ``started`` and
        ``answers``, which a Close that comes goes by.
        """
        run.is_waiting = False
        while True:
            is_its_mode = self._is_mode(run.mode)
            with self._lock:
                is_ended = self._is_ended(run)
                run.is_held = not is_ended and self._is_held(run.exit_key)
                if not run.is_held:
                    if is_ended or not is_its_mode:
                        return False
                    if started is not None:
                        run.started, run.answers = started, answers
                    run.released += 1
                    run.released_at = time.monotonic()
                    run.is_waiting = True
                    return True
            time.sleep(CLOSE_POLL_SEC)

    def _is_ended(self, run: _ExitRun) -> bool:
        """Whether the trader has ended an exit, by a Close or by removing its stop.
        Takes the lock held."""
        return self._is_removed(run) or run.is_called_off

    def _is_removed(self, run: _ExitRun) -> bool:
        """Whether the stop of an exit is gone, or another one now."""
        with self._lock:
            return self._is_void(run) or run.stop_now is _StopNow.REMOVED

    def _is_mode(self, mode: str) -> bool:
        """Whether OpenAlgo trades in ``mode`` now. The order services refuse when nobody knows."""
        return not mode or self._mode() in (None, mode)

    def _conclude(self, run: _ExitRun, orders: Sequence[OrderOutcome]) -> StopExit:
        """Put on record where an exit stands, once its orders are answered.

        A Close that is under way ends first, because it can have sent for the
        same position. The database follows with :meth:`_write_down`.
        """
        while True:
            with self._lock:
                if not self._is_held(run.exit_key):
                    now = time.monotonic()
                    after = run.ended_with(orders, now)
                    run.is_concluded = True
                    self._last[run.exit_key] = _Ended(run, after, now)
                    if not self._is_removed(run):
                        self._exits[run.exit_key] = after
                    return after
            time.sleep(CLOSE_POLL_SEC)

    def _put_back(self, run: _ExitRun, started: StopExit) -> None:
        """Have what was on record before an exit that sent nothing, unless a Close changed it."""
        with self._lock:
            if self._is_removed(run) or self._exits.get(run.exit_key) is not started:
                return
            if run.before is not None and (run.before.gone or run.before.refused):
                self._exits[run.exit_key] = run.before
            else:
                del self._exits[run.exit_key]
        self._write_down(run.exit_key, run.leg)

    def _write_down(self, exit_key: tuple[str, str], leg: Leg) -> None:
        """Bring the database up to date with what is on record for an exit, if anything."""
        from database.scalping_db import forget_stop_exit

        with self._may_write_exits() as can_save:
            if not can_save:
                return
            with self._lock:
                is_on_record = exit_key in self._exits
            if is_on_record:
                self._save_exit(exit_key, leg)
            else:
                forget_stop_exit(*leg, exit_key[1])
                self._remove_session("database.scalping_db")

    def _watch_for_silence(self, run: _ExitRun, answered: Sequence[OrderOutcome]) -> None:
        """Have the trader told when an order of ``run`` gets no answer. Holds no order back."""
        run.is_sending = True
        try:
            threading.Thread(
                target=self._tell_of_silence,
                args=(run, answered),
                name="scalping-silence",
                daemon=True,
            ).start()
        except RuntimeError:
            logger.exception("Nobody watches how long the broker takes for %s", run.leg.symbol)

    def _tell_of_silence(self, run: _ExitRun, answered: Sequence[OrderOutcome]) -> None:
        seen, since = 0, time.monotonic()
        while time.monotonic() - since < NO_ANSWER_SEC:
            time.sleep(1.0)
            if not run.is_sending:
                return
            if len(answered) > seen or run.is_held:
                seen, since = len(answered), time.monotonic()
        with run.telling:
            if not run.is_sending or run.told_to_wait:
                return
            run.told_to_wait = True
            self._notify(
                run,
                "error",
                "No answer from the broker yet for 1 order of this exit. Check the order book. "
                "Wait for the next message before you close anything yourself.",
                urgent=True,
            )

    def _look_again(self, run: _ExitRun) -> None:
        """See how the position stands once the orders had time to fill."""
        time.sleep(FILL_WAIT_SEC)
        self._still_open(run)

    def _still_open(self, run: _ExitRun) -> bool:
        """Whether a read shows the position of an unfinished exit still open.

        A read that shows it closed ends the exit, and its stop goes with it. One
        that shows the other side is told: more was closed than was open.
        """
        with self._lock:
            if self._is_void(run):
                return False
        net_qty = self._read_position(run)
        with self._lock:
            unfinished = self._exits.get(run.exit_key)
            if (
                net_qty is None
                or unfinished is None
                or self._is_void(run)
                or run.exit_key in self._exit_inflight
                or self._is_held(run.exit_key)
            ):
                return False
            is_reversed = net_qty != 0 and unfinished.action == ("BUY" if net_qty > 0 else "SELL")
            is_open = net_qty != 0 and not is_reversed
            if is_open:
                self._exits[run.exit_key] = unfinished.seeing(abs(net_qty))
        if net_qty == 0:
            self._finish_flat(run)
        elif is_reversed:
            self._notify(
                run,
                "error",
                f"The position book shows {abs(net_qty)} open on the other side, so more was "
                "closed than was open. Check the order book and the position.",
                urgent=True,
            )
        return is_open

    def _look_for_more(
        self, run: _ExitRun, action: str, texts: tuple[str, str], is_urgent: bool = True
    ) -> None:
        """Tell the trader when something is open after their stop was taken off.

        They may have added to the position since the stop or the browser knew its
        size, and the position book may have been late. What they have opened since
        then, and what they were told before, is no news.

        Args:
            run: What took the stop off.
            action: BUY or SELL, the side that closed the position.
            texts: What has happened, and what it means that something is open.
            is_urgent: A position that could not be read goes to the alert channels too.
        """
        if not self._is_last_to_look(run) or not self._is_mode(run.mode):
            return
        net_qty = self._read_position(run, in_time=True)
        shown = net_qty if net_qty is None or action == "SELL" else -net_qty
        with self._lock:
            if run.key in self._states or self._taken_off[run.exit_key] is not run:
                return
            last = self._last.get(run.exit_key)
            opened = self._opened_beside(last) if last is not None else 0
            said, is_open = self._what_is_open(run, action, shown, opened)
            run.told_open = max(run.told_open, opened, is_open)
        if not said:
            return
        meaning = texts[1] if shown is not None and shown == is_open else ""
        text = " ".join(filter(None, (run.said, texts[0], said, meaning)))
        self._notify(run, "error", text, urgent=is_urgent or shown is not None)

    def _what_is_open(
        self, run: _ExitRun, action: str, shown: int | None, opened: int
    ) -> tuple[str, int]:
        """What a read some time after ``run`` says to the trader. Takes the lock held.

        Args:
            run: What took the stop off.
            action: BUY or SELL, the side that closed the position.
            shown: How much is open by that read, None when it failed.
            opened: How much they have opened since for certain.

        Returns:
            The text, empty when it is no news, and how much it says is open.
        """
        if shown is None:
            return "The position could not be read after that. Check that nothing is open.", 0
        if shown < 0:
            return (
                f"The position book shows {-shown} open on the other side, so more was "
                "closed than was open. Check the order book and the position."
            ), 0
        if shown > max(run.told_open, opened):
            return f"The position book still shows {shown} open; it may be late.", shown
        # A book without their last orders cannot tell whether the ones before were closed.
        before = self._opened_before(run, action) if shown < opened else 0
        if before <= 0 or opened + before <= run.told_open:
            return "", 0
        return (
            "The position book is late. If it did not show the "
            f"{before} you opened shortly before that either, they have no stop."
        ), opened + before

    def _opened_before(self, run: _ExitRun, action: str) -> int:
        """What the page opened lately that ``run`` may have gone out for. Takes the lock held."""
        entries = self._entries.get(run.exit_key, ())
        bought = sum(
            entry.quantity
            for entry in entries
            if entry.asked_at < run.seen_at and self._is_recent(entry)
        )
        return bought if action == "SELL" else -bought

    def _is_last_to_look(self, run: _ExitRun) -> bool:
        """Wait until the last orders for a position had time to fill.

        Returns:
            False when a stop was taken off since ``run`` did that, which has its own look.
        """
        since = time.monotonic()
        while True:
            with self._lock:
                if self._taken_off[run.exit_key] is not run:
                    return False
                is_closing = self._is_held(run.exit_key)
                last = self._last.get(run.exit_key)
            sent_at = max(since, last.when if last is not None else 0.0)
            wait = sent_at + FILL_WAIT_SEC - time.monotonic()
            if wait <= 0 and not is_closing:
                return True
            time.sleep(max(wait, CLOSE_POLL_SEC))

    def _read_position(self, run: _ExitRun, in_time: bool = False) -> int | None:
        """The leg's signed open quantity some time after its exit, None if unknown.

        ``in_time`` gives the broker no longer than a Close does.
        """
        try:
            mode = self._mode()
            if run.mode and mode is not None and mode != run.mode:
                return None
            auth = self._resolve_auth()
            if auth is None:
                return None
            if in_time:
                net_qty = read_open_quantity_in_time(run.leg, auth)
            else:
                net_qty = self._live_net_qty(run, auth)
            return net_qty if self._is_mode(run.mode) else None
        except Exception:
            logger.exception(
                "The position of %s could not be checked after its exit", run.leg.symbol
            )
            return None
        finally:
            self._remove_sessions()

    def _end_reversed(self, run: _ExitRun) -> None:
        """End an exit whose position the trader has turned to the other side."""
        if self._finish(run, "", spare_new_stop=True):
            self._notify(
                run,
                "error",
                "The position is now on the other side, so the stop sent nothing more and was "
                "removed. What is open now has no stop. Check the order book for orders that "
                "are still open.",
                urgent=True,
            )

    # ---------------------------------------------------------- unfinished exits
    def _new_run(self, key: str, state: dict) -> _ExitRun:
        leg = Leg(state["symbol"], state["exchange"], state["product"])
        mode = state.get("mode") or ""
        with self._lock:
            return _ExitRun(key, leg, mode, self._revisions.get((key, mode), 0))

    def _is_void(self, run: _ExitRun) -> bool:
        """Whether the stop became another one since ``run`` started. Takes the lock held."""
        return self._revisions.get(run.exit_key, 0) != run.revision

    def _end_run(self, run: _ExitRun) -> None:
        """Let the leg's next exit start, after a wait. Takes the lock held.

        The wait gives the position book time to show the orders of this one,
        whichever stop fires next.
        """
        if self._exit_inflight.get(run.exit_key) is run:
            del self._exit_inflight[run.exit_key]
            self._last_exit_attempt[run.key] = time.monotonic()
        if self._is_void(run):
            return
        if run.stop_now is _StopNow.REMOVED:
            self._void_runs(run.exit_key)
        elif run.exit_key in self._exits:
            self._exits[run.exit_key] = self._exits[run.exit_key].interrupted()

    def _keep(self, run: _ExitRun, before: StopExit, started: StopExit) -> bool:
        """Remember what ``run`` is about to send. Returns False when the trader has ended it.

        A record that cannot be saved is kept in memory only: a busy or
        read-only database must not keep a position from being closed.
        """
        with self._may_write_exits() as can_save:
            with self._lock:
                if self._is_ended(run):
                    return False
                run.before = before
                self._exits[run.exit_key] = started
            if can_save:
                self._save_exit(run.exit_key, run.leg)
            return True

    @contextmanager
    def _may_write_exits(self) -> Iterator[bool]:
        """Hold :attr:`exit_writes`, or yield False when that takes too long."""
        can_save = self.exit_writes.acquire(timeout=EXIT_WRITES_WAIT_SEC)
        try:
            yield can_save
        finally:
            if can_save:
                self.exit_writes.release()

    def _save_exit(self, exit_key: tuple[str, str], leg: Leg) -> None:
        """Write down what is on record for an exit. Call it with :attr:`exit_writes` held.

        A Close under way may be closing what the stop could send again, so a
        restart in the middle of it needs the trader.
        """
        from database.scalping_db import save_stop_exit

        with self._lock:
            unfinished = self._exits.get(exit_key)
            is_closing = self._is_closing(exit_key)
        if unfinished is None:
            return
        if is_closing and not unfinished.close_message:
            unfinished = replace(unfinished, close_message=CLOSE_CUT_OFF)
        try:
            save_stop_exit(*leg, exit_key[1], unfinished.to_json())
        finally:
            self._remove_session("database.scalping_db")

    def _note_failure(self, run: _ExitRun, problem: str) -> None:
        """Remember a try that could send nothing. The record on disk stays true without it."""
        with self._lock:
            if not self._is_ended(run):
                unfinished = self._exits.get(run.exit_key) or StopExit("")
                self._exits[run.exit_key] = unfinished.failed(time.monotonic(), problem)

    @staticmethod
    def _retry_wait(unfinished: StopExit | None) -> float:
        """Seconds between two tries of an exit."""
        if unfinished is None or not (unfinished.gone or unfinished.refused):
            return EXIT_RETRY_COOLDOWN_SEC
        doublings = min(max(unfinished.failures - 1, 0), 10)
        return min(EXIT_RETRY_COOLDOWN_SEC * 2**doublings, EXIT_RETRY_LONGEST_SEC)

    def _finish(
        self,
        run: _ExitRun,
        outcome: str,
        spare_new_stop: bool = False,
        later: bool = False,
        has_sent: bool = False,
    ) -> bool:
        """Remove a stop that has done its work, unless it is another one now.

        It is out of memory at once, so it cannot fire again. The database and
        the feed, which can take long, come after that.

        Args:
            run: The attempt that did it.
            outcome: What the trader hears who was told that the stop had not
                closed it, or who changed the stop while it was closing it.
            spare_new_stop: Keep a stop saved during ``run``, and let it start
                afresh: the position it is for is not the one ``run`` was closing.
            later: Leave what can take long to another thread.
            has_sent: It has sent all there was to close, which is on record.

        Returns:
            Whether the stop was removed.
        """
        with self._lock:
            unfinished = self._exits.get(run.exit_key)
            was_told = run.told_to_wait or run.exit_key in self._waits_until
        if unfinished is not None and (unfinished.told or unfinished.told_to_wait):
            was_told = True
        if spare_new_stop and self._leave_new_stop(run):
            return False
        with self._lock:
            if not self._take_off(run.key, run.mode or None, run):
                return False
            run.took_off_at = time.monotonic()
            self._taken_off[run.exit_key] = run
            if has_sent:
                ended = self._last[run.exit_key]
                more = self._opened_beside(ended)
                has_no_stop = f"{more} more is open now, and it has no stop." if more else ""
                run.said = " ".join(filter(None, (ended.sent.said_twice, has_no_stop)))
        self._emit_update(run.key, None, cleared=True, **run.leg._asdict())

        def clean_up() -> None:
            self._delete_removed(run.leg, run.mode or None)
            self._tell_finished(run, outcome, was_told)

        if not later or not self._in_background(clean_up):
            clean_up()
        return True

    def _finish_flat(self, run: _ExitRun, spare_new_stop: bool = False) -> None:
        """Remove the stop of a position that a read shows closed.

        The position book can be too late for what the trader has just opened.
        """
        with self._lock:
            stop = self._states.get(run.key) or {}
            opened = self._opened_lately(run.exit_key, str(stop.get("side") or "BUY").upper())
        if not self._finish(run, "The position is closed.", spare_new_stop=spare_new_stop):
            return
        if opened:
            self._notify(
                run,
                "error",
                "The position book shows nothing open, so the stop was removed. You have opened "
                f"{opened} here in the last minutes. If the book is late, that has no stop.",
                urgent=True,
            )

    def _opened_lately(self, exit_key: tuple[str, str], side: str) -> int:
        """How much of what the page opened on ``side`` a late position book may not show yet.

        An order the other way closes what was opened before it, never what
        comes after. Takes the lock held.
        """
        last = self._last.get(exit_key)
        since = last.run.seen_at if last is not None else 0.0
        opened = 0
        for entry in self._entries.get(exit_key, ()):
            if entry.asked_at >= since and self._is_recent(entry):
                opened = max(0, opened + (entry.quantity if side == "BUY" else -entry.quantity))
        return opened

    def _tell_finished(self, run: _ExitRun, outcome: str, was_told: bool) -> None:
        if run.said:
            text = f"{outcome} {run.said} Check the order book and the position.".lstrip()
            self._notify(run, "error", text, urgent=True)
        elif outcome and run.stop_now is not _StopNow.UNCHANGED:
            did = "Your Close was under way" if run.is_by_trader else "The stop had already fired"
            changed = (
                "removed it"
                if run.stop_now is _StopNow.REMOVED
                else "changed it, so the new level went with it"
            )
            if run.is_by_trader:
                changed = changed.replace("it", "the stop", 1)
            self._notify(run, "warning", f"{did} when you {changed}. {outcome}", urgent=was_told)
        elif outcome and was_told:
            self._notify(run, "success", outcome, urgent=True)

    def _leave_new_stop(self, run: _ExitRun) -> bool:
        """Forget what ``run`` sent if the trader saved a stop during it."""
        from database.scalping_db import forget_stop_exit

        with self.exit_writes:
            with self._lock:
                if self._is_void(run) or run.stop_now is not _StopNow.SAVED:
                    return False
                self._end_run(run)
                self._void_runs(run.exit_key)
            forget_stop_exit(*run.leg, run.mode)
        return True

    def _tell(self, run: _ExitRun, again: bool = False) -> None:
        """Tell the trader once where an unfinished exit stands, and again when that changes."""
        with self._lock:
            unfinished = self._exits.get(run.exit_key)
            if unfinished is None or self._is_void(run) or self._is_closing(run.exit_key):
                return
            failing_for = time.monotonic() - unfinished.failing_since
            can_wait = (
                unfinished.state == "retrying"
                and not unfinished.added
                and not unfinished.told_to_wait
            )
            if not again and (
                unfinished.sending
                or unfinished.news == unfinished.told
                or (can_wait and failing_for < TELL_AFTER_SEC)
            ):
                return
            self._exits[run.exit_key] = replace(unfinished, told=unfinished.news)
            self._name_unclear(run.exit_key, unfinished.unclear)
        self._notify(run, "error", _not_closed(unfinished), urgent=True)

    def _tell_removed(self, run: _ExitRun, after: StopExit) -> None:
        """Tell the trader what an exit has sent whose stop went away during it.

        Whoever was told to wait hears it whatever became of the orders.
        """
        if not (after.gone or run.told_to_wait):
            return
        left = sum(order.quantity for order in after.refused)
        rest = f" {left} is still open and has no stop." if left else ""
        self._notify(
            run,
            "error",
            f"The stop had already fired when you removed it. {describe(after.gone + after.refused)} "
            f"It sends nothing more.{rest} Check the order book and the position.",
            urgent=True,
        )

    def _remind(self, run: _ExitRun) -> None:
        """Tell the trader again, twice, while an order without a clear answer still shows open.

        It takes a quarter of an hour, so call it at the end of a thread.
        """
        with self._lock:
            unfinished = self._exits.get(run.exit_key)
            if (
                unfinished is None
                or not (unfinished.unknown or unfinished.close_message)
                or self._is_void(run)
                or self._reminding.get(run.exit_key) == run.revision
            ):
                return
            self._reminding[run.exit_key] = run.revision
        for wait in REMIND_AFTER_SEC:
            time.sleep(wait)
            if self._still_open(run):
                self._tell(run, again=True)
        with self._lock:
            if self._reminding.get(run.exit_key) == run.revision:
                del self._reminding[run.exit_key]

    def _in_background(self, work: Callable[..., None], *args: object) -> bool:
        """Do something that waits, in a thread of its own. Never raises: orders have gone out.

        Returns:
            Whether a thread could start for it.
        """
        try:
            threading.Thread(target=work, args=args, name="scalping-later", daemon=True).start()
        except RuntimeError:
            logger.exception("No thread could start for what comes later about a stop")
            return False
        return True

    def _load_exits(self, mode: str | None) -> None:
        """Read the exits an earlier run of OpenAlgo did not finish, once per trading mode.

        A failed read is tried again in the background, and stops fire without it.
        """
        if mode is None or mode in self._modes_with_exits_loaded:
            return
        try:
            self._read_exits(mode)
        except Exception:
            logger.exception("Unfinished stop exits could not be read, trying again")
            with self._lock:
                if mode in self._modes_loading_again:
                    return
                self._modes_loading_again.add(mode)
            if not self._in_background(self._keep_loading, mode):
                self._modes_loading_again.discard(mode)

    def _keep_loading(self, mode: str) -> None:
        while mode not in self._modes_with_exits_loaded:
            time.sleep(LOAD_AGAIN_SEC)
            if not self._is_mode(mode):
                continue
            try:
                self._read_exits(mode)
            except Exception as e:
                logger.debug("Unfinished stop exits could still not be read: %s", e)
            finally:
                self._remove_session("database.scalping_db")
        self._modes_loading_again.discard(mode)

    def _read_exits(self, mode: str) -> None:
        """Take in the unfinished exits on file, but for legs something was sent for since."""
        from database.scalping_db import get_stop_exits

        rows = get_stop_exits(mode)
        loaded = []
        with self._lock:
            for row in rows:
                run = self._new_run(_slkey(row["symbol"], row["exchange"], row["product"]), row)
                if any(run.exit_key in newer for newer in (self._revisions, self._exits, self._last)):
                    continue
                self._exits[run.exit_key] = StopExit.after_restart(row["sent"])
                loaded.append((run, self._exits[run.exit_key]))
            self._modes_with_exits_loaded.add(mode)
            self._exits_loaded_at = time.monotonic()
        for run, unfinished in loaded:
            logger.warning("Unfinished stop exit for %s: %s", run.leg.symbol, unfinished.message)
            self._tell(run, again=bool(unfinished.unknown or unfinished.close_message))
            self._emit_update(run.key, None, **run.leg._asdict())
            self._in_background(self._remind, run)

    def unfinished_exits(self, mode: str) -> dict[tuple[str, str, str], StopExit]:
        """The exits of a trading mode that need the trader or are tried again, by leg.

        Whether or not that mode's stops are watched yet, because the page asks
        as soon as OpenAlgo was switched to it.
        """
        with self._lock:
            return {
                _leg_of(key): unfinished
                for (key, exit_mode), unfinished in self._exits.items()
                if exit_mode == mode and unfinished.state
            }

    def save_stop(self, stop: dict) -> dict | None:
        """Save a stop the trader set. Returns it as stored, None when it could not be.

        Nothing an earlier exit left behind holds it back. While an exit or a
        Close is under way, or an exit has sold a part and is tried again, it is
        still for the position that is being closed: that takes the new level,
        and nothing is armed again.

        Raises:
            SQLAlchemyError: The stop until now could not be read. Nothing has changed.
        """
        from database.scalping_db import upsert_sl_state

        leg, mode = Leg(stop["symbol"], stop["exchange"], stop["product"]), stop["mode"]
        exit_key = _slkey(*leg), mode
        with self.exit_writes:
            since = time.monotonic()
            runs = self._under_way(leg, mode)
            goes_on = bool(runs) or self._moves_a_stop_that_sold(leg, stop)
            with self._lock:
                was_removed = exit_key in self._to_delete
                self._to_delete.discard(exit_key)
            saved = upsert_sl_state(stop, set_by_trader=True, exit_under_way=goes_on)
            if saved is not None:
                # The old stop may have fired while the write waited for the database.
                runs = runs or self._under_way(leg, mode, since)
                self._replace_stop(leg, mode, runs, saved, goes_on)
                if runs and saved.get("is_active"):
                    # Removing the stop before had deleted the record from the database.
                    self._save_exit(exit_key, leg)
            elif was_removed:
                with self._lock:
                    self._to_delete.add(exit_key)
        return saved

    def remove_stop(self, leg: Leg, mode: str) -> bool:
        """Remove a stop for the trader. Returns whether there was one.

        Raises:
            SQLAlchemyError: It could not be removed, and it stays on.
        """
        from database.scalping_db import delete_sl_state

        with self.exit_writes:
            since = time.monotonic()
            runs = self._under_way(leg, mode)
            deleted = delete_sl_state(*leg, mode=mode)
            self._replace_stop(leg, mode, runs or self._under_way(leg, mode, since), None)
            with self._lock:
                self._to_delete.discard((_slkey(*leg), mode))
        return deleted

    def arm_again(self, leg: Leg, mode: str) -> bool:
        """Let a stop that waits for the trader fire again. Returns False when it does not wait."""
        from database.scalping_db import forget_stop_exit

        key = _slkey(*leg)
        exit_key = key, mode
        with self.exit_writes:
            with self._lock:
                unfinished = self._exits.get(exit_key)
                if (
                    unfinished is None
                    or not unfinished.stopped
                    or key not in self._states
                    or exit_key in self._exit_inflight
                    or self._is_held(exit_key)
                ):
                    return False
                self._void_runs(exit_key)
            forget_stop_exit(*leg, mode)
        self._emit_update(key, None, **leg._asdict())
        return True

    def _under_way(
        self, leg: Leg, mode: str, since: float | None = None
    ) -> tuple[_ExitRun, ...]:
        """What is closing the position of this stop now, or else has ended ``since``."""
        exit_key = _slkey(*leg), mode
        with self._lock:
            closing = self._closing.get(exit_key)
            under_way = (self._exit_inflight.get(exit_key), closing.run if closing else None)
            runs = tuple(run for run in under_way if run is not None and not self._is_void(run))
            last = self._last.get(exit_key)
            if not runs and since is not None and last is not None and last.when >= since:
                return (last.run,)
            return runs

    def _moves_a_stop_that_sold(self, leg: Leg, stop: dict) -> bool:
        """Whether ``stop`` is a new level for a position of which a part was sold already.

        The rest is tried again. With the same side and entry price it is the
        same position, and a late book may still show what was sold as open.
        Long after the last try it is taken for a new one: the book has caught
        up, and what was added since then would have no stop.
        """
        key = _slkey(*leg)
        with self._lock:
            unfinished = self._exits.get((key, stop["mode"]))
            last_try = self._last_exit_attempt.get(key, self._exits_loaded_at)
            has_unfinished_close = self._unfinished_close((key, stop["mode"])) is not None
        if unfinished is not None and unfinished.gone:
            if unfinished.stopped or time.monotonic() - last_try > EXIT_QUIET_SEC:
                return False
        elif not has_unfinished_close:
            return False
        now = self._stop_until_now(leg, stop["mode"])
        return (
            now is not None
            and bool(stop.get("is_active", True))
            and all(
                stop.get(name, now.get(name)) == now.get(name) for name in ("side", "entry_price")
            )
        )

    def _stop_until_now(self, leg: Leg, mode: str) -> dict | None:
        """The stop of a leg. One saved a moment ago is not watched before the next sync."""
        from database.scalping_db import get_active_sl_states

        with self._lock:
            watched = self._states.get(_slkey(*leg))
        if watched is not None and watched.get("mode") == mode:
            return watched
        stored = get_active_sl_states(mode)
        return next((s for s in stored if (s["symbol"], s["exchange"], s["product"]) == leg), None)

    def _replace_stop(
        self,
        leg: Leg,
        mode: str,
        runs: Sequence[_ExitRun],
        stop: dict | None,
        exit_goes_on: bool = False,
    ) -> None:
        """Watch ``stop`` from now on, or nothing, in place of the leg's stop until now."""
        key = _slkey(*leg)
        is_on = stop is not None and bool(stop.get("is_active"))
        with self._lock:
            for run in runs:
                run.stop_now = _StopNow.SAVED if is_on else _StopNow.REMOVED
            if not runs and not exit_goes_on:
                self._void_runs((key, mode))
            elif not runs and (key, mode) in self._exits:
                self._exits[key, mode] = replace(self._exits[key, mode], failures=0)
            watched = self._states.get(key)
            if watched is None or watched.get("mode") != mode:
                return
            if is_on:
                self._states[key] = dict(stop)
            else:
                del self._states[key]
            self._mark_cleared(key)

    @contextmanager
    def closing(self, legs: Sequence[Leg], mode: str) -> Iterator[Closes]:
        """Have ``legs`` for this request of the trader alone.

        Their stops send nothing meanwhile: an exit under way waits with its next
        order, and none starts. A leg another Close has is left out. So this is
        for a read of the positions, and for the orders of one leg, but not for
        the time a Close all needs for the legs before it.
        """
        own: dict[tuple[str, str], Leg] = {}
        left_out: list[Leg] = []
        try:
            with self._lock:
                for leg in dict.fromkeys(legs):
                    exit_key = _slkey(*leg), mode
                    if exit_key in self._closing:
                        left_out.append(leg)
                        continue
                    run = self._exit_inflight.get(exit_key)
                    has_fired = run is not None and not self._is_void(run)
                    self._closing[exit_key] = _Closing(has_fired)
                    own[exit_key] = leg
            yield Closes(tuple(own.values()), tuple(left_out))
        finally:
            changed = []
            with self._lock:
                closes = {exit_key: self._closing.pop(exit_key).run for exit_key in own}
                for exit_key, run in closes.items():
                    if run is None:
                        continue
                    if exit_key in self._exits or run.before is not None:
                        changed.append(run)
                    # An exit that is still under way needs its record until it ends.
                    if self._is_removed(run) and exit_key not in self._exit_inflight:
                        self._void_runs(exit_key)
            for run in changed:
                self._in_background(self._after_close, run)

    def _is_held(self, exit_key: tuple[str, str]) -> bool:
        """Whether a stop may not send, because the trader is closing. Takes the lock held."""
        return exit_key in self._closing

    def _is_closing(self, exit_key: tuple[str, str]) -> bool:
        """Whether orders of a Close may be on their way. Takes the lock held."""
        closing = self._closing.get(exit_key)
        return closing is not None and closing.run is not None

    def _sending_beside(self, exit_key: tuple[str, str]) -> _ExitRun | None:
        """The exit of the stop that has sent orders and not ended. Takes the lock held."""
        run = self._exit_inflight.get(exit_key)
        if run is None or run.started is None or run.is_concluded or self._is_void(run):
            return None
        return run

    def _unfinished_close(self, exit_key: tuple[str, str], action: str = "") -> _Ended | None:
        """The Close that has left a part of a position to its stop. Takes the lock held.

        A stop that sends then goes by the position book, which can still show
        what that Close has closed.
        """
        last = self._last.get(exit_key)
        if (
            last is None
            or not last.run.is_by_trader
            or not last.sent.state
            or last.sent.action not in ("", action or last.sent.action)
            or self._is_void(last.run)
            or time.monotonic() - last.when > EXIT_QUIET_SEC
        ):
            return None
        return last

    def _name_unclear(self, exit_key: tuple[str, str], quantity: int) -> None:
        """Remember that the trader hears of ``quantity`` without a clear answer now.
        Takes the lock held."""
        if quantity:
            self._named_unclear[exit_key] = time.monotonic(), quantity

    def _after_close(self, run: _ExitRun) -> None:
        """Write down and tell what a Close that is over has left of the stop's exit."""
        self._write_down(run.exit_key, run.leg)
        self._tell(run)
        self._remind(run)

    def call_off(self, leg: Leg, mode: str) -> None:
        """End what a stop is sending, because a read within :meth:`closing` shows nothing open.

        What it has not closed stays on record. It is sent only when a later
        read of the stop itself shows it open.
        """
        if not self._is_mode(mode):
            return
        with self._lock:
            run = self._exit_inflight.get((_slkey(*leg), mode))
            if run is not None:
                run.is_called_off = True

    def opened(
        self, leg: Leg, mode: str, action: str, quantity: int, asked_at: float | None = None
    ) -> None:
        """Hear of an order of the Scalping page that the broker took.

        What it opens is not part of what an exit or a Close went out for before
        the trader pressed. When a stop was taken off while it was on its way,
        they hear that it has none.

        Args:
            leg: What was bought or sold.
            mode: The trading mode.
            action: BUY or SELL.
            quantity: How much.
            asked_at: ``time.monotonic()`` when the trader pressed, now unless given.
        """
        exit_key = _slkey(*leg), mode
        now = time.monotonic()
        asked_at = now if asked_at is None else asked_at
        entry = _Entry(quantity if action == "BUY" else -quantity, asked_at, now)
        with self._lock:
            recent = [e for e in self._entries.get(exit_key, ()) if self._is_recent(e)]
            self._entries[exit_key] = (*recent, entry)
            run = self._taken_off.get(exit_key)
            if run is None or asked_at >= run.took_off_at or exit_key[0] in self._states:
                return
        if asked_at < run.seen_at:
            # It may have been a part of what was closed.
            closes = "SELL" if action == "BUY" else "BUY"
            self._in_background(self._look_for_more, run, closes, (LOST_ITS_STOP, HAS_NO_STOP))
            return
        did = "bought" if action == "BUY" else "sold"
        said = f"{LOST_ITS_STOP} The {quantity} you have {did} has no stop. Check the position."
        self._notify(run, "error", said, urgent=True)

    @staticmethod
    def _is_recent(entry: _Entry) -> bool:
        """Whether the position book may still be too late for an order of the page."""
        return time.monotonic() - entry.answered_at <= EXIT_QUIET_SEC

    def _has_new_entries(self, exit_key: tuple[str, str]) -> bool:
        with self._lock:
            return any(self._is_recent(entry) for entry in self._entries.get(exit_key, ()))

    def _opened_beside(self, ended: _Ended, until: float = math.inf) -> int:
        """How much is open for certain that ``ended`` did not go out for, by the orders of the
        page answered before ``until``. Takes the lock held."""
        run, sent = ended.run, ended.sent
        bought = sum(
            entry.quantity
            for entry in self._entries.get(run.exit_key, ())
            if entry.asked_at >= run.seen_at and entry.answered_at <= until
        )
        added = bought if sent.action == "SELL" else -bought
        return max(0, run.shown_beside, run.left_over + added - (sent.covered - run.seen))

    def is_taken_off(self, leg: Leg, mode: str) -> bool:
        """Whether a stop is gone that the database may still have."""
        with self._lock:
            return (_slkey(*leg), mode) in self._to_delete

    def close_after_read(
        self, leg: Leg, mode: str, net_qty: int, read: BookRead, auth: Auth
    ) -> ExitAnswer | None:
        """Close a leg for the trader that ``read`` showed open.

        When anything was sent for it since then, or that was long ago, it is
        read again first. It closes no more than was open at the first read:
        what the trader has opened since they pressed is not part of it.

        Returns:
            What became of it, or None when another Close has the leg.
        """
        with self.closing([leg], mode) as closes:
            if closes.left_out:
                return None
            exit_key = _slkey(*leg), mode
            with self._lock:
                exit_run = self._exit_inflight.get(exit_key)
                last = self._last.get(exit_key)
                sent_at = max(
                    exit_run.released_at if exit_run is not None else 0.0,
                    last.when if last is not None else 0.0,
                )
            quantity = abs(net_qty)
            if sent_at >= read.asked_at or time.monotonic() - read.asked_at > READ_GOOD_SEC:
                shown = read_open_quantity_in_time(leg, auth)
                if shown is not None and self._is_mode(mode):
                    if shown == 0:
                        self.call_off(leg, mode)
                    quantity = min(quantity, abs(shown)) if shown * net_qty > 0 else 0
                    read = read._replace(shown_later=abs(shown))
            if not quantity:
                return ExitAnswer((), {"status": "success", "message": NOTHING_SENT}, 200)
            action = "SELL" if net_qty > 0 else "BUY"
            return self.close_by_hand(leg, mode, action, quantity, auth, read)

    def close_by_hand(
        self,
        leg: Leg,
        mode: str,
        action: str,
        quantity: int,
        auth: Auth,
        read: BookRead | None = None,
    ) -> ExitAnswer:
        """Close a leg for the trader, in place of what its stop would still send.

        Call it within :meth:`closing`. It leaves out what was closed already,
        and what may be closing now: an order of the stop that is on its way, and
        one without a clear answer the trader has not heard of yet. When every
        order was accepted the stop goes with it. When all was refused it goes
        on, and after a part was refused it goes on with that.

        Args:
            leg: What to close.
            mode: The trading mode.
            action: BUY or SELL, the side that closes it.
            quantity: How much the trader wants to close.
            auth: How to reach the services.
            read: The read the trader's press began with. None when ``quantity``
                is what the browser shows, which is not refreshed while an exit
                is on its way.
        """
        run = self._new_run(_slkey(*leg), {**leg._asdict(), "mode": mode})
        run.is_by_trader = True
        run.seen_at = time.monotonic() if read is None else read.answered_at
        left = self._left_to_close(run, action, quantity, auth, read.asked_at if read else None)
        if left.sends < quantity:
            self._say_less(run, left, quantity)
        if not left.sends:
            return ExitAnswer((), {"status": "success", "message": NOTHING_SENT}, 200)
        with self._lock:
            self._closing[run.exit_key].run = run
            is_on_record = run.exit_key in self._exits
        if is_on_record:
            self._in_background(self._write_down, run.exit_key, leg)
        is_its_mode = True

        def may_send(*_parts: object) -> bool:
            nonlocal is_its_mode
            is_its_mode = self._is_mode(mode)
            return is_its_mode

        answer = ExitAnswer((OrderOutcome(left.sends, Outcome.UNKNOWN),), {}, 500)
        try:
            answer = send_exit(leg, action, left.sends, auth, may_send, may_send)
        finally:
            self._settle_close(run, action, left, answer, (read and read.shown_later) or 0)
        return self._with_advice(run, answer) if is_its_mode else _of_another_mode(answer)

    def _say_less(self, run: _ExitRun, left: _Left, wanted: int) -> None:
        """Tell the trader what their Close leaves out, and why."""
        with self._lock:
            beside = self._sending_beside(run.exit_key)
            if left.on_its_way and beside is not None:
                beside.told_to_wait = True
            if left.unclear and left.known is not None:
                self._name_unclear(run.exit_key, left.known.unclear)
        self._notify(run, "warning", _says_less(left, wanted), of_close=True)

    def _left_to_close(
        self, run: _ExitRun, action: str, quantity: int, auth: Auth, read_at: float | None
    ) -> _Left:
        """What of ``quantity`` a Close sends.

        The position book and the browser can still show what was closed, so
        what is known here counts as well. A read can only lower it.
        """
        exit_key = run.exit_key
        pressed_at = time.monotonic() if read_at is None else read_at
        with self._lock:
            has_exit_beside = self._sending_beside(exit_key) is not None
        shown: int | None = quantity
        if has_exit_beside and read_at is None:
            net_qty = read_open_quantity_in_time(run.leg, auth)
            if not self._is_mode(run.mode):
                net_qty = None
            shown = net_qty if net_qty is None or action == "SELL" else -net_qty
            if shown is not None and shown <= 0:
                self.call_off(run.leg, run.mode)
                return _Left(0, is_flat=True)
        with self._lock:
            beside = self._sending_beside(exit_key)
            on_its_way, order, just_closed = 0, None, False
            if beside is not None and beside.started is not None:
                so_far = beside.so_far()
                more = self._opened_beside(_Ended(beside, so_far, math.inf), pressed_at)
                if shown is not None and not so_far.gone:
                    more = max(more, min(quantity, shown) - so_far.covered)
                known: StopExit | None = so_far.and_more(more)
                order = beside.order_on_its_way
                on_its_way = beside.started.sending[order] if order is not None else 0
            else:
                known, just_closed = self._sent_before(exit_key, action, quantity, pressed_at)
            if known is None or known.action not in ("", action):
                return _Left(quantity, quantity, quantity)
            shown = known.covered if shown is None else shown
            fresh = known.covered - known.accepted - known.unclear - on_its_way
            named_at, named = self._named_unclear.get(exit_key, (pressed_at, 0))
            repeats = min(named, known.unclear) if pressed_at - named_at >= HEARD_SEC else 0
            sends = max(0, min(quantity, shown, fresh + repeats))
        unclear = known.unclear - repeats
        return _Left(sends, fresh, shown, known, on_its_way, order, unclear, just_closed)

    def _sent_before(
        self, exit_key: tuple[str, str], action: str, shown: int, seen_at: float
    ) -> tuple[StopExit | None, bool]:
        """What was sent for a position that still counts, when no exit is under way.
        Takes the lock held.

        Args:
            exit_key: The leg and its mode.
            action: BUY or SELL, the side that closes it.
            shown: How much was shown open. A browser can still show what was closed in
                the broker's app, so beside an unfinished exit that does not count.
            seen_at: ``time.monotonic()`` when the trader pressed. What was sent
                after that always counts.

        Returns:
            The record, and whether it is of a Close a moment ago.
        """
        now = time.monotonic()
        run = self._exit_inflight.get(exit_key)
        unfinished = self._exits.get(exit_key)
        if unfinished is not None and unfinished.sending and run is not None:
            unfinished = run.before
        last_try = self._last_exit_attempt.get(exit_key[0], self._exits_loaded_at)
        last = self._last.get(exit_key)
        opened = self._opened_beside(last, seen_at) if last is not None else 0
        if unfinished is not None and unfinished.gone:
            is_recent = now - last_try <= EXIT_QUIET_SEC or last_try >= seen_at
            return (unfinished.and_more(opened) if is_recent else None), False
        if last is None or last.sent.action != action:
            return None, False
        sent = last.sent
        if last.when <= seen_at - JUST_CLOSED_SEC:
            if not sent.unknown or now - last.when > EXIT_QUIET_SEC:
                return None, False
            sent = replace(sent, gone=sent.unknown)
        more = max(opened, shown - sent.covered)
        return sent.and_more(more), last.run.is_by_trader and sent.accepted > 0

    def _settle_close(
        self, run: _ExitRun, action: str, left: _Left, answer: ExitAnswer, shown: int
    ) -> None:
        """Bring the leg's stop up to date with what the trader's own Close has sent.

        An exit that is under way takes it in when it ends. ``shown`` is how much a read
        after the one the Close goes by has shown open.
        """
        if answer.all_refused:
            self._show_waiting(run)
            return
        now = time.monotonic()
        with self._lock:
            closing = self._closing[run.exit_key]
            self._note_repeats(run.exit_key, left, answer)
            beside = self._sending_beside(run.exit_key)
            if beside is not None:
                beside.by_hand += (_ByHand(answer.orders, left.fresh, left.order),)
                beside.is_called_off = True
                return
            waiting = self._exit_inflight.get(run.exit_key)
            before = self._exits.get(run.exit_key)
            if waiting is not None and waiting.started is None:
                waiting.is_called_off = True
                before = waiting.before or before
                run.before = waiting.before
            had_sent = before is not None and bool(before.gone or before.refused)
            has_stop = self._has_stop(run)
            after = replace(left.known or StopExit(action), action=action)
            after = after.after_close(answer.orders, left.fresh, now)
            if not answer.queued:
                run.seen, run.shown_beside = after.covered, shown - after.covered
                run.left_over = max(0, left.fresh - sum(order.quantity for order in answer.orders))
                self._last[run.exit_key] = _Ended(run, after, now)
                self._last_exit_attempt[run.key] = now
            has_fired = had_sent or closing.has_fired
            is_over = has_fired if answer.queued else not after.state
            if has_stop and not is_over and not answer.queued:
                self._leave_to_stop(run, after, answer, had_sent, has_fired)
            is_waiting = run.exit_key in self._waits_until
        if has_stop and is_over:
            if answer.queued:
                self._finish(run, "Your Close waits for your approval.", later=True)
                return
            if self._finish(run, ALL_WENT_OUT, later=True, has_sent=True):
                texts = ("Your Close has gone out.", HAS_NO_STOP)
                self._in_background(self._look_for_more, run, action, texts, has_fired)
        elif has_stop:
            self._emit_update(run.key, None, **run.leg._asdict())
            if is_waiting and answer.of(Outcome.UNKNOWN):
                self._tell_unclear(run, answer)
        elif after.repeated > (left.known.repeated if left.known else 0):
            run.said = after.said_twice
            self._tell_finished(run, "", False)

    def _has_stop(self, run: _ExitRun) -> bool:
        """Whether a stop is on for the leg and mode of ``run``. Takes the lock held."""
        state = self._states.get(run.key)
        return (
            state is not None
            and (state.get("mode") or "") == run.mode
            and run.exit_key not in self._to_delete
            and not self._is_removed(run)
        )

    def _note_repeats(self, exit_key: tuple[str, str], left: _Left, answer: ExitAnswer) -> None:
        """Keep up which orders without a clear answer the trader has heard of.
        Takes the lock held."""
        sent = sum(order.quantity for order in answer.of(Outcome.ACCEPTED, Outcome.UNKNOWN))
        named_at, named = self._named_unclear.get(exit_key, (0.0, 0))
        named = max(0, named - max(0, sent - left.fresh))
        self._named_unclear[exit_key] = named_at, named
        unclear = sum(order.quantity for order in answer.of(Outcome.UNKNOWN))
        if unclear:
            self._name_unclear(exit_key, named + unclear)

    def _leave_to_stop(
        self, run: _ExitRun, after: StopExit, answer: ExitAnswer, had_sent: bool, has_fired: bool
    ) -> None:
        """Have the stop go on with what a Close has left of the position. Takes the lock held.

        A stop that has sent nothing stays armed. It waits after a Close without
        a clear answer, so that the position book can show what became of it.
        """
        if had_sent or (has_fired and not after.unknown):
            self._exits[run.exit_key] = after
            self._waits_until.pop(run.exit_key, None)
            return
        self._exits.pop(run.exit_key, None)
        if answer.of(Outcome.UNKNOWN):
            self._waits_until[run.exit_key] = time.monotonic() + UNCLEAR_CLOSE_SEC

    def _tell_unclear(self, run: _ExitRun, answer: ExitAnswer) -> None:
        unclear = sum(order.quantity for order in answer.of(Outcome.UNKNOWN))
        self._notify(
            run,
            "error",
            f"Your Close got no clear answer for {unclear}, so that may have been placed. "
            f"{STOP_WAITS} Look in your order book.",
            urgent=True,
        )

    def _with_advice(self, run: _ExitRun, answer: ExitAnswer) -> ExitAnswer:
        """The answer to a Close that did not get everything closed, with what comes now."""
        if answer.complete:
            return answer
        refused = sum(order.quantity for order in answer.of(Outcome.REFUSED))
        with self._lock:
            has_stop = self._has_stop(run)
            unfinished = self._exits.get(run.exit_key)
            has_fired = self._closing[run.exit_key].has_fired or unfinished is not None
            is_waiting = run.exit_key in self._waits_until
        if answer.of(Outcome.UNKNOWN):
            advice = f"{STOP_WAITS} {PRESS_AGAIN}" if has_stop and is_waiting else PRESS_AGAIN
            return replace(answer, advice=advice)
        if has_stop and unfinished is not None and unfinished.stopped:
            advice = f"{refused} is still open. {ARM_AGAIN}"
        elif has_stop and has_fired:
            advice = f"{refused} is still open, and the stop goes on trying to close it."
        elif has_stop:
            advice = f"{refused} is still open, and the stop stays on for it."
        else:
            advice = f"{refused} is still open, without a stop. {CLOSE_THE_REST}"
        response = answer.response
        if has_fired:
            said = str(response.get("message") or "The order was refused").rstrip(". ")
            response = {**response, "message": f"{said}. {advice}"}
        return replace(answer, response=response, advice=advice)

    # ------------------------------------------------------------------ telling the trader
    def _notify(
        self,
        run: _ExitRun,
        status: str,
        message: str,
        urgent: bool = False,
        of_close: bool = False,
    ) -> None:
        """Say something in the browser. ``urgent`` goes to the alert channels too, and an
        urgent error stays in the browser until the trader closes it. ``of_close`` is about
        one press of Close, and leaves what is shown about the stop alone."""
        notice = {"status": status, "message": message, "stays": urgent and status == "error"}
        if of_close:
            notice["id"] = f"close:{run.key}"
        self._show(run, notice)
        if not urgent:
            return
        try:
            bus.publish(
                StopExitEvent(
                    **run.leg._asdict(),
                    username=self._username(),
                    mode=run.mode,
                    text=message,
                    needs_trader=status == "error",
                )
            )
        except Exception:
            logger.exception("The alert channels were not told about %s", run.leg.symbol)

    def _show(self, run: _ExitRun, notice: dict, **to: str) -> None:
        """Show a notice about a stop in the browser, in place of the one before it."""
        try:
            from extensions import socketio

            socketio.emit(
                "order_notification",
                {"symbol": run.leg.symbol, "id": f"stop-exit:{run.key}", **notice},
                **to,
            )
        except Exception as e:
            logger.debug("Stop exit notice emit failed: %s", e)

    def show_unfinished(self, sid: str) -> None:
        """Show a browser that connects which stops wait for the trader."""
        with self._lock:
            runs = [self._new_run(key, state) for key, state in self._states.items()]
        for run in runs:
            self._show_waiting(run, seen_before=True, to=sid)

    def _show_waiting(self, run: _ExitRun, seen_before: bool = False, **to: str) -> None:
        """Show that a stop waits for the trader, if it does."""
        with self._lock:
            unfinished = self._exits.get(run.exit_key)
        if unfinished is None or not (unfinished.unknown or unfinished.close_message):
            return
        notice = {"status": "error", "message": _not_closed(unfinished), "stays": True}
        self._show(run, {**notice, "seen_before": True} if seen_before else notice, **to)

    def _void_runs(self, exit_key: tuple[str, str]) -> None:
        """Forget what a stop's exits sent, and keep one under way from recording more.
        Takes the lock held."""
        self._revisions[exit_key] = self._revisions.get(exit_key, 0) + 1
        self._exits.pop(exit_key, None)
        self._waits_until.pop(exit_key, None)
        self._named_unclear.pop(exit_key, None)

    def _mark_cleared(self, key: str) -> None:
        """Tell a sync that is reading the database now that its row for ``key`` is
        out of date. Takes the lock held."""
        self._clear_gen += 1
        if self._syncs_in_flight:
            self._cleared[key] = self._clear_gen

    def _take_off(self, key: str, mode: str | None, run: _ExitRun | None = None) -> bool:
        """Have a stop never fire again. The database follows with :meth:`_delete_removed`.

        Returns:
            False when ``run`` is void, so the stop is not its to remove.
        """
        exit_key = key, mode or ""
        with self._lock:
            if run is not None and self._is_void(run):
                return False
            state = self._states.get(key)
            if state is None or not mode or state.get("mode") in (None, mode):
                self._states.pop(key, None)
                self._last_persist.pop(key, None)
                self._last_emit.pop(key, None)
                self._mark_cleared(key)
            if run is not None:
                self._end_run(run)
            self._void_runs(exit_key)
            self._to_delete.add(exit_key)
        return True

    def _delete_removed(self, leg: Leg, mode: str | None) -> None:
        """Take a removed stop out of the database and the feed, unless a new one was saved.

        Until that is done a sync can bring the row back, which cannot fire.
        """
        if not self._try_to_delete(leg, mode):
            self._in_background(self._keep_deleting, leg, mode)
        symkey = _symkey(leg.symbol, leg.exchange)
        with self._lock:
            # Drop the feed subscription if no other leg needs this symbol.
            # Decided here, done after the release: the unsubscribe waits for
            # the proxy's ack, and ticks for every symbol wait on this lock.
            need_unsub = symkey in self._subscribed and not self._is_wanted(symkey)
        if not need_unsub:
            return
        self._unsubscribe({symkey})
        # A stop saved for the same symbol while the unsubscribe was in flight
        # saw it still subscribed and did not subscribe again.
        with self._lock:
            wanted_again = symkey not in self._subscribed and self._is_wanted(symkey)
        if wanted_again:
            self._subscribe({symkey})

    def _is_wanted(self, symkey: str) -> bool:
        """Whether a stop needs the prices of a symbol. Takes the lock held."""
        return any(_symkey(s["symbol"], s["exchange"]) == symkey for s in self._states.values())

    def _try_to_delete(self, leg: Leg, mode: str | None) -> bool:
        """Delete a removed stop. Returns False when the database would not."""
        from database.scalping_db import delete_sl_state

        exit_key = _slkey(*leg), mode or ""
        with self.exit_writes:
            with self._lock:
                if exit_key not in self._to_delete:
                    return True
            try:
                delete_sl_state(*leg, mode=mode)
            except Exception:
                logger.exception("The removed stop of %s is still in the database", leg.symbol)
                return False
            finally:
                self._remove_session("database.scalping_db")
            with self._lock:
                self._to_delete.discard(exit_key)
                state = self._states.get(exit_key[0])
                if state is not None and state.get("mode") == mode:
                    del self._states[exit_key[0]]
                if state is None or state.get("mode") == mode:
                    self._mark_cleared(exit_key[0])
        return True

    def _keep_deleting(self, leg: Leg, mode: str | None) -> None:
        for wait in DELETE_AGAIN_SEC:
            time.sleep(wait)
            if self._try_to_delete(leg, mode):
                return

    def _clear_state(
        self, key: str, symbol: str, exchange: str, product: str, mode: str | None = None
    ) -> None:
        """Remove a stop from memory, the database and the feed."""
        leg = Leg(symbol, exchange, product)
        self._take_off(key, mode)
        self._delete_removed(leg, mode)
        self._emit_update(key, None, cleared=True, **leg._asdict())

    # ------------------------------------------------------------------ emit
    def _emit_update(
        self,
        key: str,
        state: dict | None,
        throttled: bool = False,
        cleared: bool = False,
        symbol: str | None = None,
        exchange: str | None = None,
        product: str | None = None,
    ) -> None:
        if throttled:
            now = time.monotonic()
            with self._lock:
                if now - self._last_emit.get(key, 0.0) < EMIT_THROTTLE_SEC:
                    return
                self._last_emit[key] = now
        try:
            from extensions import socketio

            payload = {
                "symbol": symbol or (state or {}).get("symbol"),
                "exchange": exchange or (state or {}).get("exchange"),
                "product": product or (state or {}).get("product"),
                "cleared": cleared,
            }
            if state is not None:
                payload["current_sl"] = state.get("current_sl")
                payload["target"] = state.get("target")
            socketio.emit("scalping_sl_update", payload)
        except Exception as e:
            logger.debug("scalping_sl_update emit failed: %s", e)

    # ------------------------------------------------------------------ helpers
    def _live_net_qty(self, run: _ExitRun, auth: Auth) -> int | float | None:
        """The leg's signed open quantity, or None when it could not be read. None is not flat."""
        return read_open_quantity(run.leg, auth)

    def _mode(self) -> str | None:
        """Current trading mode ('analyze'/'live') for segregating SLs.

        NOT cached here on purpose: get_analyze_mode() is already TTL-cached AND
        invalidated on toggle (set_analyze_mode), so it's both cheap and fresh. A
        local cache would create a window where breach detection (cached mode) and
        exit routing (live get_analyze_mode) disagree right after a toggle — which
        could clear/act on the wrong mode's SL and drop protection. Returns None if
        undeterminable; callers then degrade safely (the exit worker's live-position
        check + the per-exit mode guard still protect).
        """
        try:
            from database.settings_db import get_analyze_mode

            return "analyze" if get_analyze_mode() else "live"
        except Exception:
            return None
        finally:
            self._remove_session("database.settings_db")

    def _is_logged_out(self) -> bool:
        from utils.broker_keys import is_logged_out

        try:
            return is_logged_out()
        finally:
            self._remove_session("database.auth_db")

    def _resolve_api_key(self) -> str | None:
        from database.auth_db import get_api_key_for_tradingview
        from database.user_db import find_user_by_username

        try:
            user = find_user_by_username()
            if not user:
                return None
            return get_api_key_for_tradingview(user.username)
        finally:
            self._remove_session("database.user_db")
            self._remove_session("database.auth_db")

    def _resolve_auth(self):
        """Resolve (api_key, auth_token, broker) for positionbook + exits.

        Pass the api_key ONLY (auth_token/broker None) and let the service layer
        route by mode — sandbox in analyze mode, live otherwise. Required because
        place_order validates a mandatory `apikey` regardless of auth path, and
        get_positionbook routes by param presence (auth_token+broker would force
        the live book and hide sandbox positions). Returns None if no api_key.
        """
        from database.auth_db import get_api_key_for_tradingview
        from database.user_db import find_user_by_username

        try:
            user = find_user_by_username()
            if not user:
                return None
            api_key = get_api_key_for_tradingview(user.username)
            if not api_key:
                return None
            return api_key, None, None
        finally:
            self._remove_session("database.user_db")

    def _username(self) -> str:
        from database.user_db import find_user_by_username

        try:
            user = find_user_by_username()
            return user.username if user else ""
        finally:
            self._remove_session("database.user_db")

    def _remove_session(self, module_name: str) -> None:
        try:
            import importlib

            mod = importlib.import_module(module_name)
            sess = getattr(mod, "db_session", None)
            if sess is not None:
                sess.remove()
        except Exception:
            pass

    def _remove_sessions(self) -> None:
        for module_name in (
            "database.scalping_db",
            "database.symbol",
            "database.user_db",
            "database.auth_db",
            "database.settings_db",
        ):
            self._remove_session(module_name)


# Module-level singleton + accessors.
scalping_risk_monitor = ScalpingRiskMonitor()


def get_scalping_risk_monitor() -> ScalpingRiskMonitor:
    return scalping_risk_monitor


def start_scalping_risk_monitor() -> None:
    """Start (initial sync) the singleton monitor. Safe to call multiple times."""
    get_scalping_risk_monitor().start()


def notify_sl_changed() -> None:
    """Event hook: an SL was saved/deleted or the mode set: reconcile the watched symbol set.

    Non-blocking: schedules the reconcile on the monitor's background worker so the
    HTTP request that triggered it returns immediately (sync() does blocking WS
    subscribe calls and must never run on a request thread).
    """
    try:
        get_scalping_risk_monitor().request_sync()
    except Exception as e:
        logger.debug("Scalping risk monitor sync skipped: %s", e)
