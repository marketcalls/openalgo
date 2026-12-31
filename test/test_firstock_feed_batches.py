"""Firstock feed: batched unsubscribes, tick routing and reconnecting."""

import json
from types import SimpleNamespace

import pytest
import websocket

import websocket_proxy  # noqa: F401  # breaks the adapter's circular import
from broker.firstock.streaming import firstock_adapter as adapter_module
from broker.firstock.streaming.firstock_adapter import FirstockWebSocketAdapter
from broker.firstock.streaming.firstock_websocket import FirstockWebSocket


class ManualTimer:
    """A batch timer the test fires itself, so nothing waits on the clock."""

    def __init__(self, _delay, action):
        self.action = action
        self.daemon = False

    def start(self):
        pass

    def cancel(self):
        pass


class Socket:
    def __init__(self):
        self.sent = []
        self.failures = 0

    def send(self, payload):
        if self.failures:
            self.failures -= 1
            raise OSError("temporary send failure")
        message = json.loads(payload)
        self.sent.append((message["action"], message["tokens"].split("|")))

    def close(self):
        pass


@pytest.fixture
def feed(monkeypatch):
    monkeypatch.setattr(
        adapter_module,
        "_real_threading",
        SimpleNamespace(Timer=ManualTimer, Lock=adapter_module._real_threading.Lock),
    )
    monkeypatch.setattr(
        adapter_module.SymbolMapper,
        "get_token_from_symbol",
        staticmethod(lambda symbol, exchange: {"token": symbol[1:], "brexchange": exchange}),
    )
    adapter = FirstockWebSocketAdapter()
    adapter.initialize("firstock", "user", {"auth_token": "token", "broker_user_id": "AB1234"})
    published = []
    monkeypatch.setattr(
        adapter, "publish_market_data", lambda topic, data: published.append((topic, data["ltp"]))
    )
    client = adapter.ws_client
    assert client is not None
    client.is_running = True
    client.connection_state = client.CONNECTED
    client.authenticated = True
    socket = Socket()
    client.wsapp = socket

    def flush():
        if adapter.batch_timer:
            adapter.batch_timer.action()

    return SimpleNamespace(
        adapter=adapter, client=client, socket=socket, flush=flush, published=published
    )


def _subscribed(feed, *symbols, mode=2):
    for symbol in symbols:
        feed.adapter.subscribe(symbol, "NFO", mode)
    feed.flush()
    feed.socket.sent.clear()


def test_a_closed_option_chain_is_dropped_in_one_message(feed):
    symbols = [f"S{n}" for n in range(100)]
    _subscribed(feed, *symbols)
    for symbol in symbols:
        assert feed.adapter.unsubscribe(symbol, "NFO", 2)["status"] == "success"
    feed.flush()
    assert feed.socket.sent == [("unsubscribe", [f"NFO:{n}" for n in range(100)])]


def test_a_scrip_dropped_and_taken_again_ends_subscribed(feed):
    _subscribed(feed, "S1")
    feed.adapter.unsubscribe("S1", "NFO", 2)
    feed.adapter.subscribe("S1", "NFO", 2)
    feed.flush()
    assert feed.socket.sent == [("unsubscribe", ["NFO:1"]), ("subscribe", ["NFO:1"])]


def test_a_scrip_taken_again_and_dropped_ends_unsubscribed(feed):
    _subscribed(feed, "S1")
    feed.adapter.unsubscribe("S1", "NFO", 2)
    feed.adapter.subscribe("S1", "NFO", 2)
    feed.adapter.unsubscribe("S1", "NFO", 2)
    feed.flush()
    assert feed.socket.sent == [("unsubscribe", ["NFO:1"])]


def test_a_scrip_another_mode_still_uses_is_kept(feed):
    _subscribed(feed, "S1")
    feed.adapter.subscribe("S1", "NFO", 3)
    feed.adapter.unsubscribe("S1", "NFO", 2)
    feed.flush()
    assert feed.socket.sent == []


def test_a_failed_unsubscribe_is_sent_again_with_what_followed_it(feed):
    _subscribed(feed, "S1")
    feed.adapter.unsubscribe("S1", "NFO", 2)
    feed.adapter.subscribe("S2", "NFO", 2)
    feed.socket.failures = 1
    feed.flush()
    assert feed.socket.sent == []
    feed.flush()
    assert feed.socket.sent == [("unsubscribe", ["NFO:1"]), ("subscribe", ["NFO:2"])]


def test_a_failed_subscribe_does_not_repeat_the_unsubscribe(feed, monkeypatch):
    _subscribed(feed, "S1")
    feed.adapter.unsubscribe("S1", "NFO", 2)
    feed.adapter.subscribe("S2", "NFO", 2)
    subscribe = feed.client.subscribe

    def fail_once(*_args):
        monkeypatch.setattr(feed.client, "subscribe", subscribe)
        raise OSError("temporary send failure")

    monkeypatch.setattr(feed.client, "subscribe", fail_once)
    feed.flush()
    feed.flush()
    assert feed.socket.sent == [("unsubscribe", ["NFO:1"]), ("subscribe", ["NFO:2"])]


def test_a_reconnect_restores_what_is_wanted_and_forgets_the_rest(feed):
    _subscribed(feed, "S1", "S2")
    feed.adapter.unsubscribe("S1", "NFO", 2)
    feed.adapter._on_open(None)
    feed.flush()
    assert feed.socket.sent == [("subscribe", ["NFO:2"])]


def test_a_tick_goes_to_every_mode_of_its_own_scrip_only(feed):
    _subscribed(feed, "S1", "S2")
    feed.adapter.subscribe("S1", "NFO", 1)
    feed.adapter.subscribe("S1", "BFO", 2)
    message = {"NFO:1": {"i_last_traded_price": 12345}, "NFO:9": {"i_last_traded_price": 1}}
    feed.client._on_message(None, json.dumps(message))
    assert feed.published == [("NFO_S1_QUOTE", 123.45), ("NFO_S1_LTP", 123.45)]


def test_no_tick_is_published_after_an_unsubscribe(feed):
    _subscribed(feed, "S1")
    feed.adapter.unsubscribe("S1", "NFO", 2)
    feed.client._on_message(None, json.dumps({"NFO:1": {"i_last_traded_price": 12345}}))
    assert feed.published == []
    assert feed.adapter._subscriptions_by_scrip == {}


class Outage:
    """A server that never lets a connection open; records the waits between tries."""

    def __init__(self, client, tries, error=None):
        self.client, self.tries, self.error = client, tries, error
        self.connections = 0
        self.waits = []
        client._build_wsapp = lambda: self
        client._shutdown_event = SimpleNamespace(
            wait=self._wait, set=lambda: None, is_set=lambda: False
        )
        client.is_running = True

    def run_forever(self, **_options):
        self.connections += 1
        if self.error:
            self.client._on_error(self, self.error)

    def _wait(self, seconds):
        self.waits.append(seconds)
        return len(self.waits) >= self.tries


def test_an_outage_is_retried_with_growing_waits_and_never_abandoned():
    client = FirstockWebSocket("user", "token")
    outage = Outage(client, tries=8, error=OSError("network down"))
    client._run_websocket()
    assert outage.waits == [5, 10, 20, 40, 60, 60, 60, 60]


def test_waits_start_over_only_once_firstock_accepts_the_login():
    client = FirstockWebSocket("user", "token")
    for _ in range(4):
        client._next_retry_delay()
    client._on_open(None)
    assert client._ping_stop_event is not None
    client._ping_stop_event.set()
    assert client._next_retry_delay() == 60
    client._on_message(None, '{"status":"success","message":"Authentication successful"}')
    assert client._next_retry_delay() == 5


def test_a_refused_login_is_not_retried():
    client = FirstockWebSocket("user", "token")
    refused = websocket.WebSocketBadStatusException("Handshake status %d %s", 401, "Unauthorized")
    outage = Outage(client, tries=8, error=refused)
    client._run_websocket()
    assert (outage.connections, outage.waits) == (1, [])


def test_an_unauthenticated_reply_stops_the_feed():
    client = FirstockWebSocket("user", "token")
    client.is_running = True
    client._on_message(None, '{"status":"failed","message":"unauthenticated"}')
    assert client.is_running is False
