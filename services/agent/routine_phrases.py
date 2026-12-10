"""A schedule typed in words, read into the structured form ``routine_schedule`` checks.

Every time is IST. What it reads:

- a cron line, ``0 8 * * MON-FRI``;
- a delay, run once: ``in 30m``, ``in 2h``;
- a day and time, run once: ``2026-12-15 09:15``, ``2026-12-15T09:15:00+05:30``,
  ``tomorrow at 9:15``;
- a step, run all day unless a window says otherwise: ``every 15m``,
  ``every 2h``, ``every minute from 9:15 to 15:30``;
- a time on some days: ``weekdays at 9:15``, ``every monday 9am``,
  ``daily at 7am``, ``monday, wednesday at 9am``, ``at 18:00``.

Any of them may end with ``on trading days`` (only the days NSE trades) and a
recurring one with ``5 times`` (stop after five runs). A phrase this module
cannot read gives None; the caller refuses it.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta
from typing import Any

from services.agent import routine_cron
from services.agent.journal import DAY_ZONE as IST

ALL_DAY = ("00:00", "23:59")
EVERY_DAY = "1234567"

_TIME = r"(?:\d{1,2}(?:[:.]\d{2})?\s*(?:am|pm)?|noon|midday|midnight)"
_UNITS = {"m": 1, "h": 60, "d": 1440}
_UNIT = r"(?:m|min|mins|minute|minutes|h|hr|hrs|hour|hours|d|day|days)"
_DAY_NAMES = {
    "mon": "1",
    "monday": "1",
    "tue": "2",
    "tues": "2",
    "tuesday": "2",
    "wed": "3",
    "weds": "3",
    "wednesday": "3",
    "thu": "4",
    "thur": "4",
    "thurs": "4",
    "thursday": "4",
    "fri": "5",
    "friday": "5",
    "sat": "6",
    "saturday": "6",
    "sun": "7",
    "sunday": "7",
}
_DAY_WORDS = {
    "day": EVERY_DAY,
    "days": EVERY_DAY,
    "daily": EVERY_DAY,
    "everyday": EVERY_DAY,
    "every day": EVERY_DAY,
    "all days": EVERY_DAY,
    "weekday": "12345",
    "weekdays": "12345",
    "weekend": "67",
    "weekends": "67",
}
_REPEAT = re.compile(r"[,\s]*(?:(?:then\s+)?stop\s+after\s+|for\s+)?(\d{1,4})\s+(?:times|runs)$")
_TRADING = re.compile(r"[,\s]*(?:only\s+)?on\s+(?:nse\s+)?trading\s+days(?:\s+only)?")
_TRADING_WORDS = ("trading days", "trading day", "nse trading days")
_WINDOW = re.compile(
    rf"[,\s]*(?:from|between)\s+(?P<start>{_TIME})\s+(?:to|and|until|till|-)\s+(?P<end>{_TIME})"
)
_STEP = re.compile(rf"^(?:every\s+)?(?P<count>\d+)?\s*(?P<unit>{_UNIT})\b(?P<rest>.*)$")
_DELAY = re.compile(rf"^in\s+(?P<count>\d+)\s*(?P<unit>{_UNIT})$")
_DAY_THEN_TIME = re.compile(rf"^(?:every\s+)?(?P<days>.*?)[,\s]*(?:\bat\s+)?(?P<time>{_TIME})$")
_TIME_THEN_DAY = re.compile(rf"^at\s+(?P<time>{_TIME})[,\s]+(?:on\s+|every\s+)?(?P<days>.+)$")
_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}[ t]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:z|[+-]\d{2}:?\d{2})?$")
_DATE_AND_TIME = re.compile(rf"^(?P<date>\d{{4}}-\d{{2}}-\d{{2}})(?:\s+at)?\s+(?P<time>{_TIME})$")
_NEARBY = re.compile(
    rf"^(?:(?P<before>today|tomorrow)\s+(?:at\s+)?(?P<time>{_TIME})"
    rf"|(?:at\s+)?(?P<time2>{_TIME})\s+(?P<after>today|tomorrow))$"
)


def clock(text: str) -> str | None:
    """``9am``, ``9:30 pm``, ``9.15``, ``14:00``, ``7``, ``noon`` or ``midnight`` as ``HH:MM``."""
    words = text.strip().lower().replace(" ", "")
    if words in ("noon", "midday"):
        return "12:00"
    if words == "midnight":
        return "00:00"
    match = re.fullmatch(r"(\d{1,2})(?:[:.](\d{2}))?(am|pm)?", words)
    if match is None:
        return None
    hour, minute, half = int(match[1]), int(match[2] or 0), match[3]
    if half:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if half == "pm" else 0)
    if hour > 23 or minute > 59:
        return None
    return f"{hour:02d}:{minute:02d}"


def _day_or_range(item: str) -> list[str] | None:
    ends = re.split(r"\s*(?:-|\bto\b|\bthrough\b|\bthru\b)\s*", item)
    if len(ends) == 1:
        found = _DAY_NAMES.get(item.removesuffix("s")) or _DAY_NAMES.get(item)
        return [found] if found else None
    if len(ends) != 2:
        return None
    first, last = (_DAY_NAMES.get(end.removesuffix("s")) or _DAY_NAMES.get(end) for end in ends)
    if first is None or last is None:
        return None
    span = (int(last) - int(first)) % 7
    return [str((int(first) - 1 + step) % 7 + 1) for step in range(span + 1)]


def days(text: str) -> tuple[str, bool] | None:
    """A day choice as ISO weekday digits, and whether it means NSE trading days.

    ``weekdays``, ``weekends``, ``every day``, ``trading days``, a day name, a
    range such as ``mon-fri`` or ``monday to friday``, or a list of those.
    """
    words = re.sub(r"^(?:every|on)\s+", "", text.strip().strip(",").strip())
    if words in _DAY_WORDS:
        return _DAY_WORDS[words], False
    if words in _TRADING_WORDS:
        return EVERY_DAY, True
    chosen: set[str] = set()
    for item in re.split(r"\s*(?:,|&|/|\band\b)\s*", words):
        if not item:
            continue
        found = _day_or_range(item)
        if found is None:
            return None
        chosen.update(found)
    return ("".join(sorted(chosen)), False) if chosen else None


def _minutes(count: str | None, unit: str) -> int:
    return int(count or 1) * _UNITS[unit[0]]


def _up_to_minute(moment: datetime) -> datetime:
    """``moment`` in IST, rounded up to a whole minute, never earlier than asked."""
    local = moment.astimezone(IST)
    whole = local.replace(second=0, microsecond=0)
    return whole if whole == local else whole + timedelta(minutes=1)


def _once(moment: datetime) -> dict[str, Any]:
    return {"kind": "once", "at": f"{_up_to_minute(moment):%Y-%m-%d %H:%M}"}


def _delay(words: str, now_utc: datetime) -> dict[str, Any] | None:
    match = _DELAY.match(words)
    if match is None:
        return None
    later = now_utc.replace(tzinfo=UTC) + timedelta(minutes=_minutes(match["count"], match["unit"]))
    return _once(later)


def _timestamp(words: str) -> dict[str, Any] | None:
    if _ISO.match(words):
        try:
            moment = datetime.fromisoformat(re.sub(r"z$", "+00:00", words))
        except ValueError:
            return None
        return _once(moment if moment.tzinfo else moment.replace(tzinfo=IST))
    match = _DATE_AND_TIME.match(words)
    found = clock(match["time"]) if match else None
    if match is None or found is None:
        return None
    try:
        day = date.fromisoformat(match["date"])
    except ValueError:
        return None
    return {"kind": "once", "at": f"{day:%Y-%m-%d} {found}"}


def _nearby(words: str, now_utc: datetime) -> dict[str, Any] | None:
    match = _NEARBY.match(words)
    if match is None:
        return None
    found = clock(match["time"] or match["time2"])
    if found is None:
        return None
    today = now_utc.replace(tzinfo=UTC).astimezone(IST).date()
    day = today + timedelta(days=1) if "tomorrow" in (match["before"], match["after"]) else today
    return {"kind": "once", "at": f"{day:%Y-%m-%d} {found}"}


def _window(rest: str) -> tuple[tuple[str, str], str] | None:
    """The ``from ... to ...`` window in ``rest``, all day when there is none, and what is left."""
    match = _WINDOW.search(rest)
    if match is None:
        return ALL_DAY, rest
    start, end = clock(match["start"]), clock(match["end"])
    if start is None or end is None:
        return None
    return (start, end), (rest[: match.start()] + rest[match.end() :]).strip(" ,")


def _step(words: str) -> dict[str, Any] | None:
    match = _STEP.match(words)
    if match is None or (match["count"] is None and not words.startswith("every")):
        return None
    if match["unit"].startswith("d"):
        return None
    windowed = _window(match["rest"].strip(" ,"))
    if windowed is None:
        return None
    (start, end), left = windowed
    chosen = days(left) if left else (EVERY_DAY, False)
    if chosen is None:
        return None
    return {
        "kind": "interval",
        "at": start,
        "until": end,
        "every_minutes": _minutes(match["count"], match["unit"]),
        "days": chosen[0],
        "trading_days": chosen[1],
    }


def _day_and_time(words: str) -> dict[str, Any] | None:
    match = _TIME_THEN_DAY.match(words) or _DAY_THEN_TIME.match(words)
    if match is None:
        return None
    found = clock(match["time"])
    spoken = match["days"].strip(" ,")
    if found is None or (not spoken and not words.startswith("at ")):
        return None
    chosen = days(spoken) if spoken else (EVERY_DAY, False)
    if chosen is None:
        return None
    return {"kind": "daily", "at": found, "days": chosen[0], "trading_days": chosen[1]}


def _take(pattern: re.Pattern[str], words: str) -> tuple[re.Match[str] | None, str]:
    match = pattern.search(words)
    if match is None:
        return None, words
    return match, (words[: match.start()] + words[match.end() :]).strip(" ,")


def read(text: str, now_utc: datetime) -> dict[str, Any] | None:
    """``text`` as a schedule's raw fields, or None when it is not a schedule this reads.

    Args:
        text: What the trader typed.
        now_utc: Now, naive UTC, for a delay and for today and tomorrow.
    """
    words = " ".join(text.split()).lower().rstrip(".")
    repeat, words = _take(_REPEAT, words)
    trading, words = _take(_TRADING, words)
    if not words:
        return None
    found: dict[str, Any] | None
    if routine_cron.looks_like_cron(words):
        found = {"kind": "cron", "cron": words}
    else:
        found = (
            _delay(words, now_utc)
            or _timestamp(words)
            or _nearby(words, now_utc)
            or _step(words)
            or _day_and_time(words)
        )
    if found is None:
        return None
    if trading is not None:
        found["trading_days"] = True
    if repeat is not None:
        found["repeat"] = int(repeat[1])
    return found
