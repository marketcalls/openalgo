"""Nubra quotes: prev_close is never left 0 by the feed that answered first."""

import pytest

import broker.nubra.api.data as nubra_data


def quote(**over):
    base = {
        "bid": 0,
        "ask": 0,
        "open": 0,
        "high": 0,
        "low": 0,
        "ltp": 25952.3,
        "prev_close": 0,
        "volume": 0,
        "oi": 0,
    }
    return {**base, **over}


class FakeSocket:
    """Records subscriptions and serves a cached quote per (exchange, symbol)."""

    is_connected = True

    def __init__(self, quotes):
        self.quotes = quotes
        self.subscribed = []
        self.unsubscribed = []

    def subscribe_ohlcv(self, symbols, interval, exchange="NSE"):
        self.subscribed.append("ohlcv")
        return True

    def subscribe_index(self, symbols, exchange="NSE"):
        self.subscribed.append("index")
        return True

    def unsubscribe_ohlcv(self, symbols, interval, exchange="NSE"):
        self.unsubscribed.append("ohlcv")

    def unsubscribe_index(self, symbols, exchange="NSE"):
        self.unsubscribed.append("index")

    def get_quote(self, exchange, symbol):
        return self.quotes.get((exchange, symbol))


@pytest.fixture
def data(monkeypatch):
    monkeypatch.setattr(nubra_data, "get_br_symbol", lambda symbol, exchange: symbol)
    return nubra_data.BrokerData("token")


def test_a_future_answered_by_the_orderbook_feed_gets_its_prev_close_from_rest(data, monkeypatch):
    monkeypatch.setattr(data, "_get_quotes_via_websocket", lambda s, e: quote(bid=25955.0))
    monkeypatch.setattr(data, "_get_quotes_via_rest", lambda s, e: quote(prev_close=26016.7))

    result = data.get_quotes("NIFTY29DEC26FUT", "NFO")

    assert result["prev_close"] == 26016.7
    assert result["bid"] == 25955.0


def test_a_prev_close_the_feed_already_sent_is_not_read_again(data, monkeypatch):
    monkeypatch.setattr(data, "_get_quotes_via_websocket", lambda s, e: quote(prev_close=26016.7))

    def refuse(symbol, exchange):
        raise AssertionError("REST must not be called when prev_close is present")

    monkeypatch.setattr(data, "_get_quotes_via_rest", refuse)

    assert data.get_quotes("NIFTY29DEC26FUT", "NFO")["prev_close"] == 26016.7


def test_a_failed_rest_read_keeps_the_quote_and_leaves_prev_close_zero(data, monkeypatch):
    monkeypatch.setattr(data, "_get_quotes_via_websocket", lambda s, e: quote())

    def broken(symbol, exchange):
        raise RuntimeError("orderbook unavailable")

    monkeypatch.setattr(data, "_get_quotes_via_rest", broken)

    result = data.get_quotes("NIFTY29DEC26FUT", "NFO")

    assert result["ltp"] == 25952.3
    assert result["prev_close"] == 0


def test_an_expired_session_is_not_hidden_by_the_prev_close_read(data, monkeypatch):
    monkeypatch.setattr(data, "_get_quotes_via_websocket", lambda s, e: quote())

    def expired(symbol, exchange):
        raise nubra_data.NubraSessionExpired("expired")

    monkeypatch.setattr(data, "_get_quotes_via_rest", expired)

    with pytest.raises(nubra_data.NubraSessionExpired):
        data.get_quotes("NIFTY29DEC26FUT", "NFO")


def test_an_index_never_reads_rest_for_its_prev_close(data, monkeypatch):
    monkeypatch.setattr(data, "_get_quotes_via_websocket", lambda s, e: quote())

    def refuse(symbol, exchange):
        raise AssertionError("an index has no REST quote")

    monkeypatch.setattr(data, "_get_quotes_via_rest", refuse)

    assert data.get_quotes("NIFTY", "NSE_INDEX")["prev_close"] == 0


def test_an_index_request_also_holds_the_index_feed_for_its_prev_close(data, monkeypatch):
    # The candle feed alone carries no previous close, so an index asked for
    # through it alone always answered 0.
    socket = FakeSocket({("NSE", "NIFTY"): quote(open=25855.25, prev_close=25921.8)})
    monkeypatch.setattr(data, "get_websocket", lambda force_new=False: socket)
    monkeypatch.setattr(nubra_data, "_wait_for_feed", lambda ready, seconds: ready())

    result = data._get_quotes_via_websocket("NIFTY", "NSE_INDEX")

    assert socket.subscribed == ["ohlcv", "index"]
    assert sorted(socket.unsubscribed) == ["index", "ohlcv"]
    assert result["prev_close"] == 25921.8
    assert result["open"] == 25855.25
