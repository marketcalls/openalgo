"""Nubra websocket: an unlisted symbol is refused, and an unsubscribe cancels a queued subscribe."""

import pytest

import websocket_proxy  # noqa: F401  (loads the adapters in the order the app does)
from broker.nubra.api import nubrawebsocket as nubra_websocket
from broker.nubra.streaming import nubra_adapter
from broker.nubra.streaming.nubra_adapter import NubraWebSocketAdapter


class FakeSocket:
    def __init__(self):
        self.calls = []

    def subscribe_index(self, names, exchange="NSE"):
        self.calls.append(("subscribe_index", list(names)))

    def subscribe_ohlcv(self, names, interval="1d", exchange="NSE"):
        self.calls.append(("subscribe_ohlcv", list(names)))

    def unsubscribe_index(self, names, exchange="NSE"):
        self.calls.append(("unsubscribe_index", list(names)))

    def unsubscribe_ohlcv(self, names, interval="1d", exchange="NSE"):
        self.calls.append(("unsubscribe_ohlcv", list(names)))

    def close(self):
        self.calls.append(("close", []))


@pytest.fixture
def adapter(monkeypatch):
    listed = {("RELIANCE", "NSE"): "2885", ("TCS", "NSE"): "11536"}
    monkeypatch.setattr(nubra_adapter, "get_token", lambda s, e: listed.get((s, e)))
    adapter = NubraWebSocketAdapter()
    adapter.ws_client = FakeSocket()
    adapter.running = True
    # The flush timer is not under test; keep it from running mid-test.
    monkeypatch.setattr(adapter, "_start_batch_timer", lambda: None)
    return adapter


def test_a_symbol_missing_from_the_master_contract_is_refused_not_subscribed(adapter):
    reply = adapter.subscribe("ZZNOTREAL99", "NSE", mode=1)

    assert reply["status"] == "error"
    assert reply["code"] == "SYMBOL_NOT_FOUND"
    assert "ZZNOTREAL99" in reply["message"]
    assert adapter.subscription_queue == []
    assert adapter.subscribed_symbols == {}


def test_a_listed_symbol_is_still_subscribed(adapter):
    reply = adapter.subscribe("RELIANCE", "NSE", mode=1)

    assert reply["status"] == "success"
    assert [item["sub_name"] for item in adapter.subscription_queue] == ["RELIANCE"]


def test_unsubscribing_before_the_flush_drops_the_queued_subscribe(adapter):
    adapter.subscribe("RELIANCE", "NSE", mode=1)
    adapter.subscribe("TCS", "NSE", mode=1)

    adapter.unsubscribe("RELIANCE", "NSE", mode=1)
    adapter._process_batch_subscriptions()

    assert ("subscribe_index", ["TCS"]) in adapter.ws_client.calls
    assert ("subscribe_index", ["RELIANCE"]) not in adapter.ws_client.calls
    assert ("subscribe_ohlcv", ["RELIANCE"]) not in adapter.ws_client.calls


def test_a_symbol_held_in_two_modes_keeps_its_queued_subscribe(adapter):
    adapter.subscribe("RELIANCE", "NSE", mode=1)
    adapter.subscribe("RELIANCE", "NSE", mode=2)

    adapter.unsubscribe("RELIANCE", "NSE", mode=1)
    adapter._process_batch_subscriptions()

    assert ("subscribe_index", ["RELIANCE"]) in adapter.ws_client.calls


class Tick:
    """The fields of an index message that the adapter reads."""

    def __init__(self, name, value=2_595_230):
        self.indexname = name
        self.index_value = value
        self.prev_close = 2_601_670
        self.timestamp = 1_797_000_000_000
        self.high_index_value = value + 500
        self.low_index_value = value - 500
        self.volume = 0


@pytest.mark.parametrize(
    ("symbol", "exchange", "sent_as"),
    [
        ("NIFTY", "NSE_INDEX", "NIFTY"),
        ("NIFTY", "NSE_INDEX", "Nifty 50"),
        ("SENSEX", "BSE_INDEX", "SENSEX"),
        ("SENSEX", "BSE_INDEX", "Bse Sensex"),
    ],
)
def test_an_index_tick_streams_under_the_name_nubra_sent_it_with(
    adapter, monkeypatch, symbol, exchange, sent_as
):
    published = []
    monkeypatch.setattr(adapter, "publish_market_data", lambda topic, data: published.append(topic))
    adapter.subscribe(symbol, exchange, mode=2)

    adapter._on_index_data(Tick(sent_as))

    assert published == [f"{exchange}_{symbol}_QUOTE"]


def test_a_tick_for_an_index_nobody_subscribed_is_ignored(adapter, monkeypatch):
    published = []
    monkeypatch.setattr(adapter, "publish_market_data", lambda topic, data: published.append(topic))
    adapter.subscribe("NIFTY", "NSE_INDEX", mode=2)

    adapter._on_index_data(Tick("SENSEX"))

    assert published == []


def flushed(adapter):
    adapter.ws_client.calls.clear()
    adapter._process_batch_subscriptions()
    return adapter.ws_client.calls


def settle(adapter):
    """Subscribe once and let the window close, as a symbol held for a while is."""
    adapter._process_batch_subscriptions()
    adapter.ws_client.calls.clear()


def test_unsubscribing_many_symbols_sends_one_call_per_channel(adapter):
    for symbol in ("RELIANCE", "TCS"):
        adapter.subscribe(symbol, "NSE", mode=1)
    settle(adapter)

    adapter.unsubscribe("RELIANCE", "NSE", mode=1)
    adapter.unsubscribe("TCS", "NSE", mode=1)

    assert adapter.ws_client.calls == []
    assert flushed(adapter) == [
        ("unsubscribe_index", ["RELIANCE", "TCS"]),
        ("unsubscribe_ohlcv", ["RELIANCE", "TCS"]),
    ]


def test_a_symbol_unsubscribed_and_subscribed_again_in_one_window_ends_up_subscribed(adapter):
    adapter.subscribe("RELIANCE", "NSE", mode=1)
    settle(adapter)

    adapter.unsubscribe("RELIANCE", "NSE", mode=1)
    adapter.subscribe("RELIANCE", "NSE", mode=1)

    calls = flushed(adapter)
    assert calls.index(("unsubscribe_index", ["RELIANCE"])) < calls.index(
        ("subscribe_index", ["RELIANCE"])
    )
    assert "NSE:RELIANCE" in adapter.index_channel_subscribed


def test_a_subscribe_that_never_left_needs_no_unsubscribe(adapter):
    adapter.subscribe("RELIANCE", "NSE", mode=1)

    adapter.unsubscribe("RELIANCE", "NSE", mode=1)

    assert flushed(adapter) == []


class RecordingSocket(nubra_websocket.NubraWebSocket):
    """The real batch bookkeeping with the network cut off."""

    is_connected = True

    def __init__(self):
        self.subscriptions_batch = set()
        self.sent = []
        self.last_quotes = {}

    def _send_subscribe_batch(self, *args, **kwargs):
        return True

    def _send_unsubscribe_batch(self, *args, **kwargs):
        self.sent.append(kwargs)
        return True


def test_a_reconnect_does_not_bring_back_a_symbol_taken_out_of_a_batch():
    socket = RecordingSocket()
    socket.subscribe_index(["RELIANCE", "TCS", "INFY"], exchange="NSE")
    socket.subscribe_ohlcv(["RELIANCE", "TCS", "INFY"], interval="1d", exchange="NSE")
    socket.subscribe_orderbook([11, 22])

    socket.unsubscribe_index(["TCS"], exchange="NSE")
    socket.unsubscribe_ohlcv(["TCS", "INFY"], interval="1d", exchange="NSE")
    socket.unsubscribe_orderbook([22])

    assert socket.subscriptions_batch == {
        (("RELIANCE", "INFY"), "index", "NSE"),
        (("RELIANCE",), "ohlcv", "NSE", "1d"),
        (("11",), "orderbook", None),
    }


def test_unsubscribing_every_symbol_of_a_batch_leaves_nothing_to_bring_back():
    socket = RecordingSocket()
    socket.subscribe_index(["RELIANCE", "TCS"], exchange="NSE")

    socket.unsubscribe_index(["RELIANCE", "TCS"], exchange="NSE")

    assert socket.subscriptions_batch == set()
