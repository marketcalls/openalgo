"""TradeSmart intraday history must never carry a candle the chart rejects.

TPSeries reports NSE closing-session bars with negative volume (BHEL 1m
30-11-2026 15:20 intv=-6,740,114), and /trading refused the whole series with
"History contains an invalid candle".
"""

import pandas as pd

from broker.tradesmart.api.data import _repair_candles


def _frame(rows):
    return pd.DataFrame(rows, columns=["timestamp", "open", "high", "low", "close", "volume", "oi"])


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


def test_wick_widened_to_cover_open_and_close():
    df = _frame([[1, 100.0, 99.0, 98.0, 101.0, 10, 0]])
    out = _repair_candles(df, "NSE", "BHEL", "1m")
    assert out.loc[0, "high"] == 101.0
    assert out.loc[0, "low"] == 98.0


def test_row_missing_a_price_is_dropped():
    df = _frame([[1, 100.0, 101.0, 99.0, None, 10, 0], [2, 100.0, 101.0, 99.0, 100.5, 10, 0]])
    out = _repair_candles(df, "NSE", "BHEL", "1m")
    assert list(out["timestamp"]) == [2]


def test_clean_frame_is_unchanged():
    df = _frame([[1, 100.0, 101.0, 99.0, 100.5, 10, 0]])
    pd.testing.assert_frame_equal(_repair_candles(df, "NSE", "BHEL", "1m"), df)
