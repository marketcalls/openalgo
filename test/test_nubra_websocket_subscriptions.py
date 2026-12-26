"""Nubra's live feed: what is asked for, how channels are merged, and reconnects."""

import json
import threading
from typing import Any

import pytest
import websocket

import websocket_proxy  # noqa: F401  (loads the adapters in the order the app does)
from broker.nubra.api import market_data_v2 as v2
from broker.nubra.streaming import market_socket, nubra_adapter
from broker.nubra.streaming.market_frames import Batch, Update, read_frame

DAY = 1_797_984_000 * 10**9
TOKENS = {
    ("RELIANCE", "NSE"): "71878",
    ("TCS", "NSE"): "71900",
    ("NIFTY29DEC26FUT", "NFO"): "1746685",
    ("NIFTY", "NSE_INDEX"): "NIFTY",
    ("NIFTYMIDCAP100", "NSE_INDEX"): "NIFTYMIDCAP",
}


class FakeSocket:
    def __init__(self) -> None:
        self.wanted: list[dict[str, set[Any]]] = []
        self.closed = False

    def want(self, wanted: dict[str, set[Any]]) -> None:
        self.wanted.append(wanted)

    def close(self) -> None:
        self.closed = True


class Harness:
    """An adapter with its network, timer and clock under the test's control."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.closes: dict[str, int] = {}
        self.close_reads: list[list[str]] = []
        self.published: list[tuple[str, dict[str, Any]]] = []
        self.scheduled = 0
        monkeypatch.setattr(v2, "get_token", lambda s, e: TOKENS.get((s, e)))
        monkeypatch.setattr(v2, "read_items", self.read_items)
        monkeypatch.setattr(nubra_adapter, "get_auth_token", lambda *a, **k: "token")
        self.adapter = nubra_adapter.NubraWebSocketAdapter()
        self.socket = FakeSocket()
        self.adapter._socket = self.socket
        monkeypatch.setattr(self.adapter, "_schedule_send", self.schedule)
        monkeypatch.setattr(
            self.adapter, "publish_market_data", lambda t, d: self.published.append((t, d))
        )

    def schedule(self) -> None:
        self.scheduled += 1

    def read_items(self, _post: Any, instruments: list[v2.Instrument], levels: int) -> Any:
        self.close_reads.append([i.symbol for i in instruments])
        return {
            i: {"prevClosePrice": self.closes[i.symbol]}
            for i in instruments
            if i.symbol in self.closes
        }

    def subscribe(self, symbol: str, exchange: str, mode: int) -> None:
        assert self.adapter.subscribe(symbol, exchange, mode)["status"] == "success"
        self.adapter._send_subscriptions()

    def hear(self, *updates: Update) -> list[tuple[str, dict[str, Any]]]:
        self.published.clear()
        self.adapter._on_updates(list(updates))
        return list(self.published)


@pytest.fixture
def nubra(monkeypatch: pytest.MonkeyPatch) -> Harness:
    return Harness(monkeypatch)


def test_a_symbol_missing_from_the_master_contract_is_refused(nubra: Harness) -> None:
    reply = nubra.adapter.subscribe("ZZNOTREAL99", "NSE", 1)

    assert reply["code"] == "SYMBOL_NOT_FOUND"
    assert "ZZNOTREAL99" in reply["message"]
    assert nubra.scheduled == 0


def test_an_index_has_no_depth(nubra: Harness) -> None:
    assert nubra.adapter.subscribe("NIFTY", "NSE_INDEX", 3)["code"] == "UNSUPPORTED"


@pytest.mark.parametrize(
    ("symbol", "exchange", "mode", "wanted"),
    [
        ("RELIANCE", "NSE", 1, {"fast": {71878}}),
        ("RELIANCE", "NSE", 2, {"fast": {71878}, "stats": {71878}, "candle": {71878}}),
        ("RELIANCE", "NSE", 3, {"fast": {71878}, "stats": {71878}, "orderbook": {71878}}),
        ("NIFTY", "NSE_INDEX", 2, {"fast": {"NIFTY"}, "candle": {"NIFTY"}}),
        ("NIFTYMIDCAP100", "NSE_INDEX", 1, {"fast": {"NIFTYMIDCAP", "NIFTYMIDCAP100"}}),
    ],
)
def test_a_mode_asks_for_the_channels_it_needs(
    nubra: Harness, symbol: str, exchange: str, mode: int, wanted: dict[str, set[Any]]
) -> None:
    nubra.subscribe(symbol, exchange, mode)

    assert nubra.socket.wanted == [wanted]


def test_unsubscribing_one_mode_keeps_the_channels_of_the_other(nubra: Harness) -> None:
    nubra.subscribe("RELIANCE", "NSE", 1)
    nubra.subscribe("RELIANCE", "NSE", 3)

    nubra.adapter.unsubscribe("RELIANCE", "NSE", 3)
    nubra.adapter._send_subscriptions()
    assert nubra.socket.wanted[-1] == {"fast": {71878}}

    nubra.adapter.unsubscribe("RELIANCE", "NSE", 1)
    nubra.adapter._send_subscriptions()
    assert nubra.socket.wanted[-1] == {}
    assert nubra.hear(Update("fast", 71878, DAY, {"ltp": 1227.0})) == []


def test_a_quote_merges_the_channels_with_the_previous_close(nubra: Harness) -> None:
    nubra.closes["RELIANCE"] = 123_500
    nubra.subscribe("RELIANCE", "NSE", 2)

    published = nubra.hear(
        Update("fast", 71878, DAY + 5 * 10**9, {"ltp": 1227.3}),
        Update("stats", 71878, DAY + 4 * 10**9, {"volume": 100, "last_quantity": 5}),
        Update("candle", 71878, DAY, {"open": 1235.0, "high": 1235.8, "low": 1223.4}),
    )

    assert published == [
        (
            "NSE_RELIANCE_QUOTE",
            {
                "symbol": "RELIANCE",
                "exchange": "NSE",
                "mode": "quote",
                "timestamp": 1_797_984_005_000,
                "ltp": 1227.3,
                "open": 1235.0,
                "high": 1235.8,
                "low": 1223.4,
                "close": 1235.0,
                "prev_close": 1235.0,
                "volume": 100,
                "last_quantity": 5,
            },
        )
    ]


def test_depth_has_five_levels_a_side_and_the_last_price(nubra: Harness) -> None:
    nubra.subscribe("RELIANCE", "NSE", 3)
    bid = {"price": 1227.0, "quantity": 30, "orders": 2}
    book = {"bids": [bid], "asks": [], "total_buy_quantity": 30, "total_sell_quantity": 0}

    ((topic, data),) = nubra.hear(
        Update("fast", 71878, DAY, {"ltp": 1227.3}), Update("orderbook", 71878, DAY, book)
    )

    empty = {"price": 0, "quantity": 0, "orders": 0}
    assert topic == "NSE_RELIANCE_DEPTH"
    assert (data["ltp"], data["total_buy_quantity"]) == (1227.3, 30)
    assert data["depth"] == {"buy": [bid, *[empty] * 4], "sell": [empty] * 5}


def test_an_index_streams_under_either_of_its_names(nubra: Harness) -> None:
    nubra.subscribe("NIFTYMIDCAP100", "NSE_INDEX", 1)

    for name in ("NIFTYMIDCAP", "NIFTYMIDCAP100"):
        ((topic, data),) = nubra.hear(Update("fast", name, DAY, {"ltp": 61653.45}))
        assert (topic, data["ltp"]) == ("NSE_INDEX_NIFTYMIDCAP100_LTP", 61653.45)


def test_an_update_older_than_the_last_one_is_ignored(nubra: Harness) -> None:
    nubra.subscribe("RELIANCE", "NSE", 1)
    nubra.hear(Update("fast", 71878, DAY + 2, {"ltp": 1228.0}))

    assert nubra.hear(Update("fast", 71878, DAY + 1, {"ltp": 1227.0})) == []


def test_nothing_is_published_as_a_price_before_there_is_one(nubra: Harness) -> None:
    nubra.subscribe("RELIANCE", "NSE", 2)

    assert nubra.hear(Update("stats", 71878, DAY, {"oi": 5})) == []


def test_a_mode_added_later_gets_the_price_already_known(nubra: Harness) -> None:
    nubra.subscribe("RELIANCE", "NSE", 2)
    nubra.hear(Update("fast", 71878, DAY, {"ltp": 1227.3}))
    nubra.published.clear()

    nubra.subscribe("RELIANCE", "NSE", 1)

    assert [topic for topic, _ in nubra.published] == ["NSE_RELIANCE_LTP"]


def test_a_new_day_clears_the_old_one_and_reads_the_close_again_once(nubra: Harness) -> None:
    nubra.closes["RELIANCE"] = 123_500
    nubra.subscribe("RELIANCE", "NSE", 2)
    nubra.hear(
        Update("fast", 71878, DAY, {"ltp": 1227.3}), Update("candle", 71878, DAY, {"high": 1235.8})
    )
    before = nubra.scheduled
    tomorrow = DAY + 86_400 * 10**9

    ((_, data),) = nubra.hear(Update("candle", 71878, tomorrow, {"open": 1230.0}))
    assert data["open"] == 1230.0
    assert not {"high", "close", "prev_close"} & data.keys()
    nubra.hear(Update("candle", 71878, tomorrow, {"open": 1230.0}))
    assert nubra.scheduled == before + 1

    nubra.closes["RELIANCE"] = 122_730
    nubra.published.clear()
    nubra.adapter._send_subscriptions()
    assert nubra.published[-1][1]["close"] == 1227.3
    assert nubra.close_reads == [["RELIANCE"], ["RELIANCE"]]


def test_a_symbol_without_a_previous_close_is_asked_for_once(nubra: Harness) -> None:
    nubra.subscribe("RELIANCE", "NSE", 2)
    nubra.subscribe("TCS", "NSE", 2)

    assert nubra.close_reads == [["RELIANCE"], ["TCS"]]


def test_disconnecting_does_not_wait_for_a_price_being_delivered(nubra: Harness) -> None:
    """The socket's thread may be waiting for the adapter's lock when it is closed."""
    nubra.subscribe("RELIANCE", "NSE", 1)
    delivered = threading.Event()

    def close() -> None:
        def deliver() -> None:
            nubra.adapter._on_updates([Update("fast", 71878, DAY, {"ltp": 1.0})])
            delivered.set()

        threading.Thread(target=deliver, daemon=True).start()
        assert delivered.wait(5)

    nubra.socket.close = close  # type: ignore[method-assign]  # stands in for the join

    assert nubra.adapter.disconnect()["status"] == "success"
    assert delivered.is_set()


# --- Frames ---------------------------------------------------------------


def test_a_frame_is_read_in_rupees_without_the_values_nubra_left_out() -> None:
    batch = Batch()
    batch.fast.instruments.add(ref_id=71878, timestamp=7, last_traded_price=122_730)
    batch.fast.indexes.add(index_symbol="NIFTY", timestamp=8, price=2_537_740)
    batch.stats.instruments.add(ref_id=71878, timestamp=9, volume_quantity=100)
    batch.candles.indexes.add(index_symbol="NIFTY", bucket=13, bucket_timestamp=DAY, open_price=100)

    assert read_frame(batch.SerializeToString()) == [
        Update("fast", 71878, 7, {"ltp": 1227.3}),
        Update("fast", "NIFTY", 8, {"ltp": 25377.4}),
        Update("stats", 71878, 9, {"volume": 100}),
        Update("candle", "NIFTY", DAY, {"open": 1.0}),
    ]


def test_a_frame_matches_the_bytes_of_nubras_documented_layout() -> None:
    # MdsWsApiBatch.orderbook (5) > instruments (1) > ref_id 1, timestamp 2,
    # bids 3 {price 1, quantity 2, orders 3}, total_sell_quantity 6.
    raw = bytes.fromhex("2a11 0a0f 0805 1006 1a07 08e807 1002 1803 3009")

    (update,) = read_frame(raw)

    assert (update.channel, update.item, update.at) == ("orderbook", 5, 6)
    assert update.values["bids"] == [{"price": 10.0, "quantity": 2, "orders": 3}]
    assert update.values["total_sell_quantity"] == 9


# --- Connection -----------------------------------------------------------


class FakeConnection:
    """Stands in for websocket.WebSocketApp; the test ends each connection."""

    made: list["FakeConnection"] = []
    changed = threading.Condition()

    def __init__(self, address: str, **callbacks: Any) -> None:
        self.address = address
        self.callbacks = callbacks
        self.sent: list[tuple[str, str, dict[str, Any]]] = []
        self.ended = threading.Event()

    def run_forever(self, **_: Any) -> None:
        self.callbacks["on_open"](self)
        with self.changed:
            self.made.append(self)
            self.changed.notify_all()
        assert self.ended.wait(10)

    def send(self, text: str) -> None:
        if self.ended.is_set():
            raise websocket.WebSocketConnectionClosedException("closed")
        command, channel, body = text.split(" ", 2)
        self.sent.append((command, channel, json.loads(body)))

    def close(self) -> None:
        self.ended.set()

    def end(self, code: int) -> None:
        self.callbacks["on_close"](self, code, "")
        self.ended.set()

    @classmethod
    def number(cls, count: int) -> "FakeConnection":
        with cls.changed:
            assert cls.changed.wait_for(lambda: len(cls.made) >= count, timeout=10)
            return cls.made[count - 1]


class Feed:
    def __init__(self) -> None:
        self.token = "first"
        self.token_reads = 0
        self.socket = market_socket.MarketSocket(
            self.read_token, lambda token: "wss://feed", lambda updates: None
        )

    def read_token(self) -> str:
        self.token_reads += 1
        return self.token


@pytest.fixture
def feed(monkeypatch: pytest.MonkeyPatch) -> Any:
    FakeConnection.made = []
    monkeypatch.setattr(websocket, "WebSocketApp", FakeConnection)
    monkeypatch.setattr(market_socket, "_RETRY_SECONDS", 0.05)
    monkeypatch.setattr(market_socket, "_FIRST_RECONNECT_SECONDS", 0.01)
    feed = Feed()
    yield feed
    feed.socket.close()


def test_only_what_changed_is_sent(feed: Feed) -> None:
    feed.socket.connect()
    connection = FakeConnection.number(1)
    feed.socket.want({"fast": {5, "NIFTY"}, "candle": {5}})
    feed.socket.want({"fast": {5, 6}})
    feed.socket.want({"fast": {5, 6}})

    assert connection.sent == [
        ("subscribe", "candle", {"refIds": [5], "bucket": "1d"}),
        ("subscribe", "fast", {"refIds": [5], "indexes": ["NIFTY"]}),
        ("unsubscribe", "candle", {"refIds": [5], "bucket": "1d"}),
        ("unsubscribe", "fast", {"indexes": ["NIFTY"]}),
        ("subscribe", "fast", {"refIds": [6]}),
    ]


def test_a_reconnect_reads_the_token_again_and_asks_for_what_is_wanted_now(feed: Feed) -> None:
    feed.socket.connect()
    first = FakeConnection.number(1)
    feed.socket.want({"fast": {5, 6}})
    feed.socket.want({"fast": {5}})
    feed.token = "second"
    first.end(1006)

    second = FakeConnection.number(2)

    assert first.address == "wss://feed?token=first"
    assert second.address == "wss://feed?token=second"
    assert second.sent == [("subscribe", "fast", {"refIds": [5]})]


def test_a_refused_session_is_not_tried_again_until_the_next_login(feed: Feed) -> None:
    feed.socket.connect()
    FakeConnection.number(1).end(4002)
    reads = feed.token_reads
    waited = threading.Event()
    while feed.token_reads < reads + 3:
        waited.wait(0.01)
    assert len(FakeConnection.made) == 1

    feed.token = "second"

    assert FakeConnection.number(2).address == "wss://feed?token=second"


def test_symbols_are_asked_for_again_when_nubra_was_reloading_them(feed: Feed) -> None:
    feed.socket.connect()
    connection = FakeConnection.number(1)
    feed.socket.want({"fast": {5}})
    connection.callbacks["on_message"](connection, "instruments refreshing, try again")
    timer = feed.socket._resend
    assert timer is not None
    timer.join(5)

    assert connection.sent == [("subscribe", "fast", {"refIds": [5]})] * 2


def test_the_session_token_is_never_logged(feed: Feed, monkeypatch: pytest.MonkeyPatch) -> None:
    lines: list[str] = []
    for level in ("info", "warning", "error"):
        monkeypatch.setattr(market_socket.logger, level, lines.append)

    feed.socket._failed(None, OSError("wss://feed?token=first"))  # type: ignore[arg-type]

    assert lines == ["Nubra market data connection error: OSError"]
