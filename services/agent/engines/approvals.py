"""The requests an engine turn makes of the trader, and how each one ends.

A bridge call to an order tool, to ``request_mcp_action`` or to a routine tool
that waits for the trader (``routine_code``, ``routine_resume``) is not run when
it arrives. The bridge opens a :class:`PendingRequest` here, parks the call, and
the turn's stream shows an ``engine_request`` card while the engine waits. The
request then ends exactly once:

- the trader answers through ``POST /chat/<run_id>/requests/<request_id>``;
- it expires after :data:`ENGINE_REQUEST_TIMEOUT_S`;
- its turn ends, because the trader pressed Stop, the turn hit a cap, the page
  closed or the server is stopping.

Every end but the trader's allow, an order a scheduled routine allows under
its switch to trade on its own (:func:`allow_for_routine`), and a save or
connector call the chat's Full access level allows (:func:`allow_by_level`),
is a deny. The first end wins under the lock,
so an answer and an expiry that land together give one outcome, and a second
answer gets :class:`AlreadyAnswered`.

The registry is a dict behind a real lock held for bookkeeping only. Nothing
waits here: each request carries the bridge's ``on_decided`` callback, called
outside the lock, which queues the parked call on the bridge's workers.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from services.agent.frames import EngineRequest, EngineRequestResolved
from services.agent.safety import audit
from utils import real_threading
from utils.logging import get_logger

logger = get_logger(__name__)

ENGINE_REQUEST_TIMEOUT_S = 300.0
ANSWERED_KEPT_S = 3600.0
MAX_ANSWERED_KEPT = 1024

ALREADY_ANSWERED = "This request was already answered"
REQUEST_ID_PREFIX = "rq_"
MAX_NOTE_CHARS = 500


class RequestKind(StrEnum):
    """What a parked call would do, as the ``engine_request`` frame's ``kind`` names it.

    ``order`` places, changes or cancels an order. ``connector`` sends to a
    connector. ``confirmation`` is a call an API turn pauses on too, a
    routine's code or its resume, shown exactly as that turn's card shows it.
    ``command`` runs a command on this computer, from any model kind.
    """

    ORDER = "order"
    CONNECTOR = "connector"
    CONFIRMATION = "confirmation"
    COMMAND = "command"


class Source(StrEnum):
    """Who or what ended a request. Every source but ``user``, ``routine`` and ``level`` denies."""

    USER = "user"
    ROUTINE = "routine"
    LEVEL = "level"
    TIMEOUT = "timeout"
    DISCONNECT = "disconnect"
    TURN_END = "turn_end"
    ASKED = "asked"


class UnknownRequest(Exception):
    """No such request for this trader and run; the route answers 404."""


class AlreadyAnswered(Exception):
    """The request ended already; the route answers 409 :data:`ALREADY_ANSWERED`."""


@dataclass(frozen=True)
class Asker:
    """The bridge session and engine turn a request comes from."""

    session_id: str
    run_id: str
    user_id: str
    conversation_id: int | str | None
    engine_kind: str


@dataclass(frozen=True)
class Ask:
    """What the trader's card shows for one gated call.

    Attributes:
        kind: Order, connector or confirmation.
        tool: The bare tool name the engine called.
        server: The connector key for a connector request.
        args: The arguments as the card shows them.
        summary: One sentence saying what approving does.
        missing: Arguments the call lacks.
        paper: An order that goes to the sandbox because the bot trades on paper.
        level: The chat's approval level in words, as the card shows it.
    """

    kind: RequestKind
    tool: str
    server: str | None
    args: Mapping[str, Any]
    summary: str
    missing: tuple[str, ...]
    paper: bool = False
    level: str | None = None


@dataclass(frozen=True)
class PendingRequest:
    """One call waiting for the trader.

    Attributes:
        request_id: What the answer names.
        session_id: The bridge session that parked the call.
        run_id: The engine turn, as the stream's ``start`` frame named it.
        user_id: The trader the turn belongs to; only they may answer.
        conversation_id: The conversation, for the audit row.
        engine_kind: The engine that asked, for the audit row.
        kind: Order, connector or confirmation.
        tool: The bare tool name.
        server: The connector key for a connector request.
        args: The arguments as the card shows them.
        summary: One sentence saying what approving does.
        missing: Arguments the call lacks.
        expires_at: Epoch seconds, for the card's countdown.
        deadline: ``time.monotonic()`` seconds after which it is denied.
        on_decided: The bridge's callback, called once, outside the lock.
        paper: An order that goes to the sandbox because the bot trades on paper.
        level: The chat's approval level in words, as the card shows it.
    """

    request_id: str
    session_id: str
    run_id: str
    user_id: str
    conversation_id: int | str | None
    engine_kind: str
    kind: RequestKind
    tool: str
    server: str | None
    args: Mapping[str, Any]
    summary: str
    missing: tuple[str, ...]
    expires_at: float
    deadline: float
    on_decided: Callable[[Decision], None] = field(repr=False, compare=False)
    paper: bool = False
    level: str | None = None

    def frame(self) -> EngineRequest:
        return EngineRequest(
            run_id=self.run_id,
            request_id=self.request_id,
            kind=str(self.kind),
            tool=self.tool,
            server=self.server,
            args=dict(self.args),
            summary=self.summary,
            missing=list(self.missing),
            expires_at=round(self.expires_at, 3),
            paper=self.paper,
            level=self.level,
        )


@dataclass(frozen=True)
class Decision:
    """How a request ended."""

    request: PendingRequest
    allow: bool
    source: Source
    actor: str | None = None
    note: str | None = None

    def frame(self) -> EngineRequestResolved:
        return EngineRequestResolved(
            run_id=self.request.run_id,
            request_id=self.request.request_id,
            decision="allow" if self.allow else "deny",
            source=str(self.source),
        )

    def record(self) -> None:
        """Write the ``ag_audit`` decision row; never raises."""
        request = self.request
        try:
            audit.record_decision(
                request.tool,
                approved=self.allow,
                args={
                    "request_id": request.request_id,
                    "engine": request.engine_kind,
                    "source": str(self.source),
                    "kind": str(request.kind),
                    "server": request.server,
                    "args": dict(request.args),
                },
                conversation_id=request.conversation_id,
                run_id=request.run_id,
                actor=self.actor,
                note=self.note,
            )
        except Exception:
            logger.exception(
                "Could not record the decision on engine request %s", request.request_id
            )


_lock = real_threading.Lock()
_pending: dict[str, PendingRequest] = {}
_answered: dict[str, tuple[str, str, float]] = {}


def open_request(asker: Asker, ask: Ask, on_decided: Callable[[Decision], None]) -> PendingRequest:
    """Register one parked call; its frame is :meth:`PendingRequest.frame`."""
    timeout_s = ENGINE_REQUEST_TIMEOUT_S
    request = PendingRequest(
        request_id=REQUEST_ID_PREFIX + uuid.uuid4().hex,
        session_id=asker.session_id,
        run_id=asker.run_id,
        user_id=asker.user_id,
        conversation_id=asker.conversation_id,
        engine_kind=asker.engine_kind,
        kind=ask.kind,
        tool=ask.tool,
        server=ask.server,
        args=dict(ask.args),
        summary=ask.summary,
        missing=tuple(ask.missing),
        paper=ask.paper,
        level=ask.level,
        expires_at=time.time() + timeout_s,
        deadline=time.monotonic() + timeout_s,
        on_decided=on_decided,
    )
    with _lock:
        _pending[request.request_id] = request
    return request


def answer(
    run_id: str, request_id: str, *, user_id: str, allow: bool, note: str | None = None
) -> Decision:
    """The trader's answer. Returns at once; the parked call runs on the bridge.

    Raises:
        UnknownRequest: No such request on ``run_id`` for ``user_id``.
        AlreadyAnswered: It ended already, answered, expired or with its turn.
    """
    note = (note or "").strip()[:MAX_NOTE_CHARS] or None
    with _lock:
        request = _open_locked(run_id, request_id, user_id)
        decision = Decision(request, allow, Source.USER, actor=user_id, note=note)
        _take_locked(request)
    _deliver(decision)
    return decision


def allow_for_routine(
    run_id: str, request_id: str, *, user_id: str, actor: str, note: str
) -> Decision:
    """Allow an order request in a run of a routine that trades on its own.

    SECURITY: the caller holds the run's ``routine_trading.Allowance``; a
    connector request is never allowed here.

    Raises:
        UnknownRequest: No such order request on ``run_id`` for ``user_id``.
        AlreadyAnswered: It ended already.
    """
    with _lock:
        request = _open_locked(run_id, request_id, user_id)
        if request.kind is not RequestKind.ORDER:
            raise UnknownRequest(request_id)
        decision = Decision(request, True, Source.ROUTINE, actor=actor, note=note)
        _take_locked(request)
    _deliver(decision)
    return decision


def allow_by_level(run_id: str, request_id: str, *, user_id: str, note: str) -> Decision:
    """Allow a save the chat's Full access level approves.

    SECURITY: the caller read the level for this request
    (:func:`services.agent.approval_levels.current`) and found it runs there. An
    order, a connector call, a command and a routine's code, delete or resume are
    never allowed here, whatever the caller read.

    Raises:
        UnknownRequest: No such save request on ``run_id`` for ``user_id``.
        AlreadyAnswered: It ended already.
    """
    from services.agent.approval_levels import level_approvable

    with _lock:
        request = _open_locked(run_id, request_id, user_id)
        if request.kind is not RequestKind.CONFIRMATION or request.tool not in level_approvable():
            raise UnknownRequest(request_id)
        decision = Decision(request, True, Source.LEVEL, actor="level", note=note)
        _take_locked(request)
    _deliver(decision)
    return decision


def peek(run_id: str, request_id: str, user_id: str) -> PendingRequest:
    """A request still waiting, without answering it.

    Raises:
        UnknownRequest: No such request on ``run_id`` for ``user_id``.
        AlreadyAnswered: It ended already.
    """
    with _lock:
        return _open_locked(run_id, request_id, user_id)


def _open_locked(run_id: str, request_id: str, user_id: str) -> PendingRequest:
    request = _pending.get(request_id)
    if request is None:
        answered = _answered.get(request_id)
        if answered is not None and answered[:2] == (run_id, user_id):
            raise AlreadyAnswered(ALREADY_ANSWERED)
        raise UnknownRequest(request_id)
    if request.run_id != run_id or request.user_id != user_id:
        raise UnknownRequest(request_id)
    return request


def expire_due(now: float | None = None) -> list[Decision]:
    """Deny every request past its deadline. Called on each bridge tick."""
    now = time.monotonic() if now is None else now
    with _lock:
        due = [request for request in _pending.values() if now >= request.deadline]
        for request in due:
            _take_locked(request)
    decisions = [Decision(request, False, Source.TIMEOUT) for request in due]
    for decision in decisions:
        _deliver(decision)
    return decisions


def end_session(session_id: str, source: Source) -> list[Decision]:
    """Deny every request a bridge session still has open: it is closing, or its turn asked
    the trader, whose answer may change what the requests would do."""
    with _lock:
        ended = [request for request in _pending.values() if request.session_id == session_id]
        for request in ended:
            _take_locked(request)
    decisions = [Decision(request, False, source) for request in ended]
    for decision in decisions:
        _deliver(decision)
    return decisions


def withdraw(request_id: str) -> Decision | None:
    """Deny one request still waiting because its engine gave up on the call
    (``Source.DISCONNECT``); None when it already ended."""
    with _lock:
        request = _pending.get(request_id)
        if request is None:
            return None
        _take_locked(request)
    decision = Decision(request, False, Source.DISCONNECT)
    _deliver(decision)
    return decision


def pending() -> list[PendingRequest]:
    """Every request still waiting, oldest first."""
    with _lock:
        return sorted(_pending.values(), key=lambda request: request.deadline)


def reset_state() -> None:
    """Forget every request. For tests."""
    with _lock:
        _pending.clear()
        _answered.clear()


def _take_locked(request: PendingRequest) -> None:
    del _pending[request.request_id]
    now = time.monotonic()
    _answered[request.request_id] = (request.run_id, request.user_id, now)
    if len(_answered) > MAX_ANSWERED_KEPT:
        horizon = now - ANSWERED_KEPT_S
        for request_id in [key for key, entry in _answered.items() if entry[2] < horizon]:
            del _answered[request_id]
        while len(_answered) > MAX_ANSWERED_KEPT:
            del _answered[next(iter(_answered))]


def _deliver(decision: Decision) -> None:
    try:
        decision.request.on_decided(decision)
    except Exception:
        logger.exception(
            "Could not hand the decision on engine request %s to the bridge",
            decision.request.request_id,
        )


def denial_text(decision: Decision) -> str:
    """What the engine reads when its request is denied."""
    request = decision.request
    target = _nothing_done(request)
    if decision.source is Source.USER:
        text = (
            f"The trader declined this request, so {target}. Do not ask again unless the "
            "trader asks you to."
        )
        if decision.note:
            text += f' The trader added: "{decision.note}"'
        return text
    if decision.source is Source.TIMEOUT:
        return (
            f"The trader did not answer within {int(ENGINE_REQUEST_TIMEOUT_S // 60)} minutes, "
            f"so the request expired and {target}. Say that it expired; do not ask again "
            "unless the trader asks you to."
        )
    if decision.source is Source.ASKED:
        return (
            f"You asked the trader a question while this waited, so {target}: their answer "
            "may change it. End your turn now; act on their answer when it arrives as their "
            "next message."
        )
    return f"This reply ended before the trader answered, so {target}."


def _nothing_done(request: PendingRequest) -> str:
    if request.kind is RequestKind.CONNECTOR:
        return f"nothing was sent to {request.server}" if request.server else "nothing was sent"
    if request.kind is RequestKind.CONFIRMATION:
        return "nothing was changed"
    if request.kind is RequestKind.COMMAND:
        return "the command did not run"
    return "nothing was sent to the broker"


def order_summary(tool: str, args: Mapping[str, Any]) -> str:
    """One sentence saying what approving an order tool call does."""

    def text(name: str) -> str:
        value = args.get(name)
        return str(value).strip() if value not in (None, "") else ""

    symbol, exchange, product = text("symbol"), text("exchange"), text("product")
    where = f" on {exchange}" if exchange else ""
    held = f" ({product})" if product else ""
    if tool in ("place_order", "place_smart_order", "modify_order"):
        price = _price_phrase(text("price_type"), text("price"), text("trigger_price"))
        if tool == "place_smart_order":
            target = text("position_size") or "an unstated size"
            return (
                f"Bring the {symbol or 'unnamed'} position{where}{held} to {target}, "
                f"trading{price}."
            )
        side = text("action").capitalize() or "Trade"
        quantity = text("quantity")
        size = f" {quantity}" if quantity else ""
        order = f"{side}{size} {symbol or 'an unnamed symbol'}{where}{price}{held}"
        if tool == "modify_order":
            return f"Change order {text('order_id') or 'with no id'} to: {order}."
        return f"{order}."
    if tool == "cancel_order":
        return f"Cancel order {text('order_id') or 'with no id'}."
    if tool == "cancel_all_orders":
        return "Cancel every open order."
    if tool == "close_position":
        return f"Close the {symbol or 'unnamed'} position{where}{held} at market."
    if tool == "close_all_positions":
        return "Close every open position at market."
    return f"Run {tool}."


def _price_phrase(price_type: str, price: str, trigger: str) -> str:
    kind = price_type.upper() or "MARKET"
    if kind == "MARKET":
        return " at market"
    if kind == "LIMIT":
        return f" at limit {price}" if price else " at limit"
    if kind in ("SL", "SL-M"):
        stop = f" triggered at {trigger}" if trigger else ""
        limit = f", limit {price}" if kind == "SL" and price else ""
        return f" as a stop {'limit' if kind == 'SL' else 'market'} order{stop}{limit}"
    return f" as {kind}"


def connector_summary(server: str, tool: str) -> str:
    """One sentence saying what approving a connector action does."""
    return f"Send these arguments to {server or 'a connector'}'s {tool or 'unnamed'} tool."


def confirmation_summary(tool: str, shown: Mapping[str, Any]) -> str:
    """One sentence saying what approving a confirmation does, from its card."""
    from services.agent.tools import flow_gen, openscript_gen, strategy_gen
    from services.agent.tools.routines import CODE_TOOL, DELETE_TOOL, RESUME_TOOL

    name = str(shown.get("name") or "").strip()
    named = f": {name}" if name else ""
    filename = str(shown.get("filename") or "").strip()
    number = shown.get("routine")
    if tool == strategy_gen.SAVE_TOOL:
        return f"Save the Python strategy {filename}." if filename else "Save a Python strategy."
    if tool == openscript_gen.SAVE_TOOL:
        verb = "Replace" if shown.get("replace") is True else "Save"
        return (
            f"{verb} the OpenScript study {filename}."
            if filename
            else f"{verb} an OpenScript study."
        )
    if tool == flow_gen.SAVE_TOOL:
        return f"Save the flow{named}."
    if tool == CODE_TOOL and number:
        return f"Replace the code of routine #{number}{named}."
    if tool == CODE_TOOL:
        made = "a new check" if shown.get("kind") == "check" else "a new code routine"
        return f"Save {made}{named}."
    if tool == RESUME_TOOL:
        return f"Resume routine #{number}{named}."
    if tool == DELETE_TOOL:
        return f"Delete routine #{number}{named}."
    return f"Run {tool}."
