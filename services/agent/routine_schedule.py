"""When a routine runs: its schedule, checked, and the times it comes due.

Every time is IST, the exchanges' clock; times are stored and compared as
naive UTC. A schedule is one of four kinds:

- ``once``: one day and time;
- ``daily``: a time on chosen weekdays;
- ``interval``: every so many minutes from one time to another, on chosen
  weekdays;
- ``cron``: a cron line (``routine_cron``), read in IST.

``trading_days`` keeps the recurring kinds to the days NSE trades, which the
caller answers for, so this module stays plain arithmetic. ``repeat`` stops a
recurring schedule after that many runs; the routine keeps the count.

:func:`parsed` is the one way a schedule comes in: the structured form, or
what a trader typed (a phrase, a cron line or a day and time, read by
``routine_phrases``).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from services.agent import routine_cron, routine_phrases
from services.agent.journal import DAY_ZONE as IST

KINDS = ("once", "daily", "interval", "cron")
WEEKDAYS = "12345"
EVERY_DAY = "1234567"
MIN_EVERY = 1
MAX_EVERY = 720
MAX_REPEAT = 1000
#: The longest schedule in words a trader may type.
TEXT_CHARS = 200
#: How far back a due time is looked for; a routine later than this is missed anyway.
LOOKBACK_DAYS = 8
#: How far ahead the next time is looked for: eight years, as 29 February can be.
LOOKAHEAD_DAYS = 8 * 366
UNREADABLE = (
    "That is not a schedule OpenAlgo reads: try 'every 15m', 'every minute from 9:15 to "
    "15:30 on trading days', 'weekdays at 9:15', 'every monday 9am', 'in 30m', "
    "'2026-12-15 09:15' or a cron line such as '0 8 * * MON-FRI', all in IST."
)

_DAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_MONTH_NAMES = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
#: The most times or dates a cron line's description lists before it shows the line instead.
_FEW = 4
_CLOCK = re.compile(r"^(\d{1,2}):(\d{2})$")
_DAY_AND_CLOCK = re.compile(r"^(\d{4}-\d{2}-\d{2})[ T](\d{1,2}):(\d{2})$")

TradingDay = Callable[[date], bool]


class ScheduleRefusal(ValueError):
    """The schedule cannot be one; the message says why."""


@dataclass(frozen=True)
class Schedule:
    kind: str
    #: ``HH:MM``; for ``once``, ``YYYY-MM-DD HH:MM``; for ``interval``, its first time; empty for ``cron``.
    at: str
    #: ISO weekdays, ``1`` Monday to ``7`` Sunday, for ``daily`` and ``interval``.
    days: str = WEEKDAYS
    every_minutes: int = 0
    #: ``interval``'s last time, ``HH:MM``.
    until: str = ""
    trading_days: bool = False
    #: ``cron``'s line, as :class:`routine_cron.CronRule` stores it.
    cron: str = ""
    #: How many runs a recurring schedule makes before it stops; 0 for no end.
    repeat: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "at": self.at,
            "days": self.days,
            "every_minutes": self.every_minutes,
            "until": self.until,
            "trading_days": self.trading_days,
            "cron": self.cron,
            "repeat": self.repeat,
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


def _flag(raw: Any) -> bool:
    if raw is None:
        return False
    if not isinstance(raw, bool):
        raise ScheduleRefusal("trading_days is true or false.")
    return raw


def _whole(raw: Any, low: int, high: int, refusal: str) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int) or not low <= raw <= high:
        raise ScheduleRefusal(refusal)
    return raw


def _repeat(raw: Any) -> int:
    if raw is None:
        return 0
    return _whole(
        raw, 0, MAX_REPEAT, f"repeat is how many runs before it stops, 1 to {MAX_REPEAT}, or 0."
    )


def _cron(raw: Any) -> routine_cron.CronRule:
    if not isinstance(raw, str) or not raw.strip():
        raise ScheduleRefusal(
            f"A cron routine needs its line, such as {routine_cron.EXAMPLE}, in IST."
        )
    try:
        return routine_cron.parse(raw)
    except routine_cron.CronRefusal as refusal:
        raise ScheduleRefusal(str(refusal)) from None


def checked(raw: Mapping[str, Any]) -> Schedule:
    """``raw``, the structured form, as a schedule.

    Raises:
        ScheduleRefusal: A field is missing or out of range; the message
            names it.
    """
    kind = str(raw.get("kind") or "").strip().lower()
    if kind not in KINDS:
        raise ScheduleRefusal("kind is once, daily, interval or cron.")
    trading_days = _flag(raw.get("trading_days"))
    repeat = _repeat(raw.get("repeat"))
    if kind == "once":
        if repeat > 1:
            raise ScheduleRefusal("A one-time routine runs once, so it has no repeat.")
        moment = _day_and_clock(" ".join(str(raw.get("at") or "").split()))
        return Schedule(kind, f"{moment:%Y-%m-%d %H:%M}", days="")
    if kind == "cron":
        rule = _cron(raw.get("cron"))
        return Schedule(kind, "", days="", trading_days=trading_days, cron=rule.text, repeat=repeat)
    start = _clock(" ".join(str(raw.get("at") or "").split()), "at")
    days = _days(WEEKDAYS if raw.get("days") is None else raw.get("days"))
    if kind == "daily":
        return Schedule(kind, f"{start:%H:%M}", days, trading_days=trading_days, repeat=repeat)
    every = _whole(
        raw.get("every_minutes"),
        MIN_EVERY,
        MAX_EVERY,
        f"A repeating routine runs every {MIN_EVERY} to {MAX_EVERY} minutes.",
    )
    end = _clock(str(raw.get("until") or "").strip(), "until")
    if end <= start:
        raise ScheduleRefusal("until is later in the day than at.")
    return Schedule(
        kind,
        f"{start:%H:%M}",
        days,
        every,
        f"{end:%H:%M}",
        trading_days=trading_days,
        repeat=repeat,
    )


def _from_text(text: Any, now_utc: datetime, extra: Mapping[str, Any]) -> Schedule:
    if not isinstance(text, str) or not text.strip():
        raise ScheduleRefusal(UNREADABLE)
    if len(text) > TEXT_CHARS:
        raise ScheduleRefusal(f"A schedule in words is at most {TEXT_CHARS} characters.")
    found = routine_phrases.read(text, now_utc)
    if found is None:
        raise ScheduleRefusal(UNREADABLE)
    if _flag(extra.get("trading_days")) and found["kind"] != "once":
        found["trading_days"] = True
    if extra.get("repeat") is not None:
        found["repeat"] = extra["repeat"]
    return checked(found)


def parsed(raw: Any, now_utc: datetime) -> Schedule:
    """A schedule from what was sent: text a trader typed, or the structured form.

    Args:
        raw: A phrase, a cron line or a day and time (see ``routine_phrases``);
            ``{"text", "trading_days"?, "repeat"?}`` for the same with those
            switches; or ``{"kind", ...}``, the form :func:`checked` reads.
        now_utc: Now, naive UTC, for ``in 30m`` and for today and tomorrow.

    Raises:
        ScheduleRefusal: It is not a schedule; the message says what is.
    """
    if isinstance(raw, str):
        return _from_text(raw, now_utc, {})
    if not isinstance(raw, Mapping):
        raise ScheduleRefusal(UNREADABLE)
    if "text" in raw:
        if "kind" in raw:
            raise ScheduleRefusal("Give the schedule in words or as fields, not both.")
        return _from_text(raw["text"], now_utc, raw)
    return checked(raw)


def _utc(local: datetime) -> datetime:
    return local.replace(tzinfo=IST).astimezone(UTC).replace(tzinfo=None)


def _ist_day(when_utc: datetime) -> date:
    return when_utc.replace(tzinfo=UTC).astimezone(IST).date()


def _once_at(schedule: Schedule) -> datetime:
    return datetime.strptime(schedule.at, "%Y-%m-%d %H:%M")


def _rule(schedule: Schedule) -> routine_cron.CronRule | None:
    return routine_cron.parse(schedule.cron) if schedule.kind == "cron" else None


def _runs_on(schedule: Schedule, rule: routine_cron.CronRule | None, day: date) -> bool:
    if rule is not None:
        return rule.runs_on(day)
    return str(day.isoweekday()) in schedule.days


def _times_on(
    schedule: Schedule, rule: routine_cron.CronRule | None, day: date, trading_day: TradingDay
) -> list[datetime]:
    """The schedule's times on one IST day, as naive UTC, earliest first."""
    if schedule.kind == "once":
        moment = _once_at(schedule)
        return [_utc(moment)] if moment.date() == day else []
    if not _runs_on(schedule, rule, day):
        return []
    if schedule.trading_days and not trading_day(day):
        return []
    if rule is not None:
        return [_utc(datetime.combine(day, moment)) for moment in rule.times()]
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
    rule = _rule(schedule)
    floor = max(since_utc, now_utc - timedelta(days=LOOKBACK_DAYS))
    day = _ist_day(now_utc)
    while day >= _ist_day(floor):
        for moment in reversed(_times_on(schedule, rule, day, trading_day)):
            if floor < moment <= now_utc:
                return moment
        day -= timedelta(days=1)
    return None


def upcoming(
    schedule: Schedule, after_utc: datetime, trading_day: TradingDay, count: int = 1
) -> list[datetime]:
    """The next ``count`` times after ``after_utc``."""
    found: list[datetime] = []
    if count < 1:
        return found
    rule = _rule(schedule)
    day = _ist_day(after_utc)
    for _ in range(LOOKAHEAD_DAYS):
        found.extend(m for m in _times_on(schedule, rule, day, trading_day) if m > after_utc)
        if len(found) >= count or (schedule.kind == "once" and day.isoformat() > schedule.at):
            break
        day += timedelta(days=1)
    return found[:count]


def only_day(schedule: Schedule) -> date | None:
    """The IST day of a one-time schedule's time; None for one that recurs."""
    return _once_at(schedule).date() if schedule.kind == "once" else None


def days_of(
    schedule: Schedule, first: date, last: date, trading_day: TradingDay
) -> Iterator[tuple[date, list[datetime]]]:
    """Each IST day from ``first`` to ``last`` with the schedule's times on it, as naive UTC."""
    rule = _rule(schedule)
    day = first
    while day <= last:
        yield day, _times_on(schedule, rule, day, trading_day)
        day += timedelta(days=1)


def has_dates(schedule: Schedule) -> bool:
    """Whether a recurring schedule matches some date; a cron line for 31 February never does."""
    rule = _rule(schedule)
    return rule is None or rule.has_a_day()


def busiest_day(schedule: Schedule) -> int:
    """How many times the schedule comes due on an IST day it runs."""
    rule = _rule(schedule)
    if rule is not None:
        return len(rule.times())
    if schedule.kind != "interval":
        return 1
    start, end = _clock(schedule.at, "at"), _clock(schedule.until, "until")
    span = (end.hour - start.hour) * 60 + end.minute - start.minute
    return span // schedule.every_minutes + 1


def shortest_gap_minutes(schedule: Schedule) -> int | None:
    """The fewest minutes between two of its times on one IST day; None when it comes due once a day."""
    rule = _rule(schedule)
    if rule is not None:
        minutes = sorted(moment.hour * 60 + moment.minute for moment in rule.times())
        gaps = [later - earlier for earlier, later in zip(minutes, minutes[1:], strict=False)]
        return min(gaps) if gaps else None
    if schedule.kind == "interval" and busiest_day(schedule) > 1:
        return schedule.every_minutes
    return None


def _day_list(days: str) -> str:
    if days == EVERY_DAY:
        return "every day"
    if days == WEEKDAYS:
        return "weekdays"
    return ", ".join(_DAY_NAMES[int(day) - 1] for day in days)


def _capital(text: str) -> str:
    return f"{text[0].upper()}{text[1:]}"


def _every(minutes: int) -> str:
    if minutes == 1:
        return "Every minute"
    if minutes == 60:
        return "Every hour"
    if minutes % 60 == 0:
        return f"Every {minutes // 60} hours"
    return f"Every {minutes} minutes"


def _and_list(items: list[str]) -> str:
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


def _step_of(minutes: frozenset[int]) -> int | None:
    """The step of minutes that run evenly through every hour, such as ``*/15``."""
    ordered = sorted(minutes)
    if len(ordered) < 2:
        return None
    step = ordered[1] - ordered[0]
    even = 60 % step == 0 and ordered[0] < step
    return step if even and ordered == list(range(ordered[0], 60, step)) else None


def _weekdays_alone(rule: routine_cron.CronRule) -> str | None:
    """The weekday digits a cron line runs on when its weekdays alone decide its days."""
    if rule.months != routine_cron.ALL_MONTHS:
        return None
    every_date = rule.month_days == routine_cron.ALL_MONTH_DAYS
    if not rule.both_days and (every_date or rule.weekdays == routine_cron.ALL_WEEKDAYS):
        return EVERY_DAY
    if rule.both_days and every_date:
        return "".join(str(day) for day in sorted(rule.weekdays))
    return None


def _describe_cron(rule: routine_cron.CronRule) -> str:
    weekdays = _weekdays_alone(rule)
    hours = sorted(rule.hours)
    times = rule.times()
    if weekdays and len(rule.minutes) == 1 and len(times) <= _FEW:
        at = _and_list([f"{moment:%H:%M}" for moment in times])
        return f"{_capital(_day_list(weekdays))} at {at} IST"
    step = _step_of(rule.minutes)
    if weekdays and step and hours == list(range(hours[0], hours[-1] + 1)):
        first, last = min(rule.minutes), max(rule.minutes)
        return (
            f"{_every(step)} from {hours[0]:02d}:{first:02d} to {hours[-1]:02d}:{last:02d} IST, "
            f"{_day_list(weekdays)}"
        )
    dates = _dates(rule) if len(times) == 1 else None
    if dates:
        return f"{dates} at {times[0]:%H:%M} IST"
    return f"Cron {rule.text}, in IST"


def _dates(rule: routine_cron.CronRule) -> str | None:
    """A few dates a cron line runs on, in words: monthly, or yearly in one month."""
    numbers = [str(day) for day in sorted(rule.month_days)]
    count = len(numbers) + int(rule.last_day)
    by_date_alone = rule.both_days and rule.weekdays == routine_cron.ALL_WEEKDAYS
    if not by_date_alone or not 0 < count <= _FEW:
        return None
    if rule.months == routine_cron.ALL_MONTHS:
        days = [f"day {numbers[0]}", *numbers[1:]] if numbers else []
        return f"Monthly on {_and_list([*days, *(['the last day'] if rule.last_day else [])])}"
    if len(rule.months) != 1:
        return None
    month_number = min(rule.months)
    month = _MONTH_NAMES[month_number - 1]
    days = [f"{day} {month}" for day in rule.days_in(month_number)]
    last = [f"the last day of {month}"] if rule.last_day else []
    return f"Yearly on {_and_list([*days, *last])}"


def _describe_recurring(schedule: Schedule) -> str:
    rule = _rule(schedule)
    if rule is not None:
        text = _describe_cron(rule)
    elif schedule.kind == "daily":
        text = f"{_capital(_day_list(schedule.days))} at {schedule.at} IST"
    else:
        window = (
            ", all day"
            if (schedule.at, schedule.until) == routine_phrases.ALL_DAY
            else f" from {schedule.at} to {schedule.until} IST"
        )
        text = f"{_every(schedule.every_minutes)}{window}"
        if not (schedule.trading_days and schedule.days == EVERY_DAY):
            text = f"{text}, {_day_list(schedule.days)}"
    if schedule.trading_days:
        by_date = rule is not None and not rule.any_month_day
        text += ", skipped when the market is closed that day" if by_date else ", on trading days"
    if schedule.repeat:
        runs = "one run" if schedule.repeat == 1 else f"{schedule.repeat} runs"
        text = f"{text}, stops after {runs}"
    return text


def describe(schedule: Schedule) -> str:
    """The schedule in words: ``Weekdays at 09:20 IST, on trading days``."""
    if schedule.kind == "once":
        moment = _once_at(schedule)
        return f"Once, at {moment:%H:%M} IST on {moment:%a} {moment.day} {moment:%b %Y}"
    return _describe_recurring(schedule)
