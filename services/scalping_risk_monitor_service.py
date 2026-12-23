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
(blueprints.scalping._reducing_exit) sized to the CURRENT live position, then
clears the SL only on a confirmed exit.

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
import threading
import time

from utils import real_threading as _real_threading
from utils.logging import get_logger

logger = get_logger(__name__)

FEED_WAITS_SEC = (5.0, 10.0, 30.0, 60.0)  # between looks for missing prices, the last one repeats
CONNECT_EVERY = 30  # of the looks nobody asked for, the ones that connect though logged out
QUIET_SEC = 120.0  # after this long without trouble, the waits start small again
EXIT_LOOK_SEC = 1.0  # between looks while the exit of a leg is under way
LEVEL_FIELDS = ("current_sl", "highest_price", "lowest_price")
#: In a watched stop: the levels its row can hold that no trader set.
OWN_LEVELS = "_own_levels"

MIN_TRAIL_PROFIT = 1.0  # don't trail until >= 1 in profit (matches the UI engine)
PERSIST_THROTTLE_SEC = 1.5  # rate-limit trailing-SL writes (latest value, bounds restart staleness)
EMIT_THROTTLE_SEC = 1.0  # debounce browser SL-update pushes
EXIT_RETRY_COOLDOWN_SEC = 3.0  # throttle retries for a leg whose exit keeps failing
SUBSCRIBE_MODE = "LTP"


def _slkey(symbol: str, exchange: str, product: str) -> str:
    return f"{exchange}:{symbol}:{product}"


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

    READ = enum.auto()  # the mode or the stops could not be read
    PRICES = enum.auto()  # an active stop gets no prices
    EXIT = enum.auto()  # an exit under way takes its leg's stop with it, whichever mode that is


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
        self._exit_inflight: set[str] = set()
        self._last_exit_attempt: dict[str, float] = {}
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

        on_analyze_mode_set(notify_sl_changed)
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
            elif self._wake.wait(EXIT_LOOK_SEC if left is _LookAgain.EXIT else self._waits.next()):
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
            if left is _LookAgain.EXIT:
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
                "The scalping stops could not be read. Those watched so far stay on; trying again.",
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
            # An exit clears its leg whatever the mode, so one that the other
            # mode began can take this mode's stop on the same leg with it.
            was_cleared = any(g > self._syncs_in_flight[token] for g in self._cleared.values())
            if was_cleared or any(
                key in self._exit_inflight and key in self._states for key, _mode in self._resting
            ):
                return _LookAgain.EXIT
        return None

    def _sync_from(self, get_active_sl_states, token: int) -> None:
        """The body of sync(), registered as in flight under ``token``."""
        try:
            # Only watch SLs for the CURRENT trading mode so sandbox SLs never
            # drive live exits (and vice-versa).
            rows = get_active_sl_states(mode=self._mode())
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
            self._states = {
                _slkey(r["symbol"], r["exchange"], r["product"]): dict(r) for r in rows
            }
            wanted_syms = {_symkey(r["symbol"], r["exchange"]) for r in rows}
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
            if is_usable and kind != "market_data":
                before.unregister_callback(kind, callback)
        if is_usable:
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
            if now - self._last_persist.get(key, 0.0) < PERSIST_THROTTLE_SEC:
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
            if key in self._exit_inflight:
                return
            if now - self._last_exit_attempt.get(key, 0.0) < EXIT_RETRY_COOLDOWN_SEC:
                return
            self._last_exit_attempt[key] = now
            self._exit_inflight.add(key)
            snapshot = dict(state)
        worker = threading.Thread(
            target=self._exit_worker,
            args=(key, snapshot, reason, ltp),
            name=f"scalping-exit-{snapshot.get('symbol')}",
            daemon=True,
        )
        worker.start()

    def _exit_worker(self, key: str, state: dict, reason: str | None, ltp: float) -> None:
        symbol = state["symbol"]
        exchange = state["exchange"]
        product = state["product"]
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
            exit_api_key, auth_token, broker = auth
            net_qty = self._live_net_qty(symbol, exchange, product, exit_api_key, auth_token, broker)
            mode = state.get("mode")
            if net_qty == 0:
                self._clear_state(key, symbol, exchange, product, mode)
                logger.info("Scalping SL for %s already flat — cleared", symbol)
                return

            action = "SELL" if net_qty > 0 else "BUY"
            qty = abs(net_qty)
            from blueprints.scalping import _reducing_exit

            ok, resp, _code = _reducing_exit(
                symbol, exchange, product, action, qty, auth_token, broker, exit_api_key
            )
            if ok:
                self._clear_state(key, symbol, exchange, product, mode)
                logger.info(
                    "Scalping auto-exit (%s) %s %s %d @~%.2f",
                    reason or "sl",
                    action,
                    symbol,
                    qty,
                    ltp,
                )
            else:
                msg = resp.get("message") if isinstance(resp, dict) else resp
                logger.error(
                    "Scalping auto-exit FAILED for %s — still OPEN, will retry: %s", symbol, msg
                )
        except Exception as e:
            logger.exception("Scalping auto-exit error for %s: %s", symbol, e)
        finally:
            with self._lock:
                self._exit_inflight.discard(key)
            self._remove_sessions()

    def _clear_state(
        self, key: str, symbol: str, exchange: str, product: str, mode: str | None = None
    ) -> None:
        from database.scalping_db import delete_sl_state

        try:
            delete_sl_state(symbol, exchange, product, mode=mode)
        finally:
            self._remove_session("database.scalping_db")
        symkey = _symkey(symbol, exchange)
        with self._lock:
            self._states.pop(key, None)
            self._last_persist.pop(key, None)
            self._last_exit_attempt.pop(key, None)
            self._last_emit.pop(key, None)
            # A sync reading the database right now may have read this row
            # before the delete above; tell it not to bring the stop back.
            self._clear_gen += 1
            if self._syncs_in_flight:
                self._cleared[key] = self._clear_gen
            # Drop the feed subscription if no other leg needs this symbol.
            # Decided here, done after the release: the unsubscribe waits for
            # the proxy's ack, and ticks for every symbol wait on this lock.
            need_unsub = not any(
                _symkey(s["symbol"], s["exchange"]) == symkey for s in self._states.values()
            )
        if need_unsub:
            self._unsubscribe({symkey})
            # A stop saved for the same symbol while the unsubscribe was in
            # flight saw it still subscribed and did not subscribe again.
            with self._lock:
                wanted_again = symkey not in self._subscribed and any(
                    _symkey(s["symbol"], s["exchange"]) == symkey for s in self._states.values()
                )
            if wanted_again:
                self._subscribe({symkey})
        self._emit_update(key, None, cleared=True, symbol=symbol, exchange=exchange, product=product)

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
    def _live_net_qty(self, symbol, exchange, product, api_key, auth_token, broker) -> int:
        from services.positionbook_service import get_positionbook

        try:
            ok, resp, _code = get_positionbook(
                api_key=api_key, auth_token=auth_token, broker=broker
            )
        except Exception as e:
            logger.debug("Positionbook fetch error: %s", e)
            return 0
        if not ok or not isinstance(resp, dict):
            return 0
        ex = (exchange or "").upper()
        pr = (product or "").upper()
        for p in resp.get("data") or []:
            if (
                p.get("symbol") == symbol
                and (p.get("exchange") or "").upper() == ex
                and (p.get("product") or "").upper() == pr
            ):
                try:
                    return int(float(p.get("quantity") or 0))
                except (TypeError, ValueError):
                    return 0
        return 0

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
