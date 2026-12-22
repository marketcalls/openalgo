"""A Claude Code or Codex turn with commands on: its grant, its cards, its answers, its record.

The turn's protocol hands each command its CLI asks permission for to
:meth:`EngineCommands.ask`, which reads the chat's approval level as it is now:
at Full access, or for a command the trader saved, it is allowed at once; any
other opens a :class:`RequestKind.COMMAND` card (:mod:`.asking`) whose frames
the run sends with the bridge's (:meth:`take_frames`) and whose answer the
protocol writes to the CLI on its next tick (:meth:`take_decided`). Every
command the CLI runs or is refused is recorded.

Used from the turn's ``-out`` thread, and from whatever thread answers a card;
its state sits behind a real lock.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from database import agent_commands_db
from database.agent_commands_db import CommandRun
from services.agent import approval_levels
from services.agent.commands import asking, floor, rules
from services.agent.commands.levels import ASK, AUTO, CLAUDE_CODE, CODEX, CommandGrant
from services.agent.engines import approvals, discovery
from services.agent.engines.approvals import Decision, Source
from services.agent.frames import Frame
from services.agent.safety.audit import redact_secrets
from utils import real_threading
from utils.logging import get_logger

logger = get_logger(__name__)

SESSION_PREFIX = "engine-command:"
APPROVED_BY_LEVEL = "level"
APPROVED_BY_SAVED = "saved"
APPROVED_BY_TRADER = "trader"
DENIED = "denied"
#: The engine versions Approve for me was checked on: Claude Code's
#: ``--permission-mode auto`` and Codex's ``auto_review`` reviewer.
REVIEWER_FROM: Mapping[str, str] = {CLAUDE_CODE: "2.1.345", CODEX: "0.174.0"}


def installed_version(kind: str) -> str | None:
    """The version of ``kind`` the last engine check found, None when unknown."""
    state = discovery.current_state(kind)
    return None if state is None else state.version


def engine_grant(grant: CommandGrant, kind: str) -> CommandGrant:
    """The grant an engine turn runs with: Approve for me is Ask for approval on an
    engine older than :data:`REVIEWER_FROM`, or whose version is unknown."""
    if grant.level != AUTO:
        return grant
    if discovery.at_least(installed_version(kind), REVIEWER_FROM.get(kind)) is True:
        return grant
    return replace(grant, level=ASK)


@dataclass
class _Running:
    command: str
    started: float


@dataclass
class EngineCommands:
    """One engine turn's commands.

    Attributes:
        grant: The level, folder and bot the turn runs commands under.
        user_id: The trader.
        conversation_id: The chat, for the record.
        engine_kind: ``claude_code`` or ``codex``, which names a saved command's kind.
        sandbox_fingerprint: The Codex program whose own sandbox the turn proves, or finds
            proved, before its thread starts (:mod:`.codex_canary`); None for a turn that
            checks none: Full access, commands off, or a program never tested off Windows.
    """

    grant: CommandGrant
    user_id: str
    conversation_id: int | str | None
    engine_kind: str
    sandbox_fingerprint: str | None = None
    _run_id: str = ""
    _lock: Any = field(default_factory=real_threading.Lock, repr=False)
    _frames: list[Frame] = field(default_factory=list, repr=False)
    _decided: list[tuple[str, Decision]] = field(default_factory=list, repr=False)
    _approved: dict[str, str] = field(default_factory=dict, repr=False)
    _levels: dict[str, str] = field(default_factory=dict, repr=False)
    _denied: set[str] = field(default_factory=set, repr=False)
    _running: dict[str, _Running] = field(default_factory=dict, repr=False)

    def attach(self, run_id: str) -> None:
        """Name the turn its cards belong to."""
        self._run_id = run_id

    @property
    def session_id(self) -> str:
        return f"{SESSION_PREFIX}{self._run_id}"

    def ask(self, key: str, command: str) -> bool:
        """Whether the CLI may run ``command`` now; False when a card now waits for the trader.

        Args:
            key: The command's call or item id, which :meth:`finished` names.
            command: The command whole, as the CLI would run it.
        """
        level = approval_levels.current(
            self.user_id, self.grant.bot_id, self.conversation_id
        ).commands
        grant = engine_grant(replace(self.grant, level=level), self.engine_kind)
        with self._lock:
            self._levels[key] = grant.level
        call = asking.CommandCall(command=command, engine=self.engine_kind, grant=grant)
        verdict = approval_levels.decide(level, approval_levels.ToolClass.COMMAND, self.engine_kind)
        if verdict is approval_levels.Verdict.RUN:
            with self._lock:
                self._approved[key] = APPROVED_BY_LEVEL
            return True
        if asking.saved(self.user_id, call):
            with self._lock:
                self._approved[key] = APPROVED_BY_SAVED
            return True
        asker = approvals.Asker(
            session_id=self.session_id,
            run_id=self._run_id,
            user_id=self.user_id,
            conversation_id=self.conversation_id,
            engine_kind=self.engine_kind,
        )
        request = approvals.open_request(
            asker, asking.request_ask(call), lambda decision: self._decide(key, call, decision)
        )
        asking.opened(request)
        with self._lock:
            self._frames.append(request.frame())
        return False

    def _decide(self, key: str, call: asking.CommandCall, decision: Decision) -> None:
        asking.ended(decision)
        with self._lock:
            self._frames.append(decision.frame())
            self._decided.append((key, decision))
            if decision.allow:
                self._approved[key] = APPROVED_BY_TRADER
            else:
                self._denied.add(key)
        if not decision.allow:
            self._record(call.command, DENIED, DENIED, level=call.grant.level)

    def take_frames(self) -> list[Frame]:
        """The card and resolution frames not yet sent. Never blocks."""
        with self._lock:
            taken, self._frames = self._frames, []
        return taken

    def take_decided(self) -> list[tuple[str, Decision]]:
        """The answers to write to the CLI, each with the key :meth:`ask` was given."""
        with self._lock:
            taken, self._decided = self._decided, []
        return taken

    def started(self, call_id: str, command: str) -> None:
        """The CLI announced a command, before or after it asked for it."""
        with self._lock:
            self._running[call_id] = _Running(command, time.monotonic())

    def finished(self, call_id: str, *, ok: bool, exit_code: int | None = None) -> None:
        """The CLI's command ended; one the trader denied is already recorded."""
        with self._lock:
            running = self._running.pop(call_id, None)
            approved_by = self._approved.pop(call_id, APPROVED_BY_LEVEL)
            level = self._levels.pop(call_id, self.grant.level)
            denied = call_id in self._denied
            self._denied.discard(call_id)
        if running is None or denied:
            return
        self._record(
            running.command,
            approved_by,
            "ran" if ok else "failed",
            level=level,
            exit_code=exit_code,
            duration_ms=int((time.monotonic() - running.started) * 1000),
        )

    def unfit(self, key: str, command: str, folder: str | None = None) -> str | None:
        """Why the CLI may not run ``command`` from ``folder`` (the grant's folder by
        default) at all, as an API model's command would be refused, recorded as
        refused; None when it may be asked for, a saved command included."""
        refusal = rules.command_refusal(command) or floor.refusal(
            command, folder or self.grant.folder
        )
        if refusal is not None:
            self.refused(command, key)
        return refusal

    def refused(self, command: str, key: str | None = None) -> None:
        """A command the turn refused without asking anyone; its call ``key``, once it
        ends, records nothing more."""
        if key is not None:
            with self._lock:
                self._denied.add(key)
        self._record(command, DENIED, "refused")

    def close(self, source: str) -> None:
        """Deny every card still waiting, as the turn ends. Idempotent and never blocks."""
        reason = Source.DISCONNECT if source == str(Source.DISCONNECT) else Source.TURN_END
        approvals.end_session(self.session_id, reason)

    def _record(
        self,
        command: str,
        approved_by: str,
        outcome: str,
        *,
        level: str | None = None,
        exit_code: int | None = None,
        duration_ms: int | None = None,
    ) -> None:
        conversation = str(self.conversation_id or "")
        agent_commands_db.record_run(
            CommandRun(
                user_id=self.user_id,
                bot_id=self.grant.bot_id,
                conversation_id=int(conversation) if conversation.isdigit() else None,
                run_id=self._run_id or None,
                engine=self.engine_kind,
                command=redact_secrets(command),
                folder=self.grant.folder,
                level=level or self.grant.level,
                approved_by=approved_by,
                outcome=outcome,
                exit_code=exit_code,
                duration_ms=duration_ms,
            )
        )
