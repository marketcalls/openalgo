"""Writes the fixed bars the backtest tests run on: SBIN and NIFTY daily, SBIN 5-minute.

The prices are made up, on the NSE sessions of the SDK's calendar, so a run on
them needs no broker. Run it again only to change the fixture; the tests read
the CSV files it wrote, never this script.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import openalgo.backtest as bt
import pandas as pd

HERE = Path(__file__).resolve().parent
IST = "Asia/Kolkata"


def _walk(
    rng: np.random.Generator, count: int, start: float, drift: float, vol: float
) -> np.ndarray:
    regimes = np.repeat(rng.normal(drift, drift * 4, count // 60 + 1), 60)[:count]
    return start * np.exp(np.cumsum(regimes + rng.normal(0, vol, count)))


def _candles(rng: np.random.Generator, close: np.ndarray, spread: float) -> dict[str, np.ndarray]:
    opened = np.concatenate([[close[0]], close[:-1]]) * (1 + rng.normal(0, spread / 2, len(close)))
    top = np.maximum(opened, close) * (1 + np.abs(rng.normal(0, spread, len(close))))
    bottom = np.minimum(opened, close) * (1 - np.abs(rng.normal(0, spread, len(close))))
    return {"open": opened, "high": top, "low": bottom, "close": close}


def _daily(rng: np.random.Generator, days: pd.Series, start: float, vol: float) -> pd.DataFrame:
    close = _walk(rng, len(days), start, 0.0005, vol)
    frame = pd.DataFrame(_candles(rng, close, 0.006)).round(2)
    stamps = pd.to_datetime(days.astype(str)).dt.tz_localize(IST)
    frame.insert(0, "timestamp", stamps.astype("int64") // 10**9)
    frame["volume"] = rng.integers(1_000_000, 9_000_000, len(days))
    return frame


def _five_minute(rng: np.random.Generator, days: pd.Series) -> pd.DataFrame:
    stamps = [
        pd.Timestamp(f"{day} 09:15", tz=IST) + pd.Timedelta(minutes=5 * step)
        for day in days.astype(str)
        for step in range(75)
    ]
    close = _walk(rng, len(stamps), 800.0, 0.00002, 0.0015)
    frame = pd.DataFrame(_candles(rng, close, 0.0008)).round(2)
    frame.insert(0, "timestamp", pd.DatetimeIndex(stamps).astype("int64") // 10**9)
    frame["volume"] = rng.integers(5_000, 90_000, len(stamps))
    return frame


def main() -> None:
    rng = np.random.default_rng(20261211)
    calendar = bt.calendar.default_calendar()
    days = calendar.sessions("NSE", "2018-01-01", "2025-12-31")["date"]
    _daily(rng, days, 260.0, 0.016).to_csv(HERE / "sbin_daily.csv", index=False)
    _daily(rng, days, 10_500.0, 0.009).to_csv(HERE / "nifty_daily.csv", index=False)
    recent = calendar.sessions("NSE", "2025-10-01", "2025-11-14")["date"]
    _five_minute(rng, recent).to_csv(HERE / "sbin_5m.csv", index=False)


if __name__ == "__main__":
    main()
