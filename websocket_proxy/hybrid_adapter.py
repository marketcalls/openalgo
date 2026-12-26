"""Relay market ticks only. Order subscriptions stay on the execution instance."""

import json
from typing import Any

from websockets.asyncio.client import connect

from services.hybrid_data import Provider, provider
from services.websocket_client import WebSocketClient

from .base_adapter import BaseBrokerWebSocketAdapter
from .mode_utils import normalize_mode


class _LocalConnect(connect):
    def process_redirect(self, exc: Exception) -> Exception:
        # Never follow a redirect with the provider's API key.
        return exc


class _FeedClient(WebSocketClient):
    ws: Any

    def __init__(self, feed: Provider) -> None:
        super().__init__(feed.key, host="127.0.0.1", port=feed.ws_port)
        self.expected = feed.broker

    def _open_socket(self) -> _LocalConnect:
        return _LocalConnect(self.ws_url, proxy=None)

    async def _authenticate(self) -> None:
        await self.ws.send(
            json.dumps(
                {
                    "action": "authenticate",
                    "api_key": self.api_key,
                    "expected_data_broker": self.expected,
                }
            )
        )

    async def _handle_message(self, message: str) -> None:
        frame = json.loads(message)
        if frame.get("type") == "auth":
            if frame.get("status") != "success" or frame.get("broker") != self.expected:
                self.authenticated = False
                await self.ws.close()
                return
        elif not self.authenticated:
            return
        await super()._handle_message(message)


class HybridAdapter(BaseBrokerWebSocketAdapter):
    client: _FeedClient

    def initialize(self, broker_name: str, user_id: str, auth_data: dict | None = None) -> dict:
        try:
            self.client = _FeedClient(provider())
        except ValueError:
            self.cleanup_zmq()
            return self._create_error_response("FEED_CONFIG", "Invalid market data settings")
        self.client.register_callback("market_data", self._publish)
        return self._create_success_response("Market data provider configured")

    def connect(self) -> dict:
        if self.client.connect():
            self.connected = True
            return self._create_success_response("Market data provider connected")
        self.disconnect()
        return self._create_error_response("FEED_OFFLINE", "Market data provider unavailable")

    def _publish(self, frame: dict) -> None:
        if not self.connected or not self.client.authenticated:
            return
        symbol, exchange = frame.get("symbol"), frame.get("exchange")
        if not symbol or not exchange or not isinstance(frame.get("data"), dict):
            return
        _, label = normalize_mode(frame["mode"])
        with self.client.lock:
            if label not in self.client.active_subscriptions.get(f"{exchange}:{symbol}", set()):
                return
        self.publish_market_data(f"{exchange}_{symbol}_{label.upper()}", frame["data"])

    def subscribe(
        self, symbol: str, exchange: str, mode: int | str = 2, depth_level: int = 5
    ) -> dict:
        _, label = normalize_mode(mode)
        if label == "Depth" and depth_level != 5:
            return self._create_error_response("FEED_DEPTH", "Hybrid feeds support five levels")
        ack = self.client.subscribe([{"symbol": symbol, "exchange": exchange}], label)
        if ack.get("status") != "success" or not ack.get("subscriptions"):
            return self._create_error_response("FEED_SUBSCRIBE", "Data subscription refused")
        return ack

    def unsubscribe(self, symbol: str, exchange: str, mode: int | str = 2) -> dict:
        _, label = normalize_mode(mode)
        return self.client.unsubscribe([{"symbol": symbol, "exchange": exchange}], label)

    def disconnect(self) -> None:
        self.connected = False
        if getattr(self, "client", None):
            self.client.disconnect()
        self.cleanup_zmq()
