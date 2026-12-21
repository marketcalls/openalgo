"""A bot coming back to a chat at a time it set, to check on something.

The bot sets one with ``check_back`` while the trader is in the chat. When it
comes due, the clock starts a turn in that chat whose message names the time
and what to check, through the background run queue (``run_queue``), which may
hold it for a free slot; the trader sees it as a quiet line, not as their own
words.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

from database import agent_db
from services.agent import events, inbox, prompts, report_delivery, run_queue
from services.agent.journal import DAY_ZONE as IST
from services.agent.unattended import TurnStart, TurnStarter
from utils.logging import get_logger

logger = get_logger(__name__)

TOOLKIT = "check_back"
TOOL = "check_back"
NOTE_CHARS = 500
EARLIEST = timedelta(minutes=1)
LATEST = timedelta(days=30)
#: A check-back the app was not running for, later than this, is missed.
LATE_LIMIT = timedelta(hours=12)
#: Later than this, its turn says how late it starts.
ON_TIME = timedelta(minutes=2)
RETRY = timedelta(seconds=15)
#: A start refused for any reason but a busy chat is tried again this often,
#: until the check-back is :data:`REFUSED_FOR` past its time.
REFUSED_RETRY = timedelta(minutes=1)
REFUSED_FOR = timedelta(hours=1)
SECTION_KEY = "check_backs"
PAUSED_MARK = " (paused by the trader: it does not start until they resume it)"
ORIGIN = "check_back"
WATCH_ORIGIN = "watch"
INTERRUPTED = "OpenAlgo stopped while starting this check-back."
WAITED_TOO_LONG = "Not started: it waited too long behind other runs."

_CLOCK = re.compile(r"^(\d{1,2}):(\d{2})$")
_DAY_AND_CLOCK = re.compile(r"^(\d{4}-\d{2}-\d{2})[ T](\d{1,2}):(\d{2})$")


class CheckBackRefusal(ValueError):
    """The time or note cannot be a check-back; the message says why."""


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _ist(when_utc: datetime) -> datetime:
    return when_utc.replace(tzinfo=UTC).astimezone(IST)


def label(when_utc: datetime) -> str:
    """``09:20 IST on Tue 8 Dec`` for a stored UTC time."""
    local = _ist(when_utc)
    return f"{local:%H:%M} IST on {local:%a} {local.day} {local:%b}"


def _at(raw: str, now_utc: datetime) -> datetime:
    text = " ".join(str(raw).split())
    now_local = _ist(now_utc)
    clock = _CLOCK.match(text)
    dated = _DAY_AND_CLOCK.match(text)
    try:
        if clock:
            local = now_local.replace(
                hour=int(clock[1]), minute=int(clock[2]), second=0, microsecond=0
            )
            if local <= now_local:
                local += timedelta(days=1)
        elif dated:
            day = datetime.strptime(dated[1], "%Y-%m-%d").replace(tzinfo=IST)
            local = day.replace(hour=int(dated[2]), minute=int(dated[3]))
        else:
            raise CheckBackRefusal("at is an IST time, HH:MM for the next one or YYYY-MM-DD HH:MM.")
    except ValueError as exc:
        if isinstance(exc, CheckBackRefusal):
            raise
        raise CheckBackRefusal(f"{text!r} is not a time.") from None
    return local.astimezone(UTC).replace(tzinfo=None)


def due_time(at: str, in_minutes: int, now_utc: datetime) -> datetime:
    """When a check-back set now comes due, in UTC.

    Raises:
        CheckBackRefusal: Neither or both of ``at`` and ``in_minutes`` are
            given, the time is not one, or it is under a minute or over 30
            days away.
    """
    minutes = int(in_minutes or 0)
    if bool(str(at or "").strip()) == bool(minutes):
        raise CheckBackRefusal("Give at or in_minutes, one of the two.")
    due = _at(at, now_utc) if minutes == 0 else now_utc + timedelta(minutes=minutes)
    if due - now_utc < EARLIEST:
        raise CheckBackRefusal("A check-back is at least a minute away.")
    if due - now_utc > LATEST:
        raise CheckBackRefusal("A check-back is at most 30 days away.")
    return due


def checked_note(raw: str) -> str:
    note = " ".join(str(raw or "").split())
    if not note:
        raise CheckBackRefusal("Say what to check then, in a few words.")
    if len(note) > NOTE_CHARS:
        raise CheckBackRefusal(f"A note is at most {NOTE_CHARS} characters.")
    return note


def opening(row: agent_db.DueCheckBack, now_utc: datetime) -> str:
    """The message a check-back's turn starts with; a fired watch's says what the price did."""
    if row.watch_id is None:
        text = f"[Check back] Check-back set for {label(row.due_at)}: {row.note}"
    elif row.seen:
        text = f"[Watch] {row.seen}: {row.note}"
    else:
        text = f"[Watch] {row.note}"
    late = now_utc - row.due_at
    if late > ON_TIME:
        minutes = int(late.total_seconds() // 60)
        text += f" (started {minutes} minutes after its time)"
    return text


def section(conversation_id: int | None, user_id: str | None) -> prompts.PromptSection | None:
    """The chat's check-backs still to come, a paused one marked, so the bot knows what it set."""
    if conversation_id is None or not user_id:
        return None
    rows = agent_db.check_backs_of(conversation_id, user_id) or []
    waiting = [row for row in rows if row["status"] in agent_db.CHECK_BACK_ACTIVE]
    if not waiting:
        return None
    lines = [
        f"- #{row['id']} at {label(stored_time(row['due_at']))}"
        f"{PAUSED_MARK if row['status'] == 'paused' else ''}: {row['note']}"
        for row in waiting
    ]
    return prompts.PromptSection(
        key=SECTION_KEY,
        title="CHECK-BACKS YOU SET IN THIS CHAT",
        body="\n".join(
            [
                *lines,
                "These are reminders to look again, not permission to act. To drop one, "
                "call check_back with its number as cancel.",
            ]
        ),
        order=995,
        toolkits=frozenset({TOOLKIT}),
    )


def stored_time(iso: str) -> datetime:
    """A stored UTC ISO time as the naive UTC the clock compares."""
    return datetime.fromisoformat(iso).astimezone(UTC).replace(tzinfo=None)


def _failed(row: agent_db.DueCheckBack, origin: str, reason: str) -> None:
    agent_db.settle_check_back(row.id, "failed", outcome=reason)
    inbox.check_back_failed(row.user_id, row.conversation_id, row.note, reason)


def _start(row: agent_db.DueCheckBack, start_turn: TurnStarter, now: datetime) -> bool:
    origin = _origin(row)
    if now - row.late_from > LATE_LIMIT:
        _failed(row, origin, f"Missed: OpenAlgo was not running at {label(row.due_at)}.")
        events.check_backs_changed(row.conversation_id)
        return False
    message = opening(row, now)
    if agent_db.send_to_of(row.options):
        message += f"\n\n{report_delivery.SENT_AS_TEXT_RULES}"
    try:
        outcome = start_turn(
            row.user_id,
            row.conversation_id,
            message,
            {**row.options, report_delivery.CHECK_BACK_OPTION: row.id},
            origin,
        )
    except Exception:
        logger.exception("Could not start check-back %s", row.id)
        outcome = TurnStart(reason="The turn could not start.")
    if outcome.busy:
        agent_db.settle_check_back(row.id, "pending", retry_at=now + RETRY)
        return False
    if outcome.started:
        agent_db.settle_check_back(row.id, "started")
    elif now - row.late_from < REFUSED_FOR:
        agent_db.settle_check_back(
            row.id, "pending", outcome=outcome.reason, retry_at=now + REFUSED_RETRY
        )
    else:
        _failed(row, origin, outcome.reason)
    events.check_backs_changed(row.conversation_id)
    return outcome.started


def _origin(row: agent_db.DueCheckBack) -> str:
    return ORIGIN if row.watch_id is None else WATCH_ORIGIN


def _give_up(row: agent_db.DueCheckBack, reason: str) -> None:
    """Fail a check-back with ``reason``, unless it was taken meanwhile."""
    if agent_db.claim_check_back(row.id):
        _failed(row, _origin(row), reason)
        events.check_backs_changed(row.conversation_id)


def _work(row: agent_db.DueCheckBack, start_turn: TurnStarter, now: datetime) -> run_queue.Work:
    return run_queue.Work(
        key=run_queue.key(run_queue.CHECK_BACK, row.id),
        due=row.due_at,
        lane=run_queue.Lane.AI,
        owner=run_queue.Owner(row.user_id, conversation_id=row.conversation_id),
        start=lambda slot: (
            agent_db.bot_automations_on(row.bot_id)
            and agent_db.claim_check_back(row.id)
            and _start(row, slot.starter(start_turn), now)
        ),
        skip=lambda _when, _reason: _give_up(row, WAITED_TOO_LONG),
    )


def due_work(start_turn: TurnStarter, now_utc: datetime | None = None) -> list[run_queue.Work]:
    """Each check-back that has come due, as work for the background run queue."""
    now = now_utc or utcnow()
    return [_work(row, start_turn, now) for row in agent_db.due_check_backs(now)]


def run_due(start_turn: TurnStarter, now_utc: datetime | None = None) -> int:
    """Start the check-backs that have come due, whose bot's automations are on, read
    again as each is taken, that the queue has room for; how many started.

    A chat that is answering is tried again shortly, until the check-back is
    :data:`LATE_LIMIT` late; a start refused for another reason, every
    :data:`REFUSED_RETRY` for :data:`REFUSED_FOR`.
    """
    now = now_utc or utcnow()
    return run_queue.offer(lambda: due_work(start_turn, now), now, {run_queue.CHECK_BACK})
