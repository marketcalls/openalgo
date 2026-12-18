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
    listed = {
        ("RELIANCE", "NSE"): "RELIANCE",
        ("TCS", "NSE"): "TCS",
        ("CRUDEOIL18DEC26FUT", "MCX"): "FUT_CRUDEOIL_20261218",
        ("NIFTY29DEC26FUT", "NFO"): "NIFTY26DECFUT",
        ("NIFTY", "NSE_INDEX"): "NIFTY",
        ("SENSEX", "BSE_INDEX"): "SENSEX",
    }
    monkeypatch.setattr(nubra_adapter, "get_br_symbol", lambda s, e: listed.get((s, e)))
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


def test_an_index_is_subscribed_under_its_short_nubra_name(adapter):
    adapter.subscribe("NIFTY", "NSE_INDEX", mode=2)
    adapter.subscribe("SENSEX", "BSE_INDEX", mode=2)

    assert sorted(item["sub_name"] for item in adapter.subscription_queue) == ["NIFTY", "SENSEX"]


def test_an_index_missing_from_the_master_contract_is_refused(adapter):
    reply = adapter.subscribe("NOSUCHINDEX", "NSE_INDEX", mode=1)

    assert reply["code"] == "SYMBOL_NOT_FOUND"
    assert adapter.subscription_queue == []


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
        self.last_depth = {}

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


@pytest.mark.parametrize(
    ("symbol", "exchange", "nubra_name"),
    [
        ("CRUDEOIL18DEC26FUT", "MCX", "FUT_CRUDEOIL_20261218"),
        ("NIFTY29DEC26FUT", "NFO", "NIFTY26DECFUT"),
        ("RELIANCE", "NSE", "RELIANCE"),
    ],
)
def test_an_instrument_is_subscribed_and_streams_under_its_nubra_name(
    adapter, monkeypatch, symbol, exchange, nubra_name
):
    published = []
    monkeypatch.setattr(adapter, "publish_market_data", lambda topic, data: published.append(topic))
    adapter.subscribe(symbol, exchange, mode=2)

    adapter._on_index_data(Tick(nubra_name))

    assert [item["sub_name"] for item in adapter.subscription_queue] == [nubra_name]
    assert published == [f"{exchange}_{symbol}_QUOTE"]


@pytest.mark.parametrize(
    ("sent", "expected"),
    [
        (1_797_249_462_000_000_000, 1_797_249_462_000),
        (1_797_249_340_110_658_708, 1_797_249_340_110),
        (1_797_249_462_000_000, 1_797_249_462_000),
        (1_797_249_462_000, 1_797_249_462_000),
        (1_797_249_462, 1_797_249_462_000),
    ],
)
def test_a_feed_timestamp_is_published_as_epoch_milliseconds(sent, expected):
    assert nubra_adapter._epoch_ms(sent) == expected


def test_a_missing_feed_timestamp_is_the_time_now(monkeypatch):
    monkeypatch.setattr(nubra_adapter.time, "time", lambda: 1_797_249_462.5)

    assert nubra_adapter._epoch_ms(0) == 1_797_249_462_500
    assert nubra_adapter._epoch_ms(None) == 1_797_249_462_500


def test_a_quote_frame_carries_milliseconds_when_nubra_sent_nanoseconds(adapter, monkeypatch):
    frames = []
    monkeypatch.setattr(adapter, "publish_market_data", lambda topic, data: frames.append(data))
    adapter.subscribe("CRUDEOIL18DEC26FUT", "MCX", mode=2)
    tick = Tick("FUT_CRUDEOIL_20261218")
    tick.timestamp = 1_797_249_462_000_000_000

    adapter._on_index_data(tick)

    assert [frame["timestamp"] for frame in frames] == [1_797_249_462_000]


def test_a_reconnect_does_not_bring_back_greeks_that_were_unsubscribed():
    socket = RecordingSocket()
    socket.subscribe_greeks([11, 22, 33])

    socket.unsubscribe_greeks([22])

    assert socket.subscriptions_batch == {(("11", "33"), "greeks", None)}


def test_unsubscribing_drops_the_cached_ticks_of_that_symbol():
    socket = RecordingSocket()
    socket.last_quotes = {("NSE", "TCS"): {"ltp": 1}, ("NSE", "INFY"): {"ltp": 2}}
    socket.last_depth = {22: {"ltp": 3}, 33: {"ltp": 4}}

    socket.unsubscribe_index(["TCS"], exchange="NSE")
    socket.unsubscribe_orderbook([22])
    socket.unsubscribe_greeks([33])

    assert socket.last_quotes == {("NSE", "INFY"): {"ltp": 2}}
    assert socket.last_depth == {}


def test_the_session_token_is_removed_from_text_that_is_logged():
    socket = nubra_websocket.NubraWebSocket("secret-session-token")

    redacted = socket._redact("batch_subscribe secret-session-token index {}")

    assert "secret-session-token" not in redacted
    assert redacted == "batch_subscribe <token> index {}"


def test_subscribe_messages_are_logged_without_the_session_token(monkeypatch):
    socket = nubra_websocket.NubraWebSocket("secret-session-token")
    socket.ws = type("Open", (), {"sock": object(), "send": lambda self, msg: None})()
    logged = []
    monkeypatch.setattr(nubra_websocket.logger, "debug", logged.append)
    monkeypatch.setattr(nubra_websocket.logger, "info", logged.append)

    socket._send_subscribe_batch("index", index_symbol=["TCS"], exchange="NSE")
    socket._send_subscribe_batch("orderbook", ref_ids=[1])
    socket.change_orderbook_depth(5)

    assert logged
    assert not [line for line in logged if "secret-session-token" in line]


def test_the_reconnect_count_starts_again_after_a_connection_that_worked(monkeypatch):
    messages = []
    monkeypatch.setattr(nubra_websocket.logger, "info", messages.append)

    class Connects:
        def __init__(self, url, on_open=None, **kwargs):
            self.on_open = on_open

        def run_forever(self, **kwargs):
            self.on_open(self)

        def close(self):
            pass

    monkeypatch.setattr(nubra_websocket.websocket, "WebSocketApp", Connects)
    socket = nubra_websocket.NubraWebSocket("token")
    waits = []

    def stop_after_three(timeout=None):
        waits.append(timeout)
        if len(waits) == 3:
            socket._stop_event.set()
        return True

    monkeypatch.setattr(socket._stop_event, "wait", stop_after_three)

    socket._run_forever()

    retries = [m for m in messages if "Reconnecting in" in m]
    assert [m.split("(attempt ")[1].split(")")[0] for m in retries] == ["1/50", "1/50", "1/50"]
