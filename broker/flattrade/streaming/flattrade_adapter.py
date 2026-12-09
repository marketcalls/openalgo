"""
Flattrade WebSocket Adapter for OpenAlgo
Handles market data streaming from Flattrade broker
"""

import json
import os
import sys
import threading
import time
import uuid
from enum import IntEnum
from functools import partial
from typing import Any, Dict, List, Optional

from database.auth_db import get_auth_token
from database.token_db import get_token
from utils.logging import get_logger

# Add parent directory to path to allow imports FIRST
sys.path.append(os.path.join(os.path.dirname(__file__), "../../../"))

# CRITICAL: Import config to load .env file which sets ZMQ_PORT
# This must happen before any WebSocket server initialization
import utils.config  # This loads .env file at module level

# Ensure ZMQ_PORT is set (fallback if not in .env)
if not os.getenv("ZMQ_PORT"):
    os.environ["ZMQ_PORT"] = "5555"
    temp_logger = get_logger("flattrade_init")
    temp_logger.info("ZMQ_PORT not found in environment, setting to 5555")

from websocket_proxy.base_adapter import BaseBrokerWebSocketAdapter
from websocket_proxy.mapping import SymbolMapper

from .flattrade_mapping import FlattradeCapabilityRegistry, FlattradeExchangeMapper
from .flattrade_order_relay import (
    ALIVE_INTERVAL_SECONDS,
    KIND_ALIVE,
    KIND_CLAIM,
    KIND_ORDER,
    KIND_READY,
    KIND_RELEASE,
    OrderRelayPublisher,
)
from .flattrade_websocket import FlattradeWebSocket


# Configuration constants
class Config:
    # Attempts after which the delay sits at MAX_RECONNECT_DELAY and the log
    # reports a long outage. It is not a give-up limit: a network outage keeps
    # retrying until the broker is reachable again (issue #2324).
    MAX_RECONNECT_ATTEMPTS = 10
    BASE_RECONNECT_DELAY = 5
    MAX_RECONNECT_DELAY = 60

    # A session that survives this long counts as healthy: it clears the flap
    # backoff below. Anything shorter is a flap - the socket authenticated and
    # was then dropped, which for PiConnect means something else authenticated
    # with the same uid/accesstoken and evicted us (issue #1965).
    STABLE_SESSION_SECONDS = 60
    # Consecutive flaps before the log stops reporting an ordinary reconnect and
    # names the single-session constraint as the likely cause.
    FLAP_ALERT_THRESHOLD = 3
    CACHE_COMPLETENESS_THRESHOLD = 0.3
    WEBSOCKET_TIMEOUT = 30

    # Market data modes
    MODE_LTP = 1
    MODE_QUOTE = 2
    MODE_DEPTH = 3

    # Message types
    MSG_AUTH = "ak"
    MSG_TOUCHLINE_FULL = "tf"
    MSG_TOUCHLINE_PARTIAL = "tk"
    MSG_DEPTH_FULL = "df"
    MSG_DEPTH_PARTIAL = "dk"
    # Order updates ride this socket too (PiConnect allows one session per uid,
    # issue #1806); t="om" frames are relayed to the Flask process (#2386).
    MSG_ORDER_UPDATE = "om"
    MSG_ORDER_UNSUBSCRIBE_ACK = "uok"


class MarketDataCache:
    """Manages market data caching with thread safety.

    Keyed by scrip (``"NFO|65872"``), never by the bare token. Noren tokens are
    unique only within an exchange, so a token-keyed cache merges two different
    instruments into one slot - see issue #1732.
    """

    def __init__(self):
        self._cache = {}
        self._initialized_scrips = set()
        self._lock = threading.Lock()
        self.logger = get_logger("market_cache")

    def get(self, scrip: str) -> dict[str, Any]:
        """Get cached data for a scrip"""
        with self._lock:
            return self._cache.get(scrip, {}).copy()

    def update(self, scrip: str, data: dict[str, Any]) -> dict[str, Any]:
        """Update cache with new data and return merged result"""
        with self._lock:
            cached_data = self._cache.get(scrip, {})
            merged_data = self._merge_data(cached_data, data, scrip)
            self._cache[scrip] = merged_data

            if scrip not in self._initialized_scrips:
                self._initialized_scrips.add(scrip)
                self._log_cache_initialization(scrip, data)

            return merged_data.copy()

    def clear(self, scrip: str = None) -> None:
        """Clear cache for specific scrip or all scrips"""
        with self._lock:
            if scrip:
                self._cache.pop(scrip, None)
                self._initialized_scrips.discard(scrip)
                self.logger.info(f"Cleared cache for scrip {scrip}")
            else:
                cache_size = len(self._cache)
                self._cache.clear()
                self._initialized_scrips.clear()
                self.logger.info(f"Cleared all cached market data ({cache_size} scrips)")

    def get_stats(self) -> dict[str, Any]:
        """Get cache statistics"""
        with self._lock:
            return {
                "total_scrips": len(self._cache),
                "initialized_scrips": len(self._initialized_scrips),
                "scrips": list(self._cache.keys()),
            }

    def _merge_data(self, cached: dict, new: dict, scrip: str) -> dict:
        """Smart merge logic for market data"""
        merged = cached.copy()

        # Define field categories
        basic_fields = ["lp", "o", "h", "l", "c", "v", "ap", "pc", "ltq", "ltt", "tbq", "tsq"]
        depth_prices = ["bp1", "bp2", "bp3", "bp4", "bp5", "sp1", "sp2", "sp3", "sp4", "sp5"]
        depth_quantities = ["bq1", "bq2", "bq3", "bq4", "bq5", "sq1", "sq2", "sq3", "sq4", "sq5"]
        depth_orders = ["bo1", "bo2", "bo3", "bo4", "bo5", "so1", "so2", "so3", "so4", "so5"]

        for key, value in new.items():
            if self._should_preserve_cached_value(key, value, cached):
                continue
            merged[key] = value

        # Preserve cached values for missing fields
        self._preserve_missing_fields(merged, new, cached)
        return merged

    def _should_preserve_cached_value(self, key: str, new_value: Any, cached: dict) -> bool:
        """Determine if cached value should be preserved over new value"""
        # Preserve non-zero OHLC values when new value is zero
        if key in ["o", "h", "l", "c", "ap"] and self._is_zero_value(new_value):
            cached_value = cached.get(key)
            return cached_value is not None and not self._is_zero_value(cached_value)
        return False

    def _preserve_missing_fields(self, merged: dict, new: dict, cached: dict) -> None:
        """Preserve cached values for fields missing in new data"""
        for key, value in cached.items():
            if key not in new:
                merged[key] = value

    def _is_zero_value(self, value: Any) -> bool:
        """Check if value represents zero"""
        return value in [None, "", "0", 0, "0.0", 0.0]

    def _log_cache_initialization(self, scrip: str, data: dict) -> None:
        """Log cache initialization details"""
        basic_fields = ["lp", "o", "h", "l", "c", "v", "ap", "pc", "ltq", "ltt", "tbq", "tsq"]
        present_fields = sum(1 for field in basic_fields if field in data)
        completeness = present_fields / len(basic_fields)

        self.logger.info(
            f"Initializing cache for scrip {scrip} - "
            f"{present_fields}/{len(basic_fields)} fields present ({completeness:.1%})"
        )


class LTPNormalizer:
    """Handles LTP mode data normalization"""

    @staticmethod
    def normalize(data: dict[str, Any], msg_type: str) -> dict[str, Any]:
        return {
            "mode": Config.MODE_LTP,
            "ltp": safe_float(data.get("lp")),
            "flattrade_timestamp": safe_int(data.get("ft")),
        }


class QuoteNormalizer:
    """Handles Quote mode data normalization"""

    @staticmethod
    def normalize(data: dict[str, Any], msg_type: str) -> dict[str, Any]:
        return {
            "mode": Config.MODE_QUOTE,
            "ltp": safe_float(data.get("lp")),
            "volume": safe_int(data.get("v")),
            "open": safe_float(data.get("o")),
            "high": safe_float(data.get("h")),
            "low": safe_float(data.get("l")),
            "close": safe_float(data.get("c")),
            "average_price": safe_float(data.get("ap")),
            "percent_change": safe_float(data.get("pc")),
            "last_quantity": safe_int(data.get("ltq")),
            "last_trade_time": data.get("ltt"),
            "flattrade_timestamp": safe_int(data.get("ft")),
        }


class DepthNormalizer:
    """Handles Depth mode data normalization"""

    @staticmethod
    def normalize(data: dict[str, Any], msg_type: str) -> dict[str, Any]:
        result = {
            "mode": Config.MODE_DEPTH,
            "ltp": safe_float(data.get("lp")),
            "volume": safe_int(data.get("v")),
            "open": safe_float(data.get("o")),
            "high": safe_float(data.get("h")),
            "low": safe_float(data.get("l")),
            "close": safe_float(data.get("c")),
            "average_price": safe_float(data.get("ap")),
            "percent_change": safe_float(data.get("pc")),
            "last_quantity": safe_int(data.get("ltq")),
            "last_trade_time": data.get("ltt"),
            "total_buy_quantity": safe_int(data.get("tbq")),
            "total_sell_quantity": safe_int(data.get("tsq")),
            "flattrade_timestamp": safe_int(data.get("ft")),
        }

        # Add depth data
        if msg_type in (Config.MSG_DEPTH_FULL, Config.MSG_DEPTH_PARTIAL):
            result["depth"] = {
                "buy": [
                    {
                        "price": safe_float(data.get("bp1")),
                        "quantity": safe_int(data.get("bq1")),
                        "orders": safe_int(data.get("bo1")),
                    },
                    {
                        "price": safe_float(data.get("bp2")),
                        "quantity": safe_int(data.get("bq2")),
                        "orders": safe_int(data.get("bo2")),
                    },
                    {
                        "price": safe_float(data.get("bp3")),
                        "quantity": safe_int(data.get("bq3")),
                        "orders": safe_int(data.get("bo3")),
                    },
                    {
                        "price": safe_float(data.get("bp4")),
                        "quantity": safe_int(data.get("bq4")),
                        "orders": safe_int(data.get("bo4")),
                    },
                    {
                        "price": safe_float(data.get("bp5")),
                        "quantity": safe_int(data.get("bq5")),
                        "orders": safe_int(data.get("bo5")),
                    },
                ],
                "sell": [
                    {
                        "price": safe_float(data.get("sp1")),
                        "quantity": safe_int(data.get("sq1")),
                        "orders": safe_int(data.get("so1")),
                    },
                    {
                        "price": safe_float(data.get("sp2")),
                        "quantity": safe_int(data.get("sq2")),
                        "orders": safe_int(data.get("so2")),
                    },
                    {
                        "price": safe_float(data.get("sp3")),
                        "quantity": safe_int(data.get("sq3")),
                        "orders": safe_int(data.get("so3")),
                    },
                    {
                        "price": safe_float(data.get("sp4")),
                        "quantity": safe_int(data.get("sq4")),
                        "orders": safe_int(data.get("so4")),
                    },
                    {
                        "price": safe_float(data.get("sp5")),
                        "quantity": safe_int(data.get("sq5")),
                        "orders": safe_int(data.get("so5")),
                    },
                ],
            }
            result["depth_level"] = 5

            # Add circuit limits and additional data
            result.update(
                {
                    "upper_circuit": safe_float(data.get("uc")),
                    "lower_circuit": safe_float(data.get("lc")),
                    "52_week_high": safe_float(data.get("52h")),
                    "52_week_low": safe_float(data.get("52l")),
                    "total_traded_value": safe_int(data.get("toi")),
                }
            )

        return result


class FlattradeWebSocketAdapter(BaseBrokerWebSocketAdapter):
    """Flattrade WebSocket adapter with improved structure and error handling"""

    def __init__(self):
        super().__init__()
        self.logger = get_logger("flattrade_websocket")

        # Log the actual ZMQ port being used
        actual_zmq_port = os.getenv("ZMQ_PORT", "5555")
        self.logger.info(
            f"Flattrade adapter initialized - Expected ZMQ port: {actual_zmq_port}, Actual bound port: {self.zmq_port}"
        )

        # Warn if there's a mismatch
        if str(self.zmq_port) != str(actual_zmq_port):
            self.logger.warning(
                f"ZMQ port mismatch! Server expects {actual_zmq_port} but adapter bound to {self.zmq_port}"
            )
            self.logger.warning("Data may not reach clients properly!")

        self._setup_adapter()
        self._setup_market_cache()
        self._setup_connection_management()
        self._setup_normalizers()

    def _setup_adapter(self):
        """Initialize adapter-specific settings"""
        self.user_id = None
        self.broker_name = "flattrade"
        self.ws_client = None

    def _setup_market_cache(self):
        """Initialize market data caching system.

        Every routing structure is keyed by scrip (``"NFO|65872"``), not by the
        bare token: Noren tokens are unique only within an exchange, and the live
        master contract carries thousands of cross-exchange duplicates (NSE/CDS,
        BSE_INDEX/NSE, BSE/MCX). Token-keyed routing merged two instruments into
        one slot and published one symbol's price under the other's topic -
        issue #1732.
        """
        self.market_cache = MarketDataCache()
        self.subscriptions = {}
        self.scrip_to_symbol = {}  # scrip -> (symbol, exchange)
        self.ws_subscription_refs = {}  # Reference counting for WebSocket subscriptions
        # Fallback index for feed messages that arrive without the 'e' field.
        # Only consulted when the exchange is missing, and only trusted when it
        # resolves to exactly one scrip.
        self._token_to_scrips = {}  # token -> set of scrips

    def _setup_connection_management(self):
        """Initialize connection management"""
        self.running = False
        self.connected = False
        self.lock = threading.Lock()
        self.reconnect_attempts = 0
        self._reconnect_timer = None  # Track reconnection timer for cleanup
        # Set once a long outage has been reported, so the error is logged once
        # per outage rather than on every 60s retry. Cleared on reconnect.
        self._long_outage_logged = False

        # Auth-failure retry counter - deliberately SEPARATE from and much
        # tighter-bounded than reconnect_attempts/Config.MAX_RECONNECT_ATTEMPTS
        # above, which are for ordinary network drops. This gives the daily
        # ~3 AM IST token rollover a few chances to self-heal via a fresh DB
        # read (_attempt_reconnection() already calls get_auth_token with
        # bypass_cache=True before rebuilding the ws client - reused as-is,
        # not duplicated here), but stops well short of the full 10-attempt
        # generic backoff so a genuinely dead token is not hammered for many
        # minutes against a possibly rate-limited IP (SEBI static-IP mandate,
        # effective April 1, 2026).
        self.auth_refresh_retries = 0
        self.max_auth_refresh_retries = 3

        # Flap tracking. reconnect_attempts above is reset by every successful
        # connect, so on its own it can never escalate the delay when the broker
        # keeps evicting an authenticated session: each eviction re-armed a flat
        # 5s retry and OpenAlgo hammered PiConnect indefinitely (issue #1965).
        # _backoff_level is reset only by a session that actually stayed up for
        # Config.STABLE_SESSION_SECONDS, so a flap escalates 5 -> 10 -> 20 ...
        # while a genuine network blip after a healthy session still retries in
        # 5s. It is deliberately NOT wired into MAX_RECONNECT_ATTEMPTS: a
        # contended session must keep retrying (slowly), not give up for good.
        self._session_started_at = None
        self._short_session_count = 0
        self._backoff_level = 0

        # Batch subscription management - coalesce rapid subscribe calls into a
        # single touchline/depth message to avoid hammering the WebSocket
        self.subscription_queue = []
        self.batch_timer = None
        self.batch_delay = 0.5  # 500ms window to collect subscriptions before flushing

        # Order-update relay to the Flask process (flattrade_order_relay.py,
        # issue #2386). This adapter owns the only PiConnect session, so it
        # subscribes order updates and forwards them, and tells the Flask side
        # when it holds the session so that side never opens a second one.
        self._order_relay = None
        self._order_relay_thread = None

    def _setup_normalizers(self):
        """Initialize data normalizers"""
        self.normalizers = {
            Config.MODE_LTP: LTPNormalizer(),
            Config.MODE_QUOTE: QuoteNormalizer(),
            Config.MODE_DEPTH: DepthNormalizer(),
        }

    def initialize(
        self, broker_name: str, user_id: str, auth_data: dict[str, str] | None = None
    ) -> None:
        """Initialize connection with Flattrade WebSocket API"""
        self.user_id = user_id
        self.broker_name = broker_name

        # Get Flattrade credentials
        api_key = os.getenv("BROKER_API_KEY", "")
        if ":::" in api_key:
            self.actid = api_key.split(":::")[0]
        else:
            self.actid = user_id

        # Get auth token from database
        self.accesstoken = get_auth_token(user_id, bypass_cache=True)

        if not self.actid or not self.accesstoken:
            self.logger.error(f"Missing Flattrade credentials for user {user_id}")
            raise ValueError(f"Missing Flattrade credentials for user {user_id}")

        self.logger.info(f"Using Flattrade credentials - User ID: {self.actid}")

        self.ws_client = self._new_ws_client()

        self.running = True
        self._start_order_relay()

    def _new_ws_client(self) -> FlattradeWebSocket:
        """Build a client whose error and close callbacks are ignored once it is replaced."""
        client = FlattradeWebSocket(
            user_id=self.actid,
            actid=self.actid,
            accesstoken=self.accesstoken,
            on_message=self._on_message,
            on_open=self._on_open,
        )
        client.on_error = partial(self._on_client_error, client)
        client.on_close = partial(self._on_client_close, client)
        return client

    def _on_client_error(self, client: FlattradeWebSocket, ws: Any, error: Any) -> None:
        if client is self.ws_client:
            self._on_error(ws, error)

    def _on_client_close(
        self,
        client: FlattradeWebSocket,
        ws: Any,
        close_status_code: int | None,
        close_msg: str | None,
    ) -> None:
        if client is self.ws_client:
            self._on_close(ws, close_status_code, close_msg)
        else:
            self.logger.debug("Ignoring the close of a Flattrade client a reconnect replaced")

    def connect(self) -> None:
        """Establish connection to Flattrade WebSocket endpoint"""
        if not self.ws_client:
            self.logger.error("WebSocket client not initialized. Call initialize() first.")
            return

        self.logger.info("Connecting to Flattrade WebSocket...")
        # Announce the session first: the Flask side closes any order socket it
        # holds, so the broker has nothing of ours to evict.
        self._start_order_relay()
        self._relay_publish(KIND_CLAIM)
        connected = self.ws_client.connect()

        if connected:
            self.connected = True
            self.reconnect_attempts = 0
            self.auth_refresh_retries = 0
            self._long_outage_logged = False
            self.logger.info("Connected to Flattrade WebSocket successfully")
        else:
            # The proxy drops an adapter whose first connect raises without
            # calling disconnect(), so release here or the Flask side would
            # wait on this adapter's "alive" forever.
            self._stop_order_relay()
            raise ConnectionError("Failed to connect to Flattrade WebSocket")

    def disconnect(self) -> None:
        """Disconnect from Flattrade WebSocket endpoint"""
        # Use lock to prevent race with _attempt_reconnection
        with self.lock:
            self.running = False

            # Cancel any pending reconnection timer to prevent zombie connections
            if self._reconnect_timer:
                self._reconnect_timer.cancel()
                self._reconnect_timer = None
                self.logger.debug("Cancelled pending reconnection timer")

            # Cancel any pending batch subscription timer and drop queued items
            if self.batch_timer:
                self.batch_timer.cancel()
                self.batch_timer = None
            self.subscription_queue.clear()

            ws_client = self.ws_client
            self.ws_client = None

        # stop() closes the socket and joins the websocket-client reader thread,
        # and that thread runs our _on_close, which takes self.lock. Calling it
        # while holding the lock deadlocks the two until stop()'s join expires,
        # so every teardown paid THREAD_JOIN_TIMEOUT and logged "WebSocket thread
        # did not terminate within timeout" (issue #1965).
        if ws_client:
            ws_client.stop()

        # The session is free now; the Flask side may take order updates over.
        self._stop_order_relay()

        # Clean up market data cache (outside lock - has its own lock)
        self.market_cache.clear()

        # Clean up ZeroMQ resources
        self.cleanup_zmq()

        self.connected = False
        self.logger.info("Disconnected from Flattrade WebSocket")

    def subscribe(
        self, symbol: str, exchange: str, mode: int = Config.MODE_QUOTE, depth_level: int = 5
    ) -> dict[str, Any]:
        """Subscribe to market data with improved error handling"""
        try:
            self.logger.info(f"[SUBSCRIBE] Request for {symbol}.{exchange} mode={mode}")

            # Validate inputs
            if not self._validate_subscription_params(symbol, exchange, mode):
                return self._create_error_response(
                    "INVALID_PARAMS", "Invalid subscription parameters"
                )

            # Get token information
            token_info = self._get_token_info(symbol, exchange)
            if not token_info:
                return self._create_error_response("SYMBOL_NOT_FOUND", f"Symbol {symbol} not found")

            # Create subscription
            subscription = self._create_subscription(
                symbol, exchange, mode, depth_level, token_info
            )

            # Generate a unique correlation_id for each subscription
            # This allows multiple clients to subscribe to the same symbol
            unique_id = str(uuid.uuid4())[:8]
            correlation_id = f"{symbol}_{exchange}_{mode}_{unique_id}"
            base_correlation_id = f"{symbol}_{exchange}_{mode}"

            # CRITICAL: Entire check-store-subscribe operation must be atomic to prevent race conditions
            # with unsubscribe_all() or other concurrent operations
            with self.lock:
                # Check if we need to subscribe to WebSocket
                already_ws_subscribed = any(
                    cid.startswith(base_correlation_id) for cid in self.subscriptions.keys()
                )

                if already_ws_subscribed:
                    self.logger.info(
                        f"[SUBSCRIBE] WebSocket already subscribed for {base_correlation_id}, adding client subscription {correlation_id}"
                    )
                else:
                    self.logger.info(
                        f"[SUBSCRIBE] New WebSocket subscription needed for {correlation_id}"
                    )

                # Store the subscription (inline to avoid nested locks)
                self.subscriptions[correlation_id] = subscription
                self._index_subscription(subscription)

                # Subscribe via WebSocket if needed (reference counting will handle duplicates)
                if self.connected and not already_ws_subscribed:
                    self._websocket_subscribe(subscription)
                    self.logger.info(
                        f"[SUBSCRIBE] WebSocket subscription sent for {subscription['scrip']}"
                    )
                elif not self.connected:
                    self.logger.warning(
                        f"[SUBSCRIBE] Not connected, cannot subscribe to {subscription['scrip']}"
                    )

            # Log current ZMQ port and subscription state
            self.logger.info(f"[SUBSCRIBE] Publishing to ZMQ port: {self.zmq_port}")
            self.logger.info(f"[SUBSCRIBE] Total active subscriptions: {len(self.subscriptions)}")

            return self._create_success_response(
                f"Subscribed to {symbol}.{exchange}", symbol=symbol, exchange=exchange, mode=mode
            )

        except Exception as e:
            self.logger.error(f"Subscription error for {symbol}.{exchange}: {e}")
            return self._create_error_response("SUBSCRIPTION_ERROR", str(e))

    def unsubscribe(
        self, symbol: str, exchange: str, mode: int = Config.MODE_QUOTE
    ) -> dict[str, Any]:
        """Unsubscribe from market data"""
        base_correlation_id = f"{symbol}_{exchange}_{mode}"
        scrip_to_clear = None

        with self.lock:
            # Find the first matching subscription for this client
            matching_subscriptions = [
                (cid, sub)
                for cid, sub in self.subscriptions.items()
                if cid.startswith(base_correlation_id)
            ]

            if not matching_subscriptions:
                return self._create_error_response(
                    "NOT_SUBSCRIBED", f"Not subscribed to {symbol}.{exchange}"
                )

            # Remove the first matching subscription
            correlation_id, subscription = matching_subscriptions[0]

            # Check if this is the last subscription for this symbol/exchange/mode
            is_last = len(matching_subscriptions) == 1

            # Remove the subscription
            del self.subscriptions[correlation_id]

            # Clean up scrip mapping if no other subscriptions use it
            scrip = subscription["scrip"]
            if not any(sub["scrip"] == scrip for sub in self.subscriptions.values()):
                self._deindex_scrip(subscription)
                scrip_to_clear = scrip

            # Only unsubscribe from WebSocket if this was the last subscription
            if is_last:
                if scrip in self.ws_subscription_refs:
                    if mode in [Config.MODE_LTP, Config.MODE_QUOTE]:
                        self.ws_subscription_refs[scrip]["touchline_count"] -= 1
                        if self.ws_subscription_refs[scrip]["touchline_count"] <= 0:
                            self._websocket_unsubscribe(subscription)
                    elif mode == Config.MODE_DEPTH:
                        self.ws_subscription_refs[scrip]["depth_count"] -= 1
                        if self.ws_subscription_refs[scrip]["depth_count"] <= 0:
                            self._websocket_unsubscribe(subscription)

        # Clear cache for removed scrip (outside lock - cache has its own lock)
        if scrip_to_clear:
            self.market_cache.clear(scrip_to_clear)

        return self._create_success_response(
            f"Unsubscribed from {symbol}.{exchange}", symbol=symbol, exchange=exchange, mode=mode
        )

    def _validate_subscription_params(self, symbol: str, exchange: str, mode: int) -> bool:
        """Validate subscription parameters"""
        return (
            symbol and exchange and mode in [Config.MODE_LTP, Config.MODE_QUOTE, Config.MODE_DEPTH]
        )

    def _get_token_info(self, symbol: str, exchange: str) -> dict | None:
        """Get token information for symbol and exchange"""
        self.logger.info(f"Looking up token for {symbol}.{exchange}")
        token_info = SymbolMapper.get_token_from_symbol(symbol, exchange)
        if token_info:
            self.logger.info(
                f"Token found: {token_info['token']}, brexchange: {token_info['brexchange']}"
            )
        return token_info

    def _create_subscription(
        self, symbol: str, exchange: str, mode: int, depth_level: int, token_info: dict
    ) -> dict:
        """Create subscription object"""
        token = token_info["token"]
        brexchange = token_info["brexchange"]
        flattrade_exchange = FlattradeExchangeMapper.to_flattrade_exchange(brexchange)
        # Validate the mapping to prevent "None|token" scrip strings, which would
        # never match the exchange on an incoming feed message
        if not flattrade_exchange:
            raise ValueError(f"Unsupported exchange: {brexchange}")
        scrip = f"{flattrade_exchange}|{token}"

        return {
            "symbol": symbol,
            "exchange": exchange,
            "mode": mode,
            "depth_level": depth_level,
            "token": token,
            "scrip": scrip,
        }

    def _store_subscription(self, correlation_id: str, subscription: dict) -> None:
        """Store subscription and update mappings"""
        with self.lock:
            self.subscriptions[correlation_id] = subscription
            self._index_subscription(subscription)

    def _index_subscription(self, subscription: dict) -> None:
        """Add a subscription's scrip to the routing indexes. Caller holds self.lock."""
        scrip = subscription["scrip"]
        self.scrip_to_symbol[scrip] = (subscription["symbol"], subscription["exchange"])
        self._token_to_scrips.setdefault(subscription["token"], set()).add(scrip)

    def _deindex_scrip(self, subscription: dict) -> None:
        """Drop a scrip from the routing indexes. Caller holds self.lock."""
        scrip = subscription["scrip"]
        self.scrip_to_symbol.pop(scrip, None)
        token = subscription["token"]
        scrips_for_token = self._token_to_scrips.get(token)
        if scrips_for_token is not None:
            scrips_for_token.discard(scrip)
            if not scrips_for_token:
                del self._token_to_scrips[token]

    def _websocket_subscribe(self, subscription: dict) -> None:
        """Handle WebSocket subscription with reference counting and batch queueing.

        On the first reference (count 0 -> 1) the scrip is added to a batch queue
        that flushes after self.batch_delay; subsequent references just bump the
        counter so we never send a redundant subscribe to the server.
        Caller must hold self.lock.
        """
        scrip = subscription["scrip"]
        mode = subscription["mode"]

        # Initialize reference count for this scrip if not exists
        if scrip not in self.ws_subscription_refs:
            self.ws_subscription_refs[scrip] = {"touchline_count": 0, "depth_count": 0}

        if mode in [Config.MODE_LTP, Config.MODE_QUOTE]:
            if self.ws_subscription_refs[scrip]["touchline_count"] == 0:
                self.logger.info(f"First touchline subscription for {scrip}, queueing for batch")
                self._queue_subscription(scrip, "touchline")
            self.ws_subscription_refs[scrip]["touchline_count"] += 1
            self.logger.debug(
                f"touchline_count for {scrip}: {self.ws_subscription_refs[scrip]['touchline_count']}"
            )
        elif mode == Config.MODE_DEPTH:
            if self.ws_subscription_refs[scrip]["depth_count"] == 0:
                self.logger.info(f"First depth subscription for {scrip}, queueing for batch")
                self._queue_subscription(scrip, "depth")
            self.ws_subscription_refs[scrip]["depth_count"] += 1
            self.logger.debug(
                f"depth_count for {scrip}: {self.ws_subscription_refs[scrip]['depth_count']}"
            )

    def _queue_subscription(self, scrip: str, sub_type: str) -> None:
        """Queue a scrip for batched subscription. Caller must hold self.lock."""
        self.subscription_queue.append({"scrip": scrip, "type": sub_type})
        if len(self.subscription_queue) == 1:
            self._start_batch_timer()

    def _start_batch_timer(self) -> None:
        """(Re)start the timer that flushes queued subscriptions."""
        if self.batch_timer:
            self.batch_timer.cancel()

        self.batch_timer = threading.Timer(self.batch_delay, self._process_batch_subscriptions)
        self.batch_timer.daemon = True
        self.batch_timer.start()

    def _process_batch_subscriptions(self) -> None:
        """Flush the queue: send one touchline and one depth message with all scrips joined by #."""
        with self.lock:
            self.batch_timer = None

            if not self.subscription_queue:
                return

            # De-duplicate while preserving order in case the same scrip was queued twice
            touchline_scrips: list[str] = []
            depth_scrips: list[str] = []
            seen_touchline: set[str] = set()
            seen_depth: set[str] = set()

            for sub in self.subscription_queue:
                scrip = sub["scrip"]
                if sub["type"] == "touchline":
                    if scrip not in seen_touchline:
                        seen_touchline.add(scrip)
                        touchline_scrips.append(scrip)
                else:
                    if scrip not in seen_depth:
                        seen_depth.add(scrip)
                        depth_scrips.append(scrip)

            self.subscription_queue.clear()

            # Snapshot client; release the lock before doing network I/O
            ws_client = self.ws_client
            connected = self.connected

        if not ws_client or not connected:
            self.logger.warning(
                "Skipping batch flush - WebSocket not connected; "
                "_resubscribe_all() will handle these on reconnect"
            )
            return

        if touchline_scrips:
            try:
                self.logger.info(f"Batch subscribing {len(touchline_scrips)} touchline scrips")
                ws_client.subscribe_touchline("#".join(touchline_scrips))
            except Exception as e:
                self.logger.error(f"Batch touchline subscription failed: {e}")

        if depth_scrips:
            try:
                self.logger.info(f"Batch subscribing {len(depth_scrips)} depth scrips")
                ws_client.subscribe_depth("#".join(depth_scrips))
            except Exception as e:
                self.logger.error(f"Batch depth subscription failed: {e}")

    def _websocket_unsubscribe(self, subscription: dict) -> None:
        """Handle WebSocket unsubscription with reference counting"""
        scrip = subscription["scrip"]
        mode = subscription["mode"]

        if scrip not in self.ws_subscription_refs:
            return

        if mode in [Config.MODE_LTP, Config.MODE_QUOTE]:
            self.ws_subscription_refs[scrip]["touchline_count"] -= 1
            if self.ws_subscription_refs[scrip]["touchline_count"] <= 0:
                self.logger.info(f"Last touchline subscription for {scrip}")
                self.ws_client.unsubscribe_touchline(scrip)
                self.ws_subscription_refs[scrip]["touchline_count"] = 0
        elif mode == Config.MODE_DEPTH:
            self.ws_subscription_refs[scrip]["depth_count"] -= 1
            if self.ws_subscription_refs[scrip]["depth_count"] <= 0:
                self.logger.info(f"Last depth subscription for {scrip}")
                self.ws_client.unsubscribe_depth(scrip)
                self.ws_subscription_refs[scrip]["depth_count"] = 0

    def _remove_subscription(self, correlation_id: str, subscription: dict) -> None:
        """Remove subscription and clean up mappings"""
        scrip = subscription["scrip"]
        mode = subscription["mode"]

        # Remove subscription
        del self.subscriptions[correlation_id]

        # Check if there are any other subscriptions for the same scrip and mode
        has_other_subscriptions = any(
            sub["scrip"] == scrip and sub["mode"] == mode for sub in self.subscriptions.values()
        )

        # Only decrement reference count if no other subscriptions exist
        if not has_other_subscriptions and scrip in self.ws_subscription_refs:
            if mode in [Config.MODE_LTP, Config.MODE_QUOTE]:
                self.ws_subscription_refs[scrip]["touchline_count"] -= 1
                if self.ws_subscription_refs[scrip]["touchline_count"] <= 0:
                    self.ws_subscription_refs[scrip]["touchline_count"] = 0
            elif mode == Config.MODE_DEPTH:
                self.ws_subscription_refs[scrip]["depth_count"] -= 1
                if self.ws_subscription_refs[scrip]["depth_count"] <= 0:
                    self.ws_subscription_refs[scrip]["depth_count"] = 0

            # Clean up reference count if both counts are 0
            if (
                self.ws_subscription_refs[scrip]["touchline_count"] <= 0
                and self.ws_subscription_refs[scrip]["depth_count"] <= 0
            ):
                del self.ws_subscription_refs[scrip]

        # Remove scrip mapping if no other subscriptions use it
        if not any(sub["scrip"] == scrip for sub in self.subscriptions.values()):
            self._deindex_scrip(subscription)
            self.market_cache.clear(scrip)

    def _on_open(self, ws):
        """Handle WebSocket connection open"""
        self.logger.info("Connected to Flattrade WebSocket")
        self.connected = True
        self._session_started_at = time.monotonic()
        self._resubscribe_all()
        self._subscribe_order_updates()

    def _on_error(self, ws, error):
        """Handle WebSocket connection error"""
        self.logger.error(f"Flattrade WebSocket error: {error}")
        self._handle_websocket_error(error)

    def _on_close(self, ws, close_status_code, close_msg):
        """Handle WebSocket connection close"""
        self.logger.info(
            f"Flattrade WebSocket connection closed: {close_status_code} - {close_msg}"
        )
        self.connected = False

        # Drop pending batch items - _resubscribe_all() will rebuild subscriptions
        # from self.subscriptions on reconnect, so anything still queued is stale
        with self.lock:
            if self.batch_timer:
                self.batch_timer.cancel()
                self.batch_timer = None
            self.subscription_queue.clear()
            self._record_session_end()

        if self.running:
            if self.ws_client and getattr(self.ws_client, "auth_failed", False):
                self._handle_auth_failure(
                    self.ws_client.auth_failure_message or "authentication rejected"
                )
            else:
                self._schedule_reconnection()

    def _handle_websocket_error(self, error: Exception) -> None:
        """Centralized error handling for WebSocket operations"""
        self.logger.error(f"WebSocket error: {error}")

        if self.running:
            if self.ws_client and getattr(self.ws_client, "auth_failed", False):
                self._handle_auth_failure(
                    self.ws_client.auth_failure_message or "authentication rejected"
                )
            else:
                self._schedule_reconnection()

    def _handle_auth_failure(self, reason: str) -> None:
        """Handle an explicit auth rejection from the broker.

        Separate, tighter-bounded retry path from the generic reconnect loop
        in _schedule_reconnection()/_attempt_reconnection() - see the comment
        on self.auth_refresh_retries in _setup_connection_management() for why.
        Reuses the existing Timer-based reconnect machinery (_schedule_reconnection)
        rather than duplicating it; _attempt_reconnection() already re-reads a
        fresh token from the DB before rebuilding the ws client, which is what
        gives a daily token rollover a chance to self-heal.
        """
        with self.lock:
            if not self.running:
                return

            gave_up = self.auth_refresh_retries >= self.max_auth_refresh_retries
            if gave_up:
                self.logger.error(
                    f"Auth failure retries exhausted ({self.auth_refresh_retries}/"
                    f"{self.max_auth_refresh_retries}) - giving up. Last reason: {reason}"
                )
                self.running = False
            else:
                self.auth_refresh_retries += 1
                self.logger.warning(
                    f"Auth failure detected (attempt {self.auth_refresh_retries}/"
                    f"{self.max_auth_refresh_retries}): {reason}. Will retry with a fresh token."
                )

                # Don't inherit a long exponential delay meant for network blips -
                # an auth retry should attempt again promptly.
                self.reconnect_attempts = 0

        if gave_up:
            # The session is dead; say so, so the Flask side stops waiting on
            # this adapter (it reconnects only after the next broker login).
            self._stop_order_relay()
            return

        self._schedule_reconnection()

    def _record_session_end(self) -> None:
        """Classify the session that just ended as healthy or a flap.

        Caller must hold self.lock. Sets up the delay _schedule_reconnection()
        will use: a session that lived at least Config.STABLE_SESSION_SECONDS
        clears the flap backoff, a shorter one escalates it.
        """
        started_at = self._session_started_at
        self._session_started_at = None
        if started_at is None:
            # The socket closed before the connect callback ran - nothing to
            # judge, so leave the existing backoff untouched.
            return

        duration = time.monotonic() - started_at
        if duration >= Config.STABLE_SESSION_SECONDS:
            self._short_session_count = 0
            self._backoff_level = 0
            return

        self._short_session_count += 1
        self._backoff_level = min(self._backoff_level + 1, Config.MAX_RECONNECT_ATTEMPTS)

        if self._short_session_count == Config.FLAP_ALERT_THRESHOLD:
            self.logger.error(
                f"Flattrade market-data session dropped {self._short_session_count} times in a "
                f"row within {Config.STABLE_SESSION_SECONDS}s (last one lasted {duration:.1f}s). "
                "PiConnect allows ONE WebSocket session per uid/accesstoken, so this almost "
                "always means another client is authenticating with the same Flattrade "
                "credentials - a second OpenAlgo instance, a leftover process, or a separate "
                "app/script. Reconnect delay is being backed off; close the other session to "
                "restore a stable feed."
            )
        elif self._short_session_count > Config.FLAP_ALERT_THRESHOLD:
            self.logger.warning(
                f"Flattrade market-data session dropped again after {duration:.1f}s "
                f"(flap {self._short_session_count})"
            )

    def _schedule_reconnection(self) -> None:
        """Schedule reconnection with exponential backoff"""
        # Use lock to prevent race with disconnect()
        with self.lock:
            # Double-check running inside lock
            if not self.running:
                self.logger.debug("Skipping reconnection schedule - adapter stopped")
                return

            # A network outage never stops the feed for good (issue #2324):
            # setting running=False here left it down for the rest of the day,
            # and the pool still reported it connected, so a reconnecting
            # client was handed the dead feed. The delay stays at
            # MAX_RECONNECT_DELAY until the broker is reachable. Only an auth
            # rejection gives up, through _handle_auth_failure's own counter.
            if (
                self.reconnect_attempts >= Config.MAX_RECONNECT_ATTEMPTS
                and not self._long_outage_logged
            ):
                self._long_outage_logged = True
                self.logger.error(
                    f"Flattrade market data is still disconnected after "
                    f"{self.reconnect_attempts} attempts. Retrying every "
                    f"{Config.MAX_RECONNECT_DELAY}s until the connection is back."
                )

            # Back off on whichever is worse: failed connect attempts, or
            # sessions that connected and were evicted seconds later.
            backoff_level = min(
                max(self.reconnect_attempts, self._backoff_level), Config.MAX_RECONNECT_ATTEMPTS
            )
            delay = min(
                Config.BASE_RECONNECT_DELAY * (2**backoff_level), Config.MAX_RECONNECT_DELAY
            )

            self.logger.info(f"Reconnecting in {delay}s (attempt {self.reconnect_attempts + 1})")

            # Cancel any existing timer before creating new one
            if self._reconnect_timer:
                self._reconnect_timer.cancel()

            # Store timer reference so it can be cancelled on disconnect
            self._reconnect_timer = threading.Timer(delay, self._attempt_reconnection)
            self._reconnect_timer.daemon = True  # Don't block process exit
            self._reconnect_timer.start()

    def _attempt_reconnection(self) -> None:
        """Attempt to reconnect to WebSocket.

        Only the bookkeeping runs under self.lock. Stopping the old client joins
        the reader thread that runs our _on_close, and connecting the new one
        makes that thread run our _on_open -> _resubscribe_all(); both take
        self.lock, so doing either while holding it stalls the reconnect until a
        join times out instead of proceeding (issue #1965).
        """
        # Use lock to prevent race with disconnect()
        with self.lock:
            # Clear timer reference since we're now executing
            self._reconnect_timer = None

            # Don't reconnect if we've been stopped (check inside lock to prevent race)
            if not self.running:
                self.logger.debug("Reconnection cancelled - adapter no longer running")
                return

            self.reconnect_attempts += 1

            # CRITICAL: Clean up old WebSocket client to prevent FD leaks. Detach
            # it here so nothing else can reach a client that is about to close.
            old_client = self.ws_client
            self.ws_client = None
            self.connected = False

        if old_client:
            self.logger.debug("Cleaning up old WebSocket client before reconnection")
            try:
                old_client.stop()
            except Exception as cleanup_err:
                self.logger.warning(f"Error cleaning up old WebSocket: {cleanup_err}")

        attempt_client = None
        try:
            # Re-read fresh auth token from database before reconnecting.
            # Flattrade tokens roll over daily at ~3 AM IST; reusing the
            # construction-time token would reconnect with a dead token.
            fresh_token = get_auth_token(self.user_id, bypass_cache=True)
            if fresh_token:
                self.accesstoken = fresh_token
            else:
                self.logger.warning(
                    "Could not fetch fresh auth token on reconnect; using existing token"
                )

            ws_client = self._new_ws_client()

            with self.lock:
                # disconnect() may have run while the old client was closing.
                if not self.running:
                    self.logger.debug("Reconnection cancelled - adapter no longer running")
                    return
                # Publish before connecting: _on_open fires on the reader thread
                # and _resubscribe_all() sends through self.ws_client.
                self.ws_client = ws_client
                attempt_client = ws_client

            self._relay_publish(KIND_CLAIM)
            if ws_client.connect():
                self.connected = True
                self.reconnect_attempts = 0
                self.auth_refresh_retries = 0
                self._long_outage_logged = False
                self.logger.info("Reconnected successfully")
                return
            self.logger.error("Reconnection failed")

        except Exception as e:
            self.logger.error(f"Reconnection error: {e}")

        # A failing socket's close callback can schedule a retry that fires
        # while this connect is still waiting out CONNECTION_TIMEOUT. That
        # newer attempt replaces this client and owns the retries from then on;
        # a timer set here would later tear down the connection it made.
        with self.lock:
            superseded = self.ws_client is not attempt_client
        if superseded:
            self.logger.debug("A newer reconnection attempt replaced this one")
            return

        # Schedule the next attempt here rather than relying on the socket's
        # close callback: an error raised before the socket opened produces no
        # callback at all, and that left the feed down for the day with
        # running still True (issue #2324). _schedule_reconnection() replaces
        # any timer a callback already set, so only one attempt is ever pending.
        self._schedule_reconnection()

    def _resubscribe_all(self):
        """Resubscribe to all active subscriptions after reconnect"""
        with self.lock:
            # Reset reference counts
            self.ws_subscription_refs = {}

            # Collect unique scrips for each subscription type
            touchline_scrips = set()
            depth_scrips = set()

            for subscription in self.subscriptions.values():
                scrip = subscription["scrip"]
                mode = subscription["mode"]

                # Initialize reference count
                if scrip not in self.ws_subscription_refs:
                    self.ws_subscription_refs[scrip] = {"touchline_count": 0, "depth_count": 0}

                if mode in [Config.MODE_LTP, Config.MODE_QUOTE]:
                    if scrip not in touchline_scrips:
                        touchline_scrips.add(scrip)
                    self.ws_subscription_refs[scrip]["touchline_count"] += 1
                elif mode == Config.MODE_DEPTH:
                    if scrip not in depth_scrips:
                        depth_scrips.add(scrip)
                    self.ws_subscription_refs[scrip]["depth_count"] += 1

            # Resubscribe in batches
            if touchline_scrips:
                scrip_list = "#".join(touchline_scrips)
                self.ws_client.subscribe_touchline(scrip_list)
                self.logger.info(
                    f"Resubscribed to {len(touchline_scrips)} touchline scrips with total {sum(self.ws_subscription_refs[s]['touchline_count'] for s in touchline_scrips)} subscriptions"
                )

            if depth_scrips:
                scrip_list = "#".join(depth_scrips)
                self.ws_client.subscribe_depth(scrip_list)
                self.logger.info(
                    f"Resubscribed to {len(depth_scrips)} depth scrips with total {sum(self.ws_subscription_refs[s]['depth_count'] for s in depth_scrips)} subscriptions"
                )

    def _on_message(self, ws, message):
        """Handle incoming market data messages"""
        self.logger.debug(f"[RAW_MESSAGE] {message}")

        try:
            data = json.loads(message)
            msg_type = data.get("t")

            # Handle authentication acknowledgment
            if msg_type == Config.MSG_AUTH:
                self.logger.info(f"Authentication response: {data}")
                return

            # Order updates are not market data: hand them to the Flask
            # process verbatim, where they become order-update events.
            if msg_type == Config.MSG_ORDER_UPDATE:
                self._relay_publish(KIND_ORDER, frame=message)
                return
            if msg_type == Config.MSG_ORDER_UNSUBSCRIBE_ACK:
                return

            # Process market data messages
            if msg_type in (
                Config.MSG_TOUCHLINE_FULL,
                Config.MSG_TOUCHLINE_PARTIAL,
                Config.MSG_DEPTH_FULL,
                Config.MSG_DEPTH_PARTIAL,
            ):
                self._process_market_message(data)
            else:
                self.logger.debug(f"Unknown message type {msg_type}: {data}")

        except json.JSONDecodeError as e:
            self.logger.error(f"JSON decode error: {e}, message: {message}")
        except Exception as e:
            self.logger.error(f"Message processing error: {e}", exc_info=True)

    def _process_market_message(self, data: dict[str, Any]) -> None:
        """Process market data messages with better error handling"""
        try:
            msg_type = data.get("t")
            token = data.get("tk")

            if not msg_type or not token:
                return

            # Issue #1732: route on the full scrip. Every touchline/depth message
            # carries the exchange in 'e' alongside the token in 'tk'; the token
            # alone is ambiguous across exchanges.
            scrip = self._resolve_scrip(data.get("e"), token)
            if not scrip:
                return

            symbol, exchange = self._get_symbol_info(scrip)
            if not symbol:
                return

            matching_subscriptions = self._find_matching_subscriptions(scrip)

            for subscription in matching_subscriptions:
                if self._should_process_message(msg_type, subscription["mode"]):
                    self._process_subscription_message(data, subscription, symbol, exchange, scrip)

        except Exception as e:
            self.logger.error(f"Message processing error: {e}")

    def _resolve_scrip(self, feed_exchange: Any, token: str) -> str | None:
        """Map a feed message's (exchange, token) pair to a subscribed scrip.

        The exchange comes straight from the message's 'e' field, which Flattrade
        sends on every tf/tk/df/dk packet. When it is missing we fall back to the
        token index, but only when that resolves unambiguously - a token shared
        by two subscribed exchanges cannot be routed, and mis-routing it is what
        issue #1732 was about.
        """
        if feed_exchange:
            scrip = f"{feed_exchange}|{token}"
            return scrip if scrip in self.scrip_to_symbol else None

        candidates = self._token_to_scrips.get(token)
        if not candidates:
            return None
        if len(candidates) > 1:
            self.logger.warning(
                f"Feed message for token {token} has no exchange and matches "
                f"{len(candidates)} subscribed scrips ({sorted(candidates)}); dropping "
                f"rather than routing it to the wrong symbol"
            )
            return None
        return next(iter(candidates))

    def _get_symbol_info(self, scrip: str) -> tuple:
        """Get symbol and exchange from scrip"""
        return self.scrip_to_symbol.get(scrip, (None, None))

    def _find_matching_subscriptions(self, scrip: str) -> list[dict]:
        """Find all subscriptions matching the scrip"""
        with self.lock:
            return [sub for sub in self.subscriptions.values() if sub["scrip"] == scrip]

    def _should_process_message(self, msg_type: str, mode: int) -> bool:
        """Determine if message should be processed for given mode"""
        touchline_messages = {Config.MSG_TOUCHLINE_FULL, Config.MSG_TOUCHLINE_PARTIAL}
        depth_messages = {Config.MSG_DEPTH_FULL, Config.MSG_DEPTH_PARTIAL}

        if mode in [Config.MODE_LTP, Config.MODE_QUOTE]:
            return msg_type in touchline_messages
        elif mode == Config.MODE_DEPTH:
            return msg_type in depth_messages

        return False

    def _process_subscription_message(
        self, data: dict, subscription: dict, symbol: str, exchange: str, scrip: str
    ) -> None:
        """Process message for a specific subscription"""
        mode = subscription["mode"]
        msg_type = data.get("t")

        # Normalize data
        normalized_data = self._normalize_market_data(data, msg_type, mode, scrip)
        normalized_data.update(
            {"symbol": symbol, "exchange": exchange, "timestamp": int(time.time() * 1000)}
        )

        # Create topic and publish
        mode_str = {Config.MODE_LTP: "LTP", Config.MODE_QUOTE: "QUOTE", Config.MODE_DEPTH: "DEPTH"}[
            mode
        ]
        topic = f"{exchange}_{symbol}_{mode_str}"

        # Get client count for this subscription
        client_count = subscription.get("client_count", 1)

        self.logger.debug(
            f"[PUBLISH] Publishing {mode_str} data for {symbol} on topic: {topic}, ZMQ port: {self.zmq_port}, client_count: {client_count}"
        )

        # Debug: Check if data is actually being sent
        try:
            # Track published topics
            if not hasattr(self, "_published_topics"):
                self._published_topics = set()

            if topic not in self._published_topics:
                self.logger.info(f"[PUBLISH] First publish for topic: {topic}")
                self._published_topics.add(topic)

            # Publish once - the ZMQ PUB/SUB pattern will deliver to all subscribers
            # The issue is not here but in how subscriptions are found
            self.publish_market_data(topic, normalized_data)

            # Log client count for debugging
            if client_count > 1:
                self.logger.debug(
                    f"[PUBLISH] Published to topic {topic} for {client_count} clients"
                )
        except Exception as e:
            self.logger.error(f"[PUBLISH] Failed to publish data: {e}")

    def _normalize_market_data(
        self, data: dict[str, Any], msg_type: str, mode: int, scrip: str
    ) -> dict[str, Any]:
        """Normalize market data based on mode with improved structure"""
        if scrip:
            # Use cache to handle partial updates
            data = self.market_cache.update(scrip, data)

        # Get mode-specific normalizer
        normalizer = self.normalizers.get(mode)
        if not normalizer:
            self.logger.error(f"No normalizer found for mode {mode}")
            return {}

        return normalizer.normalize(data, msg_type)

    def get_market_data_cache_stats(self) -> dict[str, Any]:
        """Get market data cache statistics"""
        return self.market_cache.get_stats()

    def clear_market_data_cache(self, scrip: str = None) -> None:
        """Clear market data cache for a scrip (``"NFO|65872"``), or all scrips"""
        self.market_cache.clear(scrip)

    # -- order-update relay (issue #2386) ------------------------------------

    def _start_order_relay(self) -> None:
        """Open the relay and start the alive beat. Idempotent."""
        if self._order_relay is None:
            self._order_relay = OrderRelayPublisher(self.user_id, self.actid)
        thread = self._order_relay_thread
        if thread is None or not thread.is_alive():
            self._order_relay_thread = threading.Thread(
                target=self._order_relay_beat,
                daemon=True,
                name=f"flattrade-order-relay-beat-{self.user_id}",
            )
            self._order_relay_thread.start()

    def _order_relay_beat(self) -> None:
        """Say "alive" while this adapter owns the session.

        Sent while running, connected or not: during a reconnect backoff the
        session is still this adapter's to reopen, and a Flask-side socket
        opened in that gap would be evicted by the reconnect anyway.
        """
        while self.running and self._order_relay is not None:
            self._relay_publish(KIND_ALIVE)
            slept = 0.0
            while slept < ALIVE_INTERVAL_SECONDS and self.running and self._order_relay is not None:
                time.sleep(0.5)
                slept += 0.5

    def _stop_order_relay(self) -> None:
        relay = self._order_relay
        self._order_relay = None
        if relay is not None:
            relay.publish(KIND_RELEASE)
            relay.close()

    def _relay_publish(self, kind: str, frame: str | None = None) -> None:
        relay = self._order_relay
        if relay is not None:
            relay.publish(kind, frame=frame)

    def _subscribe_order_updates(self) -> None:
        """Subscribe order updates on this session (doc: t="o", no ack)."""
        client = self.ws_client
        if client is None:
            return
        if client._send_message({"t": "o", "actid": self.actid}, "order update subscribe"):
            self._relay_publish(KIND_READY)

    def unsubscribe_all(self) -> dict[str, Any]:
        """
        Unsubscribe from all active data streams without disconnecting WebSocket.
        This implements the persistent session model for Flattrade to avoid
        server-side session cooldown issues.

        Returns:
            Dict: Response indicating success/failure
        """
        try:
            with self.lock:
                if not self.connected or not self.ws_client:
                    self.logger.warning("Cannot unsubscribe_all: WebSocket not connected")
                    return self._create_error_response("NOT_CONNECTED", "WebSocket not connected")

                # Collect all unique scrips for batch unsubscription
                touchline_scrips = set()
                depth_scrips = set()

                # Group subscriptions by type
                for subscription in self.subscriptions.values():
                    scrip = subscription["scrip"]
                    mode = subscription["mode"]

                    if mode in [Config.MODE_LTP, Config.MODE_QUOTE]:
                        touchline_scrips.add(scrip)
                    elif mode == Config.MODE_DEPTH:
                        depth_scrips.add(scrip)

                # Unsubscribe from touchline data
                if touchline_scrips:
                    scrip_list = "#".join(touchline_scrips)
                    self.logger.info(f"Unsubscribing from {len(touchline_scrips)} touchline scrips")
                    self.ws_client.unsubscribe_touchline(scrip_list)

                # Unsubscribe from depth data
                if depth_scrips:
                    scrip_list = "#".join(depth_scrips)
                    self.logger.info(f"Unsubscribing from {len(depth_scrips)} depth scrips")
                    self.ws_client.unsubscribe_depth(scrip_list)

                # Cancel any pending batch subscription timer - the items would
                # subscribe to scrips we just cleared
                if self.batch_timer:
                    self.batch_timer.cancel()
                    self.batch_timer = None
                self.subscription_queue.clear()

                # Clear all subscription tracking but keep WebSocket connection alive
                subscription_count = len(self.subscriptions)
                self.subscriptions.clear()
                self.scrip_to_symbol.clear()
                self._token_to_scrips.clear()
                self.ws_subscription_refs.clear()

                # Clear market data cache
                self.market_cache.clear()

                self.logger.info(
                    f"Unsubscribed from all {subscription_count} subscriptions. "
                    f"WebSocket connection remains active for fast reconnection."
                )

                return self._create_success_response(
                    f"Unsubscribed from all {subscription_count} subscriptions. Connection kept alive.",
                    unsubscribed_count=subscription_count,
                    connection_status="active",
                )

        except Exception as e:
            self.logger.error(f"Error in unsubscribe_all: {e}")
            return self._create_error_response("UNSUBSCRIBE_ALL_ERROR", str(e))


# Utility functions
def safe_float(value: Any, default: float = 0.0) -> float:
    """Safely convert value to float with default"""
    if value is None or value == "" or value == "-":
        return default
    try:
        return float(value)
    except (ValueError, TypeError):
        return default


def safe_int(value: Any, default: int = 0) -> int:
    """Safely convert value to int with default"""
    if value is None or value == "" or value == "-":
        return default
    try:
        return int(float(value))
    except (ValueError, TypeError):
        return default
