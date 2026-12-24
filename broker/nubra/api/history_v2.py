"""Candles from Nubra's Market Data V2 timeseries API.

What the service does beyond its documentation was measured on 23 December
2026: 1 minute candles reach back at least a year and daily ones to 2015, a
request may hold 180 days of 1 minute candles, and 1 second candles exist for
about the last week, at most one hour of them in a request.
"""

import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pandas as pd

from broker.nubra.api.market_data_v2 import (
    TIMESERIES_ENDPOINT,
    Instrument,
    NubraMarketDataError,
    Post,
    checked,
)

#: A day's session as (open, close) epoch seconds, or None when there is none.
Session = Callable[[date], tuple[int, int] | None]
Window = tuple[datetime, datetime]

PRICE_FIELDS = ["openPrice", "highPrice", "lowPrice", "closePrice"]
COLUMNS = ["close", "high", "low", "open", "timestamp", "volume", "oi"]

#: Days of candles asked for in one request, by OpenAlgo interval. The answer
#: must be ready within Nubra's 10 seconds; daily and longer fit in one request.
WINDOW_DAYS = {
    "1m": 60,
    "2m": 60,
    "3m": 60,
    "5m": 180,
    "15m": 365,
    "30m": 365,
    "1h": 365,
    "D": 10_000,
    "W": 10_000,
    "M": 10_000,
}

#: Nubra accepts 60 history requests a minute. A longer run is paced to one a
#: second; a shorter one is sent at once and leaves room for other charts.
UNPACED_REQUESTS = 25

#: A 1 second history stops after this many sessions in a row without a candle:
#: Nubra keeps about five, and a year of them would be over 1,700 requests.
EMPTY_SESSIONS_BEFORE_STOP = 5


def split_range(interval: str, start: date, end: date, session: Session) -> list[Window]:
    """Split the days from start to end, both included, into one window per request."""
    now = datetime.now(UTC)
    if interval == "1s":
        return _session_hours(start, end, session, now)
    windows: list[Window] = []
    # No session falls on both sides of midnight UTC, which is 05:30 IST.
    at = datetime(start.year, start.month, start.day, tzinfo=UTC)
    stop = datetime(end.year, end.month, end.day, tzinfo=UTC) + timedelta(days=1)
    while at < min(stop, now):
        until = min(at + timedelta(days=WINDOW_DAYS[interval]), stop)
        windows.append((at, until))
        at = until
    return windows


def _session_hours(start: date, end: date, session: Session, now: datetime) -> list[Window]:
    """One-hour windows over each day's session, the most 1 second data a request holds."""
    windows: list[Window] = []
    day = start
    while day <= end:
        hours = session(day)
        day += timedelta(days=1)
        if hours is None:
            continue
        at, close = (datetime.fromtimestamp(epoch, UTC) for epoch in hours)
        while at < min(close, now):
            until = min(at + timedelta(hours=1), close)
            windows.append((at, until))
            at = until
    return windows


def read_candles(
    post: Post, instrument: Instrument, interval: str, resolution: str, windows: list[Window]
) -> pd.DataFrame:
    """Read the candles of every window, prices in rupees and timestamps in epoch seconds.

    A window that cannot be read fails the whole history, because a gap in it
    looks like a time without trades.
    """
    is_index = instrument.ref_id is None
    fields = PRICE_FIELDS if is_index else [*PRICE_FIELDS, "bucketVolumeQuantity"]
    # Open interest is asked for on its own: together with prices Nubra adds
    # candles without trades and changes the open and low of some that traded
    # (GOLDM 5m on 21-12-2026 at 09:00). A 1 second history leaves it out,
    # because it would double requests that are already one an hour.
    has_oi = instrument.exchange in ("NFO", "BFO", "MCX") and interval != "1s"
    parts = [fields, ["openInterest"]] if has_oi else [fields]
    paced = len(windows) * len(parts) > UNPACED_REQUESTS

    prices: dict[int, list[Any]] = {}
    open_interest: dict[int, int] = {}
    empty_days: set[date] = set()
    # Newest first, so that a 1 second history can stop where Nubra's data ends.
    for number, window in enumerate(reversed(windows)):
        for part, wanted in enumerate(parts):
            if paced and (number or part):
                time.sleep(1.0)
            rows = _read_window(post, instrument, resolution, window, wanted)
            if wanted is fields:
                prices.update((stamp // 10**9, values) for stamp, *values in rows)
                if rows:
                    empty_days.clear()
                else:
                    empty_days.add(window[0].date())
            else:
                open_interest.update((stamp // 10**9, int(oi or 0)) for stamp, oi in rows)
        if interval == "1s" and len(empty_days) > EMPTY_SESSIONS_BEFORE_STOP:
            break
    return _to_frame(prices, open_interest)


def _read_window(
    post: Post, instrument: Instrument, resolution: str, window: Window, fields: list[str]
) -> list[list[Any]]:
    """One request's rows, each a candle start in nanoseconds and the fields' values."""
    body: dict[str, Any] = {
        "resolution": resolution,
        "fields": fields,
        "startTime": window[0].isoformat(),
        # Nubra includes a candle that starts at the end time, which for daily
        # candles would be the day after the last one asked for.
        "endTime": (window[1] - timedelta(seconds=1)).isoformat(),
    }
    if instrument.ref_id is not None:
        body["refIds"] = [instrument.ref_id]
    else:
        body["exchange"] = instrument.nubra_exchange
        body["type"] = instrument.index_type
        body["tickers"] = list(instrument.tickers)
    series = checked(post(TIMESERIES_ENDPOINT, body)).get("series") or []
    known = {s.get("ticker"): s for s in series if not s.get("error")}
    if not known:
        reason = next((s["error"] for s in series if s.get("error")), "it sent no answer")
        raise NubraMarketDataError(
            f"Nubra has no history for {instrument.symbol} on {instrument.exchange}: {reason}. "
            "Download the master contract again if the symbol is still traded."
        )
    # An index may be asked for by two names; its own name comes first.
    name = next((t for t in instrument.tickers if t in known), next(iter(known)))
    return known[name].get("values") or []


def _to_frame(prices: dict[int, list[Any]], open_interest: dict[int, int]) -> pd.DataFrame:
    """The candles in OpenAlgo's columns, oldest first."""
    rows = []
    for stamp in sorted(prices):
        opened, high, low, close, *volume = prices[stamp]
        if not (opened and high and low and close):
            continue
        # Nubra's V1 volume could be negative, and the chart refuses a history
        # that holds one such candle, so the volume is 0 and the prices stay.
        traded = max(int((volume[0] if volume else 0) or 0), 0)
        rows.append(
            {
                "close": close / 100,
                "high": high / 100,
                "low": low / 100,
                "open": opened / 100,
                "timestamp": stamp,
                "volume": traded,
                "oi": open_interest.get(stamp, 0),
            }
        )
    return pd.DataFrame(rows, columns=COLUMNS)
