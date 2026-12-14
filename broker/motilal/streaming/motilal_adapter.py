"""
Motilal Oswal WebSocket adapter for OpenAlgo streaming proxy.

This adapter integrates Motilal Oswal's WebSocket client with OpenAlgo's
WebSocket proxy infrastructure to provide standardized market data streaming.
"""

import json
import os
import sys
import threading
import time
from typing import Any, Dict, List, Optional

# Add parent directory to path to allow imports
sys.path.append(os.path.join(os.path.dirname(__file__), "../../../"))

from broker.motilal.api.motilal_websocket import MotilalWebSocket
from database.auth_db import get_auth_token, get_user_id
from utils.logging import get_logger
from websocket_proxy.base_adapter import BaseBrokerWebSocketAdapter
from websocket_proxy.mapping import SymbolMapper

from .motilal_mapping import MotilalCapabilityRegistry, MotilalExchangeMapper


class MotilalWebSocketAdapter(BaseBrokerWebSocketAdapter):
    """Motilal Oswal-specific implementation of the WebSocket adapter"""

    def __init__(self):
        super().__init__()
        self.logger = get_logger("motilal_websocket")
        self.ws_client = None
        self.user_id = None
        self.broker_name = "motilal"
        self.reconnect_delay = 5  # Initial delay in seconds
        self.max_reconnect_delay = 60  # Maximum delay in seconds
        self.reconnect_attempts = 0
        self.max_reconnect_attempts = 10
        self.running = False
        self.lock = threading.Lock()
        self._data_poll_thread = None
        self._stop_poll = threading.Event()
        # Adapter-level connect-with-retry thread; tracked so disconnect() can
        # join it instead of leaving an orphan in-flight retry loop.
        self._connect_thread = None

    def initialize(
        self, broker_name: str, user_id: str, auth_data: dict[str, str] | None = None
    ) -> None:
        """
        Initialize connection with Motilal Oswal WebSocket API

        Args:
            broker_name: Name of the broker (always 'motilal' in this case)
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
            # App API key from the environment (BROKER_API_KEY), matching the
            # standard OpenAlgo naming used by every other broker.
            api_key = os.getenv("BROKER_API_KEY")

            if not auth_token:
                self.logger.error(f"No authentication token found for user {user_id}")
                raise ValueError(f"No authentication token found for user {user_id}")

            if not api_key:
                self.logger.error("BROKER_API_KEY environment variable not set")
                raise ValueError("BROKER_API_KEY environment variable not set")
        else:
            # Use provided tokens
            auth_token = auth_data.get("auth_token")
            api_key = auth_data.get("api_key")

            if not auth_token or not api_key:
                self.logger.error("Missing required authentication data")
                raise ValueError("Missing required authentication data")

        # Create MotilalWebSocket instance. Pass a token_provider so the client
        # re-reads a fresh auth token from the database before each reconnect
        # attempt; Indian broker tokens roll over daily (~3 AM IST) and the
        # construction-time token is dead after rollover.
        # The feed authenticates with the Motilal client code, not the OpenAlgo
        # username. brlogin persists it as the auth record's user_id at login.
        client_code = get_user_id(user_id) or user_id
        if client_code != user_id:
            self.logger.debug(f"Using Motilal client code {client_code} for the feed")
        else:
            self.logger.warning(
                "No stored Motilal client code for %s; falling back to the OpenAlgo "
                "username for the feed handshake. Re-login to store it.",
                user_id,
            )

        self.ws_client = MotilalWebSocket(
            client_id=client_code,
            auth_token=auth_token,
            api_key=api_key,
            use_uat=False,  # Use production environment
            token_provider=self._get_fresh_auth_token,
        )

        self.running = True
        self.logger.debug(f"Motilal WebSocket adapter initialized for user {user_id}")

    def _get_fresh_auth_token(self) -> str | None:
        """
        Re-read a fresh auth token from the database for the current user.

        Used as the token_provider for MotilalWebSocket so reconnects after the
        daily token rollover (~3 AM IST) pick up a live token instead of the dead
        construction-time one. Returns None on failure so the client keeps its
        existing token.
        """
        if not self.user_id:
            return None
        try:
            return get_auth_token(self.user_id, bypass_cache=True)
        except Exception as e:
            self.logger.warning(f"Failed to re-read fresh Motilal auth token: {e}")
            return None

    def connect(self) -> None:
        """Establish connection to Motilal WebSocket"""
        if not self.ws_client:
            self.logger.error("WebSocket client not initialized. Call initialize() first.")
            return

        if self._connect_thread and self._connect_thread.is_alive():
            self.logger.debug("Motilal adapter connect thread already running")
            return

        # Clear _stop_poll so a fresh connect after a previous disconnect()
        # doesn't short-circuit immediately on its first wait().
        self._stop_poll.clear()
        self._connect_thread = threading.Thread(target=self._connect_with_retry, daemon=True)
        self._connect_thread.start()

    def _connect_with_retry(self) -> None:
        """Connect to Motilal WebSocket with retry logic"""
        while self.running and self.reconnect_attempts < self.max_reconnect_attempts:
            try:
                self.logger.debug(
                    f"Connecting to Motilal WebSocket (attempt {self.reconnect_attempts + 1})"
                )
                self.ws_client.connect()

                # Wait a bit for connection to establish, but bail out
                # immediately if disconnect() fires _stop_poll.
                if self._stop_poll.wait(timeout=2):
                    return

                if self.ws_client.is_websocket_connected():
                    self.connected = True
                    self.reconnect_attempts = 0  # Reset attempts on successful connection
                    self.logger.info("Successfully connected to Motilal WebSocket")

                    # Start data polling thread
                    self._start_data_polling()

                    # Resubscribe to existing subscriptions
                    self._resubscribe_all()
                    break
                else:
                    raise Exception("Connection established but not receiving data")

            except Exception as e:
                self.reconnect_attempts += 1
                delay = min(
                    self.reconnect_delay * (2**self.reconnect_attempts), self.max_reconnect_delay
                )
                self.logger.error(f"Connection failed: {e}. Retrying in {delay} seconds...")
                # Backoff sleep that exits early on shutdown.
                if self._stop_poll.wait(timeout=delay):
                    return

        if self.reconnect_attempts >= self.max_reconnect_attempts:
            self.logger.error("Max reconnection attempts reached. Giving up.")

    def disconnect(self) -> None:
        """Disconnect from Motilal WebSocket"""
        self.running = False
        self._stop_poll.set()

        # Stop data polling thread
        if self._data_poll_thread and self._data_poll_thread.is_alive():
            self._data_poll_thread.join(timeout=2)
        self._data_poll_thread = None

        # Join the adapter-level connect-with-retry thread. _stop_poll is set
        # above, so any in-flight backoff exits immediately. Skip if we are
        # being called from within that thread to avoid a self-join deadlock.
        if (
            self._connect_thread
            and self._connect_thread.is_alive()
            and self._connect_thread is not threading.current_thread()
        ):
            self._connect_thread.join(timeout=5)
            if self._connect_thread.is_alive():
                self.logger.warning(
                    "Motilal adapter connect thread did not exit within 5s"
                )
        self._connect_thread = None

        if hasattr(self, "ws_client") and self.ws_client:
            self.ws_client.disconnect()

        # Clean up ZeroMQ resources
        self.cleanup_zmq()
        self.logger.info("Motilal WebSocket disconnected")

    def subscribe(
        self, symbol: str, exchange: str, mode: int = 2, depth_level: int = 5
    ) -> dict[str, Any]:
        """
        Subscribe to market data with Motilal-specific implementation

        Args:
            symbol: Trading symbol (e.g., 'RELIANCE')
            exchange: Exchange code (e.g., 'NSE', 'BSE', 'NFO')
            mode: Subscription mode - 1:LTP, 2:Quote, 3:Depth
            depth_level: Market depth level (only 5 supported)

        Returns:
            Dict: Response with status and error message if applicable
        """
        # Validate mode
        if mode not in [1, 2, 3]:
            return self._create_error_response(
                "INVALID_MODE", f"Invalid mode {mode}. Must be 1 (LTP), 2 (Quote), or 3 (Depth)"
            )

        # If depth mode, check if supported depth level
        if mode == 3 and depth_level not in [5]:
            return self._create_error_response(
                "INVALID_DEPTH",
                f"Invalid depth level {depth_level}. Motilal only supports 5-level depth",
            )

        # Map symbol to token using symbol mapper
        token_info = SymbolMapper.get_token_from_symbol(symbol, exchange)
        if not token_info:
            return self._create_error_response(
                "SYMBOL_NOT_FOUND", f"Symbol {symbol} not found for exchange {exchange}"
            )

        token = token_info["token"]
        brexchange = token_info["brexchange"]

        # Get Motilal-specific exchange type
        motilal_exchange = MotilalExchangeMapper.get_exchange_type(brexchange)
        exchange_segment = MotilalCapabilityRegistry.get_exchange_segment(exchange)

        # Check if the requested depth level is supported for this exchange
        is_fallback = False
        actual_depth = depth_level

        if mode == 3:  # Depth mode
            if not MotilalCapabilityRegistry.is_depth_level_supported(exchange, depth_level):
                # If requested depth is not supported, use the highest available
                actual_depth = MotilalCapabilityRegistry.get_fallback_depth_level(
                    exchange, depth_level
                )
                is_fallback = True

                self.logger.debug(
                    f"Depth level {depth_level} not supported for {exchange}, "
                    f"using {actual_depth} instead"
                )

        # Generate unique correlation ID that includes mode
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
                "motilal_exchange": motilal_exchange,
                "exchange_segment": exchange_segment,
                "is_fallback": is_fallback,
            }

        # Subscribe if connected
        if self.connected and self.ws_client:
            try:
                # Register scrip with Motilal WebSocket
                success = self.ws_client.register_scrip(
                    exchange=motilal_exchange,
                    exchange_type=exchange_segment,
                    scrip_code=int(token),
                    symbol=symbol,
                )

                if not success:
                    return self._create_error_response(
                        "SUBSCRIPTION_ERROR", f"Failed to register scrip {symbol}"
                    )

                self.logger.debug(
                    f"Subscribed to {symbol}.{exchange} (token: {token}, mode: {mode})"
                )

            except Exception as e:
                self.logger.error(f"Error subscribing to {symbol}.{exchange}: {e}")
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

    def unsubscribe(
        self, symbol: str, exchange: str, mode: int = 2, depth_level: int = 5
    ) -> dict[str, Any]:
        """
        Unsubscribe from market data

        Args:
            symbol: Trading symbol
            exchange: Exchange code
            mode: Subscription mode
            depth_level: Market depth level (used to match correlation ID for depth subscriptions)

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

        # Get Motilal-specific exchange type
        motilal_exchange = MotilalExchangeMapper.get_exchange_type(brexchange)
        exchange_segment = MotilalCapabilityRegistry.get_exchange_segment(exchange)

        # Generate correlation ID (must match the one used in subscribe)
        correlation_id = f"{symbol}_{exchange}_{mode}"
        if mode == 3:
            correlation_id = f"{correlation_id}_{depth_level}"

        # Remove from subscriptions
        with self.lock:
            if correlation_id in self.subscriptions:
                del self.subscriptions[correlation_id]

        # Unsubscribe if connected
        if self.connected and self.ws_client:
            try:
                # Unregister scrip with Motilal WebSocket
                success = self.ws_client.unregister_scrip(
                    exchange=motilal_exchange, exchange_type=exchange_segment, scrip_code=int(token)
                )

                if not success:
                    return self._create_error_response(
                        "UNSUBSCRIPTION_ERROR", f"Failed to unregister scrip {symbol}"
                    )

            except Exception as e:
                self.logger.error(f"Error unsubscribing from {symbol}.{exchange}: {e}")
                return self._create_error_response("UNSUBSCRIPTION_ERROR", str(e))

        return self._create_success_response(
            f"Unsubscribed from {symbol}.{exchange}", symbol=symbol, exchange=exchange, mode=mode
        )

    def _resubscribe_all(self) -> None:
        """Resubscribe to all existing subscriptions after reconnection"""
        with self.lock:
            subscriptions_copy = dict(self.subscriptions)

        for correlation_id, sub in subscriptions_copy.items():
            try:
                success = self.ws_client.register_scrip(
                    exchange=sub["motilal_exchange"],
                    exchange_type=sub["exchange_segment"],
                    scrip_code=int(sub["token"]),
                    symbol=sub["symbol"],
                )

                if success:
                    self.logger.debug(f"Resubscribed to {sub['symbol']}.{sub['exchange']}")
                else:
                    self.logger.warning(
                        f"Failed to resubscribe to {sub['symbol']}.{sub['exchange']}"
                    )

            except Exception as e:
                self.logger.error(f"Error resubscribing to {sub['symbol']}.{sub['exchange']}: {e}")

    def _start_data_polling(self) -> None:
        """Start the market-data polling thread. At most one per adapter.

        connect() is called on a LIVE adapter by several proxy recovery paths
        (websocket_proxy/connection_manager.py:495,550 and server.py:982,1031).
        Its guard only covers the connect thread, which has normally already
        exited by then - it breaks out of the retry loop on success - so each of
        those calls used to reach here and start ANOTHER poller. The old one
        never stopped: it loops on _stop_poll/running, which a reconnect does
        not touch. Three connects meant three threads republishing every
        subscription to ZMQ every 500ms.
        """
        if self._data_poll_thread and self._data_poll_thread.is_alive():
            self.logger.debug("Market data polling thread already running")
            return

        self._stop_poll.clear()
        self._data_poll_thread = threading.Thread(target=self._poll_market_data, daemon=True)
        self._data_poll_thread.start()
        self.logger.debug("Started market data polling thread")

    def _poll_market_data(self) -> None:
        """
        Poll market data from Motilal WebSocket client and publish to ZeroMQ.

        Since Motilal stores data in internal dictionaries (last_quotes, last_depth, last_oi),
        we need to periodically poll and publish this data.

        KNOWN DESIGN GAP (deliberately not changed here): this is a 500ms poll,
        so every subscription is republished each cycle whether or not the tick
        changed, and a tick can sit up to 500ms before it is published. Angel's
        adapter instead publishes per tick straight from its data callback.
        Converting Motilal to that push model means threading a callback through
        MotilalWebSocket's binary parsers and is too invasive for this pass.
        """
        self.logger.debug("Market data polling started")

        while not self._stop_poll.is_set() and self.running:
            try:
                with self.lock:
                    subscriptions_copy = dict(self.subscriptions)

                # Poll data for each subscription
                for correlation_id, sub in subscriptions_copy.items():
                    try:
                        symbol = sub["symbol"]
                        exchange = sub["exchange"]
                        mode = sub["mode"]
                        token = sub["token"]
                        motilal_exchange = sub["motilal_exchange"]

                        # Get market data based on mode
                        market_data = None

                        if mode == 1:  # LTP only
                            quote = self.ws_client.get_quote(motilal_exchange, token)
                            if quote:
                                market_data = self._normalize_ltp_data(quote)

                        elif mode == 2:  # Quote (LTP + OHLC + Volume)
                            quote = self.ws_client.get_quote(motilal_exchange, token)
                            if quote:
                                market_data = self._normalize_quote_data(quote)

                        elif mode == 3:  # Depth (Full data including market depth)
                            quote = self.ws_client.get_quote(motilal_exchange, token)
                            depth = self.ws_client.get_market_depth(motilal_exchange, token)
                            oi = self.ws_client.get_open_interest(motilal_exchange, token)

                            # Require an actual book before publishing. Gating on
                            # `quote` alone published a five-level all-zero book
                            # every 500ms from the moment an LTP tick arrived
                            # until the first depth packet did, which downstream
                            # cannot tell apart from a real empty book.
                            if quote and depth and (depth.get("bids") or depth.get("asks")):
                                market_data = self._normalize_depth_data(quote, depth, oi)
                            else:
                                self.logger.debug(
                                    f"No depth data yet for {symbol}.{exchange}; not publishing"
                                )

                        # Publish data if available
                        if market_data:
                            # Add metadata
                            market_data.update(
                                {
                                    "symbol": symbol,
                                    "exchange": exchange,
                                    "mode": mode,
                                    "timestamp": int(time.time() * 1000),
                                }
                            )

                            # Create topic for ZeroMQ
                            mode_str = {1: "LTP", 2: "QUOTE", 3: "DEPTH"}[mode]
                            topic = f"{exchange}_{symbol}_{mode_str}"

                            # Publish to ZeroMQ
                            self.publish_market_data(topic, market_data)

                            self.logger.debug(f"Published {mode_str} data for {symbol}.{exchange}")

                    except Exception as e:
                        self.logger.error(f"Error polling data for {correlation_id}: {e}")

                # Sleep between polls. Use _stop_poll.wait() so disconnect()
                # interrupts the sleep immediately instead of dragging out the
                # join by up to 500ms (or 1s in the error path).
                if self._stop_poll.wait(timeout=0.5):
                    break

            except Exception as e:
                self.logger.error(f"Error in polling loop: {e}", exc_info=True)
                if self._stop_poll.wait(timeout=1):
                    break

        self.logger.debug("Market data polling stopped")

    def _normalize_ltp_data(self, quote: dict[str, Any]) -> dict[str, Any]:
        """
        Normalize LTP data from Motilal format to common format

        Args:
            quote: Quote data from Motilal WebSocket

        Returns:
            Dict: Normalized LTP data
        """
        return {"ltp": quote.get("ltp", 0), "volume": quote.get("volume", 0)}

    def _normalize_quote_data(self, quote: dict[str, Any]) -> dict[str, Any]:
        """
        Normalize Quote data from Motilal format to common format

        Args:
            quote: Quote data from Motilal WebSocket

        Returns:
            Dict: Normalized Quote data

        Note on "average_price": every other broker adapter in this repo emits
        that key (55 occurrences vs 3 for "avg_price"), so consumers read
        "average_price"; emitting "avg_price" meant Motilal's average price was
        invisible downstream. The value comes from LTP_AvgTradePrice, which
        _parse_ltp_packet now actually parses -- previously "avg_trade_price"
        was only ever written by a dead JSON code path, so it was always 0.
        """
        return {
            "ltp": quote.get("ltp", 0),
            "ltq": quote.get("ltq", 0),
            "volume": quote.get("volume", 0),
            "open": quote.get("open", 0),
            "high": quote.get("high", 0),
            "low": quote.get("low", 0),
            "close": quote.get("prev_close", 0),
            "average_price": quote.get("avg_trade_price", 0),
        }

    def _normalize_depth_data(
        self, quote: dict[str, Any], depth: dict[str, Any] | None, oi: dict[str, Any] | None
    ) -> dict[str, Any]:
        """
        Normalize Depth data from Motilal format to common format

        Note on depth levels: Motilal's broadcast feed sends one packet per
        level -- msgtypes 'B'..'F' map to levels 1..5 -- and
        MotilalWebSocket._parse_depth_level_packet stores all five. So this is a
        genuine 5-level book, not a level-1 book padded out. (The previous
        docstring here claimed level 1 only, contradicting the parser it
        consumes.) doc 33-websocket-broadcast.md shows a 'Level' field in the
        MarketDepth structure but never states the maximum, so how many levels
        actually arrive is per-scrip and per-exchange: any level that has not
        arrived yet is padded with zeros to keep the standard 5-level shape.

        Callers must not invoke this before any depth packet has arrived --
        _poll_market_data() gates on depth being non-None precisely so that a
        wholly zero-filled book is never published.

        Args:
            quote: Quote data from Motilal WebSocket
            depth: Market depth data (levels that have arrived so far)
            oi: Open interest data (can be None)

        Returns:
            Dict: Normalized Depth data with 5 levels
        """
        result = {
            "ltp": quote.get("ltp", 0),
            "volume": quote.get("volume", 0),
            "open": quote.get("open", 0),
            "high": quote.get("high", 0),
            "low": quote.get("low", 0),
            "close": quote.get("prev_close", 0),
            "upper_circuit": quote.get("upper_circuit", 0),
            "lower_circuit": quote.get("lower_circuit", 0),
        }

        # Add OI if available
        if oi:
            result["oi"] = oi.get("oi", 0)
        else:
            result["oi"] = 0

        # Add depth data - always ensure 5 levels
        buy_depth = []
        sell_depth = []

        if depth:
            # Levels that have arrived so far (get_market_depth() already drops
            # the levels the feed has not sent yet).
            bids = depth.get("bids", [])
            asks = depth.get("asks", [])

            # Ensure exactly 5 levels for buy depth
            for i in range(5):
                if i < len(bids) and bids[i] is not None:
                    buy_depth.append(
                        {
                            "price": bids[i].get("price", 0),
                            "quantity": bids[i].get("quantity", 0),
                            "orders": bids[i].get("orders", 0),
                        }
                    )
                else:
                    # Pad any level the feed has not sent yet
                    buy_depth.append({"price": 0, "quantity": 0, "orders": 0})

            # Ensure exactly 5 levels for sell depth
            for i in range(5):
                if i < len(asks) and asks[i] is not None:
                    sell_depth.append(
                        {
                            "price": asks[i].get("price", 0),
                            "quantity": asks[i].get("quantity", 0),
                            "orders": asks[i].get("orders", 0),
                        }
                    )
                else:
                    # Pad any level the feed has not sent yet
                    sell_depth.append({"price": 0, "quantity": 0, "orders": 0})
        else:
            # Defensive only: _poll_market_data() does not call this with
            # depth=None, so an all-zero book is never published.
            for _ in range(5):
                buy_depth.append({"price": 0, "quantity": 0, "orders": 0})
                sell_depth.append({"price": 0, "quantity": 0, "orders": 0})

        result["depth"] = {"buy": buy_depth, "sell": sell_depth}

        return result
