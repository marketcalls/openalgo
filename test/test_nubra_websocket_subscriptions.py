"""Nubra websocket: an unlisted symbol is refused, and an unsubscribe cancels a queued subscribe."""

import pytest

import websocket_proxy  # noqa: F401  (loads the adapters in the order the app does)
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
