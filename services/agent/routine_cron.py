"""A routine's cron line: five fields, read in IST, checked and matched against a day.

``minute hour day-of-month month day-of-week``, as in a crontab. Each field is
``*``, a number, a range ``a-b``, a step ``*/n``, ``a-b/n`` or ``a/n``, or a
comma list of those. Months take ``JAN`` to ``DEC`` and weekdays ``SUN`` to
``SAT`` as well as numbers, where ``0`` and ``7`` are both Sunday. ``L`` in the
day of the month, alone or in its list, is the month's last day, whatever its
length. As in a crontab, when both the day of the month and the weekday are
restricted a day that matches either runs. Seconds, years, ``W``, ``#`` and
``@`` macros are refused, so the finest step is one minute.
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date, time

FIELDS = ("minute", "hour", "day of the month", "month", "weekday")
EXAMPLE = "0 8 * * MON-FRI"
ALL_MINUTES = frozenset(range(60))
ALL_HOURS = frozenset(range(24))
ALL_MONTH_DAYS = frozenset(range(1, 32))
ALL_MONTHS = frozenset(range(1, 13))
ALL_WEEKDAYS = frozenset(range(1, 8))
#: The most days each month has, February's in a leap year.
_LONGEST_MONTH = (31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)
_BOUNDS = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 7))
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_WEEKDAYS = ("sun", "mon", "tue", "wed", "thu", "fri", "sat")
_FIELD_TEXT = re.compile(r"^[A-Za-z0-9*,/-]+$")
_ITEM = re.compile(r"^(?P<span>\*|[a-z0-9]+(?:-[a-z0-9]+)?)(?:/(?P<step>\d+))?$")
_MONTH_DAY = 2
_LAST_DAY = "l"


class CronRefusal(ValueError):
    """The text is not a cron line this platform runs; the message says what is."""


@dataclass(frozen=True)
class CronRule:
    """A checked cron line, as the sets of values each field allows.

    Attributes:
        text: The line as stored: five fields, single spaces, names upper case.
        minutes: Minutes of the hour, 0 to 59.
        hours: Hours of the day, 0 to 23.
        month_days: Days of the month, 1 to 31.
        months: Months, 1 to 12.
        weekdays: ISO weekdays, 1 Monday to 7 Sunday.
        any_month_day: Whether the day-of-month field starts with ``*``.
        any_weekday: Whether the weekday field starts with ``*``.
        last_day: Whether the day-of-month field holds ``L``, the month's last day.

    As in a crontab, a day matches both day fields when either starts with
    ``*`` (``*/2`` included), and either of them otherwise.
    """

    text: str
    minutes: frozenset[int]
    hours: frozenset[int]
    month_days: frozenset[int]
    months: frozenset[int]
    weekdays: frozenset[int]
    any_month_day: bool
    any_weekday: bool
    last_day: bool = False

    @property
    def both_days(self) -> bool:
        """Whether a day must match the day of the month and the weekday, not either."""
        return self.any_month_day or self.any_weekday

    def runs_on(self, day: date) -> bool:
        """Whether the rule has times on ``day``."""
        if day.month not in self.months:
            return False
        last = calendar.monthrange(day.year, day.month)[1]
        by_date = day.day in self.month_days or (self.last_day and day.day == last)
        by_weekday = day.isoweekday() in self.weekdays
        if self.both_days:
            return by_date and by_weekday
        return by_date or by_weekday

    def days_in(self, month: int) -> list[int]:
        """The days of the month the rule names that ``month`` has in some year, earliest first."""
        return sorted(day for day in self.month_days if day <= _LONGEST_MONTH[month - 1])

    def has_a_day(self) -> bool:
        """Whether some date, in some year, matches the rule; 31 February never does.

        Every month has every weekday, and every date falls on every weekday in
        some year, 29 February included, so only the months and days of the
        month the rule allows can leave it no date.
        """
        if not self.both_days or (self.last_day and self.months):
            return True
        return any(
            day <= _LONGEST_MONTH[month - 1] for month in self.months for day in self.month_days
        )

    def times(self) -> list[time]:
        """The rule's times on a day it runs, earliest first."""
        return [
            time(hour, minute) for hour in sorted(self.hours) for minute in sorted(self.minutes)
        ]


def looks_like_cron(text: str) -> bool:
    """Whether ``text`` has the shape of a cron line, before its fields are checked.

    Five fields of cron characters, the minute and hour numbers or ``*``; or
    three to seven such fields with a ``*`` among them, so a line with a field
    too many or too few is refused as a cron line rather than as words.
    """
    fields = text.split()
    if not 3 <= len(fields) <= 7 or not all(_FIELD_TEXT.match(field) for field in fields):
        return False
    if not all(re.match(r"^[0-9*]", field) for field in fields[:2]):
        return False
    return len(fields) == len(FIELDS) or "*" in text


def _value(raw: str, index: int) -> int:
    names = _MONTHS if index == 3 else _WEEKDAYS if index == 4 else ()
    if raw in names:
        return names.index(raw) + (1 if index == 3 else 0)
    if not raw.isdigit():
        raise CronRefusal(
            f"{raw.upper()} is not a {FIELDS[index]} in a cron line such as {EXAMPLE}."
        )
    low, high = _BOUNDS[index]
    value = int(raw)
    if not low <= value <= high:
        raise CronRefusal(
            f"The {FIELDS[index]} of a cron line is {low} to {high}, so {value} is not one."
        )
    return value


def _item(raw: str, index: int) -> set[int]:
    match = _ITEM.match(raw)
    if match is None:
        raise CronRefusal(
            f"{raw.upper()} is not a {FIELDS[index]} in a cron line such as {EXAMPLE}: "
            "use numbers, ranges like 1-5, steps like */15 and lists like 1,15."
        )
    low, high = _BOUNDS[index]
    span, step_text = match["span"], match["step"]
    step = int(step_text) if step_text else 1
    if step < 1:
        raise CronRefusal(f"A step in a cron line is at least 1, so /{step_text} is not one.")
    if span == "*":
        first, last = low, high
    elif "-" in span:
        start, end = span.split("-")
        first, last = _value(start, index), _value(end, index)
        if last < first:
            raise CronRefusal(
                f"A range in a cron line goes from low to high, so {raw.upper()} is not one."
            )
    else:
        first = _value(span, index)
        last = high if step_text else first
    return set(range(first, last + 1, step))


def _field(raw: str, index: int) -> frozenset[int]:
    values: set[int] = set()
    for item in raw.split(","):
        if index != _MONTH_DAY or item != _LAST_DAY:
            values |= _item(item, index)
    return frozenset(values)


def parse(text: str) -> CronRule:
    """``text`` as a cron rule.

    Raises:
        CronRefusal: It is not five fields, or a field is out of range; the
            message names the field and says what is accepted.
    """
    fields = text.strip().lower().split()
    if len(fields) != len(FIELDS):
        raise CronRefusal(
            f"A cron line has five fields, minute hour day month weekday, such as {EXAMPLE}."
        )
    minutes, hours, month_days, months, weekdays = (
        _field(raw, index) for index, raw in enumerate(fields)
    )
    return CronRule(
        text=" ".join(field.upper() for field in fields),
        minutes=minutes,
        hours=hours,
        month_days=month_days,
        months=months,
        weekdays=frozenset(7 if day in (0, 7) else day for day in weekdays),
        any_month_day=fields[2].startswith("*"),
        any_weekday=fields[4].startswith("*"),
        last_day=_LAST_DAY in fields[_MONTH_DAY].split(","),
    )
