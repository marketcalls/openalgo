import json
import logging
import os
import sys
import threading
import time
from typing import Any, Dict, List, Optional

from broker.angel.streaming.smartWebSocketV2 import SmartWebSocketV2
from database.auth_db import get_auth_token, get_feed_token
from database.token_db import get_token
from utils.logging import get_logger

# Add parent directory to path to allow imports
sys.path.append(os.path.join(os.path.dirname(__file__), "../../../"))

from websocket_proxy.base_adapter import BaseBrokerWebSocketAdapter
from websocket_proxy.mapping import SymbolMapper

from .angel_mapping import AngelCapabilityRegistry, AngelExchangeMapper


class AngelWebSocketAdapter(BaseBrokerWebSocketAdapter):
    """
    Angel-specific implementation of the WebSocket adapter.

    Enhanced with proper resource management and file descriptor cleanup
    to prevent leaks during reconnection and shutdown.
    """

    # Thread cleanup timeout
    THREAD_JOIN_TIMEOUT = 5

    # A subscribe write that fails while the connection still reads as open is
    # retried this many times with doubling delays, capped below. Past that the
    # subscriptions stay desired and are written again on the next open; the
    # cap keeps a dead socket from turning into a retry loop.
    MAX_SUBSCRIBE_RETRIES = 3
    SUBSCRIBE_RETRY_MAX_DELAY = 5.0

    def __init__(self):
        super().__init__()
        self.logger = get_logger("angel_websocket")
        self.ws_client = None
        self.user_id = None
        self.broker_name = "angel"
        self.reconnect_delay = 5  # Initial delay in seconds
        self.max_reconnect_delay = 60  # Maximum delay in seconds
        self.reconnect_attempts = 0
        self.max_reconnect_attempts = 10
        self.running = False
        self.lock = threading.Lock()

        # Connection thread tracking
        self._connect_thread = None
        self._reconnect_timer = None
        self._reconnecting = False
        # True while _attempt_reconnection is between taking the reconnect
        # timer and starting the new connection thread, the one stretch where
        # neither a timer nor a live thread shows that recovery is under way.
        self._attempt_active = False

        # Thread and timer constructors, injectable so the lifecycle can be
        # tested without real threads or wall-clock waits.
        self._thread_factory = threading.Thread
        self._timer_factory = threading.Timer

        # Subscribe coalescing (issue #1352): per-symbol subscribe() calls arm a
        # 500ms timer and the timer emits one ws_client.subscribe() per
        # (mode, exchangeType) group, so 1000 rapid subscribes collapse into a
        # handful of broker-side messages.
        #
        # self.subscriptions is the one authoritative desired state. The batch
        # does not carry its own copy of what to send: _pending_writes only
        # names the correlation ids still to be written on the current
        # connection, and the write reads mode, token and exchange type from
        # self.subscriptions at the moment it sends. An id unsubscribed in the
        # meantime is therefore never sent, and an id held back by an outage is
        # written by the replay in _on_open.
        self._pending_writes: dict[str, None] = {}  # insertion-ordered set
        # correlation id -> connection generation it was last written on. A
        # write that raised is never recorded here. Written means sent on the
        # socket, not accepted by the broker: the feed has no per-token ack.
        self._written: dict[str, int] = {}
        self._connection_generation = 0  # incremented on every open
        self._subscribe_retry_count = 0
        self.batch_timer: threading.Timer | None = None
        self.batch_delay = 0.5  # seconds — matches zerodha/dhan/flattrade fleet pattern

        # O(1) reverse index for the hot tick path: (token, exchange_type) -> sub.
        # _on_data fires once per tick; without this it linear-scanned all
        # subscriptions under the lock for every tick (O(N) per tick, painful
        # once the /tools ladder streams 100+ symbols). Kept in lock-step with
        # self.subscriptions wherever that dict is mutated.
        self._token_index: dict[tuple, dict] = {}

    def initialize(
        self, broker_name: str, user_id: str, auth_data: dict[str, str] | None = None
    ) -> None:
        """
        Initialize connection with Angel WebSocket API

        Args:
            broker_name: Name of the broker (always 'angel' in this case)
            user_id: Client ID/user ID
            auth_data: If provided, use these credentials instead of fetching from DB

        Raises:
            ValueError: If required authentication tokens are not found
        """
        self.user_id = user_id
        self.broker_name = broker_name

        # Get tokens from database if not provided
        if not auth_data:
            # Fetch authentication tokens from database
            auth_token = get_auth_token(user_id, bypass_cache=True)
            feed_token = get_feed_token(user_id)

            if not auth_token or not feed_token:
                self.logger.error(f"No authentication tokens found for user {user_id}")
                raise ValueError(f"No authentication tokens found for user {user_id}")

            # Use API key from somewhere, or generate it
            api_key = "api_key"  # This should be retrieved from a secure location
        else:
            # Use provided tokens
            auth_token = auth_data.get("auth_token")
            feed_token = auth_data.get("feed_token")
            api_key = auth_data.get("api_key")

            if not auth_token or not feed_token or not api_key:
                self.logger.error("Missing required authentication data")
                raise ValueError("Missing required authentication data")

        # Store API key for potential reconnection
        self._api_key = api_key

        # Create SmartWebSocketV2 instance
        self.ws_client = SmartWebSocketV2(
            auth_token=auth_token,
            api_key=api_key,
            client_code=user_id,  # client_code is the user_id
            feed_token=feed_token,
            max_retry_attempt=5,
        )
        self._bind_ws_client(self.ws_client)

        self.running = True

    def _bind_ws_client(self, client: SmartWebSocketV2) -> None:
        """Attach this adapter's callbacks to an SDK client.

        resubscribe_via_on_open makes every open, including one after the SDK
        reconnects by itself, call _on_open, which replays self.subscriptions.
        Without it the SDK would resubscribe from its own request store and
        this adapter would not learn that the connection is back.
        """
        client.on_open = self._on_open
        client.on_data = self._on_data
        client.on_error = self._on_error
        client.on_close = self._on_close
        client.on_message = self._on_message
        client.resubscribe_via_on_open = True

    def is_recovering(self) -> bool:
        """Whether a disconnected adapter is still re-establishing its feed.

        The proxy reads this before discarding a shared adapter whose connected
        flag is false: a client logging in during a reconnect must not destroy
        the feed other clients are using. True only while the adapter is
        running and a reconnect timer is pending, an attempt is starting a
        connection, or the connection thread is alive (connecting, retrying or
        about to reopen). False once it is connected, stopped, or has given up.
        """
        with self.lock:
            if not self.running or self.connected:
                return False
            if self._reconnect_timer is not None or self._attempt_active:
                return True
            thread = self._connect_thread
        return bool(thread is not None and thread.is_alive())

    def pending_subscription_ids(self) -> list[str]:
        """Correlation ids still to be written on the current connection."""
        with self.lock:
            return list(self._pending_writes)

    def connect(self) -> None:
        """Establish connection to Angel WebSocket"""
        if not self.ws_client:
            self.logger.error("WebSocket client not initialized. Call initialize() first.")
            return

        with self.lock:
            # Don't start a new connection thread if one is already running
            if self._connect_thread and self._connect_thread.is_alive():
                self.logger.debug("Connection thread already running")
                return

            self._connect_thread = self._thread_factory(
                target=self._connect_with_retry, daemon=True, name="AngelWSConnect"
            )
            self._connect_thread.start()

    def _connect_with_retry(self) -> None:
        """Connect to Angel WebSocket with retry logic"""
        try:
            while self.running and self.reconnect_attempts < self.max_reconnect_attempts:
                try:
                    self.logger.info(
                        f"Connecting to Angel WebSocket (attempt {self.reconnect_attempts + 1})"
                    )
                    self.ws_client.connect()
                    self.reconnect_attempts = 0  # Reset attempts on successful connection
                    break

                except Exception as e:
                    self.reconnect_attempts += 1
                    delay = min(
                        self.reconnect_delay * (2**self.reconnect_attempts),
                        self.max_reconnect_delay,
                    )
                    self.logger.error(f"Connection failed: {e}. Retrying in {delay} seconds...")
                    time.sleep(delay)

            if self.reconnect_attempts >= self.max_reconnect_attempts:
                self.logger.error("Max reconnection attempts reached. Giving up.")
        finally:
            # Reset reconnecting flag when done
            with self.lock:
                self._reconnecting = False

    def _schedule_reconnection(self) -> None:
        """Schedule reconnection with exponential backoff"""
        with self.lock:
            if not self.running:
                self.logger.debug("Skipping reconnection schedule - adapter stopped")
                self._reconnecting = False
                return

            if self.reconnect_attempts >= self.max_reconnect_attempts:
                self.logger.error("Maximum reconnection attempts reached")
                self.running = False
                self._reconnecting = False
                return

            delay = min(
                self.reconnect_delay * (2**self.reconnect_attempts), self.max_reconnect_delay
            )

            self.logger.info(f"Reconnecting in {delay}s (attempt {self.reconnect_attempts + 1})")

            # Cancel any existing timer before creating new one
            if self._reconnect_timer:
                self._reconnect_timer.cancel()

            # Store timer reference so it can be cancelled on disconnect
            self._reconnect_timer = self._timer_factory(delay, self._attempt_reconnection)
            self._reconnect_timer.daemon = True
            self._reconnect_timer.start()

    def _attempt_reconnection(self) -> None:
        """Attempt to reconnect to WebSocket"""
        with self.lock:
            # Clear timer reference since we're now executing
            self._reconnect_timer = None

            # Don't reconnect if we've been stopped
            if not self.running:
                self.logger.debug("Reconnection cancelled - adapter no longer running")
                self._reconnecting = False
                return

            self.reconnect_attempts += 1
            # Covers the gap between the timer clearing above and the new
            # connection thread starting below, so is_recovering() stays true.
            self._attempt_active = True

        try:
            # Clean up old WebSocket client to prevent FD leaks
            if self.ws_client:
                self.logger.debug("Cleaning up old WebSocket client before reconnection")
                try:
                    self.ws_client.close_connection()
                except Exception as cleanup_err:
                    self.logger.warning(f"Error cleaning up old WebSocket: {cleanup_err}")

                # Recreate WebSocket client with fresh credentials
                self._recreate_ws_client()

            # Start connection
            if self.ws_client:
                self._connect_thread = self._thread_factory(
                    target=self._connect_with_retry, daemon=True, name="AngelWSReconnect"
                )
                self._connect_thread.start()
            else:
                self.logger.error("Failed to recreate WebSocket client")
                with self.lock:
                    self._reconnecting = False

        except Exception as e:
            self.logger.error(f"Reconnection error: {e}")
            with self.lock:
                self._reconnecting = False
        finally:
            with self.lock:
                self._attempt_active = False

    def _recreate_ws_client(self) -> None:
        """Recreate the WebSocket client with current credentials"""
        try:
            # Get tokens from database
            auth_token = get_auth_token(self.user_id, bypass_cache=True)
            feed_token = get_feed_token(self.user_id)

            if not auth_token or not feed_token:
                self.logger.error(f"Cannot recreate client - no tokens for user {self.user_id}")
                self.ws_client = None
                return

            # Get API key (should be stored from initialization)
            api_key = getattr(self, "_api_key", "api_key")

            # Create new SmartWebSocketV2 instance
            self.ws_client = SmartWebSocketV2(
                auth_token=auth_token,
                api_key=api_key,
                client_code=self.user_id,
                feed_token=feed_token,
                max_retry_attempt=5,
            )

            # Restore callbacks
            self._bind_ws_client(self.ws_client)

            self.logger.debug("WebSocket client recreated successfully")

        except Exception as e:
            self.logger.error(f"Error recreating WebSocket client: {e}")
            self.ws_client = None

    def disconnect(self) -> None:
        """
        Disconnect from Angel WebSocket and clean up all resources.
        Uses try/finally to ensure ZMQ cleanup even if WebSocket close fails.
        """
        with self.lock:
            self.running = False
            self._reconnecting = False

            # Cancel any pending reconnection timer
            if self._reconnect_timer:
                self._reconnect_timer.cancel()
                self._reconnect_timer = None
                self.logger.debug("Cancelled pending reconnection timer")

            # Cancel any pending subscribe-batch flush so the timer thread
            # cannot fire after the WebSocket has been closed. A flush already
            # running sees running=False and sends nothing.
            if self.batch_timer:
                self.batch_timer.cancel()
                self.batch_timer = None
            unwritten = len(self._pending_writes)
            self._pending_writes.clear()
            self._written.clear()

        if unwritten:
            # Said plainly so nobody reads the shutdown as a delivery.
            self.logger.info(
                f"Angel adapter stopping with {unwritten} subscription(s) never written "
                "to the broker; they are discarded with the adapter"
            )

        try:
            if hasattr(self, "ws_client") and self.ws_client:
                try:
                    self.ws_client.close_connection()
                except Exception as e:
                    self.logger.error(f"Error closing WebSocket client: {e}")
                finally:
                    self.ws_client = None

            # Wait for connection thread to finish
            if self._connect_thread and self._connect_thread.is_alive():
                self._connect_thread.join(timeout=self.THREAD_JOIN_TIMEOUT)
                if self._connect_thread.is_alive():
                    self.logger.warning("Connection thread did not terminate within timeout")
                else:
                    self._connect_thread = None

            # Clear subscription tracking
            with self.lock:
                self.subscriptions.clear()
                self._token_index.clear()
                self.connected = False
                self.reconnect_attempts = 0

        finally:
            # Always clean up ZeroMQ resources
            try:
                self.cleanup_zmq()
            except Exception as e:
                self.logger.error(f"Error cleaning up ZMQ resources: {e}")

        self.logger.info("Angel WebSocket disconnected and resources cleaned up")

    def subscribe(
        self, symbol: str, exchange: str, mode: int = 2, depth_level: int = 5
    ) -> dict[str, Any]:
        """
        Subscribe to market data with Angel-specific implementation

        Args:
            symbol: Trading symbol (e.g., 'RELIANCE')
            exchange: Exchange code (e.g., 'NSE', 'BSE', 'NFO')
            mode: Subscription mode - 1:LTP, 2:Quote, 3:Snap Quote (Depth)
            depth_level: Market depth level (5, 20, 30)

        Returns:
            Dict: Response with status and error message if applicable
        """
        # Implementation for Angel subscription
        # First validate the mode
        if mode not in [1, 2, 3]:
            return self._create_error_response(
                "INVALID_MODE", f"Invalid mode {mode}. Must be 1 (LTP), 2 (Quote), or 3 (Depth)"
            )

        # If depth mode, check if supported depth level
        if mode == 3 and depth_level not in [5]:
            return self._create_error_response(
                "INVALID_DEPTH", f"Invalid depth level {depth_level}. Must be 5"
            )

        # Map symbol to token using symbol mapper
        token_info = SymbolMapper.get_token_from_symbol(symbol, exchange)
        if not token_info:
            return self._create_error_response(
                "SYMBOL_NOT_FOUND", f"Symbol {symbol} not found for exchange {exchange}"
            )

        token = token_info["token"]
        brexchange = token_info["brexchange"]

        # Check if the requested depth level is supported for this exchange
        is_fallback = False
        actual_depth = depth_level

        if mode == 3:  # Snap Quote mode (includes depth data)
            if not AngelCapabilityRegistry.is_depth_level_supported(exchange, depth_level):
                # If requested depth is not supported, use the highest available
                actual_depth = AngelCapabilityRegistry.get_fallback_depth_level(
                    exchange, depth_level
                )
                is_fallback = True

                self.logger.info(
                    f"Depth level {depth_level} not supported for {exchange}, "
                    f"using {actual_depth} instead"
                )

        # Create token list for Angel API
        token_list = [
            {"exchangeType": AngelExchangeMapper.get_exchange_type(brexchange), "tokens": [token]}
        ]

        # Generate unique correlation ID that includes mode to prevent overwriting
        # This ensures each symbol can be subscribed in multiple modes simultaneously
        correlation_id = f"{symbol}_{exchange}_{mode}"
        if mode == 4:
            correlation_id = f"{correlation_id}_{depth_level}"

        # Store subscription for reconnection
        exch_type = AngelExchangeMapper.get_exchange_type(brexchange)
        with self.lock:
            sub_entry = {
                "symbol": symbol,
                "exchange": exchange,
                "brexchange": brexchange,
                "token": token,
                "mode": mode,
                "depth_level": depth_level,
                "actual_depth": actual_depth,
                "token_list": token_list,
                "is_fallback": is_fallback,
            }
            self.subscriptions[correlation_id] = sub_entry
            # Maintain the O(1) tick-path index. (token, exch_type) uniquely
            # identifies an instrument; symbol/exchange are identical across the
            # modes of the same token, so one entry per key is sufficient for
            # _on_data to resolve symbol/exchange.
            self._token_index[(str(token), exch_type)] = sub_entry

            # Mark it for the batched write (issue #1352). The write itself is
            # emitted by _process_batch_subscriptions after a brief coalescing
            # window so bursty per-symbol startups collapse into one
            # broker-side message per (mode, exchangeType). A subscription
            # already written on the live connection is not written again, so
            # a second owner asking for it sends nothing. While disconnected it
            # simply stays desired: the replay in _on_open writes it.
            already_written = (
                self.connected and self._written.get(correlation_id) == self._connection_generation
            )
            if not already_written:
                self._pending_writes[correlation_id] = None
                if self.connected and self.ws_client is not None and self.batch_timer is None:
                    self._start_batch_timer()

        # Return success with capability info
        return self._create_success_response(
            "Subscription requested"
            if not is_fallback
            else f"Using depth level {actual_depth} instead of requested {depth_level}",
            symbol=symbol,
            exchange=exchange,
            mode=mode,
            requested_depth=depth_level,
            actual_depth=actual_depth,
            is_fallback=is_fallback,
        )

    def unsubscribe(self, symbol: str, exchange: str, mode: int = 2) -> dict[str, Any]:
        """
        Unsubscribe from market data

        Args:
            symbol: Trading symbol
            exchange: Exchange code
            mode: Subscription mode

        Returns:
            Dict: Response with status
        """
        # Map symbol to token
        token_info = SymbolMapper.get_token_from_symbol(symbol, exchange)
        if not token_info:
            return self._create_error_response(
                "SYMBOL_NOT_FOUND", f"Symbol {symbol} not found for exchange {exchange}"
            )

        token = token_info["token"]
        brexchange = token_info["brexchange"]

        # Create token list for Angel API
        token_list = [
            {"exchangeType": AngelExchangeMapper.get_exchange_type(brexchange), "tokens": [token]}
        ]

        # Generate correlation ID
        correlation_id = f"{symbol}_{exchange}_{mode}"
        exch_type = AngelExchangeMapper.get_exchange_type(brexchange)

        # Remove from subscriptions
        with self.lock:
            if correlation_id in self.subscriptions:
                del self.subscriptions[correlation_id]
            # Cancel a write still waiting in the batch window or behind an
            # outage: a released subscription must never be sent afterwards.
            self._pending_writes.pop(correlation_id, None)
            self._written.pop(correlation_id, None)
            # Keep the tick-path index consistent: only drop the (token,
            # exch_type) entry once NO remaining subscription (any mode) holds
            # it, otherwise repoint it at a surviving sub.
            key = (str(token), exch_type)
            remaining = next(
                (
                    s
                    for s in self.subscriptions.values()
                    if str(s.get("token")) == str(token)
                    and AngelExchangeMapper.get_exchange_type(s.get("brexchange")) == exch_type
                ),
                None,
            )
            if remaining is not None:
                self._token_index[key] = remaining
            else:
                self._token_index.pop(key, None)

        # Unsubscribe if connected
        client = self.ws_client
        if self.connected and client:
            try:
                client.unsubscribe(correlation_id, mode, token_list)
            except Exception as e:
                # While the SDK reconnects by itself, the adapter still reads
                # connected but the socket is already closed. The release is
                # complete anyway: the token has left self.subscriptions and
                # the SDK's store above, a closed connection carries no
                # subscriptions, and the reopened one is given only what is
                # still desired. Reporting failure here made the pool restore
                # its mapping and the proxy keep the owner for a token this
                # adapter no longer held, so a later subscribe to it was
                # acknowledged and never sent. A failure on a connection that
                # is still up keeps its error.
                if not client.send_failed_on_closed_transport(e):
                    self.logger.error(f"Error unsubscribing from {symbol}.{exchange}: {e}")
                    return self._create_error_response("UNSUBSCRIPTION_ERROR", str(e))
                self.logger.warning(
                    f"Released {symbol}.{exchange} while the Angel connection is "
                    f"reconnecting ({e}); nothing could be sent on the closed "
                    "connection, and the reconnect does not subscribe it again"
                )
        elif self.ws_client is not None:
            # Nothing can be sent while the connection is down, and the next open
            # replays only self.subscriptions. Drop the token from the SDK's own
            # store as well, so no layer still lists a subscription nobody wants.
            self.ws_client.forget_tokens(mode, token_list)

        return self._create_success_response(
            f"Unsubscribed from {symbol}.{exchange}", symbol=symbol, exchange=exchange, mode=mode
        )

    def _start_batch_timer(self, delay: float | None = None) -> None:
        """Arm the timer that writes the pending subscriptions.

        Called with self.lock held, when a subscription is marked pending and
        no timer is armed, or with a longer delay to retry a failed write.
        Subscriptions marked during the window join the same write.
        """
        if self.batch_timer:
            self.batch_timer.cancel()
        self.batch_timer = self._timer_factory(
            self.batch_delay if delay is None else delay, self._process_batch_subscriptions
        )
        self.batch_timer.daemon = True
        self.batch_timer.start()

    def _process_batch_subscriptions(self) -> None:
        """Write the pending subscriptions, one ws_client.subscribe() per
        (mode, exchangeType) group, collapsing N per-symbol subscribes into
        ceil(modes x exchange_types) broker-side messages.

        What is sent is read from self.subscriptions now, not from what was
        asked earlier, so a subscription released inside the window is not
        sent. If the connection is down the pending ids are kept, not dropped:
        the replay in _on_open writes every desired subscription when it opens.
        """
        with self.lock:
            self.batch_timer = None
            if not self.running or not self._pending_writes:
                return
            if not self.connected or self.ws_client is None:
                held = len(self._pending_writes)
                generation = None
            else:
                held = 0
                generation = self._connection_generation
                ids = [
                    cid
                    for cid in self._pending_writes
                    if cid in self.subscriptions and self._written.get(cid) != generation
                ]
                self._pending_writes.clear()
                groups = self._group_for_write(ids)
                client = self.ws_client

        if generation is None:
            self.logger.info(
                f"Holding {held} subscription(s) until the Angel connection is back; "
                "they are written when it reopens"
            )
            return
        self._write_groups(client, groups, generation, origin="batch")

    def _group_for_write(self, ids: list[str]) -> dict[int, dict[int, list[tuple[str, str]]]]:
        """Group desired subscriptions as {mode: {exchangeType: [(token, id)]}}.

        Called with self.lock held. Reads each id's entry in self.subscriptions.
        """
        by_mode: dict[int, dict[int, list[tuple[str, str]]]] = {}
        for cid in ids:
            sub = self.subscriptions.get(cid)
            if not sub:
                continue
            # token_list[0] always has exchangeType + tokens=[token] today
            first = sub["token_list"][0] if sub.get("token_list") else None
            if not first:
                continue
            exch_type = first.get("exchangeType")
            token = sub.get("token")
            if exch_type is None or token is None:
                continue
            by_mode.setdefault(sub["mode"], {}).setdefault(exch_type, []).append((token, cid))
        return by_mode

    def _write_groups(
        self,
        client: SmartWebSocketV2,
        groups: dict[int, dict[int, list[tuple[str, str]]]],
        generation: int,
        origin: str,
    ) -> None:
        """Send grouped subscribes outside the lock and record the outcome.

        Only a send that returned is recorded as written, and only for the
        connection it went out on. A failed send puts its ids back as pending
        and arms a bounded, backed-off retry; when retries run out the ids stay
        pending and desired, and the next open writes them.
        """
        label = "Batch subscribed" if origin == "batch" else "Resubscribed"
        written: list[str] = []
        failed: list[str] = []
        for mode, exch_groups in groups.items():
            token_list = []
            ids: list[str] = []
            for exch_type, pairs in exch_groups.items():
                tokens: list[str] = []
                for token, cid in pairs:
                    if token not in tokens:
                        tokens.append(token)
                    ids.append(cid)
                token_list.append({"exchangeType": exch_type, "tokens": tokens})
            total_tokens = sum(len(group["tokens"]) for group in token_list)
            # Synthetic correlation_id - the broker just echoes it back; the
            # per-symbol correlation ids stay in self.subscriptions.
            correlation_id = f"{origin}_{int(time.time() * 1000)}_{mode}"
            try:
                client.subscribe(correlation_id, mode, token_list)
            except Exception:
                self.logger.exception(
                    f"Angel subscribe write failed for {total_tokens} token(s) in mode {mode}"
                )
                failed.extend(ids)
                continue
            written.extend(ids)
            self.logger.info(
                f"{label} {total_tokens} tokens in mode {mode} "
                f"across {len(exch_groups)} exchange-type group(s)"
            )

        retry_delay = None
        exhausted = 0
        attempt = 0
        with self.lock:
            if generation != self._connection_generation:
                # A newer connection opened meanwhile and its replay covers
                # every desired subscription; nothing here applies to it.
                return
            for cid in written:
                if cid in self.subscriptions:
                    self._written[cid] = generation
            if not failed:
                self._subscribe_retry_count = 0
                return
            if not self.running:
                return
            for cid in failed:
                if cid in self.subscriptions:
                    self._pending_writes[cid] = None
            if not self._pending_writes:
                return
            self._subscribe_retry_count += 1
            attempt = self._subscribe_retry_count
            if (
                self._subscribe_retry_count <= self.MAX_SUBSCRIBE_RETRIES
                and self.connected
                and self.ws_client is not None
            ):
                retry_delay = min(
                    self.batch_delay * (2**self._subscribe_retry_count),
                    self.SUBSCRIBE_RETRY_MAX_DELAY,
                )
                self._start_batch_timer(retry_delay)
            else:
                exhausted = len(self._pending_writes)

        if retry_delay is not None:
            self.logger.warning(
                f"Retrying {len(failed)} Angel subscription(s) in {retry_delay:.1f}s "
                f"(retry {attempt} of {self.MAX_SUBSCRIBE_RETRIES})"
            )
        elif exhausted:
            self.logger.error(
                f"{exhausted} Angel subscription(s) could not be written after "
                f"{self.MAX_SUBSCRIBE_RETRIES} retries; they stay desired and are "
                "replayed on reconnect"
            )

    def _on_open(self, wsapp) -> None:
        """Callback when connection is established.

        Runs on every open: the first, an adapter-level reconnect with a new
        SDK client, and a reconnect the SDK makes by itself (the SDK hands
        those here instead of resubscribing from its own store). Each open is
        a new connection generation, and every desired subscription in
        self.subscriptions is written on it once, grouped by
        (mode, exchangeType), so a 1000-symbol resubscribe collapses into a
        small number of broker messages instead of 1000 sequential ones.
        """
        self.logger.info("Connected to Angel WebSocket")
        with self.lock:
            self.connected = True
            self._connection_generation += 1
            generation = self._connection_generation
            self._subscribe_retry_count = 0
            # The replay below covers everything pending, so no batch is due.
            self._pending_writes.clear()
            if self.batch_timer:
                self.batch_timer.cancel()
                self.batch_timer = None
            # A reconnect scheduled for an earlier connection must not tear
            # this open one down when it fires.
            if self._reconnect_timer is not None:
                self._reconnect_timer.cancel()
                self._reconnect_timer = None
                self._reconnecting = False
            if not self.subscriptions:
                return
            groups = self._group_for_write(list(self.subscriptions))
            client = self.ws_client

        self._write_groups(client, groups, generation, origin="resub")

    def _on_error(self, error_type, error_msg=None) -> None:
        """
        Callback for WebSocket errors.

        Args:
            error_type: Type of error or the error object
            error_msg: Optional error message (for compatibility with SmartWebSocketV2)
        """
        if error_msg:
            self.logger.error(f"Angel WebSocket error: {error_type} - {error_msg}")
        else:
            self.logger.error(f"Angel WebSocket error: {error_type}")

    def _on_close(self, wsapp) -> None:
        """Callback when connection is closed"""
        self.logger.info("Angel WebSocket connection closed")
        self.connected = False

        # Attempt to reconnect if we're still running
        with self.lock:
            if not self.running:
                self.logger.debug("Not reconnecting - adapter stopped")
                return

            if self._reconnecting:
                self.logger.debug("Reconnection already in progress, skipping")
                return

            self._reconnecting = True

        # Schedule reconnection
        self._schedule_reconnection()

    def _on_message(self, wsapp, message) -> None:
        """Callback for text messages from the WebSocket"""
        self.logger.debug(f"Received message: {message}")

    def _on_data(self, wsapp, message) -> None:
        """Callback for market data from the WebSocket"""
        # This runs once per tick on the hot path. Avoid building debug strings
        # unless DEBUG is actually enabled — an f-string is evaluated eagerly
        # before logger.debug() can drop it, so an unguarded f-string repr of
        # every tick is pure wasted CPU at high tick rates.
        debug_on = self.logger.isEnabledFor(logging.DEBUG)
        try:
            if debug_on:
                self.logger.debug(f"RAW ANGEL DATA: Type: {type(message)}, Data: {message}")

            # Check if we're getting binary data as per Angel's documentation
            if isinstance(message, bytes) or isinstance(message, bytearray):
                if debug_on:
                    self.logger.debug(f"Received binary data of length: {len(message)}")
                # We need to parse the binary data according to Angel's format
                # For now, we'll log what we have and exit early
                return

            # The existing code assumes message is a dictionary, but it might not be
            if not isinstance(message, dict):
                self.logger.warning(f"Received message is not a dictionary: {type(message)}")
                return

            # Extract symbol and exchange from our subscriptions using token
            token = message.get("token")
            exchange_type = message.get("exchange_type")

            if debug_on:
                self.logger.debug(
                    f"Processing message with token: {token}, exchange_type: {exchange_type}"
                )

            # O(1) reverse lookup of the subscription for this tick. Falls back
            # to a linear scan only if the index somehow misses (defensive).
            key = (str(token), exchange_type)
            with self.lock:
                subscription = self._token_index.get(key)
                if subscription is None:
                    for sub in self.subscriptions.values():
                        if (
                            str(sub["token"]) == str(token)
                            and AngelExchangeMapper.get_exchange_type(sub["brexchange"])
                            == exchange_type
                        ):
                            subscription = sub
                            break

            if not subscription:
                self.logger.warning(f"Received data for unsubscribed token: {token}")
                return

            # Create topic for ZeroMQ
            symbol = subscription["symbol"]
            exchange = subscription["exchange"]
            mode = subscription["mode"]

            # Important: Always use the actual mode from the message rather than the subscription
            # This ensures data is published with the correct mode identifier
            actual_msg_mode = message.get("subscription_mode")
            mode_str = {1: "LTP", 2: "QUOTE", 3: "DEPTH"}[
                actual_msg_mode
            ]  # Mode 3 is Snap Quote (includes depth data)
            topic = f"{exchange}_{symbol}_{mode_str}"

            # Normalize the data based on the actual message mode, not subscription mode
            market_data = self._normalize_market_data(message, actual_msg_mode, exchange)

            # Add metadata
            market_data.update(
                {
                    "symbol": symbol,
                    "exchange": exchange,
                    "mode": mode,
                    "timestamp": int(time.time() * 1000),  # Current timestamp in ms
                }
            )
            # Log the market data we're sending (guarded — hot path)
            if debug_on:
                self.logger.debug(f"Publishing market data: {market_data}")

            # Publish to ZeroMQ
            self.publish_market_data(topic, market_data)

        except Exception as e:
            self.logger.error(f"Error processing market data: {e}", exc_info=True)

    # Angel exchange type 13 is cde_fo (currency derivatives). The SmartAPI
    # WebSocket 2.0 spec: "For currencies, the int 32 price values should be
    # divided by 10000000.0 to obtain four decimal places. For everything else,
    # the price values should be divided by 100."
    CURRENCY_EXCHANGES = frozenset({"CDS", "BCD"})
    CURRENCY_EXCHANGE_TYPES = frozenset({13})

    @classmethod
    def _price_divisor(cls, exchange_type=None, exchange=None) -> float:
        """Return the divisor that turns Angel's integer prices into rupees."""
        if exchange in cls.CURRENCY_EXCHANGES or exchange_type in cls.CURRENCY_EXCHANGE_TYPES:
            return 10000000.0
        return 100.0

    def _normalize_market_data(self, message, mode, exchange=None) -> dict[str, Any]:
        """
        Normalize broker-specific data format to a common format

        Args:
            message: The raw message from the broker (parsed by SmartWebSocketV2)
            mode: Subscription mode
            exchange: OpenAlgo exchange of the subscription, used for the price divisor

        Returns:
            Dict: Normalized market data
        """
        div = self._price_divisor(message.get("exchange_type"), exchange)

        def price(key):
            return message.get(key, 0) / div

        if mode == 1:  # LTP mode
            return {
                "ltp": price("last_traded_price"),
                "ltt": message.get("exchange_timestamp", 0),
            }
        elif mode in (2, 3):
            # Quote and Snap Quote share bytes 51-123 (SmartWebSocketV2._parse_binary_data);
            # closed_price is the previous day's close.
            last_qty = message.get("last_traded_quantity", 0)
            result = {
                "ltp": price("last_traded_price"),
                "ltt": message.get("exchange_timestamp", 0),
                "volume": message.get("volume_trade_for_the_day", 0),
                "open": price("open_price_of_the_day"),
                "high": price("high_price_of_the_day"),
                "low": price("low_price_of_the_day"),
                "close": price("closed_price"),
                "last_trade_quantity": last_qty,
                "last_quantity": last_qty,
                "average_price": price("average_traded_price"),
                "total_buy_quantity": message.get("total_buy_quantity", 0),
                "total_sell_quantity": message.get("total_sell_quantity", 0),
            }
            if mode == 2:
                return result

            # Snap Quote mode (includes depth data)
            result.update(
                {
                    "oi": message.get("open_interest", 0),
                    "upper_circuit": price("upper_circuit_limit"),
                    "lower_circuit": price("lower_circuit_limit"),
                }
            )
            if ("best_5_buy_data" in message and "best_5_sell_data" in message) or (
                "depth_20_buy_data" in message and "depth_20_sell_data" in message
            ):
                result["depth"] = {
                    "buy": self._extract_depth_data(message, is_buy=True, divisor=div),
                    "sell": self._extract_depth_data(message, is_buy=False, divisor=div),
                }
            return result
        else:
            return {}

    def _extract_depth_data(
        self, message, is_buy: bool, divisor: float = 100.0
    ) -> list[dict[str, Any]]:
        """
        Extract depth data from Angel's message format

        Args:
            message: The raw message containing depth data
            is_buy: Whether to extract buy or sell side
            divisor: Price divisor for the instrument's exchange (see _price_divisor)

        Returns:
            List: List of depth levels with price, quantity, and orders
        """
        depth = []
        side_label = "Buy" if is_buy else "Sell"

        if self.logger.isEnabledFor(logging.DEBUG):
            self.logger.debug(f"Extracting {side_label} depth data from message: {message.keys()}")

        # best_5_* for snap quote (5 levels), depth_20_* for 20-level depth.
        best_5_key = "best_5_buy_data" if is_buy else "best_5_sell_data"
        depth_20_key = "depth_20_buy_data" if is_buy else "depth_20_sell_data"
        if isinstance(message.get(best_5_key), list):
            depth_data = message[best_5_key]
        elif isinstance(message.get(depth_20_key), list):
            depth_data = message[depth_20_key]
        else:
            depth_data = []

        for level in depth_data:
            if isinstance(level, dict):
                depth.append(
                    {
                        "price": level.get("price", 0) / divisor,
                        "quantity": level.get("quantity", 0),
                        "orders": level.get("no of orders", 0),
                    }
                )

        # If no depth data found, return empty levels as fallback
        if not depth:
            self.logger.debug(
                f"No {side_label} depth data in message (expected for indices). Keys: {message.keys()}"
            )
            for _ in range(5):  # Default to 5 empty levels
                depth.append({"price": 0.0, "quantity": 0, "orders": 0})

        return depth

    def cleanup(self) -> None:
        """
        Clean up all resources including WebSocket connection and ZMQ resources.
        This method should be called before discarding the adapter instance.
        """
        try:
            # Cancel any pending reconnection timer
            with self.lock:
                if self._reconnect_timer:
                    self._reconnect_timer.cancel()
                    self._reconnect_timer = None
                # And any pending subscribe write, as disconnect() does.
                if self.batch_timer:
                    self.batch_timer.cancel()
                    self.batch_timer = None
                self._pending_writes.clear()
                self._written.clear()

            # Disconnect WebSocket if connected
            if self.ws_client:
                try:
                    self.ws_client.close_connection()
                except Exception as ws_err:
                    self.logger.error(f"Error stopping WebSocket client during cleanup: {ws_err}")
                finally:
                    self.ws_client = None

            # Wait for connection thread to finish
            if self._connect_thread and self._connect_thread.is_alive():
                self._connect_thread.join(timeout=self.THREAD_JOIN_TIMEOUT)
                if not self._connect_thread.is_alive():
                    self._connect_thread = None

            # Reset adapter state
            with self.lock:
                self.running = False
                self.connected = False
                self._reconnecting = False
                self.reconnect_attempts = 0
                self.subscriptions.clear()
                self._token_index.clear()

            # Clean up ZMQ resources
            self.cleanup_zmq()

            self.logger.info("Angel adapter cleaned up completely")

        except Exception as e:
            self.logger.error(f"Error during cleanup: {e}")
            # Try one last time to clean up ZMQ resources
            try:
                self.cleanup_zmq()
            except Exception as zmq_err:
                self.logger.error(f"Error cleaning up ZMQ during final cleanup attempt: {zmq_err}")

    def __del__(self):
        """
        Destructor - ensures resources are released even when adapter is garbage collected.
        This is a safety net; callers should explicitly call disconnect() or cleanup().
        """
        try:
            # During garbage collection, logger may not be available
            try:
                self.cleanup()
            except Exception:
                pass

            # Last resort cleanup
            try:
                self.cleanup_zmq()
            except Exception:
                pass
        except Exception:
            # Can't use logger in __del__ reliably
            pass
