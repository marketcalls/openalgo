"""The card that asks the trader before a command runs, for every model kind.

A command waiting for the trader is a :class:`RequestKind.COMMAND` request in
:mod:`services.agent.engines.approvals`, whether an API model's ``run_command``,
Claude Code's Bash tool or Codex's shell asked: one card, one answer route
(``POST /api/chat/<run_id>/requests/<request_id>``), the same Telegram and
WhatsApp buttons, each answered once. Its args name the command whole, its
folder, the bot and the model kind, and say whether it can be saved;
"Always allow this command" answers allow with ``remember`` and saves it
(:func:`answer`).

An API model's tool waits for the answer on its own thread (:func:`ask`); an
engine's protocol answers its CLI from the request's ``on_decided``.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy.exc import SQLAlchemyError

from services.agent.commands import rules, runner, settings
from services.agent.commands.levels import BUILTIN_REF, CommandGrant
from services.agent.engines import approvals, bridge_calls
from services.agent.engines.approvals import Decision, RequestKind, Source
from services.agent.live_frames import LiveFrames
from services.agent.safety.audit import redact_secrets
from utils import real_threading
from utils.logging import get_logger

logger = get_logger(__name__)

TOOL = bridge_calls.RUN_COMMAND
SESSION_PREFIX = "command:"
WAIT_SECONDS = 0.1
SUMMARY = "Run this command on this computer, in {folder}."


@dataclass(frozen=True)
class CommandCall:
    """One command a model asked to run, and where it would run."""

    command: str
    engine: str
    grant: CommandGrant


def session_of(run_id: str) -> str:
    """The request session of an API turn's commands, ended when the turn stops."""
    return f"{SESSION_PREFIX}{run_id}"


def card(call: CommandCall) -> dict[str, Any]:
    """What the card shows: the command whole but for any secret in it, where it runs, and
    whether it can be saved; one holding a secret cannot."""
    refusal = rules.save_refusal(call.command)
    return {
        "command": redact_secrets(call.command),
        "folder": call.grant.folder,
        "bot": call.grant.bot_name,
        "bot_ref": call.grant.bot_ref,
        "engine": call.engine,
        "level": call.grant.level,
        "may_save": refusal is None,
        "save_refusal": refusal,
        "save_note": settings.ALWAYS_ALLOW_TRUSTS_FILES if refusal is None else None,
    }


def request_ask(call: CommandCall, *, tool: str = TOOL) -> approvals.Ask:
    """The request a command opens."""
    return approvals.Ask(
        kind=RequestKind.COMMAND,
        tool=tool,
        server=None,
        args=card(call),
        summary=SUMMARY.format(folder=call.grant.folder),
        missing=(),
        level=settings.LEVEL_LABELS.get(call.grant.level),
    )


def saved(user_id: str, call: CommandCall) -> bool:
    """Whether the trader saved exactly this command for the bot, model kind and folder."""
    return rules.allows(user_id, call.grant.bot_id, call.engine, call.grant.folder, call.command)


def remember(decision: Decision) -> str | None:
    """Save the command an "Always allow" answer allowed; why not, when it could not be saved."""
    if not decision.allow:
        return None
    request = decision.request
    args = request.args
    bot_ref = str(args.get("bot_ref") or "")
    if bot_ref != BUILTIN_REF and not bot_ref.isdigit():
        return "The bot of this command is unknown, so it was not saved."
    bot_id = None if bot_ref == BUILTIN_REF else int(bot_ref)
    try:
        rules.save(
            request.user_id,
            bot_id,
            str(args.get("engine") or ""),
            str(args.get("folder") or ""),
            str(args.get("command") or ""),
        )
    except ValueError as exc:
        return str(exc)
    except SQLAlchemyError:
        logger.exception("Could not save an allowed command")
        return "The command could not be saved."
    return None


class SaveRefused(ValueError):
    """The trader asked to save a command that cannot be saved."""


def opened(request: approvals.PendingRequest) -> None:
    """Open the request's Inbox item, where it is answered too. Never raises."""
    from services.agent import inbox

    inbox.engine_request_opened(request)


def ended(decision: Decision) -> None:
    """Settle the request's Inbox item, however it ended. Never raises."""
    from services.agent import inbox

    inbox.engine_request_ended(decision)


def answer(
    run_id: str,
    request_id: str,
    *,
    user_id: str,
    allow: bool,
    note: str | None = None,
    remember_it: bool = False,
) -> Decision:
    """The trader's answer to any request, through its Inbox item, saving the command when
    asked to.

    Raises:
        SaveRefused: ``remember_it`` on a command that cannot be saved; the
            request stays open.
        inbox.Refused: Not theirs, not a command's for ``remember_it`` (404), ended (409).
    """
    from services.agent import inbox

    if remember_it:
        try:
            pending = approvals.peek(run_id, request_id, user_id)
        except approvals.UnknownRequest as exc:
            raise inbox.Refused(inbox.NOT_OPEN, 404) from exc
        except approvals.AlreadyAnswered as exc:
            raise inbox.Refused(approvals.ALREADY_ANSWERED, 409) from exc
        if pending.kind is not RequestKind.COMMAND:
            raise inbox.Refused(inbox.NOT_OPEN, 404)
        if not pending.args.get("may_save"):
            raise SaveRefused(str(pending.args.get("save_refusal") or rules.HOLDS_SECRET))
    decision = inbox.answer_engine(user_id, run_id, request_id, allow=allow, note=note)
    refusal = remember(decision) if remember_it else None
    if refusal is not None:
        logger.warning("An allowed command was not saved: %s", refusal)
    return decision


class _Waiter:
    def __init__(self) -> None:
        self.event = real_threading.Event()
        self.decision: Decision | None = None

    def decided(self, decision: Decision) -> None:
        self.decision = decision
        self.event.set()


def ask(
    asker: approvals.Asker,
    call: CommandCall,
    live: LiveFrames | None,
    *,
    sleep: Callable[[float], None] = real_threading.sleep,
) -> Decision:
    """Show the card and wait for its end: the trader's answer, its expiry or the turn's end.

    Call from a real thread. A turn with no live stream cannot show a card, so
    its request is denied at once.
    """
    waiter = _Waiter()
    request = approvals.open_request(asker, request_ask(call), waiter.decided)
    opened(request)
    if live is None or not live.send(request.frame()):
        approvals.end_session(asker.session_id, Source.DISCONNECT)
    while not waiter.event.is_set():
        if live is not None and live.stopped():
            approvals.end_session(asker.session_id, Source.DISCONNECT)
        elif time.monotonic() >= request.deadline:
            approvals.expire_due()
        sleep(WAIT_SECONDS)
    decision = waiter.decision
    if decision is None:
        raise RuntimeError("a command request ended without a decision")
    ended(decision)
    if live is not None:
        live.send(decision.frame())
    return decision


def stop_turn(run_id: str) -> None:
    """End an API turn's commands: those running are killed, those waiting denied."""
    if not run_id:
        return
    runner.stop_run(run_id)
    approvals.end_session(session_of(run_id), Source.TURN_END)
