"""Routines started from outside a chat: a call to a webhook routine's address, or an event in OpenAlgo.

A call or an event only records a waiting run and rings the clock, so the
caller has its answer at once and every run starts in one place, through the
background run queue (``run_queue``). A delivery that comes again runs once.
One that comes while the routine's previous run is still waiting or answering
is recorded as skipped, and so is one past :data:`RUNS_PER_HOUR` or past the
routine's daily limit on AI runs (``routine_limits``). A waiting run not
started within :data:`WAIT_LIMIT` of its call is recorded skipped too.

An order the run proposes waits for the trader's approval like any other, and
the run cannot change routines or set check-backs: its turn is a routine's. A
code routine's run is handed the call's body or the event's details as data
(``routine_jobs``), is no AI run, and places no order.
"""

from __future__ import annotations

import json
import threading
from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from database import agent_db
from services.agent import (
    clock_bell,
    events,
    order_watches,
    routine_keys,
    routine_limits,
    routines,
    run_queue,
)
from services.agent import routine_triggers as triggers
from services.agent.tools.orders import AGENT_STRATEGY
from services.agent.unattended import TurnStarter
from utils.db_sessions import session_cleanup
from utils.logging import get_logger

logger = get_logger(__name__)

RUNS_PER_HOUR = 30
WAIT_LIMIT = run_queue.MAX_WAIT
#: How far back the audit trail is read for an order a bot placed.
BOT_ORDERS_LOOKBACK = timedelta(days=30)
#: Bot orders remembered from their placing, for an update that beats the audit row.
BOT_ORDERS_REMEMBERED = 2000
UNKNOWN_ADDRESS = "Unknown or replaced webhook address"
PAUSED = routines.PAUSED
BUSY = routines.BUSY
LIMITED = f"Skipped: more than {RUNS_PER_HOUR} calls and events in an hour."
UNCOUNTED = "Skipped: its runs today could not be counted against its daily limit."
TURNED_OFF = "The routine was paused before this run started."
BOT_ARCHIVED = "Its bot was archived before this run started."
AUTOMATIONS_PAUSED = (
    "Not started: its bot's automations, or Pause all, were switched off before it started."
    " Turn them on in OpenAlgo, Agent, Automations."
)

_ORDER_ENDINGS = {
    "complete": ("order_filled", "filled"),
    "rejected": ("order_rejected", "was rejected"),
    "cancelled": ("order_cancelled", "was cancelled"),
}

_subscribed = threading.Event()
_subscribe_lock = threading.Lock()
_admitting = threading.Lock()
_bot_orders: OrderedDict[str, None] = OrderedDict()
_bot_orders_lock = threading.Lock()


@dataclass(frozen=True)
class Admission:
    """What became of one call or event.

    Attributes:
        status: ``accepted``, ``duplicate`` or ``skipped``.
        run_id: The run it made, or the earlier run of the same delivery.
        reason: Why it was skipped.
        limited: Whether it was skipped for a limit on how many runs, not for
            a run still going.
    """

    status: str
    run_id: int | None = None
    reason: str = ""
    limited: bool = False


def _skip(
    routine: agent_db.CalledRoutine,
    source: str,
    now: datetime,
    reason: str,
    *,
    limited: bool = False,
) -> Admission:
    run_id = agent_db.claim_routine_run(
        routine.id, routine.user_id, now, "skipped", source=source, outcome=reason
    )
    events.routines_changed()
    return Admission("skipped", run_id, reason, limited)


def _past_daily_limit(
    routine: agent_db.CalledRoutine, source: str, now: datetime
) -> Admission | None:
    limit = routine_limits.state(routine, now)
    if limit is routine_limits.Limit.OPEN:
        return None
    if limit is routine_limits.Limit.UNKNOWN:
        return _skip(routine, source, now, UNCOUNTED, limited=True)
    admission = _skip(
        routine, source, now, routine_limits.reason(routine.ai_runs_per_day), limited=True
    )
    routine_limits.tell_once(routine, now, routines.ORIGIN)
    return admission


def _same_body_run(routine_id: int, delivery: str) -> int | None:
    prefix = triggers.same_body_prefix(delivery)
    if prefix is None:
        return None
    for run_id, earlier in agent_db.routine_runs_delivered_as(routine_id, prefix):
        if triggers.repeats(delivery, earlier):
            return run_id
    return None


def admit(
    routine: agent_db.CalledRoutine, source: str, delivery: str, opening: str, now: datetime
) -> Admission:
    """Record a call's or an event's run to wait for the clock, unless it must not run.

    One admission at a time, so two calls at once cannot both find no open
    run and both be recorded to start.
    """
    with _admitting:
        return _admit(routine, source, delivery, opening, now)


def _admit(
    routine: agent_db.CalledRoutine, source: str, delivery: str, opening: str, now: datetime
) -> Admission:
    earlier = agent_db.routine_run_for_delivery(routine.id, delivery) or _same_body_run(
        routine.id, delivery
    )
    if earlier is not None:
        return Admission("duplicate", earlier)
    if agent_db.called_runs_since(routine.id, now - agent_db.CALL_LIMIT_WINDOW) >= RUNS_PER_HOUR:
        return _skip(routine, source, now, LIMITED, limited=True)
    past_limit = None if routine.kind == "code" else _past_daily_limit(routine, source, now)
    if past_limit is not None:
        return past_limit
    if agent_db.routine_run_open(routine.id):
        return _skip(routine, source, now, BUSY)
    # Read after the open runs: a run leaves them only once its chat answers.
    if routines.last_run_answering(routine.id, routine.user_id):
        return _skip(routine, source, now, BUSY)
    run_id = agent_db.claim_routine_run(
        routine.id,
        routine.user_id,
        now,
        "waiting",
        source=source,
        delivery=delivery,
        opening=opening,
        ai=routine.kind != "code",
    )
    if run_id is None:
        return Admission("duplicate", agent_db.routine_run_for_delivery(routine.id, delivery))
    events.routines_changed()
    clock_bell.ring()
    return Admission("accepted", run_id)


def handle_webhook(
    token: str,
    raw: bytes,
    content_type: str,
    headers: Mapping[str, str],
    now_utc: datetime | None = None,
) -> tuple[dict[str, Any], int]:
    """Take one call to a webhook routine's address: the answer's body and status.

    A token that is not one and a token that is not anyone's get the same
    answer, so the answer says nothing about which addresses exist.
    """
    if not triggers.looks_like_token(token):
        return {"status": "error", "message": UNKNOWN_ADDRESS}, 404
    routine = agent_db.routine_by_webhook(triggers.digest(token))
    if routine is None:
        return {"status": "error", "message": UNKNOWN_ADDRESS}, 404
    if not routine.enabled or not routine.automations_on:
        return {"status": "paused", "message": PAUSED}, 409
    payload, refusal = triggers.read_payload(raw, content_type)
    if payload is None:
        return {"status": "error", "message": refusal}, 400
    now = now_utc or routines.utcnow()
    if routine.kind == "code":
        opening = json.dumps({"webhook": payload, "at": _iso(now)})
    else:
        opening = triggers.webhook_opening(routine.name, routine.task, now, payload)
    admission = admit(routine, "webhook", triggers.delivery_of(headers, raw, now), opening, now)
    logger.info("A webhook call to routine %s was %s", routine.id, admission.status)
    if admission.status == "skipped":
        status = 429 if admission.limited else 409
        return {"status": "skipped", "message": admission.reason}, status
    code = 202 if admission.status == "accepted" else 200
    return {"status": admission.status, "run": admission.run_id}, code


@dataclass(frozen=True)
class Happening:
    """An event as event routines read it.

    Attributes:
        on: The :data:`routine_triggers.EVENTS` name it is.
        delivery: What makes it the same event when it comes again.
        happened: Plain words for the opening's first line.
        symbol: The symbol it is about, for a routine that names one.
        details: What the bot reads inside the ``<outside_event>`` block.
        order: The order it is about, if any.
    """

    on: str
    delivery: str
    happened: str
    symbol: str
    details: dict[str, Any]
    order: str = ""


def _mode(event: Any) -> str:
    return "paper (analyze mode)" if getattr(event, "mode", "live") == "analyze" else "live"


def _order(event: Any) -> Happening | None:
    state = order_watches.state_of_update(event)
    ending = _ORDER_ENDINGS.get(state.status)
    if ending is None:
        return None
    on, verb = ending
    orderid = triggers.plain(getattr(event, "orderid", ""), 60)
    if not orderid:
        return None
    what = triggers.plain(f"{state.action} {state.quantity} {state.symbol}", 80)
    return Happening(
        on=on,
        delivery=f"{on}:{orderid}",
        happened=f"order {orderid} ({what}) {verb}",
        symbol=state.symbol.upper(),
        order=orderid,
        details={
            "order": orderid,
            "symbol": state.symbol,
            "exchange": state.exchange,
            "action": state.action,
            "quantity": state.quantity,
            "filled": state.filled,
            "average price": state.average_price or "",
            "reason": state.reason,
            "mode": _mode(event),
        },
    )


def _iso(moment: datetime) -> str:
    return moment.replace(tzinfo=UTC).isoformat()


def _a_bots_strategy(name: Any) -> bool:
    """Whether an order's strategy names a bot's own order or a routine's code."""
    return name == AGENT_STRATEGY or routine_keys.is_routine_strategy(name)


def _placed(event: Any) -> Happening | None:
    if _a_bots_strategy(getattr(event, "strategy", "")):
        return None
    orderid = triggers.plain(getattr(event, "orderid", ""), 60)
    if not orderid:
        return None
    symbol = triggers.plain(getattr(event, "symbol", ""), 60)
    what = triggers.plain(
        f"{getattr(event, 'action', '')} {getattr(event, 'quantity', '')} {symbol}", 80
    )
    return Happening(
        on="order_placed",
        delivery=f"order_placed:{orderid}",
        happened=f"order {orderid} ({what}) was placed",
        symbol=symbol.upper(),
        details={
            "order": orderid,
            "symbol": symbol,
            "exchange": getattr(event, "exchange", ""),
            "action": getattr(event, "action", ""),
            "quantity": getattr(event, "quantity", ""),
            "price type": getattr(event, "pricetype", ""),
            "product": getattr(event, "product", ""),
            "strategy": getattr(event, "strategy", ""),
            "mode": _mode(event),
        },
    )


def _closed(event: Any, now: datetime) -> Happening | None:
    response = getattr(event, "response_data", None)
    if not isinstance(response, Mapping) or response.get("status") != "success":
        return None
    symbol = triggers.plain(getattr(event, "symbol", ""), 60)
    orderid = triggers.plain(getattr(event, "orderid", ""), 60)
    same = orderid or f"{symbol}:{now:%Y%m%d%H%M}"
    return Happening(
        on="position_closed",
        delivery=f"position_closed:{same}",
        happened=(
            f"an order to close your {symbol} position (not yet confirmed filled) was placed"
            if symbol
            else "orders to close your positions (not yet confirmed filled) were placed"
        ),
        symbol=symbol.upper(),
        order=orderid,
        details={
            "symbol": symbol,
            "exchange": getattr(event, "exchange", ""),
            "product": getattr(event, "product", ""),
            "order": orderid,
            "message": " ".join(str(getattr(event, "message", "") or "").split())[:300],
            "mode": _mode(event),
        },
    )


def happening_of(event: Any, now: datetime) -> Happening | None:
    """What an event on the bus means to event routines; None for one they never wait for."""
    topic = getattr(event, "topic", "")
    if topic == "order.update":
        return _order(event)
    if topic == "order.placed":
        return _placed(event)
    if topic == "position.closed":
        return _closed(event, now)
    return None


def trader_of(event: Any) -> str:
    """The trader an event belongs to, from its update or from the API key it came in with."""
    data = getattr(event, "request_data", None)
    if isinstance(data, Mapping) and data.get("user_id"):
        return str(data["user_id"])
    api_key = getattr(event, "api_key", "")
    if not api_key:
        return ""
    from database.auth_db import get_username_by_apikey

    return str(get_username_by_apikey(api_key) or "")


def _asked_by_a_bot(event: Any) -> bool:
    """Whether the request behind ``event`` came from a bot, with an order id or none."""
    if _a_bots_strategy(getattr(event, "strategy", "")):
        return True
    asked = getattr(event, "request_data", None)
    return isinstance(asked, Mapping) and _a_bots_strategy(asked.get("strategy"))


def _note_bot_order(event: Any) -> None:
    if getattr(event, "topic", "") != "order.placed":
        return
    if not _a_bots_strategy(getattr(event, "strategy", "")):
        return
    orderid = str(getattr(event, "orderid", "") or "")
    if not orderid:
        return
    with _bot_orders_lock:
        _bot_orders[orderid] = None
        while len(_bot_orders) > BOT_ORDERS_REMEMBERED:
            _bot_orders.popitem(last=False)


def _a_bots_order(user_id: str, orderid: str, now: datetime) -> bool:
    with _bot_orders_lock:
        if orderid in _bot_orders:
            return True
    return agent_db.touched_by_a_bot(user_id, orderid, now - BOT_ORDERS_LOOKBACK)


def on_event(event: Any, now_utc: datetime | None = None) -> int:
    """The bus's callback for each topic an event routine waits on; how many runs it made.

    An event that names no trader starts nothing, and neither does one about
    an order the bots placed, changed or closed themselves, so a routine's own
    order cannot start it again. Never raises.
    """
    now = now_utc or routines.utcnow()
    _note_bot_order(event)
    if _asked_by_a_bot(event):
        return 0
    happening = happening_of(event, now)
    if happening is None:
        return 0
    accepted = 0
    with session_cleanup():
        try:
            user_id = trader_of(event)
            if not user_id:
                return 0
            if happening.order and _a_bots_order(user_id, happening.order, now):
                return 0
            for routine in agent_db.event_routines(user_id, happening.on):
                wanted = str(routine.event.get("symbol") or "")
                if wanted and wanted != happening.symbol:
                    continue
                opening = (
                    json.dumps(
                        {
                            "event": happening.on,
                            "happened": happening.happened,
                            "details": happening.details,
                            "at": _iso(now),
                        },
                        default=str,
                    )
                    if routine.kind == "code"
                    else triggers.event_opening(
                        routine.name, routine.task, happening.happened, now, happening.details
                    )
                )
                admission = admit(routine, "event", happening.delivery, opening, now)
                accepted += admission.status == "accepted"
        except Exception:
            logger.exception("Could not start the routines waiting for one event")
    return accepted


def subscribe() -> bool:
    """Listen for the events routines wait on, for the life of the process; False when already."""
    from utils.event_bus import bus

    with _subscribe_lock:
        if _subscribed.is_set():
            return False
        for topic in triggers.TOPICS:
            bus.subscribe(topic, on_event, name=f"AgentEventRoutines:{topic}", critical=True)
        _subscribed.set()
    return True


def _limit_owner(waiting: agent_db.WaitingRun) -> routine_limits.Owner:
    return routine_limits.Owner(
        waiting.routine_id, waiting.user_id, waiting.bot_id, waiting.name, waiting.ai_runs_per_day
    )


def _skip_run(waiting: agent_db.WaitingRun, reason: str) -> None:
    """Record a waiting run skipped with ``reason``, unless it was taken meanwhile."""
    if not agent_db.take_waiting_run(waiting.id):
        return
    agent_db.settle_routine_run(waiting.id, waiting.routine_id, "skipped", outcome=reason)
    events.routines_changed()


def _run_of(waiting: agent_db.WaitingRun) -> routines.Run:
    return routines.Run(
        waiting.id,
        waiting.routine_id,
        waiting.user_id,
        waiting.bot_id,
        waiting.name,
        waiting.task,
        waiting.options,
        waiting.scheduled_for,
        search_words=waiting.search_words,
        source=waiting.source,
        opening=waiting.opening,
        kind=waiting.kind,
    )


def _why_ended(waiting: agent_db.WaitingRun) -> str | None:
    """Why a waiting run ends without starting: its routine paused, its bot archived, or its
    bot's automations off; None when none of these holds it."""
    if not waiting.enabled:
        return TURNED_OFF
    if not waiting.bot_live:
        return BOT_ARCHIVED
    if not waiting.automations_on:
        return AUTOMATIONS_PAUSED
    return None


def _may_start(waiting: agent_db.WaitingRun, now: datetime) -> bool | None:
    """Whether a waiting run may start now; None when it ends now without starting: its
    routine or bot is gone or switched off, it waited too long, or the day it would start
    on is full.

    A run whose routine's previous run still answers, or whose day cannot be
    counted, may not start yet.
    """
    ended = _why_ended(waiting)
    if ended is not None:
        if agent_db.take_waiting_run(waiting.id):
            routines.fail_run(_run_of(waiting), ended)
        return None
    if now - waiting.scheduled_for > WAIT_LIMIT:
        _skip_run(waiting, run_queue.WAITED_TOO_LONG)
        return None
    if routines.last_run_answering(waiting.routine_id, waiting.user_id):
        return False
    if waiting.kind == "code":
        return True
    room = routine_limits.room_to_start(_limit_owner(waiting), now)
    if room is routine_limits.Limit.REACHED:
        _skip_run(waiting, routine_limits.reason(waiting.ai_runs_per_day))
        routine_limits.tell_once(_limit_owner(waiting), now, routines.ORIGIN)
        return None
    return room is routine_limits.Limit.OPEN


def _start(
    waiting: agent_db.WaitingRun,
    start_turn: TurnStarter,
    now: datetime,
    slot: run_queue.Slot,
    woken: object | None,
) -> bool:
    if not agent_db.bot_automations_on(waiting.bot_id):
        return False
    if not agent_db.take_waiting_run(waiting.id):
        return False
    return routines.start(_run_of(waiting), start_turn, now, slot, woken).started


def _work(
    waiting: agent_db.WaitingRun, start_turn: TurnStarter, now: datetime, *, held: bool
) -> run_queue.Work:
    work_key = run_queue.key(run_queue.RUN, waiting.id)
    woken = run_queue.carried(work_key, waiting.scheduled_for)
    return run_queue.Work(
        key=work_key,
        due=waiting.scheduled_for,
        lane=routines.lane(waiting.kind, woken),
        owner=run_queue.Owner(waiting.user_id, waiting.bot_id),
        start=lambda slot: _start(waiting, start_turn, now, slot, woken),
        skip=lambda _when, reason: _skip_run(waiting, reason),
        routine_id=waiting.routine_id,
        held=held,
    )


def due_work(start_turn: TurnStarter, now_utc: datetime | None = None) -> list[run_queue.Work]:
    """Each call's and event's run still waiting, as work for the background run queue; held
    while it may not start yet, so it keeps its place."""
    now = now_utc or routines.utcnow()
    found = []
    for waiting in agent_db.waiting_routine_runs():
        try:
            may_start = _may_start(waiting, now)
            if may_start is not None:
                found.append(_work(waiting, start_turn, now, held=not may_start))
        except Exception:
            logger.exception("Could not start run %s", waiting.id)
    return found


def start_waiting(start_turn: TurnStarter, now_utc: datetime | None = None) -> int:
    """Start the call's and event's runs waiting that the queue has room for; how many started."""
    now = now_utc or routines.utcnow()
    return run_queue.offer(lambda: due_work(start_turn, now), now, {run_queue.RUN})
