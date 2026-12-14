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

        # Subscribe coalescing (issue #1352) — mirrors zerodha_adapter's
        # subscription_queue + batch_timer pattern. Per-symbol subscribe()
        # calls append to the queue and arm a 500ms timer; the timer drains
        # the queue, groups by (mode, exchangeType), and emits one
        # ws_client.subscribe() call per group. 1000 rapid subscribes
        # collapse into a handful of broker-side messages.
        self.subscription_queue: list[dict] = []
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

        # Set callbacks
        self.ws_client.on_open = self._on_open
        self.ws_client.on_data = self._on_data
        self.ws_client.on_error = self._on_error
        self.ws_client.on_close = self._on_close
        self.ws_client.on_message = self._on_message

        self.running = True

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

            self._connect_thread = threading.Thread(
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
                        self.reconnect_delay * (2**self.reconnect_attempts), self.max_reconnect_delay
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
            self._reconnect_timer = threading.Timer(delay, self._attempt_reconnection)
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
                self._connect_thread = threading.Thread(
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
            api_key = getattr(self, '_api_key', 'api_key')

            # Create new SmartWebSocketV2 instance
            self.ws_client = SmartWebSocketV2(
                auth_token=auth_token,
                api_key=api_key,
                client_code=self.user_id,
                feed_token=feed_token,
                max_retry_attempt=5,
            )

            # Restore callbacks
            self.ws_client.on_open = self._on_open
            self.ws_client.on_data = self._on_data
            self.ws_client.on_error = self._on_error
            self.ws_client.on_close = self._on_close
            self.ws_client.on_message = self._on_message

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
            # cannot fire after the WebSocket has been closed.
            if self.batch_timer:
                self.batch_timer.cancel()
                self.batch_timer = None
            self.subscription_queue.clear()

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

        # Queue for batched subscribe (issue #1352). The actual
        # ws_client.subscribe() call is emitted by _process_batch_subscriptions
        # after a brief coalescing window so bursty per-symbol startups
        # collapse into one broker-side message per (mode, exchangeType).
        if self.connected and self.ws_client:
            try:
                with self.lock:
                    self.subscription_queue.append(
                        {
                            "token": token,
                            "mode": mode,
                            "exchange_type": AngelExchangeMapper.get_exchange_type(brexchange),
                            "symbol": symbol,
                            "exchange": exchange,
                        }
                    )
                    if len(self.subscription_queue) == 1:
                        self._start_batch_timer()
            except Exception as e:
                self.logger.error(f"Error queuing subscription for {symbol}.{exchange}: {e}")
                return self._create_error_response("SUBSCRIPTION_ERROR", str(e))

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
        if self.connected and self.ws_client:
            try:
                self.ws_client.unsubscribe(correlation_id, mode, token_list)
            except Exception as e:
                self.logger.error(f"Error unsubscribing from {symbol}.{exchange}: {e}")
                return self._create_error_response("UNSUBSCRIPTION_ERROR", str(e))

        return self._create_success_response(
            f"Unsubscribed from {symbol}.{exchange}", symbol=symbol, exchange=exchange, mode=mode
        )

    def _start_batch_timer(self) -> None:
        """Arm the coalescing timer that drains subscription_queue.

        Called from within the lock when a fresh subscription enters
        an empty queue. Subsequent enqueues during the window join the
        same flush.
        """
        if self.batch_timer:
            self.batch_timer.cancel()
        self.batch_timer = threading.Timer(self.batch_delay, self._process_batch_subscriptions)
        self.batch_timer.daemon = True
        self.batch_timer.start()

    def _process_batch_subscriptions(self) -> None:
        """Drain the queue and emit one ws_client.subscribe() per
        (mode, exchangeType) group. Collapses N per-symbol subscribes
        into ceil(modes × exchange_types) broker-side messages.
        """
        with self.lock:
            if not self.subscription_queue:
                self.batch_timer = None
                return
            pending = list(self.subscription_queue)
            self.subscription_queue.clear()
            self.batch_timer = None

        if not self.connected or not self.ws_client:
            self.logger.warning(
                f"Dropping batch of {len(pending)} subscriptions — not connected"
            )
            return

        # Group by mode (broker requires separate subscribe per mode), then by
        # exchangeType (the SmartConnect token_list shape allows multiple
        # exchange-type groups per call but tokens within a group share an
        # exchange).
        by_mode: dict[int, dict[int, list]] = {}
        for sub in pending:
            mode = sub["mode"]
            exch_type = sub["exchange_type"]
            by_mode.setdefault(mode, {}).setdefault(exch_type, []).append(sub["token"])

        for mode, exch_groups in by_mode.items():
            token_list = [
                {"exchangeType": exch_type, "tokens": tokens}
                for exch_type, tokens in exch_groups.items()
            ]
            total_tokens = sum(len(tokens) for tokens in exch_groups.values())
            # Synthetic batch correlation_id — broker just echoes it back; we
            # keep per-symbol correlation_ids in self.subscriptions for the
            # resubscribe-on-open path elsewhere.
            correlation_id = f"batch_{int(time.time() * 1000)}_{mode}"
            try:
                self.ws_client.subscribe(correlation_id, mode, token_list)
                self.logger.info(
                    f"Batch subscribed {total_tokens} tokens in mode {mode} "
                    f"across {len(exch_groups)} exchange-type group(s)"
                )
            except Exception as e:
                self.logger.error(f"Batch subscription failed for mode {mode}: {e}")

    def _on_open(self, wsapp) -> None:
        """Callback when connection is established"""
        self.logger.info("Connected to Angel WebSocket")
        self.connected = True

        # Resubscribe to existing subscriptions if reconnecting.
        # Group by (mode, exchangeType) so a 1000-symbol resubscribe storm
        # also collapses into a small number of broker messages instead of
        # 1000 sequential ones.
        with self.lock:
            if not self.subscriptions:
                return
            by_mode: dict[int, dict[int, list]] = {}
            for sub in self.subscriptions.values():
                mode = sub["mode"]
                # token_list[0] always has exchangeType + tokens=[token] today
                first = sub["token_list"][0] if sub.get("token_list") else None
                if not first:
                    continue
                exch_type = first.get("exchangeType")
                token = sub.get("token")
                if exch_type is None or token is None:
                    continue
                by_mode.setdefault(mode, {}).setdefault(exch_type, []).append(token)

        for mode, exch_groups in by_mode.items():
            token_list = [
                {"exchangeType": exch_type, "tokens": tokens}
                for exch_type, tokens in exch_groups.items()
            ]
            total_tokens = sum(len(tokens) for tokens in exch_groups.values())
            correlation_id = f"resub_{int(time.time() * 1000)}_{mode}"
            try:
                self.ws_client.subscribe(correlation_id, mode, token_list)
                self.logger.info(
                    f"Resubscribed {total_tokens} tokens in mode {mode} "
                    f"across {len(exch_groups)} exchange-type group(s)"
                )
            except Exception as e:
                self.logger.error(f"Error during batched resubscribe in mode {mode}: {e}")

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
            market_data = self._normalize_market_data(message, actual_msg_mode)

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

    def _normalize_market_data(self, message, mode) -> dict[str, Any]:
        """
        Normalize broker-specific data format to a common format

        Args:
            message: The raw message from the broker
            mode: Subscription mode

        Returns:
            Dict: Normalized market data
        """
        # Based on the logs, the Angel WebSocket sends a message with this format:
        # {'subscription_mode': 1, 'exchange_type': 1, 'token': '2885',
        #  'sequence_number': 10100759, 'exchange_timestamp': 1746171226000,
        #  'last_traded_price': 141840, 'subscription_mode_val': 'LTP'}
        #
        # Prices are in paise (1/100 of a rupee) so we need to divide by 100

        if mode == 1:  # LTP mode
            return {
                "ltp": message.get("last_traded_price", 0) / 100,  # Divide by 100 for correct price
                "ltt": message.get("exchange_timestamp", 0),
            }
        elif mode == 2:  # Quote mode
            # Extract additional fields based on what's available in the message
            result = {
                "ltp": message.get("last_traded_price", 0) / 100,  # Divide by 100 for correct price
                "ltt": message.get("exchange_timestamp", 0),
                "volume": message.get("volume_trade_for_the_day", 0),
                "open": message.get("open_price_of_the_day", 0)
                / 100,  # Divide by 100 for correct price
                "high": message.get("high_price_of_the_day", 0)
                / 100,  # Divide by 100 for correct price
                "low": message.get("low_price_of_the_day", 0)
                / 100,  # Divide by 100 for correct price
                "close": message.get("closed_price", 0) / 100,  # Divide by 100 for correct price
                "last_trade_quantity": message.get("last_traded_quantity", 0),
                "average_price": message.get("average_traded_price", 0)
                / 100,  # Divide by 100 for correct price
                "total_buy_quantity": message.get("total_buy_quantity", 0),
                "total_sell_quantity": message.get("total_sell_quantity", 0),
            }
            return result
        elif mode == 3:  # Snap Quote mode (includes depth data)
            # For snap quote mode, extract the depth data if available
            # Note: OI is intentionally excluded for depth mode as per requirement
            # Note: OI is intentionally excluded for depth mode as per requirement
            result = {
                "ltp": message.get("last_traded_price", 0) / 100,  # Divide by 100 for correct price
                "ltt": message.get("exchange_timestamp", 0),
                "volume": message.get("volume_trade_for_the_day", 0),
                "open": message.get("open_price", 0) / 100,
                "high": message.get("high_price", 0) / 100,
                "low": message.get("low_price", 0) / 100,
                "close": message.get("close_price", 0) / 100,
                "last_quantity": message.get("last_traded_quantity", 0),
                "oi": message.get("open_interest", 0),
                "upper_circuit": message.get("upper_circuit_limit", 0) / 100,
                "lower_circuit": message.get("lower_circuit_limit", 0) / 100,
            }

            # Add depth data if available
            if "best_5_buy_data" in message and "best_5_sell_data" in message:
                result["depth"] = {
                    "buy": self._extract_depth_data(message, is_buy=True),
                    "sell": self._extract_depth_data(message, is_buy=False),
                }
            elif "depth_20_buy_data" in message and "depth_20_sell_data" in message:
                result["depth"] = {
                    "buy": self._extract_depth_data(message, is_buy=True),
                    "sell": self._extract_depth_data(message, is_buy=False),
                }

            return result
        else:
            return {}

    def _extract_depth_data(self, message, is_buy: bool) -> list[dict[str, Any]]:
        """
        Extract depth data from Angel's message format

        Args:
            message: The raw message containing depth data
            is_buy: Whether to extract buy or sell side

        Returns:
            List: List of depth levels with price, quantity, and orders
        """
        depth = []
        side_label = "Buy" if is_buy else "Sell"

        # Log the raw message structure to help debug
        self.logger.debug(f"Extracting {side_label} depth data from message: {message.keys()}")

        # Check for different possible depth data formats that Angel might send
        # Angel can send depth data in different formats depending on the request:
        # - depth_20_buy_data and depth_20_sell_data for 20 level depth
        # - best_5_buy_data and best_5_sell_data for 5 level depth
        # - For MCX, the format might be slightly different

        # First check for best_5 data (most common for MCX)
        best_5_key = "best_5_buy_data" if is_buy else "best_5_sell_data"
        if best_5_key in message and isinstance(message[best_5_key], list):
            depth_data = message.get(best_5_key, [])
            self.logger.debug(
                f"Found {side_label} depth data using {best_5_key}: {len(depth_data)} levels"
            )

            for level in depth_data:
                if isinstance(level, dict):
                    price = level.get("price", 0)
                    # Ensure price is properly scaled (divide by 100)
                    if price > 0:
                        price = price / 100

                    depth.append(
                        {
                            "price": price,
                            "quantity": level.get("quantity", 0),
                            "orders": level.get("no of orders", 0),
                        }
                    )

        # Then check for depth_20 data
        elif "depth_20_buy_data" in message and is_buy:
            depth_data = message.get("depth_20_buy_data", [])
            self.logger.debug(
                f"Found {side_label} depth data using depth_20_buy_data: {len(depth_data)} levels"
            )

            for level in depth_data:
                if isinstance(level, dict):
                    price = level.get("price", 0)
                    # Ensure price is properly scaled (divide by 100)
                    if price > 0:
                        price = price / 100

                    depth.append(
                        {
                            "price": price,
                            "quantity": level.get("quantity", 0),
                            "orders": level.get("no of orders", 0),
                        }
                    )

        elif "depth_20_sell_data" in message and not is_buy:
            depth_data = message.get("depth_20_sell_data", [])
            self.logger.debug(
                f"Found {side_label} depth data using depth_20_sell_data: {len(depth_data)} levels"
            )

            for level in depth_data:
                if isinstance(level, dict):
                    price = level.get("price", 0)
                    # Ensure price is properly scaled (divide by 100)
                    if price > 0:
                        price = price / 100

                    depth.append(
                        {
                            "price": price,
                            "quantity": level.get("quantity", 0),
                            "orders": level.get("no of orders", 0),
                        }
                    )

        # If no depth data found, return empty levels as fallback
        if not depth:
            self.logger.debug(
                f"No {side_label} depth data in message (expected for indices). Keys: {message.keys()}"
            )
            for i in range(5):  # Default to 5 empty levels
                depth.append({"price": 0.0, "quantity": 0, "orders": 0})
        else:
            # Log the depth data being returned for debugging
            self.logger.debug(f"{side_label} depth data found: {len(depth)} levels")
            if depth and depth[0]["price"] > 0:
                self.logger.debug(
                    f"{side_label} depth first level: Price={depth[0]['price']}, Qty={depth[0]['quantity']}"
                )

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
