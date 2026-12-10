"""A routine's daily limit on AI runs, so a schedule of every minute cannot run the AI all day.

A routine starts at most ``ai_runs_per_day`` AI runs in one IST day,
:data:`DEFAULT` unless the trader sets another. Its schedule's, its webhook's
and its events' runs count; the trader's own Run now neither counts nor is held
back. A run counts on the IST day it starts. A call's or an event's run waiting
to start holds its place from the moment it is taken in, so one taken in just
before midnight and started just after counts once, on the day it starts, and
is skipped there if that day is already full. A run past the limit is recorded
as skipped, and the first one each day leaves one inbox line, which goes to the
alert channels like any bot report.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, time
from enum import Enum
from typing import Any, Protocol

from database import agent_db
from services.agent import inbox
from services.agent.journal import DAY_ZONE as IST

DEFAULT = agent_db.ROUTINE_AI_RUNS_PER_DAY
MOST = 1440


class LimitRefusal(ValueError):
    """The limit asked for is not one; the message says what is."""


class Limit(Enum):
    """Whether a routine may start another AI run today."""

    OPEN = "open"
    REACHED = "reached"
    #: Its runs today could not be read, so none starts until they can.
    UNKNOWN = "unknown"


class LimitedRoutine(Protocol):
    """What the limit reads of a routine."""

    @property
    def id(self) -> int: ...

    @property
    def user_id(self) -> str: ...

    @property
    def bot_id(self) -> int | None: ...

    @property
    def name(self) -> str: ...

    @property
    def ai_runs_per_day(self) -> int: ...


@dataclass(frozen=True)
class Owner:
    """A routine as the limit reads it, for a run that carries its routine's fields."""

    id: int
    user_id: str
    bot_id: int | None
    name: str
    ai_runs_per_day: int


def checked(raw: Any) -> int:
    """``ai_runs_per_day`` as sent: a whole number from 1 to :data:`MOST`.

    Raises:
        LimitRefusal: It is not one.
    """
    if isinstance(raw, bool) or not isinstance(raw, int) or not 1 <= raw <= MOST:
        raise LimitRefusal(
            f"ai_runs_per_day is how many AI runs a routine may start in a day, 1 to {MOST}."
        )
    return raw


def _ist_date(now_utc: datetime) -> datetime:
    return now_utc.replace(tzinfo=UTC).astimezone(IST)


def day_start(now_utc: datetime) -> datetime:
    """Midnight IST of ``now_utc``'s IST day, as naive UTC."""
    midnight = datetime.combine(_ist_date(now_utc).date(), time.min, tzinfo=IST)
    return midnight.astimezone(UTC).replace(tzinfo=None)


def reason(limit: int) -> str:
    """Why a run past the limit was skipped, as its run row says."""
    return f"Skipped: it reached its limit of {limit} AI runs for today."


def notice(limit: int) -> str:
    """The inbox line the first skipped run of a day leaves."""
    return (
        f"It reached its limit of {limit} AI runs for today, so its other runs today are "
        "skipped and it runs again tomorrow. Raise the limit on its Automations page if it "
        "needs more."
    )


def runs_today(routine_id: int, now_utc: datetime) -> int | None:
    """The AI runs counted against today in IST, a waiting one included; None when unread."""
    return agent_db.ai_runs_since(routine_id, day_start(now_utc))


def _limit_of(used: int | None, limit: int) -> Limit:
    if used is None:
        return Limit.UNKNOWN
    return Limit.REACHED if used >= limit else Limit.OPEN


def state(routine: LimitedRoutine, now_utc: datetime) -> Limit:
    """Whether the routine may take in or start another AI run today."""
    return _limit_of(runs_today(routine.id, now_utc), routine.ai_runs_per_day)


def room_to_start(routine: LimitedRoutine, now_utc: datetime) -> Limit:
    """Whether today has room for a waiting run now starting: the runs started today, it aside."""
    started = agent_db.ai_runs_since(routine.id, day_start(now_utc), waiting=False)
    return _limit_of(started, routine.ai_runs_per_day)


def tell_once(routine: LimitedRoutine, now_utc: datetime, origin: str) -> bool:
    """Leave the day's one inbox line for a routine that reached its limit; True when this left it."""
    today = _ist_date(now_utc).date().isoformat()
    if not agent_db.mark_routine_capped(routine.id, today):
        return False
    inbox.start_failed(
        routine.user_id,
        None,
        origin,
        routine.name,
        notice(routine.ai_runs_per_day),
        bot_id=routine.bot_id,
    )
    return True
