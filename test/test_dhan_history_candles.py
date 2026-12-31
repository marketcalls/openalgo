"""Dhan history candles the charts can draw (issue #2805).

One candle whose high/low excludes its own open or close makes the chart refuse
the whole series, so get_history must not return any.
"""

from datetime import datetime

import pandas as pd
import pytest

from broker.dhan.api import data as dhan_data

DAY = 86400
# 2024-07-18 and 2024-07-19, 00:00 IST, as Dhan stamps daily candles.
JUL_18 = 1721241000
JUL_19 = JUL_18 + DAY


def _response(rows):
    keys = ("timestamp", "open", "high", "low", "close", "volume")
    return {key: [row[i] for row in rows] for i, key in enumerate(keys)} | {
        "open_interest": [0] * len(rows)
    }


@pytest.fixture
def history(monkeypatch):
    """get_history with Dhan's answers replaced; returns a caller."""

    def call(rows, start="2024-07-18", end="2024-07-19", quote=None, interval="D"):
        broker = dhan_data.BrokerData("token")
        monkeypatch.setattr(dhan_data, "get_token", lambda symbol, exchange: "123")
        monkeypatch.setattr(dhan_data, "get_api_response", lambda *a, **k: _response(rows))
        monkeypatch.setattr(broker, "_get_instrument_type", lambda exchange, symbol: "FUTCOM")
        monkeypatch.setattr(broker, "_adjust_dates", lambda s, e: (s, e))
        monkeypatch.setattr(broker, "_is_trading_day", lambda day: True)
        monkeypatch.setattr(broker, "get_quotes", lambda symbol, exchange: quote or {})
        return broker.get_history("CRUDEOIL19JAN27FUT", "MCX", interval, start, end)

    return call


def _assert_drawable(df):
    assert (df["high"] >= df[["open", "low", "close"]].max(axis=1)).all()
    assert (df["low"] <= df[["open", "high", "close"]].min(axis=1)).all()


def test_the_wick_is_widened_to_a_close_outside_it(history):
    """The candles that broke the CRUDEOIL and NIFTY futures charts."""
    df = history(
        [
            (JUL_18, 25570.0, 25580.0, 25286.1, 25635.8, 100),
            (JUL_19, 6899.0, 6928.0, 6712.0, 6702.0, 4637),
        ]
    )
    _assert_drawable(df)
    assert df["high"].tolist() == [25635.8, 6928.0]
    assert df["low"].tolist() == [25286.1, 6702.0]
    assert df["open"].tolist() == [25570.0, 6899.0]
    assert df["close"].tolist() == [25635.8, 6702.0]
    assert df["volume"].tolist() == [100, 4637]


def test_good_candles_are_unchanged(history):
    df = history([(JUL_18, 10.0, 12.0, 9.0, 11.0, 5), (JUL_19, 11.0, 11.0, 11.0, 11.0, 0)])
    assert df[["open", "high", "low", "close", "volume"]].values.tolist() == [
        [10.0, 12.0, 9.0, 11.0, 5],
        [11.0, 11.0, 11.0, 11.0, 0],
    ]


@pytest.mark.parametrize("missing", [0, None])
def test_a_candle_without_a_price_is_left_out_not_drawn_to_zero(history, missing):
    df = history([(JUL_18, missing, 12.0, 9.0, 11.0, 5), (JUL_19, 11.0, 12.0, 10.0, 11.5, 7)])
    assert df["open"].tolist() == [11.0]
    assert df.index.tolist() == [0]


def test_an_untraded_contract_gets_no_candle_for_today(history):
    """Its quote has a last price but no open, high or low."""
    today = datetime.now().strftime("%Y-%m-%d")
    quote = {"ltp": 94.3, "open": 0, "high": 0, "low": 0, "volume": 0, "oi": 0}
    df = history([(JUL_19, 90.0, 95.0, 89.0, 94.3, 7)], end=today, quote=quote)
    assert len(df) == 1
    _assert_drawable(df)


def test_todays_candle_is_kept_when_the_contract_traded(history):
    today = datetime.now().strftime("%Y-%m-%d")
    quote = {"ltp": 96.0, "open": 94.0, "high": 95.5, "low": 93.0, "volume": 9, "oi": 1}
    df = history([(JUL_19, 90.0, 95.0, 89.0, 94.3, 7)], end=today, quote=quote)
    assert df.iloc[-1][["open", "high", "low", "close"]].tolist() == [94.0, 96.0, 93.0, 96.0]


def test_a_price_below_zero_is_a_price():
    df = pd.DataFrame(
        [{"timestamp": 1, "open": 5.0, "high": 6.0, "low": -1.0, "close": -3.0, "volume": 1}]
    )
    out = dhan_data._repair_candles(df, "CRUDEOIL20APR20FUT", "MCX", "D")
    assert out[["high", "low"]].values.tolist() == [[6.0, -3.0]]


def test_no_candles_stay_no_candles(history):
    df = history([])
    assert df.empty
    assert "timestamp" in df.columns
