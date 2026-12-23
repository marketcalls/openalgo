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
price is beyond the stop, and a part whose outcome is unknown never is. Any
stop the trader saves forgets that record.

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
from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import partial

from services.scalping_exit import (
    Auth,
    ExitAnswer,
    StopExit,
    read_open_quantity,
    send_exit,
)
from utils import real_threading as _real_threading
from utils.logging import get_logger
from utils.order_outcome import Outcome

logger = get_logger(__name__)

MIN_TRAIL_PROFIT = 1.0  # don't trail until >= 1 in profit (matches the UI engine)
PERSIST_THROTTLE_SEC = 1.5  # rate-limit trailing-SL writes (latest value, bounds restart staleness)
EMIT_THROTTLE_SEC = 1.0  # debounce browser SL-update pushes
EXIT_RETRY_COOLDOWN_SEC = 3.0  # wait before an exit is tried again, doubled per refusal
EXIT_RETRY_LONGEST_SEC = 60.0  # up to this
EXIT_QUIET_SEC = 120.0  # after this long without a try, the waits start small again
TELL_AFTER_SEC = 90.0  # how long an exit may keep failing before the trader is told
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


@dataclass
class _ExitRun:
    """One attempt to close the position of a stop.

    Attributes:
        key: The stop's in-memory key.
        leg: Symbol, exchange, product and trading mode.
        revision: The stop's revision when this attempt started. A newer one
            means the trader changed the stop, and this attempt is void.
    """

    key: str
    leg: tuple[str, str, str, str]
    revision: int

    @property
    def exit_key(self) -> tuple[str, str]:
        return self.key, self.leg[3]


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
        # Keyed by (slkey, mode): exits that are not finished, and how often the
        # trader changed the stop. A database that cannot be written does not
        # hold them up, so this is the truth while the process lives.
        self._exits: dict[tuple[str, str], StopExit] = {}
        self._revisions: dict[tuple[str, str], int] = {}
        self._modes_with_exits_loaded: set[str] = set()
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
                self._exits[run.exit_key] = replace(unfinished, failures=0)
            self._last_exit_attempt[key] = now
            self._exit_inflight.add(key)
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
        exchange = state["exchange"]
        product = state["product"]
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
                self._finish(run, "The position is closed.")
                logger.info("Scalping SL for %s already flat, cleared", symbol)
            else:
                look_later = self._close(run, net_qty, auth, reason or "sl", ltp)
        except Exception as e:
            logger.exception("Scalping auto-exit error for %s: %s", symbol, e)
        finally:
            with self._lock:
                self._exit_inflight.discard(key)
                unfinished = self._exits.get(run.exit_key)
                if unfinished is not None and not self._is_void(run):
                    self._exits[run.exit_key] = unfinished.interrupted()
                    self._last_exit_attempt[key] = time.monotonic()
            self._remove_sessions()
        if look_later is not None:
            look_later()
        self._tell(run)

    def _close(
        self, run: _ExitRun, net_qty: int, auth: Auth, reason: str, ltp: float
    ) -> Callable[[], None] | None:
        """Send what may go out for ``run``, and keep a record of what became of it.

        Returns:
            A look at the position to take once the orders had time to fill, or None.
        """
        symbol, exchange, product, _mode = run.leg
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

        started = before

        def starting(sizes) -> bool:
            nonlocal started
            started = before.start(sizes)
            return self._keep(run, started)

        answer = send_exit(symbol, exchange, product, action, quantity, auth, starting)
        if answer.queued:
            self._finish(run, "The exit waits for your approval.")
            logger.info("Scalping auto-exit for %s waits for approval", symbol)
            return None
        after = started.settle(answer.orders, time.monotonic())
        if not after.state:
            self._finish(run, "Every order to close the position has gone out.")
            logger.info(
                "Scalping auto-exit (%s) %s %s %d @~%.2f", reason, action, symbol, quantity, ltp
            )
            return partial(self._look_for_added, run, after) if before.gone else None
        logger.error("Scalping auto-exit for %s not finished: %s", symbol, after.message)
        if self._keep(run, after):
            self._emit_update(run.key, None, symbol=symbol, exchange=exchange, product=product)
        return partial(self._look_again, run) if len(after.unknown) > len(before.unknown) else None

    def _look_again(self, run: _ExitRun) -> None:
        """See whether an order without a clear answer closed the position after all."""
        net_qty = self._read_after_exit(run)
        with self._lock:
            unfinished = self._exits.get(run.exit_key)
            if (
                net_qty is None
                or unfinished is None
                or self._is_void(run)
                or run.key in self._exit_inflight
            ):
                return
            if net_qty and (net_qty > 0) == (unfinished.action == "SELL"):
                self._exits[run.exit_key] = unfinished.seeing(abs(net_qty))
        if net_qty == 0:
            self._finish(run, "The position is closed.")

    def _look_for_added(self, run: _ExitRun, done: StopExit) -> None:
        """Tell the trader when something is open after an exit that took several tries.

        The exit closed what was open when it began, and its stop is gone.
        """
        net_qty = self._read_after_exit(run)
        with self._lock:
            has_new_stop = run.key in self._states
        if not net_qty or has_new_stop or (net_qty > 0) != (done.action == "SELL"):
            return
        self._notify(
            run.leg[0],
            "error",
            f"The stop sent orders for the {done.covered} it covered, and {abs(net_qty)} still "
            "shows as open. If you added to the position after the stop fired, that part has "
            "no stop.",
        )

    def _read_after_exit(self, run: _ExitRun) -> int | None:
        """The leg's signed open quantity once its orders had time to fill, None if unknown."""
        time.sleep(FILL_WAIT_SEC)
        try:
            auth = self._resolve_auth()
            return self._live_net_qty(run, auth) if auth else None
        except Exception:
            logger.exception("The position of %s could not be checked after its exit", run.leg[0])
            return None
        finally:
            self._remove_sessions()

    def _end_reversed(self, run: _ExitRun) -> None:
        """End an exit whose position the trader has turned to the other side."""
        if self._finish(run, None):
            self._notify(
                run.leg[0],
                "error",
                "The position is now on the other side, so the stop sent nothing more and was "
                "removed. What is open now has no stop. Check the order book for orders that "
                "are still open.",
            )

    # ---------------------------------------------------------- unfinished exits
    def _new_run(self, key: str, state: dict) -> _ExitRun:
        leg = (state["symbol"], state["exchange"], state["product"], state.get("mode") or "")
        with self._lock:
            return _ExitRun(key, leg, self._revisions.get((key, leg[3]), 0))

    def _is_void(self, run: _ExitRun) -> bool:
        """Whether the trader changed the stop since ``run`` started. Takes the lock held."""
        return self._revisions.get(run.exit_key, 0) != run.revision

    def _keep(self, run: _ExitRun, unfinished: StopExit) -> bool:
        """Remember what ``run`` has sent. Returns False when the run is void.

        A record that cannot be saved is kept in memory only: a busy or
        read-only database must not keep a position from being closed.
        """
        from database.scalping_db import save_stop_exit

        can_save = self.exit_writes.acquire(timeout=EXIT_WRITES_WAIT_SEC)
        try:
            with self._lock:
                if self._is_void(run):
                    return False
                self._exits[run.exit_key] = unfinished
            if can_save:
                try:
                    save_stop_exit(*run.leg, unfinished.to_json())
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

    def _finish(self, run: _ExitRun, outcome: str | None) -> bool:
        """Remove a stop that has done its work, unless the trader changed it meanwhile.

        Args:
            run: The attempt that did it.
            outcome: What a trader hears who was told that the stop had not closed it.

        Returns:
            Whether the stop was removed.
        """
        symbol, exchange, product, mode = run.leg
        with self._lock:
            unfinished = self._exits.get(run.exit_key)
        removed = self._clear_state(run.key, symbol, exchange, product, mode or None, run=run)
        if removed and outcome and unfinished is not None and unfinished.told:
            self._notify(symbol, "success", outcome)
        return removed

    def _tell(self, run: _ExitRun) -> None:
        """Tell the trader once where an unfinished exit stands, and again when that changes."""
        with self._lock:
            unfinished = self._exits.get(run.exit_key)
            if unfinished is None or unfinished.sending or self._is_void(run):
                return
            news = unfinished.news
            failing_for = time.monotonic() - unfinished.failing_since
            if news == unfinished.told or (news == "retrying" and failing_for < TELL_AFTER_SEC):
                return
            self._exits[run.exit_key] = replace(unfinished, told=news)
        self._notify(run.leg[0], "error", f"The stop has not closed it. {unfinished.message}")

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
        for run, unfinished in loaded:
            logger.warning("Unfinished stop exit for %s: %s", run.leg[0], unfinished.message)
            self._tell(run)

    def unfinished_exits(self, mode: str) -> dict[tuple[str, str, str], StopExit]:
        """The exits of a trading mode that need the trader or are tried again, by leg."""
        with self._lock:
            return {
                (state["symbol"], state["exchange"], state["product"]): unfinished
                for key, state in self._states.items()
                if (unfinished := self._exits.get((key, mode))) is not None and unfinished.state
            }

    def forget_exit(
        self, symbol: str, exchange: str, product: str, mode: str, stop: dict | None
    ) -> None:
        """Forget what an earlier exit sent, because the trader set or removed the stop.

        Args:
            symbol, exchange, product, mode: The leg.
            stop: The stop now saved for it, or None when it was removed.

        Call it with ``exit_writes`` held, after the change is saved.
        """
        key = _slkey(symbol, exchange, product)
        with self._lock:
            self._void_runs((key, mode))
            self._last_exit_attempt.pop(key, None)
            watched = self._states.get(key)
            if watched is None or watched.get("mode") != mode:
                return
            if stop is not None and stop.get("is_active"):
                self._states[key] = dict(stop)
            else:
                del self._states[key]
            self._mark_cleared(key)

    def close_by_hand(
        self,
        symbol: str,
        exchange: str,
        product: str,
        mode: str,
        send: Callable[[], ExitAnswer],
    ) -> ExitAnswer:
        """Run the trader's own Close of a leg in place of its unfinished stop exit.

        The exit sends nothing while ``send`` runs. When every order was
        accepted the stop goes with it. When something may be at the broker
        the stop sends nothing more, because that could close it twice.
        """
        key = _slkey(symbol, exchange, product)
        run = self._new_run(
            key, {"symbol": symbol, "exchange": exchange, "product": product, "mode": mode}
        )
        with self._lock:
            unfinished = self._exits.get(run.exit_key)
            takes_over = unfinished is not None and key not in self._exit_inflight
            if takes_over:
                self._exit_inflight.add(key)
        try:
            answer = send()
            if unfinished is None:
                return answer
            if answer.complete:
                self._finish(run, "Every order to close the position has gone out.")
            elif not answer.all_refused:
                _ok, body, _code = answer.for_trader(symbol)
                self._keep(run, replace(unfinished, refused=(), close_message=body["message"]))
                self._emit_update(key, None, symbol=symbol, exchange=exchange, product=product)
            return answer
        finally:
            if takes_over:
                with self._lock:
                    self._exit_inflight.discard(key)

    def _notify(self, symbol: str, status: str, message: str) -> None:
        try:
            from extensions import socketio

            socketio.emit(
                "order_notification", {"symbol": symbol, "status": status, "message": message}
            )
        except Exception as e:
            logger.debug("Stop exit notice emit failed: %s", e)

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
                self._void_runs((key, mode or ""))
                self._last_persist.pop(key, None)
                self._last_exit_attempt.pop(key, None)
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
        self._emit_update(key, None, cleared=True, symbol=symbol, exchange=exchange, product=product)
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
        symbol, exchange, product, _mode = run.leg
        return read_open_quantity(symbol, exchange, product, auth)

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
