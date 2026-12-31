"""
Dhan 200-level market depth client (Data APIs Pro plan)

Dhan serves 200-level depth from its own endpoint and accepts exactly one
instrument per connection, on NSE equity and derivatives only. So one client is
one symbol: it is built with its instrument, subscribes when the socket opens,
and is unsubscribed by closing it.

Connection handling (reconnect, token refresh, stall watchdog) comes from
DhanWebSocket.
"""

import json
import struct
from typing import Any
from urllib.parse import urlencode

from utils.logging import get_logger

from .dhan_websocket import DhanWebSocket


class DhanDepth200WebSocket(DhanWebSocket):
    """One Dhan 200-level depth connection, carrying one instrument."""

    URL = "wss://full-depth-api.dhan.co/twohundreddepth"
    LEVELS = 200
    HEADER_SIZE = 12
    ROW = struct.Struct("<dII")  # price, quantity, number of orders

    # Disconnect codes a reconnect cannot cure. 805 is here because Dhan drops
    # the oldest socket for each one past its limit, so reconnecting would only
    # knock out another feed.
    FATAL_DISCONNECT_CODES = {
        805: "too many requests or connections",
        806: "200-level depth needs the Dhan Data APIs Pro plan",
        810: "client ID is invalid",
        813: "invalid security ID",
        814: "invalid request",
    }

    def __init__(
        self,
        client_id: str,
        access_token: str,
        instrument: dict[str, str],
        user_id: str | None = None,
    ):
        super().__init__(client_id=client_id, access_token=access_token, user_id=user_id)
        self.logger = get_logger("dhan_websocket_200depth")
        self.instrument = instrument
        # Latest rows per side. A side is absent until its first packet.
        self.book: dict[str, list[dict[str, Any]]] = {}
        # Set once a full book has been delivered
        self.data_received = False

    def _build_url(self) -> None:
        """Build the WebSocket URL. Not logged: it carries the access token."""
        params = {"token": self.access_token, "clientId": self.client_id, "authType": "2"}
        self.ws_url = f"{self.URL}?{urlencode(params)}"

    def _resubscribe_all(self) -> None:
        """Subscribe this connection's instrument. Runs on every socket open.

        The 200-level request is flat, without the InstrumentCount and
        InstrumentList that the other feeds use.
        """
        # Never pair a side from before a reconnect with one from after it
        self.book = {}
        request = {"RequestCode": self.REQUEST_CODES["SUBSCRIBE_20_DEPTH"], **self.instrument}
        try:
            self.ws.send(json.dumps(request))
        except Exception as e:
            self.logger.error(f"Error subscribing to 200-level depth: {e}", exc_info=True)

    def _parse_binary_message(self, data: bytes) -> None:
        """Parse the packets stacked in one frame and deliver the book once."""
        offset = 0
        updated = False

        while offset + self.HEADER_SIZE <= len(data):
            # The last header field is the number of rows in this packet
            length, code, segment, security_id, rows = struct.unpack_from("<HBBII", data, offset)
            if length < self.HEADER_SIZE:
                # Padding: it can never advance the offset
                break
            end = offset + length
            if end > len(data):
                self.logger.warning("Incomplete 200-level depth message received")
                break
            payload = data[offset + self.HEADER_SIZE : end]
            offset = end

            if code == 50:
                self._handle_disconnect_packet(payload)
                return
            if code not in (41, 51) or str(security_id) != str(self.instrument["SecurityId"]):
                continue

            count = min(rows, self.LEVELS, len(payload) // self.ROW.size)
            self.book["buy" if code == 41 else "sell"] = [
                {"price": price, "quantity": quantity, "orders": orders}
                for price, quantity, orders in self.ROW.iter_unpack(
                    payload[: count * self.ROW.size]
                )
            ]
            updated = True

        if updated and "buy" in self.book and "sell" in self.book:
            self.data_received = True
            if self.on_data:
                self.on_data(self, {"buy": self.book["buy"], "sell": self.book["sell"]})

    def _handle_disconnect_packet(self, payload: bytes) -> None:
        """Stop on a disconnect a reconnect cannot cure; otherwise let it reconnect."""
        code = struct.unpack_from("<H", payload)[0] if len(payload) >= 2 else None
        reason = None if code is None else self.FATAL_DISCONNECT_CODES.get(code)
        self.logger.warning(
            f"Dhan closed the 200-level depth feed: code {code} ({reason or 'will reconnect'})"
        )
        if reason:
            self._fatal_error = True
            self._fatal_error_message = f"{reason} (code {code})"
            self.running = False
            if self.ws:
                self.ws.close()
