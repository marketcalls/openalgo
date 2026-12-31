"""The IST trading sessions a run of candles covers, and keeping the last few.

A chart, a history read and the instrument card's intraday strip all keep
"the last N sessions" the same way: by the IST date of each bar, whatever the
calendar did between them, so the last week of dates with one session is the
latest session that traded even on a Monday before the open.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from services.agent.tools.base import as_number, invalid_argument

__all__ = ["MAX_SESSIONS", "last_sessions", "session_count", "session_of"]

#: Most trading sessions ``sessions`` may keep.
MAX_SESSIONS = 60

_IST = ZoneInfo("Asia/Kolkata")


def session_count(sessions: Any) -> int | None:
    """``sessions`` as a tool was given it, checked to 1 to :data:`MAX_SESSIONS`.

    Returns:
        The count, or None when it was left out.
    """
    if sessions is None:
        return None
    number = as_number(sessions)
    if number is None or not number.is_integer() or not 1 <= number <= MAX_SESSIONS:
        invalid_argument(
            "sessions",
            f"{sessions!r} is not a whole number between 1 and {MAX_SESSIONS}.",
            "Pass an integer in that range, or leave it out to keep the whole range.",
        )
    return int(number)


def session_of(seconds: Any) -> date | None:
    """The IST trading date of a bar time in UTC epoch seconds, or None when unusable."""
    number = as_number(seconds)
    if number is None:
        return None
    try:
        return datetime.fromtimestamp(number, _IST).date()
    except (OSError, OverflowError, ValueError):
        return None


def last_sessions[Item](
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
    kept = set(sorted({day for day in days if day is not None})[-count:])
    return [item for item, day in zip(items, days, strict=True) if day is not None and day in kept]
