"""A bot doing a task each time its trigger comes, each run in a new chat of its own.

A routine's trigger is its schedule, a call to its webhook, or an event in
OpenAlgo (``services.agent.routine_calls`` takes those two). For a schedule,
the clock finds each enabled routine's newest scheduled time that has no run
yet and records a run for it before anything starts, so a time runs at most
once. It looks only after the routine was made, its newest run, and the last
change that turned it on, changed its schedule or restored its bot
(``due_from``), so such a change never brings back a time already passed. The times before the newest
are passed over, so a routine that came due many times while OpenAlgo was
stopped runs once, late. A time found more than :data:`LATE_LIMIT` late is
recorded as missed. One behind a run still starting
or answering is skipped, so two runs of a routine never overlap, and so is one
past the routine's daily limit on AI runs (``routine_limits``); times skipped
for one reason in a row share a row. Three runs in a row that fail to start
space out the next. A due time starts through the background run queue
(``run_queue``), which may hold it for a free slot. A code routine's run and a
check run on the shared runner (``routine_jobs``) rather than as a turn; see
``routine_kinds``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from functools import cache
from typing import Any

from sqlalchemy.exc import SQLAlchemyError

from database import agent_db
from services.agent import (
    events,
    inbox,
    live_turns,
    report_delivery,
    reports,
    routine_kinds,
    routine_limits,
    routine_trading,
    run_queue,
)
from services.agent import routine_schedule as schedules
from services.agent import routine_triggers as triggers
from services.agent.journal import DAY_ZONE as IST
from services.agent.unattended import TurnStart, TurnStarter
from utils.logging import get_logger

logger = get_logger(__name__)

TOOLKIT = "routines"
ORIGIN = agent_db.ROUTINE_ORIGIN
NAME_CHARS = 80
TASK_CHARS = 2000
SEARCH_WORDS_CHARS = 4000
LATE_LIMIT = timedelta(hours=12)
FAILURES_BEFORE_SPACING = 3
FIRST_SPACING = timedelta(hours=1)
LATER_SPACING = timedelta(hours=4)
INTERRUPTED = "OpenAlgo stopped while starting this run."
BUSY = "Skipped: the run before it was still answering."
STILL_GOING = "Skipped: the run before it was still running."
STILL_RUNNING = "The run before is still answering: wait for it to finish, then run it again."
PAUSED = "This automation is paused, so nothing ran. Turn it on in OpenAlgo, Agent, Automations."
SWITCH_UNREAD = "Could not read whether automations are paused, so nothing ran. Try again."
CHECK_WAITS = (
    "A check never trades on its own: the orders of the turn it wakes wait for your approval."
)
EXCHANGE = "NSE"
#: How many next times a preview shows.
PREVIEW_TIMES = 3
PASSED = "Its time has passed. Edit it to pick a new time."


class RoutineRefusal(ValueError):
    """The routine cannot be stored as asked; the message says why."""


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def ist_today(now_utc: datetime) -> date:
    """The IST date at ``now_utc``."""
    return now_utc.replace(tzinfo=UTC).astimezone(IST).date()


def trading_day(day: date) -> bool:
    """Whether NSE trades on ``day``, by the market calendar; a failed read counts as open."""
    try:
        from database.market_calendar_db import get_effective_session_window

        return get_effective_session_window(day, EXCHANGE) is not None
    except Exception:
        logger.exception("Could not read the market calendar for %s", day)
        return True


def _text(raw: Any, field: str, limit: int) -> str:
    text = str(raw or "").strip()
    if not text:
        raise RoutineRefusal(f"A routine needs a {field}.")
    if len(text) > limit:
        raise RoutineRefusal(f"A routine's {field} is at most {limit} characters.")
    return text


def _every_day(_day: date) -> bool:
    return True


def _trigger(values: Mapping[str, Any], stored: str | None) -> str:
    asked = str(values.get("trigger") or stored or "schedule").strip().lower()
    if stored is not None and asked != stored:
        raise RoutineRefusal("A routine's trigger is set when it is made: make a new routine.")
    if asked not in agent_db.ROUTINE_TRIGGERS:
        raise RoutineRefusal("trigger is schedule, webhook or event.")
    return asked


def schedule_of(raw: Any, now_utc: datetime | None = None) -> schedules.Schedule:
    """A routine's schedule from what was sent, in words or as fields, with a time ahead.

    Raises:
        RoutineRefusal: It is not a schedule, its one time has passed, or it
            never comes due; the message says why.
    """
    if raw is None:
        raise RoutineRefusal("A routine needs a schedule.")
    now = now_utc or utcnow()
    try:
        schedule = schedules.parsed(raw, now)
    except schedules.ScheduleRefusal as refusal:
        raise RoutineRefusal(str(refusal)) from None
    if schedule.kind == "once" and not schedules.upcoming(schedule, now, _every_day):
        raise RoutineRefusal("That time has passed: choose one ahead.")
    if not schedules.has_dates(schedule):
        raise RoutineRefusal("That schedule never comes due: check its days and months.")
    return schedule


def time_passed(routine: Mapping[str, Any], now_utc: datetime) -> bool:
    """Whether ``routine`` is a one-time routine whose time has passed."""
    schedule = routine.get("schedule")
    if routine.get("trigger", "schedule") != "schedule" or not isinstance(schedule, Mapping):
        return False
    if schedule.get("kind") != "once":
        return False
    return not schedules.upcoming(schedules.checked(schedule), now_utc, _every_day)


def done(routine: Mapping[str, Any], now_utc: datetime) -> bool:
    """Whether ``routine`` is a one-time routine that is off after its time: nothing is left to run."""
    return not routine.get("enabled") and time_passed(routine, now_utc)


def waiting(routine: Mapping[str, Any], now_utc: datetime) -> bool:
    """Whether ``routine`` is a one-time routine still on after its time.

    Its run has yet to start, as when it waits for a free slot: the clock
    offers it each tick until it has waited too long (``run_queue``), or is
    :data:`LATE_LIMIT` late after a stop, and records it skipped or missed.
    """
    return bool(routine.get("enabled")) and time_passed(routine, now_utc)


def runs_per_day(routine: Mapping[str, Any]) -> int | None:
    """How many times a scheduled routine comes due on an IST day it runs; None for the others."""
    if routine.get("trigger", "schedule") != "schedule":
        return None
    return schedules.busiest_day(schedules.checked(routine["schedule"]))


def _switch(values: Mapping[str, Any], stored: Mapping[str, Any] | None, now: datetime) -> bool:
    switch = values["enabled"]
    if not isinstance(switch, bool):
        raise RoutineRefusal("enabled is true or false.")
    if switch and stored is not None and "schedule" not in values and done(stored, now):
        raise RoutineRefusal(PASSED)
    return switch


def _options(raw: Any, trigger: str, kind: str) -> dict[str, Any]:
    options = raw if isinstance(raw, Mapping) else {}
    trading = bool(options.get("trading_enabled", False))
    found: dict[str, Any] = {
        "web_search": options.get("web_search", True) is not False,
        "trading_enabled": trading,
    }
    if options.get("may_trade") is True:
        if kind == "check":
            raise RoutineRefusal(CHECK_WAITS)
        if trigger != "schedule":
            raise RoutineRefusal("Only a scheduled routine may trade on its own.")
        if not trading:
            raise RoutineRefusal("A routine trades on its own only when it may offer orders.")
        found["may_trade"] = True
    return found


REPORT_TO = ("main", "results")
#: The options that say where results go, which the run's turn is not given.
DELIVERY_OPTIONS = ("send_to", "send_places", "report_to")


def _reporting(raw: Any, stored: Mapping[str, Any], user_id: str) -> dict[str, Any]:
    """Where a routine's results go: ``send_to`` channels and the chat it ``report_to``.

    A field left out keeps its stored value. A Slack or Discord chosen now keeps
    where it reaches the trader now (``send_places``). ``report_to`` is ``main``,
    ``results`` or a chat's id; a chat that is not the trader's, or is gone,
    reports into the bot's main chat instead (``reports.target``).
    """
    options = raw if isinstance(raw, Mapping) else {}
    kept = [str(name) for name in stored.get("send_to") or ()]
    try:
        send_to = report_delivery.checked(options.get("send_to", kept), kept, user_id)
        added = [name for name in send_to if name not in kept]
        places = agent_db.places_kept(stored, report_delivery.places_for(added, user_id))
    except report_delivery.SendToRefused as refusal:
        raise RoutineRefusal(str(refusal)) from None
    report_to = options.get("report_to", stored.get("report_to", "main"))
    chat = type(report_to) is int and report_to > 0
    if report_to not in REPORT_TO and not chat:
        raise RoutineRefusal("report_to is main, results or a chat's id.")
    return {**agent_db.sending(send_to, places), "report_to": report_to}


def check_report_chat(
    options: Mapping[str, Any], user_id: str, bot_id: int | None, stored: Mapping[str, Any]
) -> None:
    """Refuse a new ``report_to`` chat that results would never reach.

    Results are written only into the routine's bot's own Agent chats, so a
    chat of the Trading page, another bot's, a run's or one that is gone is
    refused when it is chosen. A chat chosen before stays, so another field
    can still be changed.

    Raises:
        RoutineRefusal: Says why, and what may be chosen instead.
    """
    chosen = options.get("report_to")
    if type(chosen) is not int or chosen == stored.get("report_to"):
        return
    instead = "Choose main, results or one of this bot's chats."
    row = agent_db.get_conversation(chosen, user_id)
    if row is None or row.kind == "run":
        raise RoutineRefusal(f"No chat #{chosen} of yours to report into. {instead}")
    if agent_db.answered_surface(row) != "chat":
        raise RoutineRefusal(
            f"Chat #{chosen} is on the Trading page, where routine results are never "
            f"written. {instead}"
        )
    if row.bot_id != bot_id:
        raise RoutineRefusal(f"Chat #{chosen} belongs to another bot. {instead}")


def places_orders_unasked(routine: Mapping[str, Any]) -> bool:
    """Whether a routine is set to place orders no one approves as it runs.

    Code with Places orders on, or an AI routine let trade on its own, both
    kept in ``options["may_trade"]``; read whatever the other switches say.
    """
    return bool((routine.get("options") or {}).get("may_trade"))


def trades_alone_switched_off(options: Mapping[str, Any]) -> dict[str, Any]:
    """A routine's ``options`` with its switch to trade on its own off."""
    return {key: value for key, value in options.items() if key != "may_trade"}


def _when(
    values: Mapping[str, Any], creating: bool, kind: str, now_utc: datetime | None
) -> dict[str, Any]:
    """The trigger fields of ``values`` for a routine whose trigger is ``kind``."""
    if kind != "event" and values.get("event") is not None:
        raise RoutineRefusal("Only an event routine waits for an event.")
    if kind != "schedule" and values.get("schedule") is not None:
        raise RoutineRefusal("Only a scheduled routine has a schedule.")
    found: dict[str, Any] = {"trigger": kind} if creating else {}
    if kind == "event" and (creating or "event" in values):
        try:
            found["event"] = triggers.checked_event(values.get("event"))
        except triggers.TriggerRefusal as refusal:
            raise RoutineRefusal(str(refusal)) from None
    if kind == "schedule" and (creating or "schedule" in values):
        schedule = schedule_of(values.get("schedule"), now_utc)
        found["schedule"] = schedule.to_dict()
        found["runs_left"] = schedule.repeat or None
    return found


def _limit(values: Mapping[str, Any], creating: bool) -> dict[str, Any]:
    if "ai_runs_per_day" not in values and not creating:
        return {}
    raw = values.get("ai_runs_per_day")
    if raw is None and creating:
        return {"ai_runs_per_day": routine_limits.DEFAULT}
    try:
        return {"ai_runs_per_day": routine_limits.checked(raw)}
    except routine_limits.LimitRefusal as refusal:
        raise RoutineRefusal(str(refusal)) from None


def _task(values: Mapping[str, Any], creating: bool, kind: str) -> dict[str, Any]:
    """The task: a code routine's is what it does in words, and may be left empty."""
    if not creating and "task" not in values:
        return {}
    if kind == "code":
        task = str(values.get("task") or "").strip()
        if len(task) > TASK_CHARS:
            raise RoutineRefusal(f"A routine's task is at most {TASK_CHARS} characters.")
        return {"task": task}
    return {"task": _text(values.get("task"), "task", TASK_CHARS)}


def checked(
    values: Mapping[str, Any],
    *,
    creating: bool,
    stored: Mapping[str, Any] | None = None,
    now_utc: datetime | None = None,
    typed: str | None = None,
    user_id: str = "",
) -> dict[str, Any]:
    """The fields of ``values`` a routine stores, checked; creating needs them all.

    Args:
        values: The fields asked for.
        creating: Whether the routine is being made.
        stored: The routine as stored, when changing one.
        now_utc: Now, for a one-time routine's time, for ``in 30m``, and for
            ``due_from``, which a change that may turn the routine on or
            change its schedule carries (see ``agent_db.update_routine``).
        typed: What the trader typed in the chat that asks for it, which the
            address of a page it watches must be in; None from the page,
            where the trader typed the address itself.
        user_id: The trader, whose paired Slack or Discord may be chosen in
            ``send_to`` without a webhook.

    Raises:
        RoutineRefusal: A field is missing or out of range, a one-time
            routine's time has passed, a field belongs to another trigger or
            kind, its code does not compile, or orders are asked for code
            the trader has not confirmed.
    """
    now = now_utc or utcnow()
    found: dict[str, Any] = {}
    if creating or "name" in values:
        found["name"] = " ".join(_text(values.get("name"), "name", NAME_CHARS).split())
    trigger = _trigger(values, None if creating or stored is None else stored["trigger"])
    try:
        found.update(
            routine_kinds.checked(
                values, creating=creating, stored=stored, trigger=trigger, typed=typed
            )
        )
        kind = found.get("kind") or (stored or {}).get("kind") or "ai"
        found.update(_task(values, creating, kind))
        found.update(_when(values, creating, trigger, now))
        if "enabled" in values:
            found["enabled"] = _switch(values, None if creating else stored, now)
        if creating or "options" in values:
            asked = routine_kinds.options_asked(kind, values.get("options"))
            found["options"] = {
                **_options(asked, trigger, kind),
                **_reporting(values.get("options"), (stored or {}).get("options") or {}, user_id),
            }
        found.update(routine_kinds.approval(values, found, None if creating else stored))
    except routine_kinds.KindRefusal as refusal:
        raise RoutineRefusal(str(refusal)) from None
    found.update(_limit(values, creating))
    if not creating and ("schedule" in found or found.get("enabled") is True):
        found["due_from"] = now
    return found


def described(routine: Mapping[str, Any]) -> str:
    """A routine's trigger in words."""
    trigger = routine.get("trigger") or "schedule"
    if trigger != "schedule":
        return triggers.describe(trigger, routine.get("event"))
    return schedules.describe(schedules.checked(routine["schedule"]))


def ist_label(when_utc: datetime) -> str:
    """A moment as the run's opening says it: ``09:20 IST on Mon 7 Dec``."""
    local = when_utc.replace(tzinfo=UTC).astimezone(IST)
    return f"{local:%H:%M} IST on {local:%a} {local.day} {local:%b}"


def opening(
    name: str,
    task: str,
    scheduled_for: datetime,
    now_utc: datetime,
    *,
    alone: bool = False,
    held_back: bool = False,
) -> str:
    """The message a run's turn starts with.

    Args:
        alone: The run trades on its own.
        held_back: The routine trades on its own, but this run started too late to.
    """
    text = f"[Routine] {name}, the run for {ist_label(scheduled_for)}. Task: {task}"
    late = now_utc - scheduled_for
    minutes = routine_trading.minutes_late(late)
    if late > timedelta(minutes=2):
        text += f" (started {minutes} minutes after its time)"
    if alone:
        text += (
            f"\nThe trader lets this routine trade on its own: up to "
            f"{routine_trading.CALLS_PER_RUN} order calls in this run go through without "
            "waiting for their approval, and the risk limits still apply."
        )
    elif held_back:
        text += (
            f"\nThe trader lets this routine trade on its own, but this run started {minutes} "
            f"minutes after its time, more than {routine_trading.ON_TIME_MINUTES} minutes "
            "late, so every order call in it waits for the trader's approval."
        )
    return text


def chat_title(name: str, scheduled_for: datetime) -> str:
    local = scheduled_for.replace(tzinfo=UTC).astimezone(IST)
    return f"{name}, {local:%a} {local.day} {local:%b} {local:%H:%M}"[:80]


def _spaced_until(routine: agent_db.ScheduledRoutine) -> datetime | None:
    if routine.failures < FAILURES_BEFORE_SPACING or routine.failed_at is None:
        return None
    gap = FIRST_SPACING if routine.failures == FAILURES_BEFORE_SPACING else LATER_SPACING
    return routine.failed_at + gap


@dataclass(frozen=True)
class Run:
    """A routine's run, recorded and about to start.

    ``opening`` is the first message of a call, an event or a test; a
    scheduled run's is written when it starts. ``once`` is a one-time
    routine's schedule when this is its run: once it starts or fails, the
    routine is turned off while that is still its schedule.
    """

    id: int
    routine_id: int
    user_id: str
    bot_id: int | None
    name: str
    task: str
    options: Mapping[str, Any]
    scheduled_for: datetime
    once: Mapping[str, Any] | None = None
    search_words: str = ""
    source: str = "schedule"
    opening: str = ""
    kind: str = "ai"


def with_search_words(values: Mapping[str, Any], *typed: str) -> dict[str, Any]:
    """``values`` with the words its runs search with, when they set the task.

    SECURITY: ``typed`` holds only what the trader typed; see
    :class:`agent_db.AgRoutine`.
    """
    if "task" not in values:
        return dict(values)
    words = "\n".join(text.strip() for text in typed if text and text.strip())
    return {**values, "search_words": words[:SEARCH_WORDS_CHARS]}


def settled(run: Run) -> None:
    """Turn off a one-time routine its run took, and tell the page its routines changed."""
    if run.once is not None:
        agent_db.finish_once_routine(run.routine_id, run.once)
    events.routines_changed()


def fail_run(run: Run, reason: str) -> None:
    """Record that a run could not start, and keep the routine's one failure item up to date."""
    failures = agent_db.settle_routine_run(run.id, run.routine_id, "failed", outcome=reason)
    inbox.routine_failed(run.user_id, run.bot_id, run.routine_id, run.name, reason, failures)
    settled(run)


def start_run(run: Run, start_turn: TurnStarter, now: datetime) -> TurnStart:
    """Open a run's chat under its bot and start its turn there, then record how it went.

    A turn refused as busy is tried again on the next tick: a scheduled run
    gives its time back, and a call's or an event's run goes back to wait.
    """
    chat, error = agent_db.create_conversation(
        run.user_id, title=chat_title(run.name, run.scheduled_for), bot_id=run.bot_id
    )
    if chat is None:
        outcome = TurnStart(reason=error or "Could not open the run's chat.")
    else:
        late = now - run.scheduled_for
        alone = routine_trading.trades_alone(run.options, run.source, kind=run.kind, late=late)
        held_back = not alone and routine_trading.trades_alone(
            run.options, run.source, kind=run.kind
        )
        message = (
            run.opening
            or opening(run.name, run.task, run.scheduled_for, now, alone=alone, held_back=held_back)
        ) + f"\n\n{reports.RULES}"
        agent_db.mark_run_chat(chat["id"], run.routine_id)
        options = {key: value for key, value in run.options.items() if key not in DELIVERY_OPTIONS}
        options["search_words"] = run.search_words
        if run.options.get("send_to"):
            options[report_delivery.SENT_AS_TEXT] = True
        if alone:
            options[routine_trading.OPTION] = run.routine_id
        try:
            outcome = start_turn(run.user_id, chat["id"], message, options, ORIGIN)
        except Exception:
            logger.exception("Could not start a run of routine %s", run.routine_id)
            outcome = TurnStart(reason="The run could not start.")
        if not outcome.started:
            agent_db.delete_conversation(chat["id"], run.user_id)
    if outcome.busy:
        if run.source in agent_db.CALLED_SOURCES:
            agent_db.return_waiting_run(run.id)
        else:
            agent_db.release_routine_run(run.id)
        return outcome
    if outcome.started and chat is not None:
        agent_db.settle_routine_run(
            run.id, run.routine_id, "started", conversation_id=chat["id"], started_at=now
        )
        inbox.routine_recovered(run.routine_id)
        if run.source == "schedule":
            agent_db.spend_routine_run(run.routine_id)
        settled(run)
    else:
        fail_run(run, outcome.reason)
    return outcome


def lane(kind: str, woken: object | None = None) -> run_queue.Lane:
    """The background slot a routine of ``kind`` runs in; an AI one for a check that already
    found something (``woken``, what its queued run carries)."""
    return run_queue.Lane.AI if kind == "ai" or woken is not None else run_queue.Lane.CODE


def start(
    run: Run,
    start_turn: TurnStarter,
    now: datetime,
    slot: run_queue.Slot,
    woken: object | None = None,
) -> TurnStart:
    """Start a run of any kind in ``slot``: a turn, a code run or a check on the shared runner,
    or the turn a check that found something (``woken``) wakes."""
    if run.kind == "ai":
        return start_run(run, slot.starter(start_turn), now)
    from services.agent import routine_jobs

    return routine_jobs.start(run, start_turn, now, slot, woken)


APPROVAL_LINE = "Waiting for your approval in the Inbox"


def waiting_line(routine_id: int, user_id: str) -> dict[str, Any] | None:
    """What the routine's run waits for, for its card; None when it waits for nothing.

    Its running turn waiting for the trader to answer a request, which keeps
    that turn's background slot, reads as such (``ahead`` null); otherwise a
    run waiting for a free slot says how many wait ahead of it.
    """
    last_chat = agent_db.routine_last_chat(routine_id)
    turn = live_turns.running(last_chat, user_id) if last_chat is not None else None
    if turn is not None and turn.waits_on_trader:
        return {"ahead": None, "line": APPROVAL_LINE}
    return run_queue.waiting_line(routine_id)


def last_run_answering(routine_id: int, user_id: str) -> bool:
    """Whether the chat of the routine's newest started run, a test's included, is answering."""
    last_chat = agent_db.routine_last_chat(routine_id)
    return last_chat is not None and live_turns.busy(last_chat, user_id)


def _running(routine_id: int, user_id: str) -> bool:
    """Whether a run of the routine is starting or answering, read now."""
    return agent_db.routine_run_open(routine_id) or last_run_answering(routine_id, user_id)


def _pass_by(
    routine: agent_db.ScheduledRoutine, due: datetime, once: bool, status: str, reason: str
) -> None:
    """Record a due time that will not run, and turn a one-time routine off with it."""
    if status == "skipped":
        agent_db.skip_routine_time(routine.id, routine.user_id, due, reason)
    else:
        agent_db.claim_routine_run(routine.id, routine.user_id, due, status, outcome=reason)
    if once:
        agent_db.finish_once_routine(routine.id, routine.schedule)
    events.routines_changed()


def _held(routine: agent_db.ScheduledRoutine, due: datetime, now: datetime, once: bool) -> bool:
    """Whether a due time does not run now: recorded missed or skipped, or left for the next tick."""
    if now - due > LATE_LIMIT:
        _pass_by(
            routine, due, once, "missed", f"Missed: OpenAlgo was not running at {ist_label(due)}."
        )
        return True
    if _running(routine.id, routine.user_id):
        _pass_by(routine, due, once, "skipped", BUSY if routine.kind == "ai" else STILL_GOING)
        return True
    if routine.kind == "code":
        return False
    limit = routine_limits.state(routine, now)
    if limit is routine_limits.Limit.REACHED:
        _pass_by(routine, due, once, "skipped", routine_limits.reason(routine.ai_runs_per_day))
        routine_limits.tell_once(routine, now, ORIGIN)
    return limit is not routine_limits.Limit.OPEN


def _due(
    routine: agent_db.ScheduledRoutine, start_turn: TurnStarter, now: datetime
) -> run_queue.Work | None:
    """The routine's due time as work for the queue, or None when it does not run now."""
    try:
        schedule = schedules.checked(routine.schedule)
    except schedules.ScheduleRefusal:
        logger.warning("Routine %s has a schedule that is no longer valid", routine.id)
        return None
    since = max(
        moment
        for moment in (routine.created_at, routine.last_scheduled, routine.due_from)
        if moment is not None
    )
    due = schedules.latest_due(schedule, now, since, trading_day)
    if due is None:
        return None
    spaced = _spaced_until(routine)
    if spaced is not None and now < spaced:
        return None
    once = schedule.kind == "once"
    if _held(routine, due, now, once):
        return None
    work_key = run_queue.key(run_queue.ROUTINE, routine.id)
    woken = run_queue.carried(work_key, due)
    return run_queue.Work(
        key=work_key,
        due=due,
        lane=lane(routine.kind, woken),
        owner=run_queue.Owner(routine.user_id, routine.bot_id),
        start=lambda slot: _claim_and_start(routine, due, once, start_turn, now, slot, woken),
        skip=lambda when, reason: _pass_by(routine, when, once, "skipped", reason),
        routine_id=routine.id,
        newer_due_replaces=True,
    )


def _claim_and_start(
    routine: agent_db.ScheduledRoutine,
    due: datetime,
    once: bool,
    start_turn: TurnStarter,
    now: datetime,
    slot: run_queue.Slot,
    woken: object | None,
) -> bool:
    if not agent_db.bot_automations_on(routine.bot_id):
        return False
    run_id = agent_db.claim_routine_run(
        routine.id, routine.user_id, due, "starting", ai=routine.kind == "ai"
    )
    if run_id is None:
        return False
    run = Run(
        run_id,
        routine.id,
        routine.user_id,
        routine.bot_id,
        routine.name,
        routine.task,
        routine.options,
        due,
        once=routine.schedule if once else None,
        search_words=routine.search_words,
        kind=routine.kind,
    )
    return start(run, start_turn, now, slot, woken).started


def due_work(start_turn: TurnStarter, now_utc: datetime | None = None) -> list[run_queue.Work]:
    """Each routine whose time has come, as work for the background run queue."""
    now = now_utc or utcnow()
    found = []
    for routine in agent_db.scheduled_routines():
        try:
            work = _due(routine, start_turn, now)
        except Exception:
            logger.exception("Could not run routine %s", routine.id)
            continue
        if work is not None:
            found.append(work)
    return found


def run_due(start_turn: TurnStarter, now_utc: datetime | None = None) -> int:
    """Start the routines whose time has come that the queue has room for; how many started."""
    now = now_utc or utcnow()
    return run_queue.offer(lambda: due_work(start_turn, now), now, {run_queue.ROUTINE})


def run_now(
    routine_id: int, user_id: str, start_turn: TurnStarter
) -> tuple[TurnStart | None, str | None]:
    """Start a routine's run at once, outside its schedule.

    A webhook or event routine's run is a test: its opening says nothing
    came, and asks the bot not to touch any order. It is refused while a run
    of the routine is starting or answering, or while its bot's automations
    are off or Pause all is on; the daily limit on AI runs neither holds it
    back nor counts it. It takes a free background slot ahead of the runs
    waiting for one, and is busy when none is free.

    Returns:
        ``(outcome, error)``: :data:`agent_db.ROUTINE_NOT_FOUND` for no such routine.
    """
    routine = agent_db.get_routine(routine_id, user_id)
    if routine is None:
        return None, agent_db.ROUTINE_NOT_FOUND
    try:
        switched_on = agent_db.automations_on_now(routine["bot_id"])
    except SQLAlchemyError:
        agent_db.db_session.rollback()
        logger.exception("Could not read the automation switches")
        return None, SWITCH_UNREAD
    if not switched_on:
        return None, PAUSED
    if _running(routine_id, user_id):
        return None, STILL_RUNNING
    needs = lane(routine["kind"])
    slot = run_queue.claim(needs, run_queue.Owner(user_id, routine["bot_id"]))
    if slot is None:
        return TurnStart(busy=True, reason=run_queue.full_sentence(needs)), None
    try:
        return _start_now(routine, user_id, start_turn, slot)
    finally:
        slot.done_starting()


def _start_now(
    routine: Mapping[str, Any], user_id: str, start_turn: TurnStarter, slot: run_queue.Slot
) -> tuple[TurnStart | None, str | None]:
    routine_id = int(routine["id"])
    now = utcnow()
    run_id = agent_db.claim_routine_run(
        routine_id, user_id, now, "starting", manual=True, ai=routine["kind"] == "ai"
    )
    if run_id is None:
        return None, "A run of this routine is starting now."
    trigger = routine.get("trigger") or "schedule"
    run = Run(
        run_id,
        routine_id,
        user_id,
        routine["bot_id"],
        routine["name"],
        routine["task"],
        routine["options"],
        now,
        search_words=agent_db.routine_search_words(routine_id, user_id),
        source="manual",
        opening=(
            ""
            if trigger == "schedule" or routine["kind"] != "ai"
            else triggers.trial_opening(routine["name"], routine["task"], trigger)
        ),
        kind=routine["kind"],
    )
    return start(run, start_turn, now, slot), None


@dataclass(frozen=True)
class DayRuns:
    """A scheduled routine's times on one IST day after now, as the clock would take them.

    Attributes:
        day: The IST day.
        starting: The runs it starts, naive UTC, in order.
        skipped: The times past its daily limit on AI runs, naive UTC, in order.
    """

    day: date
    starting: list[datetime]
    skipped: list[datetime]


def run_days(
    routine: Mapping[str, Any],
    first: date,
    last: date,
    now_utc: datetime,
    *,
    left: int | None,
    used_today: Callable[[], int],
    open_on: schedules.TradingDay,
) -> Iterator[DayRuns]:
    """Each IST day from ``first`` to ``last`` on which a scheduled routine has times after now.

    A day's times past its daily limit on AI runs (today, the limit less
    ``used_today()``, the runs already counted) are skipped, and do not count
    down ``left``, the runs its repeat has left; the days end with its last
    run. ``first`` is today when ``left`` is counted, so no run is left out.
    """
    schedule = schedules.checked(routine["schedule"])
    limit = routine["ai_runs_per_day"] if routine.get("kind", "ai") == "ai" else None
    today = ist_today(now_utc)
    ends = schedules.only_day(schedule)
    for day, times in schedules.days_of(schedule, first, min(last, ends or last), open_on):
        ahead = [moment for moment in times if moment > now_utc]
        room = len(ahead) if limit is None else limit - (used_today() if day == today else 0)
        starting, skipped = ahead[: max(room, 0)], ahead[max(room, 0) :]
        if left is not None:
            if len(starting) >= left:
                starting, skipped = starting[: max(left, 0)], []
            left -= len(starting)
        if starting or skipped:
            yield DayRuns(day, starting, skipped)
        if left is not None and left <= 0:
            return


def next_times(
    routine: Mapping[str, Any],
    now_utc: datetime,
    count: int = 1,
    *,
    as_if_on: bool = False,
    used_today: Callable[[], int] | None = None,
) -> list[datetime]:
    """A scheduled routine's next ``count`` runs, as the clock will start them.

    Times past its daily limit on AI runs and runs past what its repeat has
    left are left out. A routine that is off has none, unless ``as_if_on``:
    then they are the runs it would start if turned on now, where a repeat
    that made all its runs starts again.

    Args:
        routine: The routine as listed.
        now_utc: Now.
        count: How many runs at most.
        as_if_on: Answer for a routine that is off as if it were turned on.
        used_today: The AI runs already counted today; read when not given.
    """
    on = bool(routine.get("enabled"))
    if routine.get("trigger", "schedule") != "schedule" or not (on or as_if_on):
        return []
    left = routine.get("runs_left")
    if not on and left == 0:
        left = routine["schedule"].get("repeat") or None
    counted = used_today or cache(lambda: routine_limits.runs_today(routine["id"], now_utc) or 0)
    today = ist_today(now_utc)
    found: list[datetime] = []
    for day_runs in run_days(
        routine,
        today,
        today + timedelta(days=schedules.LOOKAHEAD_DAYS),
        now_utc,
        left=left,
        used_today=counted,
        open_on=trading_day,
    ):
        found.extend(day_runs.starting)
        if len(found) >= count:
            break
    return found[:count]


@dataclass(frozen=True)
class Preview:
    """A schedule as it would be stored, in words, with its next times.

    Attributes:
        schedule: The stored form.
        described: The rule in words.
        upcoming: The next :data:`PREVIEW_TIMES` times, naive UTC.
        runs_per_day: How many times it comes due on an IST day it runs.
    """

    schedule: schedules.Schedule
    described: str
    upcoming: list[datetime]
    runs_per_day: int


def preview(raw: Any, now_utc: datetime | None = None) -> Preview:
    """What a schedule sent in words or as fields would be, before it is saved.

    Raises:
        RoutineRefusal: It is not a schedule; the message says what is.
    """
    now = now_utc or utcnow()
    schedule = schedule_of(raw, now)
    count = min(PREVIEW_TIMES, schedule.repeat) if schedule.repeat else PREVIEW_TIMES
    return Preview(
        schedule=schedule,
        described=schedules.describe(schedule),
        upcoming=schedules.upcoming(schedule, now, trading_day, count),
        runs_per_day=schedules.busiest_day(schedule),
    )
