"""
OpenAlgo WebSocket adapter for CoinDCX (spot and perpetual futures).

One Socket.IO v2 connection to wss://stream.coindcx.com. Prices come from a
broadcast channel per product (every market in one join), order books from a
channel per instrument. Every event names its market, so one connection serves
any number of symbols.

  futures  currentPrices@futures@rt   keyed by pair      (B-BTC_USDT)
           {pair}@orderbook@10-futures  s = "BTCUSDT", pr = "futures"
  spot     currentPrices@spot@1s      keyed by market    (BTCINR)
           priceStats@spot@60s        24h change per market
           {pair}@orderbook@20        s = "BTCINR", pr = "spot"

Order-book events: depth-snapshot replaces the book, depth-update changes
levels (quantity 0 removes one).
"""

import threading
import time
from typing import Any

from broker.coindcx.mapping.numbers import to_number
from broker.coindcx.streaming.coindcx_mapping import (
    FUTURES_PRICES_CHANNEL,
    SPOT_PRICES_CHANNEL,
    SPOT_STATS_CHANNEL,
    CoinDCXCapabilityRegistry,
    CoinDCXChannelMapper,
)
from broker.coindcx.streaming.coindcx_websocket import CoinDCXSocket
from database.token_db import get_symbol_info
from utils.logging import get_logger
from websocket_proxy.base_adapter import BaseBrokerWebSocketAdapter

SPOT_TOKEN_PREFIX = "S:"
DEPTH_LEVELS = 5


def _futures_depth_name(pair: str) -> str:
    """B-BTC_USDT -> BTCUSDT, the `s` of a futures order-book event."""
    body = pair.split("-", 1)[1] if "-" in pair else pair
    return body.replace("_", "")


class CoindcxWebSocketAdapter(BaseBrokerWebSocketAdapter):
    """CoinDCX implementation of BaseBrokerWebSocketAdapter."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.logger = get_logger("coindcx_websocket_adapter")
        self.broker_name = "coindcx"
        self.user_id = None
        self.ws_client: CoinDCXSocket | None = None
        self.running = False
        self._lock = threading.RLock()
        # corr_id -> subscription; channel -> corr_ids that need it
        self._channel_users: dict[str, set[str]] = {}
        # (kind, price key) -> corr_ids; (kind, depth key) -> corr_ids
        self._by_price_key: dict[tuple[str, str], set[str]] = {}
        self._by_depth_key: dict[tuple[str, str], set[str]] = {}
        self.last_values: dict[str, dict] = {}
        self._books: dict[tuple[str, str], dict[str, dict[float, float]]] = {}

    # -- BaseBrokerWebSocketAdapter ------------------------------------------

    def initialize(self, broker_name: str, user_id: str, auth_data: dict | None = None) -> None:
        """Market data is public: no key is sent. The client is built here."""
        self.broker_name = broker_name
        self.user_id = user_id
        self.ws_client = CoinDCXSocket(
            on_event=self._on_event, on_open=self._on_open, on_close=self._on_close
        )
        self.running = True
        self.logger.info("CoinDCX adapter initialised")

    def connect(self) -> None:
        if not self.ws_client:
            self.logger.error("Call initialize() before connect()")
            return
        self.ws_client.connect()

    def disconnect(self) -> None:
        self.running = False
        with self._lock:
            self.subscriptions.clear()
            self._channel_users.clear()
            self._by_price_key.clear()
            self._by_depth_key.clear()
            self.last_values.clear()
            self._books.clear()
        if self.ws_client:
            self.ws_client.close_connection()
        self.connected = False
        self.cleanup_zmq()

    def subscribe(
        self, symbol: str, exchange: str, mode: int = 2, depth_level: int = 5
    ) -> dict[str, Any]:
        if not CoinDCXCapabilityRegistry.supports_mode(mode):
            return self._create_error_response(
                "INVALID_MODE",
                f"Mode {mode} not supported by CoinDCX. "
                f"Supported: {CoinDCXCapabilityRegistry.subscription_modes}",
            )
        if exchange != "CRYPTO":
            return self._create_error_response(
                "INVALID_EXCHANGE", f"CoinDCX streams only CRYPTO, not {exchange}"
            )
        if mode == 3 and not CoinDCXCapabilityRegistry.is_depth_level_supported(
            exchange, depth_level
        ):
            fallback = CoinDCXCapabilityRegistry.get_fallback_depth_level(exchange, depth_level)
            return self._create_error_response(
                "DEPTH_NOT_SUPPORTED",
                f"Depth level {depth_level} is not supported by CoinDCX; use {fallback}",
            )

        info = get_symbol_info(symbol, exchange)
        if not info or info.instrumenttype not in ("SPOT", "PERPFUT"):
            return self._create_error_response(
                "SYMBOL_NOT_FOUND", f"{symbol} not found for exchange {exchange}"
            )

        is_spot = info.instrumenttype == "SPOT"
        br_symbol = info.brsymbol
        token = str(info.token)
        pair = token[len(SPOT_TOKEN_PREFIX) :] if token.startswith(SPOT_TOKEN_PREFIX) else token
        channels = CoinDCXChannelMapper.channels(is_spot, pair, mode)
        corr_id = f"{symbol}_{exchange}_{mode}"
        kind = "spot" if is_spot else "futures"
        depth_key = br_symbol if is_spot else _futures_depth_name(br_symbol)

        with self._lock:
            self.subscriptions[corr_id] = {
                "symbol": symbol,
                "exchange": exchange,
                "mode": mode,
                "kind": kind,
                "br_symbol": br_symbol,
                "channels": channels,
            }
            self._by_price_key.setdefault((kind, br_symbol), set()).add(corr_id)
            if mode == 3:
                self._by_depth_key.setdefault((kind, depth_key), set()).add(corr_id)
            to_join = []
            for channel in channels:
                users = self._channel_users.setdefault(channel, set())
                if not users:
                    to_join.append(channel)
                users.add(corr_id)

        for channel in to_join:
            self.ws_client.join(channel)
        threading.Thread(
            target=self._seed, args=(corr_id, info), name="coindcx-seed", daemon=True
        ).start()

        return self._create_success_response(
            f"Subscription requested for {symbol}.{exchange}",
            symbol=symbol,
            exchange=exchange,
            mode=mode,
            depth_level=DEPTH_LEVELS if mode == 3 else None,
        )

    def unsubscribe(self, symbol: str, exchange: str, mode: int = 2) -> dict[str, Any]:
        corr_id = f"{symbol}_{exchange}_{mode}"
        to_leave = []
        with self._lock:
            sub = self.subscriptions.pop(corr_id, None)
            if sub is None:
                return self._create_success_response(
                    f"Not subscribed to {symbol}.{exchange}",
                    symbol=symbol,
                    exchange=exchange,
                    mode=mode,
                )
            kind, br_symbol = sub["kind"], sub["br_symbol"]
            self._discard(self._by_price_key, (kind, br_symbol), corr_id)
            depth_key = br_symbol if kind == "spot" else _futures_depth_name(br_symbol)
            self._discard(self._by_depth_key, (kind, depth_key), corr_id)
            for channel in sub["channels"]:
                users = self._channel_users.get(channel)
                if users is not None:
                    users.discard(corr_id)
                    if not users:
                        del self._channel_users[channel]
                        to_leave.append(channel)
            if not any(
                s["symbol"] == symbol and s["exchange"] == exchange
                for s in self.subscriptions.values()
            ):
                self.last_values.pop(f"{symbol}_{exchange}", None)
            if (kind, depth_key) not in self._by_depth_key:
                self._books.pop((kind, depth_key), None)

        for channel in to_leave:
            self.ws_client.leave(channel)
        # Deliberately not disconnecting at zero subscriptions: the connection
        # pool reuses this adapter, and an idle connection costs nothing.
        return self._create_success_response(
            f"Unsubscribed from {symbol}.{exchange}", symbol=symbol, exchange=exchange, mode=mode
        )

    @staticmethod
    def _discard(index: dict, key, corr_id: str) -> None:
        ids = index.get(key)
        if ids is not None:
            ids.discard(corr_id)
            if not ids:
                del index[key]

    # -- connection callbacks ------------------------------------------------

    def _on_open(self) -> None:
        self.logger.info("CoinDCX stream connected")
        self.connected = True

    def _on_close(self) -> None:
        self.logger.info("CoinDCX stream closed")
        self.connected = False
        with self._lock:
            self._books.clear()  # books are rebuilt from the next snapshot

    # -- seed ----------------------------------------------------------------

    def _seed(self, corr_id: str, info) -> None:
        """Publish the REST snapshot at once, so a subscriber sees a value before
        the first broadcast tick arrives (quiet markets can take a while)."""
        try:
            from broker.coindcx.api.data import _price_fields

            ltp, high, low, pct, bid, ask = _price_fields(info)
        except Exception as e:
            self.logger.warning(f"CoinDCX seed for {info.symbol} unavailable: {e}")
            return
        fields: dict = {}
        if ltp is not None:
            fields["ltp"] = ltp
        if high is not None:
            fields["high"] = high
        if low is not None:
            fields["low"] = low
        if ltp is not None and pct is not None:
            fields["change_percent"] = pct
            fields["close"] = ltp / (1 + pct / 100)
        if bid is not None:
            fields["bid_price"] = bid
        if ask is not None:
            fields["ask_price"] = ask
        self._publish_for_ids({corr_id}, fields, seeded=True)

    # -- event handling ------------------------------------------------------

    def _on_event(self, event: str, data) -> None:
        if not self.running or not isinstance(data, dict):
            return
        if event.startswith("currentPrices@futures#"):
            self._on_futures_prices(data)
        elif event.startswith("currentPrices@spot#"):
            self._on_spot_prices(data)
        elif event.startswith("priceStats@spot#"):
            self._on_spot_stats(data)
        elif event in ("depth-snapshot", "depth-update"):
            self._on_depth(event, data)

    def _on_futures_prices(self, data: dict) -> None:
        prices = data.get("prices")
        if not isinstance(prices, dict):
            return
        with self._lock:
            wanted = [(k[1], ids) for k, ids in self._by_price_key.items() if k[0] == "futures"]
        for pair, ids in wanted:
            row = prices.get(pair)
            if not isinstance(row, dict):
                continue
            fields = {}
            ltp = to_number(row.get("ls"))
            if ltp is not None:
                fields["ltp"] = ltp
            for src, dst in (("h", "high"), ("l", "low")):
                value = to_number(row.get(src))
                if value is not None:
                    fields[dst] = value
            pct = to_number(row.get("pc"))
            if pct is not None:
                fields["change_percent"] = pct
            if fields:
                self._publish_for_ids(ids, fields, ltp_for_close=pct)

    def _on_spot_prices(self, data: dict) -> None:
        prices = data.get("prices")
        if not isinstance(prices, dict):
            return
        with self._lock:
            wanted = [(k[1], ids) for k, ids in self._by_price_key.items() if k[0] == "spot"]
        for name, ids in wanted:
            ltp = to_number(prices.get(name))
            if ltp is not None:
                self._publish_for_ids(ids, {"ltp": ltp})

    def _on_spot_stats(self, data: dict) -> None:
        stats = data.get("stats")
        if not isinstance(stats, dict):
            return
        with self._lock:
            wanted = [(k[1], ids) for k, ids in self._by_price_key.items() if k[0] == "spot"]
        for name, ids in wanted:
            row = stats.get(name)
            pct = to_number(row.get("pc")) if isinstance(row, dict) else None
            if pct is not None:
                self._publish_for_ids(ids, {"change_percent": pct}, ltp_for_close=pct)

    def _on_depth(self, event: str, data: dict) -> None:
        kind = "spot" if data.get("pr") == "spot" else "futures"
        key = (kind, str(data.get("s", "")))
        with self._lock:
            ids = set(self._by_depth_key.get(key, ()))
            if not ids:
                return
            book = self._books.setdefault(key, {"bids": {}, "asks": {}})
            if event == "depth-snapshot":
                book["bids"].clear()
                book["asks"].clear()
            for side, raw in (("bids", data.get("bids")), ("asks", data.get("asks"))):
                if not isinstance(raw, dict):
                    continue
                for price_s, qty_s in raw.items():
                    price, qty = to_number(price_s), to_number(qty_s)
                    if price is None or qty is None:
                        continue
                    if qty == 0:
                        book[side].pop(price, None)
                    else:
                        book[side][price] = qty
            bids = sorted(book["bids"].items(), key=lambda r: r[0], reverse=True)[:DEPTH_LEVELS]
            asks = sorted(book["asks"].items(), key=lambda r: r[0])[:DEPTH_LEVELS]
        fields = {
            "depth": {
                "buy": [{"price": p, "quantity": q} for p, q in bids],
                "sell": [{"price": p, "quantity": q} for p, q in asks],
            },
            "totalbuyqty": sum(q for _, q in bids),
            "totalsellqty": sum(q for _, q in asks),
        }
        if bids:
            fields["bid_price"], fields["bid_qty"] = bids[0]
        if asks:
            fields["ask_price"], fields["ask_qty"] = asks[0]
        self._publish_for_ids(ids, fields)

    # -- publishing ----------------------------------------------------------

    def _publish_for_ids(self, corr_ids, fields: dict, ltp_for_close=None, seeded=False) -> None:
        """Merge `fields` into each symbol's cache and publish to its subscribers."""
        now_ms = int(time.time() * 1000)
        with self._lock:
            subs = [self.subscriptions[c] for c in corr_ids if c in self.subscriptions]
            merged_by_key: dict[str, dict] = {}
            for sub in subs:
                cache_key = f"{sub['symbol']}_{sub['exchange']}"
                if cache_key not in merged_by_key:
                    cached = self.last_values.setdefault(cache_key, {})
                    update = dict(fields)
                    # Day extremes widen with each price.
                    ltp = update.get("ltp")
                    if ltp is not None and not seeded:
                        if cached.get("high") is not None and "high" not in update:
                            update["high"] = max(cached["high"], ltp)
                        if cached.get("low") is not None and "low" not in update:
                            update["low"] = min(cached["low"], ltp)
                    cached.update(update)
                    if ltp_for_close is not None and cached.get("ltp") is not None:
                        cached["close"] = cached["ltp"] / (1 + ltp_for_close / 100)
                    if cached.get("close") is not None and cached.get("ltp") is not None:
                        cached["change"] = cached["ltp"] - cached["close"]
                    merged_by_key[cache_key] = dict(cached)
        for sub in subs:
            data = dict(merged_by_key[f"{sub['symbol']}_{sub['exchange']}"])
            if sub["mode"] != 3:
                data.pop("depth", None)
                data.pop("totalbuyqty", None)
                data.pop("totalsellqty", None)
            data.update(
                {
                    "symbol": sub["symbol"],
                    "exchange": sub["exchange"],
                    "mode": sub["mode"],
                    "timestamp": now_ms,
                }
            )
            topic = f"{sub['exchange']}_{sub['symbol']}_{CoinDCXChannelMapper.get_mode_str(sub['mode'])}"
            self.publish_market_data(topic, data)
