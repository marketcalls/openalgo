"""When a routine runs: its schedule, checked, and the times it comes due.

Every time is IST, the exchanges' clock; times are stored and compared as
naive UTC. A schedule is one of three kinds:

- ``once``: one day and time;
- ``daily``: a time on chosen weekdays;
- ``interval``: every so many minutes from one time to another, on chosen
  weekdays.

``trading_days`` keeps the daily and interval kinds to the days NSE trades,
which the caller answers for, so this module stays plain arithmetic.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from services.agent.journal import DAY_ZONE as IST

KINDS = ("once", "daily", "interval")
WEEKDAYS = "12345"
EVERY_DAY = "1234567"
MIN_EVERY = 5
MAX_EVERY = 720
#: How far back a due time is looked for; a routine later than this is missed anyway.
LOOKBACK_DAYS = 8
#: How far ahead the next time is looked for.
LOOKAHEAD_DAYS = 400

_DAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_CLOCK = re.compile(r"^(\d{1,2}):(\d{2})$")
_DAY_AND_CLOCK = re.compile(r"^(\d{4}-\d{2}-\d{2})[ T](\d{1,2}):(\d{2})$")

TradingDay = Callable[[date], bool]


class ScheduleRefusal(ValueError):
    """The schedule cannot be one; the message says why."""


@dataclass(frozen=True)
class Schedule:
    kind: str
    #: ``HH:MM``; for ``once``, ``YYYY-MM-DD HH:MM``; for ``interval``, its first time.
    at: str
    #: ISO weekdays, ``1`` Monday to ``7`` Sunday, for ``daily`` and ``interval``.
    days: str = WEEKDAYS
    every_minutes: int = 0
    #: ``interval``'s last time, ``HH:MM``.
    until: str = ""
    trading_days: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "at": self.at,
            "days": self.days,
            "every_minutes": self.every_minutes,
            "until": self.until,
            "trading_days": self.trading_days,
        }


def _clock(raw: str, field: str) -> time:
    match = _CLOCK.match(raw)
    if not match or int(match[1]) > 23 or int(match[2]) > 59:
        raise ScheduleRefusal(f"{field} is a time, HH:MM, in IST.")
    return time(int(match[1]), int(match[2]))


def _day_and_clock(raw: str) -> datetime:
    match = _DAY_AND_CLOCK.match(raw)
    if not match:
        raise ScheduleRefusal("A one-time routine's at is YYYY-MM-DD HH:MM, in IST.")
    try:
        day = date.fromisoformat(match[1])
    except ValueError:
        raise ScheduleRefusal(f"{match[1]} is not a day.") from None
    return datetime.combine(day, _clock(f"{match[2]}:{match[3]}", "at"))


def _days(raw: Any) -> str:
    text = "".join(sorted(set(str(raw or ""))))
    if not text:
        raise ScheduleRefusal("Choose at least one day.")
    if any(day not in EVERY_DAY for day in text):
        raise ScheduleRefusal("days are weekday numbers, 1 for Monday to 7 for Sunday.")
    return text


def checked(raw: Mapping[str, Any]) -> Schedule:
    """``raw`` as a schedule.

    Raises:
        ScheduleRefusal: A field is missing or out of range; the message
            names it.
    """
    kind = str(raw.get("kind") or "").strip().lower()
    if kind not in KINDS:
        raise ScheduleRefusal("kind is once, daily or interval.")
    at = " ".join(str(raw.get("at") or "").split())
    trading_days = bool(raw.get("trading_days"))
    if kind == "once":
        moment = _day_and_clock(at)
        return Schedule(kind, f"{moment:%Y-%m-%d %H:%M}", days="")
    start = _clock(at, "at")
    days = _days(WEEKDAYS if raw.get("days") is None else raw.get("days"))
    if kind == "daily":
        return Schedule(kind, f"{start:%H:%M}", days, trading_days=trading_days)
    try:
        every = int(raw.get("every_minutes") or 0)
    except (TypeError, ValueError):
        every = 0
    if not MIN_EVERY <= every <= MAX_EVERY:
        raise ScheduleRefusal(f"every_minutes is {MIN_EVERY} to {MAX_EVERY}.")
    end = _clock(str(raw.get("until") or "").strip(), "until")
    if end <= start:
        raise ScheduleRefusal("until is later in the day than at.")
    return Schedule(kind, f"{start:%H:%M}", days, every, f"{end:%H:%M}", trading_days=trading_days)


def _utc(local: datetime) -> datetime:
    return local.replace(tzinfo=IST).astimezone(UTC).replace(tzinfo=None)


def _ist_day(when_utc: datetime) -> date:
    return when_utc.replace(tzinfo=UTC).astimezone(IST).date()


def _once_at(schedule: Schedule) -> datetime:
    return datetime.strptime(schedule.at, "%Y-%m-%d %H:%M")


def _times_on(schedule: Schedule, day: date, trading_day: TradingDay) -> list[datetime]:
    """The schedule's times on one IST day, as naive UTC, earliest first."""
    if schedule.kind == "once":
        moment = _once_at(schedule)
        return [_utc(moment)] if moment.date() == day else []
    if str(day.isoweekday()) not in schedule.days:
        return []
    if schedule.trading_days and not trading_day(day):
        return []
    start = datetime.combine(day, _clock(schedule.at, "at"))
    if schedule.kind == "daily":
        return [_utc(start)]
    end = datetime.combine(day, _clock(schedule.until, "until"))
    step = timedelta(minutes=schedule.every_minutes)
    count = int((end - start) / step) + 1
    return [_utc(start + step * index) for index in range(count)]


def latest_due(
    schedule: Schedule, now_utc: datetime, since_utc: datetime, trading_day: TradingDay
) -> datetime | None:
    """The newest time after ``since_utc`` and no later than ``now_utc``, or None.

    A repeating schedule looks back :data:`LOOKBACK_DAYS` at most; a one-time
    schedule's single time is found however long ago it was.
    """
    if schedule.kind == "once":
        moment = _utc(_once_at(schedule))
        return moment if since_utc < moment <= now_utc else None
    floor = max(since_utc, now_utc - timedelta(days=LOOKBACK_DAYS))
    day = _ist_day(now_utc)
    while day >= _ist_day(floor):
        for moment in reversed(_times_on(schedule, day, trading_day)):
            if floor < moment <= now_utc:
                return moment
        day -= timedelta(days=1)
    return None


def upcoming(
    schedule: Schedule, after_utc: datetime, trading_day: TradingDay, count: int = 1
) -> list[datetime]:
    """The next ``count`` times after ``after_utc``."""
    found: list[datetime] = []
    day = _ist_day(after_utc)
    for _ in range(LOOKAHEAD_DAYS):
        found.extend(m for m in _times_on(schedule, day, trading_day) if m > after_utc)
        if len(found) >= count or (schedule.kind == "once" and day.isoformat() > schedule.at):
            break
        day += timedelta(days=1)
    return found[:count]


def _day_list(days: str) -> str:
    if days == EVERY_DAY:
        return "every day"
    if days == WEEKDAYS:
        return "weekdays"
    return ", ".join(_DAY_NAMES[int(day) - 1] for day in days)


def describe(schedule: Schedule) -> str:
    """The schedule in words: ``Weekdays at 09:20 IST, on trading days``."""
    if schedule.kind == "once":
        moment = datetime.strptime(schedule.at, "%Y-%m-%d %H:%M")
        return f"Once, at {moment:%H:%M} IST on {moment:%a} {moment.day} {moment:%b %Y}"
    days = _day_list(schedule.days)
    if schedule.kind == "daily":
        text = f"{days[0].upper()}{days[1:]} at {schedule.at} IST"
    else:
        text = (
            f"Every {schedule.every_minutes} minutes from {schedule.at} to {schedule.until} "
            f"IST, {days}"
        )
    return f"{text}, on trading days" if schedule.trading_days else text
