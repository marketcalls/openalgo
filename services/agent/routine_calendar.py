"""Where a bot's scheduled routines fall on the days ahead, for the Automations page's calendar.

A day lists a routine's times after now, at most :data:`TIMES_SHOWN` of them,
with how many it has that day and its last, so a routine that runs every
minute is drawn as one band rather than hundreds of marks. The times past its
daily limit on AI runs (today, the limit less the runs already counted) are
given apart, as skipped, and do not count down a repeat. A routine that is
off, or has made all the runs its repeat allows, has none.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from functools import cache
from typing import Any

from services.agent import routine_limits, routines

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
        times: The first :data:`TIMES_SHOWN` of its runs that day after now, naive UTC.
        count: How many runs it starts that day after now.
        last: The last of those, or None when it starts none.
        skipped: Its times that day after now that come past its daily limit
            on AI runs, naive UTC, in order.
    """

    routine_id: int
    day: date
    times: list[datetime]
    count: int
    last: datetime | None
    skipped: list[datetime]

    @classmethod
    def of(cls, routine_id: int, runs: routines.DayRuns) -> RoutineDay:
        """The calendar's day for a routine's runs that day."""
        starting = runs.starting
        return cls(
            routine_id,
            runs.day,
            starting[:TIMES_SHOWN],
            len(starting),
            starting[-1] if starting else None,
            runs.skipped,
        )

    def to_dict(self) -> dict[str, Any]:
        """The day as the API answers it, times as UTC ISO strings."""
        return {
            "routine_id": self.routine_id,
            "date": self.day.isoformat(),
            "times": [_iso(moment) for moment in self.times],
            "count": self.count,
            "last": _iso(self.last),
            "skipped": len(self.skipped),
            "skipped_from": _iso(self.skipped[0] if self.skipped else None),
            "skipped_until": _iso(self.skipped[-1] if self.skipped else None),
        }


def _iso(moment: datetime | None) -> str | None:
    return None if moment is None else moment.replace(tzinfo=UTC).isoformat()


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
    today = routines.ist_today(now_utc)
    near = today - timedelta(days=MOST_DAYS) <= start <= today + timedelta(days=FURTHEST_DAYS)
    if not 1 <= days <= MOST_DAYS or not near:
        raise CalendarRefusal(WHEN)
    return start, days


def days_ahead(
    found: Iterable[Mapping[str, Any]], start: date, days: int, now_utc: datetime
) -> list[RoutineDay]:
    """The days from ``start`` on which each routine in ``found`` that is on has times ahead.

    A routine with a repeat counts down the runs it has left from today, so
    a day after its last run shows nothing.
    """
    open_on = cache(routines.trading_day)
    last = start + timedelta(days=days - 1)
    today = routines.ist_today(now_utc)
    shown: list[RoutineDay] = []
    for routine in found:
        if routine.get("trigger", "schedule") != "schedule" or not routine.get("enabled"):
            continue
        left = routine.get("runs_left")
        for runs in routines.run_days(
            routine,
            today if left is not None else max(start, today),
            last,
            now_utc,
            left=left,
            used_today=_counted_today(routine["id"], now_utc),
            open_on=open_on,
        ):
            if runs.day >= start:
                shown.append(RoutineDay.of(routine["id"], runs))
    return shown


def _counted_today(routine_id: int, now_utc: datetime) -> Callable[[], int]:
    """The AI runs counted against today, read once when first asked; none when unread."""
    return cache(lambda: routine_limits.runs_today(routine_id, now_utc) or 0)
