"""
Dhan WebSocket Adapter for OpenAlgo
Manages the 5-level, 20-level and 200-level depth connections
"""

import json
import os
import sys
import threading
import time
from collections import defaultdict
from datetime import datetime
from datetime import time as dt_time
from typing import Any, Dict, List, Optional

from database.auth_db import get_auth_token
from database.token_db import get_token
from utils.logging import get_logger

# Add parent directory to path to allow imports
sys.path.append(os.path.join(os.path.dirname(__file__), "../../../"))

from websocket_proxy.base_adapter import BaseBrokerWebSocketAdapter
from websocket_proxy.mapping import SymbolMapper

from .dhan_depth200 import DhanDepth200WebSocket
from .dhan_mapping import DhanCapabilityRegistry, DhanExchangeMapper
from .dhan_websocket import DhanWebSocket


class DhanWebSocketAdapter(BaseBrokerWebSocketAdapter):
    """Dhan-specific implementation of the WebSocket adapter"""

    # A depth level can be asked for in the symbol itself ("TCS:200"), which is
    # the only way from the Python SDK. The suffixed symbol is a subscription of
    # its own, so it runs beside LTP, Quote or another depth of the plain symbol.
    DEPTH_SUFFIXES = {":20": 20, ":200": 200}

    # Subscription mode to Dhan packet type on the 5-level connection
    WIRE_MODES = {1: "TICKER", 2: "QUOTE", 3: "FULL"}

    # Seconds a new 200-level subscription may stay silent before it is moved
    # to 20-level depth
    DEPTH_200_FIRST_DATA_TIMEOUT = 30

    # Seconds the 5-level or 20-level connection is kept with no subscription.
    # Long enough that switching symbols or pages does not reconnect each time,
    # which Dhan answers with HTTP 429.
    IDLE_CONNECTION_TIMEOUT = 30

    # Open 200-level connections across all adapters: Dhan's connection limit
    # is per user, and the connection pool can hold several adapters.
    _clients_200depth: set = set()
    _clients_200depth_lock = threading.Lock()

    def __init__(self):
        super().__init__()
        self.logger = get_logger("dhan_websocket")
        self.user_id = None
        self.broker_name = "dhan"

        # Separate WebSocket clients for different depth levels
        self.ws_client_5depth = None
        self.ws_client_20depth = None

        # Track subscriptions by depth level
        self.subscriptions_5depth = {}
        self.subscriptions_20depth = {}
        # 200-level: one entry, and one connection ("client"), per symbol
        self.subscriptions_200depth = {}

        # Track 20-depth data accumulation
        self.depth_20_accumulator = {}

        # Previous-day close and OI per (exchange segment, security id), from
        # the Prev Close packet (code 6) Dhan sends once when an instrument is
        # subscribed. Quote/Full packets carry only today's Day Close, which
        # Dhan fills only after market close, so OpenAlgo's close comes from here.
        self.prev_close_data = {}

        # Fallback tracking for 20-depth subscriptions
        self.depth_20_fallbacks = {}  # Track which subscriptions have fallen back to 5-depth
        self.depth_20_timeouts = {}  # Track timeout for 20-depth subscriptions
        self.depth_20_data_received = {}  # Track when 20-depth data was last received

        # Fallback monitoring thread (will be started in initialize)
        self.fallback_monitor_thread = None

        # Connection management
        self.running = False
        self.lock = threading.Lock()
        self.reconnect_delay = 5
        self.max_reconnect_delay = 60
        self.reconnect_attempts = 0
        self.max_reconnect_attempts = 10

        # Batch subscription management
        self.subscription_queue = []
        self.batch_timer = None
        self.batch_delay = 0.5  # 500ms delay to collect more subscriptions in a batch

    def initialize(
        self, broker_name: str, user_id: str, auth_data: dict[str, str] | None = None
    ) -> None:
        """
        Initialize connection with Dhan WebSocket API

        Args:
            broker_name: Name of the broker (always 'dhan' in this case)
            user_id: Client ID/user ID
            auth_data: If provided, use these credentials instead of fetching from DB
        """
        self.user_id = user_id
        self.broker_name = broker_name

        # For Dhan, use credentials from .env file and database
        import os

        from dotenv import load_dotenv

        load_dotenv()

        # Get Dhan client_id from BROKER_API_KEY (format: client_id:::api_key)
        broker_api_key = os.getenv("BROKER_API_KEY")
        if broker_api_key and ":::" in broker_api_key:
            client_id = broker_api_key.split(":::")[0]
        else:
            client_id = broker_api_key or user_id

        # Get OAuth access token from database (NOT from BROKER_API_SECRET)
        # BROKER_API_SECRET is the OAuth app secret, not the access token
        if not auth_data:
            auth_token = get_auth_token(user_id, bypass_cache=True)
            if not auth_token:
                self.logger.error(f"No OAuth access token found in database for user {user_id}")
                raise ValueError(f"No OAuth access token found for user {user_id}")
        else:
            auth_token = auth_data.get("auth_token")
            if not auth_token:
                self.logger.error("Missing required authentication data")
                raise ValueError("Missing required authentication data")

        self.logger.debug(f"Using Dhan credentials - Client ID: {client_id}")

        # Store the client_id for later use
        self.client_id = client_id

        # Initialize 5-depth WebSocket client. Pass user_id so the client can
        # re-read a fresh access token from the database on reconnect (tokens
        # roll over daily at ~3 AM IST).
        self.ws_client_5depth = DhanWebSocket(
            client_id=client_id,  # Use the actual Dhan client ID
            access_token=auth_token,
            is_20_depth=False,
            user_id=user_id,
        )

        # Initialize 20-depth WebSocket client
        self.ws_client_20depth = DhanWebSocket(
            client_id=client_id,  # Use the actual Dhan client ID
            access_token=auth_token,
            is_20_depth=True,
            user_id=user_id,
        )

        # Set callbacks for 5-depth client
        self.ws_client_5depth.on_open = self._on_open_5depth
        self.ws_client_5depth.on_data = self._on_data_5depth
        self.ws_client_5depth.on_error = self._on_error_5depth
        self.ws_client_5depth.on_close = self._on_close_5depth

        # Set callbacks for 20-depth client
        self.ws_client_20depth.on_open = self._on_open_20depth
        self.ws_client_20depth.on_data = self._on_data_20depth
        self.ws_client_20depth.on_error = self._on_error_20depth
        self.ws_client_20depth.on_close = self._on_close_20depth

        self.running = True

        # Start fallback monitoring thread for 20-depth to 5-depth fallback
        self.start_fallback_monitor()

    def connect(self) -> None:
        """Make the adapter ready. No socket is opened here.

        Dhan has one endpoint per depth level (5, 20 and 200) and a limit on
        connections, so each is connected by the first subscription needing it.
        """
        if not self.ws_client_5depth:
            self.logger.error("WebSocket clients not initialized. Call initialize() first.")
            return

    @staticmethod
    def _ensure_connected(client) -> None:
        """Connect a client's endpoint if it is not already up or coming up.

        A client stopped by a fatal error (blocked, no data plan) stays down,
        so a run of subscribes cannot hammer an endpoint that refused us.
        """
        if not client or client.connected or client.running or client._fatal_error:
            return
        # The token may have rolled over since the client was built
        client._refresh_access_token()
        client.connect()

    def _close_idle_connections(self) -> None:
        """Close the 5-level and 20-level connections nothing has used for a while.

        A 200-level connection closes with its symbol, so it is never idle.
        """
        now = time.time()
        for client, subscriptions in (
            (self.ws_client_5depth, self.subscriptions_5depth),
            (self.ws_client_20depth, self.subscriptions_20depth),
        ):
            if not client or not client.connected:
                continue
            with self.lock:
                if subscriptions:
                    client.idle_since = None
                    continue
            if client.idle_since is None:
                client.idle_since = now
            elif now - client.idle_since >= self.IDLE_CONNECTION_TIMEOUT:
                client.idle_since = None
                self.logger.info("Closing an idle Dhan market data connection")
                client.disconnect()
                # A subscribe that arrived during the close saw it as still up
                with self.lock:
                    needed = bool(subscriptions)
                if needed and self.running:
                    self._ensure_connected(client)

    def _start_batch_timer(self):
        """Start a timer to coalesce queued subscriptions into a single grouped flush."""
        if self.batch_timer:
            self.batch_timer.cancel()

        self.batch_timer = threading.Timer(self.batch_delay, self._process_batch_subscriptions)
        self.batch_timer.start()

    def _process_batch_subscriptions(self):
        """Drain the queue and dispatch one subscribe call per (connection, dhan_mode)."""
        with self.lock:
            if not self.subscription_queue:
                return

            groups_5depth = defaultdict(list)
            instruments_20depth = []

            for item in self.subscription_queue:
                if item["use_20_depth"]:
                    instruments_20depth.append(item["instrument"])
                else:
                    groups_5depth[item["dhan_mode"]].append(item["instrument"])

            self.subscription_queue.clear()

        # Send 5-depth groups (one WS message per dhan_mode)
        if groups_5depth and self.ws_client_5depth and self.ws_client_5depth.connected:
            for dhan_mode, instruments in groups_5depth.items():
                try:
                    self.logger.info(
                        f"Batch subscribing {len(instruments)} instruments in {dhan_mode} mode (5-depth)"
                    )
                    self.ws_client_5depth.subscribe(instruments, dhan_mode)
                except Exception as e:
                    self.logger.error(f"Batch 5-depth subscription failed for {dhan_mode}: {e}")

        # Send 20-depth as a single batch
        if instruments_20depth and self.ws_client_20depth and self.ws_client_20depth.connected:
            try:
                self.logger.info(
                    f"Batch subscribing {len(instruments_20depth)} instruments in 20_DEPTH mode"
                )
                self.ws_client_20depth.subscribe(instruments_20depth, "20_DEPTH")
            except Exception as e:
                self.logger.error(f"Batch 20-depth subscription failed: {e}")

    def disconnect(self) -> None:
        """Disconnect from Dhan WebSocket endpoints with proper resource cleanup"""
        self.logger.debug("Starting Dhan adapter disconnect sequence...")
        self.running = False
        self.connected = False

        # Cancel any pending batch timer
        if self.batch_timer:
            self.batch_timer.cancel()
            self.batch_timer = None

        # Store references but clear them AFTER cleanup completes (not before).
        # Clearing before cleanup creates a window under eventlet where another
        # greenlet can see ws_client_5depth=None while the old connection is
        # still being torn down, causing reused adapters to silently drop subscribes.
        ws_5depth = self.ws_client_5depth
        ws_20depth = self.ws_client_20depth

        try:
            # Disconnect 5-depth WebSocket
            if ws_5depth:
                try:
                    ws_5depth.cleanup()
                    self.logger.debug("5-depth WebSocket disconnected and cleaned up")
                except Exception as e:
                    self.logger.debug(f"Error disconnecting 5-depth WebSocket: {e}")

            # Disconnect 20-depth WebSocket
            if ws_20depth:
                try:
                    ws_20depth.cleanup()
                    self.logger.debug("20-depth WebSocket disconnected and cleaned up")
                except Exception as e:
                    self.logger.debug(f"Error disconnecting 20-depth WebSocket: {e}")

            # Disconnect the 200-depth WebSockets
            self._close_all_200depth()

            # Stop fallback monitor thread
            self._stop_fallback_monitor_internal()

            # Clear WebSocket references AFTER cleanup is done
            self.ws_client_5depth = None
            self.ws_client_20depth = None

            # Clear all state for clean reconnection
            with self.lock:
                self.subscriptions_5depth.clear()
                self.subscriptions_20depth.clear()
                self.subscriptions.clear()
                self.depth_20_accumulator.clear()
                self.depth_20_timeouts.clear()
                self.depth_20_data_received.clear()
                self.depth_20_fallbacks.clear()
                self.subscription_queue.clear()
                # Dhan sends a fresh Prev Close packet on every subscribe, so a
                # value from this session must not stand in for it after a
                # reconnect.
                self.prev_close_data.clear()

            self.logger.debug("Dhan adapter state cleared")

        finally:
            # Always clean up ZeroMQ resources
            try:
                self.cleanup_zmq()
            except Exception as e:
                self.logger.warning(f"ZMQ cleanup error: {e}")

    @classmethod
    def _split_depth_suffix(cls, symbol: str) -> tuple[str, int | None]:
        """Split "TCS:200" into ("TCS", 200); a plain symbol gives (symbol, None)."""
        for suffix, level in cls.DEPTH_SUFFIXES.items():
            if symbol.endswith(suffix):
                return symbol[: -len(suffix)], level
        return symbol, None

    def subscribe(
        self, symbol: str, exchange: str, mode: int = 2, depth_level: int = 5
    ) -> dict[str, Any]:
        """
        Subscribe to market data with Dhan-specific implementation

        Args:
            symbol: Trading symbol (e.g., 'RELIANCE', or 'RELIANCE:20' / 'RELIANCE:200' for that depth)
            exchange: Exchange code (e.g., 'NSE', 'BSE', 'NFO')
            mode: Subscription mode - 1:LTP, 2:Quote, 3:Depth
            depth_level: Market depth level (5, 20 or 200)

        Returns:
            Dict: Response with status and error message if applicable
        """
        _, suffix_level = self._split_depth_suffix(symbol)
        return self._subscribe(symbol, exchange, mode, suffix_level or depth_level)

    def _subscribe(self, symbol: str, exchange: str, mode: int, depth_level: int) -> dict[str, Any]:
        """Subscribe at exactly depth_level, whatever suffix the symbol carries.

        The depth fallbacks call this, so "TCS:200" can be served 20 levels.
        """
        # Validate mode
        if mode not in [1, 2, 3]:
            return self._create_error_response(
                "INVALID_MODE", f"Invalid mode {mode}. Must be 1 (LTP), 2 (Quote), or 3 (Depth)"
            )

        original_symbol = symbol  # Keep original for ZeroMQ topic matching
        actual_symbol, _ = self._split_depth_suffix(symbol)

        # Map symbol to token (use actual symbol without suffix)
        self.logger.debug(f"Looking up token for {actual_symbol}.{exchange}")
        token_info = SymbolMapper.get_token_from_symbol(actual_symbol, exchange)
        if not token_info:
            self.logger.error(f"Token lookup failed for {actual_symbol}.{exchange}")
            return self._create_error_response(
                "SYMBOL_NOT_FOUND", f"Symbol {actual_symbol} not found for exchange {exchange}"
            )

        token = token_info["token"]
        brexchange = token_info["brexchange"]
        self.logger.debug(f"Token found: {token}, brexchange: {brexchange}")

        # Get Dhan exchange code
        dhan_exchange = DhanExchangeMapper.get_dhan_exchange(exchange)
        self.logger.debug(f"Dhan exchange mapping: {exchange} -> {dhan_exchange}")
        if not dhan_exchange:
            return self._create_error_response(
                "EXCHANGE_NOT_SUPPORTED", f"Exchange {exchange} not supported"
            )

        # Check depth level support based on exchange capabilities
        is_fallback = False
        actual_depth = depth_level

        if mode == 3:  # Depth mode
            # Check if requested depth level is supported for this exchange
            if not DhanCapabilityRegistry.is_depth_level_supported(exchange, depth_level):
                actual_depth = DhanCapabilityRegistry.get_fallback_depth_level(
                    exchange, depth_level
                )
                is_fallback = True
                self.logger.debug(
                    f"Depth level {depth_level} not supported for {exchange}, "
                    f"using {actual_depth} instead"
                )
            else:
                # Use the requested depth level (it's supported for this exchange)
                actual_depth = depth_level
                self.logger.debug(
                    f"Using {actual_depth}-level depth for {exchange}:{actual_symbol}"
                )

        # Prepare instrument info
        instrument = {"ExchangeSegment": dhan_exchange, "SecurityId": token}

        # 200-level depth runs on a connection of its own
        if mode == 3 and actual_depth == 200:
            if self._subscribe_200depth(original_symbol, exchange, token, instrument):
                return self._create_success_response(
                    "Subscription requested"
                    if not is_fallback
                    else f"Using depth level {actual_depth} instead of requested {depth_level}",
                    symbol=actual_symbol,
                    exchange=exchange,
                    mode=mode,
                    requested_depth=depth_level,
                    actual_depth=actual_depth,
                    is_fallback=is_fallback,
                )
            # Every 200-level connection is in use
            actual_depth = 20
            is_fallback = True

        # Map mode to Dhan subscription type
        dhan_mode_map = {
            1: "TICKER",  # LTP
            2: "QUOTE",  # Quote
            3: "FULL" if actual_depth == 5 else "20_DEPTH",  # Depth
        }
        dhan_mode = dhan_mode_map.get(mode)

        # Generate correlation ID (use original_symbol to match client's subscription)
        correlation_id = f"{original_symbol}_{exchange}_{mode}_{actual_depth}"

        self.logger.info(
            f"Subscribing to {actual_symbol}.{exchange} in mode {mode} (depth: {actual_depth}), token: {token}, dhan_exchange: {dhan_exchange}"
        )

        # Subscribe based on depth level
        if actual_depth == 20 and mode == 3:
            # Use 20-depth connection
            with self.lock:
                # Check subscription limit
                if (
                    len(self.subscriptions_20depth)
                    >= DhanCapabilityRegistry.MAX_SUBSCRIPTIONS_20_DEPTH
                ):
                    return self._create_error_response(
                        "SUBSCRIPTION_LIMIT",
                        f"Maximum {DhanCapabilityRegistry.MAX_SUBSCRIPTIONS_20_DEPTH} subscriptions allowed for 20-depth",
                    )

                self.subscriptions_20depth[correlation_id] = {
                    "symbol": original_symbol,  # Keep original for ZeroMQ topic matching
                    "actual_symbol": actual_symbol,  # Actual symbol for API calls
                    "exchange": exchange,
                    "dhan_exchange": dhan_exchange,
                    "token": token,
                    "mode": mode,
                    "depth_level": actual_depth,
                    "instrument": instrument,
                }

                # Set timeout for 20-depth fallback (30 seconds)
                self.depth_20_timeouts[correlation_id] = time.time() + 30
                # Reset data received timestamp
                self.depth_20_data_received[correlation_id] = time.time()

            self._ensure_connected(self.ws_client_20depth)

            # Queue for batch flush only when connection is up.
            # If not connected, _on_open_20depth resubscribes from subscriptions_20depth,
            # so enqueueing here would cause a double-subscribe once the timer fires.
            if self.ws_client_20depth and self.ws_client_20depth.connected:
                with self.lock:
                    self.subscription_queue.append(
                        {
                            "instrument": instrument,
                            "dhan_mode": "20_DEPTH",
                            "use_20_depth": True,
                        }
                    )
                    if len(self.subscription_queue) == 1:
                        self._start_batch_timer()
        else:
            # Use 5-depth connection
            with self.lock:
                # Check subscription limit
                if (
                    len(self.subscriptions_5depth)
                    >= DhanCapabilityRegistry.MAX_SUBSCRIPTIONS_5_DEPTH
                ):
                    return self._create_error_response(
                        "SUBSCRIPTION_LIMIT",
                        f"Maximum {DhanCapabilityRegistry.MAX_SUBSCRIPTIONS_5_DEPTH} subscriptions allowed",
                    )

                self.subscriptions_5depth[correlation_id] = {
                    "symbol": original_symbol,  # Keep original for ZeroMQ topic matching
                    "actual_symbol": actual_symbol,  # Actual symbol for API calls
                    "exchange": exchange,
                    "dhan_exchange": dhan_exchange,
                    "token": token,
                    "mode": mode,
                    "depth_level": actual_depth,
                    "instrument": instrument,
                }

            self._ensure_connected(self.ws_client_5depth)

            # Queue for batch flush only when connection is up.
            # If not connected, _on_open_5depth resubscribes from subscriptions_5depth,
            # so enqueueing here would cause a double-subscribe once the timer fires.
            if self.ws_client_5depth and self.ws_client_5depth.connected:
                with self.lock:
                    self.subscription_queue.append(
                        {
                            "instrument": instrument,
                            "dhan_mode": dhan_mode,
                            "use_20_depth": False,
                        }
                    )
                    if len(self.subscription_queue) == 1:
                        self._start_batch_timer()

        # Store in base class subscriptions for reconnection
        with self.lock:
            self.subscriptions[correlation_id] = {
                "symbol": original_symbol,  # Keep original for topic matching
                "actual_symbol": actual_symbol,
                "exchange": exchange,
                "mode": mode,
                "depth_level": actual_depth,
                "is_20_depth": (actual_depth == 20 and mode == 3),
            }

        return self._create_success_response(
            "Subscription requested"
            if not is_fallback
            else f"Using depth level {actual_depth} instead of requested {depth_level}",
            symbol=actual_symbol,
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
        # Map symbol to token. Tracking keeps the symbol as it was subscribed.
        actual_symbol, _ = self._split_depth_suffix(symbol)
        token_info = SymbolMapper.get_token_from_symbol(actual_symbol, exchange)
        if not token_info:
            return self._create_error_response(
                "SYMBOL_NOT_FOUND", f"Symbol {symbol} not found for exchange {exchange}"
            )

        token = token_info["token"]

        # Get Dhan exchange code
        dhan_exchange = DhanExchangeMapper.get_dhan_exchange(exchange)
        if not dhan_exchange:
            return self._create_error_response(
                "EXCHANGE_NOT_SUPPORTED", f"Exchange {exchange} not supported"
            )

        # Prepare instrument info
        instrument = {"ExchangeSegment": dhan_exchange, "SecurityId": token}

        # Remove from all possible subscriptions
        removed = False
        with self.lock:
            # Drop any pending queued subscribes for this instrument so a
            # quick subscribe -> unsubscribe before the batch timer fires
            # does not send a subscribe we would immediately have to cancel.
            # Dhan does support unsubscribe (codes 16/18/22/24 - see
            # DhanWebSocket.REQUEST_CODES), so this is an optimisation rather
            # than the only defence it used to be.
            self.subscription_queue = [
                item
                for item in self.subscription_queue
                if not (
                    item["instrument"]["ExchangeSegment"] == dhan_exchange
                    and item["instrument"]["SecurityId"] == token
                )
            ]

            # Check 5-depth subscriptions
            for depth in [5, 20, 200]:
                correlation_id = f"{symbol}_{exchange}_{mode}_{depth}"

                if correlation_id in self.subscriptions_5depth:
                    del self.subscriptions_5depth[correlation_id]
                    if self.ws_client_5depth:
                        self.ws_client_5depth.unsubscribe([instrument])
                        self._restore_shared_instrument(
                            self.ws_client_5depth, self.subscriptions_5depth, token, exchange
                        )
                    removed = True

                if correlation_id in self.subscriptions_20depth:
                    del self.subscriptions_20depth[correlation_id]
                    # Clean up fallback tracking
                    if correlation_id in self.depth_20_timeouts:
                        del self.depth_20_timeouts[correlation_id]
                    if correlation_id in self.depth_20_data_received:
                        del self.depth_20_data_received[correlation_id]
                    if correlation_id in self.depth_20_fallbacks:
                        del self.depth_20_fallbacks[correlation_id]
                    if self.ws_client_20depth:
                        self.ws_client_20depth.unsubscribe([instrument])
                        self._restore_shared_instrument(
                            self.ws_client_20depth, self.subscriptions_20depth, token, exchange
                        )
                    removed = True

                if correlation_id in self.subscriptions:
                    del self.subscriptions[correlation_id]

            entry_200depth = self.subscriptions_200depth.pop(
                f"{symbol}_{exchange}_{mode}_200", None
            )
            if entry_200depth:
                removed = True

            # Dhan unsubscribes the whole instrument, and sends a fresh Prev
            # Close packet on the next subscribe, so the stored value goes
            # once no subscription for the instrument is left.
            if removed and not any(
                sub["token"] == token and sub["exchange"] == exchange
                for subs in (self.subscriptions_5depth, self.subscriptions_20depth)
                for sub in subs.values()
            ):
                self.prev_close_data.pop(self._prev_close_key(exchange, token), None)

        # Outside the lock: closing waits for the connection's thread
        if entry_200depth:
            self._release_200depth(entry_200depth["client"])

        if removed:
            self.logger.info(f"Unubscribing to {symbol}.{exchange} in mode {mode}")
            return self._create_success_response(
                f"Unsubscribed from {symbol}.{exchange}",
                symbol=symbol,
                exchange=exchange,
                mode=mode,
            )
        else:
            return self._create_error_response(
                "NOT_SUBSCRIBED", f"Not subscribed to {symbol}.{exchange}"
            )

    def unsubscribe_all(self) -> dict[str, Any]:
        """
        Unsubscribe from all subscriptions without disconnecting.

        Clears all subscription tracking and sends unsubscribe messages to Dhan,
        but keeps the WebSocket connections alive so future subscribes work
        without needing to reconnect.

        Returns:
            Dict: Response with status
        """
        with self.lock:
            unsubscribed_count = (
                len(self.subscriptions_5depth)
                + len(self.subscriptions_20depth)
                + len(self.subscriptions_200depth)
            )

            # Collect instruments to unsubscribe from each connection
            instruments_5depth = []
            for sub in self.subscriptions_5depth.values():
                instruments_5depth.append(sub["instrument"])

            instruments_20depth = []
            for sub in self.subscriptions_20depth.values():
                instruments_20depth.append(sub["instrument"])

            # Clear all subscription tracking
            self.subscriptions_5depth.clear()
            self.subscriptions_20depth.clear()
            self.subscriptions.clear()
            self.depth_20_accumulator.clear()
            self.depth_20_timeouts.clear()
            self.depth_20_data_received.clear()
            self.depth_20_fallbacks.clear()
            self.prev_close_data.clear()
            # Drop any queued subscribes that haven't been flushed yet,
            # otherwise the batch timer would resurrect ghost subscriptions.
            self.subscription_queue.clear()

        # Send unsubscribe messages (outside lock to avoid deadlock)
        if instruments_5depth and self.ws_client_5depth:
            self.ws_client_5depth.unsubscribe(instruments_5depth)

        if instruments_20depth and self.ws_client_20depth:
            self.ws_client_20depth.unsubscribe(instruments_20depth)

        # A 200-level connection carries one symbol, so it closes with it
        self._close_all_200depth()

        self.logger.info(
            f"Dhan adapter unsubscribed from {unsubscribed_count} instruments (connections kept alive)"
        )

        return self._create_success_response(
            f"Unsubscribed from {unsubscribed_count} instruments",
            unsubscribed_count=unsubscribed_count,
        )

    # Callbacks for 5-depth connection
    def _on_open_5depth(self, ws):
        """Handle 5-depth connection open"""
        self.logger.debug("Connected to Dhan 5-depth WebSocket")
        self.connected = True

        # Resubscribe to existing subscriptions
        with self.lock:
            instruments_by_mode = defaultdict(list)

            for sub in self.subscriptions_5depth.values():
                mode = sub["mode"]
                dhan_mode = {1: "TICKER", 2: "QUOTE", 3: "FULL"}[mode]
                instruments_by_mode[dhan_mode].append(sub["instrument"])

            # Subscribe in batches by mode
            for dhan_mode, instruments in instruments_by_mode.items():
                try:
                    self.ws_client_5depth.subscribe(instruments, dhan_mode)
                    self.logger.debug(
                        f"Resubscribed to {len(instruments)} instruments in {dhan_mode} mode"
                    )
                except Exception as e:
                    self.logger.error(f"Error resubscribing: {e}")

    def _on_error_5depth(self, ws, error):
        """Handle 5-depth connection error"""
        self.logger.error(f"Dhan 5-depth WebSocket error: {error}")
        self._check_and_publish_fatal_error(ws, error, "5-depth")

    def _on_close_5depth(self, ws):
        """Handle 5-depth connection close"""
        self.logger.debug("Dhan 5-depth WebSocket connection closed")
        self.connected = False

    def _on_data_5depth(self, ws, data):
        """Handle data from 5-depth connection"""
        try:
            # Find matching subscription by token and exchange segment
            security_id = data.get("security_id")
            exchange_segment = data.get("exchange_segment")
            data_type = data.get("type")

            # Find the subscription that matches this token
            # First try exact match (token + exchange segment)
            subscription = None
            with self.lock:
                for sub in self.subscriptions_5depth.values():
                    expected_segment = DhanExchangeMapper.get_segment_from_exchange(sub["exchange"])

                    if sub["token"] == security_id and expected_segment == exchange_segment:
                        subscription = sub
                        self.logger.debug(f"Exact match found: {sub['symbol']}.{sub['exchange']}")
                        break

                # If no exact match, try token-only match (for flexibility)
                if not subscription:
                    for sub in self.subscriptions_5depth.values():
                        if sub["token"] == security_id:
                            subscription = sub
                            expected_segment = DhanExchangeMapper.get_segment_from_exchange(
                                sub["exchange"]
                            )
                            self.logger.debug(
                                f"Token-only match found: {sub['symbol']}.{sub['exchange']} (expected segment {expected_segment}, got {exchange_segment})"
                            )
                            break

                if subscription:
                    prev_key = self._prev_close_key(subscription["exchange"], subscription["token"])
                    if data_type == "prev_close":
                        # Sent once per subscribe: keep it for the quote and
                        # full payloads, nothing to publish on its own.
                        self.prev_close_data[prev_key] = {
                            "prev_close": data.get("prev_close"),
                            "prev_oi": data.get("prev_oi"),
                        }
                        return
                    prev = self.prev_close_data.get(prev_key)
                    names = self._names_of(
                        self.subscriptions_5depth, subscription["token"], subscription["exchange"]
                    )

            if not subscription:
                # self.logger.warning(f"Received data for unsubscribed token: {security_id}, segment: {exchange_segment}")
                return

            exchange = subscription["exchange"]

            # Normalize and publish data
            for symbol in names:
                market_data = self._normalize_5depth_data(data, symbol, exchange, prev)
                # Determine topic based on data type
                # Only publish modes the server understands (LTP, QUOTE, DEPTH)
                # OI and prev_close are Dhan-specific packet types already
                # included in full/quote data - skip them as standalone topics
                mode_map = {
                    "ticker": "LTP",
                    "quote": "QUOTE",
                    "full": "DEPTH",
                }

                mode_str = mode_map.get(data_type)
                if not mode_str:
                    # oi and prev_close packets don't map to server modes - skip
                    return

                topic = f"{exchange}_{symbol}_{mode_str}"

                self.publish_market_data(topic, market_data)

        except Exception as e:
            self.logger.error(f"Error processing 5-depth data: {e}", exc_info=True)

    # Callbacks for 20-depth connection
    def _on_open_20depth(self, ws):
        """Handle 20-depth connection open"""
        self.logger.debug("Connected to Dhan 20-depth WebSocket")

        # Resubscribe to existing subscriptions
        with self.lock:
            instruments = [sub["instrument"] for sub in self.subscriptions_20depth.values()]

            if instruments:
                try:
                    self.ws_client_20depth.subscribe(instruments, "20_DEPTH")
                    self.logger.debug(
                        f"Resubscribed to {len(instruments)} instruments for 20-depth"
                    )
                except Exception as e:
                    self.logger.error(f"Error resubscribing to 20-depth: {e}")

    def _on_error_20depth(self, ws, error):
        """Handle 20-depth connection error"""
        self.logger.error(f"Dhan 20-depth WebSocket error: {error}")
        self._check_and_publish_fatal_error(ws, error, "20-depth")

    def _on_close_20depth(self, ws):
        """Handle 20-depth connection close"""
        self.logger.debug("Dhan 20-depth WebSocket connection closed")

    def _on_data_20depth(self, ws, data):
        """Handle data from 20-depth connection"""
        try:
            # 20-depth data comes in two parts: bid and ask
            # We need to accumulate both before publishing
            security_id = data.get("security_id")
            side = data.get("side")

            if data.get("type") != "depth_20":
                return

            # Store in accumulator
            if security_id not in self.depth_20_accumulator:
                self.depth_20_accumulator[security_id] = {}

            self.depth_20_accumulator[security_id][side] = data.get("levels", [])

            # Check if we have both sides
            if (
                "buy" in self.depth_20_accumulator[security_id]
                and "sell" in self.depth_20_accumulator[security_id]
            ):
                # Find matching subscription by token and exchange segment
                exchange_segment = data.get("exchange_segment")

                # Find the subscription that matches this token and exchange segment
                subscription = None
                with self.lock:
                    for sub in self.subscriptions_20depth.values():
                        if (
                            sub["token"] == security_id
                            and DhanExchangeMapper.get_segment_from_exchange(sub["exchange"])
                            == exchange_segment
                        ):
                            subscription = sub
                            break
                    if subscription:
                        names = self._names_of(
                            self.subscriptions_20depth, security_id, subscription["exchange"]
                        )

                if not subscription:
                    # Debug level - this is expected during disconnect
                    self.logger.debug(
                        f"Received 20-depth data for unsubscribed token: {security_id}, segment: {exchange_segment}"
                    )
                    # Clear accumulator
                    del self.depth_20_accumulator[security_id]
                    return

                book = self.depth_20_accumulator.pop(security_id)
                exchange = subscription["exchange"]
                for symbol in names:
                    self.publish_market_data(
                        f"{exchange}_{symbol}_DEPTH",
                        {
                            "symbol": symbol,
                            "exchange": exchange,
                            "mode": 3,  # Depth mode
                            "timestamp": int(time.time() * 1000),
                            "depth": {"buy": book["buy"], "sell": book["sell"]},
                            "depth_level": 20,
                        },
                    )

                    # Update data received timestamp for fallback monitoring
                    correlation_id = f"{symbol}_{exchange}_3_20"
                    if correlation_id in self.depth_20_timeouts:
                        self.depth_20_data_received[correlation_id] = time.time()

        except Exception as e:
            self.logger.error(f"Error processing 20-depth data: {e}", exc_info=True)

    # 200-level depth: one connection per symbol
    def _subscribe_200depth(
        self, symbol: str, exchange: str, token: str, instrument: dict[str, str]
    ) -> bool:
        """Open a 200-level connection for one symbol.

        Returns False when every allowed 200-level connection is in use.
        """
        correlation_id = f"{symbol}_{exchange}_3_200"
        limit = DhanCapabilityRegistry.MAX_SUBSCRIPTIONS_200_DEPTH

        with self.lock:
            if correlation_id in self.subscriptions_200depth:
                return True

            with self._clients_200depth_lock:
                if len(self._clients_200depth) >= limit:
                    self.logger.warning(
                        f"All {limit} Dhan 200-level connections are in use, "
                        f"using 20-level depth for {symbol}.{exchange}"
                    )
                    return False
                client = DhanDepth200WebSocket(
                    client_id=self.client_id,
                    access_token=self.ws_client_5depth.access_token,
                    instrument=instrument,
                    user_id=self.user_id,
                )
                self._clients_200depth.add(client)

            client.on_data = lambda ws, book: self._on_data_200depth(symbol, exchange, book)
            self.subscriptions_200depth[correlation_id] = {
                "symbol": symbol,
                "exchange": exchange,
                "token": token,
                "client": client,
                "started": time.time(),
            }
            # Started under the lock (it only spawns a thread): the fallback
            # monitor takes a client that is not running for a dead one.
            self._ensure_connected(client)

        self.logger.info(f"Connecting Dhan 200-level depth for {symbol}.{exchange}")
        return True

    def _release_200depth(self, client) -> None:
        """Close a 200-level connection, then free its slot."""
        try:
            client.cleanup()
        except Exception as e:
            self.logger.debug(f"Error closing 200-depth WebSocket: {e}")
        finally:
            with self._clients_200depth_lock:
                self._clients_200depth.discard(client)

    def _close_all_200depth(self) -> None:
        """Close every 200-level connection this adapter holds."""
        with self.lock:
            entries = list(self.subscriptions_200depth.values())
            self.subscriptions_200depth.clear()
        for entry in entries:
            self._release_200depth(entry["client"])

    def _on_data_200depth(self, symbol: str, exchange: str, book: dict[str, Any]) -> None:
        """Publish a 200-level book on the standard DEPTH topic."""
        self.publish_market_data(
            f"{exchange}_{symbol}_DEPTH",
            {
                "symbol": symbol,
                "exchange": exchange,
                "mode": 3,
                "timestamp": int(time.time() * 1000),
                "depth": book,
                "depth_level": 200,
            },
        )

    def _check_200depth_fallbacks(self) -> None:
        """Move 200-level symbols that cannot be served to 20-level depth.

        That is a connection that has stopped for good (no Pro plan, too many
        connections, reconnects used up) or one that never delivered a book. A
        symbol that has delivered one is left alone while it is merely quiet.
        """
        now = time.time()
        with self.lock:
            failed = [
                entry
                for entry in self.subscriptions_200depth.values()
                if not entry["client"].running
                or (
                    not entry["client"].data_received
                    and now - entry["started"] > self.DEPTH_200_FIRST_DATA_TIMEOUT
                )
            ]
        for entry in failed:
            self._perform_fallback_to_20depth(entry)

    def _perform_fallback_to_20depth(self, entry: dict[str, Any]) -> None:
        """Replace one 200-level subscription with a 20-level one."""
        symbol, exchange = entry["symbol"], entry["exchange"]
        reason = entry["client"]._fatal_error_message or "no data received"
        self.logger.warning(
            f"200-level depth unavailable for {symbol}.{exchange} ({reason}), "
            f"falling back to 20-level depth"
        )

        # Register the replacement first, so an unsubscribe arriving meanwhile
        # always finds something to remove.
        result = self._subscribe(symbol, exchange, 3, 20)
        if result.get("status") != "success":
            result = self._subscribe(symbol, exchange, 3, 5)
        if result.get("status") != "success":
            self.logger.error(f"Depth fallback failed for {symbol}.{exchange}: {result}")

        correlation_id = f"{symbol}_{exchange}_3_200"
        with self.lock:
            still_wanted = self.subscriptions_200depth.get(correlation_id) is entry
            if still_wanted:
                del self.subscriptions_200depth[correlation_id]
        self._release_200depth(entry["client"])

        if not still_wanted:
            # Unsubscribed while falling back: undo the replacement
            self.unsubscribe(symbol, exchange, 3)

    @staticmethod
    def _names_of(subscriptions: dict, token: str, exchange: str) -> list[str]:
        """Symbols one instrument is subscribed under, such as TCS and TCS:200."""
        return list(
            dict.fromkeys(
                sub["symbol"]
                for sub in subscriptions.values()
                if sub["token"] == token and sub["exchange"] == exchange
            )
        )

    def _restore_shared_instrument(
        self, client, subscriptions: dict, token: str, exchange: str
    ) -> None:
        """Subscribe an instrument again if another symbol name still uses it.

        Dhan unsubscribes the instrument, not one of the names it is held under.
        """
        modes = [
            "20_DEPTH" if client is self.ws_client_20depth else self.WIRE_MODES[sub["mode"]]
            for sub in subscriptions.values()
            if sub["token"] == token and sub["exchange"] == exchange
        ]
        if not modes or not client.connected:
            return
        instrument = {
            "ExchangeSegment": DhanExchangeMapper.get_dhan_exchange(exchange),
            "SecurityId": token,
        }
        for wire_mode in dict.fromkeys(modes):
            client.subscribe([instrument], wire_mode)

    @staticmethod
    def _prev_close_key(exchange: str, token) -> tuple:
        """Key of the stored Prev Close data: (Dhan segment code, security id)."""
        return (DhanExchangeMapper.get_segment_from_exchange(exchange), str(token))

    def _normalize_5depth_data(
        self,
        data: dict[str, Any],
        symbol: str,
        exchange: str,
        prev: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Normalize 5-depth data to common format.

        ``prev`` is the stored Prev Close packet for the instrument, if one
        has arrived. OpenAlgo's ``close`` is the previous day's close, so it
        comes from there; when none has arrived yet ``close`` is left out
        rather than sent as 0. The packet's own Day Close (sent by Dhan only
        after market close) is published as ``day_close`` when nonzero.
        """
        data_type = data.get("type")

        base_data = {"symbol": symbol, "exchange": exchange, "timestamp": int(time.time() * 1000)}

        if data_type == "ticker":
            ltt = data.get("ltt", 0)
            base_data.update(
                {"mode": 1, "ltp": data.get("ltp", 0), "ltt": ltt, "last_trade_time": ltt}
            )

        elif data_type in ("quote", "full"):
            ltt = data.get("ltt", 0)
            base_data.update(
                {
                    "mode": 2 if data_type == "quote" else 3,
                    "ltp": data.get("ltp", 0),
                    "ltt": ltt,
                    "last_trade_time": ltt,
                    "volume": data.get("volume", 0),
                    "open": data.get("open", 0),
                    "high": data.get("high", 0),
                    "low": data.get("low", 0),
                    "last_quantity": data.get("ltq", 0),
                    "average_price": data.get("atp", 0),
                    "total_buy_quantity": data.get("total_buy_quantity", 0),
                    "total_sell_quantity": data.get("total_sell_quantity", 0),
                }
            )
            if prev is not None and prev.get("prev_close") is not None:
                base_data["close"] = prev["prev_close"]
            day_close = data.get("close")
            if day_close:
                base_data["day_close"] = day_close

            if data_type == "full":
                base_data.update(
                    {
                        "oi": data.get("oi", 0),
                        "oi_high": data.get("oi_high", 0),
                        "oi_low": data.get("oi_low", 0),
                        "depth": data.get("depth", {"buy": [], "sell": []}),
                        "depth_level": 5,
                    }
                )
                if prev is not None and prev.get("prev_oi") is not None:
                    base_data["prev_oi"] = prev["prev_oi"]

        elif data_type == "oi":
            base_data.update({"oi": data.get("oi", 0)})

        return base_data

    def start_fallback_monitor(self):
        """Start the fallback monitoring thread"""
        # Only start if running is True and thread is not already active
        if getattr(self, "running", False) and (
            self.fallback_monitor_thread is None or not self.fallback_monitor_thread.is_alive()
        ):
            self.fallback_monitor_thread = threading.Thread(
                target=self._fallback_monitor_loop, daemon=True
            )
            self.fallback_monitor_thread.start()
            self.logger.debug("Started fallback monitor thread")

    def stop_fallback_monitor(self):
        """Stop the fallback monitoring thread (also stops the adapter)"""
        self.running = False
        self._stop_fallback_monitor_internal()

    def _stop_fallback_monitor_internal(self):
        """Internal method to stop fallback monitor without affecting running flag"""
        if self.fallback_monitor_thread and self.fallback_monitor_thread.is_alive():
            try:
                self.fallback_monitor_thread.join(timeout=2)
            except Exception:
                # Catches eventlet.timeout.Timeout on Linux/Gunicorn
                pass
            if self.fallback_monitor_thread and self.fallback_monitor_thread.is_alive():
                self.logger.debug("Fallback monitor thread timeout - will be orphaned (daemon)")
            else:
                self.logger.debug("Fallback monitor thread stopped")
        self.fallback_monitor_thread = None  # Clear thread reference

    def _fallback_monitor_loop(self):
        """Step 200-depth down to 20-depth, and 20-depth to 5-depth, if no data arrives"""
        while getattr(self, "running", False):
            try:
                current_time = time.time()
                fallback_candidates = []

                with self.lock:
                    # Check for timed-out 20-depth subscriptions
                    for correlation_id, timeout_time in list(self.depth_20_timeouts.items()):
                        if (
                            current_time > timeout_time
                            and correlation_id not in self.depth_20_fallbacks
                        ):
                            # Check if we've received any data since the subscription
                            last_data_time = self.depth_20_data_received.get(correlation_id, 0)
                            time_since_data = current_time - last_data_time

                            if time_since_data > 30:  # 30 seconds without data
                                fallback_candidates.append(correlation_id)

                # Process fallbacks outside the lock to avoid deadlocks
                for correlation_id in fallback_candidates:
                    self._perform_fallback_to_5depth(correlation_id)

                self._check_200depth_fallbacks()
                self._close_idle_connections()

                # Sleep for 5 seconds before next check
                time.sleep(5)

            except Exception as e:
                self.logger.error(f"Error in fallback monitor loop: {e}", exc_info=True)
                time.sleep(5)

    def _perform_fallback_to_5depth(self, correlation_id):
        """Perform automatic fallback from 20-depth to 5-depth"""
        try:
            with self.lock:
                # Check if this subscription still exists and hasn't already fallen back
                if (
                    correlation_id not in self.subscriptions_20depth
                    or correlation_id in self.depth_20_fallbacks
                ):
                    return

                subscription = self.subscriptions_20depth[correlation_id]
                symbol = subscription["symbol"]
                exchange = subscription["exchange"]

                self.logger.warning(
                    f"20-depth timeout for {symbol}.{exchange}, falling back to 5-depth"
                )

                # Mark as fallen back
                self.depth_20_fallbacks[correlation_id] = time.time()

                # Remove from 20-depth subscriptions and timeouts
                del self.subscriptions_20depth[correlation_id]
                if correlation_id in self.depth_20_timeouts:
                    del self.depth_20_timeouts[correlation_id]
                if correlation_id in self.depth_20_data_received:
                    del self.depth_20_data_received[correlation_id]

                # Create new 5-depth subscription
                correlation_id_5depth = f"{symbol}_{exchange}_3_5"

                self.subscriptions_5depth[correlation_id_5depth] = {
                    "symbol": symbol,
                    "exchange": exchange,
                    "dhan_exchange": subscription["dhan_exchange"],
                    "token": subscription["token"],
                    "mode": subscription["mode"],
                    "depth_level": 5,  # Fallback to 5-depth
                    "instrument": subscription["instrument"],
                }

                # Update base subscriptions
                if correlation_id in self.subscriptions:
                    self.subscriptions[correlation_id_5depth] = self.subscriptions[
                        correlation_id
                    ].copy()
                    self.subscriptions[correlation_id_5depth]["depth_level"] = 5
                    self.subscriptions[correlation_id_5depth]["is_20_depth"] = False
                    del self.subscriptions[correlation_id]

            # Subscribe to 5-depth. If the endpoint is not up yet, _on_open_5depth
            # subscribes it from subscriptions_5depth.
            self._ensure_connected(self.ws_client_5depth)
            if self.ws_client_5depth and self.ws_client_5depth.connected:
                try:
                    self.ws_client_5depth.subscribe([subscription["instrument"]], "FULL")
                    self.logger.debug(f"Successfully subscribed to 5-depth for {symbol}.{exchange}")
                except Exception as e:
                    self.logger.error(
                        f"Error subscribing to 5-depth for fallback {symbol}.{exchange}: {e}"
                    )

        except Exception as e:
            self.logger.error(f"Error performing fallback for {correlation_id}: {e}", exc_info=True)

    def _check_and_publish_fatal_error(self, ws, error, connection_type: str):
        """
        Check if a WebSocket error is fatal (e.g., 429 Too Many Requests due to
        expired data subscription) and log a clear message. Reconnection is already
        stopped by the DhanWebSocket class when a fatal error is detected.
        """
        ws_client = None
        if connection_type == "5-depth":
            ws_client = self.ws_client_5depth
        elif connection_type == "20-depth":
            ws_client = self.ws_client_20depth

        if ws_client and ws_client._fatal_error:
            error_message = ws_client._fatal_error_message or str(error)
            self.logger.error(
                f"[DATA SUBSCRIPTION] Dhan {connection_type} WebSocket stopped: {error_message}"
            )

    def cleanup(self) -> None:
        """
        Full cleanup of all resources. Call this when completely done with the adapter.
        """
        self.logger.info("Running full cleanup of Dhan adapter...")

        try:
            # Disconnect handles all cleanup
            self.disconnect()
        except Exception as e:
            self.logger.error(f"Error during cleanup disconnect: {e}")
            # Force cleanup even if disconnect fails
            try:
                self._stop_fallback_monitor_internal()
            except Exception:
                pass
            try:
                self.cleanup_zmq()
            except Exception:
                pass

        # Clear all references
        self.ws_client_5depth = None
        self.ws_client_20depth = None
        self.fallback_monitor_thread = None

        self.logger.info("Dhan adapter cleanup completed")

    def __del__(self):
        """Destructor to ensure resources are cleaned up"""
        try:
            # During garbage collection, logger may not be available
            if hasattr(self, "running") and self.running:
                self.running = False

            # Try to clean up WebSocket clients
            if hasattr(self, "ws_client_5depth") and self.ws_client_5depth:
                try:
                    self.ws_client_5depth.disconnect()
                except Exception:
                    pass
                self.ws_client_5depth = None

            if hasattr(self, "ws_client_20depth") and self.ws_client_20depth:
                try:
                    self.ws_client_20depth.disconnect()
                except Exception:
                    pass
                self.ws_client_20depth = None

            if hasattr(self, "subscriptions_200depth"):
                self._close_all_200depth()

            # Try to clean up ZMQ
            try:
                self.cleanup_zmq()
            except Exception:
                pass
        except Exception:
            pass  # Ignore all errors during destruction
