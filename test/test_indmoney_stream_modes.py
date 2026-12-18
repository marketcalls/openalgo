"""IndMoney market-data adapter: modes served from INDmoney's two feeds.

INDmoney streams `ltp` and `quote` only. OpenAlgo's Depth (mode 3) is served
from the quote feed, so Quote and Depth on one instrument share one broker
subscription. Ticks carry the bare token and the frame's own mode.
"""

import json
from unittest import mock

import pytest

import websocket_proxy  # noqa: F401  (import order: the streaming package and proxy import each other)
from broker.indmoney.streaming import indmoney_adapter as ia
from websocket_proxy import base_adapter

TOKENS = {
    ("NIFTY01DEC2625900CE", "NFO"): "47855",
    ("RELIANCE", "NSE"): "2885",
    ("RELBSE", "BSE"): "2885",  # same token number on another segment
}


@pytest.fixture
def adapter():
    with (
        mock.patch.object(
            base_adapter.BaseBrokerWebSocketAdapter, "_connect_to_zmq_bus", return_value=0
        ),
        mock.patch.object(
            ia.SymbolMapper,
            "get_token_from_symbol",
            side_effect=lambda s, e: {"token": TOKENS[(s, e)], "brexchange": e},
        ),
    ):
        a = ia.IndmoneyWebSocketAdapter()
        a.connected = True
        a.ws_client = mock.Mock()
        a._start_batch_timer = mock.Mock()
        a.published = []
        a.publish_market_data = lambda topic, data: a.published.append((topic, data))
        yield a


def _queued(a):
    return [(q["instrument_token"], q["mode"]) for q in a.subscription_queue]


def _frame(mode, token, data):
    return json.dumps({"mode": mode, "instrument": token, "timestamp": 1, "data": data})


QUOTE = {"open": 100, "high": 110, "low": 95, "close": 108.4, "prev_close": 99.5, "volume": 1000}


def test_depth_is_accepted_and_served_from_the_quote_feed(adapter):
    res = adapter.subscribe("NIFTY01DEC2625900CE", "NFO", mode=3)
    assert res["status"] == "success"
    assert _queued(adapter) == [("NFO:47855", "quote")]


def test_quote_and_depth_share_one_broker_subscription(adapter):
    adapter.subscribe("NIFTY01DEC2625900CE", "NFO", mode=2)
    adapter.subscribe("NIFTY01DEC2625900CE", "NFO", mode=3)
    assert _queued(adapter) == [("NFO:47855", "quote")]


def test_quote_frame_is_published_once_at_the_highest_mode(adapter):
    adapter.subscribe("NIFTY01DEC2625900CE", "NFO", mode=2)
    adapter.subscribe("NIFTY01DEC2625900CE", "NFO", mode=3)
    adapter._on_data(None, _frame("quote", "47855", QUOTE))
    assert [t for t, _ in adapter.published] == ["NFO_NIFTY01DEC2625900CE_DEPTH"]
    data = adapter.published[0][1]
    assert data["ltp"] == 108.4  # the quote frame's close is the last price
    assert data["close"] == 99.5  # OpenAlgo's stream close is the previous close


def test_ltp_and_depth_on_one_symbol_each_get_their_frames(adapter):
    adapter.subscribe("NIFTY01DEC2625900CE", "NFO", mode=1)
    adapter.subscribe("NIFTY01DEC2625900CE", "NFO", mode=3)
    adapter._on_data(None, _frame("ltp", "47855", {"ltp": 108.5}))
    adapter._on_data(None, _frame("quote", "47855", QUOTE))
    assert [t for t, _ in adapter.published] == [
        "NFO_NIFTY01DEC2625900CE_LTP",
        "NFO_NIFTY01DEC2625900CE_DEPTH",
    ]


def test_unsubscribing_depth_keeps_the_quote_feed_quote_still_uses(adapter):
    adapter.subscribe("NIFTY01DEC2625900CE", "NFO", mode=2)
    adapter.subscribe("NIFTY01DEC2625900CE", "NFO", mode=3)
    adapter.unsubscribe("NIFTY01DEC2625900CE", "NFO", mode=3)
    adapter.ws_client.unsubscribe.assert_not_called()
    assert _queued(adapter) == [("NFO:47855", "quote")]

    adapter._on_data(None, _frame("quote", "47855", QUOTE))
    assert [t for t, _ in adapter.published] == ["NFO_NIFTY01DEC2625900CE_QUOTE"]


def test_unsubscribing_the_last_mode_drops_the_feed(adapter):
    adapter.subscribe("RELIANCE", "NSE", mode=1)  # keeps the adapter connected
    adapter.subscribe("NIFTY01DEC2625900CE", "NFO", mode=3)
    adapter.unsubscribe("NIFTY01DEC2625900CE", "NFO", mode=3)
    adapter.ws_client.unsubscribe.assert_called_once_with(instruments=["NFO:47855"], mode="quote")


def test_reconnect_resubscribes_a_shared_feed_once(adapter):
    adapter.subscribe("NIFTY01DEC2625900CE", "NFO", mode=2)
    adapter.subscribe("NIFTY01DEC2625900CE", "NFO", mode=3)
    adapter._on_open(None)
    adapter.ws_client.subscribe.assert_called_once_with(instruments=["NFO:47855"], mode="quote")


def test_same_token_on_two_exchanges_is_still_dropped(adapter):
    adapter.subscribe("RELIANCE", "NSE", mode=2)
    adapter.subscribe("RELBSE", "BSE", mode=2)
    adapter._on_data(None, _frame("quote", "2885", QUOTE))
    assert adapter.published == []
