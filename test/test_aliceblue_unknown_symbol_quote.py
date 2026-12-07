"""AliceBlue quotes and depth refuse an unknown symbol before touching the feed.

get_token returns None for a symbol the master contract does not hold, and
normalizing None gave the string "None", which passed the missing-token check.
The quote was then subscribed as token "None", waited out its timeout, forced
a fresh shared WebSocket and retried before failing with "No quote data
received" instead of "Token not found". No socket is opened here.
"""

import pytest

data_mod = pytest.importorskip("broker.aliceblue.api.data")


@pytest.fixture
def broker(monkeypatch):
    monkeypatch.setattr(data_mod, "get_token", lambda symbol, exchange: None)
    monkeypatch.setattr(data_mod, "get_br_symbol", lambda symbol, exchange: None)
    feed_calls = []

    def no_feed(*args, **kwargs):
        feed_calls.append(args)
        raise AssertionError("an unknown symbol reached the WebSocket feed")

    instance = data_mod.BrokerData.__new__(data_mod.BrokerData)
    instance.session_id = "jwt-session-1"
    monkeypatch.setattr(instance, "get_websocket", no_feed, raising=False)
    monkeypatch.setattr(instance, "_try_fetch_quote_via_ws", no_feed, raising=False)
    instance.feed_calls = feed_calls
    return instance


def test_quotes_for_an_unknown_symbol_say_the_token_was_not_found(broker):
    with pytest.raises(Exception, match="Token not found for NOSUCH on NSE"):
        broker.get_quotes("NOSUCH", "NSE")

    assert broker.feed_calls == []


def test_depth_for_an_unknown_symbol_says_the_token_was_not_found(broker):
    with pytest.raises(Exception, match="Token not found for NOSUCH on NSE"):
        broker.get_depth("NOSUCH", "NSE")

    assert broker.feed_calls == []
