"""``run_command``: an API model runs one command on this computer, in the bot's working folder.

Offered only to a turn whose context carries a command grant
(``ToolContext.commands``): the bot's commands are on, and the run is not one
that may place orders without asking. Each command runs at the chat's approval
level as it is now (:func:`services.agent.approval_levels.current`), so a level
changed while the bot works applies to its next command. At Full access the
command runs at once; at Ask for approval and Approve for me (an API model has
no reviewer of its own) a command the trader saved runs at once and any other
waits for the trader's answer on a card (:mod:`services.agent.commands.asking`).

The command's output streams into its tool step while it runs, and comes back
to the model as untrusted data. Every command, run or denied, is recorded in
the bot's command record.
"""

from __future__ import annotations

import time
from dataclasses import replace
from typing import TYPE_CHECKING

from database import agent_commands_db
from database.agent_commands_db import CommandRun
from services.agent import approval_levels
from services.agent.commands import asking, floor, levels, rules, runner, settings
from services.agent.commands.output import HeldLines
from services.agent.engines import approvals
from services.agent.live_frames import live_of
from services.agent.prompts import wrap_tool_result
from services.agent.safety.audit import redact_secrets
from services.agent.tools.base import OpenAlgoToolkit
from utils.logging import get_logger

if TYPE_CHECKING:  # pragma: no cover - typing only
    from services.agent.tools import ToolContext

logger = get_logger(__name__)

TOOL = asking.TOOL
OUTCOME_RAN = "ran"
OUTCOME_FAILED = "failed"
OUTCOME_DENIED = "denied"
OUTCOME_STOPPED = "stopped"
OUTCOME_TIMED_OUT = "timed_out"
OUTCOME_REFUSED = "refused"
LEVEL_REFUSES = (
    "This chat's approval level is now below Full access, where a command cannot run in this "
    "container, so nothing ran."
)

STOPPED_WORDS = {
    runner.STOPPED_FOR_TIME: "It was stopped at its time limit of {seconds} seconds.",
    runner.STOPPED_FOR_OUTPUT: "It was stopped after writing more than 1 MB of output.",
    runner.STOPPED_FOR_MEMORY: f"It was stopped after using more than {runner.MEMORY_MB} MB of "
    "memory.",
    runner.STOPPED_BY_TRADER: "It was stopped because the trader pressed Stop.",
}


class CommandsToolkit(OpenAlgoToolkit):
    """Run one command on this computer, in the bot's working folder."""

    inject_api_key = False

    def __init__(self, context: ToolContext) -> None:
        super().__init__(context, name="commands", tools=[self.run_command])
        self.grant = context.commands
        self.live = live_of(context)

    def run_command(self, command: str, timeout_seconds: int = runner.DEFAULT_SECONDS) -> str:
        """Run one shell command on this computer, in your working folder, and read its output.

        The shell is PowerShell on Windows and bash (or sh) on macOS and Linux.
        The command runs in your working folder with a clean environment: no
        OpenAlgo setting, API key or broker key is in it. Depending on your
        command level the trader may have to approve it first; if they deny it,
        say so and do not run it again unless they ask.

        Never use a command to place, change or cancel an order, or to read
        OpenAlgo's own files, keys or database: use the OpenAlgo tools.

        Args:
            command: The complete command, exactly as the shell should run it.
            timeout_seconds: How long it may run, 5 to 900 seconds (120 by
                default). It is stopped at the limit.

        Returns:
            Its exit code and output (stdout and stderr together, the start
            and end kept when it is long), or why it did not run.
        """
        grant = self.grant
        if grant is None:
            return self._said("Commands are off for this bot, so nothing ran.")
        refusal = rules.command_refusal(command)
        if refusal is not None:
            return self._said(refusal)
        seconds = timeout_seconds if isinstance(timeout_seconds, int) else runner.DEFAULT_SECONDS
        seconds = max(runner.MIN_SECONDS, min(runner.MAX_SECONDS, seconds))
        level = approval_levels.current(
            self.user_id or "", grant.bot_id, self.conversation_id
        ).commands
        call = asking.CommandCall(
            command=command, engine=levels.API, grant=replace(grant, level=level)
        )
        if level != grant.level and settings.container_refuses(level):
            self._record(call, "denied", OUTCOME_REFUSED)
            return self._said(LEVEL_REFUSES)
        refusal = floor.refusal(command, grant.folder)
        if refusal is not None:
            self._record(call, "denied", OUTCOME_REFUSED)
            return self._said(refusal)
        approved_by = self._approval(call)
        if approved_by is None:
            self._record(call, "denied", OUTCOME_DENIED)
            return self._said(
                "The trader did not allow this command, so it did not run. Do not run it again "
                "unless the trader asks you to."
            )
        return self._run(call, approved_by, seconds)

    def _approval(self, call: asking.CommandCall) -> str | None:
        """Who let the command run (``level``, ``saved``, ``trader``), None when nobody did."""
        verdict = approval_levels.decide(
            call.grant.level, approval_levels.ToolClass.COMMAND, levels.API
        )
        if verdict is approval_levels.Verdict.RUN:
            return "level"
        user_id = self.user_id or ""
        if asking.saved(user_id, call):
            return "saved"
        asker = approvals.Asker(
            session_id=asking.session_of(self.run_id or ""),
            run_id=self.run_id or "",
            user_id=user_id,
            conversation_id=self.conversation_id,
            engine_kind=levels.API,
        )
        decision = asking.ask(asker, call, self.live)
        return "trader" if decision.allow else None

    def _run(self, call: asking.CommandCall, approved_by: str, seconds: int) -> str:
        started = time.monotonic()
        live = self.live
        held = HeldLines()

        def shown(text: str) -> None:
            if live is not None:
                live.output(held.feed(text))

        result = runner.run(
            call.command,
            call.grant.folder,
            seconds=seconds,
            run_id=self.run_id or "",
            on_output=shown if live is not None else None,
        )
        if live is not None:
            live.output(held.flush())
        outcome = _outcome(result)
        self._record(
            call,
            approved_by,
            outcome,
            exit_code=result.exit_code,
            duration_ms=int((time.monotonic() - started) * 1000),
        )
        if result.not_started:
            return self._said(f"The command did not run. {result.not_started}")
        lines = []
        if result.stopped:
            lines.append(STOPPED_WORDS[result.stopped].format(seconds=seconds))
        else:
            lines.append(f"Exit code {result.exit_code}.")
        lines.append(redact_secrets(result.output) or "(no output)")
        return wrap_tool_result(TOOL, "\n".join(lines), folder=call.grant.folder)

    def _record(
        self,
        call: asking.CommandCall,
        approved_by: str,
        outcome: str,
        *,
        exit_code: int | None = None,
        duration_ms: int | None = None,
    ) -> None:
        conversation = str(self.conversation_id or "")
        agent_commands_db.record_run(
            CommandRun(
                user_id=self.user_id or "",
                bot_id=call.grant.bot_id,
                conversation_id=int(conversation) if conversation.isdigit() else None,
                run_id=self.run_id,
                engine=call.engine,
                command=redact_secrets(call.command),
                folder=call.grant.folder,
                level=call.grant.level,
                approved_by=approved_by,
                outcome=outcome,
                exit_code=exit_code,
                duration_ms=duration_ms,
            )
        )

    @staticmethod
    def _said(text: str) -> str:
        return wrap_tool_result(TOOL, text)


def _outcome(result: runner.Result) -> str:
    if result.not_started:
        return OUTCOME_REFUSED
    if result.stopped == runner.STOPPED_FOR_TIME:
        return OUTCOME_TIMED_OUT
    if result.stopped:
        return OUTCOME_STOPPED
    return OUTCOME_RAN if result.exit_code == 0 else OUTCOME_FAILED
