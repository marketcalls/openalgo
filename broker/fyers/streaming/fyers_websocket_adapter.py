"""
Fyers WebSocket Adapter for OpenAlgo WebSocket Proxy
Integrates with the OpenAlgo WebSocket proxy system
"""

import json
import os

# Import base adapter
import sys
import threading
import time
from typing import Any, Dict, Optional

import zmq

sys.path.append(os.path.join(os.path.dirname(__file__), "../../../"))

try:
    from websocket_proxy.base_adapter import BaseBrokerWebSocketAdapter
    from websocket_proxy.mapping import SymbolMapper
except ImportError:
    # Direct import if websocket_proxy module has issues
    import os
    import sys

    sys.path.append(os.path.join(os.path.dirname(__file__), "../../../websocket_proxy"))
    sys.path.append(os.path.join(os.path.dirname(__file__), "../../../"))
    from base_adapter import BaseBrokerWebSocketAdapter
    from mapping import SymbolMapper
from database.auth_db import get_auth_token
from database.token_db import get_br_symbol
from utils.logging import get_logger

# Import our HSM implementation
from .fyers_adapter import FyersAdapter
from .fyers_mapping import FyersDataMapper
from .fyers_plan_limits import (
    FyersLimitsConfigError,
    SymbolBudget,
    budget_for,
    current_profile,
    load_profiles,
)
from .fyers_tbt_websocket import FyersTbtWebSocket


class FyersWebSocketAdapter(BaseBrokerWebSocketAdapter):
    """Fyers-specific implementation of the WebSocket adapter for OpenAlgo proxy"""

    # Exchanges that support 50-level depth (Fyers TBT only supports NSE equity)
    TBT_SUPPORTED_EXCHANGES = {"NSE", "NFO"}

    # Delay before flushing the HSM subscription batch. Short enough that the
    # OptionChain page (which fires ~80 subscribes back-to-back) still feels
    # snappy, long enough that they all collapse into one Fyers symbol-token
    # POST inside FyersAdapter.subscribe_symbols instead of N sequential ones.
    HSM_BATCH_DELAY_SEC = 0.15

    def __init__(self):
        super().__init__()
        self.logger = get_logger("fyers_websocket_adapter")
        self.fyers_adapter = None
        self.tbt_client = None  # TBT WebSocket for 50-level depth
        self.user_id = None
        self.broker_name = "fyers"
        self.access_token = None
        self.running = False
        self.lock = threading.Lock()
        self.symbol_mapper = SymbolMapper()
        self.data_mapper = FyersDataMapper()

        # Add deduplication cache to prevent duplicate data publishing
        self.last_data_cache = {}  # Format: {symbol_exchange_mode: {ltp, timestamp}}

        # TBT subscription tracking
        self.tbt_subscriptions = {}  # symbol -> {ticker, exchange, channel}
        self.tbt_symbol_to_ticker = {}  # OpenAlgo symbol -> Fyers ticker
        self.tbt_ticker_to_symbol = {}  # Fyers ticker -> OpenAlgo symbol

        # HSM batch queue: collects {data_type, exchange, symbol, callback}
        # entries from per-symbol subscribe() calls and flushes them together
        # so a single FyersAdapter.subscribe_symbols call covers many symbols.
        self._hsm_batch_queue: list[dict] = []
        self._hsm_batch_timer: threading.Timer | None = None
        self._hsm_batch_lock = threading.Lock()

        # Shared dispatcher registry, keyed by (mode, full_symbol) so LTP and
        # Quote on one symbol, which share FyersAdapter's SymbolUpdate slot,
        # keep a callback each.
        # Every flush WRITES into this single dict and every dispatcher READS
        # from it, so when reconnect bursts produce multiple flushes the later
        # dispatchers can still resolve symbols owned by earlier flushes.
        # Without this, an earlier flush's per-flush captured callbacks_map
        # could be replaced in FyersAdapter.subscription_callbacks by a later
        # flush's dispatcher whose closed-over map didn't contain the symbol —
        # causing ticks to land in the wrong row on the option chain.
        self._hsm_callback_registry: dict = {}

        # The user's plan budget (fyers_plan_limits), set by initialize().
        self._budget: SymbolBudget | None = None

        self.logger.info("Fyers WebSocket Adapter initialized")

    # 50-level depth is requested as "<symbol>:50". The plan budget counts it as
    # the same instrument as "<symbol>"; the ConnectionPool keys on the raw
    # symbol string, so it sees one pool symbol per spelling.
    _TBT_SUFFIX = ":50"
    _SPELLINGS_PER_INSTRUMENT = ("", _TBT_SUFFIX)

    @classmethod
    def pool_limits(cls) -> tuple[int, int] | None:
        """(symbols per connection, connections) for the pool, from the saved plan.

        The plan budget (``_admit``) is the limit the trader meets, with the
        FYERS_PLAN_LIMIT answer naming the plan and the counts. The pool's own
        check runs first, before the adapter is called, so its ceiling must be
        one the pool cannot reach while the budget still has room or is about
        to refuse. The pool counts one symbol per distinct (symbol, exchange)
        it holds, whatever the modes on it (an upgrade or a covered lower mode
        adds nothing), and nothing for an unsubscribed symbol. One budget
        instrument therefore occupies at most one pool symbol per spelling in
        ``_SPELLINGS_PER_INSTRUMENT``. A connection carrying its full share of
        the plan (``per_connection_cap`` instruments) holds at most
        ``len(spellings) * per_connection_cap`` pool symbols, and the pool
        refuses only when a connection holds ``max_symbols`` already, so one
        more than that is the smallest ceiling that always leaves the next new
        symbol to the budget. The pool stays a backstop and never the gate.

        None when the limits file is missing or invalid: the pool then keeps
        its default size and initialize() refuses to start the feed with the
        problem named.
        """
        try:
            profile = current_profile()
        except FyersLimitsConfigError as exc:
            get_logger("fyers_websocket_adapter").error(f"Fyers feed limits not loaded: {exc}")
            return None
        ceiling = len(cls._SPELLINGS_PER_INSTRUMENT) * profile.per_connection_cap + 1
        return ceiling, profile.max_connections

    def initialize(
        self, broker_name: str, user_id: str, auth_data: dict[str, str] | None = None
    ) -> None:
        """
        Initialize connection with Fyers HSM WebSocket API

        Args:
            broker_name: Name of the broker (always 'fyers' in this case)
            user_id: Client ID/user ID
            auth_data: If provided, use these credentials instead of fetching from DB

        Raises:
            ValueError: If required authentication tokens are not found
        """
        try:
            self.user_id = user_id
            self.broker_name = broker_name

            # The plan limits come first: with a missing or invalid limits
            # file the feed does not start, rather than stream with guesses.
            try:
                load_profiles()
            except FyersLimitsConfigError as exc:
                raise FyersLimitsConfigError(
                    f"The Fyers feed did not start because its limits file has a problem: "
                    f"{exc}. Fix the file or restore the shipped copy, then restart."
                ) from exc
            self._budget = budget_for(user_id)
            self._budget.attach(id(self))

            # self.logger.info(f"Initializing Fyers adapter for user: {user_id}")

            # Get access token from auth_data or database
            if auth_data and "access_token" in auth_data:
                self.access_token = auth_data["access_token"]
                self.logger.debug("Using access token from auth_data")
            else:
                # Get from database
                auth_token = get_auth_token(user_id, bypass_cache=True)
                if not auth_token:
                    raise ValueError(f"No auth token found for user {user_id}")

                # For Fyers, the auth token IS the access token
                self.access_token = auth_token
                self.logger.debug("Retrieved access token from database")

            if not self.access_token:
                raise ValueError("Fyers access token is required")

            # Initialize Fyers HSM adapter
            self.fyers_adapter = FyersAdapter(self.access_token, user_id)

            self.logger.info("Fyers adapter initialized successfully")

        except Exception as e:
            self.logger.error(f"Failed to initialize Fyers adapter: {e}")
            raise

    def connect(self):
        """Establish connection to the Fyers HSM WebSocket"""
        try:
            # Only reinitialize adapter if it doesn't exist
            if not self.fyers_adapter:
                self.logger.debug("Initializing new Fyers adapter...")
                self.fyers_adapter = FyersAdapter(self.access_token, self.user_id)
            else:
                self.logger.debug("Using existing Fyers adapter instance")

            # Reinitialize ZMQ if needed
            if not self.socket:
                self.logger.debug("Reinitializing ZeroMQ socket...")
                self.setup_zmq()

            # self.logger.info("Connecting to Fyers HSM WebSocket...")

            # Connect to Fyers. On failure, propagate the underlying error
            # message from FyersAdapter.last_error so the ConnectionPool can
            # detect auth-token expiry via keyword match and rebuild this
            # adapter with a fresh token from auth_db (issue #1419).
            success = self.fyers_adapter.connect()
            if not success:
                err = getattr(self.fyers_adapter, "last_error", None) or (
                    "Failed to connect to Fyers WebSocket"
                )
                raise ConnectionError(err)

            self.connected = True
            self.running = True

            # self.logger.info("Successfully connected to Fyers HSM WebSocket")
            return {"status": "success", "message": "Connected to Fyers WebSocket"}

        except Exception as e:
            self.logger.error(f"Connection failed: {e}")
            self.connected = False
            return {"status": "error", "message": str(e)}

    def disconnect(self):
        """Disconnect from the Fyers WebSocket and cleanup all resources"""
        try:
            # self.logger.info("Starting Fyers WebSocket disconnect and cleanup...")

            # Set flags to stop operations
            self.running = False
            self.connected = False

            # Cancel any pending batch flush so it doesn't fire post-disconnect
            with self._hsm_batch_lock:
                if self._hsm_batch_timer is not None:
                    try:
                        self._hsm_batch_timer.cancel()
                    except Exception:
                        pass
                    self._hsm_batch_timer = None
                self._hsm_batch_queue.clear()
                self._hsm_callback_registry.clear()

            # Clear all active subscriptions and callbacks
            with self.lock:
                subscription_count = len(self.subscriptions)
                self.subscriptions.clear()

                # Clear active callbacks
                if hasattr(self, "active_callbacks"):
                    callback_count = len(self.active_callbacks)
                    self.active_callbacks.clear()
                    if callback_count > 0:
                        self.logger.debug(f"Cleared {callback_count} active callbacks")

                # Clear deduplication cache
                if hasattr(self, "last_data_cache"):
                    cache_count = len(self.last_data_cache)
                    self.last_data_cache.clear()
                    if cache_count > 0:
                        self.logger.debug(f"Cleared {cache_count} cached data entries")

                if subscription_count > 0:
                    self.logger.debug(f"Cleared {subscription_count} active subscriptions")

            self._release_budget()

            # Disconnect from TBT WebSocket (50-level depth)
            self._disconnect_tbt()

            # Disconnect from Fyers HSM WebSocket
            if self.fyers_adapter:
                try:
                    # Full disconnect with clearing all mappings
                    self.fyers_adapter.disconnect(clear_mappings=True)
                    self.logger.info("Fyers HSM adapter disconnected")
                except Exception as e:
                    self.logger.error(f"Error disconnecting Fyers adapter: {e}")
                finally:
                    self.fyers_adapter = None

            # Cleanup ZeroMQ resources (socket and port)
            try:
                self.cleanup_zmq()
                self.logger.info("ZeroMQ resources cleaned up successfully")
            except Exception as e:
                self.logger.error(f"Error cleaning up ZeroMQ: {e}")

            self.logger.info("Fyers WebSocket disconnect and cleanup completed")

        except Exception as e:
            self.logger.error(f"Error during disconnect: {e}")
        finally:
            # Ensure flags are set even if cleanup fails
            self.running = False
            self.connected = False

    def subscribe(self, symbol: str, exchange: str, mode: int = 2, depth_level: int = 5):
        """
        Subscribe to market data with the specified mode and depth level

        Args:
            symbol: Symbol to subscribe to
            exchange: Exchange name
            mode: Subscription mode (1=LTP, 2=Quote, 3=Depth)
            depth_level: Depth level for order book (not used in Fyers)
        """
        try:
            # Auto-reconnect if disconnected. The two pre-existing branches
            # (outer adapter missing vs inner FyersAdapter disconnected) are
            # collapsed into a single connect() call: connect() recreates the
            # inner adapter if absent and reuses it otherwise. On failure, the
            # underlying error from connect_result["message"] is surfaced so
            # the ConnectionPool's auth-recovery (issue #1419) can detect a
            # stale token via keyword match and rebuild this adapter against
            # a freshly-read auth_db token.
            needs_reconnect = (
                not self.connected or not self.fyers_adapter or not self.fyers_adapter.connected
            )
            if needs_reconnect:
                self.logger.info("Not connected to Fyers - attempting to reconnect...")
                connect_result = self.connect()
                if not connect_result or connect_result.get("status") != "success":
                    err = (connect_result or {}).get(
                        "message"
                    ) or "Failed to reconnect to Fyers WebSocket"
                    self.logger.error(f"Failed to reconnect to Fyers WebSocket: {err}")
                    return {"status": "error", "message": err}
                self.logger.info("Successfully reconnected to Fyers WebSocket")

            if mode not in (1, 2, 3):
                self.logger.error(f"Unsupported subscription mode: {mode}")
                return {"status": "error", "message": f"Unsupported subscription mode: {mode}"}

            # The plan's symbol total is checked here, before anything is
            # queued: the real subscribe happens later in _flush_hsm_batch, so
            # a refusal after queueing would have told the client success.
            budget_key = self._instrument_key(exchange, symbol)
            refusal = self._admit(budget_key)
            if refusal is not None:
                return refusal
        except Exception as e:
            self.logger.error(f"Subscription error: {e}")
            return {"status": "error", "message": f"Subscription failed: {str(e)}"}

        try:
            with self.lock:
                # Set when 50-level depth falls back to 5 levels, so the client is told.
                actual_depth: int | None = None
                # Convert to OpenAlgo format
                symbol_info = [{"exchange": exchange, "symbol": symbol}]

                # Create a unique callback for this specific subscription
                # Capture the original subscription details
                original_symbol = symbol
                original_exchange = exchange
                original_mode = mode
                subscription_key = f"{exchange}:{symbol}:{mode}"

                # Store callback reference for cleanup
                if not hasattr(self, "active_callbacks"):
                    self.active_callbacks = {}

                def data_callback(data):
                    """Handle market data and send via ZeroMQ"""
                    try:
                        # Check if this subscription is still active
                        if subscription_key not in self.subscriptions:
                            # Subscription has been removed, don't process data
                            # Also remove from active callbacks
                            if subscription_key in self.active_callbacks:
                                del self.active_callbacks[subscription_key]
                            return

                        # Data is already properly mapped by FyersAdapter and FyersDataMapper
                        # Just ensure we have the subscription info for proper topic generation
                        if data:
                            # Override with the original subscription details to ensure correct topic
                            # This fixes the mismatch between NFO subscription and NSE data
                            data["symbol"] = original_symbol
                            data["exchange"] = original_exchange
                            data["subscription_mode"] = original_mode

                            # Send via ZeroMQ with the original subscription details
                            self._send_data(data)
                    except Exception as e:
                        self.logger.error(f"Error processing data callback: {e}")

                # Store the callback
                self.active_callbacks[subscription_key] = data_callback

                # Subscribe based on mode. HSM modes (LTP / Quote / 5-level
                # Depth) go through the batch queue so back-to-back subscribes
                # from the UI collapse into one FyersAdapter.subscribe_symbols
                # call (and thus one Fyers symbol-token POST).
                if mode in (1, 2):  # LTP / Quote share the symbol feed (sf/if)
                    self._enqueue_hsm_subscribe(
                        "SymbolUpdate", exchange, symbol, data_callback, mode
                    )
                    success = True
                elif mode == 3:  # Depth
                    # Check if 50-level depth is requested via symbol suffix (e.g., "TCS:50")
                    # This allows differentiation without modifying feed.py
                    actual_symbol = symbol
                    use_tbt = False

                    if symbol.endswith(":50"):
                        # Strip the :50 suffix and use TBT
                        actual_symbol = symbol[:-3]
                        use_tbt = True
                        # Update symbol_info with actual symbol for broker API
                        symbol_info = [{"exchange": exchange, "symbol": actual_symbol}]
                        # Keep original_symbol as "TCS:50" for ZeroMQ topic matching
                        # The client subscribed with "TCS:50", so we must publish with that

                    if use_tbt and exchange in self.TBT_SUPPORTED_EXCHANGES:
                        # Use 50-level TBT WebSocket — direct path, no batching
                        success = self._subscribe_tbt_depth(
                            actual_symbol, exchange, data_callback, original_symbol
                        )
                        if success:
                            # The TBT feed carries only the book. Subscribe the
                            # scrip's symbol feed too, so every 50-level depth
                            # message carries the quote (LTP, OHLC, volume),
                            # as the 5-level path does. This registration only
                            # fills the quote snapshot; it publishes nothing.
                            self._enqueue_hsm_subscribe(
                                "SymbolUpdate",
                                exchange,
                                actual_symbol,
                                self._quote_feed_only,
                                self._QUOTE_FEED_FOR_TBT,
                            )
                            self.logger.info(
                                f"Subscribed to 50-level depth (TBT) for {exchange}:{actual_symbol}"
                            )
                        else:
                            # Fallback to 5-level depth if TBT unavailable — go via batch queue
                            self.logger.warning(
                                f"TBT unavailable, falling back to 5-level depth for {exchange}:{actual_symbol}"
                            )
                            self._enqueue_hsm_subscribe(
                                "DepthUpdate", exchange, actual_symbol, data_callback, mode
                            )
                            success = True
                            actual_depth = 5
                    else:
                        # 5-level depth (HSM WebSocket) via batch queue
                        self._enqueue_hsm_subscribe(
                            "DepthUpdate", exchange, actual_symbol, data_callback, mode
                        )
                        success = True
                        self.logger.debug(
                            f"Queued 5-level depth (HSM) for {exchange}:{actual_symbol}"
                        )

                if success:
                    # Track subscription
                    key = f"{exchange}:{symbol}:{mode}"
                    self.subscriptions[key] = {
                        "symbol": symbol,
                        "exchange": exchange,
                        "mode": mode,
                        "subscribed_at": time.time(),
                    }

                    self.logger.debug(f"Subscribed to {exchange}:{symbol} (mode: {mode})")
                    response = {
                        "status": "success",
                        "message": f"Subscribed to {exchange}:{symbol}",
                        "mode": mode,
                    }
                    if actual_depth is not None:
                        response["actual_depth"] = actual_depth
                    return response
                else:
                    self.logger.error(f"Failed to subscribe to {exchange}:{symbol}")
                    self._release_unsent(exchange, symbol, budget_key)
                    return {
                        "status": "error",
                        "message": f"Failed to subscribe to {exchange}:{symbol}",
                    }

        except Exception as e:
            self.logger.error(f"Subscription error: {e}")
            self._release_unsent(exchange, symbol, budget_key)
            return {"status": "error", "message": f"Subscription failed: {str(e)}"}

    def unsubscribe(self, symbol: str, exchange: str, mode: int = 2):
        """
        Unsubscribe from market data

        Args:
            symbol: Symbol to unsubscribe from
            exchange: Exchange name
            mode: Subscription mode

        Returns:
            dict: Response with status
        """
        try:
            with self.lock:
                key = f"{exchange}:{symbol}:{mode}"

                if key in self.subscriptions:
                    # Remove from our subscription tracking
                    subscription_info = self.subscriptions.pop(key)

                    self.logger.info(f"Unsubscribe for {exchange}:{symbol} (mode: {mode})")
                    # self.logger.warning("Note: Fyers HSM doesn't support selective unsubscription - data will stop publishing but HSM will continue receiving in background")

                    # Remove the callback reference if it exists
                    if hasattr(self, "active_callbacks") and key in self.active_callbacks:
                        del self.active_callbacks[key]

                    # Drop the dispatcher-registry entry for THIS mode only:
                    # LTP, Quote and Depth on one symbol are tracked apart, so
                    # unsubscribing one leaves the others publishing.
                    full_symbol = f"{exchange}:{symbol}"
                    self._hsm_callback_registry.pop((mode, full_symbol), None)

                    # The FyersAdapter slot for the feed is released only when
                    # no mode still uses it: LTP and Quote share the
                    # SymbolUpdate slot, Depth has its own. A stale `_dispatch`
                    # left there would keep the routing layer treating the
                    # unsubscribed side as wired up; for indices that caused
                    # Quote-only subscribers to receive depth-shaped ticks
                    # (issue #1093). The symbol feed itself keeps streaming
                    # into the depth's quote snapshot either way (HSM has no
                    # selective unsubscribe).
                    data_type_key = "DepthUpdate" if mode == 3 else "SymbolUpdate"
                    slot_modes = (3,) if mode == 3 else (1, 2)
                    slot_in_use = any(
                        f"{exchange}:{symbol}:{m}" in self.subscriptions for m in slot_modes
                    )
                    if (
                        not slot_in_use
                        and self.fyers_adapter
                        and hasattr(self.fyers_adapter, "subscription_callbacks")
                    ):
                        self.fyers_adapter.subscription_callbacks.pop(
                            f"{data_type_key}_{full_symbol}", None
                        )

                    # Clean up TBT subscriptions if this was a depth subscription
                    if mode == 3:
                        self._unsubscribe_tbt_depth(symbol, exchange)

                    # The plan budget lets the instrument go once no mode of it
                    # (50-level depth included) remains; Fyers keeps counting it
                    # until this socket closes, and so does the budget.
                    budget = getattr(self, "_budget", None)
                    if budget is not None and not self._instrument_in_use(exchange, symbol):
                        budget.let_go(id(self), self._instrument_key(exchange, symbol))

                    # If no more subscriptions, disconnect completely to stop background data
                    # This is needed for Fyers HSM which doesn't support selective unsubscription
                    if len(self.subscriptions) == 0:
                        self.logger.debug(
                            "No active subscriptions remaining - disconnecting from Fyers to stop all background data"
                        )

                        # Disconnect from Fyers WebSocket but keep adapter instance and mappings
                        try:
                            if self.fyers_adapter:
                                # Disconnect without clearing mappings for potential reuse
                                self.fyers_adapter.disconnect(clear_mappings=False)
                                # Don't set to None - keep the adapter instance for reuse
                                # self.fyers_adapter = None
                            self.connected = False
                            budget = getattr(self, "_budget", None)
                            if budget is not None:
                                budget.socket_reset(id(self))

                            # Clear all callbacks
                            if hasattr(self, "active_callbacks"):
                                self.active_callbacks.clear()

                            # Clear the dispatcher registry too — fyers_adapter
                            # is being disconnected so any pending entries are
                            # stale and would only route to old closures.
                            self._hsm_callback_registry.clear()

                            self.logger.info(
                                "Disconnected from Fyers HSM WebSocket - all background data stopped"
                            )

                            return {
                                "status": "success",
                                "message": f"Unsubscribed from {exchange}:{symbol} and disconnected (no active subscriptions)",
                                "disconnected": True,
                                "active_subscriptions": 0,
                            }
                        except Exception as e:
                            self.logger.error(f"Error disconnecting from Fyers: {e}")

                    return {
                        "status": "success",
                        "message": f"Unsubscribed from {exchange}:{symbol}",
                        "active_subscriptions": len(self.subscriptions),
                    }
                else:
                    self.logger.warning(
                        f"No active subscription found for {exchange}:{symbol}:{mode}"
                    )
                    return {
                        "status": "warning",
                        "message": f"No active subscription found for {exchange}:{symbol}:{mode}",
                    }

        except Exception as e:
            self.logger.error(f"Unsubscription error: {e}")
            return {"status": "error", "message": f"Unsubscription failed: {str(e)}"}

    def _enqueue_hsm_subscribe(
        self, data_type: str, exchange: str, symbol: str, callback, mode: int
    ) -> None:
        """Queue a single HSM subscribe and arm the batch flush timer."""
        with self._hsm_batch_lock:
            self._hsm_batch_queue.append(
                {
                    "data_type": data_type,
                    "exchange": exchange,
                    "symbol": symbol,
                    "callback": callback,
                    "mode": mode,
                }
            )
            self._arm_hsm_flush_locked()

    def _arm_hsm_flush_locked(self) -> None:
        """Start the batch flush timer if none is running; caller holds _hsm_batch_lock."""
        if self._hsm_batch_timer is None:
            self._hsm_batch_timer = threading.Timer(self.HSM_BATCH_DELAY_SEC, self._flush_hsm_batch)
            self._hsm_batch_timer.daemon = True
            self._hsm_batch_timer.start()

    @classmethod
    def _instrument_key(cls, exchange: str, symbol: str) -> str:
        """The plan budget's unit: one instrument, whatever the mode or depth."""
        return f"{exchange}:{cls._base_symbol(symbol)}"

    @classmethod
    def _base_symbol(cls, symbol: str) -> str:
        """The symbol without its 50-level depth spelling."""
        return symbol.removesuffix(cls._TBT_SUFFIX)

    def _instrument_in_use(self, exchange: str, symbol: str) -> bool:
        """Whether any mode of the instrument (50-level depth included) is still subscribed."""
        base = self._base_symbol(symbol)
        return any(
            f"{exchange}:{base}{spelling}:{m}" in self.subscriptions
            for spelling in self._SPELLINGS_PER_INSTRUMENT
            for m in (1, 2, 3)
        )

    def _admit(self, budget_key: str) -> dict | None:
        """Ask the plan budget for ``budget_key``; the error answer when refused."""
        budget = getattr(self, "_budget", None)
        if budget is None:
            return None
        refusal = budget.admit(id(self), budget_key)
        if refusal is None:
            return None
        # The first refusal of a burst is logged at once; the flush then logs
        # one summary for the whole burst. Arm it even when nothing else is
        # queued, or an all-refused burst would never be summarised.
        with self._hsm_batch_lock:
            self._arm_hsm_flush_locked()
        if refusal.first_in_burst:
            self.logger.warning(refusal.message)
        return refusal.response()

    def _release_unsent(self, exchange: str, symbol: str, budget_key: str) -> None:
        """Give back an admitted slot whose subscribe failed before it was queued."""
        budget = getattr(self, "_budget", None)
        if budget is not None and not self._instrument_in_use(exchange, symbol):
            budget.release_unsent(id(self), budget_key)

    def _release_budget(self) -> None:
        """This adapter's sockets are gone: the budget forgets its holds and its place."""
        budget = getattr(self, "_budget", None)
        if budget is not None:
            budget.socket_closed(id(self))

    # OpenAlgo modes served by each FyersAdapter feed slot
    _SLOT_MODES = {"SymbolUpdate": (1, 2), "DepthUpdate": (3,)}

    # Registry key for a symbol-feed subscription made only so 50-level (TBT)
    # depth can borrow the quote. It is not an OpenAlgo mode, so the symbol
    # feed's dispatcher (modes 1 and 2) never publishes for it.
    _QUOTE_FEED_FOR_TBT = 0

    @staticmethod
    def _quote_feed_only(_data) -> None:
        """Callback for the TBT quote-feed registration: nothing to publish."""

    def _release_tbt_quote_feed(self, exchange: str, actual_symbol: str) -> None:
        """Drop the quote-feed registration of a 50-level depth subscription.

        The FyersAdapter symbol-feed slot is released only when no LTP or Quote
        subscription for the scrip still uses it. HSM has no selective
        unsubscribe, so the feed itself keeps streaming either way.
        """
        full_symbol = f"{exchange}:{actual_symbol}"
        self._hsm_callback_registry.pop((self._QUOTE_FEED_FOR_TBT, full_symbol), None)

        # A depth unsubscribed before the batch flush still has its quote-feed
        # request queued; drop it, or the flush would subscribe a feed that
        # nothing needs any more.
        with self._hsm_batch_lock:
            self._hsm_batch_queue = [
                item
                for item in self._hsm_batch_queue
                if not (
                    item["mode"] == self._QUOTE_FEED_FOR_TBT
                    and item["exchange"] == exchange
                    and item["symbol"] == actual_symbol
                )
            ]

        still_used = any(f"{exchange}:{actual_symbol}:{m}" in self.subscriptions for m in (1, 2))
        if (
            not still_used
            and self.fyers_adapter
            and hasattr(self.fyers_adapter, "subscription_callbacks")
        ):
            self.fyers_adapter.subscription_callbacks.pop(f"SymbolUpdate_{full_symbol}", None)

        # With nothing else reading the scrip's quote, forget the stored one, so
        # a later 50-level subscription merges only a quote from its own feed.
        quote_still_read = still_used or f"{exchange}:{actual_symbol}:3" in self.subscriptions
        if not quote_still_read and self.fyers_adapter:
            forget = getattr(self.fyers_adapter, "forget_quote", None)
            if forget:
                forget(exchange, actual_symbol)

    def _flush_hsm_batch(self) -> None:
        """
        Drain the batched subscribe queue and dispatch one
        FyersAdapter.subscribe_symbols call per data_type.

        FyersAdapter takes a single callback and stores it for every symbol in
        the call, so each flush installs a tiny dispatcher under that data_type.
        The dispatcher routes each tick back to the original per-symbol,
        per-mode closure (which sets symbol/exchange/mode for the ZeroMQ topic
        before calling _send_data). LTP (1) and Quote (2) share the symbol
        feed slot, so its dispatcher hands each tick to both when both are
        subscribed, each publishing under its own mode. The lookup goes through
        `self._hsm_callback_registry`, keyed (mode, full_symbol) and shared
        across flushes, so when reconnect bursts produce more than one flush
        within the timer window every symbol still resolves correctly
        regardless of which flush registered the dispatcher that the broker
        adapter happened to keep.
        """
        try:
            with self._hsm_batch_lock:
                pending = self._hsm_batch_queue
                self._hsm_batch_queue = []
                self._hsm_batch_timer = None

            budget = getattr(self, "_budget", None)
            summary = budget.drain_refused() if budget is not None else None
            if summary:
                self.logger.warning(summary)

            if not pending:
                return

            if not self.fyers_adapter or not self.connected:
                self.logger.warning(
                    f"Dropping batch of {len(pending)} HSM subscribes - adapter not connected"
                )
                return

            # Group by data_type. Within a group the wire subscription is
            # deduped by full_symbol; the callbacks are kept per mode (latest
            # registration of a mode wins).
            grouped: dict[str, dict[str, dict]] = {}
            callbacks: dict[str, dict[tuple[int, str], object]] = {}
            for item in pending:
                full_symbol = f"{item['exchange']}:{item['symbol']}"
                grouped.setdefault(item["data_type"], {})[full_symbol] = item
                callbacks.setdefault(item["data_type"], {})[(item["mode"], full_symbol)] = item[
                    "callback"
                ]

            for data_type, items in grouped.items():
                symbol_info = [
                    {"exchange": it["exchange"], "symbol": it["symbol"]} for it in items.values()
                ]

                # Populate the SHARED registry BEFORE registering the dispatcher.
                # Once subscribe_*() returns, ticks may start arriving immediately,
                # and the dispatcher needs the registry entries to be visible.
                self._hsm_callback_registry.update(callbacks[data_type])

                # Capture the modes via default-arg to avoid Python's late-binding
                # gotcha when this loop is iterated for multiple data_types.
                def _dispatch(data, _modes=self._SLOT_MODES.get(data_type, ())):
                    if not data:
                        return
                    full_symbol = f"{data.get('exchange')}:{data.get('symbol')}"
                    targets = [
                        cb
                        for cb in (
                            self._hsm_callback_registry.get((m, full_symbol)) for m in _modes
                        )
                        if cb
                    ]
                    for cb in targets:
                        # Each callback stamps its own subscription_mode
                        cb(dict(data) if len(targets) > 1 else data)

                try:
                    if data_type == "DepthUpdate":
                        self.fyers_adapter.subscribe_depth(symbol_info, _dispatch)
                    else:
                        self.fyers_adapter.subscribe_quote(symbol_info, _dispatch)
                    self.logger.debug(
                        f"Flushed HSM batch: {len(symbol_info)} symbols ({data_type})"
                    )
                except Exception:
                    self.logger.exception(f"HSM batch subscribe failed for {data_type}")
        except Exception:
            self.logger.exception("Error in _flush_hsm_batch")

    def _subscribe_tbt_depth(
        self, symbol: str, exchange: str, callback, original_symbol: str = None
    ) -> bool:
        """
        Subscribe to 50-level depth via TBT WebSocket

        Args:
            symbol: OpenAlgo symbol (actual symbol without suffix)
            exchange: Exchange name
            callback: Data callback function
            original_symbol: Original symbol with :50 suffix for topic matching

        Returns:
            True if subscription successful
        """
        # Use original_symbol for topic matching, default to symbol if not provided
        topic_symbol = original_symbol if original_symbol else symbol
        try:
            if self._tbt_cap_reached(f"{exchange}:{topic_symbol}"):
                return False

            # Initialize TBT client if needed
            if not self.tbt_client:
                # The TBT socket and its URL lookup authenticate with
                # "appId:accessToken", the same header the order socket and the
                # official SDK send. A bare token is tolerated today but is not
                # the documented format.
                app_id = os.getenv("BROKER_API_KEY")
                self.tbt_client = FyersTbtWebSocket(
                    access_token=f"{app_id}:{self.access_token}", log_path=""
                )

                # Set up TBT callback
                def tbt_depth_handler(ticker, depth_data):
                    self._on_tbt_depth_update(ticker, depth_data)

                self.tbt_client.set_callbacks(
                    on_depth_update=tbt_depth_handler,
                    on_error=lambda e: self.logger.error(f"TBT error: {e}"),
                    on_open=lambda: self.logger.info("TBT WebSocket connected"),
                    on_close=lambda msg: self.logger.debug(f"TBT WebSocket closed: {msg}"),
                )

                # Connect to TBT
                if not self.tbt_client.connect():
                    self.logger.error("Failed to connect to TBT WebSocket")
                    # Clean up properly before setting to None to prevent FD leak
                    try:
                        self.tbt_client.disconnect()
                    except Exception as cleanup_err:
                        self.logger.warning(f"Error cleaning up failed TBT client: {cleanup_err}")
                    self.tbt_client = None
                    return False

            # Convert symbol to Fyers ticker format
            fyers_ticker = self._convert_to_fyers_ticker(symbol, exchange)
            if not fyers_ticker:
                self.logger.error(f"Failed to convert {exchange}:{symbol} to Fyers ticker")
                return False

            # Store mappings - use topic_symbol for ZeroMQ topic matching
            subscription_key = f"{exchange}:{topic_symbol}"
            self.tbt_symbol_to_ticker[subscription_key] = fyers_ticker
            self.tbt_ticker_to_symbol[fyers_ticker] = subscription_key
            self.tbt_subscriptions[subscription_key] = {
                "ticker": fyers_ticker,
                "exchange": exchange,
                "symbol": topic_symbol,  # Use topic_symbol (with :50) for topic matching
                "actual_symbol": symbol,  # Actual symbol for display
                "callback": callback,
                "channel": "1",
            }

            # Subscribe via TBT client
            success = self.tbt_client.subscribe([fyers_ticker], channel="1")
            if success:
                self.logger.info(f"TBT subscribed to {fyers_ticker} for {exchange}:{symbol}")
                return True
            else:
                self.logger.error(f"TBT subscription failed for {fyers_ticker}")
                return False

        except Exception as e:
            self.logger.error(f"TBT subscription error: {e}")
            return False

    def _tbt_cap_reached(self, subscription_key: str) -> bool:
        """Whether this adapter's one TBT socket already carries the plan's TBT symbols."""
        if getattr(self, "_budget", None) is None or subscription_key in self.tbt_subscriptions:
            return False
        profile = current_profile()
        tbt = profile.tbt
        if tbt is None or len(self.tbt_subscriptions) < tbt.symbols_per_connection:
            return False
        self.logger.warning(
            f"Fyers {profile.display_name} plan allows "
            f"{tbt.symbols_per_connection} symbol(s) of 50-level depth on a connection; "
            f"{len(self.tbt_subscriptions)} in use, so {subscription_key} gets 5-level depth."
        )
        return True

    def _unsubscribe_tbt_depth(self, symbol: str, exchange: str) -> bool:
        """
        Unsubscribe from 50-level depth via TBT WebSocket and cleanup mappings

        Args:
            symbol: OpenAlgo symbol (may include :50 suffix)
            exchange: Exchange name

        Returns:
            True if unsubscription successful
        """
        try:
            # Build subscription key (symbol may already have :50 suffix)
            subscription_key = f"{exchange}:{symbol}"

            # Check if this symbol has a TBT subscription
            if subscription_key not in self.tbt_subscriptions:
                self.logger.debug(f"No TBT subscription found for {subscription_key}")
                return False

            subscription = self.tbt_subscriptions[subscription_key]
            fyers_ticker = subscription.get("ticker")
            self._release_tbt_quote_feed(exchange, subscription.get("actual_symbol", symbol))

            # Unsubscribe from TBT client
            if self.tbt_client and fyers_ticker:
                try:
                    self.tbt_client.unsubscribe([fyers_ticker])
                    self.logger.info(f"TBT unsubscribed from {fyers_ticker}")
                except Exception as e:
                    self.logger.error(f"Error unsubscribing from TBT: {e}")

            # Clean up mappings
            if fyers_ticker and fyers_ticker in self.tbt_ticker_to_symbol:
                del self.tbt_ticker_to_symbol[fyers_ticker]

            if subscription_key in self.tbt_symbol_to_ticker:
                del self.tbt_symbol_to_ticker[subscription_key]

            if subscription_key in self.tbt_subscriptions:
                del self.tbt_subscriptions[subscription_key]

            self.logger.debug(f"Cleaned up TBT subscription for {subscription_key}")

            # If no more TBT subscriptions, disconnect TBT client
            if len(self.tbt_subscriptions) == 0 and self.tbt_client:
                self.logger.debug("No more TBT subscriptions - disconnecting TBT client")
                self._disconnect_tbt()

            return True

        except Exception as e:
            self.logger.error(f"Error unsubscribing from TBT depth: {e}")
            return False

    def _convert_to_fyers_ticker(self, symbol: str, exchange: str) -> str | None:
        """
        Convert OpenAlgo symbol to Fyers ticker format using database lookup

        Args:
            symbol: OpenAlgo symbol (e.g., 'RELIANCE', 'NIFTY24DEC25000CE')
            exchange: Exchange name (e.g., 'NSE', 'NFO')

        Returns:
            Fyers ticker (e.g., 'NSE:RELIANCE-EQ', 'NSE:NIFTY24DECFUT')
        """
        try:
            # First, try to get brsymbol from database (same as normal 5-level depth)
            brsymbol = get_br_symbol(symbol, exchange)

            if brsymbol:
                self.logger.debug(f"TBT brsymbol lookup: {symbol}@{exchange} -> {brsymbol}")
                return brsymbol

            # Fallback to simple conversion if database lookup fails
            self.logger.warning(
                f"No brsymbol found for {symbol}@{exchange}, using fallback conversion"
            )

            # For equity symbols, add -EQ suffix
            if exchange == "NSE":
                # Check if it's a derivatives symbol (contains expiry info)
                if any(c.isdigit() for c in symbol) and (
                    "FUT" in symbol or "CE" in symbol or "PE" in symbol
                ):
                    # Derivatives symbol - use as-is with NSE prefix
                    return f"NSE:{symbol}"
                else:
                    # Equity symbol - add -EQ suffix
                    return f"NSE:{symbol}-EQ"

            elif exchange == "NFO":
                # NFO symbols use NSE prefix in Fyers
                return f"NSE:{symbol}"

            else:
                # Default format
                return f"{exchange}:{symbol}"

        except Exception as e:
            self.logger.error(f"Error converting symbol: {e}")
            return None

    def _on_tbt_depth_update(self, ticker: str, depth_data: dict[str, Any]):
        """
        Handle 50-level depth update from TBT WebSocket

        Args:
            ticker: Fyers ticker
            depth_data: Raw depth data from TBT
        """
        try:
            self.logger.debug(f"TBT depth update received for ticker: {ticker}")

            # Find the subscription for this ticker
            subscription_key = self.tbt_ticker_to_symbol.get(ticker)
            if not subscription_key:
                self.logger.warning(f"No subscription found for TBT ticker: {ticker}")
                self.logger.debug(f"Available ticker mappings: {self.tbt_ticker_to_symbol}")
                return

            subscription = self.tbt_subscriptions.get(subscription_key)
            if not subscription:
                self.logger.warning(f"No subscription data for key: {subscription_key}")
                return

            # Map to OpenAlgo format
            symbol = subscription["symbol"]
            exchange = subscription["exchange"]

            self.logger.debug(f"Mapping TBT depth for {exchange}:{symbol}")

            mapped_data = self.data_mapper.map_tbt_depth_to_openalgo(
                ticker, depth_data, symbol, exchange
            )

            if not mapped_data:
                self.logger.warning(f"Failed to map TBT depth data for {ticker}")
                return

            # TBT depth carries no LTP, OHLC or volume. Merge the latest quote
            # from the scrip's symbol feed (subscribed with the depth), so a
            # quote client receiving this depth topic is not blanked. Before
            # the first symbol-feed message the fields are left out, never a
            # bid/ask midpoint or a 0.
            actual_symbol = subscription.get("actual_symbol", symbol)
            quote_fields = (
                self.fyers_adapter.get_latest_quote(exchange, actual_symbol)
                if self.fyers_adapter
                else None
            )
            if quote_fields:
                mapped_data.update(quote_fields)
            else:
                ltp = (
                    self.fyers_adapter.get_last_ltp(exchange, actual_symbol)
                    if self.fyers_adapter
                    else None
                )
                if ltp:
                    mapped_data["ltp"] = ltp

            # Add subscription mode for proper topic generation
            mapped_data["subscription_mode"] = 3  # Depth mode

            # Log mapped data summary
            buy_levels = mapped_data.get("depth", {}).get("buy", [])
            sell_levels = mapped_data.get("depth", {}).get("sell", [])
            self.logger.debug(
                f"TBT mapped depth for {exchange}:{symbol}: {len(buy_levels)} buy levels, {len(sell_levels)} sell levels, ltp={mapped_data.get('ltp')}"
            )

            # Invoke callback
            callback = subscription.get("callback")
            if callback:
                callback(mapped_data)
                self.logger.debug(f"TBT callback invoked for {exchange}:{symbol}")
            else:
                self.logger.warning(f"No callback found for {subscription_key}")

        except Exception as e:
            self.logger.error(f"Error processing TBT depth update: {e}", exc_info=True)

    def _disconnect_tbt(self):
        """Disconnect from TBT WebSocket and cleanup"""
        try:
            if self.tbt_client:
                try:
                    self.tbt_client.disconnect()
                except Exception as e:
                    self.logger.warning(f"Error during TBT disconnect: {e}")
                finally:
                    # Always set to None to prevent repeated cleanup attempts
                    self.tbt_client = None

            # Clear TBT tracking
            self.tbt_subscriptions.clear()
            self.tbt_symbol_to_ticker.clear()
            self.tbt_ticker_to_symbol.clear()

            self.logger.debug("TBT WebSocket disconnected")

        except Exception as e:
            self.logger.error(f"Error disconnecting TBT: {e}")

    def _convert_price_to_rupees(self, price_value: float, fyers_data: dict[str, Any]) -> float:
        """
        Convert Fyers price based on instrument type:
        - Indices: Keep raw values (no division)
        - Stocks/Futures/Options: Divide by 100 (paise to rupees)

        Args:
            price_value: Raw price value from Fyers
            fyers_data: Fyers data containing symbol and exchange info

        Returns:
            Price converted appropriately
        """
        try:
            if price_value == 0:
                return 0.0

            # Check if this is an index based on symbol or type
            symbol = fyers_data.get("symbol", "")
            original_symbol = fyers_data.get("original_symbol", "")
            fyers_type = fyers_data.get("type", "")

            # Identify indices - they should keep raw values
            is_index = (
                "-INDEX" in symbol
                or "-INDEX" in original_symbol
                or "INDEX" in symbol.upper()
                or fyers_type == "if"  # Index feed type in HSM
            )

            if is_index:
                # Indices: Keep raw values, just round to 2 decimal places
                return round(price_value, 2)
            else:
                # Stocks, Futures, Options: Convert paise to rupees (divide by 100)
                # For NSE, NFO, MCX, BSE, BFO instruments
                return round(price_value / 100.0, 2)

        except Exception as e:
            self.logger.error(f"Error converting price {price_value}: {e}")
            # Fallback: assume stock/future, divide by 100
            return round(price_value / 100.0, 2)

    def _map_fyers_to_openalgo(
        self, fyers_data: dict[str, Any], mode: int
    ) -> dict[str, Any] | None:
        """
        Map Fyers data to OpenAlgo WebSocket format

        Args:
            fyers_data: Data from Fyers
            mode: Subscription mode

        Returns:
            Mapped data in OpenAlgo format
        """
        try:
            if not fyers_data:
                return None

            # Extract symbol and exchange
            symbol = fyers_data.get("symbol", "")
            if ":" in symbol:
                exchange, symbol_name = symbol.split(":", 1)
            else:
                exchange = fyers_data.get("exchange", "NSE")
                symbol_name = symbol

            # Base OpenAlgo format
            openalgo_data = {
                "symbol": symbol_name,
                "exchange": exchange,
                "token": fyers_data.get("token", ""),
                "timestamp": fyers_data.get("timestamp", int(time.time())),
            }

            # Add data based on mode
            if mode == 1:  # LTP
                raw_ltp = fyers_data.get("ltp", 0)
                converted_ltp = self._convert_price_to_rupees(raw_ltp, fyers_data)
                openalgo_data.update({"ltp": converted_ltp, "data_type": "LTP"})
            elif mode == 2:  # Quote
                # Convert all price fields from paise to rupees using correct field names
                raw_ltp = fyers_data.get("ltp", 0)
                raw_open = fyers_data.get("open_price", 0)
                raw_high = fyers_data.get("high_price", 0)
                raw_low = fyers_data.get("low_price", 0)
                raw_close = fyers_data.get("prev_close_price", 0)
                raw_bid = fyers_data.get("bid_price", 0)
                raw_ask = fyers_data.get("ask_price", 0)

                # Data is already properly mapped by FyersDataMapper with OHLC fields
                # Debug log to see if we have the proper data now
                ltp = fyers_data.get("ltp", 0)
                open_price = fyers_data.get("open", 0)
                high_price = fyers_data.get("high", 0)
                low_price = fyers_data.get("low", 0)
                close_price = fyers_data.get("close", 0)

                self.logger.debug(
                    f"Mapped Quote data: ltp={ltp}, open={open_price}, high={high_price}, low={low_price}, close={close_price}"
                )

                # Return the already mapped data (no additional processing needed)
                return fyers_data
            elif mode == 3:  # Depth
                openalgo_data.update(
                    {
                        "ltp": fyers_data.get("ltp", 0),
                        "depth": fyers_data.get("depth", {"buy": [], "sell": []}),
                        "data_type": "Depth",
                    }
                )

            return openalgo_data

        except Exception as e:
            self.logger.error(f"Error mapping Fyers data: {e}")
            return None

    def _send_data(self, data: dict[str, Any]):
        """
        Send data via ZeroMQ socket using proper topic-data format

        Args:
            data: Data to send
        """
        try:
            if self.socket:
                # Create topic string for proper ZeroMQ multipart message
                symbol = data.get("symbol", "")
                exchange = data.get("exchange", "")

                # Ensure we have valid symbol and exchange
                if not symbol or not exchange:
                    self.logger.warning(
                        f"Invalid symbol or exchange: symbol='{symbol}', exchange='{exchange}'"
                    )
                    return

                # Map subscription mode to mode string (same as Angel adapter)
                subscription_mode = data.get("subscription_mode", 1)
                mode_str = {1: "LTP", 2: "QUOTE", 3: "DEPTH"}.get(subscription_mode, "QUOTE")

                # Format: EXCHANGE_SYMBOL_MODE (following Angel adapter pattern)
                topic = f"{exchange}_{symbol}_{mode_str}"

                # Use the base adapter's publish_market_data method like Angel does
                self.publish_market_data(topic, data)

                # Debug log for all data types
                if subscription_mode == 3:  # Depth data
                    depth = data.get("depth", {})
                    buy_levels = depth.get("buy", [])
                    sell_levels = depth.get("sell", [])
                    bid1 = buy_levels[0]["price"] if buy_levels else "N/A"
                    ask1 = sell_levels[0]["price"] if sell_levels else "N/A"
                    self.logger.debug(
                        f"Published {exchange} depth: {symbol} - Bid={bid1}, Ask={ask1} (topic: {topic})"
                    )
                else:  # LTP or Quote data
                    ltp = data.get("ltp", "N/A")
                    self.logger.debug(
                        f"Published {exchange} data: {symbol} = {ltp} (topic: {topic})"
                    )

        except Exception as e:
            self.logger.error(f"Error sending data via ZeroMQ: {e}")
            self.logger.error(f"Data causing error: {data}")

    def get_connection_status(self) -> dict[str, Any]:
        """Get connection status"""
        status = {
            "connected": self.connected,
            "broker": self.broker_name,
            "user_id": self.user_id,
            "subscriptions": len(self.subscriptions),
            "tbt_subscriptions": len(self.tbt_subscriptions),
            "zmq_port": getattr(self, "zmq_port", None),
        }

        if self.fyers_adapter:
            fyers_status = self.fyers_adapter.get_connection_status()
            status.update(
                {
                    "fyers_connected": fyers_status.get("connected", False),
                    "fyers_authenticated": fyers_status.get("authenticated", False),
                    "protocol": fyers_status.get("protocol", "HSM Binary"),
                }
            )

        # Add TBT status
        if self.tbt_client:
            status.update(
                {
                    "tbt_connected": self.tbt_client.is_connected(),
                    "tbt_protocol": "TBT Protobuf",
                    "depth_levels": 50,
                }
            )

        return status

    def get_subscriptions(self) -> dict[str, Any]:
        """Get current subscriptions"""
        return {"total": len(self.subscriptions), "subscriptions": dict(self.subscriptions)}

    def __del__(self):
        """
        Destructor to ensure proper cleanup of resources when adapter is destroyed
        """
        try:
            self.logger.info("FyersWebSocketAdapter destructor called - cleaning up resources")
            self.disconnect()
        except Exception as e:
            # Can't rely on self.logger being available during destruction
            logger = get_logger("fyers_websocket_adapter")
            logger.error(f"Error in FyersWebSocketAdapter destructor: {e}")

    def cleanup_all_resources(self):
        """
        Comprehensive cleanup method for manual resource cleanup
        """
        try:
            self.logger.debug("Starting comprehensive resource cleanup...")

            # Stop all operations
            self.running = False
            self.connected = False

            # Clear subscriptions
            with self.lock:
                self.subscriptions.clear()
            self._release_budget()

            # Cleanup TBT client
            self._disconnect_tbt()

            # Cleanup Fyers adapter
            if self.fyers_adapter:
                try:
                    self.fyers_adapter.disconnect(clear_mappings=True)
                except Exception as e:
                    self.logger.error(f"Error cleaning up Fyers adapter: {e}")
                finally:
                    self.fyers_adapter = None

            # Cleanup ZMQ
            try:
                self.cleanup_zmq()
            except Exception as e:
                self.logger.error(f"Error in ZMQ cleanup: {e}")

            # Reset all variables
            self.access_token = None
            self.user_id = None

            self.logger.info("Comprehensive resource cleanup completed")

        except Exception as e:
            self.logger.error(f"Error in comprehensive cleanup: {e}")

    def force_cleanup(self):
        """
        Force cleanup of all resources (for emergency situations)
        """
        try:
            # Force close everything without error checking
            self.running = False
            self.connected = False

            if hasattr(self, "subscriptions"):
                self.subscriptions.clear()
            self._release_budget()

            # Force cleanup TBT
            if hasattr(self, "tbt_client") and self.tbt_client:
                try:
                    self.tbt_client.disconnect()
                except Exception:
                    pass
                self.tbt_client = None

            if hasattr(self, "tbt_subscriptions"):
                self.tbt_subscriptions.clear()
            if hasattr(self, "tbt_symbol_to_ticker"):
                self.tbt_symbol_to_ticker.clear()
            if hasattr(self, "tbt_ticker_to_symbol"):
                self.tbt_ticker_to_symbol.clear()

            if hasattr(self, "fyers_adapter") and self.fyers_adapter:
                try:
                    self.fyers_adapter.disconnect(clear_mappings=True)
                except Exception:
                    pass
                self.fyers_adapter = None

            # Force cleanup ZMQ
            try:
                if hasattr(self, "socket") and self.socket:
                    self.socket.close(linger=0)

                if hasattr(self, "zmq_port"):
                    with self._port_lock:
                        self._bound_ports.discard(self.zmq_port)
            except Exception:
                pass

            # print("Force cleanup completed")

        except Exception:
            pass  # Suppress all errors in force cleanup
