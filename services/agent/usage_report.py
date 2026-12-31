"""The agent's usage by IST week: each day by source, each bot, and the same as text.

A week runs from Monday 00:00 IST to the next Monday 00:00 IST, the week a
trader in India counts in, as the month in :mod:`usage_ledger` is the IST
calendar month. Tokens are input plus output, the cached input included.

Usage billed per token (``metered``) has a cost. A ChatGPT plan's and an
engine's tokens are on the trader's plan: they have no per-token cost, which
is not the same as free, so they are never shown as $0.

The text (:func:`report_text`) is what the ``/usage`` chat command answers and
what the ``usage_report`` tool gives a bot, so a routine can send it on.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from database import agent_db, agent_usage_db
from services.agent import bots, usage_ledger
from services.agent.chatgpt_oauth import BILLING_METERED
from utils.logging import get_logger

logger = get_logger(__name__)

WEEK_ZONE = usage_ledger.MONTH_ZONE
MAX_WEEKS_AGO = 52
#: The source of a row booked before sources were recorded.
UNKNOWN = "unknown"
SOURCE_LABELS: Mapping[str, str] = {
    usage_ledger.SOURCE_YOU: "You",
    usage_ledger.SOURCE_ROUTINE: "Routines",
    usage_ledger.SOURCE_CHAT_APP: "Chat apps",
    usage_ledger.SOURCE_BOT: "Bots",
    UNKNOWN: "Not recorded",
}
BUILTIN_KEY = "builtin"
ENGINE_TESTS_KEY = "engine_tests"
ENGINE_TESTS = "Engine safety Tests"
GONE_BOT = "A deleted bot"
#: Bots the text names before it counts the rest, so it fits one chat message.
REPORT_BOTS = 10

WEEKS_REFUSED = f"Choose a week from 0 (this week) to {MAX_WEEKS_AGO} (weeks ago)."
UNREADABLE = "OpenAlgo could not read the agent's usage. Try again in a moment."

_MONTHS = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)
_RUN_KINDS = frozenset({usage_ledger.TURN, usage_ledger.SAFETY_TEST})
#: The most digits a week count is written with, read before a number is made of it.
_WEEK_DIGITS = len(str(MAX_WEEKS_AGO))


def clock() -> datetime:
    """The current moment, aware."""
    return datetime.now(UTC)


def weeks_ago_of(value: Any) -> int | None:
    """``value`` as a count of weeks back, from a whole number or its digits; None when it
    is not one from 0 to :data:`MAX_WEEKS_AGO`."""
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        if not (value.isascii() and value.isdigit() and len(value) <= _WEEK_DIGITS):
            return None
        value = int(value)
    if not isinstance(value, int) or not 0 <= value <= MAX_WEEKS_AGO:
        return None
    return value


def week_start(moment: datetime, weeks_ago: int = 0) -> datetime:
    """The Monday 00:00 IST that starts the week ``weeks_ago`` weeks before ``moment``'s.

    Raises:
        ValueError: ``weeks_ago`` is not from 0 to :data:`MAX_WEEKS_AGO`.
    """
    if weeks_ago_of(weeks_ago) is None:
        raise ValueError(WEEKS_REFUSED)
    local = moment.astimezone(WEEK_ZONE)
    monday = local.date() - timedelta(days=local.weekday() + 7 * weeks_ago)
    return datetime(monday.year, monday.month, monday.day, tzinfo=WEEK_ZONE)


def ledger_window(start: datetime) -> tuple[datetime, datetime]:
    """The week from ``start`` as the ledger's naive UTC ``[start, end)``."""
    return (
        start.astimezone(UTC).replace(tzinfo=None),
        (start + timedelta(days=7)).astimezone(UTC).replace(tzinfo=None),
    )


@dataclass(frozen=True, slots=True)
class Figures:
    """What some of the ledger's rows add up to.

    Attributes:
        tokens: Every row's input plus output tokens.
        billed_tokens: Those of usage billed per token.
        plan_tokens: Those on a ChatGPT plan or an engine's sign-in: no per-token cost.
        cost_usd: What the billed usage with a known price cost.
        unpriced: Billed rows whose model has no published price.
        runs: Answers and safety Tests; a run resumed after an approval counts once.
    """

    tokens: int = 0
    billed_tokens: int = 0
    plan_tokens: int = 0
    cost_usd: float = 0.0
    unpriced: int = 0
    runs: int = 0

    def to_dict(self) -> dict[str, Any]:
        """The figures as the API returns them."""
        return {
            "tokens": self.tokens,
            "billed_tokens": self.billed_tokens,
            "plan_tokens": self.plan_tokens,
            "cost_usd": self.cost_usd,
            "unpriced": self.unpriced,
            "runs": self.runs,
        }


@dataclass(slots=True)
class _Tally:
    tokens: int = 0
    billed_tokens: int = 0
    plan_tokens: int = 0
    cost_usd: float = 0.0
    unpriced: int = 0
    unnamed_runs: int = 0
    run_ids: set[str] = field(default_factory=set)

    def add(self, row: agent_usage_db.LedgerRow) -> None:
        self.tokens += row.tokens
        if row.billing == BILLING_METERED:
            self.billed_tokens += row.tokens
            if row.cost_usd is None:
                self.unpriced += 1
            else:
                self.cost_usd += row.cost_usd
        else:
            self.plan_tokens += row.tokens
        if row.kind in _RUN_KINDS:
            if row.run_id:
                self.run_ids.add(row.run_id)
            else:
                self.unnamed_runs += 1

    def figures(self) -> Figures:
        return Figures(
            tokens=self.tokens,
            billed_tokens=self.billed_tokens,
            plan_tokens=self.plan_tokens,
            cost_usd=round(self.cost_usd, 6),
            unpriced=self.unpriced,
            runs=self.unnamed_runs + len(self.run_ids),
        )


@dataclass(frozen=True, slots=True)
class Day:
    """One IST day of the week: its tokens by source (only sources that used any)."""

    day: date
    by_source: Mapping[str, int]
    billed_tokens: int
    plan_tokens: int
    cost_usd: float

    def to_dict(self) -> dict[str, Any]:
        """The day as the API returns it."""
        return {
            "date": self.day.isoformat(),
            "by_source": dict(self.by_source),
            "billed_tokens": self.billed_tokens,
            "plan_tokens": self.plan_tokens,
            "cost_usd": self.cost_usd,
        }


@dataclass(frozen=True, slots=True)
class SourceLine:
    """One source's week."""

    source: str
    figures: Figures

    @property
    def label(self) -> str:
        """What a page or a message calls the source."""
        return SOURCE_LABELS[self.source]


@dataclass(frozen=True, slots=True)
class BotLine:
    """One bot's week. ``key`` is ``builtin``, ``bot:<id>`` or ``engine_tests``."""

    key: str
    name: str
    figures: Figures


@dataclass(frozen=True, slots=True)
class Week:
    """One IST week of the ledger, with the month it is read in kept beside it.

    Attributes:
        sources: The four sources in their fixed order, then not recorded when
            any row of the week has no source.
        bots: Each bot that used anything, largest first.
        month: The IST month the week is read in, for its total.
    """

    weeks_ago: int
    start: date
    days: tuple[Day, ...]
    sources: tuple[SourceLine, ...]
    bots: tuple[BotLine, ...]
    total: Figures
    month: usage_ledger.Month

    @property
    def end(self) -> date:
        """The week's Sunday."""
        return self.start + timedelta(days=6)

    @property
    def label(self) -> str:
        """The week's days, such as ``14 to 20 Dec 2026``."""
        first, last = self.start, self.end
        tail = f"{last.day} {_MONTHS[last.month - 1][:3]} {last.year}"
        if first.year != last.year:
            return f"{first.day} {_MONTHS[first.month - 1][:3]} {first.year} to {tail}"
        if first.month != last.month:
            return f"{first.day} {_MONTHS[first.month - 1][:3]} to {tail}"
        return f"{first.day} to {tail}"

    def to_dict(self) -> dict[str, Any]:
        """The week as the API returns it."""
        return {
            "weeks_ago": self.weeks_ago,
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "label": self.label,
            "days": [day.to_dict() for day in self.days],
            "sources": [
                {"source": line.source, "label": line.label, **line.figures.to_dict()}
                for line in self.sources
            ],
            "bots": [
                {"key": line.key, "name": line.name, **line.figures.to_dict()} for line in self.bots
            ],
            "total": self.total.to_dict(),
            "month": self.month.to_dict(),
        }


def read_week(user_id: str, weeks_ago: int = 0, *, now: datetime | None = None) -> Week | None:
    """The week ``weeks_ago`` weeks before ``now``'s; None when the ledger cannot be read.

    Args:
        user_id: Whose bots name the bot lines.
        weeks_ago: 0 for this week, 1 for last week, up to :data:`MAX_WEEKS_AGO`.
        now: An aware moment; the current one when omitted.

    Raises:
        ValueError: ``weeks_ago`` is out of range.
    """
    moment = now or clock()
    start = week_start(moment, weeks_ago)
    rows = agent_usage_db.rows_between(*ledger_window(start))
    month = usage_ledger.this_month(moment)
    if rows is None or month is None:
        return None
    return Week(
        weeks_ago=weeks_ago,
        start=start.date(),
        days=_days(start.date(), rows),
        sources=_sources(rows),
        bots=_bots(user_id, rows),
        total=_tally(rows).figures(),
        month=month,
    )


def _tally(rows: Iterable[agent_usage_db.LedgerRow]) -> _Tally:
    tally = _Tally()
    for row in rows:
        tally.add(row)
    return tally


def _source(row: agent_usage_db.LedgerRow) -> str:
    return row.source if row.source in usage_ledger.SOURCES else UNKNOWN


def _local_day(row: agent_usage_db.LedgerRow) -> date:
    return row.ts.replace(tzinfo=UTC).astimezone(WEEK_ZONE).date()


def _days(monday: date, rows: list[agent_usage_db.LedgerRow]) -> tuple[Day, ...]:
    days: list[Day] = []
    for offset in range(7):
        day = monday + timedelta(days=offset)
        of_day = [row for row in rows if _local_day(row) == day]
        by_source: dict[str, int] = {}
        for row in of_day:
            by_source[_source(row)] = by_source.get(_source(row), 0) + row.tokens
        tally = _tally(of_day)
        days.append(
            Day(
                day=day,
                by_source={source: tokens for source, tokens in by_source.items() if tokens},
                billed_tokens=tally.billed_tokens,
                plan_tokens=tally.plan_tokens,
                cost_usd=round(tally.cost_usd, 6),
            )
        )
    return tuple(days)


def _sources(rows: list[agent_usage_db.LedgerRow]) -> tuple[SourceLine, ...]:
    lines = [
        SourceLine(source, _tally(row for row in rows if _source(row) == source).figures())
        for source in usage_ledger.SOURCES
    ]
    unknown = [row for row in rows if _source(row) == UNKNOWN]
    if unknown:
        lines.append(SourceLine(UNKNOWN, _tally(unknown).figures()))
    return tuple(lines)


def _bot_key(row: agent_usage_db.LedgerRow) -> str:
    if row.kind == usage_ledger.SAFETY_TEST:
        return ENGINE_TESTS_KEY
    return BUILTIN_KEY if row.bot_id is None else f"bot:{row.bot_id}"


def _bots(user_id: str, rows: list[agent_usage_db.LedgerRow]) -> tuple[BotLine, ...]:
    tallies: dict[str, _Tally] = {}
    for row in rows:
        tallies.setdefault(_bot_key(row), _Tally()).add(row)
    if not tallies:
        return ()
    names = {BUILTIN_KEY: bots.builtin_name(), ENGINE_TESTS_KEY: ENGINE_TESTS}
    names.update({f"bot:{bot['id']}": bot["name"] for bot in agent_db.list_bots(user_id)})
    lines = [
        BotLine(key, names.get(key, GONE_BOT), tally.figures()) for key, tally in tallies.items()
    ]
    return tuple(sorted(lines, key=lambda line: (-line.figures.tokens, line.name)))


def cost_text(cost_usd: float) -> str:
    """Dollars as the agent's usage badge writes them: four places under a dollar, so a
    turn that cost less than a cent never reads $0.00."""
    if cost_usd == 0:
        return "$0.00"
    return f"${cost_usd:.2f}" if cost_usd >= 1 else f"${cost_usd:.4f}"


def _spend_text(figures: Figures) -> list[str]:
    parts: list[str] = []
    if figures.billed_tokens:
        if figures.cost_usd > 0 or not figures.unpriced:
            parts.append(cost_text(figures.cost_usd))
        else:
            parts.append("price unknown")
        if figures.plan_tokens:
            parts.append(f"{figures.plan_tokens:,} on your plan")
    elif figures.plan_tokens:
        parts.append("on your plan")
    return parts


def _runs_text(runs: int) -> str:
    return "1 run" if runs == 1 else f"{runs:,} runs"


def _unpriced_text(unpriced: int) -> str:
    if unpriced == 1:
        return "One answer used a model with no published price, so its cost is not counted."
    return (
        f"{unpriced:,} answers used models with no published price, so their cost is not counted."
    )


def report_text(week: Week) -> str:
    """The week as plain text a chat app or a routine's channel can show."""
    lines = [f"Agent usage, {week.label} (IST)", ""]
    total = week.total
    if not total.tokens:
        lines.append("No agent usage.")
    else:
        lines.append(
            f"Total: {total.tokens:,} tokens in {_runs_text(total.runs)}. "
            f"API spend: {cost_text(total.cost_usd)}."
        )
        if total.plan_tokens:
            lines.append(f"On your plan: {total.plan_tokens:,} tokens, with no per-token cost.")
        if total.unpriced:
            lines.append(_unpriced_text(total.unpriced))
        lines += ["", "By source"]
        lines += [
            ", ".join([f"{line.label}: {line.figures.tokens:,} tokens", *_spend_text(line.figures)])
            for line in week.sources
            if line.figures.tokens
        ]
        lines += ["", "By bot"]
        lines += [
            ", ".join(
                [
                    f"{line.name}: {line.figures.tokens:,} tokens",
                    *_spend_text(line.figures),
                    _runs_text(line.figures.runs),
                ]
            )
            for line in week.bots[:REPORT_BOTS]
        ]
        more = len(week.bots) - REPORT_BOTS
        if more > 0:
            lines.append(f"And {more} more {'bot' if more == 1 else 'bots'}.")
    month = _MONTHS[int(week.month.month[5:7]) - 1]
    lines += ["", f"{month} so far: {cost_text(week.month.spent_usd)} API spend."]
    return "\n".join(lines)


def report_for(user_id: str, weeks_ago: int = 0) -> str:
    """The text of ``user_id``'s week ``weeks_ago`` weeks back, or :data:`UNREADABLE`."""
    week = read_week(user_id, weeks_ago)
    return UNREADABLE if week is None else report_text(week)
