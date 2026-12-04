"""TradeSmart intraday history must never carry a candle the chart rejects.

TPSeries reports NSE closing-session bars with negative volume (BHEL 1m
30-11-2026 15:20 intv=-6,740,114), and /trading refused the whole series
with "History contains an invalid candle".
"""

import json
import math
from unittest import mock

import pandas as pd

from broker.tradesmart.api import data as tradesmart_data
from broker.tradesmart.api.data import BrokerData, _repair_candles


def _frame(rows):
    return pd.DataFrame(rows, columns=["timestamp", "open", "high", "low", "close", "volume", "oi"])


def _history_from(rows):
    """Run get_history over TPSeries rows, with the broker and the master faked."""
    reply = mock.Mock(text=json.dumps(rows))
    with (
        mock.patch.object(tradesmart_data, "post", return_value=reply),
        mock.patch.object(tradesmart_data, "get_br_symbol", return_value="BHEL-EQ"),
        mock.patch.object(tradesmart_data, "get_token", return_value="438"),
        mock.patch.object(tradesmart_data, "resolve_uid", return_value="<USER_ID>"),
        mock.patch.object(tradesmart_data, "apply_rate_limit"),
    ):
        return BrokerData("<TOKEN>").get_history("BHEL", "NSE", "1m", "2026-11-30", "2026-11-30")


def _bar(time, **fields):
    row = {"stat": "Ok", "time": f"30-11-2026 {time}:00"}
    row.update(fields)
    return row


def test_negative_volume_is_zeroed_and_prices_kept():
    df = _frame(
        [
            [1796032140, 431.5, 432.0, 431.4, 431.8, 1200, 0],
            [1796032200, 431.8, 431.8, 431.8, 431.8, -6740114, 0],
            [1796032320, 431.8, 431.8, 431.8, 431.8, -707, 0],
        ]
    )
    out = _repair_candles(df, "NSE", "BHEL", "1m")
    assert list(out["volume"]) == [1200, 0, 0]
    assert list(out["close"]) == [431.8, 431.8, 431.8]
    assert len(out) == 3


def test_wick_widened_on_both_sides_to_cover_open_and_close():
    df = _frame([[1, 97.0, 99.0, 98.0, 101.0, 10, 0]])
    out = _repair_candles(df, "NSE", "BHEL", "1m")
    assert out.loc[0, "high"] == 101.0
    assert out.loc[0, "low"] == 97.0


def test_row_missing_a_price_is_dropped():
    df = _frame([[1, 100.0, 101.0, 99.0, None, 10, 0], [2, 100.0, 101.0, 99.0, 100.5, 10, 0]])
    out = _repair_candles(df, "NSE", "BHEL", "1m")
    assert list(out["timestamp"]) == [2]


def test_infinite_price_drops_the_row_and_infinite_volume_reads_zero():
    df = _frame(
        [
            [1, math.inf, 101.0, 99.0, 100.5, 10, 0],
            [2, 100.0, 101.0, 99.0, 100.5, math.inf, 0],
            [3, 100.0, 101.0, 99.0, 100.5, math.nan, 0],
        ]
    )
    out = _repair_candles(df, "NSE", "BHEL", "1m")
    assert list(out["timestamp"]) == [2, 3]
    assert list(out["volume"]) == [0, 0]


def test_clean_frame_is_unchanged():
    df = _frame([[1, 100.0, 101.0, 99.0, 100.5, 10, 0]])
    pd.testing.assert_frame_equal(_repair_candles(df, "NSE", "BHEL", "1m"), df)


def test_history_drops_a_bar_tpseries_sent_without_a_price():
    df = _history_from(
        [
            _bar("09:15", into="100", inth="101", intl="99", intc="100.5", intv="10"),
            _bar("09:16", inth="101", intl="99", intc="100.5", intv="10"),
        ]
    )
    assert len(df) == 1
    assert df.iloc[0]["open"] == 100.0
    assert (df[["open", "high", "low", "close"]] > 0).all().all()


def test_history_survives_non_finite_fields_from_tpseries():
    df = _history_from(
        [
            _bar("09:15", into="100", inth="101", intl="99", intc="100.5", intv="10"),
            _bar("09:16", into="inf", inth="101", intl="99", intc="100.5", intv="10"),
            _bar("09:17", into="100", inth="101", intl="99", intc="100.5", intv="inf"),
            _bar("15:20", into="431.8", inth="431.8", intl="431.8", intc="431.8", intv="-6740114"),
        ]
    )
    assert len(df) == 3
    assert list(df["volume"]) == [10, 0, 0]
    assert df[["open", "high", "low", "close"]].map(math.isfinite).all().all()


def test_history_drops_a_bar_with_a_null_price():
    df = _history_from(
        [
            _bar("09:15", into="100", inth="101", intl="99", intc="100.5", intv="10"),
            _bar("09:16", into=None, inth="101", intl="99", intc="100.5", intv=None),
        ]
    )
    assert len(df) == 1
    assert df.iloc[0]["open"] == 100.0


def test_today_candle_left_out_when_the_quote_lacks_a_price():
    quote = {"open": 100.0, "high": 101.0, "low": 99.0, "ltp": 100.5, "volume": 1200}
    assert tradesmart_data._today_candle(quote, 7) == {
        "timestamp": 7,
        "open": 100.0,
        "high": 101.0,
        "low": 99.0,
        "close": 100.5,
        "volume": 1200,
        "oi": 0,
    }
    for missing in ("open", "high", "low", "ltp"):
        assert tradesmart_data._today_candle({**quote, missing: 0.0}, 7) is None
        assert tradesmart_data._today_candle({**quote, missing: None}, 7) is None
    assert tradesmart_data._today_candle({**quote, "low": math.inf}, 7) is None
