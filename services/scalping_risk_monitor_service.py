"""
Scalping Risk Monitor — server-side, EVENT-DRIVEN stop-loss / target / trailing-SL.

The /scalping terminal lets a trader attach an SL, a target (TP) and an optional
trailing stop to each leg. These used to be evaluated in the browser, so they
stopped the moment the user left /scalping or closed the tab. This service runs
the engine server-side and is fully event-driven — there is NO polling:

  * Prices arrive as live ticks from the unified WebSocket proxy
    (services/websocket_client.py), and each tick drives one evaluation.
  * The watched-symbol set changes only when an SL is saved/deleted — the
    /scalping SL endpoints call sync(), so the monitor never polls the DB either.
  * Trailing updates and auto-clears are pushed to the browser via a SocketIO
    'scalping_sl_update' event, so the UI is event-driven too (no interval polling).

On breach the monitor fires a freeze-safe, whole-lot risk-reducing exit
(services.scalping_exit.send_exit) sized to the CURRENT live position, then
clears the SL only when the broker accepted every order of it, or a successful
read shows the position flat. Otherwise the SL stays with a record of what was
sent (services.scalping_exit.StopExit): a refused part is tried again while the
price is beyond the stop, and a part whose outcome is unknown never is. A stop
the trader saves forgets that record and fires in full, unless an exit of the
same position is under way, or has sold a part and is tried again: then it takes
the new level and nothing else.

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
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from enum import Enum, auto
from functools import partial

from events.scalping_events import StopExitEvent
from services.scalping_exit import (
    CLOSE_THE_REST,
    Auth,
    ExitAnswer,
    Leg,
    StopExit,
    describe,
    read_open_quantity,
    send_exit,
)
from utils import real_threading as _real_threading
from utils.event_bus import bus
from utils.logging import get_logger
from utils.order_outcome import OrderOutcome, Outcome

logger = get_logger(__name__)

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


def _not_closed(unfinished: StopExit) -> str:
    return f"The stop has not closed it. {unfinished.message}"


class _StopNow(Enum):
    """What the trader did with a stop while its position was being closed."""

    UNCHANGED = auto()
    SAVED = auto()
    REMOVED = auto()


@dataclass
class _ExitRun:
    """One attempt to close the position of a stop.

    Attributes:
        key: The stop's in-memory key.
        leg: The position it protects.
        mode: The trading mode, ``live`` or ``analyze``.
        revision: The stop's revision when this attempt started. A newer one
            means the stop is another one now, and this attempt is void.
        stop_now: What became of the stop while this attempt was under way. A
            stop saved meanwhile is for the same position, so it belongs to
            this attempt.
        is_sending: Its orders are on their way.
        told_to_wait: The trader has heard that the broker does not answer this
            exit, so how it ends is told whatever they do meanwhile.
        telling: Held while they are told, so that the end comes after it.
    """

    key: str
    leg: Leg
    mode: str
    revision: int
    stop_now: _StopNow = _StopNow.UNCHANGED
    is_sending: bool = False
    told_to_wait: bool = False
    telling: threading.Lock = field(default_factory=lambda: threading.Lock(), repr=False)

    @property
    def exit_key(self) -> tuple[str, str]:
        return self.key, self.mode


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
        self._exit_inflight: dict[str, _ExitRun] = {}
        self._last_exit_attempt: dict[str, float] = {}
        # Keyed by (slkey, mode): exits that are not finished, how often the stop
        # became another one, and the revision the trader is being reminded of. A
        # database that cannot be written does not hold them up, so this is the
        # truth while the process lives.
        self._exits: dict[tuple[str, str], StopExit] = {}
        self._revisions: dict[tuple[str, str], int] = {}
        self._reminding: dict[tuple[str, str], int] = {}
        self._modes_with_exits_loaded: set[str] = set()
        self._exits_loaded_at = 0.0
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
        self._sync_thread: threading.Thread | None = None
        atexit.register(self.stop)

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> None:
        """Initial reconcile at boot (non-blocking). Idles when nothing is set."""
        from extensions import connect_listeners

        if self.show_unfinished not in connect_listeners:
            connect_listeners.append(self.show_unfinished)
        self.request_sync()

    def request_sync(self) -> None:
        """Schedule a reconcile on the background worker (NEVER blocks the caller).

        Coalesces bursts: if a sync is already running, just flag that another is
        needed so it re-runs once. Safe to call from request threads.
        """
        with self._sync_lock:
            self._sync_pending = True
            if self._sync_thread is not None and self._sync_thread.is_alive():
                return
            self._sync_thread = threading.Thread(
                target=self._sync_worker, name="scalping-sync", daemon=True
            )
            self._sync_thread.start()

    def _sync_worker(self) -> None:
        while True:
            with self._sync_lock:
                if not self._sync_pending:
                    self._sync_thread = None
                    return
                self._sync_pending = False
            try:
                self.sync()
            except Exception as e:
                logger.exception("Scalping risk monitor sync error: %s", e)

    def stop(self) -> None:
        """Tear down the feed subscription/connection (FD hygiene)."""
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
    def sync(self) -> None:
        """Reconcile watched symbols with the active SL states.

        Called at startup and by the SL save/delete endpoints — never on a timer.
        Rebuilds the in-memory state from the DB and subscribes/unsubscribes the
        feed to exactly the set of symbols that have an active SL.
        """
        from database.scalping_db import get_active_sl_states

        with self._lock:
            self._sync_token += 1
            token = self._sync_token
            self._syncs_in_flight[token] = self._clear_gen
        try:
            self._sync_from(get_active_sl_states, token)
        finally:
            with self._lock:
                self._syncs_in_flight.pop(token, None)
                if self._syncs_in_flight:
                    oldest = min(self._syncs_in_flight.values())
                    self._cleared = {k: g for k, g in self._cleared.items() if g > oldest}
                else:
                    self._cleared.clear()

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

        if not wanted_syms:
            if to_remove:
                self._unsubscribe(to_remove)
            return

        if not self._ensure_ws():
            # Not logged in / proxy unavailable yet — retried on the next sync.
            return

        with self._lock:
            to_add = wanted_syms - self._subscribed
            to_remove = self._subscribed - wanted_syms
        if to_add:
            self._subscribe(to_add)
        if to_remove:
            self._unsubscribe(to_remove)

    # ------------------------------------------------------------------ ws plumbing
    def _ensure_ws(self) -> bool:
        if _client_usable(self._ws):
            return True
        api_key = self._resolve_api_key()
        if not api_key:
            return False
        try:
            from services.websocket_client import get_websocket_client

            ws = get_websocket_client(api_key)
        except Exception as e:
            logger.debug("Scalping risk monitor: feed not available yet: %s", e)
            return False
        with self._lock:
            if ws is not self._ws:
                # A replacement client holds none of our subscriptions, so none
                # may be skipped as already made. At worst one is made twice.
                self._subscribed.clear()
            self._ws = ws
        # Checked on the client itself, not remembered here: the shared client
        # is replaced when it stops for good, and the replacement may or may
        # not already carry these (it adopts the old client's callbacks).
        if not _has_callback(ws, "market_data", self._on_tick):
            ws.register_callback("market_data", self._on_tick)
        if not _has_callback(ws, "auth", self._on_auth):
            # Re-subscribe after a (re)connect — the client re-auths but does not
            # restore subscriptions itself.
            ws.register_callback("auth", self._on_auth)
        self._callbacks_registered = True
        return True

    def _subscribe(self, symkeys: set[str]) -> None:
        if not symkeys or self._ws is None:
            return
        symbols = [{"exchange": k.split(":", 1)[0], "symbol": k.split(":", 1)[1]} for k in symkeys]
        try:
            self._ws.subscribe(symbols, mode=SUBSCRIBE_MODE)  # blocking (off-lock)
            with self._lock:
                self._subscribed |= symkeys
        except Exception as e:
            logger.warning("Scalping risk monitor subscribe failed: %s", e)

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
        with self._lock:
            if now - self._last_persist.get(key, 0.0) < PERSIST_THROTTLE_SEC:
                return
            self._last_persist[key] = now
        try:
            from database.scalping_db import upsert_sl_state

            upsert_sl_state(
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
            run = self._new_run(key, state)
            unfinished = self._exits.get(run.exit_key)
            if unfinished is not None and unfinished.stopped:
                return
            last = self._last_exit_attempt.get(key)
            if last is not None and now - last < self._retry_wait(unfinished):
                return
            if unfinished is not None and last is not None and now - last > EXIT_QUIET_SEC:
                self._exits[run.exit_key] = replace(unfinished, failures=0, told_to_wait=False)
            self._last_exit_attempt[key] = now
            self._exit_inflight[key] = run
            snapshot = dict(state)
        worker = threading.Thread(
            target=self._exit_worker,
            args=(key, snapshot, reason, ltp, run),
            name=f"scalping-exit-{snapshot.get('symbol')}",
            daemon=True,
        )
        worker.start()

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
            if net_qty is None:
                logger.error(
                    "Scalping auto-exit for %s: the position could not be read, "
                    "the stop stays on and is tried again",
                    symbol,
                )
                self._note_failure(run, "The position could not be read, so nothing was sent.")
            elif net_qty == 0:
                self._finish(run, "The position is closed.", spare_new_stop=True)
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
        self, run: _ExitRun, net_qty: int, auth: Auth, reason: str, ltp: float
    ) -> Callable[[], None] | None:
        """Send what may go out for ``run``, and keep a record of what became of it.

        Returns:
            A look at the position to take once the orders had time to fill, or None.
        """
        symbol, exchange, product = run.leg
        action = "SELL" if net_qty > 0 else "BUY"
        with self._lock:
            before = self._exits.get(run.exit_key) or StopExit(action)
        if before.action not in ("", action):
            self._end_reversed(run)
            return None
        before = replace(before, action=action).seeing(abs(net_qty))
        quantity = before.sendable(abs(net_qty))
        if quantity == 0:
            return None

        started: StopExit | None = before
        run.told_to_wait = before.told_to_wait

        def starting(sizes: Sequence[int], answered: Sequence[OrderOutcome]) -> bool:
            nonlocal started
            started = before.start(sizes)
            if not self._keep(run, started):
                started = None
                return False
            if not run.told_to_wait:
                self._watch_for_silence(run, answered)
            return True

        answer = send_exit(run.leg, action, quantity, auth, starting)
        with run.telling:
            run.is_sending = False
        if started is None:
            logger.info("Scalping auto-exit for %s called off, its stop is gone", symbol)
            return None
        if run.told_to_wait and not before.told_to_wait:
            started = replace(started, told="", told_to_wait=True)
        if answer.queued:
            self._finish(run, "The exit waits for your approval.")
            logger.info("Scalping auto-exit for %s waits for approval", symbol)
            return None
        after = started.settle(answer.orders, time.monotonic())
        if not after.state:
            with self._lock:
                now = self._exits.get(run.exit_key)
            has_close_beside = now is not None and bool(now.close_message)
            outcome = (
                None if has_close_beside else "Every order to close the position has gone out."
            )
            if not self._finish(run, outcome) or has_close_beside:
                self._tell_without_stop(run, after, must_tell=has_close_beside)
            logger.info(
                "Scalping auto-exit (%s) %s %s %d @~%.2f", reason, action, symbol, quantity, ltp
            )
            return partial(self._look_for_added, run, after) if before.gone else None
        logger.error("Scalping auto-exit for %s not finished: %s", symbol, after.message)
        if not self._keep(run, after):
            self._tell_without_stop(run, after)
            return None
        if run.told_to_wait:
            self._tell(run)
        self._emit_update(run.key, None, symbol=symbol, exchange=exchange, product=product)
        return partial(self._look_again, run) if len(after.unknown) > len(before.unknown) else None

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
            if len(answered) > seen:
                seen, since = len(answered), time.monotonic()
        with run.telling:
            if not run.is_sending:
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
        """See whether an order without a clear answer closed the position after all."""
        time.sleep(FILL_WAIT_SEC)
        self._shows_open(run)

    def _shows_open(self, run: _ExitRun) -> bool:
        """Whether a read shows the position of an unfinished exit still open.

        One that shows it closed ends the exit, and its stop goes with it.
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
                or run.key in self._exit_inflight
            ):
                return False
            is_open = net_qty != 0 and unfinished.action in ("", "SELL" if net_qty > 0 else "BUY")
            if is_open:
                self._exits[run.exit_key] = unfinished.seeing(abs(net_qty))
        if net_qty == 0:
            self._finish(run, "The position is closed.")
        return is_open

    def _look_for_added(self, run: _ExitRun, done: StopExit) -> None:
        """Tell the trader when something is open after an exit that took several tries.

        The exit closed what was open when it began, and its stop is gone.
        """
        time.sleep(FILL_WAIT_SEC)
        net_qty = self._read_position(run)
        with self._lock:
            has_new_stop = run.key in self._states
        if not net_qty or has_new_stop or (net_qty > 0) != (done.action == "SELL"):
            return
        self._notify(
            run,
            "error",
            f"The stop sent orders for the {done.covered} it covered. The position book still "
            f"shows {abs(net_qty)} open; it may be late. If you added to the position after the "
            "stop fired, that part has no stop.",
            urgent=True,
        )

    def _read_position(self, run: _ExitRun) -> int | None:
        """The leg's signed open quantity some time after its exit, None if unknown."""
        try:
            mode = self._mode()
            if run.mode and mode is not None and mode != run.mode:
                return None
            auth = self._resolve_auth()
            return self._live_net_qty(run, auth) if auth else None
        except Exception:
            logger.exception(
                "The position of %s could not be checked after its exit", run.leg.symbol
            )
            return None
        finally:
            self._remove_sessions()

    def _end_reversed(self, run: _ExitRun) -> None:
        """End an exit whose position the trader has turned to the other side."""
        if self._finish(run, None, spare_new_stop=True):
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
        if self._exit_inflight.get(run.key) is run:
            del self._exit_inflight[run.key]
            self._last_exit_attempt[run.key] = time.monotonic()
        if self._is_void(run):
            return
        if run.stop_now is _StopNow.REMOVED:
            self._void_runs(run.exit_key)
        elif run.exit_key in self._exits:
            self._exits[run.exit_key] = self._exits[run.exit_key].interrupted()

    def _keep(self, run: _ExitRun, unfinished: StopExit) -> bool:
        """Remember what ``run`` has sent. Returns False when its stop is gone.

        A record that cannot be saved is kept in memory only: a busy or
        read-only database must not keep a position from being closed.
        """
        from database.scalping_db import save_stop_exit

        can_save = self.exit_writes.acquire(timeout=EXIT_WRITES_WAIT_SEC)
        try:
            with self._lock:
                if self._is_void(run) or run.stop_now is _StopNow.REMOVED:
                    return False
                now = self._exits.get(run.exit_key)
                if now is not None and now.close_message:
                    unfinished = replace(unfinished, refused=(), close_message=now.close_message)
                self._exits[run.exit_key] = unfinished
            if can_save:
                try:
                    save_stop_exit(*run.leg, run.mode, unfinished.to_json())
                finally:
                    self._remove_session("database.scalping_db")
            return True
        finally:
            if can_save:
                self.exit_writes.release()

    def _note_failure(self, run: _ExitRun, problem: str) -> None:
        """Remember a try that could send nothing. The record on disk stays true without it."""
        with self._lock:
            if not self._is_void(run):
                unfinished = self._exits.get(run.exit_key) or StopExit("")
                self._exits[run.exit_key] = unfinished.failed(time.monotonic(), problem)

    @staticmethod
    def _retry_wait(unfinished: StopExit | None) -> float:
        """Seconds between two tries of an exit."""
        if unfinished is None or not (unfinished.gone or unfinished.refused):
            return EXIT_RETRY_COOLDOWN_SEC
        doublings = min(max(unfinished.failures - 1, 0), 10)
        return min(EXIT_RETRY_COOLDOWN_SEC * 2**doublings, EXIT_RETRY_LONGEST_SEC)

    def _finish(self, run: _ExitRun, outcome: str | None, spare_new_stop: bool = False) -> bool:
        """Remove a stop that has done its work, unless it is another one now.

        Args:
            run: The attempt that did it.
            outcome: What the trader hears who was told that the stop had not
                closed it, or who changed the stop while it was closing it.
            spare_new_stop: Keep a stop saved during ``run``, and let it start
                afresh: the position it is for is not the one ``run`` was closing.

        Returns:
            Whether the stop was removed.
        """
        with self._lock:
            unfinished = self._exits.get(run.exit_key)
        if spare_new_stop and self._leave_new_stop(run):
            return False
        if not self._clear_state(run.key, *run.leg, run.mode or None, run=run):
            return False
        was_told = run.told_to_wait or (unfinished is not None and bool(unfinished.told))
        if outcome and run.stop_now is not _StopNow.UNCHANGED:
            did = (
                "removed it"
                if run.stop_now is _StopNow.REMOVED
                else "changed it, so the new level went with it"
            )
            self._notify(
                run,
                "warning",
                f"The stop had already fired when you {did}. {outcome}",
                urgent=was_told,
            )
        elif outcome and was_told:
            self._notify(run, "success", outcome, urgent=True)
        return True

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
            if unfinished is None or self._is_void(run):
                return
            failing_for = time.monotonic() - unfinished.failing_since
            can_wait = unfinished.state == "retrying" and not unfinished.added
            if not again and (
                unfinished.sending
                or unfinished.news == unfinished.told
                or (can_wait and failing_for < TELL_AFTER_SEC and not run.told_to_wait)
            ):
                return
            self._exits[run.exit_key] = replace(unfinished, told=unfinished.news)
        self._notify(run, "error", _not_closed(unfinished), urgent=True)

    def _tell_without_stop(self, run: _ExitRun, after: StopExit, must_tell: bool = False) -> None:
        """Tell the trader what an exit has sent whose stop went away during it.

        Whoever was told to wait hears it whatever became of the orders.
        """
        must_tell = must_tell or run.told_to_wait
        orders = describe(after.gone + after.refused)
        if run.stop_now is _StopNow.REMOVED and (after.gone or must_tell):
            rest = " What is still open has no stop." if after.refused else ""
            said = (
                f"The stop had already fired when you removed it. {orders} "
                f"It sends nothing more.{rest}"
            )
        elif run.stop_now is not _StopNow.REMOVED and (after.unknown or must_tell):
            said = f"The stop was sending an order when you closed the position. {orders}"
            if not after.gone:
                self._notify(run, "success", f"{said} Only your Close went out.", urgent=True)
                return
            said = f"{said} The position may have been closed twice."
        else:
            return
        self._notify(run, "error", f"{said} Check the order book and the position.", urgent=True)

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
            if self._shows_open(run):
                self._tell(run, again=True)
        with self._lock:
            if self._reminding.get(run.exit_key) == run.revision:
                del self._reminding[run.exit_key]

    def _start_reminding(self, run: _ExitRun) -> None:
        threading.Thread(
            target=self._remind, args=(run,), name="scalping-remind", daemon=True
        ).start()

    def _load_exits(self, mode: str | None) -> None:
        """Read the exits an earlier run of OpenAlgo did not finish, once per trading mode.

        A failed read is tried again on the next sync, and stops fire without it.
        """
        from database.scalping_db import get_stop_exits

        if mode is None or mode in self._modes_with_exits_loaded:
            return
        try:
            rows = get_stop_exits(mode)
        except Exception:
            logger.exception("Unfinished stop exits could not be read")
            return
        loaded = []
        with self._lock:
            for row in rows:
                run = self._new_run(_slkey(row["symbol"], row["exchange"], row["product"]), row)
                if run.exit_key in self._revisions or run.exit_key in self._exits:
                    continue
                self._exits[run.exit_key] = StopExit.after_restart(row["sent"])
                loaded.append((run, self._exits[run.exit_key]))
            self._modes_with_exits_loaded.add(mode)
            self._exits_loaded_at = time.monotonic()
        for run, unfinished in loaded:
            logger.warning("Unfinished stop exit for %s: %s", run.leg.symbol, unfinished.message)
            self._tell(run, again=bool(unfinished.unknown or unfinished.close_message))
            self._start_reminding(run)

    def unfinished_exits(self, mode: str) -> dict[tuple[str, str, str], StopExit]:
        """The exits of a trading mode that need the trader or are tried again, by leg."""
        with self._lock:
            return {
                (state["symbol"], state["exchange"], state["product"]): unfinished
                for key, state in self._states.items()
                if (unfinished := self._exits.get((key, mode))) is not None and unfinished.state
            }

    def save_stop(self, stop: dict) -> dict | None:
        """Save a stop the trader set. Returns it as stored, None when it could not be.

        Nothing an earlier exit left behind holds it back. While an exit is
        under way, or has sold a part and is tried again, it is still for the
        position that exit is closing: that takes the new level, and nothing is
        armed again.
        """
        from database.scalping_db import save_stop_exit, upsert_sl_state

        leg, mode = Leg(stop["symbol"], stop["exchange"], stop["product"]), stop["mode"]
        with self.exit_writes:
            run = self._under_way(leg, mode)
            goes_on = run is not None or self._moves_a_stop_that_sold(leg, stop)
            saved = upsert_sl_state(stop, set_by_trader=True, exit_under_way=goes_on)
            if saved is not None:
                # The old stop may have fired while the write waited for the database.
                run = run or self._under_way(leg, mode)
                self._replace_stop(leg, mode, run, saved, goes_on)
                with self._lock:
                    sent = self._exits.get((_slkey(*leg), mode))
                if run is not None and sent is not None and saved.get("is_active"):
                    # Removing the stop before had deleted the record from the database.
                    save_stop_exit(*leg, mode, sent.to_json())
        return saved

    def remove_stop(self, leg: Leg, mode: str) -> bool:
        """Remove a stop for the trader. Returns whether there was one."""
        from database.scalping_db import delete_sl_state

        with self.exit_writes:
            run = self._under_way(leg, mode)
            deleted = delete_sl_state(*leg, mode=mode)
            if deleted:
                run = run or self._under_way(leg, mode)
                self._replace_stop(leg, mode, run, None)
        return deleted

    def arm_again(self, leg: Leg, mode: str) -> bool:
        """Let a stop that waits for the trader fire again. Returns False when it does not wait."""
        from database.scalping_db import forget_stop_exit

        key = _slkey(*leg)
        with self.exit_writes:
            with self._lock:
                unfinished = self._exits.get((key, mode))
                if (
                    unfinished is None
                    or not unfinished.stopped
                    or key not in self._states
                    or key in self._exit_inflight
                ):
                    return False
                self._void_runs((key, mode))
            forget_stop_exit(*leg, mode)
        self._emit_update(key, None, **leg._asdict())
        return True

    def _under_way(self, leg: Leg, mode: str) -> _ExitRun | None:
        """The attempt that is closing the position of this stop now, if there is one."""
        with self._lock:
            run = self._exit_inflight.get(_slkey(*leg))
            return run if run and run.mode == mode and not self._is_void(run) else None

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
            # One that was saved a moment ago is not watched before the next sync.
            now = self._states.get(key) or stop
            last_try = self._last_exit_attempt.get(key, self._exits_loaded_at)
        if unfinished is None or not unfinished.gone or unfinished.stopped:
            return False
        if time.monotonic() - last_try > EXIT_QUIET_SEC:
            return False
        return bool(stop.get("is_active", True)) and all(
            stop.get(field, now.get(field)) == now.get(field) for field in ("side", "entry_price")
        )

    def _replace_stop(
        self,
        leg: Leg,
        mode: str,
        run: _ExitRun | None,
        stop: dict | None,
        exit_goes_on: bool = False,
    ) -> None:
        """Watch ``stop`` from now on, or nothing, in place of the leg's stop until now."""
        key = _slkey(*leg)
        is_on = stop is not None and bool(stop.get("is_active"))
        with self._lock:
            if run is not None:
                run.stop_now = _StopNow.SAVED if is_on else _StopNow.REMOVED
            elif exit_goes_on:
                self._exits[key, mode] = replace(self._exits[key, mode], failures=0)
            else:
                self._void_runs((key, mode))
            watched = self._states.get(key)
            if watched is None or watched.get("mode") != mode:
                return
            if is_on:
                self._states[key] = dict(stop)
            else:
                del self._states[key]
            self._mark_cleared(key)

    def close_by_hand(
        self,
        leg: Leg,
        mode: str,
        send: Callable[[], ExitAnswer],
    ) -> ExitAnswer:
        """Run the trader's own Close of a leg in place of its unfinished stop exit.

        The exit sends nothing while ``send`` runs. When every order was
        accepted the stop goes with it. A part that was refused is closed by
        the stop later. When something may be at the broker the stop sends
        nothing more, because that could close it twice.
        """
        key = _slkey(*leg)
        run = self._new_run(key, {**leg._asdict(), "mode": mode})
        with self._lock:
            takes_over = run.exit_key in self._exits and key not in self._exit_inflight
            if takes_over:
                self._exit_inflight[key] = run
        try:
            answer = send()
            self._settle_close(run, answer, alone=takes_over)
            return self._with_advice(run, answer)
        finally:
            if takes_over:
                with self.exit_writes, self._lock:
                    self._end_run(run)

    def _settle_close(self, run: _ExitRun, answer: ExitAnswer, alone: bool) -> None:
        """Bring the leg's unfinished exit up to date with the trader's own Close.

        Unless the Close was ``alone``, the exit was sending orders beside it.
        """
        with self._lock:
            unfinished = self._exits.get(run.exit_key)
        if unfinished is None or self._is_void(run) or answer.all_refused:
            return
        if answer.complete:
            self._finish(run, "Every order to close the position has gone out.")
            return
        if answer.of(Outcome.UNKNOWN) or not alone:
            said = f"Your Close did not finish. {describe(answer.orders)}"
            closed = replace(unfinished, refused=(), close_message=said)
            self._keep(run, replace(closed, told=closed.news))
            self._start_reminding(run)
        else:
            self._keep(run, unfinished.settle(answer.orders, time.monotonic()))
        self._emit_update(run.key, None, **run.leg._asdict())

    def _with_advice(self, run: _ExitRun, answer: ExitAnswer) -> ExitAnswer:
        """The answer to a Close that was partly refused, with how much is still open."""
        refused = sum(order.quantity for order in answer.of(Outcome.REFUSED))
        if not refused or answer.of(Outcome.UNKNOWN):
            return answer
        with self._lock:
            has_stop = run.key in self._states
        rest = "and the stop stays on for it." if has_stop else f"without a stop. {CLOSE_THE_REST}"
        return replace(answer, advice=f"{refused} is still open, {rest}")

    # ------------------------------------------------------------------ telling the trader
    def _notify(self, run: _ExitRun, status: str, message: str, urgent: bool = False) -> None:
        """Say something in the browser. ``urgent`` goes to the alert channels too, and an
        urgent error stays in the browser until the trader closes it."""
        self._show(
            run, {"status": status, "message": message, "stays": urgent and status == "error"}
        )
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
            waiting = [
                (self._new_run(key, state), unfinished)
                for key, state in self._states.items()
                if (unfinished := self._exits.get((key, state.get("mode") or ""))) is not None
                and (unfinished.unknown or unfinished.close_message)
            ]
        for run, unfinished in waiting:
            notice = {"status": "error", "message": _not_closed(unfinished)}
            self._show(run, {**notice, "stays": True, "seen_before": True}, to=sid)

    def _void_runs(self, exit_key: tuple[str, str]) -> None:
        """Forget what a stop's exits sent, and keep one under way from recording more.
        Takes the lock held."""
        self._revisions[exit_key] = self._revisions.get(exit_key, 0) + 1
        self._exits.pop(exit_key, None)

    def _mark_cleared(self, key: str) -> None:
        """Tell a sync that is reading the database now that its row for ``key`` is
        out of date. Takes the lock held."""
        self._clear_gen += 1
        if self._syncs_in_flight:
            self._cleared[key] = self._clear_gen

    def _clear_state(
        self,
        key: str,
        symbol: str,
        exchange: str,
        product: str,
        mode: str | None = None,
        run: _ExitRun | None = None,
    ) -> bool:
        """Remove a stop. Returns False when ``run`` is void, so the stop is not its to remove."""
        from database.scalping_db import delete_sl_state

        symkey = _symkey(symbol, exchange)
        with self.exit_writes:
            with self._lock:
                if run is not None and self._is_void(run):
                    return False
            try:
                delete_sl_state(symbol, exchange, product, mode=mode)
            finally:
                self._remove_session("database.scalping_db")
            with self._lock:
                self._states.pop(key, None)
                if run is not None:
                    self._end_run(run)
                self._void_runs((key, mode or ""))
                self._last_persist.pop(key, None)
                self._last_emit.pop(key, None)
                self._mark_cleared(key)
        with self._lock:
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
        self._emit_update(
            key, None, cleared=True, symbol=symbol, exchange=exchange, product=product
        )
        return True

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
    def _live_net_qty(self, run: _ExitRun, auth: Auth) -> int | None:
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
    """Event hook: an SL was saved/deleted — reconcile the watched symbol set.

    Non-blocking: schedules the reconcile on the monitor's background worker so the
    HTTP request that triggered it returns immediately (sync() does blocking WS
    subscribe calls and must never run on a request thread).
    """
    try:
        get_scalping_risk_monitor().request_sync()
    except Exception as e:
        logger.debug("Scalping risk monitor sync skipped: %s", e)
