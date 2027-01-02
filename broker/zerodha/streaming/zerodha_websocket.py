from utils.logging import get_logger

logger = get_logger(__name__)

"""
Enhanced Zerodha WebSocket client with improved stability for handling 1800+ symbols.

Uses sync websocket-client (same as Flattrade/Angel/Dhan) to avoid asyncio event loop
conflicts with eventlet in gunicorn+eventlet deployments.

Implements:
- Better connection management with keepalive handling
- Batch subscription to reduce message overhead
- Automatic reconnection with state recovery
- Connection health monitoring
- Optimized for high-volume symbol subscriptions
"""
import json
import struct
import threading
import time
from collections import deque
from collections.abc import Callable
from datetime import datetime
from typing import Any

import websocket

from database.auth_db import get_auth_token

# Chosen by whether eventlet patched this process (utils.runtime), never by
# whether it was imported: under the gthread worker eventlet can be imported
# without patching anything, and asking its patcher for an original there
# builds a second copy of the threading module.
from utils import runtime as _runtime
from utils.tls import verified_sslopt

_real_threading = _runtime.original("threading")


class ZerodhaWebSocket:
    """
    Enhanced WebSocket client for Zerodha's market data streaming API.
    Optimized for handling large numbers of symbol subscriptions (1800+).

    Uses sync websocket-client instead of async websockets to avoid
    asyncio event loop conflicts with eventlet in gunicorn+eventlet.
    """

    # Subscription modes
    MODE_LTP = "ltp"
    MODE_QUOTE = "quote"
    MODE_FULL = "full"

    # Connection settings
    KEEPALIVE_INTERVAL = 30
    PING_INTERVAL = 30
    PING_TIMEOUT = 10

    # Subscription batching (Zerodha supports up to 3000 instruments per connection)
    MAX_TOKENS_PER_SUBSCRIBE = 200
    # Delay between successive batches inside _process_pending_subscriptions.
    # Was 2.0s — empirically Kite Connect tolerates much faster pacing, and
    # the 2s floor was the dominant component of "first tick takes ~4s on
    # subscribe" complaints. 0.5s keeps headroom for very large bursts but
    # is invisible to single-symbol UI clicks (those skip the delay entirely
    # via the `if self.pending_subscriptions` guard around the wait).
    SUBSCRIPTION_DELAY = 0.5
    MAX_INSTRUMENTS_PER_CONNECTION = 3000

    # Reconnection settings
    RECONNECT_MAX_DELAY = 60
    RECONNECT_MAX_TRIES = 50

    # Health check
    DATA_TIMEOUT = 90

    def __init__(
        self,
        api_key: str,
        access_token: str,
        on_ticks: Callable[[list[dict]], None] = None,
        user_id: str | None = None,
    ):
        """Initialize the Zerodha WebSocket client"""
        self.api_key = api_key
        self.access_token = access_token
        self.on_ticks = on_ticks
        # user_id is used on reconnect to re-read a fresh access token from the
        # database. Indian broker tokens roll over daily at ~3 AM IST, so a
        # reconnect after rollover must NOT reuse the construction-time token.
        self.user_id = user_id
        self.ws: websocket.WebSocketApp | None = None
        self.connected = False
        self.running = False
        self._ws_thread: threading.Thread | None = None
        self.logger = get_logger(__name__)
        self.lock = _real_threading.Lock()

        # Subscription management
        self.subscribed_tokens: set[int] = set()
        self.mode_map: dict[int, str] = {}
        self.pending_subscriptions: deque = deque()
        self._subscription_thread: threading.Thread | None = None

        # Exchange mapping for tokens
        self.token_exchange_map: dict[int, str] = {}

        # Connection management
        self.reconnect_attempts = 0
        self.max_reconnect_attempts = self.RECONNECT_MAX_TRIES
        self.reconnect_delay = 2
        self.max_reconnect_delay = self.RECONNECT_MAX_DELAY

        # Health monitoring
        self.last_message_time: float | None = None
        self.last_heartbeat_time: float | None = None
        self._health_check_thread: threading.Thread | None = None

        # Event tracking
        self.event_log: deque = deque(maxlen=100)

        # Callback handlers
        self.on_connect: Callable | None = None
        self.on_disconnect: Callable | None = None
        self.on_error: Callable | None = None

        # WebSocket URL
        self.ws_url = f"wss://ws.kite.trade?api_key={self.api_key}&access_token={self.access_token}"

        # Statistics
        self.message_count = 0
        self.tick_count = 0
        self.error_count = 0

        # Connection state
        self._connection_ready = _real_threading.Event()
        self._stop_event = _real_threading.Event()

        # Auth/token failure handling. When a 403 is detected (expired token,
        # invalid api_key, 3am IST roll-over, etc.) we do NOT die on the first
        # failure (that left the feed dead until a process restart — #1419).
        # Instead the reconnect loop re-reads a FRESH token from the DB
        # (bypassing the auth cache, which can be stale in a separate WS-proxy
        # process under Docker) and retries a bounded number of times. We still
        # give up if a genuinely fresh token keeps failing, so we never hammer a
        # known-bad token for ~30-50 minutes against a possibly rate-limited IP.
        self._fatal_error: bool = False
        self._fatal_error_message: str = ""
        self._auth_refresh_retries: int = 0
        self._max_auth_refresh_retries: int = 3

        self.logger.info("Enhanced Zerodha WebSocket client initialized (sync)")

    def set_token_exchange_mapping(self, token_exchange_map: dict[int, str]):
        """Set the token to exchange mapping."""
        with self.lock:
            self.token_exchange_map.update(token_exchange_map)
        self.logger.debug(f"Updated token exchange mapping for {len(token_exchange_map)} tokens")

    def start(self) -> bool:
        """Start the WebSocket client in a separate thread"""
        if self.running:
            self.logger.debug("WebSocket client already running")
            return True

        try:
            self.running = True
            self._stop_event.clear()
            self._connection_ready.clear()

            # Reset fatal-error state so a re-start() (e.g. after token refresh)
            # is not blocked by a previous auth failure.
            self._fatal_error = False
            self._fatal_error_message = ""
            self._auth_refresh_retries = 0

            self._ws_thread = _real_threading.Thread(
                target=self._run_websocket, daemon=True, name="ZerodhaWS"
            )
            self._ws_thread.start()

            self.logger.info("Zerodha WebSocket client started")
            return True

        except Exception as e:
            self.logger.error(f"Error starting WebSocket client: {e}")
            self.running = False
            return False

    def _refresh_access_token(self) -> bool:
        """Re-read a fresh access token from the database and rebuild ws_url.

        Indian broker tokens roll over daily at ~3 AM IST. On reconnect we must
        re-read the current token from the database (bypassing the auth cache,
        which can hold a stale token after rollover) and rebuild the URL that
        bakes the token in. If no fresh token is available, keep the existing
        one rather than crashing.

        Returns:
            True if the access token changed (worth retrying the connection),
            False otherwise (no user_id, no/empty token, or the DB still holds
            the same token — retrying would just fail again).
        """
        if not self.user_id:
            return False
        try:
            auth_token = get_auth_token(self.user_id, bypass_cache=True)
            if not auth_token:
                self.logger.warning(
                    "No fresh auth token found on reconnect — keeping existing token"
                )
                return False
            # Same parsing as the adapter's initialize(): auth token format is
            # api_key:access_token; use the access_token part when present.
            if ":" in auth_token:
                parts = auth_token.split(":")
                access_token = parts[1] if len(parts) >= 2 else auth_token
            else:
                access_token = auth_token
            if not access_token:
                self.logger.warning(
                    "Parsed empty access token on reconnect — keeping existing token"
                )
                return False
            with self.lock:
                changed = access_token != self.access_token
                self.access_token = access_token
                self.ws_url = (
                    f"wss://ws.kite.trade?api_key={self.api_key}"
                    f"&access_token={self.access_token}"
                )
            self.logger.info("Refreshed Zerodha access token from database for reconnect")
            return changed
        except Exception as e:
            self.logger.error(f"Error refreshing access token on reconnect: {e}")
            return False

    def _run_websocket(self):
        """Run the WebSocket connection with reconnection logic"""
        while self.running and not self._stop_event.is_set():
            try:
                self.ws = websocket.WebSocketApp(
                    self.ws_url,
                    on_open=self._on_ws_open,
                    on_message=self._on_ws_message,
                    on_error=self._on_ws_error,
                    on_close=self._on_ws_close,
                )

                self.ws.run_forever(
                    sslopt=verified_sslopt(),
                    ping_interval=self.PING_INTERVAL,
                    ping_timeout=self.PING_TIMEOUT,
                )

            except Exception as e:
                self.logger.error(f"WebSocket run_forever error: {e}")

            self.connected = False

            if not self.running or self._stop_event.is_set():
                break

            # Auth/token failure: instead of dying on the first 403 (which left
            # the feed dead until a process restart — #1419), re-read a FRESH
            # token from the DB (bypassing the auth cache, which can be stale in
            # a separate WS-proxy process under Docker) and retry a bounded
            # number of times. Give up only if a genuinely fresh token still
            # fails, or if the DB token has not changed (nothing to gain by
            # retrying the same dead token) — so we never hammer a known-bad
            # token across ~30-50 minutes of backoff.
            if self._fatal_error:
                if self._auth_refresh_retries >= self._max_auth_refresh_retries:
                    self.logger.error(
                        f"Stopping WebSocket — auth/token failure persisted after "
                        f"{self._max_auth_refresh_retries} token refreshes. "
                        f"Detail: {self._fatal_error_message}"
                    )
                    self.running = False
                    break
                self._auth_refresh_retries += 1
                if not self._refresh_access_token():
                    self.logger.error(
                        "Stopping WebSocket — auth/token failure and DB token "
                        f"unchanged; needs re-login. Detail: {self._fatal_error_message}"
                    )
                    self.running = False
                    break
                self.logger.info(
                    f"Auth/token failure — refreshed token from DB, retrying "
                    f"(attempt {self._auth_refresh_retries}/{self._max_auth_refresh_retries})"
                )
                self._fatal_error = False
                self._fatal_error_message = ""
                if self._stop_event.wait(self.reconnect_delay):
                    break
                continue

            self.reconnect_attempts += 1
            if self.reconnect_attempts >= self.max_reconnect_attempts:
                self.logger.error("Max reconnect attempts reached")
                break

            delay = min(self.reconnect_delay * (1.5 ** self.reconnect_attempts), self.max_reconnect_delay)
            self.logger.info(f"Reconnecting in {delay:.0f}s (attempt {self.reconnect_attempts})...")
            # Interruptible sleep: stop() sets _stop_event so graceful
            # shutdown does not have to wait out the full backoff.
            if self._stop_event.wait(delay):
                break

            # Re-read a fresh access token from the database before the loop
            # rebuilds the WebSocketApp with self.ws_url. Without this, a
            # reconnect after the ~3 AM IST daily token rollover would reuse the
            # dead construction-time token and the feed would stay dead until a
            # process restart.
            self._refresh_access_token()

        self.logger.info("WebSocket thread exited")

    def stop(self):
        """Stop the WebSocket client"""
        try:
            self.logger.debug("Stopping WebSocket client...")
            self.running = False
            self._stop_event.set()

            if self.ws:
                try:
                    self.ws.close()
                except Exception as e:
                    self.logger.debug(f"Error closing WebSocket: {e}")

            # Don't join threads - daemon threads stop on their own
            # join() causes eventlet.timeout.Timeout in gunicorn+eventlet
            self._ws_thread = None
            self._health_check_thread = None
            self._subscription_thread = None

            self.connected = False
            self.logger.debug("WebSocket client stopped")

        except Exception as e:
            self.logger.error(f"Error stopping WebSocket client: {e}")

    def subscribe_tokens(self, tokens: list[int], mode: str = MODE_QUOTE):
        """Subscribe to tokens with batching support"""
        if not self.running:
            self.logger.error("WebSocket client not running. Call start() first.")
            return

        if not tokens:
            return

        try:
            tokens = [int(token) for token in tokens]
        except (ValueError, TypeError) as e:
            self.logger.error(f"Invalid token format: {e}")
            return

        total_after = len(self.subscribed_tokens) + len(tokens)
        if total_after > self.MAX_INSTRUMENTS_PER_CONNECTION:
            self.logger.error(
                f"Cannot subscribe to {len(tokens)} tokens. Would exceed limit of {self.MAX_INSTRUMENTS_PER_CONNECTION}."
            )
            return

        with self.lock:
            for token in tokens:
                self.pending_subscriptions.append((token, mode))

        # Process subscriptions in a separate thread
        if not self._subscription_thread or not self._subscription_thread.is_alive():
            self._subscription_thread = _real_threading.Thread(
                target=self._process_pending_subscriptions, daemon=True
            )
            self._subscription_thread.start()

    def _process_pending_subscriptions(self):
        """Process pending subscriptions in batches"""
        consecutive_failures = 0

        while self.pending_subscriptions and self.running:
            if not self.connected:
                consecutive_failures += 1
                if consecutive_failures > 3:
                    self.logger.error("Multiple connection failures, clearing pending subscriptions")
                    with self.lock:
                        self.pending_subscriptions.clear()
                    break
                # Interruptible: stop() unblocks immediately.
                if self._stop_event.wait(min(2 * consecutive_failures, 10)):
                    break
                continue

            consecutive_failures = 0

            # Get a batch of tokens with the same mode
            batch_tokens = []
            batch_mode = None

            with self.lock:
                while self.pending_subscriptions and len(batch_tokens) < self.MAX_TOKENS_PER_SUBSCRIBE:
                    token, mode = self.pending_subscriptions[0]
                    if batch_mode is None:
                        batch_mode = mode
                    elif batch_mode != mode:
                        break
                    self.pending_subscriptions.popleft()
                    batch_tokens.append(token)

            if batch_tokens:
                success = self._subscribe_batch(batch_tokens, batch_mode)
                if not success:
                    with self.lock:
                        for token in batch_tokens:
                            self.pending_subscriptions.append((token, batch_mode))
                    # Interruptible: stop() unblocks immediately.
                    if self._stop_event.wait(5):
                        break
                else:
                    # Only throttle between batches when more work is queued,
                    # so a single-symbol subscribe (the common UI case) is
                    # not penalized with a wait it doesn't need.
                    if self.pending_subscriptions:
                        if self._stop_event.wait(self.SUBSCRIPTION_DELAY):
                            break

    def _subscribe_batch(self, tokens: list[int], mode: str) -> bool:
        """Subscribe to a batch of tokens"""
        try:
            if not self.connected or not self.ws:
                return False

            # Subscribe.  Kite Connect tolerates `subscribe` and `mode`
            # back-to-back over the same socket (TCP ordering preserved) —
            # the 1s pacing that used to live between these messages was
            # defensive over-engineering and was the dominant component of
            # the ~4s "first tick" delay for fresh subscribes.
            sub_msg = json.dumps({"a": "subscribe", "v": tokens})
            self.ws.send(sub_msg)
            self.logger.debug(f"Subscribed to batch of {len(tokens)} tokens")

            # Set mode
            mode_msg = json.dumps({"a": "mode", "v": [mode, tokens]})
            self.ws.send(mode_msg)

            with self.lock:
                for token in tokens:
                    self.mode_map[token] = mode
                    self.subscribed_tokens.add(token)

            self.logger.debug(f"Set mode {mode} for {len(tokens)} tokens")
            # Tiny jitter so the broker has a moment to process before the
            # outer loop pulls another batch. Empirically not strictly
            # required, but cheap insurance.
            time.sleep(0.05)
            return True

        except Exception as e:
            self.logger.error(f"Batch subscription failed: {e}")
            return False

    def unsubscribe(self, tokens: list[int]) -> bool:
        """Unsubscribe from tokens"""
        try:
            if not self.connected or not self.ws:
                return False

            unsub_msg = json.dumps({"a": "unsubscribe", "v": tokens})
            self.ws.send(unsub_msg)

            with self.lock:
                for token in tokens:
                    self.subscribed_tokens.discard(token)
                    self.mode_map.pop(token, None)
                    self.token_exchange_map.pop(token, None)

            self.logger.debug(f"Unsubscribed from {len(tokens)} tokens")
            return True

        except Exception as e:
            self.logger.error(f"Error unsubscribing: {e}")
            return False

    def wait_for_connection(self, timeout: float = 15.0) -> bool:
        """Wait for WebSocket connection to be established.

        Polls in short slices instead of a single blocking wait on
        `_connection_ready`, so we can bail out EARLY the moment `self.running`
        flips to False. On an immediate broker-side rejection (e.g. a 403 for
        an account without WS/streaming entitlement), `_run_websocket`'s
        fatal-error handling detects it within ~100-200ms and, if the DB token
        is unchanged (nothing to gain by retrying), sets `self.running = False`
        right away -- but a single `_connection_ready.wait(timeout)` would
        still block for the FULL timeout with nothing left to wait for. The
        caller (zerodha_adapter.connect()) already branches on `self.running`
        to build its final status/message, so this changes nothing about the
        eventual result -- only how quickly it arrives.
        """
        deadline = time.time() + timeout
        poll_interval = 0.1
        while True:
            remaining = deadline - time.time()
            if remaining <= 0:
                return False
            if self._connection_ready.wait(timeout=min(poll_interval, remaining)):
                return True
            if not self.running:
                return False

    def is_connected(self) -> bool:
        """Check if WebSocket is connected"""
        return self.connected and self.running

    # WebSocket callbacks
    def _on_ws_open(self, ws):
        """Called when WebSocket connection is opened"""
        self.connected = True
        self.reconnect_attempts = 0
        self._auth_refresh_retries = 0
        self.reconnect_delay = 2
        self.last_message_time = time.time()
        self._connection_ready.set()

        self.logger.info("Zerodha WebSocket connected")

        # Start health check
        self._start_health_check()

        # Trigger callback
        if self.on_connect:
            try:
                self.on_connect()
            except Exception as e:
                self.logger.error(f"Error in on_connect callback: {e}")

        # Re-subscribe to previously subscribed tokens
        self._resubscribe_all()

    def _on_ws_message(self, ws, message):
        """Called for both binary and text messages"""
        self.last_message_time = time.time()
        self.message_count += 1

        try:
            if isinstance(message, bytes):
                # Handle binary market data
                if len(message) == 1:
                    # Zerodha heartbeat - 1 byte
                    self.last_heartbeat_time = time.time()
                    return

                ticks = self._parse_binary_message(message)
                if ticks:
                    self.tick_count += len(ticks)
                    if self.on_ticks:
                        try:
                            self.on_ticks(ticks)
                        except Exception as e:
                            self.logger.error(f"Error in on_ticks callback: {e}")

            elif isinstance(message, str):
                try:
                    data = json.loads(message)
                    msg_type = data.get("type", "unknown")
                    if msg_type == "error":
                        self.logger.error(f"WebSocket error: {data.get('data', '')}")
                    else:
                        self.logger.debug(f"JSON message: {data}")
                except json.JSONDecodeError:
                    self.logger.debug(f"Non-JSON text: {message[:100]}")

        except Exception as e:
            self.logger.error(f"Error processing message: {e}")
            self.error_count += 1

    # Conservative auth-failure indicators. Kept tight to avoid false
    # positives on transient network errors (we DO want to retry those).
    # Matched case-insensitively against the str() of the error / close msg.
    _AUTH_FAILURE_INDICATORS = (
        "403",
        "forbidden",
        "401",
        "unauthorized",
        "tokenexception",
        "invalid api_key",
        "invalid access_token",
        "invalid `api_key`",
        "invalid `access_token`",
        "api_key or access_token",
    )

    def _is_fatal_auth_error(self, payload) -> bool:
        """Return True iff the error/close payload looks like an auth failure."""
        if payload is None:
            return False
        text = str(payload).lower()
        return any(token in text for token in self._AUTH_FAILURE_INDICATORS)

    def _mark_fatal_error(self, message: str) -> None:
        """Flag the connection as an auth/token failure.

        We do NOT stop the client here. The reconnect loop responds by re-reading
        a fresh token from the DB (bypassing the cache) and retrying a bounded
        number of times — that self-heal after a daily token rollover or a
        post-login token refresh is exactly what stopping here would prevent
        (#1419). The loop still gives up if a genuinely fresh token keeps failing.
        """
        if self._fatal_error:
            return  # already flagged — keep first message for clarity
        self._fatal_error = True
        self._fatal_error_message = message
        self.logger.error(
            f"Auth/token failure detected — will refresh token from DB and retry. "
            f"Detail: {message}"
        )

    def _on_ws_error(self, ws, error):
        """Called on WebSocket error"""
        self.logger.error(f"WebSocket error: {error}")
        self.connected = False
        self.error_count += 1
        if self._is_fatal_auth_error(error):
            self._mark_fatal_error(str(error))
        if self.on_error:
            try:
                self.on_error(error)
            except Exception:
                pass

    def _on_ws_close(self, ws, close_status_code, close_msg):
        """Called when WebSocket is closed"""
        self.logger.info(f"WebSocket closed (code={close_status_code}, msg={close_msg})")
        self.connected = False
        # Mid-session token expiry can surface as a close (not an error).
        # Only check the close payload — the status code alone (e.g. 1006)
        # is too generic to treat as fatal.
        if not self._fatal_error and self._is_fatal_auth_error(close_msg):
            self._mark_fatal_error(f"close_msg={close_msg!r}")
        if self.on_disconnect:
            try:
                self.on_disconnect()
            except Exception as e:
                self.logger.error(f"Error in on_disconnect callback: {e}")

    # Health check
    def _start_health_check(self):
        if self._health_check_thread and self._health_check_thread.is_alive():
            return
        self._health_check_thread = _real_threading.Thread(
            target=self._health_check_loop, daemon=True
        )
        self._health_check_thread.start()

    def _health_check_loop(self):
        while self.running and self.connected:
            # Interruptible health-check tick — stop() returns True early.
            if self._stop_event.wait(self.KEEPALIVE_INTERVAL):
                break
            if not self.running or not self.connected:
                break
            if self.last_message_time:
                elapsed = time.time() - self.last_message_time
                if elapsed > self.DATA_TIMEOUT:
                    self.logger.error(
                        f"Data stall detected - no data for {elapsed:.1f}s. Forcing reconnect..."
                    )
                    if self.ws:
                        try:
                            self.ws.close()
                        except Exception:
                            pass
                    break

    def _resubscribe_all(self):
        """Re-subscribe to all previously subscribed tokens"""
        with self.lock:
            if not self.subscribed_tokens:
                return
            tokens_by_mode: dict[str, list[int]] = {}
            for token in self.subscribed_tokens:
                mode = self.mode_map.get(token, self.MODE_QUOTE)
                if mode not in tokens_by_mode:
                    tokens_by_mode[mode] = []
                tokens_by_mode[mode].append(token)

        for mode, tokens in tokens_by_mode.items():
            for i in range(0, len(tokens), self.MAX_TOKENS_PER_SUBSCRIBE):
                batch = tokens[i:i + self.MAX_TOKENS_PER_SUBSCRIBE]
                try:
                    sub_msg = json.dumps({"a": "subscribe", "v": batch})
                    self.ws.send(sub_msg)
                    time.sleep(0.5)
                    mode_msg = json.dumps({"a": "mode", "v": [mode, batch]})
                    self.ws.send(mode_msg)
                    time.sleep(self.SUBSCRIPTION_DELAY)
                    self.logger.info(f"Re-subscribed batch of {len(batch)} tokens in {mode} mode")
                except Exception as e:
                    self.logger.error(f"Error re-subscribing batch: {e}")

    # Binary message parsing (unchanged from original)
    def _parse_binary_message(self, data: bytes) -> list[dict]:
        """Parse binary message according to Zerodha specification"""
        try:
            if len(data) < 4:
                return []

            num_packets = struct.unpack(">H", data[0:2])[0]
            packets = []
            offset = 2

            for _ in range(num_packets):
                if offset + 2 > len(data):
                    break
                packet_length = struct.unpack(">H", data[offset:offset + 2])[0]
                offset += 2
                if offset + packet_length > len(data):
                    break
                packet_data = data[offset:offset + packet_length]
                tick = self._parse_packet(packet_data)
                if tick:
                    packets.append(tick)
                offset += packet_length

            return packets

        except Exception as e:
            self.logger.error(f"Error parsing binary message: {e}")
            return []

    # Price divisor by segment (instrument_token & 0xff). Source: Kite websocket
    # docs (https://kite.trade/docs/connect/v3/websocket/) and the official
    # pykiteconnect, gokiteconnect and kiteconnectjs tickers.
    _SEGMENT_PRICE_DIVISORS = {3: 10_000_000.0, 6: 10_000.0, 12: 10_000.0}  # cds, bcd, nco

    @classmethod
    def _price_divisor(cls, instrument_token: int) -> float:
        """Return the divisor that turns an int32 price into a decimal price."""
        return cls._SEGMENT_PRICE_DIVISORS.get(instrument_token & 0xFF, 100.0)

    def _parse_packet(self, packet: bytes) -> dict | None:
        """Parse individual packet with exchange info."""
        try:
            if len(packet) < 8:
                return None

            instrument_token = struct.unpack(">I", packet[0:4])[0]
            divisor = self._price_divisor(instrument_token)
            last_price_raw = struct.unpack(">i", packet[4:8])[0]
            last_price = last_price_raw / divisor

            if len(packet) == 8:
                mode = self.MODE_LTP
            elif len(packet) in (28, 44):
                mode = self.MODE_QUOTE
            elif len(packet) == 32:
                mode = self.MODE_FULL
            elif len(packet) >= 184:
                mode = self.MODE_FULL
            else:
                mode = self.mode_map.get(instrument_token, self.MODE_QUOTE)

            exchange = None
            with self.lock:
                exchange = self.token_exchange_map.get(instrument_token)

            tick = {
                "instrument_token": instrument_token,
                "last_traded_price": last_price,
                "last_price": last_price,
                "mode": mode,
                "timestamp": int(time.time() * 1000),
            }

            if exchange:
                tick["source_exchange"] = exchange

            if len(packet) in (28, 32):
                # Index packet (Kite docs "Index packet structure"): token, ltp,
                # high, low, open, close, change; full mode adds the exchange
                # timestamp. The field order differs from the 44/184-byte
                # packets, so it must not go through the quote/full parser.
                fields = struct.unpack(">7i", packet[0:28])
                tick.update({
                    "open_price": fields[4] / divisor,
                    "high_price": fields[2] / divisor,
                    "low_price": fields[3] / divisor,
                    "close_price": fields[5] / divisor,
                    "price_change": fields[6] / divisor,
                })
                tick["ohlc"] = {
                    "open": fields[4] / divisor,
                    "high": fields[2] / divisor,
                    "low": fields[3] / divisor,
                    "close": fields[5] / divisor,
                }
                if len(packet) == 32:
                    tick["exchange_timestamp"] = struct.unpack(">I", packet[28:32])[0]
                return tick

            if len(packet) >= 44:
                try:
                    fields = struct.unpack(">11i", packet[0:44])
                    tick.update({
                        "instrument_token": fields[0],
                        "last_traded_price": fields[1] / divisor,
                        "last_price": fields[1] / divisor,
                        "last_traded_quantity": fields[2],
                        "average_traded_price": fields[3] / divisor,
                        "average_price": fields[3] / divisor,
                        "volume_traded": fields[4],
                        "volume": fields[4],
                        "total_buy_quantity": fields[5],
                        "total_sell_quantity": fields[6],
                        "open_price": fields[7] / divisor,
                        "high_price": fields[8] / divisor,
                        "low_price": fields[9] / divisor,
                        "close_price": fields[10] / divisor,
                    })

                    tick["ohlc"] = {
                        "open": fields[7] / divisor,
                        "high": fields[8] / divisor,
                        "low": fields[9] / divisor,
                        "close": fields[10] / divisor,
                    }
                except struct.error as e:
                    self.logger.debug(f"Could not parse extended quote: {e}")

            if len(packet) >= 184:
                try:
                    # Kite full packet (zerodha-api-docs/10-websocket.md): bytes
                    # 44-64 are last traded time, OI, OI day high, OI day low and
                    # the exchange timestamp. There is no price change field.
                    (
                        tick["last_trade_time"],
                        tick["open_interest"],
                        tick["oi_day_high"],
                        tick["oi_day_low"],
                        tick["exchange_timestamp"],
                    ) = struct.unpack(">5I", packet[44:64])

                    depth_offset = 64
                    buy_depth = []
                    sell_depth = []

                    for i in range(5):
                        base = depth_offset + (i * 12)
                        if base + 12 <= len(packet):
                            qty = struct.unpack(">I", packet[base:base + 4])[0]
                            price = struct.unpack(">I", packet[base + 4:base + 8])[0] / divisor
                            orders = struct.unpack(">H", packet[base + 8:base + 10])[0]
                            buy_depth.append({"quantity": qty, "price": price, "orders": orders})

                    for i in range(5):
                        base = depth_offset + 60 + (i * 12)
                        if base + 12 <= len(packet):
                            qty = struct.unpack(">I", packet[base:base + 4])[0]
                            price = struct.unpack(">I", packet[base + 4:base + 8])[0] / divisor
                            orders = struct.unpack(">H", packet[base + 8:base + 10])[0]
                            sell_depth.append({"quantity": qty, "price": price, "orders": orders})

                    tick["depth"] = {"buy": buy_depth, "sell": sell_depth}

                except struct.error as e:
                    self.logger.debug(f"Could not parse full mode data: {e}")

            return tick

        except Exception as e:
            self.logger.error(f"Error parsing packet: {e}")
            return None
