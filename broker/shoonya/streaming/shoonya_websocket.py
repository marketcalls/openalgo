"""
Shoonya WebSocket Client Implementation
Handles connection to Shoonya's market data streaming API
"""

import json
import threading
import time
import weakref
from collections import deque
from collections.abc import Callable
from typing import Any

import websocket

from utils.logging import get_logger


class _WeakCallback:
    """Holds an external callback without keeping its owner alive.

    Bound methods are stored via ``weakref.WeakMethod``. The adapter passes
    ``self._on_message`` and friends, so a strong reference here would pin the
    adapter to this client — and this client is pinned by its own running
    threads, so neither object's ``__del__`` could ever run and the adapter's
    ZMQ socket and bound port would leak with it. Plain functions have no owner
    to leak, so they are held strongly.
    """

    __slots__ = ("_ref", "_strong")

    def __init__(self, fn: Callable | None):
        self._ref: weakref.WeakMethod | None = None
        self._strong: Callable | None = None
        if fn is None:
            return
        try:
            self._ref = weakref.WeakMethod(fn)
        except TypeError:
            # Not a bound method (plain function, lambda, functools.partial)
            self._strong = fn

    def __bool__(self) -> bool:
        return self._ref is not None or self._strong is not None

    def resolve(self) -> Callable | None:
        """Return the live callable, or None if its owner has been collected."""
        if self._strong is not None:
            return self._strong
        if self._ref is not None:
            return self._ref()
        return None


def _make_ws_runner(client: "ShoonyaWebSocket", ws: Any) -> Callable:
    """Thread target that blocks in ``run_forever`` for the whole session.

    ``_weak_dispatch`` is no good here: it would resolve the weakref and then
    hold the client strongly in its frame for the entire connection. This
    runner keeps only the ``WebSocketApp`` alive (it must, to run it) and
    touches the client through a weakref, so an abandoned client stays
    collectable while its socket is up.
    """
    ref = weakref.ref(client)
    ping_interval = client.PING_INTERVAL
    ping_timeout = client.PING_TIMEOUT

    def runner() -> None:
        try:
            ws.run_forever(ping_interval=ping_interval, ping_timeout=ping_timeout)
        except Exception as e:
            target = ref()
            if target is not None:
                target.logger.error(f"WebSocket run error: {e}")
        finally:
            target = ref()
            if target is not None:
                target._cleanup_connection_state()

    return runner


def _make_heartbeat_runner(client: "ShoonyaWebSocket") -> Callable:
    """Thread target for the heartbeat loop, holding the client weakly.

    The loop resolves the weakref once per tick and drops it again before
    waiting, so a client abandoned mid-session becomes collectable within one
    HEARTBEAT_INTERVAL instead of being pinned forever.
    """
    ref = weakref.ref(client)

    def runner() -> None:
        while True:
            target = ref()
            if target is None:
                return
            # Grab what the wait needs, then drop the strong reference: holding
            # it across a HEARTBEAT_INTERVAL sleep would keep an abandoned
            # client (and its socket) alive for a whole interval.
            interval = target.HEARTBEAT_INTERVAL
            shutdown = target._shutdown_event
            del target

            if shutdown.wait(interval):
                return
            del shutdown

            target = ref()
            if target is None:
                return
            keep_going = target._heartbeat_beat()
            del target
            if not keep_going:
                return

    return runner


def _weak_dispatch(obj: "ShoonyaWebSocket", method_name: str) -> Callable:
    """Bind ``obj.method_name`` through a weak reference.

    Used for the callbacks handed to ``websocket.WebSocketApp`` and for thread
    targets: a bound method would make the WebSocketApp (and the thread running
    it) keep this client alive forever, so dropping the last external reference
    to a *connected* client would strand its socket and threads for the life of
    the process. Going through a weakref lets the client become collectable,
    at which point ``__del__`` runs ``stop()`` and the socket is released.
    """
    ref = weakref.ref(obj)

    def dispatch(*args: Any, **kwargs: Any) -> Any:
        target = ref()
        if target is None:
            return None
        return getattr(target, method_name)(*args, **kwargs)

    return dispatch


class ShoonyaWebSocket:
    """Shoonya WebSocket client for real-time market data"""

    # Connection constants
    WS_URL = "wss://trade.shoonya.com/NorenWSAPI/"
    CONNECTION_TIMEOUT = 15
    THREAD_JOIN_TIMEOUT = 5

    # Heartbeat constants. websocket-client requires PING_INTERVAL strictly
    # greater than PING_TIMEOUT, so they are pinned here rather than read
    # from the platform-wide WS_PING_* env vars (which the proxy server
    # tolerates being equal under the `websockets` library).
    HEARTBEAT_INTERVAL = 30
    HEARTBEAT_TIMEOUT = 120
    PING_INTERVAL = 30
    PING_TIMEOUT = 10
    HEARTBEAT_JOIN_TIMEOUT = 3

    # Market-data silence watchdog (issue #2075, same defect as Flattrade).
    # A Noren session that keeps answering heartbeats while delivering no
    # ticks is indistinguishable from a healthy one on _last_message_time
    # alone, because every inbound frame stamps it - heartbeat acks included.
    # Tick flow therefore gets its own clock, and the watchdog only arms once
    # data has been arriving over time: frames in DATA_ARM_BUCKETS distinct
    # buckets of DATA_ARM_BUCKET seconds, all within DATA_ARM_WINDOW. See
    # _update_last_data_time for why spread matters and a frame count does not.
    DATA_SILENCE_TIMEOUT = 180
    DATA_ARM_BUCKET = 30
    DATA_ARM_BUCKETS = 3
    DATA_ARM_WINDOW = 300

    # Subscription batching — Shoonya supports '#'-separated scrip lists in
    # a single message; chunk large lists so each WS send stays small and
    # add a small delay between chunks to avoid server-side rate limits.
    # Empirically Shoonya tolerates much faster pacing than the original
    # 0.5s/2.0s pair; 100ms / 500ms keeps headroom for very large bursts
    # and is invisible to single-symbol UI clicks (which skip the delay
    # entirely via the `if has_more` guard around the wait).
    MAX_SCRIPS_PER_BATCH = 100
    SUBSCRIPTION_DELAY = 0.1
    SUBSCRIPTION_RETRY_DELAY = 0.5

    # Message types (OAuth WebSocket API)
    MSG_TYPE_CONNECT = "a"
    MSG_TYPE_HEARTBEAT = "h"
    # The doc's heartbeat ack is "hk"; "h" is kept because some Noren
    # deployments echo the request type back instead. Only "h" was matched
    # before, so an "hk" ack fell through to the market-data path - harmless
    # while nothing read it, but it would have counted as a tick and defeated
    # the silence watchdog below.
    MSG_TYPE_HEARTBEAT_ACK = "hk"
    MSG_TYPE_AUTH_ACK = "ak"
    MSG_TYPE_TOUCHLINE_SUB = "t"
    MSG_TYPE_TOUCHLINE_UNSUB = "u"
    MSG_TYPE_DEPTH_SUB = "d"
    MSG_TYPE_DEPTH_UNSUB = "ud"

    # Authentication response
    AUTH_SUCCESS = "OK"

    def __init__(
        self,
        user_id: str,
        actid: str,
        susertoken: str,
        on_message: Callable | None = None,
        on_error: Callable | None = None,
        on_close: Callable | None = None,
        on_open: Callable | None = None,
    ):
        """
        Initialize Shoonya WebSocket client

        Args:
            user_id: User ID for authentication
            actid: Account ID for authentication
            susertoken: Session token for authentication
            on_message: Callback for incoming messages
            on_error: Callback for connection errors
            on_close: Callback for connection close
            on_open: Callback for connection open
        """
        # Authentication credentials
        self.user_id = user_id
        self.actid = actid
        self.susertoken = susertoken

        # Connection state
        self.ws = None
        self.ws_thread = None
        self.running = False
        self.connected = False

        # Phase 4a: distinguishes auth-failure from transient network drops so
        # the adapter can short-circuit the reconnect loop. Set True only when
        # the broker explicitly rejects auth (status != "OK" in the auth-ack
        # response). Persistent across the lifetime of this WS client.
        self.auth_failed = False
        self.auth_failure_reason: str | None = None

        # Callbacks — held weakly when they are bound methods so the owner
        # (normally ShoonyaWebSocketAdapter) stays collectable. See _WeakCallback.
        self.on_message = _WeakCallback(on_message)
        self.on_error = _WeakCallback(on_error)
        self.on_close = _WeakCallback(on_close)
        self.on_open = _WeakCallback(on_open)

        # Heartbeat management
        self._heartbeat_thread = None
        self._last_message_time = None
        self._heartbeat_lock = threading.Lock()

        # Market-data liveness, kept apart from _last_message_time above so a
        # socket that only answers heartbeats cannot pass for a live feed.
        # Per connection: _reset_data_liveness() clears all three.
        self._last_data_message_time = None
        self._data_watchdog_armed = False
        self._data_bucket_starts = deque(maxlen=self.DATA_ARM_BUCKETS)

        # Subscription batching — separate queues per (msg_type) since
        # touchline/depth use different message types but share one worker.
        self._pending_subscriptions: deque[tuple[str, str]] = deque()
        self._subscription_thread: threading.Thread | None = None
        self._subscription_lock = threading.Lock()

        # Phase 8: shutdown event lets every wait/sleep loop bail immediately
        # when stop() is called, instead of blocking up to N seconds. Critical
        # under gunicorn+eventlet where systemd graceful_timeout (30s) would
        # otherwise SIGKILL the worker mid-sleep.
        self._shutdown_event = threading.Event()

        # Logging
        self.logger = get_logger("shoonya_websocket")

    def __del__(self):
        """Last-resort teardown for a client dropped without stop().

        This only fires because the WebSocketApp, the run_forever thread and
        the heartbeat thread all hold this object weakly. Reinstating any of
        them as a bound method would silently make this dead code and strand
        one socket plus three threads per abandoned client.
        """
        try:
            self.stop()
        except Exception:
            pass

    def connect(self) -> bool:
        """
        Establish WebSocket connection with authentication

        Returns:
            bool: True if connection successful, False otherwise
        """
        if self.running:
            self.logger.warning("Already connected or connecting")
            return True

        try:
            self._initialize_connection()
            return self._wait_for_connection()
        except Exception as e:
            self.logger.error(f"Connection error: {e}")
            self.stop()
            return False

    def _initialize_connection(self) -> None:
        """Initialize WebSocket connection and start thread"""
        self.running = True
        # Phase 8: clear shutdown event so wait()s block normally on this
        # session even if the same client object was previously stopped.
        self._shutdown_event.clear()
        # Phase 4a: reset stale auth-failure state if this client object is
        # being reused for a fresh connection attempt.
        self.auth_failed = False
        self.auth_failure_reason = None

        # Weak dispatch: a bound method here would let the WebSocketApp — and
        # the thread blocked in run_forever() — pin this client, so an
        # abandoned connected client could never be collected and its socket
        # would stay ESTABLISHED for the life of the process.
        self.ws = websocket.WebSocketApp(
            self.WS_URL,
            on_open=_weak_dispatch(self, "_on_open"),
            on_message=_weak_dispatch(self, "_on_message"),
            on_error=_weak_dispatch(self, "_on_error"),
            on_close=_weak_dispatch(self, "_on_close"),
        )

        self.ws_thread = threading.Thread(target=_make_ws_runner(self, self.ws), daemon=True)
        self.ws_thread.start()

    def _wait_for_connection(self) -> bool:
        """
        Wait for WebSocket connection to be established

        Returns:
            bool: True if connected within timeout, False otherwise
        """
        # Phase 8: interruptible poll. Bail immediately if shutdown is signaled.
        start_time = time.time()

        while self.running and time.time() - start_time < self.CONNECTION_TIMEOUT:
            if self.connected:
                self.logger.info("WebSocket connected successfully")
                return True
            if self._shutdown_event.wait(0.1):
                self.logger.debug("Connection wait interrupted by shutdown")
                return False

        self.logger.error("Connection timeout")
        self.stop()
        return False

    # The run_forever loop lives in _make_ws_runner() rather than a bound
    # method here, so the thread does not keep this client alive.

    def _cleanup_connection_state(self) -> None:
        """Clean up connection state"""
        self.connected = False
        with self._heartbeat_lock:
            self._last_message_time = None
        self._reset_data_liveness()
        self._stop_heartbeat()

    def stop(self) -> None:
        """Stop the WebSocket connection and cleanup resources"""
        self.logger.info("Stopping WebSocket connection")

        self.running = False
        self.connected = False

        # Phase 8: signal every wait/sleep loop (heartbeat, connection-poll,
        # subscription worker) to bail immediately instead of blocking up to
        # HEARTBEAT_INTERVAL seconds.
        self._shutdown_event.set()

        # Drop any queued subscription batches; the worker exits when it
        # sees running=False on its next loop iteration.
        self.clear_pending_subscriptions()

        self._close_websocket()
        self._wait_for_thread_completion()
        self._stop_heartbeat()

    def _close_websocket(self) -> None:
        """Close WebSocket connection and null reference"""
        if self.ws:
            try:
                self.ws.close()
            except Exception as e:
                self.logger.error(f"Error closing WebSocket: {e}")
            finally:
                self.ws = None

    # M3 fix: Null ws_thread after join to match _close_websocket pattern
    def _wait_for_thread_completion(self) -> None:
        """Wait for WebSocket thread to complete"""
        # Guard against self-join, mirroring _stop_heartbeat. Now that the
        # runner holds this client weakly, stop() can be reached from __del__
        # while GC runs on the ws thread itself; joining there would deadlock
        # until the timeout on every teardown.
        if self.ws_thread is threading.current_thread():
            self.ws_thread = None
            return
        if self.ws_thread and self.ws_thread.is_alive():
            self.ws_thread.join(timeout=self.THREAD_JOIN_TIMEOUT)
            if self.ws_thread.is_alive():
                self.logger.warning("WebSocket thread did not terminate within timeout")
                return
        self.ws_thread = None

    # WebSocket Event Handlers

    def _on_open(self, ws) -> None:
        """Handle WebSocket connection open event — wait for auth before marking connected"""
        self._update_last_message_time()
        self._reset_data_liveness()

        self.logger.info("WebSocket connection opened, sending authentication")

        # SW-1 fix: Don't start heartbeat here — connected is still False so
        # the heartbeat worker loop exits immediately. Start it in
        # _handle_auth_response after connected=True instead.
        self._send_authentication()

    # SW-4 fix: Snapshot self.ws to prevent race with _close_websocket nulling it
    def _send_authentication(self) -> bool:
        """
        Send authentication message to server

        Returns:
            bool: True if authentication sent successfully, False otherwise
        """
        ws = self.ws
        if not ws:
            self.logger.error("Cannot send authentication: WebSocket not available")
            return False

        auth_msg = {
            "t": self.MSG_TYPE_CONNECT,
            "uid": self.user_id,
            "actid": self.actid,
            "source": "API",
            "accesstoken": self.susertoken,
        }

        try:
            ws.send(json.dumps(auth_msg))
            self.logger.info("Authentication message sent")
            return True
        except Exception as e:
            self.logger.error(f"Failed to send authentication: {e}")
            return False

    def _on_message(self, ws, message: str) -> None:
        """Handle incoming WebSocket messages"""
        self._update_last_message_time()

        if self._handle_internal_message(message):
            return

        # Everything that is not an auth ack or a heartbeat ack is a market
        # data frame (tk/tf/dk/df), so this is the point where the feed - as
        # opposed to the socket - proves it is alive. Issue #2075.
        self._update_last_data_time()

        self._call_external_callback(self.on_message, ws, message)

    def _handle_internal_message(self, message: str) -> bool:
        """
        Handle internal messages (auth, heartbeat)

        Args:
            message: Incoming message string

        Returns:
            bool: True if message was handled internally, False otherwise
        """
        try:
            data = json.loads(message)
            msg_type = data.get("t")

            if msg_type == self.MSG_TYPE_AUTH_ACK:
                return self._handle_auth_response(data)
            elif msg_type in (self.MSG_TYPE_HEARTBEAT_ACK, self.MSG_TYPE_HEARTBEAT):
                self.logger.debug("Received heartbeat response")
                return True

        except (json.JSONDecodeError, KeyError):
            # Not a JSON message or doesn't have expected structure
            pass

        return False

    def _handle_auth_response(self, data: dict[str, Any]) -> bool:
        """
        Handle authentication response — set connected only after auth succeeds

        Args:
            data: Authentication response data

        Returns:
            bool: True (message handled)
        """
        if data.get("s") == self.AUTH_SUCCESS:
            self.connected = True
            self.logger.info("Authentication successful")
            # SW-1 fix: Start heartbeat AFTER connected=True so the worker loop runs
            self._start_heartbeat()
            # SA-R6-11 fix: Pass actual ws reference via snapshot to avoid race with _close_websocket
            ws = self.ws
            self._call_external_callback(self.on_open, ws)
        else:
            self.logger.error(f"Authentication failed: {data}")
            # SW-5 fix: Defensively set connected=False in case future changes
            # set it before auth completes
            self.connected = False
            self.running = False
            # Phase 4a: flag this as an auth failure so the adapter can
            # short-circuit its reconnect loop instead of hammering a dead
            # token (e.g., 3am IST daily token expiry, weekend gap).
            self.auth_failed = True
            self.auth_failure_reason = str(data)
            self._close_websocket()

        return True

    def _on_error(self, ws, error) -> None:
        """Handle WebSocket connection errors"""
        self.logger.error(f"WebSocket error: {error}")
        self._call_external_callback(self.on_error, ws, error)

    def _on_close(self, ws, close_status_code: int | None, close_msg: str | None) -> None:
        """Handle WebSocket connection close event"""
        self.connected = False
        self.logger.info(f"WebSocket closed: {close_status_code} - {close_msg}")

        self._stop_heartbeat()
        self._call_external_callback(self.on_close, ws, close_status_code, close_msg)

    def _call_external_callback(self, callback: Callable | None, *args) -> None:
        """
        Safely call external callback with error handling

        Args:
            callback: Callback function to call
            *args: Arguments to pass to callback
        """
        if not callback:
            return
        # Callbacks are _WeakCallback wrappers; tolerate a raw callable in case
        # a caller reassigns one directly.
        fn = callback.resolve() if isinstance(callback, _WeakCallback) else callback
        if fn is None:
            # Owner was garbage collected — it can no longer want these events.
            self.logger.debug("Skipping callback: owner has been collected")
            return
        try:
            fn(*args)
        except Exception as e:
            self.logger.error(f"Error in external callback: {e}")

    # Heartbeat Management
    def _update_last_data_time(self) -> None:
        """Record a market-data frame and arm the data-silence watchdog.

        Arming asks that data arrived *spread over time*, not that a lot of it
        arrived. Noren answers every subscribe with a snapshot frame, so a
        session opened overnight receives one frame per subscribed scrip
        within a second of connecting - fifty symbols is fifty frames. Any
        rule counting frames would arm on that burst and then recycle the
        socket every DATA_SILENCE_TIMEOUT until the market opened.

        Bucketing is what separates the two. A burst lands in one bucket (two
        if it straddles a boundary), while a live feed keeps producing frames
        bucket after bucket. Requiring DATA_ARM_BUCKETS distinct buckets means
        at least a couple of DATA_ARM_BUCKET-second spans of real flow before
        the watchdog can fire, and DATA_ARM_WINDOW stops stray after-hours
        ticks hours apart from accumulating into a false arm.

        Arming lasts only for this connection, so a market that closes while
        the watchdog is armed costs one recycle and the replacement then sits
        quiet.
        """
        now = time.time()
        newly_armed = False

        with self._heartbeat_lock:
            self._last_data_message_time = now

            if not self._data_watchdog_armed:
                bucket_start = now - (now % self.DATA_ARM_BUCKET)
                if not self._data_bucket_starts or self._data_bucket_starts[-1] != bucket_start:
                    self._data_bucket_starts.append(bucket_start)

                if (
                    len(self._data_bucket_starts) == self._data_bucket_starts.maxlen
                    and now - self._data_bucket_starts[0] <= self.DATA_ARM_WINDOW
                ):
                    self._data_watchdog_armed = True
                    newly_armed = True

        if newly_armed:
            self.logger.info("Market data is flowing; watching for tick silence from here on")

    def _reset_data_liveness(self) -> None:
        """Clear the per-connection market-data liveness state."""
        with self._heartbeat_lock:
            self._last_data_message_time = None
            self._data_watchdog_armed = False
            self._data_bucket_starts.clear()

    def _update_last_message_time(self) -> None:
        """Update the timestamp of the last received message"""
        with self._heartbeat_lock:
            self._last_message_time = time.time()

    # SW-3 fix: Read _last_message_time under lock
    def _get_last_message_time(self) -> float | None:
        """Get the timestamp of the last received message (thread-safe)"""
        with self._heartbeat_lock:
            return self._last_message_time

    def _start_heartbeat(self) -> None:
        """Start heartbeat monitoring thread (serialized under lock to prevent duplicates)"""
        with self._heartbeat_lock:
            if self._heartbeat_thread and self._heartbeat_thread.is_alive():
                # If the old heartbeat's loop conditions are no longer met,
                # clear stale reference so we start a fresh thread
                if not (self.running and self.connected):
                    self._heartbeat_thread = None
                else:
                    return

            self._heartbeat_thread = threading.Thread(
                target=_make_heartbeat_runner(self), daemon=True
            )
            self._heartbeat_thread.start()
            self.logger.debug("Heartbeat thread started")

    # SW-2 fix: Guard against self-join when heartbeat thread calls _stop_heartbeat
    # via _check_connection_health → _close_websocket → _on_close → _stop_heartbeat
    def _stop_heartbeat(self) -> None:
        """Stop heartbeat monitoring thread"""
        with self._heartbeat_lock:
            thread = self._heartbeat_thread
        if thread and thread.is_alive() and thread is not threading.current_thread():
            self.logger.debug("Waiting for heartbeat thread to stop")
            thread.join(timeout=self.THREAD_JOIN_TIMEOUT)
            if thread.is_alive():
                self.logger.warning("Heartbeat thread did not terminate within timeout")
        with self._heartbeat_lock:
            # SW-R6-2 fix: Only null if still pointing to the thread we joined,
            # to avoid nulling a new thread started by a concurrent _start_heartbeat
            if self._heartbeat_thread is thread:
                self._heartbeat_thread = None

    def _heartbeat_beat(self) -> bool:
        """One beat of the heartbeat loop, run after the interval has elapsed.

        Split out of the old _heartbeat_worker so the waiting happens in
        _make_heartbeat_runner without a strong reference to this client — the
        loop used to pin it for the life of the connection, which kept an
        abandoned client's socket open indefinitely.

        Returns:
            bool: True to keep looping, False to stop the heartbeat thread.
        """
        try:
            if not (self.running and self.connected):
                return False

            if not self._send_heartbeat():
                return False

            if not self._check_connection_health():
                return False
        except Exception as e:
            self.logger.error(f"Heartbeat worker error: {e}")
            return False
        return True

    # L1 fix: Snapshot self.ws to prevent race with _close_websocket nulling it
    def _send_heartbeat(self) -> bool:
        """
        Send heartbeat message to server

        Returns:
            bool: True if heartbeat sent successfully, False otherwise
        """
        ws = self.ws
        if not ws:
            return False

        try:
            heartbeat_msg = {"t": self.MSG_TYPE_HEARTBEAT}
            ws.send(json.dumps(heartbeat_msg))
            self.logger.debug("Sent heartbeat")
            return True
        except Exception as e:
            self.logger.error(f"Heartbeat send error: {e}")
            return False

    # M3 fix: Set flag under lock, close websocket OUTSIDE lock to avoid blocking
    def _check_connection_health(self) -> bool:
        """Recycle the socket when the session has stopped being useful.

        Two independent timeouts, because a Noren session fails in two ways:

        * HEARTBEAT_TIMEOUT catches a socket that has gone quiet altogether.
        * DATA_SILENCE_TIMEOUT catches one that still answers heartbeats while
          delivering no market data. That case used to be invisible here - the
          heartbeat ack itself refreshed _last_message_time - so the feed could
          stay dead for the rest of the session with the app still reporting a
          healthy connection, and nothing downstream that runs on ticks (stop
          losses, sandbox order triggers, Flow conditions) would fire. Checked
          only once the watchdog is armed; see _update_last_data_time.
          Issue #2075.

        Returns:
            bool: True if connection is healthy, False if it was recycled
        """
        # M5 fix: Don't write self.running under _heartbeat_lock — it's not the
        # lock that protects running. Set it alongside should_close outside the lock.
        now = time.time()
        reason = None

        with self._heartbeat_lock:
            if self._last_message_time and now - self._last_message_time > self.HEARTBEAT_TIMEOUT:
                reason = "no messages received"
            elif (
                self._data_watchdog_armed
                and self._last_data_message_time
                and now - self._last_data_message_time > self.DATA_SILENCE_TIMEOUT
            ):
                silent_for = now - self._last_data_message_time
                reason = (
                    f"no market data for {silent_for:.0f}s while the session kept "
                    "answering heartbeats"
                )

        # SW-R6-3 fix: Merged redundant should_close checks
        if reason is not None:
            self.logger.error(f"Connection timeout - {reason}")
            self.running = False
            self._close_websocket()
            return False

        return True

    # Subscription Management
    def subscribe_touchline(self, scrip_list: str) -> bool:
        """
        Subscribe to touchline data for complete quote information

        Args:
            scrip_list: Comma or hash-separated list of scrips

        Returns:
            bool: True if subscription sent successfully, False otherwise
        """
        return self._send_subscription_message(
            self.MSG_TYPE_TOUCHLINE_SUB, scrip_list, "touchline subscription"
        )

    def unsubscribe_touchline(self, scrip_list: str) -> bool:
        """
        Unsubscribe from touchline data

        Args:
            scrip_list: Comma or hash-separated list of scrips

        Returns:
            bool: True if unsubscription sent successfully, False otherwise
        """
        return self._send_subscription_message(
            self.MSG_TYPE_TOUCHLINE_UNSUB, scrip_list, "touchline unsubscription"
        )

    def subscribe_depth(self, scrip_list: str) -> bool:
        """
        Subscribe to market depth data

        Args:
            scrip_list: Comma or hash-separated list of scrips

        Returns:
            bool: True if subscription sent successfully, False otherwise
        """
        return self._send_subscription_message(
            self.MSG_TYPE_DEPTH_SUB, scrip_list, "depth subscription"
        )

    def unsubscribe_depth(self, scrip_list: str) -> bool:
        """
        Unsubscribe from market depth data

        Args:
            scrip_list: Comma or hash-separated list of scrips

        Returns:
            bool: True if unsubscription sent successfully, False otherwise
        """
        return self._send_subscription_message(
            self.MSG_TYPE_DEPTH_UNSUB, scrip_list, "depth unsubscription"
        )

    # Batched subscription API — accepts a list of scrips, queues them, and
    # drains the queue from a single worker thread that chunks large lists
    # into MAX_SCRIPS_PER_BATCH-sized '#'-separated messages with a small
    # SUBSCRIPTION_DELAY between sends.
    def subscribe_touchline_scrips(self, scrips: list[str]) -> None:
        """Queue touchline subscriptions for batched sending"""
        self._enqueue_subscriptions(self.MSG_TYPE_TOUCHLINE_SUB, scrips)

    def unsubscribe_touchline_scrips(self, scrips: list[str]) -> None:
        """Queue touchline unsubscriptions for batched sending"""
        self._enqueue_subscriptions(self.MSG_TYPE_TOUCHLINE_UNSUB, scrips)

    def subscribe_depth_scrips(self, scrips: list[str]) -> None:
        """Queue depth subscriptions for batched sending"""
        self._enqueue_subscriptions(self.MSG_TYPE_DEPTH_SUB, scrips)

    def unsubscribe_depth_scrips(self, scrips: list[str]) -> None:
        """Queue depth unsubscriptions for batched sending"""
        self._enqueue_subscriptions(self.MSG_TYPE_DEPTH_UNSUB, scrips)

    def _enqueue_subscriptions(self, msg_type: str, scrips: list[str]) -> None:
        """Append (msg_type, scrip) entries to the pending queue and ensure
        the worker thread is running."""
        if not scrips:
            return

        with self._subscription_lock:
            for scrip in scrips:
                if scrip:
                    self._pending_subscriptions.append((msg_type, scrip))

            if self._subscription_thread and self._subscription_thread.is_alive():
                return

            self._subscription_thread = threading.Thread(
                target=self._process_pending_subscriptions,
                daemon=True,
                name="ShoonyaWSSubWorker",
            )
            self._subscription_thread.start()

    def _process_pending_subscriptions(self) -> None:
        """Drain the pending queue, grouping consecutive same-type entries
        into batches of up to MAX_SCRIPS_PER_BATCH scrips, '#'-joined into
        a single WS message. Sleeps SUBSCRIPTION_DELAY between batches."""
        consecutive_failures = 0

        while self.running:
            # Wait until we have an authenticated, connected WS session
            if not self.connected:
                consecutive_failures += 1
                if consecutive_failures > 6:
                    self.logger.error(
                        "Subscription worker giving up — no connection after retries; "
                        "dropping pending subscription batch"
                    )
                    with self._subscription_lock:
                        self._pending_subscriptions.clear()
                    return
                # Phase 8: interruptible wait
                if self._shutdown_event.wait(
                    min(self.SUBSCRIPTION_RETRY_DELAY * consecutive_failures, 10)
                ):
                    return
                continue

            consecutive_failures = 0

            batch_msg_type: str | None = None
            batch_scrips: list[str] = []

            with self._subscription_lock:
                if not self._pending_subscriptions:
                    self._subscription_thread = None
                    return

                while (
                    self._pending_subscriptions
                    and len(batch_scrips) < self.MAX_SCRIPS_PER_BATCH
                ):
                    msg_type, scrip = self._pending_subscriptions[0]
                    if batch_msg_type is None:
                        batch_msg_type = msg_type
                    elif msg_type != batch_msg_type:
                        break
                    self._pending_subscriptions.popleft()
                    batch_scrips.append(scrip)

            if not batch_scrips or batch_msg_type is None:
                continue

            scrip_list = "#".join(batch_scrips)
            operation_name = self._operation_name_for_msg_type(batch_msg_type)
            success = self._send_subscription_message(
                batch_msg_type, scrip_list, operation_name
            )

            if success:
                self.logger.info(
                    f"Sent batch {operation_name} for {len(batch_scrips)} scrips"
                )
                # Pace consecutive batches so we don't flood the server
                with self._subscription_lock:
                    has_more = bool(self._pending_subscriptions)
                # Phase 8: interruptible pacing
                if has_more and self._shutdown_event.wait(self.SUBSCRIPTION_DELAY):
                    return
            else:
                # Re-queue at the front and back off; preserve ordering for the
                # rest of the queue so different msg types stay grouped.
                # Skip re-queue if shutting down — clear_pending_subscriptions()
                # may have already drained, and re-adding here leaks stale
                # entries into a later reconnect/reuse of this WS client.
                with self._subscription_lock:
                    if self.running and not self._shutdown_event.is_set():
                        for scrip in reversed(batch_scrips):
                            self._pending_subscriptions.appendleft((batch_msg_type, scrip))
                self.logger.warning(
                    f"{operation_name} batch failed; retrying after backoff"
                )
                if self._shutdown_event.wait(self.SUBSCRIPTION_RETRY_DELAY):
                    return

    def _operation_name_for_msg_type(self, msg_type: str) -> str:
        """Human-readable label for log messages."""
        return {
            self.MSG_TYPE_TOUCHLINE_SUB: "touchline subscription",
            self.MSG_TYPE_TOUCHLINE_UNSUB: "touchline unsubscription",
            self.MSG_TYPE_DEPTH_SUB: "depth subscription",
            self.MSG_TYPE_DEPTH_UNSUB: "depth unsubscription",
        }.get(msg_type, f"message {msg_type}")

    def clear_pending_subscriptions(self) -> int:
        """Clear any queued subscription batches. Returns the number cleared."""
        with self._subscription_lock:
            count = len(self._pending_subscriptions)
            self._pending_subscriptions.clear()
        return count

    def _send_subscription_message(
        self, msg_type: str, scrip_list: str, operation_name: str
    ) -> bool:
        """
        Send subscription/unsubscription message

        Args:
            msg_type: Message type for the operation
            scrip_list: List of scrips to subscribe/unsubscribe
            operation_name: Human-readable operation name for logging

        Returns:
            bool: True if message sent successfully, False otherwise
        """
        message_dict = {"t": msg_type, "k": scrip_list}
        return self._send_message(message_dict, operation_name)

    # L2 fix: Snapshot self.ws to prevent race with _close_websocket nulling it
    def _send_message(self, message_dict: dict[str, Any], operation_name: str) -> bool:
        """
        Send message with comprehensive error handling and validation

        Args:
            message_dict: Message data to send
            operation_name: Human-readable operation name for logging

        Returns:
            bool: True if message sent successfully, False otherwise
        """
        ws = self.ws
        if not self._validate_connection_state(ws, operation_name):
            return False

        try:
            message_json = json.dumps(message_dict)
            ws.send(message_json)
            self.logger.debug(f"Sent {operation_name}: {message_dict}")
            return True
        except Exception as e:
            self.logger.error(f"Failed to send {operation_name}: {e}")
            return False

    def _validate_connection_state(self, ws, operation_name: str) -> bool:
        """
        Validate that connection is ready for sending messages

        Args:
            ws: WebSocket reference snapshot
            operation_name: Operation name for logging

        Returns:
            bool: True if connection is ready, False otherwise
        """
        if not ws:
            self.logger.warning(f"Cannot send {operation_name}: WebSocket not initialized")
            return False

        if not self.connected:
            self.logger.warning(f"Cannot send {operation_name}: not connected")
            return False

        return True

    # Utility Methods
    def is_connected(self) -> bool:
        """
        Check if WebSocket is currently connected

        Returns:
            bool: True if connected, False otherwise
        """
        return self.connected and self.running

    # L5 fix: Snapshot thread references to prevent race with null assignments
    def get_connection_info(self) -> dict[str, Any]:
        """
        Get connection information for debugging

        Returns:
            Dict: Connection state information
        """
        heartbeat_thread = self._heartbeat_thread
        ws_thread = self.ws_thread
        return {
            "connected": self.connected,
            "running": self.running,
            "user_id": self.user_id,
            "actid": self.actid,
            "ws_url": self.WS_URL,
            "last_message_time": self._get_last_message_time(),
            "heartbeat_thread_alive": heartbeat_thread.is_alive()
            if heartbeat_thread
            else False,
            "ws_thread_alive": ws_thread.is_alive() if ws_thread else False,
        }
