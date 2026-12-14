"""Commands on a Claude Code turn: its shell tool, permission mode and permission requests.

A turn whose bot runs commands has the CLI's shell tool, ``--add-dir`` for the
bot's work folder and the bot's level as the permission mode
(:data:`PERMISSION_MODES`). Below Full access, ``--permission-prompt-tool
stdio`` makes the CLI ask on stdout (``control_request`` ``can_use_tool``),
and an ask rule for every shell tool (:func:`ask_rules`) makes it ask before
each command, whatever allow rules the operator's own settings hold;
:class:`ClaudeCommands` turns that request into the trader's card, or a saved
command's allowance, and the answer goes back on stdin as a
``control_response``.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from services.agent.commands.levels import ASK, AUTO, FULL
from services.agent.engines import bridge_calls
from services.agent.frames import ToolStart
from services.agent.safety.audit import redact_secrets

if TYPE_CHECKING:
    from services.agent.commands.engine import EngineCommands

#: The CLI's own shell tools. Claude Code 2.1.345 on Windows runs Bash through
#: Git Bash, and PowerShell without it.
COMMAND_TOOLS: tuple[str, ...] = ("Bash", "PowerShell") if os.name == "nt" else ("Bash",)
SHOWN_COMMAND = bridge_calls.RUN_COMMAND
#: What the CLI reads when a command is not allowed.
COMMAND_DENIED = "The trader did not allow this command, so it did not run."
BACKGROUND_REFUSED = (
    "Commands may not run in the background here. Run it in the foreground, with a time limit."
)
UNREADABLE_COMMAND = "OpenAlgo could not read this command, so it did not run."
#: The command level as Claude Code's permission mode (2.1.345).
PERMISSION_MODES: Mapping[str, str] = {ASK: "default", AUTO: "auto", FULL: "bypassPermissions"}
#: ``--permission-prompt-tool stdio``: the CLI asks on stdout and reads the answer on stdin.
PROMPT_ON_STDIO = "stdio"
CAN_USE_TOOL = "can_use_tool"
DEFAULT_MODE = "default"


def permission_mode(commands: EngineCommands | None) -> str:
    """The turn's ``--permission-mode``: the level's, or ``default`` without commands."""
    if commands is None:
        return DEFAULT_MODE
    return PERMISSION_MODES.get(commands.grant.level, DEFAULT_MODE)


def ask_rules(commands: EngineCommands | None) -> tuple[str, ...]:
    """The ``permissions.ask`` rules of a turn: every shell tool below Full access, so no
    allow rule in the operator's own settings runs a command without the trader's card."""
    if commands is None or commands.grant.level == FULL:
        return ()
    return COMMAND_TOOLS


def command_args(commands: EngineCommands | None) -> list[str]:
    """The arguments a turn with commands adds: its folder, and below Full the stdio prompt."""
    if commands is None:
        return []
    args = ["--add-dir", commands.grant.folder]
    if commands.grant.level != FULL:
        args += ["--permission-prompt-tool", PROMPT_ON_STDIO]
    return args


def permission_answer(
    request_id: str, allowed: Mapping[str, Any] | None, denied: str = ""
) -> bytes:
    """The ``control_response`` to a ``can_use_tool`` request: ``allowed`` runs the tool
    with that input, None denies it with ``denied``."""
    if allowed is not None:
        decided: dict[str, Any] = {"behavior": "allow", "updatedInput": dict(allowed)}
    else:
        decided = {"behavior": "deny", "message": denied}
    message = {
        "type": "control_response",
        "response": {"subtype": "success", "request_id": request_id, "response": decided},
    }
    return (json.dumps(message, separators=(",", ":")) + "\n").encode("utf-8")


def runs_in_background(block: Mapping[str, Any]) -> bool:
    """Whether a shell ``tool_use`` asks to run in the background, which is never allowed."""
    given = block.get("input")
    return isinstance(given, dict) and given.get("run_in_background") is True


class ClaudeCommands:
    """One Claude Code turn's commands: its permission requests, cards and record."""

    def __init__(self, commands: EngineCommands, tools: Sequence[str] = COMMAND_TOOLS) -> None:
        self.commands = commands
        self.tools = tuple(tools)
        #: Shell calls started: their ``tool_use`` ids.
        self._ids: set[str] = set()
        #: Permission requests waiting for the trader: call id to request id and input.
        self._asked: dict[str, tuple[str, dict[str, Any]]] = {}

    def owns(self, call_id: object) -> bool:
        """Whether ``call_id`` is a shell call of this turn."""
        return isinstance(call_id, str) and call_id in self._ids

    def asked(self, message: Mapping[str, Any]) -> list[bytes] | None:
        """A ``control_request``: the answers to send now, or None when it is not a
        command's ``can_use_tool`` request, which breaks confinement."""
        asked, request_id = message.get("request"), message.get("request_id")
        if (
            not isinstance(asked, dict)
            or asked.get("subtype") != CAN_USE_TOOL
            or not isinstance(request_id, str)
            or asked.get("tool_name") not in self.tools
        ):
            return None
        given = asked.get("input")
        command = given.get("command") if isinstance(given, dict) else None
        if not isinstance(given, dict) or not isinstance(command, str) or not command.strip():
            return [permission_answer(request_id, None, UNREADABLE_COMMAND)]
        call_id = asked.get("tool_use_id")
        key = call_id if isinstance(call_id, str) else request_id
        refusal = self.commands.unfit(key, command)
        if refusal is not None:
            return [permission_answer(request_id, None, refusal)]
        if given.get("run_in_background") is True:
            self.commands.refused(command, key)
            return [permission_answer(request_id, None, BACKGROUND_REFUSED)]
        if self.commands.ask(key, command):
            return [permission_answer(request_id, given)]
        self._asked[key] = (request_id, given)
        return []

    def answers(self) -> list[bytes]:
        """The trader's answers to command cards, for the CLI's stdin."""
        lines: list[bytes] = []
        for key, decision in self.commands.take_decided():
            asked = self._asked.pop(key, None)
            if asked is not None:
                request_id, given = asked
                kept = given if decision.allow else None
                lines.append(permission_answer(request_id, kept, COMMAND_DENIED))
        return lines

    def started(self, call_id: str, given: object) -> ToolStart:
        """A shell call starting, shown as the run-a-command step."""
        command = given.get("command") if isinstance(given, dict) else None
        shown = redact_secrets(command) if isinstance(command, str) else ""
        self._ids.add(call_id)
        self.commands.started(call_id, shown)
        return ToolStart(id=call_id, name=SHOWN_COMMAND, args={"command": shown})

    def finished(self, call_id: str, ok: bool) -> None:
        self.commands.finished(call_id, ok=ok)
