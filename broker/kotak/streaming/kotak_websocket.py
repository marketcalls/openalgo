"""
Isolated, multi-client-safe WebSocket client for Kotak broker, using HSWebSocketLib.
Inspired by AliceBlue architecture, with per-instance state and thread safety.
Enhanced with partial update handling like AliceBlue's tick feed processing.

DEPRECATION WARNING (Kotak Neo Sept 2026 update):
HSM (HSWebSocketLib) is deprecated by Kotak. No longer used in their own SDK (v3.0.6+).
Use KotakSFeedWebSocket (sfeed_websocket.py) instead — it supports new CAS and
market-status message types, and feeds are resolved dynamically per data centre.
This client continues to work via the legacy mlhsm endpoint but may be retired by Kotak.
"""

import json
import threading
import time
from collections import deque

from utils.logging import get_logger

from .HSWebSocketLib import HSWebSocket

logger = get_logger(__name__)


class KotakWebSocket:
    # Scrips per subscribe frame. HSI caps a single frame at MAX_SCRIPS, so a
    # larger batch has to be split. The adapter reads this rather than assuming
    # a limit, because SFeed's is very different.
    MAX_BATCH_SIZE = 100

    def __init__(self, auth_config, ws_url="wss://mlhsm.kotaksecurities.com"):
        """
        Each instance is isolated: no shared state.
        auth_config: dict with keys 'auth_token', 'sid', 'hs_server_id', 'access_token'

        The default host is deliberate and is not interchangeable with Kotak's
        newer feeds. Kotak runs three market-data broadcast sources and resolves
        one per data centre from a config service:

            GET https://lapi.kotaksecurities.com/5config/config
                ?appVersion=<v>&platform=api&environment=prod
            {data_center}_broadcast_source          -> "hs" | "sh" | "ks"
            {data_center}_{source}_broadcast_endpoint

        This client speaks "hs" (hypersync/HSM) and only that: big-endian, a
        one-byte message type, codes 1-10 (see HSWebSocketLib.BinRespTypes).
        "sh" is SFeed at sfeed.kotaksecurities.com/apifeed and "ks" is
        cdtstream.kotaksecurities.com/mfeed, both little-endian with a 9-byte
        header and uint16 codes (104, 105, 6511, 7207, ...). The code spaces do
        not overlap, so pointing ws_url at either without replacing
        HSWebSocketLib gives a socket that connects, authenticates and then
        never yields a usable tick.

        That also answers where the CAS (104) and market-status (105/6511/6521)
        message types Kotak added in Aug-Sep 2026 went: they are SFeed message
        types and cannot arrive here. HSWebSocketLib skips unknown feed types
        and response types while keeping byte alignment, so nothing breaks if
        the broker ever does send something new on this socket.

        Known risk, checked against the live prod config on 2026-09-06: every
        data centre now selects "sh" or "ks" and none selects "hs". The
        *_hs_broadcast_endpoint keys still exist and mlhsm still serves, so this
        works today, but Kotak's own SDK no longer references mlhsm at all.
        Treat HSM as legacy and expect a migration to be needed eventually.
        """
        self.auth_config = auth_config.copy()
        self.ws_url = ws_url
        self.ws = HSWebSocket()
        self._lock = threading.RLock()
        self._send_lock = threading.Lock()  # Serialize WebSocket sends to prevent frame corruption
        self.ws._send_lock = self._send_lock  # Share lock with HSWebSocket for ack sends
        self._subscriptions = set()  # (exchange, token, type)
        self._is_connected = False
        self._is_authenticated = False
        self._should_run = True
        self._thread = None
        self._on_quote = None
        self._on_depth = None
        self._on_index = None
        self._on_error = None
        self._on_open = None
        self._on_close = None
        self._last_quote = {}
        self._last_depth = {}
        self._last_index = {}
        self._pending_msgs = deque()  # queue for messages before connection

        # **CRITICAL FIX**: Add state storage like AliceBlue for partial updates
        self._symbol_state = {}  # Store last known complete state for each symbol

    def set_callbacks(
        self,
        on_quote=None,
        on_depth=None,
        on_index=None,
        on_error=None,
        on_open=None,
        on_close=None,
    ):
        self._on_quote = on_quote
        self._on_depth = on_depth
        self._on_index = on_index
        self._on_error = on_error
        self._on_open = on_open
        self._on_close = on_close

    def connect(self):
        """Start the websocket connection in a new thread. Idempotent."""

        def _run():
            try:
                self.ws.open_connection(
                    url=self.ws_url,
                    token=self.auth_config["auth_token"],
                    sid=self.auth_config["sid"],
                    on_open=self._handle_open,
                    on_message=self._handle_message,
                    on_error=self._handle_error,
                    on_close=self._handle_close,
                )
            except Exception as e:
                logger.error(f"KotakWebSocket connection error: {e}")
                if self._on_error:
                    self._on_error(e)

        thread = threading.Thread(target=_run, daemon=True)

        # Check and claim the thread slot atomically. is_connected() is still
        # False while the handshake is in flight, so callers cannot guard this
        # themselves — a second connect() during that window would start a
        # second run thread and orphan the first WebSocketApp along with its
        # socket, which nothing would ever close.
        with self._lock:
            if not self._should_run:
                logger.warning("connect() called on a closed KotakWebSocket, ignoring")
                return
            if self._thread is not None and self._thread.is_alive():
                logger.warning(
                    "connect() called while a connection thread is already running, ignoring"
                )
                return
            self._thread = thread

        thread.start()

    def close(self):
        with self._lock:
            if not self._should_run:
                return  # Already closed, avoid double-close
            self._is_connected = False
            self._is_authenticated = False
            self._should_run = False
            # Prevent callbacks from firing during/after explicit close.
            # The adapter handles reconnection; firing these here would double-trigger.
            self._on_close = None
            self._on_error = None
            self._on_open = None
            thread = self._thread
            self._thread = None
        self.ws.close()
        if thread:
            thread.join(timeout=5)
        with self._lock:
            self._pending_msgs.clear()
            self._subscriptions.clear()
            self._symbol_state.clear()
            self._last_quote = {}
            self._last_depth = {}
            self._last_index = {}

    def subscribe(self, exchange, token, sub_type="mws", channelnum="1"):
        """Subscribe to a symbol (quote, depth, or index). sub_type: mws, dps, ifs, etc."""
        with self._lock:
            self._subscriptions.add((exchange, token, sub_type))
        msg = {"type": sub_type, "scrips": f"{exchange}|{token}", "channelnum": channelnum}
        self._send(msg)

    def unsubscribe(self, exchange, token, sub_type="mwu", channelnum="1"):
        """Unsubscribe from a symbol."""
        with self._lock:
            self._subscriptions.discard((exchange, token, sub_type))
            # Clean up cached state if no subscriptions remain for this symbol
            symbol_key = f"{exchange}|{token}"
            has_remaining = any(
                ex == exchange and tk == token for ex, tk, _ in self._subscriptions
            )
            if not has_remaining:
                self._symbol_state.pop(symbol_key, None)
        msg = {"type": sub_type, "scrips": f"{exchange}|{token}", "channelnum": channelnum}
        self._send(msg)

    def subscribe_batch(self, scrips, sub_type="mws", channelnum="1"):
        """Subscribe to multiple scrips in a single WebSocket frame.

        Args:
            scrips: iterable of (exchange, token) tuples
            sub_type: mws (quote), dps (depth), ifs (index)
            channelnum: HSI channel number
        """
        scrips = list(scrips)
        if not scrips:
            return
        with self._lock:
            for exchange, token in scrips:
                self._subscriptions.add((exchange, token, sub_type))
        # HSI protocol uses '&' as the scrip separator (see HSWebSocketLib.is_scrip_ok)
        scrip_str = "&".join(f"{ex}|{tk}" for ex, tk in scrips)
        msg = {"type": sub_type, "scrips": scrip_str, "channelnum": channelnum}
        logger.info(
            f"[KOTAK WSS BATCH] sub_type={sub_type} count={len(scrips)} scrips={scrip_str}"
        )
        self._send(msg)

    def unsubscribe_batch(self, scrips, sub_type="mwu", channelnum="1"):
        """Unsubscribe from multiple scrips in a single WebSocket frame."""
        scrips = list(scrips)
        if not scrips:
            return
        with self._lock:
            for exchange, token in scrips:
                self._subscriptions.discard((exchange, token, sub_type))
                symbol_key = f"{exchange}|{token}"
                has_remaining = any(
                    ex == exchange and tk == token for ex, tk, _ in self._subscriptions
                )
                if not has_remaining:
                    self._symbol_state.pop(symbol_key, None)
        scrip_str = "&".join(f"{ex}|{tk}" for ex, tk in scrips)
        msg = {"type": sub_type, "scrips": scrip_str, "channelnum": channelnum}
        self._send(msg)

    def _send(self, msg):
        with self._lock:
            if not self._is_connected or self.ws is None:
                logger.debug(f"[KOTAK WSS QUEUE] Queuing message until connection open: {msg}")
                self._pending_msgs.append(msg)
                return
        try:
            logger.debug(f"[KOTAK WSS SEND] {msg}")
            with self._send_lock:
                self.ws.hs_send(json.dumps(msg))
            logger.debug(f"Sent message: {msg}")
        except Exception as e:
            logger.error(f"Error sending message: {e}")
            with self._lock:
                on_error = self._on_error
            if on_error:
                on_error(e)

    def _handle_open(self):
        logger.debug("KotakWebSocket connection opened")
        logger.debug("[KOTAK WSS EVENT] Connection opened")
        self._is_authenticated = False
        # Send explicit connection request before any subscriptions
        try:
            cn_msg = {
                "type": "cn",
                "Authorization": self.auth_config.get("auth_token"),
                "Sid": self.auth_config.get("sid"),
            }
            logger.debug(
                "[KOTAK WSS SEND] Sending explicit connection request "
                f"(auth={bool(cn_msg['Authorization'])}, sid={bool(cn_msg['Sid'])})"
            )
            with self._send_lock:
                self.ws.hs_send(json.dumps(cn_msg))
        except Exception as e:
            logger.error(f"Error sending explicit connection request: {e}")
            with self._lock:
                on_error = self._on_error
            if on_error:
                on_error(e)
        # Do NOT flush pending messages here; wait for cn ack
        with self._lock:
            on_open = self._on_open
        if on_open:
            on_open()

    def _flush_pending_subscriptions(self):
        # Copy pending messages under lock, then send outside lock to avoid deadlock
        with self._lock:
            pending = list(self._pending_msgs)
            self._pending_msgs.clear()
        for msg in pending:
            try:
                logger.debug(f"[KOTAK WSS SEND/FLUSH] {msg}")
                with self._send_lock:
                    self.ws.hs_send(json.dumps(msg))
            except Exception as e:
                logger.error(f"Error sending pending message: {e}")
                with self._lock:
                    on_error = self._on_error
                if on_error:
                    on_error(e)

    def _handle_close(self):
        logger.debug("KotakWebSocket connection closed")
        logger.debug("[KOTAK WSS EVENT] Connection closed")
        with self._lock:
            self._is_connected = False
            self._is_authenticated = False
            on_close = self._on_close
        if on_close:
            on_close()

    def _handle_error(self, error):
        logger.error(f"KotakWebSocket error: {error}")
        logger.error(f"[KOTAK WSS EVENT] Error: {error}")
        with self._lock:
            on_error = self._on_error
        if on_error:
            on_error(error)

    def _handle_message(self, message):
        logger.debug(f"[KOTAK WSS RECV] {message}")
        try:
            data = json.loads(message) if isinstance(message, str) else message
            if not data:
                return

            # **CRITICAL FIX**: Process each item in list separately
            if isinstance(data, list):
                for item in data:
                    self._process_single_message(item)
            else:
                self._process_single_message(data)

        except Exception as e:
            logger.error(f"Error handling message: {e}")
            with self._lock:
                on_error = self._on_error
            if on_error:
                on_error(e)

    def _process_single_message(self, msg):
        """Process a single message item."""
        # Handle connection ack
        if msg.get("type") == "cn":
            if msg.get("stat") == "Ok":
                logger.debug(
                    "[KOTAK WSS HANDSHAKE] Connection acknowledged by broker. Flushing pending subscriptions."
                )
                with self._lock:
                    self._is_connected = True
                    self._is_authenticated = True
                self._flush_pending_subscriptions()
            else:
                logger.error(
                    f"[KOTAK WSS HANDSHAKE] Connection authentication failed: {msg}"
                )
                with self._lock:
                    self._is_connected = False
                    self._is_authenticated = False
                with self._lock:
                    on_error = self._on_error
                if on_error:
                    on_error(
                        Exception(f"Authentication failed: {msg.get('stat', 'unknown')}")
                    )
            return

        # **CRITICAL FIX**: Create symbol key for state management
        token = msg.get("tk", "")
        exchange = msg.get("e", "")
        symbol_key = f"{exchange}|{token}"

        # Identify type and process
        name = msg.get("name", "")
        if name == "dp":
            # Depth data
            depth = self._parse_depth_with_state(msg, symbol_key)
            with self._lock:
                self._last_depth = depth
            if self._on_depth:
                self._on_depth(depth)
        elif name == "if":
            # Index data
            index = self._parse_index(msg)
            with self._lock:
                self._last_index = index
            if self._on_index:
                self._on_index(index)
        elif "ltp" in msg or any(field in msg for field in ["bp", "sp", "op", "h", "lo", "c", "v"]):
            # Quote data - handle with state merging
            quote = self._parse_quote_with_state(msg, symbol_key)
            with self._lock:
                self._last_quote = quote
            if self._on_quote:
                self._on_quote(quote)

    def _is_partial_update(self, msg):
        """
        Determine if this is a partial update based on missing expected fields.
        FIXED to be less aggressive and preserve complete initial data.
        """
        # If we have LTP and symbol name, check if we have OHLC data
        ltp = msg.get("ltp", 0)
        symbol_name = msg.get("ts", "")

        # Check for presence of OHLC fields
        has_open = "op" in msg and msg.get("op", 0) != 0
        has_high = "h" in msg and msg.get("h", 0) != 0
        has_low = "lo" in msg and msg.get("lo", 0) != 0
        has_close = "c" in msg and msg.get("c", 0) != 0

        # If we have LTP, symbol name, and at least some OHLC data, treat as complete
        if ltp and symbol_name and (has_open or has_high or has_low or has_close):
            return False  # Complete enough to process

        # If we only have LTP and no symbol name or OHLC, it's partial
        if ltp and not symbol_name and not (has_open or has_high or has_low or has_close):
            return True

        return False  # Default to treating as complete

    def _parse_quote_with_state(self, msg, symbol_key):
        """
        Parse quote data with AliceBlue-style state merging for partial updates.
        """
        # Snapshot previous state under lock
        with self._lock:
            prev_state = self._symbol_state.get(symbol_key, {}).copy() if symbol_key in self._symbol_state else None

        # Check if this is a partial update (pure computation, no lock needed)
        is_partial = self._is_partial_update(msg)

        if is_partial and prev_state is not None:
            # This is a partial update - merge with stored state like AliceBlue
            logger.debug(f"Partial quote update detected for {symbol_key}")

            # Start with the last known complete state
            merged_data = prev_state

            # Update only the fields present in the partial update
            for key, value in msg.items():
                # Skip zero values that indicate "no update" for price fields
                if key in ["op", "h", "lo", "c", "bp", "sp"] and value == 0.0:
                    continue
                elif key == "v" and value == 0.0:  # volume
                    continue
                elif key == "ts" and not value:  # symbol name
                    continue
                else:
                    merged_data[key] = value

            # Use merged data for parsing
            msg = merged_data
            logger.debug(f"Merged quote data for {symbol_key}")

        # Parse the complete data (either original or merged)
        quote = {
            "bid": float(msg.get("bp", 0)),
            "ask": float(msg.get("sp", 0)),
            "open": float(msg.get("op", 0)),
            "high": float(msg.get("h", 0)),
            "low": float(msg.get("lo", 0)),
            "ltp": float(msg.get("ltp", 0)),
            "prev_close": float(msg.get("c", 0)),
            "volume": float(msg.get("v", 0)),
            "ts": msg.get("ts", ""),
            "tk": msg.get("tk", ""),
            "e": msg.get("e", ""),
        }

        # Store the complete state for future partial updates
        with self._lock:
            self._symbol_state[symbol_key] = msg.copy()

        return quote

    def _parse_depth_with_state(self, msg, symbol_key):
        """
        Parse depth data with AliceBlue-style state merging for partial updates.
        FIXED to use actual order counts from Kotak data.
        """
        # Check if this is a partial depth update (pure computation, no lock needed)
        has_price_data = any(
            key in msg
            for key in ["bp", "bp1", "bp2", "bp3", "bp4", "sp", "sp1", "sp2", "sp3", "sp4"]
        )

        if not has_price_data:
            # Snapshot previous state under lock for merging
            with self._lock:
                stored_data = self._symbol_state.get(symbol_key, {}).copy() if symbol_key in self._symbol_state else None

            if stored_data is not None:
                # This is a partial update with only quantities - merge with stored state
                logger.debug(f"Partial depth update detected for {symbol_key}")

                # Merge quantity updates with stored price data
                for key, value in msg.items():
                    if key in [
                        "bq",
                        "bq1",
                        "bq2",
                        "bq3",
                        "bq4",
                        "bs",
                        "bs1",
                        "bs2",
                        "bs3",
                        "bs4",
                        "bno1",
                        "bno2",
                        "bno3",
                        "bno4",
                        "bno5",  # CRITICAL: Include bid order counts
                        "sno1",
                        "sno2",
                        "sno3",
                        "sno4",
                        "sno5",
                    ]:  # CRITICAL: Include ask order counts
                        stored_data[key] = value
                    elif key not in ["tk", "e"] and value:  # Update other non-zero fields
                        stored_data[key] = value

                # Use merged data for parsing
                msg = stored_data
                logger.debug(f"Merged depth data for {symbol_key}")

        # Parse depth data with CORRECT order counts (pure computation, no lock needed)
        bids = []
        asks = []
        for i in range(5):
            price_key = f"bp{i}" if i > 0 else "bp"
            qty_key = f"bq{i}" if i > 0 else "bq"
            ask_price_key = f"sp{i}" if i > 0 else "sp"
            ask_qty_key = f"bs{i}" if i > 0 else "bs"

            # **CRITICAL FIX**: Use correct order count fields
            bid_orders_key = f"bno{i + 1}"  # bno1, bno2, bno3, bno4, bno5
            ask_orders_key = f"sno{i + 1}"  # sno1, sno2, sno3, sno4, sno5

            # Bids
            price = float(msg.get(price_key, 0))
            quantity = int(msg.get(qty_key, 0))
            bid_orders = int(msg.get(bid_orders_key, 0))  # Use actual bid order count

            if price > 0 and price != 21474836.48 and quantity >= 0:
                bids.append(
                    {
                        "price": price,
                        "quantity": quantity,
                        "orders": bid_orders,  # FIXED: Use actual order count
                    }
                )

            # Asks
            price = float(msg.get(ask_price_key, 0))
            quantity = int(msg.get(ask_qty_key, 0))
            ask_orders = int(msg.get(ask_orders_key, 0))  # Use actual ask order count

            if price > 0 and price != 21474836.48 and quantity >= 0:
                asks.append(
                    {
                        "price": price,
                        "quantity": quantity,
                        "orders": ask_orders,  # FIXED: Use actual order count
                    }
                )

        # Ensure we always have 5 levels
        while len(bids) < 5:
            bids.append({"price": 0, "quantity": 0, "orders": 0})
        while len(asks) < 5:
            asks.append({"price": 0, "quantity": 0, "orders": 0})

        depth = {
            "bids": bids[:5],
            "asks": asks[:5],
            "totalbuyqty": sum(b["quantity"] for b in bids),
            "totalsellqty": sum(a["quantity"] for a in asks),
            "ltp": float(msg.get("ltp", 0)),
            "ltq": int(msg.get("ltq", 0)),
            "volume": float(msg.get("v", 0)),
            "open": float(msg.get("op", 0)),
            "high": float(msg.get("h", 0)),
            "low": float(msg.get("lo", 0)),
            "prev_close": float(msg.get("c", 0)),
            "oi": int(msg.get("oi", 0)),
            "ts": msg.get("ts", ""),
            "tk": msg.get("tk", ""),
            "e": msg.get("e", ""),
        }

        # Store the complete state for future partial updates
        with self._lock:
            self._symbol_state[symbol_key] = msg.copy()

        return depth

    def _parse_quote(self, msg):
        """Legacy method - maintained for backward compatibility."""
        return self._parse_quote_with_state(msg, f"{msg.get('e', '')}|{msg.get('tk', '')}")

    def _parse_depth(self, msg):
        """Legacy method - maintained for backward compatibility."""
        return self._parse_depth_with_state(msg, f"{msg.get('e', '')}|{msg.get('tk', '')}")

    def _parse_index(self, msg):
        # See index_key_mapping for all fields
        return {
            "ltp": float(msg.get("iv", 0)),
            "prev_close": float(msg.get("ic", 0)),
            "timestamp": msg.get("tvalue", ""),
            "high": float(msg.get("highPrice", 0)),
            "low": float(msg.get("lowPrice", 0)),
            "open": float(msg.get("openingPrice", 0)),
            "mul": float(msg.get("mul", 0)),
            "prec": int(msg.get("prec", 0)),
            "cng": float(msg.get("cng", 0)),
            "nc": float(msg.get("nc", 0)),
            "tk": msg.get("tk", ""),
            "e": msg.get("e", ""),
        }

    def get_last_quote(self):
        with self._lock:
            return self._last_quote.copy()

    def get_last_depth(self):
        with self._lock:
            return self._last_depth.copy()

    def get_last_index(self):
        with self._lock:
            return self._last_index.copy()

    def is_connected(self):
        with self._lock:
            return self._is_connected

    def wait_until_closed(self, timeout=None):
        with self._lock:
            thread = self._thread
        if thread:
            thread.join(timeout)
