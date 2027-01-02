"""
Internal WebSocket client wrapper for connecting to the OpenAlgo WebSocket server.
This client handles authentication and provides a simple interface for services.
"""

import asyncio
import json
import os
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from queue import Queue
from typing import Any

import websockets
from dotenv import load_dotenv

# The asyncio event loop needs a real OS thread: eventlet's monkey-patching
# turns threading.Thread into a green thread, where asyncio.new_event_loop()
# cannot work. Anything that thread shares with the greenlets has to be real
# too, which is what this module is for.
from utils import real_threading as _original_threading
from utils import stream_registry
from utils.constants import INVALID_API_KEY
from utils.db_sessions import session_cleanup
from utils.logging import get_logger
from utils.runtime import is_monkey_patched

# Initialize logger
logger = get_logger(__name__)

_MODE_LABELS = {1: "LTP", 2: "Quote", 3: "Depth"}
_MODE_VALUES = {label.upper(): label for label in _MODE_LABELS.values()}


def _canonical_mode(value: Any) -> str:
    """Canonical client-side mode label without importing the proxy package.

    Importing ``websocket_proxy.mode_utils`` executes that package's broad
    ``__init__`` and eagerly imports every broker adapter.  This internal
    client needs only the three stable public labels, so keep the normalization
    local and side-effect free.
    """
    if isinstance(value, bool):
        raise TypeError("Mode must be LTP, Quote, or Depth")
    if isinstance(value, int):
        if value in _MODE_LABELS:
            return _MODE_LABELS[value]
        raise ValueError("Mode must be 1 (LTP), 2 (Quote), or 3 (Depth)")
    if isinstance(value, str):
        label = _MODE_VALUES.get(value.strip().upper())
        if label is not None:
            return label
    raise ValueError("Mode must be LTP, Quote, or Depth")


#: The dispatch thread calls what it is handed with this event.
_CALL = "call"
#: Stands for a broker login that could not be read.
_UNREAD = ""


def _read_login() -> str | None:
    """The mark of the broker login that can be live now, None without a login."""
    from utils.broker_keys import read_login_mark

    return read_login_mark()


def _is_replaced(api_key: str) -> bool:
    from database.auth_db import is_api_key_replaced

    return is_api_key_replaced(api_key)


class SignInFailed(Exception):
    """The proxy did not accept the sign-in of a connection. The message says why."""


class _Refusals:
    """How many sign-ins were refused in a row, for the broker login they were for."""

    def __init__(self) -> None:
        self.count = 0
        self.login: str | None = _UNREAD

    def add(self, login: str | None) -> int:
        if login and login != self.login:
            self.login = login
            self.count = 0
        self.count += 1
        return self.count


class WebSocketClient:
    """
    Internal WebSocket client for connecting to OpenAlgo WebSocket server.
    Handles authentication, subscriptions, and data routing.
    """

    #: Bound on callback payloads queued for the hub. The producer is a feed
    #: that never blocks, so an unbounded queue would grow until the worker is
    #: OOM-killed if a subscriber stalled. Shedding the newest is the right
    #: trade for market data: the next tick supersedes it anyway.
    DISPATCH_QUEUE_MAX = 10000

    #: Idle poll gap for the dispatcher under eventlet. It drains everything
    #: available before sleeping, so this only bounds latency when the queue is
    #: empty.
    DISPATCH_POLL_SECONDS = 0.005

    #: Where nothing is patched (gthread, the development server) the dispatcher
    #: is a real thread and blocks on the queue instead of polling; this is how
    #: often it wakes to notice a disconnect.
    DISPATCH_BLOCK_SECONDS = 0.5

    #: How long connect() waits for the socket, and then again for the proxy to
    #: accept the API key.
    CONNECT_TIMEOUT_SECONDS = 10

    #: How long the proxy may take to answer the sign-in of a reconnect. It
    #: connects to the broker meanwhile, which takes up to 15 seconds with some
    #: brokers, and it may try that twice.
    SIGN_IN_TIMEOUT_SECONDS = 40

    #: Waits after refused sign-ins, the last one repeats. Each sign-in costs up
    #: to four at the broker, which may block an address that keeps failing.
    SIGN_IN_WAITS_SECONDS = (2, 4, 8, 16, 30, 60, 120)

    #: How often a client that waits to sign in looks for a new broker login.
    LOGIN_LOOK_SECONDS = 30

    #: Without a broker login, the looks after which the client signs in anyway.
    SIGN_IN_ANYWAY_LOOKS = 60

    #: At least this long between a sign-in and one that sign_in_soon() asks for.
    SIGN_IN_GAP_SECONDS = 30

    #: How long a read on the dispatch thread may take.
    READ_TIMEOUT_SECONDS = 10

    #: Reconnect backoff: 2, 4, 8, 16, then this ceiling, for as long as the
    #: client is running. The count resets once a reconnect authenticates.
    RECONNECT_MAX_BACKOFF_SECONDS = 30

    #: Consecutive failed reconnects logged with a traceback before the rest of
    #: the streak is logged as a short warning, now and then.
    RECONNECT_VERBOSE_FAILURES = 5

    #: Pause after the proxy closes the connection before dialling it again.
    #: systemd stops every process of the service at once, so on a restart the
    #: proxy vanishes a moment before this process is told to stop; an instant
    #: redial raced that signal and logged a refused connection as an error.
    #: The proxy's own supervisor waits longer than this before restarting it.
    RECONNECT_AFTER_CLOSE_SECONDS = 1

    #: Consecutive refused connections to the proxy after which it is reported
    #: as down rather than restarting: about a minute at 5 seconds apart.
    UNREACHABLE_ERROR_AFTER = 12

    def __init__(self, api_key: str, host: str = "localhost", port: int = 8765):
        """
        Initialize the WebSocket client

        Args:
            api_key: API key for authentication
            host: WebSocket server host
            port: WebSocket server port
        """
        self.ws_url = f"ws://{host}:{port}"
        self.api_key = api_key
        self.ws = None
        self.loop = None
        self.thread = None
        self.connected = False
        self.authenticated = False
        self.running = False

        # Message handling
        self.message_queue = Queue()
        self.callbacks = {
            "market_data": [],
            "auth": [],
            "subscribe": [],
            "unsubscribe": [],
            "error": [],
        }

        # Callbacks are handed to the hub, never run on the loop thread.
        # _handle_message() runs on the asyncio loop's real OS thread, and the
        # callbacks registered here reach SocketIO, the event bus and the
        # sandbox engine, all of which use eventlet primitives. Touching one
        # from a foreign thread raises "greenlet.error: Cannot switch to a
        # different thread" inside the hub and wedges that thread for good
        # (issues #1402, #1473, #1569). So the loop thread only enqueues, and a
        # green thread does the calling. Under the gthread worker and the dev
        # server nothing is patched and the dispatcher is a real thread of its
        # own, so a slow callback still never holds up the loop.
        self._dispatch_queue = _original_threading.Queue(maxsize=self.DISPATCH_QUEUE_MAX)
        self._dispatch_thread = None
        self._dispatch_dropped = 0
        self._has_ended = False
        self._is_sign_in_wanted = False
        self._sign_in_sent_at = 0.0

        # Subscription tracking.
        #
        # A REAL lock, never eventlet's green semaphore. _handle_message()
        # takes it on the asyncio loop's OS thread while subscribe(),
        # unsubscribe() and get_market_data() take it from greenlets.
        # Contended across that boundary a green semaphore raises
        # "greenlet.error: Cannot switch to a different thread" inside the
        # hub and leaves the loop thread blocked forever: acks stop
        # resolving, ping/pong goes unanswered, and every later subscribe
        # burns its full timeout. The feed dies silently, and only under
        # gunicorn+eventlet. Each section this guards is a dict update, so
        # a real lock costs microseconds.
        self.active_subscriptions = {}
        self.lock = _original_threading.Lock()

        # Market data cache
        self.market_data_cache = {}

        # Pending request acks — issue #1376. Maps request_id -> asyncio.Future.
        # Populated by subscribe()/unsubscribe() right before the WS send,
        # resolved by _handle_message() when a matching {type,request_id}
        # response arrives. Both producer and consumer run inside the
        # asyncio loop thread, so no extra locking is needed.
        self._pending_acks: dict[str, asyncio.Future] = {}

    def connect(self) -> bool:
        """
        Connect to the WebSocket server and authenticate

        Returns:
            bool: True if connected and authenticated successfully
        """
        if self.connected:
            logger.info("Already connected to WebSocket server")
            return True

        try:
            self.running = True

            # Start the asyncio event loop in a separate thread
            self.thread = _original_threading.Thread(target=self._run_event_loop)
            self.thread.daemon = True
            self.thread.start()

            # Green thread (threading is monkey-patched under eventlet), so
            # callbacks run on the hub and never on self.thread.
            self._dispatch_thread = threading.Thread(
                target=self._run_dispatch_loop,
                daemon=True,
                name="openalgo-ws-dispatch",
            )
            self._dispatch_thread.start()

            # Wait for connection
            timeout = self.CONNECT_TIMEOUT_SECONDS
            start_time = time.time()
            while not self.connected and time.time() - start_time < timeout:
                time.sleep(0.1)

            if not self.connected:
                logger.error("Failed to connect to WebSocket server")
                self._abandon()
                return False

            # Wait for authentication
            start_time = time.time()
            while not self.authenticated and time.time() - start_time < timeout:
                time.sleep(0.1)

            if not self.authenticated:
                logger.error("Failed to authenticate with WebSocket server")
                self._abandon()
                return False

            logger.info("Successfully connected and authenticated")
            return True

        except Exception as e:
            logger.exception(f"Error connecting to WebSocket: {e}")
            self._abandon()
            return False

    def _abandon(self) -> None:
        """Stop both threads of a connect that failed. Never raises.

        A failed connect used to return with ``running`` still True, so its
        loop thread kept reconnecting in the background and its dispatch thread
        kept waking, for a client nobody holds: every retry while the proxy was
        still starting leaked one of each.
        """
        try:
            self.disconnect()
        except Exception:
            logger.exception("Could not stop a websocket client whose connect failed")

    @property
    def alive(self) -> bool:
        """True while this client is running and its loop thread is still up.

        A client that is alive may be between reconnects (``connected`` False
        for a moment); it will come back on its own. One that is not alive
        never will, and get_websocket_client replaces it.
        """
        thread = self.thread
        return bool(self.running and thread is not None and thread.is_alive())

    def sign_in_soon(self) -> None:
        """Have a client whose sign-in was refused try again without its long waits.

        For what a person asked for. The next try goes out at once, or
        SIGN_IN_GAP_SECONDS after the last one. Any thread may call it.
        """
        self._is_sign_in_wanted = True

    def _is_sign_in_due(self) -> bool:
        since_last = time.monotonic() - self._sign_in_sent_at
        return self._is_sign_in_wanted and since_last >= self.SIGN_IN_GAP_SECONDS

    def has_callback(self, event_type: str, callback: Callable) -> bool:
        """Whether ``callback`` is already registered for ``event_type``."""
        return callback in self.callbacks.get(event_type, ())

    def adopt_callbacks(self, other: "WebSocketClient") -> None:
        """Take over every callback registered on ``other``, without duplicates.

        Used when a dead client is replaced, so a consumer that registered its
        tick and auth callbacks once keeps receiving them from the replacement.
        """
        for event_type, callbacks in other.callbacks.items():
            mine = self.callbacks.setdefault(event_type, [])
            for callback in list(callbacks):
                if callback not in mine:
                    mine.append(callback)

    def disconnect(self):
        """Disconnect from the WebSocket server"""
        self.running = False

        if self.loop and self.ws:
            # Scheduled, not awaited: the thread join below is what waits.
            # call_soon_threadsafe avoids building a concurrent Future whose
            # condition would belong to the wrong world.
            try:
                self.loop.call_soon_threadsafe(
                    lambda: self.loop.create_task(self._disconnect())
                )
            except RuntimeError:
                # The loop has already finished (a client that stopped
                # reconnecting); its socket went with it.
                pass

        # Wait for thread to finish
        if self.thread and self.thread.is_alive():
            # Cooperative: this is a real OS thread, and disconnect() is
            # called from greenlets (scalping teardown, close_all_clients),
            # where a blocking join would stop the worker for 5s.
            _original_threading.join(self.thread, timeout=5)

        self.connected = False
        self.authenticated = False
        with self.lock:
            self.active_subscriptions.clear()
            self.market_data_cache.clear()
        logger.info("Disconnected from WebSocket server")

    def _run_on_loop(self, coro, timeout: float):
        """Run a coroutine on the client's asyncio loop and wait for its result.

        ``asyncio.run_coroutine_threadsafe`` hands back a
        ``concurrent.futures.Future`` whose ``result()`` waits on a
        ``threading.Condition``. Under eventlet that condition is green while
        the loop thread resolving it is a real OS thread, and the two cannot
        pass a waiter between them: the waiting greenlet is simply never woken.
        Measured, an ack that arrived in 0.3s still cost the caller the whole
        10s timeout, and when the hub does try to switch into that waiter it
        raises ``greenlet.error: Cannot switch to a different thread`` instead.
        That is why a subscribe used to take its full 12 seconds whenever it
        had to wait at all.

        So nothing is handed across the boundary except one plain boolean: a
        real Event the loop thread sets, polled here with a sleep that eventlet
        turns into a yield. ``call_soon_threadsafe`` is used rather than
        ``run_coroutine_threadsafe`` so no concurrent Future is built at all.

        Raises TimeoutError if the coroutine has not finished in ``timeout``,
        and re-raises whatever the coroutine raised.
        """
        done = _original_threading.Event()
        box: dict[str, Any] = {}

        async def runner():
            try:
                box["value"] = await coro
            except BaseException as exc:  # noqa: BLE001 - re-raised below
                box["error"] = exc
            finally:
                done.set()

        self.loop.call_soon_threadsafe(lambda: self.loop.create_task(runner()))

        if not _original_threading.wait_for(done, timeout):
            raise TimeoutError("timed out waiting for the websocket proxy")
        if "error" in box:
            raise box["error"]
        return box.get("value")

    async def _send_and_await_ack(
        self, message: dict, request_id: str, timeout: float
    ) -> dict:
        """Send a message and await the proxy's matching response.

        Runs inside the asyncio loop thread (called via run_coroutine_threadsafe).
        Registers a future under request_id, sends the JSON, then awaits the
        future — which _handle_message() resolves when the proxy's response
        arrives carrying the same request_id.
        """
        fut: asyncio.Future = self.loop.create_future()
        self._pending_acks[request_id] = fut
        try:
            await self.ws.send(json.dumps(message))
            return await asyncio.wait_for(fut, timeout=timeout)
        finally:
            self._pending_acks.pop(request_id, None)

    def subscribe(self, symbols: list[dict[str, str]], mode: str = "Quote") -> dict[str, Any]:
        """
        Subscribe to market data for symbols.

        Now awaits the proxy's per-symbol ack (issue #1376) so partial
        failures (invalid tokens, broker capacity, expired F&O strikes)
        surface to the caller rather than being silently swallowed.
        ``active_subscriptions`` is updated only for symbols the broker
        actually accepted.

        Args:
            symbols: List of dicts with 'symbol' and 'exchange' keys
            mode: Subscription mode - "LTP", "Quote", or "Depth"

        Returns:
            Dict with overall ``status`` ("success" / "partial" / "error"),
            a per-symbol ``subscriptions`` list each carrying its own
            status, and the originating ``mode``.
        """
        if not self.connected or not self.authenticated:
            return {"status": "error", "message": "Not connected or authenticated"}
        if not self.loop or not self.ws:
            return {"status": "error", "message": "WebSocket connection not available"}

        try:
            canonical_mode = _canonical_mode(mode)
        except (TypeError, ValueError) as exc:
            return {"status": "error", "message": str(exc)}

        try:
            request_id = str(uuid.uuid4())
            subscription_msg = {
                "action": "subscribe",
                "symbols": symbols,
                "mode": canonical_mode,
                "request_id": request_id,
            }
            # Outer timeout slightly longer than the inner ack timeout so the
            # asyncio.wait_for fires first and produces a clean error.
            ack = self._run_on_loop(
                self._send_and_await_ack(subscription_msg, request_id, timeout=10),
                timeout=12,
            )
        except TimeoutError:
            logger.warning(
                f"Subscribe timed out waiting for proxy ack (mode={mode}, "
                f"symbols={len(symbols)})"
            )
            return {
                "status": "error",
                "message": "Timed out waiting for proxy subscribe response",
                "mode": canonical_mode,
            }
        except Exception as e:
            logger.exception(f"Error subscribing to symbols: {e}")
            return {"status": "error", "message": str(e)}

        # Mark only the symbols the proxy/broker actually accepted.
        per_symbol = ack.get("subscriptions", []) or []
        with self.lock:
            for entry in per_symbol:
                if entry.get("status") != "success":
                    continue
                sym = entry.get("symbol")
                exch = entry.get("exchange")
                if not sym or not exch:
                    continue
                key = f"{exch}:{sym}"
                if key not in self.active_subscriptions:
                    self.active_subscriptions[key] = set()
                try:
                    accepted_mode = _canonical_mode(
                        entry.get("mode", canonical_mode)
                    )
                except (TypeError, ValueError):
                    continue
                self.active_subscriptions[key].add(accepted_mode)

        return {
            "status": ack.get("status", "success"),
            "message": ack.get("message", f"Subscribed to {len(symbols)} symbols"),
            "subscriptions": per_symbol,
            "broker": ack.get("broker"),
            "mode": canonical_mode,
        }

    def _remove_acknowledged_modes(
        self,
        successful: list[dict[str, Any]],
        requested_modes: dict[tuple[str, str], set[str]],
    ) -> None:
        """Apply exact successful acks, conservatively supporting old proxies."""
        removals: list[tuple[str, str, str]] = []
        missing = object()
        for entry in successful:
            sym = entry.get("symbol")
            exch = entry.get("exchange")
            if not sym or not exch:
                continue
            candidates = requested_modes.get((exch, sym), set())
            raw_mode = entry.get("mode", missing)
            if raw_mode is missing:
                # A legacy proxy did not identify which same-symbol mode it
                # acknowledged.  One candidate is safe; two are ambiguous.
                if len(candidates) != 1:
                    continue
                acknowledged_mode = next(iter(candidates))
            else:
                try:
                    acknowledged_mode = _canonical_mode(raw_mode)
                except (TypeError, ValueError):
                    continue
                if acknowledged_mode not in candidates:
                    continue
            removals.append((exch, sym, acknowledged_mode))

        with self.lock:
            for exch, sym, acknowledged_mode in removals:
                key = f"{exch}:{sym}"
                if key not in self.active_subscriptions:
                    continue
                self.active_subscriptions[key].discard(acknowledged_mode)
                if not self.active_subscriptions[key]:
                    del self.active_subscriptions[key]
                    self.market_data_cache.pop(key, None)

    def unsubscribe(self, symbols: list[dict[str, str]], mode: str = "Quote") -> dict[str, Any]:
        """
        Unsubscribe from market data. Awaits the proxy's ack (issue #1376) so
        callers see real per-symbol success/failure instead of an unconditional
        "success" returned the moment bytes leave the local socket.

        Args:
            symbols: List of dicts with 'symbol' and 'exchange' keys
            mode: Subscription mode - "LTP", "Quote", or "Depth"

        Returns:
            Dict with unsubscription status
        """
        if not self.connected or not self.authenticated:
            return {"status": "error", "message": "Not connected or authenticated"}
        if not self.loop or not self.ws:
            return {"status": "error", "message": "WebSocket connection not available"}

        try:
            canonical_mode = _canonical_mode(mode)
            wire_symbols = []
            requested_modes: dict[tuple[str, str], set[str]] = {}
            for symbol_info in symbols:
                item_mode = _canonical_mode(
                    symbol_info["mode"]
                    if "mode" in symbol_info
                    else canonical_mode
                )
                wire_symbol = {**symbol_info, "mode": item_mode}
                wire_symbols.append(wire_symbol)
                sym = wire_symbol.get("symbol")
                exch = wire_symbol.get("exchange")
                if sym and exch:
                    requested_modes.setdefault((exch, sym), set()).add(item_mode)
        except (TypeError, ValueError) as exc:
            return {"status": "error", "message": str(exc)}

        try:
            request_id = str(uuid.uuid4())
            unsubscription_msg = {
                "action": "unsubscribe",
                "symbols": wire_symbols,
                "mode": canonical_mode,
                "request_id": request_id,
            }
            ack = self._run_on_loop(
                self._send_and_await_ack(unsubscription_msg, request_id, timeout=10),
                timeout=12,
            )
        except TimeoutError:
            logger.warning(
                f"Unsubscribe timed out waiting for proxy ack (mode={mode}, "
                f"symbols={len(symbols)})"
            )
            return {
                "status": "error",
                "message": "Timed out waiting for proxy unsubscribe response",
                "mode": canonical_mode,
            }
        except Exception as e:
            logger.exception(f"Error unsubscribing from symbols: {e}")
            return {"status": "error", "message": str(e)}

        # Update local tracking only for symbols the proxy confirmed.
        successful = ack.get("successful", []) or []
        self._remove_acknowledged_modes(successful, requested_modes)

        return {
            "status": ack.get("status", "success"),
            "message": ack.get("message", f"Unsubscribed from {len(symbols)} symbols"),
            "successful": successful,
            "failed": ack.get("failed", []),
            "broker": ack.get("broker"),
            "mode": canonical_mode,
        }

    def unsubscribe_all(self) -> dict[str, Any]:
        """Unsubscribe from all symbols, retaining any broker-refused owners."""
        if not self.connected or not self.authenticated:
            return {"status": "error", "message": "Not connected or authenticated"}
        if not self.loop or not self.ws:
            return {"status": "error", "message": "WebSocket connection not available"}

        try:
            with self.lock:
                requested_modes: dict[tuple[str, str], set[str]] = {}
                for symbol_key, modes in self.active_subscriptions.items():
                    exchange, symbol = symbol_key.split(":", 1)
                    canonical_modes = {
                        _canonical_mode(item_mode) for item_mode in modes
                    }
                    requested_modes[(exchange, symbol)] = canonical_modes

            request_id = str(uuid.uuid4())
            unsubscription_msg = {
                "action": "unsubscribe_all",
                "request_id": request_id,
            }
            ack = self._run_on_loop(
                self._send_and_await_ack(unsubscription_msg, request_id, timeout=10),
                timeout=12,
            )
        except TimeoutError:
            return {
                "status": "error",
                "message": "Timed out waiting for proxy unsubscribe response",
            }
        except Exception as e:
            logger.exception(f"Error unsubscribing from all symbols: {e}")
            return {"status": "error", "message": str(e)}

        successful = ack.get("successful", []) or []
        self._remove_acknowledged_modes(successful, requested_modes)
        return {
            "status": ack.get("status", "success"),
            "message": ack.get("message", "Unsubscription processing complete"),
            "successful": successful,
            "failed": ack.get("failed", []),
            "broker": ack.get("broker"),
        }

    def get_subscriptions(self) -> dict[str, Any]:
        """Get current active subscriptions"""
        with self.lock:
            subscriptions = []
            for symbol_key, modes in self.active_subscriptions.items():
                exchange, symbol = symbol_key.split(":")
                for mode in modes:
                    subscriptions.append({"exchange": exchange, "symbol": symbol, "mode": mode})

            return {
                "status": "success",
                "subscriptions": subscriptions,
                "count": len(subscriptions),
            }

    def get_market_data(
        self, symbol: str | None = None, exchange: str | None = None
    ) -> dict[str, Any]:
        """
        Get cached market data

        Args:
            symbol: Symbol to get data for (optional)
            exchange: Exchange to get data for (optional)

        Returns:
            Market data dictionary
        """
        with self.lock:
            if symbol and exchange:
                key = f"{exchange}:{symbol}"
                return self.market_data_cache.get(key, {})
            else:
                return dict(self.market_data_cache)

    def _dispatch(self, event_type: str, data: dict) -> None:
        """Hand a callback payload to the hub. Runs on the loop thread."""
        try:
            self._dispatch_queue.put_nowait((event_type, data))
        except Exception:
            self._dispatch_dropped += 1
            if self._dispatch_dropped == 1 or self._dispatch_dropped % 1000 == 0:
                logger.warning(
                    f"WebSocket dispatch queue full ({self.DISPATCH_QUEUE_MAX}); "
                    f"dropped {self._dispatch_dropped} callback payload(s). A "
                    f"subscriber is slower than the feed."
                )

    def _run_dispatch_loop(self) -> None:
        """Call subscriber callbacks, on the hub rather than the loop thread.

        A plain threading.Thread runs this, which under eventlet is a green
        thread owned by the hub. That is the whole point: everything a callback
        touches (SocketIO, the event bus, the sandbox engine, the database) is
        then reached from the world those primitives belong to.

        The queue is real, so under eventlet get_nowait() plus a yield is the
        only safe way to read it; a blocking get() from a green thread would
        freeze the worker. Where nothing is patched (the gthread worker, the
        development server) this is a real thread, and it blocks on the queue
        instead of waking two hundred times a second to find it empty.
        """
        green = is_monkey_patched("thread")
        while self.running:
            try:
                if green:
                    event_type, data = self._dispatch_queue.get_nowait()
                else:
                    event_type, data = self._dispatch_queue.get(timeout=self.DISPATCH_BLOCK_SECONDS)
            except _original_threading.Empty:
                if self._has_ended:
                    return
                if green:
                    time.sleep(self.DISPATCH_POLL_SECONDS)
                continue
            if event_type == _CALL:
                data()
                continue
            for callback in list(self.callbacks.get(event_type, ())):
                try:
                    callback(data)
                except Exception as e:
                    logger.exception(f"Error in {event_type} callback: {e}")

    def register_callback(self, event_type: str, callback: Callable):
        """
        Register a callback for specific event types

        Args:
            event_type: Type of event ('market_data', 'auth', 'subscribe', 'unsubscribe', 'error')
            callback: Function to call when event occurs
        """
        if event_type in self.callbacks:
            self.callbacks[event_type].append(callback)
            logger.info(f"Registered callback for {event_type} events")

    def unregister_callback(self, event_type: str, callback: Callable):
        """
        Unregister a callback

        Args:
            event_type: Type of event
            callback: Function to remove
        """
        if event_type in self.callbacks and callback in self.callbacks[event_type]:
            self.callbacks[event_type].remove(callback)
            logger.info(f"Unregistered callback for {event_type} events")

    def _run_event_loop(self):
        """Run the asyncio event loop in a separate thread"""
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)

        try:
            self.loop.run_until_complete(self._connect_and_run())
        except Exception as e:
            logger.exception(f"Error in event loop: {e}")
        finally:
            self.loop.close()

    async def _sleep_while_running(
        self, seconds: float, until: Callable[[], bool] = lambda: False
    ) -> None:
        """Back off before a reconnect, returning early once the client stops or ``until`` holds.

        A plain asyncio.sleep of up to thirty seconds held the loop thread past
        disconnect(), whose join gives up after five, so a stopped client's
        thread lingered for the rest of the backoff.
        """
        deadline = time.monotonic() + seconds
        while self.running and not until():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            await asyncio.sleep(min(0.25, remaining))

    async def _read_on_dispatcher(self, read: Callable[[], Any], unread: Any) -> Any:
        """What ``read`` returns on the dispatch thread, or ``unread`` when it fails or takes too long.

        Under eventlet the loop's own OS thread must not touch the database.
        """
        answer: list[Any] = []

        def call() -> None:
            try:
                with session_cleanup():
                    answer.append(read())
            except Exception:
                logger.debug("A read for the market data connection failed", exc_info=True)
                answer.append(unread)

        self._dispatch(_CALL, call)
        deadline = time.monotonic() + self.READ_TIMEOUT_SECONDS
        while self.running and not answer and time.monotonic() < deadline:
            await asyncio.sleep(0.05)
        return answer[0] if answer else unread

    async def _look_for_login(self) -> str | None:
        return await self._read_on_dispatcher(_read_login, _UNREAD)

    async def _wait_to_sign_in_again(self, refusals: _Refusals, reason: SignInFailed) -> None:
        """Wait until the next sign-in is worth its price, or somebody logs in or asks for one."""
        login = await self._look_for_login()
        count = refusals.add(login)
        if login is None:
            wait = self.SIGN_IN_ANYWAY_LOOKS * self.LOGIN_LOOK_SECONDS
        else:
            wait = self.SIGN_IN_WAITS_SECONDS[min(count, len(self.SIGN_IN_WAITS_SECONDS)) - 1]
        if count <= self.RECONNECT_VERBOSE_FAILURES or count % 10 == 0:
            logger.warning(
                f"The market data server did not accept the sign-in ({reason}); next try in "
                f"{wait} seconds, or soon after a broker login (attempt {count})"
            )
        while self.running and wait > 0:
            step = min(wait, self.LOGIN_LOOK_SECONDS)
            await self._sleep_while_running(step, until=self._is_sign_in_due)
            if self._is_sign_in_due():
                return
            wait -= step
            if wait > 0:
                now = await self._look_for_login()
                if now and now != login:
                    return

    async def _connect_and_run(self):
        """Connect, authenticate and handle messages, reconnecting until stopped.

        The client used to count reconnects for its whole life and stop for
        good at the fifth, while ``running`` stayed True and the client stayed
        cached: after the fifth proxy restart in a worker's lifetime every
        tick-driven stop in the process went quiet until the next restart. The
        count now covers one streak of failures only, is reset by a reconnect
        that authenticates, and never ends the loop while the client runs. Only
        a reconnect whose API key was replaced by another one does.
        """
        failures = 0
        refusals = _Refusals()
        stopping_noted = False
        has_signed_in = False

        while self.running:
            if self._app_stopping():
                # The proxy goes down with the app, so there is nothing to
                # reconnect to and nothing wrong. Wait quietly for disconnect().
                if not stopping_noted:
                    logger.info("OpenAlgo is stopping; the market data client will not reconnect")
                    stopping_noted = True
                await self._sleep_while_running(0.5)
                continue

            try:
                async with self._open_socket() as websocket:
                    self.ws = websocket
                    self.connected = True
                    if failures + refusals.count <= self.RECONNECT_VERBOSE_FAILURES:
                        logger.info(f"Connected to WebSocket server at {self.ws_url}")

                    # Authenticate immediately after connection
                    await self._authenticate()
                    if has_signed_in:
                        # connect() waits for the first one, and gives up on it.
                        await self._wait_for_sign_in(websocket)
                        failures = 0
                        refusals = _Refusals()

                    # Handle messages
                    async for message in websocket:
                        if not self.running:
                            break
                        await self._handle_message(message)
                        if self.authenticated and not has_signed_in:
                            has_signed_in = True
                            failures = 0

                # A clean close ends the iteration without raising; the socket
                # is gone either way, so say so before reconnecting.
                self.connected = False
                self.authenticated = False
                if self.running:
                    await self._sleep_while_running(self.RECONNECT_AFTER_CLOSE_SECONDS)

            except websockets.exceptions.ConnectionClosed as e:
                self.connected = False
                self.authenticated = False

                if self.running and not self._app_stopping():
                    logger.warning(f"WebSocket connection closed: {e}")
                    failures += 1
                    wait_time = min(2**failures, self.RECONNECT_MAX_BACKOFF_SECONDS)
                    logger.info(f"Reconnecting in {wait_time} seconds... (attempt {failures})")
                    await self._sleep_while_running(wait_time)

            except SignInFailed as e:
                self.connected = False
                self.authenticated = False

                if self.running and not self._app_stopping():
                    # The proxy gives this answer too when its key check failed on the database.
                    has_ended = str(e) == INVALID_API_KEY and await self._read_on_dispatcher(
                        lambda: _is_replaced(self.api_key), False
                    )
                    self._dispatch("error", {"status": "error", "message": str(e)})
                    if has_ended:
                        logger.warning(
                            "The API key of this market data connection was replaced, so the "
                            "connection ends. The next one is made with the current key."
                        )
                        self._has_ended = True
                        return
                    await self._wait_to_sign_in_again(refusals, e)

            except OSError as e:
                # Refused, reset or timed out: the proxy is not listening, which
                # is what a proxy restart or an app stop looks like from here.
                # A traceback adds nothing, and on every restart it filled the
                # error log with a failure that was not one.
                self.connected = False
                self.authenticated = False

                if self.running and not self._app_stopping():
                    failures += 1
                    wait_time = (
                        5
                        if failures <= self.RECONNECT_VERBOSE_FAILURES
                        else self.RECONNECT_MAX_BACKOFF_SECONDS
                    )
                    if failures == self.UNREACHABLE_ERROR_AFTER:
                        logger.error(
                            f"The market data server at {self.ws_url} has not accepted a "
                            f"connection for {failures} attempts. Live prices and "
                            "tick-driven stops are not updating until it is back."
                        )
                    elif failures <= self.RECONNECT_VERBOSE_FAILURES or failures % 10 == 0:
                        logger.warning(
                            f"Market data server at {self.ws_url} is not accepting connections "
                            f"({e}); retrying in {wait_time} seconds (attempt {failures})"
                        )
                    await self._sleep_while_running(wait_time)

            except Exception as e:
                self.connected = False
                self.authenticated = False

                if self.running and not self._app_stopping():
                    failures += 1
                    if failures <= self.RECONNECT_VERBOSE_FAILURES:
                        logger.exception(f"Error in WebSocket connection: {e}")
                        wait_time = 5
                    else:
                        # A long outage: keep trying, but quietly and less often.
                        wait_time = self.RECONNECT_MAX_BACKOFF_SECONDS
                        if failures % 10 == 0:
                            logger.warning(
                                "Still cannot reach the market data server after "
                                f"{failures} attempts; retrying every {wait_time} seconds"
                            )
                    await self._sleep_while_running(wait_time)
                elif self.running:
                    logger.info(f"Market data connection ended while OpenAlgo is stopping: {e}")
                else:
                    # disconnect() closed the socket on purpose.
                    logger.debug(f"Market data connection ended after disconnect: {e}")

    @staticmethod
    def _app_stopping() -> bool:
        """Whether OpenAlgo has begun to stop, so a lost proxy is expected."""
        return stream_registry.should_stop()

    def _open_socket(self):
        return websockets.connect(self.ws_url)

    async def _authenticate(self):
        """Send authentication message"""
        auth_msg = {"action": "authenticate", "api_key": self.api_key}

        # Before it is sent: one that is asked for during this try is still to come.
        self._is_sign_in_wanted = False
        self._sign_in_sent_at = time.monotonic()
        await self.ws.send(json.dumps(auth_msg))
        logger.debug("Sent authentication request")

    async def _wait_for_sign_in(self, websocket) -> None:
        """Handle messages until the proxy has accepted the API key.

        The proxy leaves a connection open whose sign-in failed at the broker,
        so a client that did not look would stay on it without prices for good.

        Raises:
            SignInFailed: It was refused, or no answer came in time.
        """
        try:
            async with asyncio.timeout(self.SIGN_IN_TIMEOUT_SECONDS):
                while not self.authenticated:
                    message = await websocket.recv()
                    answer = json.loads(message)
                    if answer.get("status") == "error":
                        raise SignInFailed(answer.get("message"))
                    await self._handle_message(message)
        except TimeoutError:
            raise SignInFailed(f"no answer in {self.SIGN_IN_TIMEOUT_SECONDS} seconds") from None

    async def _restore_subscriptions(self):
        """Restore accepted symbols after the proxy creates a fresh adapter."""
        with self.lock:
            by_mode = {}
            for symbol_key, modes in self.active_subscriptions.items():
                exchange, symbol = symbol_key.split(":", 1)
                for mode in modes:
                    by_mode.setdefault(mode, []).append({"symbol": symbol, "exchange": exchange})

        for mode, symbols in sorted(by_mode.items()):
            await self.ws.send(
                json.dumps({"action": "subscribe", "symbols": symbols, "mode": mode})
            )

    async def _disconnect(self):
        """Disconnect from WebSocket"""
        if self.ws:
            await self.ws.close()

    async def _handle_message(self, message: str):
        """Handle incoming WebSocket messages"""
        try:
            data = json.loads(message)
            msg_type = data.get("type", data.get("status"))

            # Handle authentication response
            if msg_type == "auth":
                if data.get("status") == "success":
                    self.authenticated = True
                    logger.info("Authentication successful")
                    await self._restore_subscriptions()
                else:
                    logger.error(f"Authentication failed: {data.get('message')}")

                # Trigger auth callbacks
                self._dispatch("auth", data)

            # Handle market data
            elif msg_type == "market_data":
                symbol = data.get("symbol")
                exchange = data.get("exchange")

                if symbol and exchange:
                    # Subscription cleanup and cache ownership share this
                    # real OS-thread lock. Whichever wins the race, a frame
                    # arriving after the final acknowledged unsubscribe cannot
                    # recreate a cache entry with no remaining owner.
                    with self.lock:
                        key = f"{exchange}:{symbol}"
                        if self.active_subscriptions.get(key):
                            self.market_data_cache[key] = data

                    # Trigger market data callbacks
                    self._dispatch("market_data", data)

            # Handle subscription responses
            elif msg_type == "subscribe":
                # Resolve the pending ack future for the originating request, if any
                # (issue #1376 — callers waiting on subscribe() will unblock here).
                rid = data.get("request_id")
                if rid:
                    fut = self._pending_acks.get(rid)
                    if fut is not None and not fut.done():
                        fut.set_result(data)
                # Generic subscribe-event callbacks still fire (backward compat).
                self._dispatch("subscribe", data)

            # Handle unsubscription responses
            elif msg_type == "unsubscribe":
                rid = data.get("request_id")
                if rid:
                    fut = self._pending_acks.get(rid)
                    if fut is not None and not fut.done():
                        fut.set_result(data)
                self._dispatch("unsubscribe", data)

            # Handle errors
            elif data.get("status") == "error":
                logger.error(f"Error from server: {data.get('message')}")
                # Settle the request this error answers, if it names one.
                # The proxy refuses a subscribe outright when the user has
                # no broker adapter; without this the ack future stayed
                # pending and the caller waited its whole timeout for a
                # reply that had already arrived.
                rid = data.get("request_id")
                if rid:
                    fut = self._pending_acks.get(rid)
                    if fut is not None and not fut.done():
                        fut.set_result(data)
                self._dispatch("error", data)

        except json.JSONDecodeError:
            logger.error(f"Invalid JSON message: {message}")
        except Exception as e:
            logger.exception(f"Error handling message: {e}")


# Singleton instance management
#
# One client per API key, shared by every consumer in the process (the
# scalping risk monitor, the strategy tick feed, the websocket service).
#
# _client_lock guards the two dicts below and nothing else: it is never held
# across a connect, which can take up to twice CONNECT_TIMEOUT_SECONDS. It used
# to be, and every caller for every key queued behind one slow connect, which
# under the gthread worker is a request thread per caller. A real lock, because
# its critical section is dict work only and any thread in any runtime may ask
# for a client.
_client_instances: dict[str, WebSocketClient] = {}
_client_lock = _original_threading.Lock()


class _PendingConnect:
    """One connect in progress for a key, which other callers wait on."""

    __slots__ = ("client", "done")

    def __init__(self) -> None:
        self.done = _original_threading.Event()
        self.client: WebSocketClient | None = None


_pending_connects: dict[str, _PendingConnect] = {}

#: The message a caller gets when the market data server cannot be reached.
CONNECT_FAILED_MESSAGE = "Failed to connect to WebSocket server"


def get_websocket_client(
    api_key: str, host: str = "localhost", port: int | None = None
) -> WebSocketClient:
    """
    Get or create a WebSocket client instance for the given API key.
    Uses singleton pattern to reuse connections.

    Single flight per key: one caller connects while the others for that key
    wait for its result, and callers for other keys are not held up at all.
    A cached client that has stopped for good (see ``WebSocketClient.alive``)
    is replaced, and the replacement takes over its callbacks, so a consumer
    that registered once keeps receiving ticks.

    Args:
        api_key: API key for authentication
        host: WebSocket server host
        port: WebSocket server port, by default the one this OpenAlgo's own
            server listens on (WEBSOCKET_PORT)

    Returns:
        WebSocketClient instance

    Raises:
        ConnectionError: The server could not be reached or refused the key.
    """
    if port is None:
        port = int(os.getenv("WEBSOCKET_PORT", "8765"))
    with _client_lock:
        client = _client_instances.get(api_key)
        if client is not None and client.alive:
            return client
        pending = _pending_connects.get(api_key)
        owner = pending is None
        if owner:
            pending = _PendingConnect()
            _pending_connects[api_key] = pending

    if not owner:
        # Somebody else is connecting this key; share their result.
        _original_threading.wait_for(pending.done, 2 * WebSocketClient.CONNECT_TIMEOUT_SECONDS + 10)
        if pending.client is not None:
            return pending.client
        raise ConnectionError(CONNECT_FAILED_MESSAGE)

    stale = client
    try:
        replacement = WebSocketClient(api_key, host, port)
        if stale is not None:
            replacement.adopt_callbacks(stale)
            try:
                # Its loop has ended; this stops the dispatch thread it left.
                stale.disconnect()
            except Exception:
                logger.exception("Could not stop a websocket client that had stopped reconnecting")
        connected = replacement.connect()
        with _client_lock:
            # Cached even when the connect failed: a dead client is replaced on
            # the next call, and it carries the callbacks over to that one.
            _client_instances[api_key] = replacement
        if not connected:
            raise ConnectionError(CONNECT_FAILED_MESSAGE)
        pending.client = replacement
        return replacement
    finally:
        with _client_lock:
            if _pending_connects.get(api_key) is pending:
                del _pending_connects[api_key]
        pending.done.set()


@contextmanager
def moving_to_new_key(replaced_key: str | None, new_key: str) -> Iterator[None]:
    """Keep the client of a replaced API key across the change, which the body saves.

    The proxy closes its connection, and it comes back as it does after a
    broker login: the same client, with its callbacks and its subscriptions. A
    new client would hold neither, so while the change is saved a caller with
    either key gets this one.
    """
    with _client_lock:
        client = _client_instances.get(replaced_key) if replaced_key else None
        if client is None or new_key in _client_instances:
            client = None
        else:
            _client_instances[new_key] = client
    try:
        yield
    except BaseException:
        if client is not None:
            _forget_client(new_key, client)
        raise
    if client is not None and replaced_key:
        client.api_key = new_key
        _forget_client(replaced_key, client)


def _forget_client(api_key: str, client: WebSocketClient) -> None:
    with _client_lock:
        if _client_instances.get(api_key) is client:
            del _client_instances[api_key]


def close_websocket_client(api_key: str) -> bool:
    """Close and forget the client for one API key, if there is one.

    For when that key stops being valid (rotated or revoked): its client would
    otherwise stay cached, authenticated with the old key until the proxy
    restarts. The next get_websocket_client builds a fresh one.

    Returns:
        True when a client was closed.
    """
    with _client_lock:
        client = _client_instances.pop(api_key, None)
    if client is None:
        return False
    try:
        client.disconnect()
    except Exception:
        logger.exception("Error closing a websocket client")
    return True


def close_all_clients():
    """Close all WebSocket client connections"""
    with _client_lock:
        clients = list(_client_instances.values())
        _client_instances.clear()
    for client in clients:
        try:
            client.disconnect()
        except Exception as e:
            logger.exception(f"Error closing client: {e}")
