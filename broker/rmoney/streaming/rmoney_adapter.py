import base64
import json
import os
import sys
import threading
import time
from typing import Any, Dict, List, Optional

from broker.rmoney.streaming.rmoney_websocket import RMoneyWebSocketClient
from database.auth_db import get_auth_token, get_feed_token
from database.token_db import get_token
from utils.logging import get_logger
from utils import runtime as _runtime

# Add parent directory to path to allow imports
sys.path.append(os.path.join(os.path.dirname(__file__), "../../../"))

from database.token_db import get_symbol
from websocket_proxy.base_adapter import BaseBrokerWebSocketAdapter
from websocket_proxy.mapping import SymbolMapper

from .rmoney_mapping import RMoneyCapabilityRegistry, RMoneyExchangeMapper

_real_threading = _runtime.original("threading")


class RMoneyWebSocketAdapter(BaseBrokerWebSocketAdapter):
    """RMoney XTS specific implementation of the WebSocket adapter"""

    BATCH_DELAY = 0.5

    def __init__(self):
        super().__init__()
        self.logger = get_logger("rmoney_websocket")
        self.ws_client = None
        self.user_id = None
        self.broker_name = "rmoney"
        self.reconnect_delay = 5  # Initial delay in seconds
        self.max_reconnect_delay = 60  # Maximum delay in seconds
        self.reconnect_attempts = 0
        self.max_reconnect_attempts = 10
        self.running = False
        self.lock = _real_threading.Lock()
        self._reconnect_worker_lock = _real_threading.Lock()
        self._reconnect_worker: threading.Thread | None = None
        self._stop_event = _real_threading.Event()  # Interruptible sleep for reconnect
        self.subscription_queue = {}
        self.batch_timer = None

        # Log the ZMQ port being used
        self.logger.info(f"RMoney XTS adapter initialized with ZMQ port: {self.zmq_port}")

    def initialize(
        self, broker_name: str, user_id: str, auth_data: dict[str, str] | None = None
    ) -> None:
        """
        Initialize connection with RMoney XTS WebSocket API

        Args:
            broker_name: Name of the broker (always 'rmoney' in this case)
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

            # For XTS, we need API key and secret, not just tokens
            # These should be stored in environment variables or config
            api_key = os.getenv("BROKER_API_KEY_MARKET")
            api_secret = os.getenv("BROKER_API_SECRET_MARKET")

            if not api_key or not api_secret:
                self.logger.error(
                    "Missing BROKER_API_KEY_MARKET or BROKER_API_SECRET_MARKET environment variables"
                )
                raise ValueError("Missing RMoney XTS API credentials in environment variables")

        else:
            # Use provided tokens
            auth_token = auth_data.get("auth_token")
            feed_token = auth_data.get("feed_token")
            api_key = auth_data.get("api_key", os.getenv("BROKER_API_KEY_MARKET"))
            api_secret = auth_data.get("api_secret", os.getenv("BROKER_API_SECRET_MARKET"))

            if not auth_token or not feed_token:
                self.logger.error("Missing required authentication data")
                raise ValueError("Missing required authentication data")

        if not api_key or not api_secret:
            self.logger.error("Missing BROKER_API_KEY_MARKET or BROKER_API_SECRET_MARKET credentials")
            raise ValueError("Missing RMoney XTS API credentials")

        self.logger.info("Using configured API key for RMoney XTS connection")

        # Close previous client if initialize() is called again
        if self.ws_client is not None:
            try:
                self.ws_client.close()
            except Exception:
                pass

        # Create RMoney XTS WebSocket client with API credentials
        self.ws_client = RMoneyWebSocketClient(
            api_key=api_key,
            api_secret=api_secret,
            user_id=user_id,  # Pass the user_id, client will get actual userID from login
        )

        # Set callbacks
        self.ws_client.on_open = self._on_open
        self.ws_client.on_data = self._on_data
        self.ws_client.on_error = self._on_error
        self.ws_client.on_close = self._on_close
        self.ws_client.on_message = self._on_message

        self.running = True

    def _is_index_token(self, token: str, exchange_segment: int) -> bool:
        """
        Check if a token represents an index based on well-known index tokens

        Args:
            token: The instrument token
            exchange_segment: The exchange segment code

        Returns:
            bool: True if the token is likely an index
        """
        # Well-known NSE index tokens (segment 1)
        nse_index_tokens = {
            "26000": "NIFTY",  # Nifty 50
            "26001": "BANKNIFTY",  # Bank Nifty
            "26008": "FINNIFTY",  # Fin Nifty
            "26037": "MIDCPNIFTY",  # Midcap Nifty
            # Add more NSE index tokens as needed
        }

        # Well-known BSE index tokens (segment 11)
        bse_index_tokens = {
            "1": "SENSEX",  # BSE Sensex
            "12": "BANKEX",  # BSE Bankex
            # Add more BSE index tokens as needed
        }

        if exchange_segment == 1 and token in nse_index_tokens:
            return True
        elif exchange_segment == 11 and token in bse_index_tokens:
            return True

        return False

    def _extract_client_id_from_token(self, feed_token: str, fallback_user_id: str) -> str:
        """
        Extract the actual client ID from the JWT feed token

        Args:
            feed_token: JWT token containing client information
            fallback_user_id: Fallback user ID if extraction fails

        Returns:
            str: Actual client ID from the token
        """
        try:
            # JWT tokens have format: header.payload.signature
            # We need to decode the payload (middle part)
            parts = feed_token.split(".")
            if len(parts) != 3:
                self.logger.warning("Invalid JWT token format, using fallback user ID")
                return fallback_user_id

            # Decode the payload (base64 encoded)
            payload = parts[1]
            # Add padding if needed
            padding = 4 - (len(payload) % 4)
            if padding != 4:
                payload += "=" * padding

            decoded_payload = base64.b64decode(payload)
            payload_json = json.loads(decoded_payload.decode("utf-8"))

            # Extract userID from the payload
            # From the log, it looks like: "userID": "1048131_856F2F2AF32542B762129"
            actual_user_id = payload_json.get("userID")
            if actual_user_id:
                self.logger.info(f"Extracted client ID from token: {actual_user_id}")
                return actual_user_id
            else:
                self.logger.warning("userID not found in token payload, using fallback")
                return fallback_user_id

        except Exception as e:
            self.logger.error(f"Error extracting client ID from token: {e}")
            self.logger.info(f"Using fallback user ID: {fallback_user_id}")
            return fallback_user_id

    def connect(self) -> None:
        """Establish connection to RMoney XTS WebSocket"""
        if not self.ws_client:
            self.logger.error("WebSocket client not initialized. Call initialize() first.")
            return

        # Reset stop event for fresh connection lifecycle
        self._stop_event.clear()
        self._start_reconnect_worker(trigger="connect")

    def _start_reconnect_worker(self, trigger: str) -> None:
        """Start a single reconnect worker thread if one is not already running."""
        with self._reconnect_worker_lock:
            if self._reconnect_worker and self._reconnect_worker.is_alive():
                self.logger.debug(
                    f"Reconnect worker already active; skipping duplicate trigger from {trigger}"
                )
                return

            self._reconnect_worker = _real_threading.Thread(
                target=self._connect_with_retry,
                daemon=True,
                name=f"rmoney-reconnect-{self.user_id or 'unknown'}",
            )
            self._reconnect_worker.start()

    def _connect_with_retry(self) -> None:
        """Connect to RMoney XTS WebSocket with retry logic"""
        while self.running and self.reconnect_attempts < self.max_reconnect_attempts:
            try:
                self.logger.info(
                    f"Connecting to RMoney XTS WebSocket (attempt {self.reconnect_attempts + 1})"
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
                # Use event-based wait so disconnect() can interrupt immediately
                if self._stop_event.wait(delay):
                    break  # Stop event was set — abort reconnect

        if self.reconnect_attempts >= self.max_reconnect_attempts:
            self.logger.error("Max reconnection attempts reached. Giving up.")

    def disconnect(self) -> None:
        """Disconnect from RMoney XTS WebSocket"""
        self.logger.info("*** DISCONNECT CALLED - Starting RMoney XTS disconnect process ***")

        # Set running to False to prevent reconnection attempts
        self.running = False
        self.reconnect_attempts = self.max_reconnect_attempts  # Prevent reconnection attempts
        # Wake up any sleeping reconnect worker immediately
        self._stop_event.set()
        with self.lock:
            if self.batch_timer is not None:
                self.batch_timer.cancel()
                self.batch_timer = None
            self.subscription_queue.clear()
        self.logger.info(
            "Set running=False and max reconnect attempts to prevent auto-reconnection"
        )

        # Full teardown of Socket.IO client + HTTP session
        if hasattr(self, "ws_client") and self.ws_client:
            try:
                self.logger.info("Closing Socket.IO client and HTTP session...")
                self.ws_client.close()
                self.logger.info("Socket.IO client close call completed")
            except Exception as e:
                self.logger.error(f"Error during Socket.IO close: {e}")
        else:
            self.logger.warning("No WebSocket client to disconnect")

        # Set connected flag to False
        self.connected = False
        self.logger.info("Set connected flag to False")

        # Clean up ZeroMQ resources
        self.logger.info("Starting cleanup of ZeroMQ resources...")
        self.cleanup_zmq()

        self.logger.info("*** DISCONNECT PROCESS COMPLETED ***")

    def cleanup_zmq(self) -> None:
        """Override cleanup_zmq to provide more detailed logging"""
        # Skip cleanup if using shared ZMQ (managed by ConnectionPool)
        if hasattr(self, "_uses_shared_zmq") and self._uses_shared_zmq:
            self.logger.debug("Skipping ZMQ cleanup - using shared publisher")
            return

        try:
            # Release the port from the bound ports set
            if hasattr(self, "zmq_port"):
                with BaseBrokerWebSocketAdapter._port_lock:
                    if self.zmq_port in BaseBrokerWebSocketAdapter._bound_ports:
                        BaseBrokerWebSocketAdapter._bound_ports.remove(self.zmq_port)
                        self.logger.info(f"Released port {self.zmq_port} from bound ports registry")

            # Close the socket
            if hasattr(self, "socket") and self.socket:
                self.socket.close(linger=0)  # Don't linger on close
                self.logger.info("ZeroMQ socket closed")

            # DO NOT terminate shared context - other instances may still need it
            # Context will be cleaned up when the process exits

            self.logger.info("RMoney XTS WebSocket cleanup completed successfully")
        except Exception as e:
            self.logger.exception(f"Error cleaning up ZeroMQ resources: {e}")

    def subscribe(
        self, symbol: str, exchange: str, mode: int = 2, depth_level: int = 5
    ) -> dict[str, Any]:
        """
        Subscribe to market data with RMoney XTS specific implementation

        Args:
            symbol: Trading symbol (e.g., 'RELIANCE')
            exchange: Exchange code (e.g., 'NSE', 'BSE', 'NFO')
            mode: Subscription mode - 1:LTP, 2:Quote, 3:Depth
            depth_level: Market depth level (5, 20)

        Returns:
            Dict: Response with status and error message if applicable
        """
        # Validate the mode
        if mode not in [1, 2, 3]:
            return self._create_error_response(
                "INVALID_MODE", f"Invalid mode {mode}. Must be 1 (LTP), 2 (Quote), or 3 (Depth)"
            )

        # If depth mode, check if supported depth level
        if mode == 3 and depth_level not in [5, 20]:
            return self._create_error_response(
                "INVALID_DEPTH", f"Invalid depth level {depth_level}. Must be 5 or 20"
            )

        # Map symbol to token using symbol mapper
        token_info = SymbolMapper.get_token_from_symbol(symbol, exchange)
        if not token_info:
            return self._create_error_response(
                "SYMBOL_NOT_FOUND", f"Symbol {symbol} not found for exchange {exchange}"
            )

        token = token_info["token"]
        brexchange = token_info["brexchange"]

        self.logger.debug(
            f"Token mapping result: symbol={symbol}, exchange={exchange} -> token={token}, brexchange={brexchange}"
        )

        # Check if the requested depth level is supported for this exchange
        is_fallback = False
        actual_depth = depth_level

        if mode == 3:  # Depth mode
            if not RMoneyCapabilityRegistry.is_depth_level_supported(exchange, depth_level):
                # If requested depth is not supported, use the highest available
                actual_depth = RMoneyCapabilityRegistry.get_fallback_depth_level(
                    exchange, depth_level
                )
                is_fallback = True

                self.logger.info(
                    f"Depth level {depth_level} not supported for {exchange}, "
                    f"using {actual_depth} instead"
                )

        # Log the input values for debugging
        self.logger.debug(
            f"Subscription input - symbol: {symbol}, exchange: {exchange}, brexchange: {brexchange}"
        )

        # Create instrument list for RMoney XTS API
        exchange_type = RMoneyExchangeMapper.get_exchange_type(brexchange)

        # Log the full mapping for debugging
        self.logger.debug("Exchange mapping details:")
        self.logger.debug(f"  - Input exchange: {exchange}")
        self.logger.debug(f"  - Brexchange from DB: {brexchange}")
        self.logger.debug(f"  - Mapped exchange type: {exchange_type}")
        self.logger.debug(f"  - Symbol: {symbol}")

        # Symphony/XTS spec expects numeric exchangeInstrumentID.
        # Keep string fallback for non-numeric identifiers.
        if token is None:
            token_value: int | str = ""
        else:
            token_str = str(token).strip()
            token_value = int(token_str) if token_str.isdigit() else token_str

        instruments = [{"exchangeSegment": exchange_type, "exchangeInstrumentID": token_value}]

        self.logger.debug(f"Final subscription request for {symbol}.{exchange}:")
        self.logger.debug(f"  - Exchange Segment: {exchange_type} (type: {type(exchange_type)})")
        self.logger.debug(f"  - Instrument ID: {token_value}")
        self.logger.debug(f"  - Full request: {instruments}")

        # Generate unique correlation ID that includes mode to prevent overwriting
        correlation_id = f"{symbol}_{exchange}_{mode}"
        if mode == 3:
            correlation_id = f"{correlation_id}_{depth_level}"

        # Store subscription for reconnection
        with self.lock:
            self.subscriptions[correlation_id] = {
                "symbol": symbol,
                "exchange": exchange,
                "brexchange": brexchange,
                "token": token,
                "mode": mode,
                "depth_level": depth_level,
                "actual_depth": actual_depth,
                "instruments": instruments,
                "is_fallback": is_fallback,
            }
            if self.connected and self.ws_client:
                self.subscription_queue[correlation_id] = self.subscriptions[correlation_id]
                self._start_batch_timer_locked()
            # Don't log the actual token value for security, but log its type and length
            token_info = (
                f"type={type(token_value)}, len={len(str(token_value))}, value={str(token_value)[:4]}...{str(token_value)[-4:]}"
                if token_value not in ("", None)
                else "None"
            )
            self.logger.debug(
                f"Stored subscription [{correlation_id}]: symbol={symbol}, exchange={exchange}, brexchange={brexchange}, token_info={token_info}, mode={mode}"
            )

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

    def _get_token(self, symbol: str, exchange: str) -> str | None:
        """Get token for a symbol from the database

        Args:
            symbol: Trading symbol (e.g., 'RELIANCE')
            exchange: Exchange code (e.g., 'NSE', 'BSE')

        Returns:
            str: Token for the symbol or None if not found
        """
        token_info = SymbolMapper.get_token_from_symbol(symbol, exchange)
        if token_info:
            return token_info["token"]
        return None

    def _get_exchange_segment(self, exchange: str) -> str:
        """Get exchange segment code for XTS API

        Args:
            exchange: Exchange code (e.g., 'NSE', 'BSE')

        Returns:
            str: Exchange segment code for XTS API
        """
        return RMoneyExchangeMapper.get_exchange_type(exchange)

    def unsubscribe(self, symbol: str, exchange: str, mode: int = 2) -> dict[str, Any]:
        """
        Unsubscribe from market data and disconnect from XTS server

        Args:
            symbol: Trading symbol
            exchange: Exchange code
            mode: Subscription mode

        Returns:
            Dict: Response with status
        """
        self.logger.info(f"Unsubscribing from {symbol} on {exchange} with mode {mode}")

        # Map symbol to token
        token_info = SymbolMapper.get_token_from_symbol(symbol, exchange)
        if not token_info:
            self.logger.error(f"Symbol {symbol} not found for exchange {exchange}")
            return self._create_error_response(
                "SYMBOL_NOT_FOUND", f"Symbol {symbol} not found for exchange {exchange}"
            )

        token = token_info["token"]
        brexchange = token_info["brexchange"]

        # Create instrument list for RMoney XTS API
        token_str = str(token).strip() if token is not None else ""
        token_value: int | str = int(token_str) if token_str.isdigit() else token_str
        instruments = [
            {
                "exchangeSegment": RMoneyExchangeMapper.get_exchange_type(brexchange),
                "exchangeInstrumentID": token_value,
            }
        ]

        # Generate correlation ID
        prefix = f"{symbol}_{exchange}_{mode}"
        removed = []
        needs_wire_unsubscribe = False
        with self.lock:
            matches = [
                (key, sub)
                for key, sub in self.subscriptions.items()
                if (key == prefix or key.startswith(prefix + "_"))
                and sub["symbol"] == symbol
                and sub["exchange"] == exchange
                and sub["mode"] == mode
            ]
            for key, sub in matches:
                removed.append((key, sub))
                self.subscriptions.pop(key, None)
                if self.subscription_queue.pop(key, None) is None:
                    needs_wire_unsubscribe = True
            if removed:
                self.logger.info(f"Removed {symbol}.{exchange} from subscription registry")

        # Unsubscribe if connected
        if needs_wire_unsubscribe and self.connected and self.ws_client:
            try:
                self.logger.info(
                    f"Sending unsubscribe request for {symbol}.{exchange} to XTS server"
                )
                unsubscribe_ok = self.ws_client.unsubscribe(
                    removed[0][0], mode, instruments
                )
                if unsubscribe_ok:
                    self.logger.info(
                        f"Successfully sent unsubscribe request for {symbol}.{exchange}"
                    )
                else:
                    self.logger.warning(
                        f"Unsubscribe may not be fully acknowledged for {symbol}.{exchange}"
                    )

                # Always disconnect and perform cleanup after unsubscription
                self.logger.info("Initiating disconnect and cleanup after unsubscription")
                self.disconnect()

                return self._create_success_response(
                    f"Unsubscribed from {symbol}.{exchange} and disconnected from XTS server",
                    symbol=symbol,
                    exchange=exchange,
                    mode=mode,
                )
            except Exception as e:
                self.logger.error(f"Error unsubscribing from {symbol}.{exchange}: {e}")
                return self._create_error_response("UNSUBSCRIPTION_ERROR", str(e))
        elif not removed:
            self.logger.warning("Not connected to XTS server, skipping unsubscribe request")

        return self._create_success_response(
            f"Unsubscribed from {symbol}.{exchange}", symbol=symbol, exchange=exchange, mode=mode
        )

    def _on_open(self, wsapp) -> None:
        """Callback when connection is established"""
        self.logger.info("Connected to RMoney XTS WebSocket")
        self.connected = True

        # Resubscribe to existing subscriptions if reconnecting
        self._resubscribe_all()

    def _resubscribe_all(self):
        """Queue saved subscriptions for mode-grouped reconnect batches."""
        with self.lock:
            self.subscription_queue.update(self.subscriptions)
            if self.subscription_queue:
                self._start_batch_timer_locked()

    def _start_batch_timer_locked(self) -> None:
        if self.batch_timer is not None and self.batch_timer.is_alive():
            return
        self.batch_timer = threading.Timer(
            self.BATCH_DELAY, self._process_batch_subscriptions
        )
        self.batch_timer.daemon = True
        self.batch_timer.start()

    def _process_batch_subscriptions(self) -> None:
        with self.lock:
            self.batch_timer = None
            if not self.connected or not self.ws_client or not self.subscription_queue:
                return
            queued = list(self.subscription_queue.items())
            self.subscription_queue.clear()

        mode_groups = {}
        for correlation_id, sub in queued:
            mode_groups.setdefault(sub["mode"], []).append((correlation_id, sub))

        for mode, subscriptions in mode_groups.items():
            batch_id = f"__openalgo_batch_{mode}"
            batch = []
            try:
                with self.lock:
                    batch = [
                        (correlation_id, sub)
                        for correlation_id, sub in subscriptions
                        if self.subscriptions.get(correlation_id) is sub
                    ]
                if not batch:
                    continue

                def is_still_subscribed(correlation_id: str) -> bool:
                    with self.lock:
                        return any(
                            current_id == correlation_id and self.subscriptions.get(current_id) is sub
                            for current_id, sub in batch
                        )

                self.ws_client.subscribe_batch(
                    batch_id,
                    mode,
                    [
                        (correlation_id, sub["instruments"])
                        for correlation_id, sub in batch
                    ],
                    should_subscribe=is_still_subscribed,
                )
                count = sum(len(sub["instruments"]) for _, sub in batch)
                self.logger.info(
                    f"Batch subscribed {count} RMoney instruments in mode {mode}"
                )
            except Exception as e:
                with self.lock:
                    for correlation_id, sub in batch:
                        if self.subscriptions.get(correlation_id) is sub:
                            self.subscription_queue[correlation_id] = sub
                    if self.subscription_queue:
                        self._start_batch_timer_locked()
                self.logger.error(f"Batch subscription failed for mode {mode}: {e}")

    def _on_error(self, wsapp, error) -> None:
        """Callback for WebSocket errors"""
        self.logger.error(f"RMoney XTS WebSocket error: {error}")

    def _on_close(self, wsapp) -> None:
        """Callback when connection is closed"""
        self.logger.info("RMoney XTS WebSocket connection closed")
        self.connected = False

        # Attempt to reconnect if we're still running
        if self.running:
            self._start_reconnect_worker(trigger="on_close")

    def _on_message(self, wsapp, message) -> None:
        """Callback for text messages from the WebSocket"""
        self.logger.debug(f"Received message: {message}")

    def _on_data(self, wsapp, message) -> None:
        """Callback for market data from the WebSocket"""
        try:
            self.logger.debug(f"RAW RMONEY DATA: Type: {type(message)}")

            # Handle different message types
            if isinstance(message, bytes):
                # Binary data - parse according to XTS protocol
                self._process_binary_data(message)
                return
            elif isinstance(message, dict):
                # JSON data
                self._process_json_data(message)
                return
            elif isinstance(message, str):
                # String data - try to parse as JSON
                try:
                    data = json.loads(message)
                    self._process_json_data(data)
                    return
                except json.JSONDecodeError:
                    self.logger.warning(f"Received non-JSON string message: {message[:100]}")
                    return

            self.logger.warning(f"Received unknown message type: {type(message)}")

        except Exception as e:
            self.logger.error(f"Error processing market data: {e}", exc_info=True)

    def _process_binary_data(self, data: bytes):
        """Process binary market data from XTS"""
        # This would need to be implemented based on XTS binary protocol specification
        self.logger.debug(f"Processing binary data of length: {len(data)}")
        # For now, log and return - actual implementation would parse the binary format

    def _process_json_data(self, data: dict):
        """Process JSON market data"""
        try:
            # Extract basic information (support multiple key variants)
            exchange_segment = data.get("ExchangeSegment", data.get("exchangeSegment"))
            exchange_instrument_id = data.get(
                "ExchangeInstrumentID",
                data.get("exchangeInstrumentID", data.get("exchangeInstrumentId")),
            )

            segment_name_to_code = {
                "NSECM": 1,
                "NSEFO": 2,
                "NSECD": 3,
                "BSECM": 11,
                "BSEFO": 12,
                "MCXFO": 51,
            }

            if isinstance(exchange_segment, str):
                exchange_segment_str = exchange_segment.strip().upper()
                if exchange_segment_str.isdigit():
                    exchange_segment = int(exchange_segment_str)
                else:
                    exchange_segment = segment_name_to_code.get(exchange_segment_str, exchange_segment)

            self.logger.debug(
                f"Processing market data: ExchangeSegment={exchange_segment}, ExchangeInstrumentID={exchange_instrument_id}"
            )

            # Create reverse mapping from ExchangeSegment to exchange code
            # Based on RMoney XTS API documentation:
            # "NSECM": 1, "NSEFO": 2, "NSECD": 3, "BSECM": 11, "BSEFO": 12, "MCXFO": 51
            segment_to_exchange = {
                1: "NSE",  # NSECM
                2: "NFO",  # NSEFO
                3: "CDS",  # NSECD
                11: "BSE",  # BSECM
                12: "BFO",  # BSEFO
                51: "MCX",  # MCXFO
            }

            # Get the exchange from segment
            exchange = segment_to_exchange.get(exchange_segment)
            if not exchange:
                self.logger.warning(f"Unknown ExchangeSegment: {exchange_segment}")
                return

            self.logger.debug(f"Mapped ExchangeSegment {exchange_segment} to exchange: {exchange}")

            # Check if this is an index token first
            token_str = str(exchange_instrument_id)
            symbol = None  # Initialize symbol to None

            # If it's a known index token, try the index exchange first
            if self._is_index_token(token_str, exchange_segment):
                if exchange_segment == 1:  # NSE segment
                    symbol = get_symbol(token_str, "NSE_INDEX")
                    if symbol:
                        exchange = "NSE_INDEX"
                        self.logger.debug(
                            f"Found index symbol {symbol} in NSE_INDEX for token {exchange_instrument_id}"
                        )
                elif exchange_segment == 11:  # BSE segment
                    symbol = get_symbol(token_str, "BSE_INDEX")
                    if symbol:
                        exchange = "BSE_INDEX"
                        self.logger.debug(
                            f"Found index symbol {symbol} in BSE_INDEX for token {exchange_instrument_id}"
                        )

            # If not found as index or not an index token, try regular exchange
            if not symbol:
                symbol = get_symbol(token_str, exchange)

            # If still not found on base exchange, try index exchange as fallback
            if not symbol:
                if exchange == "NSE" and not self._is_index_token(token_str, exchange_segment):
                    # Try NSE_INDEX for NSE segment as fallback
                    symbol = get_symbol(token_str, "NSE_INDEX")
                    if symbol:
                        exchange = "NSE_INDEX"
                        self.logger.debug(
                            f"Found symbol {symbol} in NSE_INDEX for token {exchange_instrument_id}"
                        )
                elif exchange == "BSE" and not self._is_index_token(token_str, exchange_segment):
                    # Try BSE_INDEX for BSE segment as fallback
                    symbol = get_symbol(token_str, "BSE_INDEX")
                    if symbol:
                        exchange = "BSE_INDEX"
                        self.logger.debug(
                            f"Found symbol {symbol} in BSE_INDEX for token {exchange_instrument_id}"
                        )

            if not symbol:
                self.logger.warning(
                    f"Could not find symbol for token {exchange_instrument_id} on exchange {exchange}"
                )
                return

            self.logger.debug(
                f"Found symbol: {symbol} for token {exchange_instrument_id} on exchange {exchange}"
            )

            # Resolve active requested modes for this symbol/exchange from adapter state.
            with self.lock:
                active_modes = [
                    sub.get("mode")
                    for sub in self.subscriptions.values()
                    if sub.get("symbol") == symbol and sub.get("exchange") == exchange
                ]

            # Determine mode based on MessageCode (support multiple key variants)
            message_code = data.get("MessageCode", data.get("messageCode", data.get("xtsMessageCode")))
            if isinstance(message_code, str) and message_code.strip().isdigit():
                message_code = int(message_code.strip())
            if message_code is None:
                # Fallback for touchline-like payloads without explicit code
                message_code = 1501

            if message_code == 1512:  # LTP
                mode = 1
                mode_str = "LTP"
            elif message_code == 1501:  # Touchline
                # Use requested subscription modes to avoid false mode upgrades.
                # If any active subscription asks for Quote/Depth, treat 1501 as Quote.
                if any(m in (2, 3) for m in active_modes):
                    mode = 2
                    mode_str = "QUOTE"
                elif any(m == 1 for m in active_modes):
                    mode = 1
                    mode_str = "LTP"
                else:
                    # Fallback when no active tracking entry is found.
                    has_quote_fields = any(
                        key in data
                        or (isinstance(data.get("Touchline"), dict) and key in data.get("Touchline", {}))
                        for key in ["Open", "High", "Low", "Close", "TotalTradedQuantity"]
                    )
                    mode = 2 if has_quote_fields else 1
                    mode_str = "QUOTE" if has_quote_fields else "LTP"
            elif message_code == 1502:  # Depth
                mode = 3
                mode_str = "DEPTH"
            else:
                self.logger.warning(f"Unknown MessageCode: {message_code}")
                return

            self.logger.debug(f"Determined mode {mode} ({mode_str}) from MessageCode {message_code}")

            # Check if symbol has active subscription(s). Avoid exact correlation-id checks,
            # since mode upgrades and depth-level suffixes can cause false negatives.
            if not active_modes:
                self.logger.warning(
                    f"No active subscription found for {symbol}.{exchange}, but publishing anyway"
                )

            # Create topic for ZeroMQ
            # Use standard topic format without broker prefix for WebSocket proxy routing
            topic = f"{exchange}_{symbol}_{mode_str}"

            # Normalize the data
            market_data = self._normalize_market_data(data, mode)

            # Add metadata
            market_data.update(
                {
                    "symbol": symbol,
                    "exchange": exchange,
                    "mode": mode,
                    "timestamp": int(time.time() * 1000),
                }
            )

            self.logger.debug(f"Publishing to topic: {topic}")

            # Publish to ZeroMQ
            self.publish_market_data(topic, market_data)
            self.logger.debug(f"Published to ZMQ - Topic: {topic}")

        except Exception as e:
            self.logger.error(f"Error processing JSON data: {e}", exc_info=True)

    def _normalize_market_data(self, message: dict[str, Any], mode: int) -> dict[str, Any]:
        """
        Normalize broker-specific data format to a common format

        Args:
            message: The raw message from the broker
            mode: Subscription mode

        Returns:
            Dict: Normalized market data
        """
        # Some payloads embed quote fields under "Touchline", others send flat keys.
        source = message.get("Touchline", message) if isinstance(message.get("Touchline"), dict) else message
        ltp = source.get("LastTradedPrice", 0)
        ltt = source.get("LastTradedTime", 0)
        volume = source.get("TotalTradedQuantity", 0)
        open_price = source.get("Open", 0)
        high = source.get("High", 0)
        low = source.get("Low", 0)
        close = source.get("Close", 0)
        ltq = source.get("LastTradedQunatity", source.get("LastTradedQuantity", 0))
        avg_price = source.get("AveragePrice", source.get("AverageTradedPrice", 0))
        total_buy_qty = source.get("TotalBuyQuantity", 0)
        total_sell_qty = source.get("TotalSellQuantity", 0)

        if mode == 1:  # LTP mode
            return {"ltp": ltp, "ltt": ltt, "ltq": ltq}
        elif mode == 2:  # Quote mode
            return {
                "ltp": ltp,
                "ltt": ltt,
                "volume": volume,
                "open": open_price,
                "high": high,
                "low": low,
                "close": close,
                "last_quantity": ltq,
                "average_price": avg_price,
                "total_buy_quantity": total_buy_qty,
                "total_sell_quantity": total_sell_qty,
            }
        elif mode == 3:  # Depth mode
            result = {
                "ltp": ltp,
                "ltt": ltt,
                "volume": volume,
                "open": open_price,
                "high": high,
                "low": low,
                "close": close,
                "oi": message.get("OpenInterest", 0),
                "upper_circuit": message.get("UpperCircuitLimit", 0),
                "lower_circuit": message.get("LowerCircuitLimit", 0),
            }

            # Add depth data if available
            # XTS sends depth data with different key patterns depending on format:
            # JSON mode: "Bids"/"Asks" or nested under "Touchline" with "BidInfo"/"AskInfo"
            bids = message.get("Bids", source.get("Bids", []))
            asks = message.get("Asks", source.get("Asks", []))

            # Fallback: XTS MarketDepth may use BidInfo/AskInfo
            if not bids:
                bids = message.get("BidInfo", source.get("BidInfo", []))
            if not asks:
                asks = message.get("AskInfo", source.get("AskInfo", []))

            if bids or asks:
                self.logger.debug(
                    f"Processing depth data - Bids count: {len(bids)}, Asks count: {len(asks)}"
                )

                result["depth"] = {
                    "buy": self._extract_depth_data(bids, is_buy=True),
                    "sell": self._extract_depth_data(asks, is_buy=False),
                }
            else:
                self.logger.debug(
                    f"No depth data found in message. Keys present: {list(message.keys())}"
                )

            return result
        else:
            return {}

    def _extract_depth_data(self, depth_list: list[dict], is_buy: bool) -> list[dict[str, Any]]:
        """
        Extract depth data from XTS message format

        Args:
            depth_list: List of depth levels
            is_buy: Whether this is buy or sell side

        Returns:
            List: List of depth levels with price, quantity, and orders
        """
        depth = []

        for level in depth_list:
            if isinstance(level, dict):
                # XTS uses 'Size' instead of 'Quantity' and 'TotalOrders' instead of 'OrderCount'
                depth.append(
                    {
                        "price": level.get("Price", 0),
                        "quantity": level.get("Size", 0),
                        "orders": level.get("TotalOrders", 0),
                    }
                )

        # Ensure we have at least 5 levels
        while len(depth) < 5:
            depth.append({"price": 0.0, "quantity": 0, "orders": 0})

        return depth[:20]  # Limit to maximum 20 levels
