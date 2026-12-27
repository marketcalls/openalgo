"""Live prices from Nubra's Market Data V2 WebSocket, published for OpenAlgo.

Nubra splits a symbol's data over channels: ``fast`` has the last price,
``stats`` the volume and open interest, ``orderbook`` the depth, and ``candle``
the day's open, high and low. Each mode subscribes to the channels it needs, and
an update is merged with what the other channels said before it is published. No
channel carries the previous close, so that is read from the quotes API.
"""

import threading
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from broker.nubra.api import market_data_v2 as v2
from broker.nubra.api.auth_api import get_env_info
from broker.nubra.api.baseurl import NubraSessionExpired
from broker.nubra.api.data import get_api_response
from broker.nubra.streaming.market_frames import Update
from broker.nubra.streaming.market_socket import Item, MarketSocket
from broker.nubra.streaming.nubra_mapping import NubraCapabilityRegistry
from database.auth_db import get_auth_token
from utils.logging import get_logger
from websocket_proxy.base_adapter import BaseBrokerWebSocketAdapter

LTP, QUOTE, DEPTH = 1, 2, 3
_CHANNELS = {
    LTP: ("fast",),
    QUOTE: ("fast", "stats", "candle"),
    DEPTH: ("fast", "stats", "orderbook"),
}
_INDEX_CHANNELS = ("fast", "candle")

#: Subscribe calls arrive one symbol at a time; those within this many seconds
#: are sent to Nubra together.
BATCH_SECONDS = 0.5
CONNECT_SECONDS = 15.0

_QUOTE_FIELDS = (
    "ltp",
    "open",
    "high",
    "low",
    "close",
    "prev_close",
    "volume",
    "oi",
    "last_quantity",
)
_DAY_FIELDS = ("open", "high", "low", "close", "prev_close", "volume")


@dataclass
class _Stream:
    """A subscribed symbol and the latest value of each of its fields."""

    instrument: v2.Instrument
    modes: set[int] = field(default_factory=set)
    values: dict[str, Any] = field(default_factory=dict)
    #: When each channel last spoke, in nanoseconds; for ``candle``, its day.
    heard: dict[str, int] = field(default_factory=dict)
    #: Whether the previous close is still to be read: once a day, so that a
    #: symbol which has none is not asked for again with every update.
    close_due: bool = True

    @property
    def items(self) -> tuple[Item, ...]:
        """What Nubra calls the symbol: its ref id, or an index's possible names."""
        ref_id = self.instrument.ref_id
        return self.instrument.tickers if ref_id is None else (ref_id,)

    def channels(self) -> set[str]:
        """The channels its modes need. An index has no trades and no order book."""
        needed = {channel for mode in self.modes for channel in _CHANNELS[mode]}
        return needed if self.instrument.ref_id is not None else needed & set(_INDEX_CHANNELS)

    def apply(self, update: Update) -> bool:
        """Merge an update, returning False for one older than what is known."""
        last = self.heard.get(update.channel, 0)
        if update.at < last:
            return False
        if update.channel == "candle" and last and update.at > last:
            for name in _DAY_FIELDS:
                self.values.pop(name, None)
            self.close_due = True
        self.heard[update.channel] = update.at
        self.values.update(update.values)
        return True

    def message(self, mode: int) -> tuple[str, dict[str, Any]] | None:
        """The topic and data to publish for a mode, or None before there is any."""
        symbol, exchange = self.instrument.symbol, self.instrument.exchange
        times = [at for channel, at in self.heard.items() if channel != "candle"]
        data = {
            "symbol": symbol,
            "exchange": exchange,
            "timestamp": max(times) // 10**6 if times else int(time.time() * 1000),
        }
        if mode == DEPTH:
            if "bids" not in self.values:
                return None
            depth = {"buy": _five(self.values["bids"]), "sell": _five(self.values["asks"])}
            names = ("ltp", "volume", "oi", "total_buy_quantity", "total_sell_quantity")
            data |= {"mode": "full", "depth": depth, **self._known(names)}
            return f"{exchange}_{symbol}_DEPTH", data
        if "ltp" not in self.values:
            return None
        if mode == QUOTE:
            data |= {"mode": "quote", **self._known(_QUOTE_FIELDS)}
            return f"{exchange}_{symbol}_QUOTE", data
        data |= {"mode": "ltp", "ltp": self.values["ltp"]}
        return f"{exchange}_{symbol}_LTP", data

    def _known(self, names: Iterable[str]) -> dict[str, Any]:
        return {name: self.values[name] for name in names if name in self.values}


def _five(side: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Five book levels, the missing ones empty."""
    empty = {"price": 0, "quantity": 0, "orders": 0}
    return [*side, *(dict(empty) for _ in range(v2.DEPTH_LEVELS))][: v2.DEPTH_LEVELS]


class NubraWebSocketAdapter(BaseBrokerWebSocketAdapter):
    """Nubra's adapter for the OpenAlgo WebSocket proxy."""

    def __init__(self) -> None:
        super().__init__()
        self.logger = get_logger("nubra_websocket")
        self.user_id = ""
        self.broker_name = "nubra"
        self._socket: MarketSocket | None = None
        #: Guards everything below. Never held while sending or publishing.
        self._state = threading.Lock()
        self._streams: dict[tuple[str, str], _Stream] = {}
        self._by_item: dict[Item, _Stream] = {}
        #: Symbol and mode pairs to be sent what is already known, because Nubra
        #: sends a current value only when a channel is first subscribed.
        self._to_greet: set[tuple[str, str, int]] = set()
        self._timer: threading.Timer | None = None
        #: The socket's thread and the timer's both publish, and a ZeroMQ socket
        #: may be used by one thread at a time.
        self._publishing = threading.Lock()

    def initialize(
        self, broker_name: str, user_id: str, auth_data: dict[str, str] | None = None
    ) -> dict[str, Any]:
        """Prepare the connection for a user who is logged in to Nubra."""
        self.broker_name = broker_name
        self.user_id = user_id
        if not self._read_token():
            return self._create_error_response(
                "AUTH_ERROR", "Log in to Nubra to receive live prices."
            )
        self._socket = MarketSocket(self._read_token, _read_url, self._on_updates)
        return self._create_success_response("Adapter initialized successfully")

    def connect(self) -> dict[str, Any]:
        """Connect to Nubra, waiting a short time for the connection to come up."""
        if self._socket is None:
            return self._create_error_response("NOT_INITIALIZED", "Call initialize() first")
        if self.connected:
            return self._create_success_response("Already connected")
        self._socket.connect()
        if not self._socket.wait_until_connected(CONNECT_SECONDS):
            self._socket.close()
            self._socket = MarketSocket(self._read_token, _read_url, self._on_updates)
            return self._create_error_response(
                "TIMEOUT", "Nubra's live price feed did not answer. Try again in a minute."
            )
        self.connected = True
        return self._create_success_response("Connected successfully")

    def disconnect(self) -> dict[str, Any]:
        """Close the connection and forget every subscription."""
        with self._state:
            socket, self._socket = self._socket, None
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            self._streams.clear()
            self._by_item.clear()
            self._to_greet.clear()
        self.connected = False
        if socket is not None:
            # Outside the lock: closing waits for the socket's thread, which may
            # itself be waiting for the lock to deliver an update.
            socket.close()
        self.cleanup_zmq()
        return self._create_success_response("Disconnected successfully")

    def subscribe(
        self, symbol: str, exchange: str, mode: int = QUOTE, depth_level: int = 5
    ) -> dict[str, Any]:
        """Subscribe a symbol to LTP (1), Quote (2) or Depth (3)."""
        if self._socket is None:
            return self._create_error_response("NOT_CONNECTED", "Connect to Nubra first.")
        if mode not in _CHANNELS:
            return self._create_error_response(
                "INVALID_MODE", f"Mode {mode} does not exist. Use 1 (LTP), 2 (Quote) or 3 (Depth)."
            )
        instrument = v2.resolve(symbol, exchange)
        if instrument is None:
            return self._create_error_response(
                "SYMBOL_NOT_FOUND", f"{symbol} is not listed on {exchange}"
            )
        if mode == DEPTH and instrument.ref_id is None:
            return self._create_error_response(
                "UNSUPPORTED", f"{symbol} is an index and has no market depth"
            )
        with self._state:
            key = (exchange, symbol)
            stream = self._streams.setdefault(key, _Stream(instrument))
            stream.modes.add(mode)
            self._by_item.update(dict.fromkeys(stream.items, stream))
            self._to_greet.add((exchange, symbol, mode))
            self._schedule_send()

        details: dict[str, Any] = {"symbol": symbol, "exchange": exchange, "mode": mode}
        message = f"Subscribed to {symbol}"
        if mode == DEPTH:
            supported = NubraCapabilityRegistry.is_depth_level_supported(exchange, depth_level)
            actual = (
                depth_level
                if supported
                else NubraCapabilityRegistry.get_fallback_depth_level(exchange, depth_level)
            )
            details |= {
                "requested_depth": depth_level,
                "actual_depth": actual,
                "is_fallback": not supported,
            }
            if not supported:
                message = f"Using depth level {actual} instead of {depth_level}"
        return self._create_success_response(message, **details)

    def unsubscribe(self, symbol: str, exchange: str, mode: int = QUOTE) -> dict[str, Any]:
        """Stop one mode of a symbol."""
        with self._state:
            stream = self._streams.get((exchange, symbol))
            if stream is None:
                return self._create_error_response(
                    "NOT_SUBSCRIBED", f"{symbol} on {exchange} is not subscribed"
                )
            stream.modes.discard(mode)
            if not stream.modes:
                del self._streams[(exchange, symbol)]
                for item in stream.items:
                    self._by_item.pop(item, None)
            self._schedule_send()
        return self._create_success_response(
            f"Unsubscribed from {symbol}", symbol=symbol, exchange=exchange, mode=mode
        )

    def _schedule_send(self) -> None:
        """Send subscriptions shortly, with any others made by then. The caller holds the lock."""
        if self._timer is None and self._socket is not None:
            self._timer = threading.Timer(BATCH_SECONDS, self._send_subscriptions)
            self._timer.daemon = True
            self._timer.start()

    def _send_subscriptions(self) -> None:
        """Bring Nubra's subscriptions in line with the streams held now."""
        with self._state:
            self._timer = None
            socket = self._socket
            if socket is None:
                return
            wanted: dict[str, set[Item]] = {}
            for stream in self._streams.values():
                for channel in stream.channels():
                    wanted.setdefault(channel, set()).update(stream.items)
            greet = [
                self._streams[(exchange, symbol)].message(mode)
                for exchange, symbol, mode in self._to_greet
                if (exchange, symbol) in self._streams
            ]
            self._to_greet.clear()
        socket.want(wanted)
        self._publish(greet)
        try:
            self._read_previous_closes()
        except Exception:
            self.logger.exception("Previous closes could not be read from Nubra")

    def _read_previous_closes(self) -> None:
        """Read the previous close of every quoted symbol that has none."""
        with self._state:
            missing = {
                stream.instrument: stream
                for stream in self._streams.values()
                if QUOTE in stream.modes and stream.close_due
            }
        token = self._read_token() if missing else None
        if not token:
            return
        try:
            items = v2.read_items(
                lambda endpoint, body: get_api_response(endpoint, token, "POST", body),
                list(missing),
                levels=1,
            )
        except NubraSessionExpired:
            self.logger.warning("Nubra's session has ended; log in to Nubra again")
            return
        with self._state:
            messages = []
            for stream in missing.values():
                stream.close_due = False
            for instrument, item in items.items():
                close = (item.get("prevClosePrice") or 0) / 100
                if close:
                    missing[instrument].values |= {"close": close, "prev_close": close}
                    messages.append(missing[instrument].message(QUOTE))
        self._publish(messages)

    def _on_updates(self, updates: list[Update]) -> None:
        """Merge one frame and publish each symbol it changed once per mode."""
        with self._state:
            touched: dict[tuple[str, str], set[str]] = {}
            for update in updates:
                stream = self._by_item.get(update.item)
                if stream is None:
                    continue
                close_was_due = stream.close_due
                if stream.apply(update):
                    if stream.close_due and not close_was_due:
                        self._schedule_send()
                    key = (stream.instrument.exchange, stream.instrument.symbol)
                    touched.setdefault(key, set()).add(update.channel)
            messages = []
            for key, channels in touched.items():
                stream = self._streams[key]
                messages += [
                    stream.message(mode)
                    for mode in sorted(stream.modes)
                    if channels & set(_CHANNELS[mode])
                ]
        self._publish(messages)

    def _publish(self, messages: Iterable[tuple[str, dict[str, Any]] | None]) -> None:
        with self._publishing:
            for message in messages:
                if message is not None:
                    self.publish_market_data(*message)

    def _read_token(self) -> str | None:
        token: str | None = get_auth_token(self.user_id, bypass_cache=True)
        return token


def _read_url(token: str) -> str | None:
    """The address of the V2 feed for this session."""
    url: str | None = get_env_info(token).get("market_v2_ws_url")
    return url
