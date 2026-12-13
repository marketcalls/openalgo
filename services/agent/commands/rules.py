"""Saved commands: the exact commands a bot runs without asking at Ask for approval.

A saved command belongs to one bot, one model kind (``api``, ``claude_code``,
``codex``) and one working folder, and matches only the same command written
the same way: no prefix, no wildcard, no trimming. ``git status`` saved does
not let ``git status && git push`` run.

A command that holds something shaped like a credential is never saved, since
the saved list is shown on the bot's page and kept in the database.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from database import agent_commands_db
from database.agent_commands_db import CommandRule
from services.agent.commands import settings
from services.agent.commands.levels import MODEL_KINDS
from services.agent.commands.runner import MAX_COMMAND_CHARS
from services.agent.safety.audit import redact_secrets

#: SECURITY: Unicode's bidirectional controls reorder how text is shown, so a
#: card holding one could show a command other than the one that runs.
BIDI_CONTROLS = frozenset(
    "\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
)
HOLDS_SECRET = (
    "This command holds what looks like a key or password, so it cannot be saved. Approve it "
    "once instead."
)


def command_refusal(command: object) -> str | None:
    """Why ``command`` cannot be run or saved, or None when it can."""
    if not isinstance(command, str) or not command.strip():
        return "The command must be text."
    if len(command) > MAX_COMMAND_CHARS:
        return f"A command may be at most {MAX_COMMAND_CHARS} characters."
    if "\x00" in command:
        return "A command cannot hold a NUL character."
    if any(char in BIDI_CONTROLS for char in command):
        return "A command cannot hold characters that change the order text is shown in."
    return None


def save_refusal(command: str) -> str | None:
    """Why ``command`` cannot be saved, or None when it can."""
    refusal = command_refusal(command)
    if refusal is not None:
        return refusal
    if redact_secrets(command) != command:
        return HOLDS_SECRET
    return None


def checked(body: Mapping[str, Any]) -> tuple[str, str, str]:
    """``(engine, folder, command)`` from a request body that saves a command.

    Raises:
        ValueError: A field missing, of the wrong type or refused; the message
            says which.
    """
    unknown = sorted(set(body) - {"engine", "folder", "command"})
    if unknown:
        raise ValueError(f"Unknown fields: {', '.join(unknown)}")
    engine, folder, command = body.get("engine"), body.get("folder"), body.get("command")
    if engine not in MODEL_KINDS:
        raise ValueError(f"engine must be one of {', '.join(MODEL_KINDS)}")
    if not isinstance(folder, str):
        raise ValueError("folder must be the working folder's full path")
    refusal = settings.folder_refusal(folder)
    if refusal is not None:
        raise ValueError(refusal)
    if not isinstance(command, str):
        raise ValueError("command must be text")
    refusal = save_refusal(command)
    if refusal is not None:
        raise ValueError(refusal)
    return str(engine), folder, command


def save(user_id: str, bot_id: int | None, engine: str, folder: str, command: str) -> CommandRule:
    """Save one exact command for a bot.

    Raises:
        ValueError: The command cannot be saved, or the bot has the most it may.
        SQLAlchemyError: The write failed.
    """
    refusal = save_refusal(command)
    if refusal is not None:
        raise ValueError(refusal)
    try:
        return agent_commands_db.add_rule(user_id, bot_id, engine, folder, command)
    except agent_commands_db.TooManyRules as exc:
        raise ValueError(str(exc)) from None


def allows(user_id: str, bot_id: int | None, engine: str, folder: str, command: str) -> bool:
    """Whether this exact command in this exact folder is saved for the bot and model kind."""
    if command_refusal(command) is not None:
        return False
    return agent_commands_db.rule_matches(user_id, bot_id, engine, folder, command)


def to_dict(rule: CommandRule) -> dict[str, Any]:
    return {
        "id": rule.id,
        "engine": rule.engine,
        "folder": rule.folder,
        "command": rule.command,
        "created_at": rule.created_at,
    }
