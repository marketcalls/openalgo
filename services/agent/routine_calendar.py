"""Where a bot's scheduled routines fall on the days ahead, for the Automations page's calendar.

A day lists a routine's times after now, at most :data:`TIMES_SHOWN` of them,
with how many it has that day and its last, so a routine that runs every
minute is drawn as one band rather than hundreds of marks. A routine that is
off, or has made all the runs its repeat allows, has none.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from functools import cache
from typing import Any

from services.agent import routine_schedule as schedules
from services.agent import routines
from services.agent.journal import DAY_ZONE as IST

MOST_DAYS = 7
TIMES_SHOWN = 24
FURTHEST_DAYS = 366
WHEN = f"Ask for 1 to {MOST_DAYS} days from a start date, YYYY-MM-DD, within a year of today."


class CalendarRefusal(ValueError):
    """Days the calendar cannot show; the message says what it can."""


@dataclass(frozen=True)
class RoutineDay:
    """One routine's times on one IST day.

    Attributes:
        routine_id: The routine.
        day: The IST day.
        times: Its first :data:`TIMES_SHOWN` times that day after now, naive UTC.
        count: How many times it has that day after now.
        last: Its last time that day, naive UTC.
    """

    routine_id: int
    day: date
    times: list[datetime]
    count: int
    last: datetime

    def to_dict(self) -> dict[str, Any]:
        """The day as the API answers it, times as UTC ISO strings."""
        return {
            "routine_id": self.routine_id,
            "date": self.day.isoformat(),
            "times": [_iso(moment) for moment in self.times],
            "count": self.count,
            "last": _iso(self.last),
        }


def _iso(moment: datetime) -> str:
    return moment.replace(tzinfo=UTC).isoformat()


def ist_today(now_utc: datetime) -> date:
    """The IST date at ``now_utc``."""
    return now_utc.replace(tzinfo=UTC).astimezone(IST).date()


def span(start_raw: Any, days_raw: Any, now_utc: datetime) -> tuple[date, int]:
    """The first IST day and how many days were asked for, from the query's strings.

    Raises:
        CalendarRefusal: Either is not one, or the start is not within a year of today.
    """
    if not isinstance(start_raw, str) or not isinstance(days_raw, str) or not days_raw.isdigit():
        raise CalendarRefusal(WHEN)
    try:
        start = date.fromisoformat(start_raw)
    except ValueError:
        raise CalendarRefusal(WHEN) from None
    days = int(days_raw)
    today = ist_today(now_utc)
    near = today - timedelta(days=MOST_DAYS) <= start <= today + timedelta(days=FURTHEST_DAYS)
    if not 1 <= days <= MOST_DAYS or not near:
        raise CalendarRefusal(WHEN)
    return start, days


def _routine_days(
    routine: Mapping[str, Any],
    start: date,
    last: date,
    now_utc: datetime,
    trading_day: schedules.TradingDay,
) -> Iterator[RoutineDay]:
    schedule = schedules.checked(routine["schedule"])
    left = routine.get("runs_left")
    first = start if left is None else min(start, ist_today(now_utc))
    for day, times in schedules.days_of(schedule, first, last, trading_day):
        ahead = [moment for moment in times if moment > now_utc]
        if left is not None:
            ahead = ahead[: max(left, 0)]
            left -= len(ahead)
        if ahead and day >= start:
            yield RoutineDay(routine["id"], day, ahead[:TIMES_SHOWN], len(ahead), ahead[-1])
        if left is not None and left <= 0:
            return


def days_ahead(
    found: Iterable[Mapping[str, Any]], start: date, days: int, now_utc: datetime
) -> list[RoutineDay]:
    """The days from ``start`` on which each routine in ``found`` that is on has times ahead.

    A routine with a repeat counts down the runs it has left from today, so
    a day after its last run shows nothing.
    """
    trading_day = cache(routines.trading_day)
    last = start + timedelta(days=days - 1)
    return [
        day
        for routine in found
        if routine.get("trigger", "schedule") == "schedule" and routine.get("enabled")
        for day in _routine_days(routine, start, last, now_utc, trading_day)
    ]
