"""The price a chart of one instrument is coloured against, and its last sessions.

A line, area or baseline chart is green at or above its reference and red
below it. The price chart, the ``history`` read a view draws and the instrument
card's intraday strip all take the reference from :func:`reference_close`, so
two charts of one instrument never disagree about the day's return:

* intraday, the close of the session before the chart's last one, read as one
  daily candle;
* daily and longer, the first bar's close;
* when the previous close cannot be read, the first bar's close, with a notice
  saying so.

The previous session's close is kept per instrument, session and source, so a
page of views on one symbol costs one daily read rather than one per chart.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any, TypeVar

from agno.exceptions import RetryAgentRun

from services import history_service
from services.agent.tools.base import as_number
from services.agent.tools.market import IST, candle_columns, chart_bars
from utils.thread_safe_cache import LockedTTLCache

__all__ = [
    "FALLBACK_NOTICE",
    "REFERENCE_FIRST_BAR",
    "REFERENCE_PREVIOUS_CLOSE",
    "DailyReader",
    "forget_previous_closes",
    "is_intraday",
    "last_sessions",
    "reference_close",
    "session_of",
]

REFERENCE_PREVIOUS_CLOSE = "previous_close"
REFERENCE_FIRST_BAR = "first_bar"
FALLBACK_NOTICE = (
    "The previous session's close could not be read, so the line is coloured against the "
    "first bar's close instead of the day's return."
)

#: An intraday interval: seconds, minutes or hours, such as ``5m`` or ``1h``.
_INTRADAY = re.compile(r"\d+[smh]")
#: Calendar days searched back for the session before a chart's last one.
_PREVIOUS_SESSION_DAYS = 10
#: A previous session's close does not change once that session has ended.
_PREVIOUS_CLOSE_TTL_S = 6 * 3600.0

_previous_closes: LockedTTLCache = LockedTTLCache(maxsize=512, ttl=_PREVIOUS_CLOSE_TTL_S)

Item = TypeVar("Item")


def forget_previous_closes() -> None:
    """Drop every kept previous-session close."""
    _previous_closes.clear()


def is_intraday(interval: str) -> bool:
    """Whether ``interval`` is seconds, minutes or hours."""
    return bool(_INTRADAY.fullmatch(interval))


def session_of(seconds: Any) -> date | None:
    """The IST trading date of a bar time in UTC epoch seconds, or None when unusable."""
    number = as_number(seconds)
    if number is None:
        return None
    try:
        return datetime.fromtimestamp(number, IST).date()
    except (OSError, OverflowError, ValueError):
        return None


def last_sessions(
    items: Sequence[Item], count: int, seconds_of: Callable[[Item], Any]
) -> list[Item]:
    """The items of the last ``count`` IST sessions among them, in their order.

    Args:
        items: Bars or candle rows, oldest first.
        count: How many sessions to keep, at least one.
        seconds_of: The UTC epoch seconds of one item.

    Returns:
        The kept items. One whose time is unusable belongs to no session and
        is dropped.
    """
    days = [session_of(seconds_of(item)) for item in items]
    kept = sorted({day for day in days if day is not None})[-count:]
    return [item for item, day in zip(items, days, strict=True) if day is not None and day in kept]


@dataclass(frozen=True)
class DailyReader:
    """Reads one instrument's daily candles through a toolkit's own service call.

    Attributes:
        call: The toolkit's ``service_call``.
        symbol: The OpenAlgo symbol.
        exchange: Its exchange.
        source: ``api`` or ``db``, as the chart's own candles were read.
        daily: The broker's spelling of the daily interval.
    """

    call: Callable[..., Any]
    symbol: str
    exchange: str
    source: str
    daily: str = "D"

    def close_before(self, day: date) -> float | None:
        """The close of the last session before ``day``, or None when it cannot be read."""
        key = (self.symbol, self.exchange, day.isoformat(), self.source)
        kept = _previous_closes.get(key)
        if kept is not None:
            return float(kept)
        try:
            response = self.call(
                history_service.get_history,
                symbol=self.symbol,
                exchange=self.exchange,
                interval=self.daily,
                start_date=(day - timedelta(days=_PREVIOUS_SESSION_DAYS)).isoformat(),
                end_date=(day - timedelta(days=1)).isoformat(),
                source=self.source,
            )
        except RetryAgentRun:
            return None
        rows = response.get("data") if isinstance(response, Mapping) else response
        records = (
            [row for row in rows if isinstance(row, Mapping)] if isinstance(rows, list) else []
        )
        bars = chart_bars(records, candle_columns(records[0]) if records else {})
        earlier = [
            bar for bar in bars if (when := session_of(bar["time"])) is not None and when < day
        ]
        if not earlier:
            return None
        close = float(earlier[-1]["close"])
        _previous_closes[key] = close
        return close


def reference_close(
    reader: DailyReader, interval: str, bars: Sequence[Mapping[str, Any]], notices: list[str]
) -> tuple[float, str]:
    """The price a chart's line, area or baseline is coloured against.

    Args:
        reader: Reads the instrument's daily candles.
        interval: The chart's interval.
        bars: The chart's bars, oldest first, each with ``time`` and ``close``;
            at least one.
        notices: Appended to when the previous close cannot be read.

    Returns:
        The reference price, and :data:`REFERENCE_PREVIOUS_CLOSE` or
        :data:`REFERENCE_FIRST_BAR`.
    """
    first = float(bars[0]["close"])
    last_day = session_of(bars[-1]["time"])
    if not is_intraday(interval) or last_day is None:
        return first, REFERENCE_FIRST_BAR
    previous = reader.close_before(last_day)
    if previous is not None:
        return previous, REFERENCE_PREVIOUS_CLOSE
    notices.append(FALLBACK_NOTICE)
    return first, REFERENCE_FIRST_BAR
