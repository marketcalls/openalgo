"""Seconds candles from Firstock's /timePriceSeries.

Firstock's rules for seconds intervals (its 1-second historical data PDF,
December 2026) differ from every other interval:

- only the last two market days are served, and an older start is refused with
  a 400 on ``startTime``;
- a ``1s`` request may span at most 1000 candles of market time.

The cap is documented for ``1s`` alone. It is applied to every seconds
interval, because a request inside it is valid either way and a full day of
the longer ones still takes only a few requests.

A second with no trade comes back as a copy of the candle before it, volume
included. It is passed on as received: a real candle can equal the one before
it, so the copies cannot be told apart from trades.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd

from database.market_calendar_db import get_effective_session_window
from utils.logging import get_logger

logger = get_logger(__name__)

IST = ZoneInfo("Asia/Kolkata")
TIME_FORMAT = "%H:%M:%S %d-%m-%Y"
MAX_CANDLES_PER_REQUEST = 1000
# Firstock allows 3 historical requests a second.
REQUEST_SPACING_SECONDS = 0.35

# OpenAlgo interval -> (Firstock interval, candle length in seconds)
SECONDS_INTERVALS: dict[str, tuple[str, int]] = {
    "1s": ("1s", 1),
    "5s": ("5s", 5),
    "15s": ("15s", 15),
    "30s": ("30s", 30),
}

COLUMNS = ["timestamp", "open", "high", "low", "close", "volume", "oi"]

# Sends one window (Firstock interval, startTime, endTime) and returns the reply.
SendWindow = Callable[[str, str, str], dict[str, Any]]


class SecondsHistoryError(Exception):
    """Firstock did not return the seconds candles that were asked for."""


def session_window(day: date, exchange: str) -> tuple[datetime, datetime] | None:
    """The exchange's session on ``day`` in IST, or None when it is closed."""
    window = get_effective_session_window(day, exchange)
    if window is None:
        return None
    start = datetime.fromtimestamp(window["start_ms"] / 1000, IST)
    end = datetime.fromtimestamp(window["end_ms"] / 1000, IST)
    return start, end


def _windows(start: datetime, end: datetime, seconds: int) -> Iterator[tuple[str, str]]:
    """Split a session into requests of at most MAX_CANDLES_PER_REQUEST candles.

    ``end`` is exclusive here and Firstock's endTime is inclusive, so each
    window stops one second short of the next.
    """
    span = timedelta(seconds=seconds * MAX_CANDLES_PER_REQUEST)
    while start < end:
        stop = min(start + span, end)
        yield start.strftime(TIME_FORMAT), (stop - timedelta(seconds=1)).strftime(TIME_FORMAT)
        start = stop


def error_detail(response: dict[str, Any]) -> tuple[str, str]:
    """The (field, message) Firstock named in a failed reply."""
    error = response.get("error")
    if isinstance(error, dict):
        return str(error.get("field") or ""), str(error.get("message") or "")
    return "", str(error or response.get("message") or "")


def _is_too_old(response: dict[str, Any]) -> bool:
    field, message = error_detail(response)
    return field == "startTime" and "market days" in message.lower()


def _candle(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "timestamp": int(row["epochTime"]),
        "open": float(row["open"]),
        "high": float(row["high"]),
        "low": float(row["low"]),
        "close": float(row["close"]),
        # Falls below zero in the closing session, as on the minute candles.
        "volume": max(int(row["volume"]), 0),
        "oi": int(row.get("oi") or 0),
    }


def _fetch_day(
    send: SendWindow, interval: str, session: tuple[datetime, datetime]
) -> list[dict[str, Any]] | None:
    """One day's candles, or None when the day is older than Firstock serves."""
    broker_interval, seconds = SECONDS_INTERVALS[interval]
    candles: list[dict[str, Any]] = []
    for start_time, end_time in _windows(*session, seconds):
        response = send(broker_interval, start_time, end_time)
        if response.get("status") != "success":
            if _is_too_old(response):
                return None
            reason = error_detail(response)[1] or "no reason was given"
            # A day with a hole in it would look complete on a chart.
            raise SecondsHistoryError(f"Firstock did not return {interval} candles: {reason}")
        try:
            candles.extend(_candle(row) for row in response.get("data") or [])
        except (KeyError, TypeError, ValueError) as error:
            raise SecondsHistoryError(
                f"Firstock sent {interval} candles OpenAlgo could not read. Try again in a moment."
            ) from error
        time.sleep(REQUEST_SPACING_SECONDS)
    return candles


def fetch_seconds_history(
    send: SendWindow, exchange: str, interval: str, start: date, end: date
) -> pd.DataFrame:
    """Seconds candles between two dates, inclusive.

    Days are read newest first and the walk ends at the first one Firstock
    calls too old, so its own answer decides how far back the data goes.

    Args:
        send: Sends one window to Firstock and returns the decoded reply.
        exchange: Firstock's exchange code (NSE, BSE, NFO or BFO).
        interval: A key of SECONDS_INTERVALS.
        start: First date wanted.
        end: Last date wanted.

    Returns:
        Candles in time order; empty when Firstock keeps none for these dates.

    Raises:
        SecondsHistoryError: A request failed, so the candles are incomplete.
    """
    now = datetime.now(IST).replace(microsecond=0)
    day = min(end, now.date())
    candles: list[dict[str, Any]] = []
    while day >= start:
        session = session_window(day, exchange)
        if session is not None:
            opens, closes = session
            fetched = _fetch_day(send, interval, (opens, min(closes, now)))
            if fetched is None:
                logger.info(f"Firstock keeps no {interval} candles for {day} or earlier")
                break
            candles.extend(fetched)
        day -= timedelta(days=1)

    frame = pd.DataFrame(candles, columns=COLUMNS)
    return frame.drop_duplicates(subset=["timestamp"]).sort_values("timestamp", ignore_index=True)
