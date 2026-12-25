"""HDFC Sky bars built from 1-minute candles start at the session open.

HDFC Sky serves only 1-minute and daily candles; the other intraday intervals
are resampled. Binned from UTC midnight, a 30m bar on NSE started at 09:00 IST
(holding only 09:15-09:29) and a 1h bar at 08:30. They now start at 09:15 on
NSE and at 09:00 on MCX.

The quote's open/high/low/volume come from the latest daily candle, which
HDFC Sky stamps day-first; across a month boundary "31-10" sorted above
"03-11" and the quote showed the previous month's bar.

The broker calls are replaced; nothing reaches the network.
"""

from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from broker.hdfcsky.api import data as data_api
from broker.hdfcsky.api.data import BrokerData

IST = ZoneInfo("Asia/Kolkata")


def _minute_candles(day, start, count):
    """1-minute rows in HDFC Sky's shape: [o, h, l, c, v, oi, "DD-MM-YYYY HH:MM", cum_vol]."""
    first = datetime.strptime(f"{day} {start}", "%d-%m-%Y %H:%M")
    rows = []
    for i in range(count):
        stamp = (first + timedelta(minutes=i)).strftime("%d-%m-%Y %H:%M")
        rows.append([100 + i, 101 + i, 99 + i, 100.5 + i, 10, 0, stamp, 0])
    return rows


@pytest.fixture(autouse=True)
def no_pacing(module_sleep):
    module_sleep(data_api, lambda seconds: None)


def _history(monkeypatch, exchange, interval, candles):
    row = SimpleNamespace(exchange=exchange, symbol="SBIN", brsymbol="SBIN-EQ", token="3045")
    monkeypatch.setattr(BrokerData, "_lookup", lambda self, symbol, exch: row)
    monkeypatch.setattr(BrokerData, "_fetch_candles", lambda self, *args, **kwargs: candles)
    return BrokerData("token").get_history("SBIN", exchange, interval, "2026-11-30", "2026-11-30")


def _ist(stamp):
    return datetime.fromtimestamp(int(stamp), IST).strftime("%H:%M")


@pytest.mark.parametrize(
    ("interval", "first_bars"),
    [
        ("10m", ["09:15", "09:25", "09:35"]),
        ("30m", ["09:15", "09:45", "10:15"]),
        ("1h", ["09:15", "10:15"]),
    ],
)
def test_nse_bars_start_at_the_0915_open(monkeypatch, interval, first_bars):
    frame = _history(monkeypatch, "NSE", interval, _minute_candles("30-11-2026", "09:15", 90))

    assert [_ist(t) for t in frame["timestamp"]][: len(first_bars)] == first_bars


def test_the_first_nse_half_hour_holds_the_first_thirty_minutes(monkeypatch):
    frame = _history(monkeypatch, "NSE", "30m", _minute_candles("30-11-2026", "09:15", 60))

    first = frame.iloc[0]
    assert first["open"] == 100
    assert first["close"] == 100.5 + 29
    assert first["volume"] == 300


def test_mcx_bars_start_at_the_0900_open(monkeypatch):
    frame = _history(monkeypatch, "MCX", "1h", _minute_candles("30-11-2026", "09:00", 120))

    assert [_ist(t) for t in frame["timestamp"]] == ["09:00", "10:00"]


def test_one_minute_bars_are_not_resampled(monkeypatch):
    frame = _history(monkeypatch, "NSE", "1m", _minute_candles("30-11-2026", "09:15", 3))

    assert [_ist(t) for t in frame["timestamp"]] == ["09:15", "09:16", "09:17"]


def test_the_quote_uses_the_latest_day_across_a_month_boundary(monkeypatch):
    candles = [
        [500, 510, 495, 505, 1000, 0, "31-10-2026", 0],
        [520, 530, 515, 525, 2000, 0, "03-11-2026", 0],
        [506, 512, 500, 510, 1500, 0, "30-10-2026", 0],
    ]
    monkeypatch.setattr(BrokerData, "_fetch_candles", lambda self, *args, **kwargs: candles)
    row = SimpleNamespace(exchange="NSE", symbol="SBIN")

    ohlcv = BrokerData("token")._session_ohlcv(row)

    assert ohlcv == {"open": 520.0, "high": 530.0, "low": 515.0, "close": 525.0, "volume": 2000}
