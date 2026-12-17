"""Code runs and checks, on a shared runner beside the clock.

The clock records a code routine's or a check's run as it records any run, then
hands it here with a code slot of the background run queue (``run_queue``),
which it holds until its job ends. It runs on a shared pool of
:data:`RUNNING_AT_ONCE` workers, one per code slot, so a script that takes a
minute never holds up the clock's other work.

- A code run (``routine_code``) calls OpenAlgo's API with a key of its own
  that ends with it (``routine_keys``). What it prints, with its order calls,
  is kept in a chat of the run's own under the bot and reported into the bot's
  chat and the routine's "Also send to" channels (``reports``), read by its
  last line as an AI run's answer is (``NOTHING NEW`` stays quiet). A run that
  prints nothing and makes no order call is recorded quietly and delivers
  nothing; a run that fails after an order call still keeps its order calls.
- A check runs its Python, or reads its page (``routine_pages``). One that
  finds nothing is recorded quietly; one that finds something wakes the bot
  with the task and the findings, as a turn of the routine that the daily
  limit counts, in an AI slot of its own. With no AI slot free, or the turn
  refused as busy, the check does not run again: what it found waits with its
  run in the queue (:class:`Woken`) and is handed to the turn when a slot
  frees, unless the run waits too long and is skipped. A page's new text is
  kept once the woken turn starts or fails, so a run skipped meanwhile leaves
  the change for the next one.

SECURITY: what a script printed may be text it read from anywhere, so it is
stored as the routine's outside text (``wrap_outside_event``) on the run's
opening, never as the bot's own answer. The turn a check wakes never trades on
its own: its orders wait for the trader, as a webhook's do.

Quiet runs one after another share a row. A run that fails (an exit code
other than 0, its time limit, its output or memory cap, a page that cannot be
read) is recorded failed with why. The Inbox opens the routine's one failure
item when :data:`FAILURES_TOLD` runs in a row have failed and keeps it up to
date after that; a run that goes well settles it and starts the count again.
The clock spaces out a routine's runs after three failures in a row, as for
any routine.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any

from flask import Flask, has_app_context
from flask.globals import app_ctx

from database import agent_db
from services.agent import (
    events,
    inbox,
    page_reader,
    reports,
    routine_code,
    routine_keys,
    routine_kinds,
    routine_pages,
    routines,
    run_queue,
)
from services.agent.prompts import wrap_outside_event
from services.agent.unattended import TurnStart, TurnStarter
from utils.db_sessions import session_cleanup
from utils.logging import get_logger
from utils.loopback import loopback_url
from utils.shared_executors import get_executor

logger = get_logger(__name__)

POOL = "agent-routine-code"
RUNNING_AT_ONCE = run_queue.MAX_CODE_RUNS
FAILURES_TOLD = routines.FAILURES_BEFORE_SPACING
STOPPING = "OpenAlgo is stopping, so the run did not start."
BROKE = "The run broke inside OpenAlgo; its log says why."
PRINTED_NOTHING = "Printed nothing, so nothing was sent."
CODE_OUTPUT = "code"
FOUND_NOTHING = "The check found nothing to wake the bot for."
NOTHING_SAID = "(the check said nothing more)"

_stop_registered = threading.Event()


@dataclass(frozen=True)
class Woken:
    """What a check found, kept with its run while the turn it wakes waits for an AI slot.

    Attributes:
        found: What the check said, for the turn's opening.
        report: The check's output, errors and time, for the run's row.
        page: For a page check, ``(url, state)`` to keep once the turn starts or fails.
    """

    found: str
    report: agent_db.RunReport
    page: tuple[str, dict[str, Any]] | None = None


def submit(work: Callable[..., None], *args: Any) -> None:
    """Hand ``work`` to the shared pool."""
    get_executor(POOL, RUNNING_AT_ONCE).submit(work, *args)


def _give_back(run: routines.Run) -> None:
    if run.source in agent_db.CALLED_SOURCES:
        agent_db.return_waiting_run(run.id)
    else:
        agent_db.release_routine_run(run.id)


def _stop_with_openalgo() -> None:
    if _stop_registered.is_set():
        return
    _stop_registered.set()
    try:
        from utils.shutdown import register_shutdown_hook

        register_shutdown_hook(routine_code.stop_all, name="routine-code", budget_s=10.0)
    except Exception:
        logger.exception("Could not make the routines' code stop with OpenAlgo")


def start(
    run: routines.Run,
    start_turn: TurnStarter,
    now: datetime,
    slot: run_queue.Slot,
    woken: object | None = None,
) -> TurnStart:
    """Start a code run or a check on the shared pool, holding ``slot`` until it ends; or,
    for a check that already found something (``woken``), the turn it wakes, in ``slot``."""
    if isinstance(woken, Woken):
        return start_woken(run, woken, start_turn, now, slot)
    _stop_with_openalgo()
    app = app_ctx.app if has_app_context() else None
    slot.keep()
    try:
        submit(_job, app, run, start_turn, now, slot)
    except RuntimeError:
        slot.release()
        _give_back(run)
        return TurnStart(reason=STOPPING)
    return TurnStart(started=True)


def _job(
    app: Flask | None,
    run: routines.Run,
    start_turn: TurnStarter,
    now: datetime,
    slot: run_queue.Slot,
) -> None:
    try:
        with app.app_context() if app is not None else nullcontext(), session_cleanup():
            _work(run, start_turn, now)
    finally:
        slot.release()


def _work(run: routines.Run, start_turn: TurnStarter, now: datetime) -> None:
    try:
        held = agent_db.routine_work(run.routine_id)
        if held is None:
            return
        if held.kind == "code":
            _code(run, held, now)
        elif held.check_spec.get("type") == "url":
            _page(run, held, start_turn, now)
        else:
            _check(run, held, start_turn, now)
    except Exception:
        logger.exception("Run %s of routine %s broke", run.id, run.routine_id)
        _failed(run, BROKE, agent_db.RunReport(), now)


def _code(run: routines.Run, held: agent_db.RoutineWork, now: datetime) -> None:
    late = now - run.scheduled_for
    refusal = routine_kinds.order_refusal(held, run.source, late)
    outcome, report = _execute(
        run, held, refusal, lambda: routine_kinds.fresh_refusal(run.routine_id, run.source, late)
    )
    if not outcome.ok:
        reason = outcome.failure()
        told = answer(outcome.output, report.orders, reason) if report.orders else ""
        chat = _deliver(run, told) if told else None
        _failed(run, reason, report, now, conversation_id=chat)
        _report(chat, told)
        return
    if not outcome.output.strip() and not report.orders:
        _quiet(run, PRINTED_NOTHING, report, now)
        return
    late_note = refusal if refusal == routine_kinds.late_refusal(late) else ""
    said = answer(outcome.output, report.orders, late_note)
    chat = _deliver(run, said)
    agent_db.settle_routine_run(
        run.id, run.routine_id, "ran", conversation_id=chat, started_at=now, report=report
    )
    inbox.routine_recovered(run.routine_id)
    _report(chat, said)
    _spent(run)


def _check(
    run: routines.Run, held: agent_db.RoutineWork, start_turn: TurnStarter, now: datetime
) -> None:
    outcome, report = _execute(run, held, routine_kinds.CHECKS_READ, None)
    if not outcome.ok:
        _failed(run, outcome.failure(), report, now)
        return
    said = routine_kinds.verdict(outcome.output)
    if not said.wakes:
        _quiet(run, FOUND_NOTHING, report, now)
        return
    _wake(run, start_turn, now, Woken(said.context, report))


def _page(
    run: routines.Run, held: agent_db.RoutineWork, start_turn: TurnStarter, now: datetime
) -> None:
    url = held.check_spec.get("url", "")
    try:
        reading = routine_pages.read(url, held.check_state, now)
    except page_reader.PageUnreadable as unreadable:
        _failed(run, f"The page could not be read: {unreadable.message}", agent_db.RunReport(), now)
        return
    if not reading.wakes:
        if reading.outcome == routine_pages.FIRST_READ:
            agent_db.save_check_state(run.routine_id, url, reading.state)
        _quiet(run, reading.outcome, agent_db.RunReport(), now)
        return
    findings = routine_pages.findings(url, reading, held.check_state.get("at", ""))
    woken = Woken(findings, agent_db.RunReport(output=reading.diff), (url, dict(reading.state)))
    _wake(run, start_turn, now, woken)


def _execute(
    run: routines.Run,
    held: agent_db.RoutineWork,
    refusal: str,
    recheck: Callable[[], str] | None,
) -> tuple[routine_code.Outcome, agent_db.RunReport]:
    """Run the routine's Python with a key of the run's own; what it did.

    Args:
        refusal: Why its order calls are refused; empty to let ``recheck`` decide.
        recheck: Why an order call is refused, asked at each one.
    """
    seconds = held.time_limit or routine_code.TIME_LIMIT
    key = routine_keys.issue(
        run.user_id, run.routine_id, seconds=seconds, refusal=refusal, recheck=recheck
    )
    try:
        outcome = routine_code.run(
            held.code, seconds=seconds, handed={"api_key": key, **handed(run)}
        )
    finally:
        orders = routine_keys.end(key)
    report = agent_db.RunReport(
        output=outcome.output,
        errors=outcome.errors,
        duration_ms=int(outcome.seconds * 1000),
        orders=tuple(orders),
    )
    return outcome, report


def handed(run: routines.Run) -> dict[str, Any]:
    """What the script finds in ``openalgo_routine`` besides its key: the run, and its call or event."""
    call = None
    if run.source in agent_db.CALLED_SOURCES and run.opening:
        try:
            call = json.loads(run.opening)
        except ValueError:
            call = None
    return {
        "host": loopback_url(),
        "routine": run.routine_id,
        "name": run.name,
        "source": run.source,
        "scheduled_for": run.scheduled_for.replace(tzinfo=UTC).isoformat(),
        "call": call,
    }


def answer(output: str, orders: tuple[dict[str, Any], ...], note: str = "") -> str:
    """What a code run's chat and its report say: what it printed, its order calls, then a note."""
    parts = [output.strip()] if output.strip() else []
    if orders:
        parts.append("Order calls:\n" + "\n".join(f"- {order_line(order)}" for order in orders))
    if note:
        parts.append(note)
    return "\n\n".join(parts)


def order_line(order: dict[str, Any]) -> str:
    """One order call in words."""
    what = " ".join(
        str(order[name]) for name in ("action", "quantity", "symbol") if order.get(name)
    )
    line = f"{order.get('call', 'order')} {what}".strip() + f": {order.get('result', '')}"
    if order.get("orderid"):
        line += f", order {order['orderid']}"
    if order.get("pending_order_id"):
        line += f", waiting in the Action Center as {order['pending_order_id']}"
    if order.get("sandbox"):
        line += ", in the Sandbox"
    if order.get("message"):
        line += f". {order['message']}"
    return line


def _opening(run: routines.Run) -> str:
    return (
        f"[Routine] {run.name}, the run for {routines.ist_label(run.scheduled_for)}. Its code ran."
    )


def _deliver(run: routines.Run, text: str) -> int | None:
    """Open the run's chat with what it said, as the routine's outside text; its id."""
    chat, error = agent_db.create_conversation(
        run.user_id,
        title=routines.chat_title(run.name, run.scheduled_for),
        bot_id=run.bot_id,
        kind="run",
        routine_id=run.routine_id,
    )
    if chat is None:
        logger.warning("Could not open the chat of run %s: %s", run.id, error)
        return None
    opening = _opening(run)
    said = wrap_outside_event(CODE_OUTPUT, text, routine=run.name)
    agent_db.add_message(
        chat["id"], "user", f"{opening}\n\n{said}", origin=agent_db.CODE_RUN_ORIGIN
    )
    events.turn_ended(chat["id"])
    return int(chat["id"])


def _report(chat: int | None, text: str) -> None:
    """Report a code run's printed text into the bot's chat, as an AI run's answer is."""
    if chat is None:
        return
    run = agent_db.run_of_chat(chat)
    if run is not None:
        reports.report(run, reports.read(text))


def _wake(run: routines.Run, start_turn: TurnStarter, now: datetime, woken: Woken) -> TurnStart:
    """Start the bot's turn a check woke, in an AI slot of its own.

    With none free, the run gives its time back and waits in the queue with
    ``woken``; Run now's run is recorded skipped with why, as nothing offers
    it again.
    """
    slot = run_queue.claim(run_queue.Lane.AI, run_queue.Owner(run.user_id, run.bot_id))
    if slot is None:
        reason = run_queue.full_sentence(run_queue.Lane.AI)
        if run.source == "manual":
            agent_db.settle_routine_run(
                run.id,
                run.routine_id,
                "skipped",
                outcome=reason,
                started_at=now,
                report=woken.report,
            )
            routines.settled(run)
        else:
            with _handing_back(run, woken, now):
                _give_back(run)
        return TurnStart(busy=True, reason=reason)
    try:
        return start_woken(run, woken, start_turn, now, slot)
    finally:
        slot.done_starting()


def start_woken(
    run: routines.Run,
    woken: Woken,
    start_turn: TurnStarter,
    now: datetime,
    slot: run_queue.Slot,
) -> TurnStart:
    """Start the bot's turn with the task and what the check found, in ``slot``; its orders
    wait for the trader. A turn refused as busy waits in the queue with ``woken``."""
    agent_db.wake_routine_run(run.id, woken.report)
    opening = (
        routines.opening(run.name, run.task, run.scheduled_for, now)
        + "\n\n"
        + wrap_outside_event("check", woken.found or NOTHING_SAID, routine=run.name)
    )
    with _handing_back(run, woken, now) as place:
        outcome = routines.start_run(replace(run, opening=opening), slot.starter(start_turn), now)
        place.kept = outcome.busy
    if not outcome.busy and woken.page is not None:
        agent_db.save_check_state(run.routine_id, *woken.page)
    return outcome


def _handing_back(
    run: routines.Run, woken: Woken, now: datetime
) -> AbstractContextManager[run_queue.Place]:
    """The run's place in line, with ``woken``, while it is given back to wait for an AI slot.

    A Run now is never given back: it shares its routine's key with the scheduled run, whose
    place and findings it would take.
    """
    if run.source == "manual":
        return nullcontext(run_queue.Place(kept=False))
    return run_queue.handing_back(
        _key(run), run.scheduled_for, run_queue.Lane.AI, run.routine_id, now, carried=woken
    )


def _key(run: routines.Run) -> str:
    """The run's key in the background run queue."""
    if run.source in agent_db.CALLED_SOURCES:
        return run_queue.key(run_queue.RUN, run.id)
    return run_queue.key(run_queue.ROUTINE, run.routine_id)


def _quiet(run: routines.Run, outcome: str, report: agent_db.RunReport, now: datetime) -> None:
    agent_db.settle_routine_run(
        run.id, run.routine_id, "ran", outcome=outcome, started_at=now, report=report
    )
    inbox.routine_recovered(run.routine_id)
    agent_db.fold_quiet_run(run.id, run.routine_id)
    _spent(run)


def _failed(
    run: routines.Run,
    reason: str,
    report: agent_db.RunReport,
    now: datetime,
    *,
    conversation_id: int | None = None,
) -> None:
    failures = agent_db.settle_routine_run(
        run.id,
        run.routine_id,
        "failed",
        conversation_id=conversation_id,
        outcome=reason,
        started_at=now,
        report=report,
    )
    if failures >= FAILURES_TOLD:
        inbox.routine_failed(run.user_id, run.bot_id, run.routine_id, run.name, reason, failures)
    _spent(run)


def _spent(run: routines.Run) -> None:
    if run.source == "schedule":
        agent_db.spend_routine_run(run.routine_id)
    routines.settled(run)
