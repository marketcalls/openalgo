"""Minute, hour and daily candles from Firstock's /timePriceSeries.

What Firstock sends, seen on live replies in December 2026, and what is done
with it so that a chart can draw it:

- each interval has a longest date range, and a wider request is refused;
- a daily candle is stamped at IST midnight, which is the day before in UTC;
- today's daily candle is missing until the day is over;
- a day on which a contract did not trade has a close but zero open, high, low;
- a volume is the change in the day's running total, which falls back in the
  closing session, so some minutes carry a negative volume;
- a few candles start before the session opens or at its close;
- on a special session that opens off the interval's clock (Muhurat 2026,
  14:20), each candle comes twice, the copy starting a few minutes later.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Iterator
from datetime import date, datetime, timedelta
from typing import Any

import pandas as pd

from broker.firstock.api.seconds_history import (
    COLUMNS,
    IST,
    REQUEST_SPACING_SECONDS,
    SendWindow,
    error_detail,
    session_window,
)
from utils.logging import get_logger

logger = get_logger(__name__)

DAILY = "D"

# OpenAlgo interval -> (Firstock interval, longest range in days, candle seconds).
# Each range is a day inside the limit Firstock names when it refuses a request:
# 2mi, 10mi and 30mi already refuse the full number of days.
INTERVALS: dict[str, tuple[str, int, int]] = {
    "1m": ("1mi", 30, 60),
    "2m": ("2mi", 30, 120),
    "3m": ("3mi", 61, 180),
    "5m": ("5mi", 99, 300),
    "10m": ("10mi", 99, 600),
    "15m": ("15mi", 199, 900),
    "30m": ("30mi", 199, 1800),
    "1h": ("1hr", 399, 3600),
    "2h": ("2hr", 399, 7200),
    "3h": ("3hr", 399, 10800),
    DAILY: ("1d", 1999, 86400),
}

PRICES = ("open", "high", "low", "close")
# A daily candle carries its IST date at midnight UTC, as every broker here does.
IST_OFFSET_SECONDS = 19800

Candle = dict[str, Any]


class CandleHistoryError(Exception):
    """Firstock did not return the candles that were asked for."""


def _ranges(start: date, end: date, days: int) -> Iterator[tuple[date, date]]:
    while start <= end:
        stop = min(start + timedelta(days=days - 1), end)
        yield start, stop
        start = stop + timedelta(days=1)


def _has_no_candles(response: dict[str, Any]) -> bool:
    """Whether a failed reply only means the range holds no trading.

    An intraday range made of closed days is answered with Firstock's own
    database error rather than an empty list.
    """
    field, message = error_detail(response)
    return field == "internal" and "$facet" in message


def _number(value: object) -> float:
    try:
        return float(value)  # type: ignore[arg-type]  # any JSON value; a bad one raises
    except (TypeError, ValueError):
        return math.nan


def _count(value: object) -> int:
    number = _number(value)
    return int(number) if math.isfinite(number) and number > 0 else 0


def _candle(row: Candle, daily: bool) -> Candle | None:
    """One candle, or None when it has no price for part of it."""
    prices = {key: _number(row.get(key)) for key in PRICES}
    if not all(math.isfinite(price) and price > 0 for price in prices.values()):
        return None
    return {
        "timestamp": int(row["epochTime"]) + (IST_OFFSET_SECONDS if daily else 0),
        "open": prices["open"],
        "high": max(prices.values()),
        "low": min(prices.values()),
        "close": prices["close"],
        "volume": _count(row.get("volume")),
        "oi": _count(row.get("oi")),
    }


def _without_copies(candles: list[Candle], seconds: int) -> list[Candle]:
    """Drop a candle that repeats the one it starts inside of."""
    kept: list[Candle] = []
    for candle in candles:
        if kept:
            last = kept[-1]
            overlaps = candle["timestamp"] < last["timestamp"] + seconds
            if overlaps and all(candle[key] == last[key] for key in PRICES):
                continue
        kept.append(candle)
    return kept


def _merge_into(target: Candle, later: Candle) -> None:
    target["high"] = max(target["high"], later["high"])
    target["low"] = min(target["low"], later["low"])
    target["close"] = later["close"]
    target["volume"] += later["volume"]
    target["oi"] = later["oi"]


def fit_to_session(candles: list[Candle], exchange: str, seconds: int) -> list[Candle]:
    """Keep every candle inside the session the market calendar gives its day.

    The chart builds 45m and 4h from shorter candles by session and refuses the
    whole history over one candle outside it. A candle that runs across the
    open is moved to the open, one that ends before it is left out, and one at
    or after the close is added to the day's last candle, because it holds
    trades. A day the calendar does not cover is passed on as received.

    Args:
        candles: Candles in time order.
        exchange: Firstock's exchange code (NSE, BSE, NFO or BFO).
        seconds: Length of one candle.

    Returns:
        The candles in time order.
    """
    windows: dict[date, tuple[datetime, datetime] | None] = {}
    fitted: list[Candle] = []
    last_day: date | None = None
    for candle in _without_copies(candles, seconds):
        day = datetime.fromtimestamp(candle["timestamp"], IST).date()
        if day not in windows:
            windows[day] = session_window(day, exchange)
        window = windows[day]
        if window is not None:
            opens, closes = (int(edge.timestamp()) for edge in window)
            if candle["timestamp"] + seconds <= opens:
                continue
            candle["timestamp"] = max(candle["timestamp"], opens)
            if candle["timestamp"] >= closes:
                if last_day == day:
                    _merge_into(fitted[-1], candle)
                continue
        fitted.append(candle)
        last_day = day
    return fitted


def _today_from_quote(quote: Candle, today: date) -> Candle | None:
    row = {
        **{key: quote.get(key) for key in ("open", "high", "low", "volume", "oi")},
        "close": quote.get("ltp"),
        "epochTime": int(datetime(today.year, today.month, today.day, tzinfo=IST).timestamp()),
    }
    return _candle(row, daily=True)


def _add_today(candles: list[Candle], exchange: str, get_quote: Callable[[], Candle]) -> None:
    """Add today's daily candle from the live quote while Firstock has none.

    Only once today's session has opened: before that, and on a holiday, the
    quote still holds the previous day's prices.
    """
    now = datetime.now(IST)
    session = session_window(now.date(), exchange)
    if session is None or now < session[0]:
        return
    try:
        today = _today_from_quote(get_quote(), now.date())
    except Exception:
        # The finished days are complete without it.
        logger.exception("Firstock quote for today's daily candle could not be read")
        return
    if today and (not candles or candles[-1]["timestamp"] < today["timestamp"]):
        candles.append(today)


def fetch_candles(
    send: SendWindow,
    exchange: str,
    interval: str,
    start: date,
    end: date,
    get_quote: Callable[[], Candle],
) -> pd.DataFrame:
    """Candles between two dates, inclusive.

    Args:
        send: Sends one range to Firstock and returns the decoded reply.
        exchange: Firstock's exchange code (NSE, BSE, NFO or BFO).
        interval: A key of INTERVALS.
        start: First date wanted.
        end: Last date wanted.
        get_quote: Returns the live quote, read for today's daily candle.

    Returns:
        Candles in time order; empty when there was no trading in the range.

    Raises:
        CandleHistoryError: A request failed, so the candles are incomplete.
    """
    broker_interval, longest_range, seconds = INTERVALS[interval]
    daily = interval == DAILY
    today = datetime.now(IST).date()
    by_time: dict[int, Candle] = {}
    for index, (first, last) in enumerate(_ranges(start, min(end, today), longest_range)):
        if index:
            time.sleep(REQUEST_SPACING_SECONDS)
        response = send(
            broker_interval,
            f"00:00:00 {first:%d-%m-%Y}",
            f"{'00:00:00' if daily else '23:59:59'} {last:%d-%m-%Y}",
        )
        if response.get("status") != "success":
            if _has_no_candles(response):
                continue
            reason = error_detail(response)[1] or "no reason was given"
            # A range left out would show as a gap that looks like real history.
            raise CandleHistoryError(f"Firstock did not return {interval} candles: {reason}")
        try:
            for row in response.get("data") or []:
                candle = _candle(row, daily)
                if candle:
                    by_time[candle["timestamp"]] = candle
        except (KeyError, TypeError, ValueError) as error:
            raise CandleHistoryError(
                f"Firstock sent {interval} candles OpenAlgo could not read. Try again in a moment."
            ) from error

    candles = [by_time[stamp] for stamp in sorted(by_time)]
    if not daily:
        candles = fit_to_session(candles, exchange, seconds)
    elif start <= today <= end:
        _add_today(candles, exchange, get_quote)
    return pd.DataFrame(candles, columns=COLUMNS)
