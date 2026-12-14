"""
Shoonya WebSocket Adapter for OpenAlgo
Handles market data streaming from Shoonya broker
"""

import json
import os
import sys
import threading
import time
import uuid
from collections import Counter
from typing import Any

from database.auth_db import get_auth_token
from utils.logging import get_logger

# Add parent directory to path to allow imports
sys.path.append(os.path.join(os.path.dirname(__file__), "../../../"))

from websocket_proxy.base_adapter import BaseBrokerWebSocketAdapter
from websocket_proxy.mapping import SymbolMapper

from .shoonya_mapping import ShoonyaExchangeMapper
from .shoonya_websocket import ShoonyaWebSocket


# Configuration constants
class Config:
    MAX_RECONNECT_ATTEMPTS = 10
    BASE_RECONNECT_DELAY = 5
    MAX_RECONNECT_DELAY = 60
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


class MarketDataCache:
    """Manages market data caching with thread safety.

    Keyed by scrip (``"NFO|65872"``), never by the bare token. Shoonya tokens
    are unique only within an exchange, so a token-keyed cache merges two
    different instruments into one slot — see issue #1732.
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

    # L3 fix: Removed unused depth_prices, depth_quantities, depth_orders variables
    def _merge_data(self, cached: dict, new: dict, scrip: str) -> dict:
        """Smart merge logic for market data"""
        merged = cached.copy()

        for key, value in new.items():
            if self._should_preserve_cached_value(key, value, cached):
                continue
            merged[key] = value

        return merged

    def _should_preserve_cached_value(self, key: str, new_value: Any, cached: dict) -> bool:
        """Determine if cached value should be preserved over new value"""
        # Preserve non-zero OHLC values when new value is zero
        if key in ["o", "h", "l", "c", "ap"] and self._is_zero_value(new_value):
            cached_value = cached.get(key)
            return cached_value is not None and not self._is_zero_value(cached_value)
        return False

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
            # SA-R7-6 fix: Include last_trade_time for consistency with Quote/Depth
            "last_trade_time": data.get("ltt"),
            "shoonya_timestamp": safe_int(data.get("ft")),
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
            "shoonya_timestamp": safe_int(data.get("ft")),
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
            "shoonya_timestamp": safe_int(data.get("ft")),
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
                    "open_interest": safe_int(data.get("toi")),
                }
            )

        return result


class ShoonyaWebSocketAdapter(BaseBrokerWebSocketAdapter):
    """Shoonya WebSocket adapter with improved structure and error handling"""

    def __init__(self):
        super().__init__()
        self.logger = get_logger("shoonya_websocket")
        self._setup_adapter()
        self._setup_market_cache()
        self._setup_connection_management()
        self._setup_normalizers()

    def _setup_adapter(self):
        """Initialize adapter-specific settings"""
        self.user_id = None
        self.broker_name = "shoonya"
        self.ws_client = None

    def _setup_market_cache(self):
        """Initialize market data caching system.

        Every routing structure is keyed by scrip (``"NFO|65872"``), not by the
        bare token: Shoonya tokens are unique only within an exchange, and the
        live master contract carries thousands of cross-exchange duplicates
        (NSE/CDS, BSE_INDEX/NSE, BSE/MCX). Token-keyed routing merged two
        instruments into one slot and published one symbol's price under the
        other's topic — issue #1732.
        """
        self.market_cache = MarketDataCache()
        self.scrip_to_symbol = {}  # scrip -> (symbol, exchange)
        self.ws_subscription_refs = {}  # Reference counting for WebSocket subscriptions
        # SA-R7-10 fix: Index for O(1) subscription lookup by scrip on hot message path
        self._scrip_to_cids = {}  # scrip -> set of correlation_ids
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
        self._reconnecting = False
        self._reconnect_timer = None
        self._resub_thread = None

        # Subscription batch debounce — coalesce rapid subscribe()/unsubscribe()
        # calls into a single batched WS message. Pending entries are
        # (scrip, ws_call) tuples where ws_call is "touchline" or "depth".
        # Leading-edge debounce: the FIRST call after a quiet period flushes
        # immediately (no debounce wait), so a single-symbol UI click pays
        # ~0ms adapter overhead. Subsequent calls within `_batch_delay` of
        # the last flush wait it out so they coalesce — that's how the
        # /optionchain 42-symbol burst still hits a single WS frame.
        self._sub_queue: list[tuple[str, str]] = []
        self._unsub_queue: list[tuple[str, str]] = []
        self._sub_batch_timer: threading.Timer | None = None
        self._unsub_batch_timer: threading.Timer | None = None
        self._last_sub_flush_at: float = 0.0
        self._last_unsub_flush_at: float = 0.0
        self._batch_delay = 0.5
        # Exact unsubscribe calls are synchronous at the broker-send boundary.
        # This marker prevents a concurrent subscribe from treating a feed that
        # is being released as already active without sending its own request.
        self._pending_ws_unsubscribes: set[tuple[str, str]] = set()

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
        """Initialize connection with Shoonya WebSocket API"""
        self.user_id = user_id
        self.broker_name = broker_name

        # Get Shoonya credentials
        # BROKER_API_KEY format: userid:::client_id
        full_api_key = os.getenv("BROKER_API_KEY", "")
        if full_api_key and ":::" in full_api_key:
            self.actid = full_api_key.split(":::")[0]  # Trading user ID
        elif full_api_key:
            self.actid = full_api_key
        else:
            self.actid = user_id

        # Get auth token from database
        self.susertoken = get_auth_token(user_id, bypass_cache=True)

        if not self.actid or not self.susertoken:
            self.logger.error(f"Missing Shoonya credentials for user {user_id}")
            raise ValueError(f"Missing Shoonya credentials for user {user_id}")

        self.logger.info(f"Using Shoonya credentials - User ID: {self.actid}")

        # Stop any client left over from a previous initialize() before
        # replacing it. Overwriting a live client orphans it: its socket stays
        # ESTABLISHED and its threads keep running with nothing left holding a
        # reference to call stop().
        with self.lock:
            stale_ws = self.ws_client
            self.ws_client = None
        if stale_ws is not None:
            self.logger.warning(
                "initialize() called with an existing WebSocket client; "
                "stopping it before creating a replacement"
            )
            try:
                stale_ws.stop()
            except Exception as e:
                self.logger.error(f"Error stopping previous WebSocket client: {e}")

        # Initialize WebSocket client
        self.ws_client = ShoonyaWebSocket(
            user_id=self.actid,
            actid=self.actid,
            susertoken=self.susertoken,
            on_message=self._on_message,
            on_error=self._on_error,
            on_close=self._on_close,
            on_open=self._on_open,
        )

        self.running = True

    def connect(self) -> None:
        """Establish connection to Shoonya WebSocket endpoint"""
        if not self.ws_client:
            self.logger.error("WebSocket client not initialized. Call initialize() first.")
            return

        self.logger.info("Connecting to Shoonya WebSocket...")
        connected = self.ws_client.connect()

        if connected:
            # connected flag is set by _on_open callback after auth succeeds
            # SA-11 fix: Set reconnect_attempts under lock for thread safety
            with self.lock:
                self.reconnect_attempts = 0
            self.logger.info("Connected to Shoonya WebSocket successfully")
        else:
            raise ConnectionError("Failed to connect to Shoonya WebSocket")

    # SA-2 fix: Join timer thread so in-flight _attempt_reconnection finishes before cleanup
    # SA-R6-1 fix: Also join resub thread to prevent races with cleanup
    def disconnect(self) -> None:
        """Disconnect from Shoonya WebSocket endpoint"""
        timer_to_join = None
        resub_to_join = None
        with self.lock:
            self.running = False
            self.connected = False
            self._reconnecting = False
            if self._reconnect_timer:
                self._reconnect_timer.cancel()
                timer_to_join = self._reconnect_timer
                self._reconnect_timer = None
            if self._sub_batch_timer:
                self._sub_batch_timer.cancel()
                self._sub_batch_timer = None
            if self._unsub_batch_timer:
                self._unsub_batch_timer.cancel()
                self._unsub_batch_timer = None
            self._sub_queue.clear()
            self._unsub_queue.clear()
            self._pending_ws_unsubscribes.clear()
            resub_to_join = self._resub_thread
            ws_to_stop = self.ws_client
            self.ws_client = None
            self.subscriptions.clear()
            self.scrip_to_symbol.clear()
            self.ws_subscription_refs.clear()
            self._scrip_to_cids.clear()
            self._token_to_scrips.clear()

        # Wait for timer thread to finish (may be executing _attempt_reconnection)
        if timer_to_join and timer_to_join.is_alive():
            timer_to_join.join(timeout=5)

        # Wait for resub thread to finish
        if resub_to_join and resub_to_join.is_alive():
            resub_to_join.join(timeout=5)
        # SA-R8-5 fix: Null stale thread reference after join
        with self.lock:
            if self._resub_thread is resub_to_join:
                self._resub_thread = None

        try:
            if ws_to_stop:
                try:
                    ws_to_stop.stop()
                except Exception as e:
                    self.logger.error(f"Error stopping WebSocket: {e}")

            self.market_cache.clear()
        finally:
            try:
                self.cleanup_zmq()
            except Exception as e:
                self.logger.error(f"Error cleaning up ZMQ: {e}")

        self.logger.info("Disconnected from Shoonya WebSocket")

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

            # SA-6 fix: Use 16 chars (64 bits) to reduce collision risk at scale
            unique_id = str(uuid.uuid4())[:16]
            correlation_id = f"{symbol}_{exchange}_{mode}_{unique_id}"
            base_correlation_id = f"{symbol}_{exchange}_{mode}"

            # Collect what to do under lock, execute WS calls outside
            need_ws_subscribe = False
            with self.lock:
                # M7 fix: Use trailing underscore in prefix match to avoid false positives
                already_ws_subscribed = any(
                    cid.startswith(f"{base_correlation_id}_")
                    for cid in self.subscriptions.keys()
                )

                if already_ws_subscribed:
                    self.logger.info(
                        f"[SUBSCRIBE] WebSocket already subscribed for {base_correlation_id}, adding client subscription {correlation_id}"
                    )
                else:
                    self.logger.info(
                        f"[SUBSCRIBE] New WebSocket subscription needed for {correlation_id}"
                    )

                scrip = subscription["scrip"]
                ws_call = self._ws_call_for_mode(mode)
                if ws_call and (scrip, ws_call) in self._pending_ws_unsubscribes:
                    return self._create_error_response(
                        "SUBSCRIPTION_BUSY",
                        f"Broker release is in progress for {symbol}.{exchange}; retry subscription",
                    )

                # Store the subscription only after any in-flight release check.
                self.subscriptions[correlation_id] = subscription
                self.scrip_to_symbol[scrip] = (
                    subscription["symbol"],
                    subscription["exchange"],
                )
                # Maintain scrip → correlation_id index
                if scrip not in self._scrip_to_cids:
                    self._scrip_to_cids[scrip] = set()
                self._scrip_to_cids[scrip].add(correlation_id)
                # Maintain token → scrip index for exchange-less feed messages
                token = subscription["token"]
                if token not in self._token_to_scrips:
                    self._token_to_scrips[token] = set()
                self._token_to_scrips[token].add(scrip)

                if self.connected and not already_ws_subscribed:
                    need_ws_subscribe = True
                elif not self.connected:
                    self.logger.warning(
                        f"[SUBSCRIBE] Not connected, cannot subscribe to {subscription['scrip']}"
                    )

            # Network I/O outside lock
            if need_ws_subscribe:
                self._websocket_subscribe(subscription)
                self.logger.info(
                    f"[SUBSCRIBE] WebSocket subscription sent for {subscription['scrip']}"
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
        """Unsubscribe after the broker WebSocket send succeeds.

        The last exact owner stays in every local index until the synchronous
        broker release path succeeds. A failed or absent socket therefore
        leaves enough state for the proxy to retry or disconnect safely.
        """
        base_correlation_id = f"{symbol}_{exchange}_{mode}"

        with self.lock:
            matching_subscriptions = [
                (cid, sub)
                for cid, sub in self.subscriptions.items()
                if cid.startswith(f"{base_correlation_id}_")
            ]

            if not matching_subscriptions:
                return self._create_error_response(
                    "NOT_SUBSCRIBED", f"Not subscribed to {symbol}.{exchange}"
                )

            correlation_id, subscription = matching_subscriptions[0]
            is_last = len(matching_subscriptions) == 1

            if not is_last:
                self._remove_subscription_locked(correlation_id, subscription)
                return self._create_success_response(
                    f"Unsubscribed from {symbol}.{exchange}",
                    symbol=symbol,
                    exchange=exchange,
                    mode=mode,
                )

            scrip = subscription["scrip"]
            ws_call = self._ws_call_for_mode(subscription["mode"])
            if ws_call is None:
                return self._create_error_response(
                    "INVALID_MODE",
                    f"Unsupported subscription mode {subscription['mode']}",
                )

            pending_key = (scrip, ws_call)
            if pending_key in self._pending_ws_unsubscribes:
                return self._create_error_response(
                    "UNSUBSCRIPTION_IN_PROGRESS",
                    f"Broker release already in progress for {scrip}",
                )
            # Claim the broker release while ownership is still observed under
            # the same lock. A concurrent subscribe must never slip between
            # the last-owner decision and the remote release boundary.
            self._pending_ws_unsubscribes.add(pending_key)

        try:
            # Network I/O is deliberately outside the adapter state lock.
            broker_result = self._websocket_unsubscribe(subscription)
            if broker_result.get("status") != "success":
                return broker_result

            with self.lock:
                if correlation_id not in self.subscriptions:
                    return self._create_error_response(
                        "UNSUBSCRIPTION_RACE",
                        f"Subscription ownership changed for {symbol}.{exchange}",
                    )
                scrip_to_clear = self._remove_subscription_locked(
                    correlation_id, subscription
                )

            if scrip_to_clear:
                self.market_cache.clear(scrip_to_clear)

            return self._create_success_response(
                f"Unsubscribed from {symbol}.{exchange}",
                symbol=symbol,
                exchange=exchange,
                mode=mode,
            )
        finally:
            with self.lock:
                self._pending_ws_unsubscribes.discard(pending_key)

    @staticmethod
    def _ws_call_for_mode(mode: int) -> str | None:
        if mode in (Config.MODE_LTP, Config.MODE_QUOTE):
            return "touchline"
        if mode == Config.MODE_DEPTH:
            return "depth"
        return None

    def _remove_subscription_locked(
        self, correlation_id: str, subscription: dict[str, Any]
    ) -> str | None:
        """Commit one local owner removal. Caller must hold ``self.lock``."""
        self.subscriptions.pop(correlation_id, None)
        scrip = subscription["scrip"]
        cids = self._scrip_to_cids.get(scrip)
        if cids is not None:
            cids.discard(correlation_id)
            if not cids:
                self._scrip_to_cids.pop(scrip, None)

        if scrip in self._scrip_to_cids:
            return None

        self.scrip_to_symbol.pop(scrip, None)
        token = subscription["token"]
        scrips_for_token = self._token_to_scrips.get(token)
        if scrips_for_token is not None:
            scrips_for_token.discard(scrip)
            if not scrips_for_token:
                self._token_to_scrips.pop(token, None)
        return scrip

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
        shoonya_exchange = ShoonyaExchangeMapper.to_shoonya_exchange(brexchange)
        # SM-R7-1 fix: Validate exchange mapping to prevent "None|token" scrip strings
        if not shoonya_exchange:
            raise ValueError(f"Unsupported exchange: {brexchange}")
        scrip = f"{shoonya_exchange}|{token}"

        return {
            "symbol": symbol,
            "exchange": exchange,
            "mode": mode,
            "depth_level": depth_level,
            "token": token,
            "scrip": scrip,
        }

    def _websocket_subscribe(self, subscription: dict) -> None:
        """Update ref counts and enqueue scrip into the subscription batch.
        Leading-edge dispatch: if it's been at least `_batch_delay` since the
        last flush, send the batch immediately so a single-symbol click pays
        ~0ms of adapter overhead. Otherwise schedule a flush for the end of
        the current debounce window so a burst of calls coalesces into one
        WS frame."""
        scrip = subscription["scrip"]
        mode = subscription["mode"]

        ws_call = None
        flush_now = False
        with self.lock:
            if scrip not in self.ws_subscription_refs:
                self.ws_subscription_refs[scrip] = {"touchline_count": 0, "depth_count": 0}

            if mode in [Config.MODE_LTP, Config.MODE_QUOTE]:
                if self.ws_subscription_refs[scrip]["touchline_count"] == 0:
                    ws_call = "touchline"
                self.ws_subscription_refs[scrip]["touchline_count"] += 1
            elif mode == Config.MODE_DEPTH:
                if self.ws_subscription_refs[scrip]["depth_count"] == 0:
                    ws_call = "depth"
                self.ws_subscription_refs[scrip]["depth_count"] += 1

            if ws_call:
                self._sub_queue.append((scrip, ws_call))
                flush_now = self._schedule_sub_flush_locked()

        if flush_now:
            # Outside the lock — _flush_subscription_batch reacquires it.
            self._flush_subscription_batch()

    def _schedule_sub_flush_locked(self) -> bool:
        """Decide whether to flush the subscribe queue now (leading edge) or
        schedule a timer for the end of the current debounce window.
        Caller must hold self.lock. Returns True if the caller should call
        _flush_subscription_batch synchronously after releasing the lock."""
        elapsed = time.time() - self._last_sub_flush_at
        if elapsed >= self._batch_delay:
            # Quiet window — flush immediately. Mark the time now so any
            # racing call within _batch_delay schedules a timer instead.
            self._last_sub_flush_at = time.time()
            if self._sub_batch_timer:
                self._sub_batch_timer.cancel()
                self._sub_batch_timer = None
            return True
        # In the debounce window — ensure a timer is scheduled to flush
        # at the end of it. Don't restart an already-running timer (that
        # would push the deadline back indefinitely under sustained load).
        if self._sub_batch_timer is None:
            delay = max(0.0, self._batch_delay - elapsed)
            self._sub_batch_timer = threading.Timer(delay, self._flush_subscription_batch)
            self._sub_batch_timer.daemon = True
            self._sub_batch_timer.start()
        return False

    def _schedule_unsub_flush_locked(self) -> bool:
        """Mirror of _schedule_sub_flush_locked for the unsubscribe queue."""
        elapsed = time.time() - self._last_unsub_flush_at
        if elapsed >= self._batch_delay:
            self._last_unsub_flush_at = time.time()
            if self._unsub_batch_timer:
                self._unsub_batch_timer.cancel()
                self._unsub_batch_timer = None
            return True
        if self._unsub_batch_timer is None:
            delay = max(0.0, self._batch_delay - elapsed)
            self._unsub_batch_timer = threading.Timer(
                delay, self._flush_unsubscription_batch
            )
            self._unsub_batch_timer.daemon = True
            self._unsub_batch_timer.start()
        return False

    def _reconcile_queues_locked(self) -> None:
        """Cancel matching (scrip, ws_call) pairs that appear in both
        _sub_queue and _unsub_queue. A subscribe followed by an unsubscribe
        within the same debounce window has no net effect on the broker;
        sending the pair wastes a round trip and — since the two queues
        drain on independent timers — risks leaking a broker subscription
        with no local tracking if the unsub flushes before the sub.
        Caller must hold self.lock."""
        if not (self._sub_queue and self._unsub_queue):
            return
        cancel = Counter(self._sub_queue) & Counter(self._unsub_queue)
        if not cancel:
            return

        def filter_queue(
            queue: list[tuple[str, str]], to_cancel: Counter
        ) -> list[tuple[str, str]]:
            remaining = Counter(to_cancel)
            out: list[tuple[str, str]] = []
            for entry in queue:
                if remaining.get(entry, 0) > 0:
                    remaining[entry] -= 1
                    continue
                out.append(entry)
            return out

        self._sub_queue = filter_queue(self._sub_queue, cancel)
        self._unsub_queue = filter_queue(self._unsub_queue, cancel)

    def _flush_subscription_batch(self) -> None:
        """Drain _sub_queue, group by ws_call type, and hand off to the WS
        layer's batched API which chunks and paces the actual sends."""
        with self.lock:
            self._sub_batch_timer = None
            self._reconcile_queues_locked()
            if not self._sub_queue:
                return
            queue_snapshot = self._sub_queue
            self._sub_queue = []
            self._last_sub_flush_at = time.time()
            ws = self.ws_client

        if not ws:
            self.logger.warning(
                f"[BATCH_SUBSCRIBE] No WS client; dropping {len(queue_snapshot)} pending subs "
                f"(will be re-sent on reconnect via resubscribe_all)"
            )
            return

        touchline_scrips: list[str] = []
        depth_scrips: list[str] = []
        seen_touchline: set[str] = set()
        seen_depth: set[str] = set()

        # Dedupe within the batch — multiple correlation IDs for the same
        # scrip/mode collapse to one WS subscription.
        for scrip, ws_call in queue_snapshot:
            if ws_call == "touchline" and scrip not in seen_touchline:
                seen_touchline.add(scrip)
                touchline_scrips.append(scrip)
            elif ws_call == "depth" and scrip not in seen_depth:
                seen_depth.add(scrip)
                depth_scrips.append(scrip)

        try:
            if touchline_scrips:
                self.logger.info(
                    f"[BATCH_SUBSCRIBE] Sending {len(touchline_scrips)} touchline scrips"
                )
                ws.subscribe_touchline_scrips(touchline_scrips)
            if depth_scrips:
                self.logger.info(
                    f"[BATCH_SUBSCRIBE] Sending {len(depth_scrips)} depth scrips"
                )
                ws.subscribe_depth_scrips(depth_scrips)
        except Exception as e:
            self.logger.error(
                f"Error queueing batch subscription: {e}; subscriptions retained "
                f"in adapter and will be re-sent on reconnect"
            )

    def _websocket_unsubscribe(self, subscription: dict) -> dict[str, Any]:
        """Release one WS reference transactionally at the send boundary.

        Shared touchline/depth references are local-only decrements. The last
        reference is queued and synchronously flushed; its ref remains intact
        until the underlying socket send reports success. The caller owns the
        matching in-flight release marker across this operation.
        """
        scrip = subscription["scrip"]
        mode = subscription["mode"]
        ws_call = self._ws_call_for_mode(mode)
        if ws_call is None:
            return self._create_error_response(
                "INVALID_MODE", f"Unsupported subscription mode {mode}"
            )

        with self.lock:
            refs = self.ws_subscription_refs.get(scrip)
            count_key = f"{ws_call}_count"
            current = refs.get(count_key, 0) if refs else 0

            if current <= 0:
                # A subscription established while disconnected never reached
                # the broker and therefore needs no remote release.
                if not self.connected or not self.ws_client:
                    return self._create_success_response(
                        f"No active broker reference for {scrip}"
                    )
                return self._create_error_response(
                    "UNSUBSCRIPTION_STATE_ERROR",
                    f"Missing broker reference for {scrip}",
                )

            if current > 1:
                refs[count_key] = current - 1
                return self._create_success_response(
                    f"Released shared local reference for {scrip}"
                )

            pending_key = (scrip, ws_call)
            if pending_key not in self._unsub_queue:
                self._unsub_queue.append(pending_key)
            if self._unsub_batch_timer:
                self._unsub_batch_timer.cancel()
                self._unsub_batch_timer = None

        result = self._flush_unsubscription_batch(required_entry=pending_key)
        if result.get("status") != "success":
            return result

        with self.lock:
            refs = self.ws_subscription_refs.get(scrip)
            if refs:
                refs[count_key] = max(0, refs.get(count_key, 0) - 1)
                if (
                    refs.get("touchline_count", 0) <= 0
                    and refs.get("depth_count", 0) <= 0
                ):
                    self.ws_subscription_refs.pop(scrip, None)
        return self._create_success_response(f"Broker release sent for {scrip}")

    def _restore_unsubscription_queue(
        self,
        queue_snapshot: list[tuple[str, str]],
        *,
        insert_at: int | None = None,
    ) -> None:
        """Restore unacknowledged work at its prior queue boundary."""
        with self.lock:
            if insert_at is None:
                self._unsub_queue = queue_snapshot + self._unsub_queue
            else:
                offset = min(max(0, insert_at), len(self._unsub_queue))
                self._unsub_queue[offset:offset] = queue_snapshot

    @staticmethod
    def _send_unsubscription_batches(
        ws: Any, ws_call: str, scrips: list[str]
    ) -> bool:
        """Send synchronously without exceeding the broker's frame bound."""
        sender = (
            ws.unsubscribe_touchline
            if ws_call == "touchline"
            else ws.unsubscribe_depth
        )
        try:
            batch_size = max(1, int(getattr(ws, "MAX_SCRIPS_PER_BATCH", 100)))
        except (TypeError, ValueError):
            batch_size = 100

        for offset in range(0, len(scrips), batch_size):
            batch = scrips[offset : offset + batch_size]
            if not sender("#".join(batch)):
                return False
        return True

    def _flush_unsubscription_batch(
        self, *, required_entry: tuple[str, str] | None = None
    ) -> dict[str, Any]:
        """Synchronously send queued work at one caller's result boundary."""
        with self.lock:
            self._unsub_batch_timer = None
            self._reconcile_queues_locked()
            if not self._unsub_queue:
                return self._create_success_response("No broker releases pending")
            restore_index: int | None = None
            if required_entry is None:
                queue_snapshot = list(self._unsub_queue)
                self._unsub_queue = []
            else:
                try:
                    restore_index = self._unsub_queue.index(required_entry)
                except ValueError:
                    return self._create_success_response(
                        "No exact broker release pending"
                    )
                queue_snapshot = [self._unsub_queue.pop(restore_index)]
            self._last_unsub_flush_at = time.time()
            ws = self.ws_client
            connected = self.connected

        if not ws or not connected:
            self._restore_unsubscription_queue(
                queue_snapshot, insert_at=restore_index
            )
            return self._create_error_response(
                "NOT_CONNECTED", "WebSocket not connected"
            )

        touchline_scrips: list[str] = []
        depth_scrips: list[str] = []
        seen_touchline: set[str] = set()
        seen_depth: set[str] = set()

        for scrip, ws_call in queue_snapshot:
            if ws_call == "touchline" and scrip not in seen_touchline:
                seen_touchline.add(scrip)
                touchline_scrips.append(scrip)
            elif ws_call == "depth" and scrip not in seen_depth:
                seen_depth.add(scrip)
                depth_scrips.append(scrip)

        try:
            if touchline_scrips:
                self.logger.info(
                    f"[BATCH_UNSUBSCRIBE] Sending {len(touchline_scrips)} touchline scrips"
                )
                if not self._send_unsubscription_batches(
                    ws, "touchline", touchline_scrips
                ):
                    raise RuntimeError("touchline broker send was not acknowledged")
            if depth_scrips:
                self.logger.info(
                    f"[BATCH_UNSUBSCRIBE] Sending {len(depth_scrips)} depth scrips"
                )
                if not self._send_unsubscription_batches(ws, "depth", depth_scrips):
                    raise RuntimeError("depth broker send was not acknowledged")
        except Exception as e:
            self.logger.error(f"Error queueing batch unsubscription: {e}")
            self._restore_unsubscription_queue(
                queue_snapshot, insert_at=restore_index
            )
            return self._create_error_response("UNSUBSCRIPTION_ERROR", str(e))

        return self._create_success_response(
            "Broker unsubscription batch sent",
            unsubscribed_count=len(queue_snapshot),
        )

    # SA-1 fix: Don't reset _reconnecting here — let _attempt_reconnection own that flag
    # SA-7 fix: Move _resubscribe_all to background thread to avoid blocking WS message thread
    # SA-R6-1 fix: Store thread reference so disconnect/cleanup can join it
    # SA-R7-3 fix: Join previous resub thread before starting new one
    def _on_open(self, ws):
        """Handle WebSocket connection open — set connected under lock, then resubscribe"""
        self.logger.info("Connected to Shoonya WebSocket")
        resub = threading.Thread(
            target=self._resubscribe_all, daemon=True, name="ShoonyaResub"
        )
        should_start = False
        with self.lock:
            self.connected = True
            old_resub = self._resub_thread
            if self.running:
                self._resub_thread = resub
                should_start = True
        # Wait for any previous resub thread to avoid concurrent resubscription
        if old_resub and old_resub.is_alive():
            old_resub.join(timeout=5)
        if should_start:
            resub.start()

    def _on_error(self, ws, error):
        """Handle WebSocket connection error.
        Phase 4a: detect auth-failure error messages (401/403/"unauthorized"/
        "session expired"/"invalid token") and stop the reconnect loop. The
        close callback owns the actual reconnect scheduling — we just set the
        running flag here so it short-circuits."""
        self.logger.error(f"Shoonya WebSocket error: {error}")

        # is_auth_error() inherited from BaseBrokerWebSocketAdapter
        if self.is_auth_error(error):
            self.logger.error(
                "Auth-failure error detected on Shoonya WS; stopping reconnect "
                "loop to avoid hammering broker IP with dead-token requests"
            )
            with self.lock:
                self.running = False
                self._reconnecting = False
                if self._reconnect_timer:
                    self._reconnect_timer.cancel()
                    self._reconnect_timer = None

    # M1 fix: connected=False inside lock block to prevent TOCTOU
    def _on_close(self, ws, close_status_code, close_msg):
        """Handle WebSocket connection close with reconnection guard.
        Phase 4a: short-circuit reconnect when the underlying close was caused
        by an auth-failure ack (running=False already set by WS layer) or the
        close-status text matches an auth-error pattern."""
        self.logger.info(f"Shoonya WebSocket connection closed: {close_status_code} - {close_msg}")

        # Detect auth-failure paths before deciding to reconnect:
        # 1. WS layer flagged auth_failed in _handle_auth_response (status != "OK")
        # 2. Close message matches a generic auth-error pattern
        ws_client = self.ws_client
        ws_layer_auth_failed = bool(
            ws_client is not None and getattr(ws_client, "auth_failed", False)
        )
        close_text_auth_failed = self.is_auth_error(close_msg) or self.is_auth_error(
            str(close_status_code)
        )

        if ws_layer_auth_failed or close_text_auth_failed:
            reason = (
                getattr(ws_client, "auth_failure_reason", None)
                if ws_layer_auth_failed
                else f"{close_status_code} {close_msg}"
            )
            self.logger.error(
                f"Auth failure on Shoonya WS ({reason}); stopping reconnect loop. "
                f"User must re-login to refresh the auth token."
            )
            with self.lock:
                self.connected = False
                self.running = False
                self._reconnecting = False
                if self._reconnect_timer:
                    self._reconnect_timer.cancel()
                    self._reconnect_timer = None
            return

        with self.lock:
            self.connected = False
            if not self.running:
                return
            if self._reconnecting:
                self.logger.debug("Reconnection already in progress, skipping")
                return
            self._reconnecting = True

        self._schedule_reconnection()

    def _schedule_reconnection(self) -> None:
        """Schedule reconnection with exponential backoff"""
        with self.lock:
            if not self.running:
                self._reconnecting = False
                return
            if self.reconnect_attempts >= Config.MAX_RECONNECT_ATTEMPTS:
                self.logger.error("Maximum reconnection attempts reached")
                self.running = False
                self._reconnecting = False
                return

            delay = min(
                Config.BASE_RECONNECT_DELAY * (2 ** self.reconnect_attempts),
                Config.MAX_RECONNECT_DELAY,
            )

            self.logger.info(f"Reconnecting in {delay}s (attempt {self.reconnect_attempts + 1})")

            # Cancel existing timer before creating new one
            if self._reconnect_timer:
                self._reconnect_timer.cancel()

            self._reconnect_timer = threading.Timer(delay, self._attempt_reconnection)
            self._reconnect_timer.daemon = True
            self._reconnect_timer.start()

    def _attempt_reconnection(self) -> None:
        """Attempt to reconnect to WebSocket"""
        # C1 fix: Single atomic lock block for decision + snapshot to prevent
        # race with disconnect() between separate lock acquisitions.
        with self.lock:
            self._reconnect_timer = None
            if not self.running:
                self._reconnecting = False
                return
            self.reconnect_attempts += 1
            old_ws = self.ws_client
            self.ws_client = None

        # C2 fix: Track outcome so finally can reset _reconnecting if neither
        # success nor a retry timer was scheduled (prevents permanent blocking).
        reconnect_succeeded = False
        scheduled_retry = False
        try:
            # Stop old client outside lock (network I/O)
            if old_ws:
                try:
                    old_ws.stop()
                except Exception as e:
                    self.logger.warning(f"Error stopping old WebSocket: {e}")

            # Fetch fresh auth token from database
            fresh_token = get_auth_token(self.user_id, bypass_cache=True)

            # SA-R6-5 fix: Re-check running before creating new client
            # SA-R6-4 fix: Write susertoken under lock
            # SA-R7-1 fix: Snapshot susertoken under lock to prevent stale read
            with self.lock:
                if not self.running:
                    self._reconnecting = False
                    return
                if fresh_token:
                    self.susertoken = fresh_token
                current_token = self.susertoken

            # Recreate WebSocket client using snapshotted token
            new_client = ShoonyaWebSocket(
                user_id=self.actid,
                actid=self.actid,
                susertoken=current_token,
                on_message=self._on_message,
                on_error=self._on_error,
                on_close=self._on_close,
                on_open=self._on_open,
            )

            # SA-R6-5 fix: Check running again before assigning and connecting
            # SA-R7-2 fix: Stop new client if running became False to prevent leak
            with self.lock:
                if not self.running:
                    self._reconnecting = False
                    try:
                        new_client.stop()
                    except Exception:
                        pass
                    return
                self.ws_client = new_client

            if new_client.connect():
                # SA-1 fix: Reset _reconnecting here (not in _on_open) to prevent
                # race where _on_close fires between _on_open and this code
                with self.lock:
                    self._reconnecting = False
                    self.reconnect_attempts = 0
                    # R9-MEDIUM-1 fix: If connection dropped between _on_open and
                    # here, _on_close was suppressed (saw _reconnecting=True).
                    # Re-check and schedule a fresh reconnection if needed.
                    connection_lost = not self.connected and self.running
                    if connection_lost:
                        self._reconnecting = True

                if connection_lost:
                    self.logger.warning(
                        "Connection lost during reconnection handoff, retrying"
                    )
                    self._schedule_reconnection()
                    scheduled_retry = True
                else:
                    reconnect_succeeded = True
                    self.logger.info("Reconnected successfully")
            else:
                # Phase 4a: distinguish "auth-rejected with fresh token" from
                # transient TCP/timeout failures. If auth failed even with a
                # freshly-fetched DB token, re-login is required — don't keep
                # hammering the broker.
                if getattr(new_client, "auth_failed", False):
                    self.logger.error(
                        f"Reconnection auth-rejected with fresh token "
                        f"({new_client.auth_failure_reason}); stopping reconnect "
                        f"loop. User must re-login."
                    )
                    with self.lock:
                        self.running = False
                        self._reconnecting = False
                else:
                    self.logger.error("Reconnection failed")
                    self._schedule_reconnection()
                    scheduled_retry = True

        except Exception as e:
            self.logger.error(f"Reconnection error: {e}")
            try:
                self._schedule_reconnection()
                scheduled_retry = True
            except Exception as e2:
                self.logger.error(f"Failed to schedule reconnection: {e2}")
        finally:
            # Reset _reconnecting only if we failed without scheduling a retry.
            # On success, it was reset above (SA-R6-7). If a retry timer is
            # pending, keep it True so _on_close doesn't spawn a duplicate chain.
            if not reconnect_succeeded and not scheduled_retry:
                with self.lock:
                    self._reconnecting = False

    def _resubscribe_all(self):
        """Resubscribe to all active subscriptions after reconnect"""
        # SA-15 fix: Clear stale cache from before disconnect
        self.market_cache.clear()

        with self.lock:
            # SA-R6-2 fix: Use clear() to keep same dict identity
            self.ws_subscription_refs.clear()

            # Collect unique scrips for each subscription type
            touchline_scrips = set()
            depth_scrips = set()

            # SA-R8-2 note: _scrip_to_cids is NOT rebuilt here because this method
            # does NOT modify self.subscriptions. The index remains valid.
            for subscription in self.subscriptions.values():
                scrip = subscription["scrip"]
                mode = subscription["mode"]

                # Initialize reference count
                if scrip not in self.ws_subscription_refs:
                    self.ws_subscription_refs[scrip] = {"touchline_count": 0, "depth_count": 0}

                # SA-R8-1 fix: Set count to 1 (not +=1) — ref count reflects
                # unique WS subscriptions, not per-correlation-id count.
                # Multiple correlation IDs for the same scrip/mode share one WS sub.
                if mode in [Config.MODE_LTP, Config.MODE_QUOTE]:
                    touchline_scrips.add(scrip)
                    self.ws_subscription_refs[scrip]["touchline_count"] = 1
                elif mode == Config.MODE_DEPTH:
                    depth_scrips.add(scrip)
                    self.ws_subscription_refs[scrip]["depth_count"] = 1

            # Snapshot ws_client reference under lock
            ws = self.ws_client

        # Network I/O outside lock — use batched API so large scrip sets get
        # chunked into MAX_SCRIPS_PER_BATCH-sized messages by the WS layer.
        if ws and touchline_scrips:
            try:
                ws.subscribe_touchline_scrips(list(touchline_scrips))
                self.logger.info(f"Resubscribed to {len(touchline_scrips)} touchline scrips")
            except Exception as e:
                self.logger.error(f"Error resubscribing touchline: {e}")

        if ws and depth_scrips:
            try:
                ws.subscribe_depth_scrips(list(depth_scrips))
                self.logger.info(f"Resubscribed to {len(depth_scrips)} depth scrips")
            except Exception as e:
                self.logger.error(f"Error resubscribing depth: {e}")

    # L8 fix: Removed dead auth ack check (already intercepted by WS layer)
    def _on_message(self, ws, message):
        """Handle incoming market data messages"""
        self.logger.debug(f"[RAW_MESSAGE] {message}")

        try:
            data = json.loads(message)
            msg_type = data.get("t")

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

    # SA-9 fix: Single lock acquisition for the hot message path instead of three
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
            with self.lock:
                scrip = self._resolve_scrip_locked(data.get("e"), token)
                if not scrip:
                    return
                symbol, exchange = self.scrip_to_symbol.get(scrip, (None, None))
                if not symbol:
                    return
                cids = self._scrip_to_cids.get(scrip)
                if not cids:
                    return
                matching_subscriptions = [
                    self.subscriptions[cid].copy()
                    for cid in cids
                    if cid in self.subscriptions
                ]

            for subscription in matching_subscriptions:
                if self._should_process_message(msg_type, subscription["mode"]):
                    self._process_subscription_message(
                        data, subscription, symbol, exchange, scrip
                    )

        except Exception as e:
            self.logger.error(f"Message processing error: {e}")

    def _resolve_scrip_locked(self, feed_exchange: Any, token: str) -> str | None:
        """Map a feed message's (exchange, token) pair to a subscribed scrip.

        The exchange comes straight from the message's 'e' field, which Shoonya
        sends on every tf/tk/df/dk packet. When it is missing we fall back to the
        token index, but only when that resolves unambiguously — a token shared
        by two subscribed exchanges cannot be routed, and mis-routing it is what
        issue #1732 was about. Caller must hold self.lock.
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

        self.logger.debug(f"[{mode_str}] Publishing data for {symbol}")
        self.publish_market_data(topic, normalized_data)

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

    def unsubscribe_all(self) -> dict[str, Any]:
        """
        Unsubscribe from all active data streams without disconnecting WebSocket.
        This implements the persistent session model for Shoonya to avoid
        server-side session cooldown issues.

        Returns:
            Dict: Response indicating success/failure
        """
        try:
            with self.lock:
                if not self.connected or not self.ws_client:
                    self.logger.warning("Cannot unsubscribe_all: WebSocket not connected")
                    return self._create_error_response("NOT_CONNECTED", "WebSocket not connected")
                if self._pending_ws_unsubscribes:
                    return self._create_error_response(
                        "UNSUBSCRIPTION_IN_PROGRESS",
                        "An exact broker release is already in progress",
                    )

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

                subscription_count = len(self.subscriptions)
                # Snapshot ws_client reference under lock
                ws = self.ws_client

            # SA-16 fix: Track partial failures in unsubscribe calls
            unsub_errors = []

            # Network I/O outside lock — batched API chunks per MAX_SCRIPS_PER_BATCH
            if ws and touchline_scrips:
                try:
                    self.logger.info(f"Unsubscribing from {len(touchline_scrips)} touchline scrips")
                    sent = self._send_unsubscription_batches(
                        ws, "touchline", sorted(touchline_scrips)
                    )
                    if not sent:
                        raise RuntimeError("touchline broker send was not acknowledged")
                except Exception as e:
                    self.logger.error(f"Error unsubscribing touchline: {e}")
                    unsub_errors.append(f"touchline: {e}")

            if ws and depth_scrips:
                try:
                    self.logger.info(f"Unsubscribing from {len(depth_scrips)} depth scrips")
                    sent = self._send_unsubscription_batches(
                        ws, "depth", sorted(depth_scrips)
                    )
                    if not sent:
                        raise RuntimeError("depth broker send was not acknowledged")
                except Exception as e:
                    self.logger.error(f"Error unsubscribing depth: {e}")
                    unsub_errors.append(f"depth: {e}")

            if unsub_errors:
                self.logger.warning(f"Partial unsubscribe_all failure: {unsub_errors}")
                return self._create_error_response(
                    "UNSUBSCRIBE_ALL_ERROR", "; ".join(unsub_errors)
                )

            # Commit local ownership only after every broker call succeeds.
            # The proxy disconnects the adapter if this method returns error,
            # so a partial broker release cannot be presented as reusable.
            with self.lock:
                self.subscriptions.clear()
                self.scrip_to_symbol.clear()
                self.ws_subscription_refs.clear()
                self._scrip_to_cids.clear()
                self._token_to_scrips.clear()
                self._sub_queue.clear()
                self._unsub_queue.clear()

            # Clear market data cache
            self.market_cache.clear()

            self.logger.info(
                f"Unsubscribed from all {subscription_count} subscriptions. "
                f"WebSocket connection remains active for fast reconnection."
            )

            response_msg = f"Unsubscribed from all {subscription_count} subscriptions. Connection kept alive."

            return self._create_success_response(
                response_msg,
                unsubscribed_count=subscription_count,
                connection_status="active",
            )

        except Exception as e:
            self.logger.error(f"Error in unsubscribe_all: {e}")
            return self._create_error_response("UNSUBSCRIBE_ALL_ERROR", str(e))

    # SA-3 fix: Use try/finally so cleanup_zmq is called exactly once
    # SA-R6-12 fix: Join timer and resub threads before cleanup
    def cleanup(self) -> None:
        """Clean up all resources"""
        try:
            # Set running=False BEFORE stopping WS client so any
            # _on_close callback triggered during stop() sees running=False
            # and skips reconnection scheduling.
            timer_to_join = None
            resub_to_join = None
            # R9-LOW-2 fix: Snapshot ws_client under lock for consistency
            with self.lock:
                self.running = False
                self.connected = False
                self._reconnecting = False
                if self._reconnect_timer:
                    self._reconnect_timer.cancel()
                    timer_to_join = self._reconnect_timer
                    self._reconnect_timer = None
                if self._sub_batch_timer:
                    self._sub_batch_timer.cancel()
                    self._sub_batch_timer = None
                if self._unsub_batch_timer:
                    self._unsub_batch_timer.cancel()
                    self._unsub_batch_timer = None
                self._sub_queue.clear()
                self._unsub_queue.clear()
                self._pending_ws_unsubscribes.clear()
                resub_to_join = self._resub_thread
                ws_to_stop = self.ws_client
                self.ws_client = None

            # Wait for in-flight reconnection and resub to finish
            if timer_to_join and timer_to_join.is_alive():
                timer_to_join.join(timeout=5)
            if resub_to_join and resub_to_join.is_alive():
                resub_to_join.join(timeout=5)
            # SA-R8-5 fix: Null stale thread reference after join
            with self.lock:
                if self._resub_thread is resub_to_join:
                    self._resub_thread = None

            if ws_to_stop:
                try:
                    ws_to_stop.stop()
                except Exception as e:
                    self.logger.error(f"Error stopping WebSocket during cleanup: {e}")

            with self.lock:
                self.reconnect_attempts = 0
                self.subscriptions.clear()
                self.scrip_to_symbol.clear()
                self.ws_subscription_refs.clear()
                self._scrip_to_cids.clear()
                self._token_to_scrips.clear()

            self.market_cache.clear()
        except Exception as e:
            self.logger.error(f"Error during cleanup: {e}")
        finally:
            try:
                self.cleanup_zmq()
            except Exception:
                pass

    # L7 fix: Removed redundant cleanup_zmq call (cleanup() already calls it)
    def __del__(self):
        try:
            self.cleanup()
        except Exception:
            pass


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
