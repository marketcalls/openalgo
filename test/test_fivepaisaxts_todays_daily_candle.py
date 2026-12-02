"""5paisa XTS daily history gets today's candle from the live quote.

XTS daily history holds finished days only, so during the session a daily
chart ended at yesterday and live ticks had no candle to move. get_history
now adds today's candle from the 1502 quote, but only when the quote's last
trade is from today: a weekend, holiday or mock-session day gets none.
"""

import json
from datetime import UTC, datetime, timedelta, timezone

import pytest

from broker.fivepaisaxts.api import data as fp_data

IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 12, 2, 11, 0, tzinfo=IST)  # a Wednesday, market open
XTS_EPOCH = 315513000  # 1980-01-01 00:00 IST as Unix time

# Daily candles are stamped at 00:00 UTC of their date.
YESTERDAY = int(datetime(2026, 12, 1, tzinfo=UTC).timestamp())
TODAY = int(datetime(2026, 12, 2, tzinfo=UTC).timestamp())


class _FrozenDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz) if tz else NOW.replace(tzinfo=None)


def _quote(last_trade):
    touchline = {
        "Open": 1362.1,
        "High": 1365.0,
        "Low": 1338.4,
        "LastTradedPrice": 1342.2,
        "TotalTradedQuantity": 3114806,
        "LastTradedTime": int(last_trade.timestamp()) - XTS_EPOCH,
    }
    return {"type": "success", "result": {"listQuotes": [json.dumps({"Touchline": touchline})]}}


@pytest.fixture
def xts(monkeypatch):
    """A 5paisa XTS whose daily history ends yesterday; records each endpoint asked."""
    calls = []
    state = {"last_trade": NOW - timedelta(seconds=5)}

    def fake_api(endpoint, auth, method="GET", payload="", feed_token=None, params=None):
        calls.append(endpoint.split("?")[0])
        if endpoint.startswith("/instruments/quotes"):
            return _quote(state["last_trade"])
        return {
            "type": "success",
            "result": {"dataReponse": f"{YESTERDAY}|1350|1370|1345|1360.5|5000000|0|"},
        }

    class _Row:
        token = "2885"

    class _Query:
        def filter(self, *args):
            return self

        def first(self):
            return _Row()

    class _Session:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def query(self, model):
            return _Query()

    monkeypatch.setattr(fp_data, "datetime", _FrozenDatetime)
    monkeypatch.setattr(fp_data, "get_api_response", fake_api)
    monkeypatch.setattr(fp_data, "get_br_symbol", lambda symbol, exchange: "RELIANCE")
    monkeypatch.setattr(fp_data, "db_session", lambda: _Session())
    state["calls"] = calls
    return state


def _daily(start, end):
    return fp_data.BrokerData("auth", feed_token="T").get_history(
        "RELIANCE", "NSE", "D", start, end
    )


def test_a_daily_chart_during_the_session_ends_with_todays_candle_from_the_quote(xts):
    df = _daily("2026-12-01", "2026-12-02")

    assert list(df["timestamp"]) == [YESTERDAY, TODAY]
    today = df.iloc[-1]
    assert (today["open"], today["high"], today["low"], today["close"]) == (
        1362.1,
        1365.0,
        1338.4,
        1342.2,
    )
    assert today["volume"] == 3114806


def test_no_candle_for_today_when_the_last_trade_is_from_an_earlier_day(xts):
    """A holiday or a weekend: the quote still shows the last session's trade."""
    xts["last_trade"] = NOW - timedelta(days=1)

    df = _daily("2026-12-01", "2026-12-02")

    assert list(df["timestamp"]) == [YESTERDAY]


def test_history_that_ends_before_today_asks_for_no_quote(xts):
    df = _daily("2026-11-30", "2026-12-01")

    assert list(df["timestamp"]) == [YESTERDAY]
    assert "/instruments/quotes" not in xts["calls"]
