"""
Dhan WebSocket Client Implementation
Handles both 5-level and 20-level market depth connections
"""

import json
import struct
import threading
import time
from collections.abc import Callable
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode

import websocket

from database.auth_db import get_auth_token
from utils.logging import get_logger


class DhanWebSocket:
    """
    Dhan WebSocket client for real-time market data
    Supports both 5-level depth (regular feed) and 20-level depth connections
    """

    # Feed response codes
    FEED_RESPONSE_CODES = {
        2: "TICKER",
        4: "QUOTE",
        5: "OI",
        6: "PREV_CLOSE",
        8: "FULL",
        41: "DEPTH_20_BID",
        51: "DEPTH_20_ASK",
        50: "DISCONNECT",
    }

    # Request codes.
    #
    # Dhan does support explicit unsubscribe, contrary to a long-standing
    # comment in this file. Verified on the live feed: subscribing to
    # MCX_COMM/581725 with code 15 delivered ticks, and code 16 stopped them
    # dead (issue #1924).
    #
    # UNSUBSCRIBE_20_DEPTH is the one code not confirmed here. Dhan's live
    # annexure documents 24, but the vendored copy in broker-api-docs says 25,
    # and it could not be settled on the wire because 20-depth returns no
    # packets outside NSE market hours. 24 follows the live documentation;
    # re-check against a live depth feed before relying on it.
    REQUEST_CODES = {
        "SUBSCRIBE_TICKER": 15,
        "UNSUBSCRIBE_TICKER": 16,
        "SUBSCRIBE_QUOTE": 17,
        "UNSUBSCRIBE_QUOTE": 18,
        "SUBSCRIBE_FULL": 21,
        "UNSUBSCRIBE_FULL": 22,
        "SUBSCRIBE_20_DEPTH": 23,
        "UNSUBSCRIBE_20_DEPTH": 24,
        "DISCONNECT": 12,
    }

    # Health check (issue #1372 — silent-stall watchdog).
    # Detects TCP-alive but data-flow-dead conditions that ping/pong alone
    # cannot catch (VPS / NAT environments commonly keep the TCP connection
    # alive while the broker stops sending application-level frames).
    HEALTH_CHECK_INTERVAL = 30
    DATA_TIMEOUT = 90

    def __init__(
        self,
        client_id: str,
        access_token: str,
        is_20_depth: bool = False,
        user_id: str | None = None,
    ):
        """
        Initialize Dhan WebSocket client

        Args:
            client_id: Dhan client ID
            access_token: Access token for authentication
            is_20_depth: If True, connects to 20-level depth endpoint
            user_id: OpenAlgo user id, used to re-read a fresh access token from
                the database on reconnect (tokens roll over daily at ~3 AM IST)
        """
        self.client_id = client_id
        self.access_token = access_token
        self.is_20_depth = is_20_depth
        self.user_id = user_id

        # WebSocket connection
        self.ws = None
        self.ws_thread = None
        self.running = False
        self.connected = False
        self._was_connected = False  # tracks if connection was ever established

        # Callbacks
        self.on_open = None
        self.on_message = None
        self.on_data = None
        self.on_error = None
        self.on_close = None

        # Subscription tracking
        self.subscriptions = {}
        self.lock = threading.Lock()

        # Fatal error tracking (non-recoverable errors like expired subscription)
        self._fatal_error = False
        self._fatal_error_message = None

        # Health monitoring (issue #1372). last_message_time is stamped on
        # every inbound frame; the watchdog thread closes the socket if no
        # frames arrive within DATA_TIMEOUT — _run_websocket then handles
        # the close as a normal disconnect and reconnects with backoff.
        self.last_message_time: float | None = None
        self._health_check_thread: threading.Thread | None = None

        # Logging
        self.logger = get_logger(f"dhan_websocket_{'20depth' if is_20_depth else '5depth'}")

        # Build WebSocket URL
        self._build_url()

    def _build_url(self):
        """Build the WebSocket URL based on depth level"""
        if self.is_20_depth:
            base_url = "wss://depth-api-feed.dhan.co/twentydepth"
            params = {"token": self.access_token, "clientId": self.client_id, "authType": "2"}
        else:
            base_url = "wss://api-feed.dhan.co"
            params = {
                "version": "2",
                "token": self.access_token,
                "clientId": self.client_id,
                "authType": "2",
            }

        self.ws_url = f"{base_url}?{urlencode(params)}"
        self.logger.debug(
            f"Dhan WebSocket URL constructed: {self.ws_url[:100]}..."
        )  # Log first 100 chars for security

    def _refresh_access_token(self):
        """Re-read a fresh access token from the database and rebuild ws_url.

        Indian broker tokens roll over daily at ~3 AM IST. On reconnect we must
        re-read the current token from the database (bypassing the auth cache,
        which can hold a stale token after rollover) and rebuild the URL that
        embeds the token. If no fresh token is available, keep the existing one
        rather than crashing.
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
            with self.lock:
                self.access_token = fresh_token
                self._build_url()
            self.logger.info("Refreshed Dhan access token from database for reconnect")
        except Exception as e:
            self.logger.error(f"Error refreshing access token on reconnect: {e}")

    def connect(self):
        """Establish WebSocket connection"""
        if self.running:
            self.logger.warning("Already connected or connecting")
            return

        self.running = True
        self.ws_thread = threading.Thread(target=self._run_websocket, daemon=True)
        self.ws_thread.start()

    def _run_websocket(self):
        """Run the WebSocket connection in a separate thread with exponential backoff"""
        reconnect_attempt = 0
        max_reconnect_attempts = 10
        base_delay = 5
        max_delay = 60

        while self.running:
            try:
                self.ws = websocket.WebSocketApp(
                    self.ws_url,
                    on_open=self._on_open,
                    on_message=self._on_message,
                    on_error=self._on_error,
                    on_close=self._on_close,
                    # Stamp the liveness clock on protocol ping/pong too, not just
                    # on broker code-0 heartbeats — so the data-stall watchdog can
                    # never false-fire while the socket is provably alive.
                    on_ping=lambda ws, msg: setattr(self, "last_message_time", time.time()),
                    on_pong=lambda ws, msg: setattr(self, "last_message_time", time.time()),
                )

                # Run the WebSocket with ping interval
                self.ws.run_forever(ping_interval=30, ping_timeout=10)

            except Exception as e:
                self.logger.error(f"WebSocket connection error: {e}", exc_info=True)
                self.connected = False

            # Check for fatal error - stop immediately without reconnecting
            if self._fatal_error:
                self.logger.error(
                    f"Stopping WebSocket due to fatal error: {self._fatal_error_message}"
                )
                self.running = False
                break

            if self.running:
                # Reset counter if the connection was successfully established
                # before it dropped. self.connected can't be used here because
                # _on_close already set it to False before run_forever returned.
                if self._was_connected:
                    reconnect_attempt = 0
                    self._was_connected = False

                reconnect_attempt += 1
                if reconnect_attempt >= max_reconnect_attempts:
                    self.logger.error(
                        f"Maximum reconnection attempts ({max_reconnect_attempts}) reached. Stopping."
                    )
                    self.running = False
                    break

                # Calculate delay with exponential backoff
                delay = min(base_delay * (2 ** (reconnect_attempt - 1)), max_delay)
                self.logger.info(
                    f"Reconnecting in {delay} seconds... (attempt {reconnect_attempt}/{max_reconnect_attempts})"
                )
                time.sleep(delay)

                # Re-read a fresh access token from the database before the loop
                # rebuilds the WebSocketApp with self.ws_url. Without this, a
                # reconnect after the ~3 AM IST daily token rollover would reuse
                # the dead construction-time token and the feed would stay dead
                # until a process restart.
                self._refresh_access_token()

    def disconnect(self):
        """Disconnect from WebSocket with proper resource cleanup"""
        # Store connected state before clearing
        was_connected = self.connected

        self.running = False
        self.connected = False

        # Send disconnect message if was connected
        if self.ws and was_connected:
            try:
                disconnect_msg = json.dumps({"RequestCode": self.REQUEST_CODES["DISCONNECT"]})
                if hasattr(self.ws, "send") and callable(self.ws.send):
                    self.ws.send(disconnect_msg)
            except Exception as e:
                self.logger.debug(f"Error sending disconnect message: {e}")

        # Close WebSocket with try/finally to ensure reference is cleared
        if self.ws:
            try:
                self.ws.close()
            except Exception as e:
                self.logger.debug(f"Error closing WebSocket: {e}")
            finally:
                self.ws = None  # Always clear WebSocket reference

        # Wait for WebSocket thread to finish.
        # Under eventlet, thread.join(timeout) raises eventlet.timeout.Timeout
        # instead of returning silently, so we must catch it.
        if self.ws_thread and self.ws_thread.is_alive():
            try:
                self.ws_thread.join(timeout=2)
            except Exception:
                # Catches eventlet.timeout.Timeout (and any other join errors)
                pass
            if self.ws_thread and self.ws_thread.is_alive():
                self.logger.debug("WebSocket thread timeout - will be orphaned (daemon)")
            else:
                self.logger.debug("WebSocket thread stopped")
        self.ws_thread = None  # Clear thread reference

        # Clear subscription tracking
        with self.lock:
            self.subscriptions.clear()

    def subscribe(self, instruments: list[dict[str, str]], mode: str = "FULL"):
        """
        Subscribe to market data for instruments

        Args:
            instruments: List of dicts with 'ExchangeSegment' and 'SecurityId'
            mode: Subscription mode - 'TICKER', 'QUOTE', 'FULL', '20_DEPTH'
        """
        if not self.connected:
            self.logger.error("Not connected to WebSocket")
            return False

        # Validate mode
        if self.is_20_depth and mode != "20_DEPTH":
            self.logger.error("20-depth connection only supports 20_DEPTH mode")
            return False

        if not self.is_20_depth and mode == "20_DEPTH":
            self.logger.error("Regular connection doesn't support 20_DEPTH mode")
            return False

        # Get request code
        request_code_key = f"SUBSCRIBE_{mode}"
        if request_code_key not in self.REQUEST_CODES:
            self.logger.error(f"Invalid subscription mode: {mode}")
            return False

        request_code = self.REQUEST_CODES[request_code_key]

        # Prepare subscription message
        # Split instruments into batches (max 100 for regular, all for 20-depth)
        max_batch_size = 100 if not self.is_20_depth else 50

        for i in range(0, len(instruments), max_batch_size):
            batch = instruments[i : i + max_batch_size]

            subscribe_msg = {
                "RequestCode": request_code,
                "InstrumentCount": len(batch),
                "InstrumentList": batch,
            }

            try:
                if self.ws and hasattr(self.ws, "send") and callable(self.ws.send):
                    # Preserve original json.dumps(subscribe_msg) while capturing it for logging/file
                    payload_json = json.dumps(subscribe_msg)
                    
                    print(f">>> [DHAN WS WIRE PAYLOAD] {payload_json}")
                    self.logger.info(f">>> [DHAN WS WIRE PAYLOAD] {payload_json}")
                    
                    try:
                        with open("subscription_requests.jsonl", "a", encoding="utf-8") as f:
                            f.write(payload_json + "\n")
                    except Exception as file_err:
                        self.logger.error(f"Failed to write subscription to file: {file_err}")
                        
                    self.ws.send(json.dumps(subscribe_msg))

                    # Track subscriptions
                    with self.lock:
                        for inst in batch:
                            key = f"{inst['ExchangeSegment']}_{inst['SecurityId']}"
                            self.subscriptions[key] = {"mode": mode, "instrument": inst}

                    self.logger.debug(f"Subscribed to {len(batch)} instruments in {mode} mode")
                else:
                    self.logger.error("WebSocket not properly initialized for sending")
                    return False

            except Exception as e:
                self.logger.error(f"Error subscribing to instruments: {e}", exc_info=True)
                return False

        return True

    def unsubscribe(self, instruments: list[dict[str, str]]):
        """Unsubscribe from market data for instruments.

        Sends the unsubscribe request Dhan actually supports, rather than only
        forgetting the instrument locally. Without this a long-lived process
        that rotates symbols accumulates subscriptions broker-side toward the
        5,000-per-connection limit, invisibly - Dhan does not acknowledge
        subscribes, so nothing on the wire reveals the leak, and only a
        reconnect clears it (issue #1924).

        The unsubscribe code depends on the mode the instrument was subscribed
        in, so each one is grouped by its tracked mode. Local tracking is
        cleared only after the request is sent, so a send failure leaves the
        instrument tracked and it stays consistent with the broker.
        """
        if not instruments:
            return True

        # Not connected means there is no broker-side subscription left to
        # cancel - the connection dropping already cleared it. Just drop local
        # tracking, which also stops _resubscribe_all() restoring it later.
        if not self.connected:
            with self.lock:
                for inst in instruments:
                    self.subscriptions.pop(
                        f"{inst['ExchangeSegment']}_{inst['SecurityId']}", None
                    )
            self.logger.debug(
                f"Not connected; dropped {len(instruments)} instruments from tracking"
            )
            return True

        # Group by the mode each instrument was actually subscribed in, and
        # send the tracked instrument dict rather than the caller's, so the
        # payload matches what was subscribed.
        by_mode: dict[str, list[tuple[str, dict[str, str]]]] = {}
        with self.lock:
            for inst in instruments:
                key = f"{inst['ExchangeSegment']}_{inst['SecurityId']}"
                tracked = self.subscriptions.get(key)
                if tracked is None:
                    continue
                by_mode.setdefault(tracked["mode"], []).append((key, tracked["instrument"]))

        if not by_mode:
            self.logger.debug("No tracked subscriptions matched the unsubscribe request")
            return True

        # Same batch limits as subscribe().
        max_batch_size = 50 if self.is_20_depth else 100
        all_ok = True

        for mode, entries in by_mode.items():
            request_code = self.REQUEST_CODES.get(f"UNSUBSCRIBE_{mode}")
            if request_code is None:
                self.logger.error(f"No unsubscribe code for mode {mode}; leaving it subscribed")
                all_ok = False
                continue

            for i in range(0, len(entries), max_batch_size):
                batch = entries[i : i + max_batch_size]
                unsubscribe_msg = {
                    "RequestCode": request_code,
                    "InstrumentCount": len(batch),
                    "InstrumentList": [inst for _, inst in batch],
                }

                try:
                    if not (self.ws and hasattr(self.ws, "send") and callable(self.ws.send)):
                        self.logger.error("WebSocket not properly initialized for sending")
                        return False

                    self.ws.send(json.dumps(unsubscribe_msg))

                    # Only now is it safe to forget them.
                    with self.lock:
                        for key, _ in batch:
                            self.subscriptions.pop(key, None)

                    self.logger.debug(
                        f"Unsubscribed from {len(batch)} instruments in {mode} mode "
                        f"(RequestCode {request_code})"
                    )
                except Exception as e:
                    self.logger.error(
                        f"Error unsubscribing from instruments: {e}", exc_info=True
                    )
                    all_ok = False

        return all_ok

    def _on_open(self, ws):
        """Handle WebSocket connection open"""
        self.connected = True
        self._was_connected = True
        # Seed the watchdog so it doesn't false-trigger on a slow startup
        # before the first tick lands.
        self.last_message_time = time.time()
        self.logger.debug("WebSocket connection established")

        # Start (or restart) the data-stall watchdog
        self._start_health_check()

        # Replay tracked subscriptions so a reconnect transparently restores
        # the prior feed (issue #1372 — was caller responsibility).
        self._resubscribe_all()

        if self.on_open:
            self.on_open(self)

    def _resubscribe_all(self):
        """Re-subscribe to all tracked instruments after a reconnect.

        Snapshot under the lock, group by mode, batch per Dhan limits
        (100 regular / 50 20-depth), and send the raw subscribe message
        without re-mutating self.subscriptions (which is already populated).
        Failure of any single batch is logged but does not abort the
        rest — partial recovery is better than no recovery.
        """
        with self.lock:
            if not self.subscriptions:
                return
            snapshot = list(self.subscriptions.values())

        # Group instruments by subscription mode
        by_mode: dict[str, list[dict]] = {}
        for entry in snapshot:
            mode = entry.get("mode")
            instrument = entry.get("instrument")
            if not mode or not instrument:
                continue
            by_mode.setdefault(mode, []).append(instrument)

        max_batch_size = 50 if self.is_20_depth else 100

        for mode, instruments in by_mode.items():
            request_code = self.REQUEST_CODES.get(f"SUBSCRIBE_{mode}")
            if request_code is None:
                self.logger.warning(
                    f"Skipping resubscribe for unknown mode {mode}"
                )
                continue

            for i in range(0, len(instruments), max_batch_size):
                batch = instruments[i : i + max_batch_size]
                msg = {
                    "RequestCode": request_code,
                    "InstrumentCount": len(batch),
                    "InstrumentList": batch,
                }
                try:
                    if self.ws and hasattr(self.ws, "send") and callable(self.ws.send):
                        self.ws.send(json.dumps(msg))
                        self.logger.info(
                            f"Resubscribed batch of {len(batch)} instruments in {mode} mode"
                        )
                except Exception as e:
                    self.logger.error(
                        f"Error resubscribing batch in {mode}: {e}", exc_info=True
                    )

    def _start_health_check(self):
        """Start the data-stall watchdog thread (issue #1372).

        Idempotent — a re-entry from a fresh _on_open while the previous
        thread is still alive is a no-op; the previous loop will exit on
        its next iteration when self.connected goes False.
        """
        if self._health_check_thread and self._health_check_thread.is_alive():
            return
        self._health_check_thread = threading.Thread(
            target=self._health_check_loop, daemon=True
        )
        self._health_check_thread.start()

    def _health_check_loop(self):
        """Detect silent data stalls — close the socket if no frames arrive
        within DATA_TIMEOUT. _run_websocket handles the close as a normal
        disconnect and reconnects with the existing exponential backoff.
        """
        while self.running and self.connected:
            time.sleep(self.HEALTH_CHECK_INTERVAL)
            if not self.running or not self.connected:
                break
            if self.last_message_time is None:
                continue
            elapsed = time.time() - self.last_message_time
            if elapsed > self.DATA_TIMEOUT:
                self.logger.error(
                    f"Data stall detected - no data for {elapsed:.1f}s "
                    f"(threshold {self.DATA_TIMEOUT}s). Forcing reconnect..."
                )
                if self.ws:
                    try:
                        self.ws.close()
                    except Exception as e:
                        self.logger.warning(
                            f"Error closing WebSocket during stall reconnect: {e}"
                        )
                break

    def _on_error(self, ws, error):
        """Handle WebSocket errors with detection of fatal/non-recoverable errors"""
        error_str = str(error)
        self.logger.error(f"WebSocket error: {error}")

        # Detect fatal errors that should stop reconnection
        if self._is_fatal_error(error_str):
            self._fatal_error = True
            self._fatal_error_message = self._get_fatal_error_message(error_str)
            self.logger.error(
                f"Fatal WebSocket error detected - stopping reconnection. "
                f"Reason: {self._fatal_error_message}"
            )
            self.running = False  # Stop the reconnection loop

        if self.on_error:
            self.on_error(self, error)

    def _is_fatal_error(self, error_str: str) -> bool:
        """Check if a WebSocket error is fatal (non-recoverable)"""
        error_lower = error_str.lower()
        fatal_indicators = [
            "429",                          # HTTP 429 Too Many Requests
            "too many requests",            # Rate limited / subscription expired
            "client id is blocked",         # IP/client blocked by Dhan
            "subscription",                 # Subscription related errors
            "plan",                         # Plan/subscription expired
        ]
        return any(indicator in error_lower for indicator in fatal_indicators)

    def _get_fatal_error_message(self, error_str: str) -> str:
        """Get a user-friendly message for fatal WebSocket errors"""
        error_lower = error_str.lower()

        if "429" in error_lower or "too many requests" in error_lower or "client id is blocked" in error_lower:
            return (
                "Dhan WebSocket connection blocked (HTTP 429 - Too Many Requests). "
                "This usually means your Dhan data subscription has expired or is inactive. "
                "Please check your Dhan data subscription status at https://dhan.co and ensure "
                "you have an active market data subscription plan."
            )

        return f"Dhan WebSocket fatal error: {error_str}"

    def _on_close(self, ws, close_status_code, close_msg):
        """Handle WebSocket connection close"""
        self.connected = False

        # Only log warning for unexpected disconnects (not during intentional shutdown)
        if self.running and (close_status_code is None or close_status_code == 1000):
            self.logger.warning(
                f"WebSocket closed unexpectedly: status={close_status_code}, "
                f"message='{close_msg}'. This may indicate: 1) Multiple concurrent connections "
                f"with same credentials, 2) Invalid/expired token, or 3) Server-side rate limiting."
            )
        elif not self.running:
            self.logger.debug(f"WebSocket closed during shutdown: status={close_status_code}")
        else:
            self.logger.debug(f"WebSocket connection closed: {close_status_code} - {close_msg}")

        if self.on_close:
            self.on_close(self)

    def _on_message(self, ws, message):
        """Handle incoming WebSocket messages"""
        try:
            # Stamp every inbound frame for the data-stall watchdog. Even
            # broker heartbeats (response code 0) keep the timestamp fresh,
            # which is what we want — a healthy broker session is one that
            # sends *something* within DATA_TIMEOUT.
            self.last_message_time = time.time()

            # All Dhan responses are binary
            if isinstance(message, (bytes, bytearray)):
                self.logger.debug(f"Received binary message of length: {len(message)} bytes")
                self._parse_binary_message(message)
            else:
                self.logger.warning(f"Received non-binary message: {type(message)}: {message}")

        except Exception as e:
            self.logger.error(f"Error processing message: {e}", exc_info=True)

    def _parse_binary_message(self, data: bytes):
        """Parse binary message from Dhan"""
        if self.is_20_depth:
            self._parse_20_depth_message(data)
        else:
            self._parse_regular_message(data)

    def _parse_regular_message(self, data: bytes):
        """Parse regular (5-depth) binary message"""
        offset = 0

        while offset < len(data):
            if offset + 8 > len(data):
                break

            # Parse header (8 bytes)
            feed_response_code = struct.unpack("<B", data[offset : offset + 1])[0]
            message_length = struct.unpack("<H", data[offset + 1 : offset + 3])[0]
            exchange_segment = struct.unpack("<B", data[offset + 3 : offset + 4])[0]
            security_id = struct.unpack("<I", data[offset + 4 : offset + 8])[0]

            self.logger.debug(
                f"Parsed header - Code: {feed_response_code}, Length: {message_length}, Exchange: {exchange_segment}, Security: {security_id}"
            )

            # Parse payload based on response code
            if message_length < 8:
                # Shorter than the header itself is padding, not a packet;
                # it can never advance the offset, so stop parsing.
                break
            payload_start = offset + 8
            payload_end = offset + message_length

            if payload_end > len(data):
                self.logger.warning("Incomplete message received")
                break

            payload = data[payload_start:payload_end]

            # Parse based on feed response code
            parsed_data = None

            if feed_response_code == 2:  # Ticker
                self.logger.debug("Parsing TICKER packet")
                parsed_data = self._parse_ticker_packet(payload, exchange_segment, security_id)
            elif feed_response_code == 4:  # Quote
                self.logger.debug("Parsing QUOTE packet")
                parsed_data = self._parse_quote_packet(payload, exchange_segment, security_id)
            elif feed_response_code == 5:  # OI
                self.logger.debug("Parsing OI packet")
                parsed_data = self._parse_oi_packet(payload, exchange_segment, security_id)
            elif feed_response_code == 6:  # Prev Close
                self.logger.debug("Parsing PREV_CLOSE packet")
                parsed_data = self._parse_prev_close_packet(payload, exchange_segment, security_id)
            elif feed_response_code == 8:  # Full
                self.logger.debug("Parsing FULL packet")
                parsed_data = self._parse_full_packet(payload, exchange_segment, security_id)
            elif feed_response_code == 50:  # Disconnect
                self.logger.debug("Parsing DISCONNECT packet")
                self._handle_disconnect_packet(payload)
            elif feed_response_code == 0:
                # Response code 0 is a heartbeat/acknowledgment from Dhan - silently ignore
                pass
            else:
                self.logger.debug(f"Unknown feed response code: {feed_response_code}")

            if parsed_data and self.on_data:
                self.logger.debug(f"Sending parsed data to callback: {parsed_data.get('type')}")
                self.on_data(self, parsed_data)
            elif parsed_data:
                self.logger.warning("Parsed data available but no callback set")

            # Move to next message
            offset = payload_end

    def _parse_20_depth_message(self, data: bytes):
        """Parse 20-level depth binary message"""
        offset = 0

        # self.logger.info(f"Parsing 20-depth message with {len(data)} bytes")

        while offset < len(data):
            if offset + 12 > len(data):
                break

            # Parse header (12 bytes for 20-depth)
            message_length = struct.unpack("<H", data[offset : offset + 2])[0]
            feed_response_code = struct.unpack("<B", data[offset + 2 : offset + 3])[0]
            exchange_segment = struct.unpack("<B", data[offset + 3 : offset + 4])[0]
            security_id = struct.unpack("<I", data[offset + 4 : offset + 8])[0]
            # Skip message sequence (4 bytes)

            # Parse payload
            if message_length < 12:
                # Shorter than the header itself is padding, not a packet;
                # it can never advance the offset, so stop parsing.
                break
            payload_start = offset + 12
            payload_end = offset + message_length

            if payload_end > len(data):
                self.logger.warning("Incomplete 20-depth message received")
                break

            payload = data[payload_start:payload_end]

            # Parse based on feed response code
            if feed_response_code in [41, 51]:  # 20-depth bid/ask
                side = "BID" if feed_response_code == 41 else "ASK"
                # self.logger.info(f"Parsing 20-depth {side} packet for security {security_id}")

                parsed_data = self._parse_20_depth_packet(
                    payload, exchange_segment, security_id, is_bid=(feed_response_code == 41)
                )

                if parsed_data and self.on_data:
                    # self.logger.info(f"Sending 20-depth {side} data to callback")
                    self.on_data(self, parsed_data)
                else:
                    self.logger.warning(f"Failed to parse 20-depth {side} data")
            elif feed_response_code == 0:
                # Response code 0 is a heartbeat/acknowledgment from Dhan - silently ignore
                pass
            else:
                self.logger.debug(f"Unknown 20-depth response code: {feed_response_code}")

            # Move to next message
            offset = payload_end

    def _parse_ticker_packet(
        self, payload: bytes, exchange_segment: int, security_id: int
    ) -> dict[str, Any]:
        """Parse ticker packet (LTP and LTT)"""
        if len(payload) < 8:
            return None

        ltp = struct.unpack("<f", payload[0:4])[0]
        ltt = struct.unpack("<I", payload[4:8])[0]

        return {
            "type": "ticker",
            "exchange_segment": exchange_segment,
            "security_id": str(security_id),
            "ltp": ltp,
            "ltt": ltt,
        }

    def _parse_quote_packet(
        self, payload: bytes, exchange_segment: int, security_id: int
    ) -> dict[str, Any]:
        """Parse quote packet"""
        if len(payload) < 42:
            return None

        return {
            "type": "quote",
            "exchange_segment": exchange_segment,
            "security_id": str(security_id),
            "ltp": struct.unpack("<f", payload[0:4])[0],
            "ltq": struct.unpack("<H", payload[4:6])[0],
            "ltt": struct.unpack("<I", payload[6:10])[0],
            "atp": struct.unpack("<f", payload[10:14])[0],
            "volume": struct.unpack("<I", payload[14:18])[0],
            "total_sell_quantity": struct.unpack("<I", payload[18:22])[0],
            "total_buy_quantity": struct.unpack("<I", payload[22:26])[0],
            "open": struct.unpack("<f", payload[26:30])[0],
            "close": struct.unpack("<f", payload[30:34])[0],
            "high": struct.unpack("<f", payload[34:38])[0],
            "low": struct.unpack("<f", payload[38:42])[0],
        }

    def _parse_oi_packet(
        self, payload: bytes, exchange_segment: int, security_id: int
    ) -> dict[str, Any]:
        """Parse OI packet"""
        if len(payload) < 4:
            return None

        return {
            "type": "oi",
            "exchange_segment": exchange_segment,
            "security_id": str(security_id),
            "oi": struct.unpack("<I", payload[0:4])[0],
        }

    def _parse_prev_close_packet(
        self, payload: bytes, exchange_segment: int, security_id: int
    ) -> dict[str, Any]:
        """Parse previous close packet"""
        if len(payload) < 8:
            return None

        return {
            "type": "prev_close",
            "exchange_segment": exchange_segment,
            "security_id": str(security_id),
            "prev_close": struct.unpack("<f", payload[0:4])[0],
            "prev_oi": struct.unpack("<I", payload[4:8])[0],
        }

    def _parse_full_packet(
        self, payload: bytes, exchange_segment: int, security_id: int
    ) -> dict[str, Any]:
        """Parse full packet (includes 5-level depth)"""
        # Payload should be 154 bytes (162 total - 8 byte header)
        if len(payload) < 154:
            self.logger.warning(
                f"FULL packet payload too short: {len(payload)} bytes, expected 154"
            )
            return None

        self.logger.debug(f"Parsing FULL packet with payload length: {len(payload)}")

        result = {
            "type": "full",
            "exchange_segment": exchange_segment,
            "security_id": str(security_id),
            "ltp": struct.unpack("<f", payload[0:4])[0],
            "ltq": struct.unpack("<H", payload[4:6])[0],
            "ltt": struct.unpack("<I", payload[6:10])[0],
            "atp": struct.unpack("<f", payload[10:14])[0],
            "volume": struct.unpack("<I", payload[14:18])[0],
            "total_sell_quantity": struct.unpack("<I", payload[18:22])[0],
            "total_buy_quantity": struct.unpack("<I", payload[22:26])[0],
            "oi": struct.unpack("<I", payload[26:30])[0],
            "oi_high": struct.unpack("<I", payload[30:34])[0],
            "oi_low": struct.unpack("<I", payload[34:38])[0],
            "open": struct.unpack("<f", payload[38:42])[0],
            "close": struct.unpack("<f", payload[42:46])[0],
            "high": struct.unpack("<f", payload[46:50])[0],
            "low": struct.unpack("<f", payload[50:54])[0],
            "depth": {"buy": [], "sell": []},
        }

        # Parse 5-level depth (100 bytes starting at offset 54)
        depth_offset = 54
        for i in range(5):
            packet_offset = depth_offset + (i * 20)

            bid_qty = struct.unpack("<I", payload[packet_offset : packet_offset + 4])[0]
            ask_qty = struct.unpack("<I", payload[packet_offset + 4 : packet_offset + 8])[0]
            bid_orders = struct.unpack("<H", payload[packet_offset + 8 : packet_offset + 10])[0]
            ask_orders = struct.unpack("<H", payload[packet_offset + 10 : packet_offset + 12])[0]
            bid_price = struct.unpack("<f", payload[packet_offset + 12 : packet_offset + 16])[0]
            ask_price = struct.unpack("<f", payload[packet_offset + 16 : packet_offset + 20])[0]

            result["depth"]["buy"].append(
                {"price": bid_price, "quantity": bid_qty, "orders": bid_orders}
            )

            result["depth"]["sell"].append(
                {"price": ask_price, "quantity": ask_qty, "orders": ask_orders}
            )

        self.logger.debug(
            f"FULL packet parsed successfully: LTP={result.get('ltp')}, Volume={result.get('volume')}"
        )
        return result

    def _parse_20_depth_packet(
        self, payload: bytes, exchange_segment: int, security_id: int, is_bid: bool
    ) -> dict[str, Any]:
        """Parse 20-level depth packet"""
        if len(payload) < 320:  # 20 levels * 16 bytes
            return None

        levels = []
        for i in range(20):
            offset = i * 16
            price = struct.unpack("<d", payload[offset : offset + 8])[0]
            quantity = struct.unpack("<I", payload[offset + 8 : offset + 12])[0]
            orders = struct.unpack("<I", payload[offset + 12 : offset + 16])[0]

            levels.append({"price": price, "quantity": quantity, "orders": orders})

        return {
            "type": "depth_20",
            "exchange_segment": exchange_segment,
            "security_id": str(security_id),
            "side": "buy" if is_bid else "sell",
            "levels": levels,
        }

    def _handle_disconnect_packet(self, payload: bytes):
        """Handle disconnect packet"""
        if len(payload) >= 2:
            disconnect_code = struct.unpack("<H", payload[0:2])[0]
            self.logger.warning(f"Received disconnect packet with code: {disconnect_code}")

            # Common disconnect codes
            disconnect_reasons = {805: "Maximum websocket connections exceeded"}

            reason = disconnect_reasons.get(disconnect_code, "Unknown reason")
            self.logger.warning(f"Disconnect reason: {reason}")

    def cleanup(self):
        """
        Full cleanup of all resources. Call this when completely done with the instance.
        """
        self.logger.debug("Running full cleanup of DhanWebSocket...")
        self.disconnect()

        # Clear all callbacks to prevent circular references
        self.on_open = None
        self.on_message = None
        self.on_data = None
        self.on_error = None
        self.on_close = None

        self.logger.debug("DhanWebSocket cleanup completed")

    def __del__(self):
        """Destructor to ensure resources are cleaned up"""
        try:
            if hasattr(self, 'running') and self.running:
                self.running = False
                self.connected = False
                # Try to close WebSocket if still open
                if hasattr(self, 'ws') and self.ws:
                    try:
                        self.ws.close()
                    except Exception:
                        pass
                    self.ws = None
        except Exception:
            pass  # Ignore errors during destruction
