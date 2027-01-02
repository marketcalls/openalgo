"""
Fyers HSM WebSocket Client
Implements binary protocol for real-time market data streaming
Based on official Fyers library analysis
"""

import base64
import json
import struct
import threading
import time
from collections.abc import Callable
from datetime import datetime
from typing import Any, Dict, List, Optional

import websocket

from database.auth_db import get_auth_token
from utils.logging import get_logger
from utils.tls import verified_sslopt

# Caps on one HSM subscribe frame. Measured on OpenAlgo Desktop (same HSM
# protocol, Dec 2026): a frame of up to 250 topics streamed, 300 or more
# streamed nothing although Fyers acknowledged the subscribe, and a 500 + 100
# request streamed only the 100. A server limit near 4096 bytes per subscribe
# message is suspected, not proven. 2048 bytes is below the largest frame that
# streamed in every measurement and half the suspected limit; 100 topics keeps
# a frame of long if| index names under it as well.
MAX_TOPICS_PER_FRAME = 100
MAX_FRAME_BYTES = 2048

# Bytes of a subscribe frame besides its topics: u16 length, request type,
# field count, field 1 id + u16 length + u16 topic count, field 2 id + u16
# length + channel. Each topic adds one length byte and its own bytes.
SUBSCRIBE_FRAME_OVERHEAD = 13

# Gap between the frames of one subscribe call, so Fyers does not receive a
# burst of frames at once. Only the caller's thread waits; the reconnect replay
# on the reader thread sends back to back.
SUBSCRIBE_FRAME_GAP_SEC = 0.05


def _topic_cost(topic: str) -> int:
    return 1 + len(str(topic).encode("ascii"))


def _is_depth(topic: str) -> bool:
    return topic.startswith("dp|")


def _chunk_topics(topics: list[str]) -> list[list[str]]:
    """Split topics into subscribe frames within both caps.

    Depth (dp) topics never share a frame with quote (sf, if) topics. When one
    frame holds both the dp and the sf topic of a symbol, Fyers streams only
    the depth, and that symbol's depth ticks have no last price. Quotes go
    first, so the first depth tick can already carry them.

    A chunk also closes when one more topic would exceed MAX_TOPICS_PER_FRAME
    or make the built frame larger than MAX_FRAME_BYTES. Every topic lands in
    exactly one chunk, and each of the two groups keeps its order.
    """
    chunks: list[list[str]] = []
    current: list[str] = []
    size = SUBSCRIBE_FRAME_OVERHEAD
    for topic in sorted(topics, key=_is_depth):
        cost = _topic_cost(topic)
        if current and (
            len(current) >= MAX_TOPICS_PER_FRAME
            or size + cost > MAX_FRAME_BYTES
            or _is_depth(topic) != _is_depth(current[0])
        ):
            chunks.append(current)
            current = []
            size = SUBSCRIBE_FRAME_OVERHEAD
        current.append(topic)
        size += cost
    if current:
        chunks.append(current)
    return chunks


class FyersHSMWebSocket:
    """
    Fyers HSM WebSocket client using binary protocol
    Handles all exchanges: NSE, NFO, BSE, BFO, MCX
    """

    HSM_URL = "wss://socket.fyers.in/hsm/v1-5/prod"
    SYMBOLS_TOKEN_API = "https://api-t1.fyers.in/data/symbol-token"

    # Data field mappings (from official library map.json)
    DATA_FIELDS = [
        "ltp",
        "vol_traded_today",
        "last_traded_time",
        "exch_feed_time",
        "bid_size",
        "ask_size",
        "bid_price",
        "ask_price",
        "last_traded_qty",
        "tot_buy_qty",
        "tot_sell_qty",
        "avg_trade_price",
        "OI",
        "low_price",
        "high_price",
        "Yhigh",
        "Ylow",
        "lower_ckt",
        "upper_ckt",
        "open_price",
        "prev_close_price",
        "type",
        "symbol",
    ]

    INDEX_FIELDS = [
        "ltp",
        "prev_close_price",
        "exch_feed_time",
        "high_price",
        "low_price",
        "open_price",
        "type",
        "symbol",
    ]

    DEPTH_FIELDS = [
        "bid_price1",
        "bid_price2",
        "bid_price3",
        "bid_price4",
        "bid_price5",
        "ask_price1",
        "ask_price2",
        "ask_price3",
        "ask_price4",
        "ask_price5",
        "bid_size1",
        "bid_size2",
        "bid_size3",
        "bid_size4",
        "bid_size5",
        "ask_size1",
        "ask_size2",
        "ask_size3",
        "ask_size4",
        "ask_size5",
        "bid_order1",
        "bid_order2",
        "bid_order3",
        "bid_order4",
        "bid_order5",
        "ask_order1",
        "ask_order2",
        "ask_order3",
        "ask_order4",
        "ask_order5",
        "type",
        "symbol",
    ]

    # Exchange segment mapping
    EXCHANGE_SEGMENTS = {
        "1010": "nse_cm",  # NSE Cash
        "1011": "nse_fo",  # NSE F&O
        "1120": "mcx_fo",  # MCX F&O
        "1210": "bse_cm",  # BSE Cash
        "1211": "bse_fo",  # BSE F&O
        "1212": "bcs_fo",  # BSE Currency
        "1012": "cde_fo",  # CDE F&O
        "1020": "nse_com",  # NSE Commodity
    }

    # Reconnection settings
    MAX_RECONNECT_ATTEMPTS = 10
    BASE_RECONNECT_DELAY = 5
    MAX_RECONNECT_DELAY = 60

    # Health check settings - detect silent stalls
    HEALTH_CHECK_INTERVAL = 30  # Check every 30 seconds
    DATA_TIMEOUT = 90  # Consider stalled if no data for 90 seconds

    def __init__(self, access_token: str, log_path: str = "", user_id: str | None = None):
        """
        Initialize HSM WebSocket client

        Args:
            access_token: Fyers access token in format "appid:token"
            log_path: Path for logging (optional)
            user_id: OpenAlgo user id, used to re-read a fresh access token from
                the database on reconnect (tokens roll over daily at ~3 AM IST)
        """
        self.access_token = access_token
        self.user_id = user_id
        self.logger = get_logger("fyers_hsm_websocket")

        # Initialize health-check stop event BEFORE the HSM key extraction so
        # cleanup paths can reference it even when __init__ raises (the
        # extraction call below). Without this the disconnect logged after a
        # failed init crashes with "no attribute '_health_check_stop_event'".
        self._health_check_stop_event = threading.Event()

        # Extract HSM key from token. _extract_hsm_key returns None either when
        # the JWT exp claim is in the past (logged as "Access token has
        # expired") or when decoding fails. The most common cause in
        # production is the daily token expiry, so the raised message includes
        # auth keywords so the websocket_proxy ConnectionPool recovery (issue
        # #1419) can detect it and rebuild the adapter with a fresh token.
        self.hsm_key = self._extract_hsm_key(access_token)
        if not self.hsm_key:
            raise ValueError(
                "Failed to extract HSM key from access token — "
                "access token has expired or is invalid"
            )

        self.logger.debug("HSM key extracted from access token")

        # WebSocket connection
        self.ws = None
        self.ws_thread = None
        self.connected = False
        self.authenticated = False
        self.running = False

        # Reconnection state
        self.reconnect_enabled = True
        self.reconnect_attempts = 0

        # Health check state. _health_check_stop_event is already initialized
        # at the top of __init__ so cleanup-after-failed-init paths can use it.
        self._last_message_time = None
        self._health_check_thread = None

        # Data structures
        self.subscriptions = {}  # topic_id -> topic_name mapping
        self.symbol_mappings = {}  # hsm_token -> original_symbol
        self.scrips_data = {}  # topic_id -> data for scrips
        self.index_data = {}  # topic_id -> data for indices
        self.depth_data = {}  # topic_id -> data for depth

        # Track pending subscriptions for resubscription after reconnect
        self._pending_hsm_symbols = []

        # Callbacks
        self.on_message_callback = None
        self.on_error_callback = None
        self.on_open_callback = None
        self.on_close_callback = None

        # Threading
        self.lock = threading.Lock()

        # Initialize data structures to prevent AttributeError in cleanup
        self.subscriptions = {}
        self.symbol_mappings = {}
        self.scrips_data = {}
        self.index_data = {}
        self.depth_data = {}

        # Source identifier
        self.source = "OpenAlgo-HSM"
        self.mode = "P"  # Production mode

    def _extract_hsm_key(self, access_token: str) -> str | None:
        """
        Extract HSM key from JWT access token

        Args:
            access_token: Fyers access token

        Returns:
            HSM key string or None if extraction fails
        """
        try:
            # Remove app_id prefix if present
            if ":" in access_token:
                _, token = access_token.split(":", 1)
            else:
                token = access_token

            # Decode JWT token
            header_b64, payload_b64, signature = token.split(".")

            # Add padding if needed
            payload_b64 += "=" * (4 - len(payload_b64) % 4)

            # Decode base64
            decoded_payload = base64.urlsafe_b64decode(payload_b64)
            payload = json.loads(decoded_payload.decode())

            # Extract HSM key
            hsm_key = payload.get("hsm_key")

            # Check token expiration
            exp_time = payload.get("exp", 0)
            current_time = int(time.time())

            if exp_time - current_time < 0:
                self.logger.error("Access token has expired")
                return None

            return hsm_key

        except Exception as e:
            self.logger.error(f"Failed to extract HSM key: {e}")
            return None

    def _create_auth_message(self) -> bytearray:
        """
        Create HSM authentication message in binary format

        Returns:
            Binary authentication message
        """
        buffer_size = 18 + len(self.hsm_key) + len(self.source)

        byte_buffer = bytearray()

        # Data length (buffer_size - 2)
        byte_buffer.extend(struct.pack("!H", buffer_size - 2))

        # Request type = 1 (authentication)
        byte_buffer.extend(bytes([1]))

        # Field count = 4
        byte_buffer.extend(bytes([4]))

        # Field-1: AuthToken (HSM key)
        byte_buffer.extend(bytes([1]))  # Field ID
        byte_buffer.extend(struct.pack("!H", len(self.hsm_key)))
        byte_buffer.extend(self.hsm_key.encode())

        # Field-2: Mode
        byte_buffer.extend(bytes([2]))  # Field ID
        byte_buffer.extend(struct.pack("!H", 1))
        byte_buffer.extend(self.mode.encode("utf-8"))

        # Field-3: Unknown flag
        byte_buffer.extend(bytes([3]))  # Field ID
        byte_buffer.extend(struct.pack("!H", 1))
        byte_buffer.extend(bytes([1]))

        # Field-4: Source
        byte_buffer.extend(bytes([4]))  # Field ID
        byte_buffer.extend(struct.pack("!H", len(self.source)))
        byte_buffer.extend(self.source.encode())

        return byte_buffer

    def _create_subscription_message(self, hsm_symbols: list[str], channel: int = 11) -> bytearray:
        """
        Create subscription message in binary format

        Args:
            hsm_symbols: List of HSM tokens (e.g., ["sf|bse_cm|500325"])
            channel: Channel number

        Returns:
            Binary subscription message
        """
        # self.logger.info(f"Creating subscription message for {len(hsm_symbols)} symbols")

        # Create scrips data
        scrips_data = bytearray()
        scrips_data.append(len(hsm_symbols) >> 8 & 0xFF)
        scrips_data.append(len(hsm_symbols) & 0xFF)

        for i, symbol in enumerate(hsm_symbols, 1):
            symbol_bytes = str(symbol).encode("ascii")
            scrips_data.append(len(symbol_bytes))
            scrips_data.extend(symbol_bytes)
            self.logger.debug(
                f"  Symbol {i}/{len(hsm_symbols)}: {symbol} ({len(symbol_bytes)} bytes)"
            )

        # Build complete message
        data_len = 6 + len(scrips_data)

        buffer_msg = bytearray()
        buffer_msg.extend(struct.pack(">H", data_len))
        buffer_msg.append(4)  # Request type = 4 (subscription)
        buffer_msg.append(2)  # Field count = 2

        # Field-1: Symbols
        buffer_msg.append(1)  # Field ID
        buffer_msg.extend(struct.pack(">H", len(scrips_data)))
        buffer_msg.extend(scrips_data)

        # Field-2: Channel
        buffer_msg.append(2)  # Field ID
        buffer_msg.extend(struct.pack(">H", 1))
        buffer_msg.append(channel)

        return buffer_msg

    @staticmethod
    def _auth_response_ok(data: bytearray) -> bool:
        """Return True if a request-type-1 frame reports authentication accepted.

        Layout after the 2-byte length, 1-byte request type and 1-byte field
        count: ``[field id][u16 field length][value]``. The first field carries
        the status string, which is ``"K"`` when the hsm_key was accepted. A
        frame too short to hold the field is treated as a failure rather than
        silently passing.
        """
        try:
            if len(data) < 8:
                return False
            field_length = struct.unpack("!H", data[5:7])[0]
            return data[7 : 7 + field_length].decode("utf-8", errors="replace") == "K"
        except (struct.error, IndexError):
            return False

    def _parse_binary_message(self, data: bytearray):
        """
        Parse incoming binary message from HSM WebSocket

        Args:
            data: Binary data received from WebSocket
        """
        try:
            if len(data) < 3:
                return

            # Get message type
            msg_type = data[2]

            if msg_type == 1:
                # Authentication response. The verdict is a status field, not the
                # mere arrival of the frame: byte 4 is the field ID, bytes 5-6 the
                # field length, and the value is "K" for accepted. Treating any
                # type-1 frame as success would report a rejected token as a
                # healthy connection that then never delivers a tick.
                if not self._auth_response_ok(data):
                    self.authenticated = False
                    self.logger.error(
                        "HSM authentication rejected by Fyers - the access token's "
                        "hsm_key was not accepted (re-authenticate the broker)"
                    )
                    if self.on_error_callback:
                        self.on_error_callback(
                            ConnectionError("Fyers HSM authentication failed - invalid token")
                        )
                    return

                self.authenticated = True
                self.logger.info("HSM authentication successful")

                # Resubscribe to symbols after reconnection
                if self._pending_hsm_symbols:
                    self._resubscribe_all()

                if self.on_open_callback:
                    self.on_open_callback()

            elif msg_type == 6:
                # Data feed message
                self.logger.debug(f"Received data feed message (type 6): {len(data)} bytes")
                self._parse_data_feed(data)

            elif msg_type == 13:
                # Master data (usually large message on connect)
                self.logger.debug(f"Received master data: {len(data)} bytes")

            elif msg_type == 4:
                # Subscription acknowledgment
                self.logger.debug("Subscription acknowledged")

            else:
                self.logger.debug(f"Received message type: {msg_type}, length: {len(data)} bytes")

        except Exception as e:
            self.logger.error(f"Error parsing binary message: {e}")
            if self.on_error_callback:
                self.on_error_callback(e)

    def _parse_data_feed(self, data: bytearray):
        """
        Parse data feed message (message type 6)

        Args:
            data: Binary data containing market data
        """
        try:
            if len(data) < 9:
                self.logger.warning(f"Data feed too short: {len(data)} bytes")
                return

            # Get scrip count
            scrip_count = struct.unpack("!H", data[7:9])[0]
            self.logger.debug(f"Data feed contains {scrip_count} scrips")
            offset = 9

            for i in range(scrip_count):
                if offset >= len(data):
                    self.logger.warning(f"Reached end of data at scrip {i}")
                    break

                # Get data type
                data_type = struct.unpack("B", data[offset : offset + 1])[0]
                offset += 1

                self.logger.debug(f"Processing scrip {i + 1}/{scrip_count}, data_type: {data_type}")

                if data_type == 83:  # Snapshot data feed
                    offset = self._parse_snapshot_data(data, offset)
                elif data_type == 85:  # Update data feed
                    offset = self._parse_update_data(data, offset)
                else:
                    self.logger.warning(f"Unknown data type: {data_type}, skipping")
                    break

        except Exception as e:
            self.logger.error(f"Error parsing data feed: {e}")

    def _parse_snapshot_data(self, data: bytearray, offset: int) -> int:
        """
        Parse snapshot data (data_type = 83)

        Args:
            data: Binary data
            offset: Current offset in data

        Returns:
            New offset after parsing
        """
        try:
            if offset + 3 > len(data):
                return offset

            # Get topic ID
            topic_id = struct.unpack("H", data[offset : offset + 2])[0]
            offset += 2

            # Get topic name length
            topic_name_len = struct.unpack("B", data[offset : offset + 1])[0]
            offset += 1

            if offset + topic_name_len > len(data):
                return offset

            # Get topic name (HSM token)
            topic_name = data[offset : offset + topic_name_len].decode("utf-8")
            offset += topic_name_len

            # Store mapping
            self.subscriptions[topic_id] = topic_name
            self.logger.debug(f"Mapped topic_id {topic_id} -> {topic_name}")

            # Parse based on topic type
            if topic_name.startswith("sf|"):
                offset = self._parse_scrip_snapshot(data, offset, topic_id, topic_name)
            elif topic_name.startswith("if|"):
                offset = self._parse_index_snapshot(data, offset, topic_id, topic_name)
            elif topic_name.startswith("dp|"):
                offset = self._parse_depth_snapshot(data, offset, topic_id, topic_name)

        except Exception as e:
            self.logger.error(f"Error parsing snapshot data: {e}")

        return offset

    def _parse_scrip_snapshot(
        self, data: bytearray, offset: int, topic_id: int, topic_name: str
    ) -> int:
        """Parse scrip snapshot data"""
        try:
            if offset + 1 > len(data):
                return offset

            field_count = struct.unpack("B", data[offset : offset + 1])[0]
            offset += 1

            scrip_data = {"type": "sf"}

            # Parse field values
            for index in range(field_count):
                if offset + 4 > len(data):
                    break

                value = struct.unpack(">i", data[offset : offset + 4])[0]
                offset += 4

                if value != -2147483648 and index < len(self.DATA_FIELDS):
                    scrip_data[self.DATA_FIELDS[index]] = value

            # Skip 2 bytes
            offset += 2

            if offset + 3 > len(data):
                return offset

            # Get multiplier and precision
            multiplier = struct.unpack(">H", data[offset : offset + 2])[0]
            scrip_data["multiplier"] = multiplier
            offset += 2

            precision = struct.unpack("B", data[offset : offset + 1])[0]
            scrip_data["precision"] = precision
            offset += 1

            # Parse exchange, token, symbol strings
            string_fields = ["exchange", "exchange_token", "symbol"]
            for field in string_fields:
                if offset + 1 > len(data):
                    break

                string_len = struct.unpack("B", data[offset : offset + 1])[0]
                offset += 1

                if offset + string_len > len(data):
                    break

                string_data = data[offset : offset + string_len].decode("utf-8", errors="ignore")
                scrip_data[field] = string_data
                offset += string_len

            # Add original symbol mapping and HSM token
            if topic_name in self.symbol_mappings:
                scrip_data["original_symbol"] = self.symbol_mappings[topic_name]
                self.logger.debug(
                    f"Symbol mapping: {topic_name} -> {self.symbol_mappings[topic_name]}"
                )
            else:
                self.logger.warning(f"No symbol mapping found for topic_name: {topic_name}")

            # Add HSM token for reliable matching in adapter
            scrip_data["hsm_token"] = topic_name

            # Store data
            self.scrips_data[topic_id] = scrip_data

            # Send to callback
            if self.on_message_callback:
                self.logger.debug(
                    f"Sending scrip data to callback: {scrip_data.get('symbol', 'Unknown')} LTP={scrip_data.get('ltp', 'N/A')}"
                )
                # Debug: Log all available fields in HSM data
                self.logger.debug(f"Complete HSM scrip_data fields: {list(scrip_data.keys())}")
                self.logger.debug(
                    f"OHLC values: open={scrip_data.get('open_price', 'N/A')}, high={scrip_data.get('high_price', 'N/A')}, low={scrip_data.get('low_price', 'N/A')}, close={scrip_data.get('prev_close_price', 'N/A')}"
                )
                self.on_message_callback(scrip_data)
            else:
                self.logger.warning(
                    f"No callback set for scrip data: {scrip_data.get('symbol', 'Unknown')}"
                )

        except Exception as e:
            self.logger.error(f"Error parsing scrip snapshot: {e}")

        return offset

    def _parse_index_snapshot(
        self, data: bytearray, offset: int, topic_id: int, topic_name: str
    ) -> int:
        """Parse index snapshot data"""
        try:
            if offset + 1 > len(data):
                return offset

            field_count = struct.unpack("B", data[offset : offset + 1])[0]
            offset += 1

            index_data = {"type": "if"}

            # Parse field values
            for index in range(field_count):
                if offset + 4 > len(data):
                    break

                value = struct.unpack(">i", data[offset : offset + 4])[0]
                offset += 4

                if value != -2147483648 and index < len(self.INDEX_FIELDS):
                    index_data[self.INDEX_FIELDS[index]] = value

            # Skip 2 bytes (similar to scrip snapshot)
            offset += 2

            # A message cut short here still publishes the prices read above
            if offset + 3 <= len(data):
                # Get multiplier and precision (index data also has these)
                index_data["multiplier"] = struct.unpack(">H", data[offset : offset + 2])[0]
                offset += 2

                index_data["precision"] = struct.unpack("B", data[offset : offset + 1])[0]
                offset += 1

                # Parse exchange, token, symbol strings (same as scrip)
                for field in ("exchange", "exchange_token", "symbol"):
                    if offset + 1 > len(data):
                        break

                    string_len = struct.unpack("B", data[offset : offset + 1])[0]
                    offset += 1

                    if offset + string_len > len(data):
                        break

                    string_data = data[offset : offset + string_len]
                    index_data[field] = string_data.decode("utf-8", errors="ignore")
                    offset += string_len

            # Add original symbol mapping and HSM token
            if topic_name in self.symbol_mappings:
                index_data["original_symbol"] = self.symbol_mappings[topic_name]

            # Add HSM token for reliable matching in adapter
            index_data["hsm_token"] = topic_name

            # Store data
            self.index_data[topic_id] = index_data

            # Send to callback
            if self.on_message_callback:
                self.on_message_callback(index_data)

        except Exception as e:
            self.logger.error(f"Error parsing index snapshot: {e}")

        return offset

    def _parse_depth_snapshot(
        self, data: bytearray, offset: int, topic_id: int, topic_name: str
    ) -> int:
        """Parse depth snapshot data"""
        try:
            if offset + 1 > len(data):
                return offset

            field_count = struct.unpack("B", data[offset : offset + 1])[0]
            offset += 1

            depth_data = {"type": "dp"}

            # Parse field values
            for index in range(field_count):
                if offset + 4 > len(data):
                    break

                value = struct.unpack(">i", data[offset : offset + 4])[0]
                offset += 4

                if value != -2147483648 and index < len(self.DEPTH_FIELDS):
                    depth_data[self.DEPTH_FIELDS[index]] = value

            # Skip 2 bytes (similar to scrip snapshot)
            offset += 2

            if offset + 3 > len(data):
                return offset

            # Get multiplier and precision (depth data also has these)
            multiplier = struct.unpack(">H", data[offset : offset + 2])[0]
            depth_data["multiplier"] = multiplier
            offset += 2

            precision = struct.unpack("B", data[offset : offset + 1])[0]
            depth_data["precision"] = precision
            offset += 1

            # Parse exchange, token, symbol strings (same as scrip)
            string_fields = ["exchange", "exchange_token", "symbol"]
            for field in string_fields:
                if offset + 1 > len(data):
                    break

                string_len = struct.unpack("B", data[offset : offset + 1])[0]
                offset += 1

                if offset + string_len > len(data):
                    break

                string_data = data[offset : offset + string_len].decode("utf-8", errors="ignore")
                depth_data[field] = string_data
                offset += string_len

            # Add original symbol mapping and HSM token
            if topic_name in self.symbol_mappings:
                depth_data["original_symbol"] = self.symbol_mappings[topic_name]

            # Add HSM token for reliable matching in adapter
            depth_data["hsm_token"] = topic_name

            # Store data
            self.depth_data[topic_id] = depth_data

            # Log depth data for debugging
            # self.logger.info(f"Parsed depth data: {depth_data.get('symbol', 'Unknown')}")
            self.logger.debug(
                f"Depth fields: bid_price1={depth_data.get('bid_price1', 'N/A')}, ask_price1={depth_data.get('ask_price1', 'N/A')}"
            )
            # self.logger.info(f"Multiplier={multiplier}, Precision={precision}")

            # Send to callback
            if self.on_message_callback:
                self.on_message_callback(depth_data)

        except Exception as e:
            self.logger.error(f"Error parsing depth snapshot: {e}")

        return offset

    def _parse_update_data(self, data: bytearray, offset: int) -> int:
        """
        Parse update data (data_type = 85)

        Args:
            data: Binary data
            offset: Current offset

        Returns:
            New offset
        """
        try:
            if offset + 3 > len(data):
                return offset

            # Get topic ID
            topic_id = struct.unpack("H", data[offset : offset + 2])[0]
            offset += 2

            # Get field count
            field_count = struct.unpack("B", data[offset : offset + 1])[0]
            offset += 1

            # Pick the stored state this topic updates
            topic_name = self.subscriptions.get(topic_id, "")
            if topic_name.startswith("sf|"):
                store, fields = self.scrips_data, self.DATA_FIELDS
            elif topic_name.startswith("if|"):
                store, fields = self.index_data, self.INDEX_FIELDS
            elif topic_name.startswith("dp|"):
                store, fields = self.depth_data, self.DEPTH_FIELDS
            else:
                store, fields = None, ()

            state = store.get(topic_id) if store is not None else None
            if state is None:
                # Unknown topic, or no snapshot yet: skip its fields
                return offset + field_count * 4

            # An update frame is one incremental change to the scrip. Apply
            # every field first and send the merged state once, as the
            # official SDK does. Sending after each field published the new
            # LTP with the previous tick's volume, bid and ask (issue #2318).
            changed = False
            for index in range(field_count):
                if offset + 4 > len(data):
                    break

                value = struct.unpack(">i", data[offset : offset + 4])[0]
                offset += 4

                if value != -2147483648 and index < len(fields):
                    if state.get(fields[index]) != value:
                        state[fields[index]] = value
                        changed = True

            if changed and self.on_message_callback:
                update_data = state.copy()
                update_data["update_type"] = "live"
                self.logger.debug(
                    f"Sending live update: {update_data.get('symbol', 'Unknown')} LTP={update_data.get('ltp', 'N/A')}"
                )
                self.on_message_callback(update_data)

        except Exception as e:
            self.logger.error(f"Error parsing update data: {e}")

        return offset

    def set_callbacks(self, on_message=None, on_error=None, on_open=None, on_close=None):
        """Set callback functions"""
        self.on_message_callback = on_message
        self.on_error_callback = on_error
        self.on_open_callback = on_open
        self.on_close_callback = on_close

    def _on_ws_open(self, ws):
        """Handle WebSocket open event"""
        self.connected = True
        self.reconnect_attempts = 0  # Reset reconnect counter on successful connection
        self._last_message_time = time.time()  # Initialize last message time

        self.logger.info("HSM WebSocket connected")

        # Start health check thread
        self._start_health_check()

        # Send authentication message
        auth_msg = self._create_auth_message()
        ws.send(auth_msg, opcode=websocket.ABNF.OPCODE_BINARY)
        # self.logger.info(f"Sent HSM authentication ({len(auth_msg)} bytes)")

    def _on_ws_message(self, ws, message):
        """Handle WebSocket message event"""
        # Update last message time for health check
        self._last_message_time = time.time()

        if isinstance(message, bytes):
            self._parse_binary_message(bytearray(message))
        else:
            self.logger.warning(f"Received unexpected text message: {message}")

    def _on_ws_pong(self, ws, message):
        """Treat a WebSocket pong as proof the connection is alive.

        The HSM feed sends no application-level heartbeat, so during a quiet or
        closed market ``_last_message_time`` would otherwise freeze and the
        data-stall watchdog would force a needless reconnect every
        ``DATA_TIMEOUT`` seconds. The protocol ping/pong (enabled via
        ``ping_interval`` on ``run_forever``) keeps the socket alive regardless
        of market activity, so we feed the liveness clock from it — making the
        watchdog fire only when the socket is genuinely dead (no data AND no
        pong).
        """
        self._last_message_time = time.time()

    def _on_ws_ping(self, ws, message):
        """A server-initiated ping also proves the socket is alive."""
        self._last_message_time = time.time()

    def _on_ws_error(self, ws, error):
        """Handle WebSocket error event"""
        self.logger.error(f"HSM WebSocket error: {error}")
        if self.on_error_callback:
            self.on_error_callback(error)

    def _on_ws_close(self, ws, close_status_code, close_msg):
        """Handle WebSocket close event"""
        self.connected = False
        self.authenticated = False

        if self.running:
            self.logger.warning(f"HSM WebSocket closed unexpectedly: {close_msg} ({close_status_code})")
        else:
            self.logger.debug(f"HSM WebSocket closed during shutdown: {close_msg} ({close_status_code})")

        if self.on_close_callback:
            self.on_close_callback()

    def connect(self):
        """Connect to HSM WebSocket with automatic reconnection"""
        if self.running:
            self.logger.warning("Already connected or connecting to HSM WebSocket")
            return

        self.running = True
        self.reconnect_enabled = True
        self.reconnect_attempts = 0

        # Run WebSocket in separate thread with reconnection loop
        self.ws_thread = threading.Thread(target=self._run_websocket, daemon=True)
        self.ws_thread.start()

        # Wait for initial connection
        timeout = 15
        start_time = time.time()
        while not self.connected and time.time() - start_time < timeout:
            if not self.running:
                break
            time.sleep(0.1)

        if not self.connected:
            self.running = False
            raise ConnectionError("Failed to connect to HSM WebSocket")

        self.logger.info("HSM WebSocket connection established")

    def _run_websocket(self):
        """Run WebSocket connection with automatic reconnection on failure"""
        while self.running:
            try:
                # Create new WebSocket connection
                self.ws = websocket.WebSocketApp(
                    self.HSM_URL,
                    on_open=self._on_ws_open,
                    on_message=self._on_ws_message,
                    on_error=self._on_ws_error,
                    on_close=self._on_ws_close,
                    on_ping=self._on_ws_ping,
                    on_pong=self._on_ws_pong,
                    # NO Authorization header. The HSM feed authenticates purely
                    # in-band, via the binary request-type-1 frame carrying the
                    # JWT's hsm_key (see _create_auth_message). Fyers' gateway now
                    # *silently drops* any handshake that carries an Authorization
                    # header: the WebSocket upgrade still succeeds, but the auth
                    # frame is never answered and the socket sits mute until our
                    # 15s timeout. Verified against the live endpoint — a bare
                    # JWT, an "<appId>:<token>" pair, and even "Authorization: x"
                    # all produce silence, while no header (or any other header,
                    # e.g. User-Agent) returns the type-1 auth response. The
                    # official fyers-apiv3 SDK's data_ws.py likewise passes no
                    # headers here. The <appId>:<token> Authorization header is
                    # still required by the *order* socket (wss://socket.fyers.in/
                    # trade/v3) and the *TBT* socket — this applies to HSM only.
                    header={"User-Agent": f"{self.source}/1.0"},
                )

                # Run until disconnection. Enable protocol ping/pong keepalive so
                # the socket stays alive through idle/quiet periods and the pong
                # feeds the data-stall watchdog's liveness clock (matches
                # Dhan/Upstox). Without this the HSM feed had no keepalive at all.
                self.ws.run_forever(
                    sslopt=verified_sslopt(), ping_interval=30, ping_timeout=10
                )

            except Exception as e:
                self.logger.error(f"HSM WebSocket run error: {e}")

            # Connection ended - check if we should reconnect
            self.connected = False
            self.authenticated = False

            if self.running and self.reconnect_enabled:
                if not self._handle_reconnect():
                    self.logger.error("Reconnection failed - stopping HSM WebSocket")
                    break
                # Re-read a fresh access token from the database before the loop
                # rebuilds the WebSocketApp with the Authorization header. Without
                # this, a reconnect after the ~3 AM IST daily token rollover would
                # reuse the dead construction-time token and the feed would stay
                # dead until a process restart.
                self._refresh_access_token()
            else:
                break

        self.logger.debug("HSM WebSocket run loop exited")

    def _refresh_access_token(self):
        """Re-read a fresh access token from the database before a reconnect.

        Indian broker tokens roll over daily at ~3 AM IST. On reconnect we must
        re-read the current token from the database (bypassing the auth cache,
        which can hold a stale token after rollover). For Fyers HSM the token is
        used both in the Authorization header (self.access_token) and to derive
        the HSM auth key (self.hsm_key), so both are refreshed. If no fresh token
        is available or the new HSM key cannot be extracted, keep the existing
        values rather than crashing.
        """
        if not self.user_id:
            return
        try:
            fresh_token = get_auth_token(self.user_id, bypass_cache=True)
            if not fresh_token:
                self.logger.warning(
                    "No fresh auth token found on reconnect - keeping existing token"
                )
                return
            new_hsm_key = self._extract_hsm_key(fresh_token)
            if not new_hsm_key:
                self.logger.warning(
                    "Could not extract HSM key from fresh token on reconnect - "
                    "keeping existing token"
                )
                return
            with self.lock:
                self.access_token = fresh_token
                self.hsm_key = new_hsm_key
            self.logger.info("Refreshed Fyers access token from database for reconnect")
        except Exception as e:
            self.logger.error(f"Error refreshing access token on reconnect: {e}")

    def _handle_reconnect(self) -> bool:
        """
        Handle reconnection with exponential backoff

        Returns:
            True if should continue trying, False if max attempts reached
        """
        if self.reconnect_attempts >= self.MAX_RECONNECT_ATTEMPTS:
            self.logger.error(f"Max reconnection attempts ({self.MAX_RECONNECT_ATTEMPTS}) reached")
            self.running = False
            return False

        self.reconnect_attempts += 1
        delay = min(
            self.BASE_RECONNECT_DELAY * (2 ** (self.reconnect_attempts - 1)),
            self.MAX_RECONNECT_DELAY
        )

        self.logger.info(
            f"HSM reconnecting in {delay}s (attempt {self.reconnect_attempts}/{self.MAX_RECONNECT_ATTEMPTS})"
        )
        time.sleep(delay)

        return True

    def _start_health_check(self):
        """Start health check thread to detect silent stalls"""
        # Stop existing health check thread first
        self._stop_health_check()

        # Clear stop event before starting new thread
        self._health_check_stop_event.clear()

        self._health_check_thread = threading.Thread(target=self._health_check_loop, daemon=True)
        self._health_check_thread.start()
        self.logger.debug("HSM health check thread started")

    def _stop_health_check(self):
        """Stop health check thread"""
        # Signal thread to stop immediately
        self._health_check_stop_event.set()

        if self._health_check_thread and self._health_check_thread.is_alive():
            # Wait for thread to notice the stop event
            self._health_check_thread.join(timeout=5)
            if self._health_check_thread.is_alive():
                self.logger.warning("Health check thread did not stop within timeout")
        self._health_check_thread = None

    def _health_check_loop(self):
        """
        Health check loop - detects silent stalls where connection appears alive
        but no data is flowing (common in VPS/cloud environments with NAT timeouts)
        """
        while self.running and self.connected:
            try:
                # Use event.wait() instead of time.sleep() so thread can be interrupted
                if self._health_check_stop_event.wait(timeout=self.HEALTH_CHECK_INTERVAL):
                    # Event was set - stop requested
                    self.logger.debug("Health check thread received stop signal")
                    break

                if not self.running or not self.connected:
                    break

                # Check if we've received data recently
                if self._last_message_time:
                    elapsed = time.time() - self._last_message_time
                    if elapsed > self.DATA_TIMEOUT:
                        self.logger.error(
                            f"HSM data stall detected - no data for {elapsed:.1f}s "
                            f"(timeout: {self.DATA_TIMEOUT}s). Forcing reconnect..."
                        )
                        self._force_reconnect()
                        break
                    else:
                        self.logger.debug(f"HSM health check OK - last data {elapsed:.1f}s ago")

            except Exception as e:
                self.logger.error(f"HSM health check error: {e}")
                break

        self.logger.debug("HSM health check loop exited")

    def _force_reconnect(self):
        """Force a reconnection by closing the current WebSocket"""
        self.logger.info("Forcing HSM WebSocket reconnection...")

        # Close current connection - this will trigger _on_ws_close
        # and the reconnection loop in _run_websocket will handle reconnection
        if self.ws:
            try:
                self.ws.close()
            except Exception as e:
                self.logger.warning(f"Error closing WebSocket during force reconnect: {e}")

    def _resubscribe_all(self):
        """Resubscribe to all symbols after reconnection"""
        if not self._pending_hsm_symbols:
            self.logger.debug("No pending subscriptions to restore")
            return

        try:
            self.logger.info(f"Resubscribing to {len(self._pending_hsm_symbols)} HSM symbols...")

            # Wait for authentication
            timeout = 10
            start_time = time.time()
            while not self.authenticated and time.time() - start_time < timeout:
                time.sleep(0.1)

            if not self.authenticated:
                self.logger.error("Cannot resubscribe - not authenticated")
                return

            with self.lock:
                hsm_symbols = list(self._pending_hsm_symbols)

            # This runs on the reader thread, so frames go back to back and no
            # acknowledgement is awaited.
            frame_sizes = self._send_subscription_frames(
                self.ws, _chunk_topics(hsm_symbols), paced=False
            )
            self._log_subscription("resubscribe",len(hsm_symbols), frame_sizes)

        except Exception as e:
            self.logger.error(f"Error during resubscription: {e}")

    def _pause_between_frames(self) -> None:
        time.sleep(SUBSCRIBE_FRAME_GAP_SEC)

    def _send_subscription_frames(
        self, ws: Any, chunks: list[list[str]], paced: bool
    ) -> list[int]:
        """Send one subscribe frame per chunk and return the sizes sent.

        Stops early when the socket is replaced or loses authentication
        mid-call: the topics are already in _pending_hsm_symbols, so the
        reconnect replay sends the rest.
        """
        frame_sizes: list[int] = []
        for index, chunk in enumerate(chunks):
            if index and paced:
                self._pause_between_frames()
                if self.ws is not ws or not self.authenticated:
                    self.logger.info(
                        f"HSM subscribe stopped after {index} of {len(chunks)} frames: "
                        "connection changed, reconnect replay will resend"
                    )
                    break
            sub_msg = self._create_subscription_message(chunk, channel=11)
            ws.send(sub_msg, opcode=websocket.ABNF.OPCODE_BINARY)
            frame_sizes.append(len(sub_msg))
        return frame_sizes

    def _log_subscription(self, action: str, topic_count: int, frame_sizes: list[int]) -> None:
        self.logger.info(
            f"HSM {action}: {topic_count} topics in {len(frame_sizes)} frames, "
            f"largest frame {max(frame_sizes, default=0)} bytes"
        )

    def disconnect(self):
        """Disconnect from HSM WebSocket and cleanup all resources"""
        try:
            self.logger.info("Starting HSM WebSocket disconnect and cleanup...")

            # Set flags to stop operations and prevent reconnection
            self.running = False
            self.connected = False
            self.authenticated = False
            self.reconnect_enabled = False

            # Stop health check thread
            self._stop_health_check()

            # Clear all data structures
            with self.lock:
                self.subscriptions.clear()
                self.symbol_mappings.clear()
                self.scrips_data.clear()
                self.index_data.clear()
                self.depth_data.clear()
                self._pending_hsm_symbols = []
                self.logger.debug("Cleared all data structures and subscriptions")

            # Close WebSocket connection
            if self.ws:
                try:
                    self.ws.close()
                except Exception as e:
                    self.logger.error(f"Error closing WebSocket: {e}")
                finally:
                    self.ws = None

            # Wait for WebSocket thread to finish
            if self.ws_thread and self.ws_thread.is_alive():
                try:
                    self.ws_thread.join(timeout=5)
                    if self.ws_thread.is_alive():
                        self.logger.warning("WebSocket thread did not terminate within 5 seconds")
                    else:
                        self.logger.debug("WebSocket thread terminated successfully")
                except Exception as e:
                    self.logger.error(f"Error waiting for WebSocket thread: {e}")
                finally:
                    self.ws_thread = None

            # Reset connection parameters
            self.hsm_key = None
            self.reconnect_attempts = 0
            self._last_message_time = None

            self.logger.info("HSM WebSocket disconnect and cleanup completed")

        except Exception as e:
            self.logger.error(f"Error during HSM WebSocket disconnect: {e}")
        finally:
            # Ensure flags are reset even if cleanup fails
            self.running = False
            self.connected = False
            self.authenticated = False

    def subscribe_symbols(self, hsm_symbols: list[str], symbol_mappings: dict[str, str] = None):
        """
        Subscribe to symbols using HSM format

        Args:
            hsm_symbols: List of HSM tokens (e.g., ["sf|bse_cm|500325"])
            symbol_mappings: Dict mapping HSM tokens to original symbols
        """
        if not self.authenticated:
            raise ConnectionError("Not authenticated to HSM WebSocket")

        if symbol_mappings:
            self.symbol_mappings.update(symbol_mappings)
            self.logger.debug(
                f"Updated symbol mappings. Total mappings: {len(self.symbol_mappings)}"
            )

        # Store for resubscription after reconnect (merge with existing, avoid duplicates)
        with self.lock:
            existing_symbols = set(self._pending_hsm_symbols)
            for symbol in hsm_symbols:
                if symbol not in existing_symbols:
                    self._pending_hsm_symbols.append(symbol)
                    existing_symbols.add(symbol)

        # Called from the adapter's batch-flush thread, never the reader
        # thread, so pacing the frames here does not delay incoming ticks.
        frame_sizes = self._send_subscription_frames(
            self.ws, _chunk_topics(hsm_symbols), paced=True
        )
        self._log_subscription("subscribe", len(hsm_symbols), frame_sizes)
        self.logger.debug(f"Total active subscriptions in HSM: {len(self._pending_hsm_symbols)}")

    def is_connected(self) -> bool:
        """Check if connected and authenticated"""
        return self.connected and self.authenticated

    def __del__(self):
        """
        Destructor to ensure proper cleanup when HSM WebSocket is destroyed
        """
        try:
            if hasattr(self, "logger"):
                self.logger.debug("FyersHSMWebSocket destructor called")
            self.disconnect()
        except Exception as e:
            # Fallback logging if self.logger is not available
            logger = get_logger("fyers_hsm_websocket")
            logger.error(f"Error in HSM WebSocket destructor: {e}")

    def force_cleanup(self):
        """
        Force cleanup all resources (for emergency cleanup)
        """
        try:
            # Force stop all operations
            self.running = False
            self.connected = False
            self.authenticated = False
            self.reconnect_enabled = False

            # Force clear data structures
            if hasattr(self, "subscriptions"):
                self.subscriptions.clear()
            if hasattr(self, "symbol_mappings"):
                self.symbol_mappings.clear()
            if hasattr(self, "scrips_data"):
                self.scrips_data.clear()
            if hasattr(self, "index_data"):
                self.index_data.clear()
            if hasattr(self, "depth_data"):
                self.depth_data.clear()
            if hasattr(self, "_pending_hsm_symbols"):
                self._pending_hsm_symbols = []

            # Force close WebSocket
            if hasattr(self, "ws") and self.ws:
                try:
                    self.ws.close()
                except Exception:
                    pass
                self.ws = None

            # Signal health check thread to stop
            if hasattr(self, "_health_check_stop_event"):
                self._health_check_stop_event.set()

            # Reset threads
            if hasattr(self, "ws_thread"):
                self.ws_thread = None
            if hasattr(self, "_health_check_thread"):
                self._health_check_thread = None

            # Reset state
            if hasattr(self, "_last_message_time"):
                self._last_message_time = None
            if hasattr(self, "reconnect_attempts"):
                self.reconnect_attempts = 0

        except Exception:
            pass  # Suppress all errors in force cleanup
