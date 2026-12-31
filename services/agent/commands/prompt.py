"""What a run with commands on is taught: its work folder, its shell and the one rule."""

from __future__ import annotations

import os

from services.agent import prompts
from services.agent.commands.levels import API, CLAUDE_CODE, CODEX, FULL, CommandGrant

KEY = "commands"
TITLE = "Commands"
ORDER = 69
ORDERS_RULE = (
    "Never use a command to place, change or cancel an order, to call OpenAlgo's own API, "
    "or to read OpenAlgo's keys, settings or database. Orders go through the order tools, "
    "which ask the trader first."
)


def _quoted(folder: str) -> str:
    return (
        "'" + folder.replace("'", "''") + "'"
        if os.name == "nt"
        else "'" + folder.replace("'", "'\\''") + "'"
    )


def _start(model_kind: str, folder: str) -> str:
    if model_kind == CLAUDE_CODE:
        change = (
            f"cd {_quoted(folder)} && (Bash), or Set-Location -LiteralPath {_quoted(folder)}; "
            "(PowerShell)"
            if os.name == "nt"
            else f"cd {_quoted(folder)} &&"
        )
        return (
            f"Your work folder is {folder}. Each command starts in a private folder of this "
            f"chat, so begin every command with {change}, and keep your files in the work folder."
        )
    if model_kind == CODEX:
        return f"Your work folder is {folder}. Your commands start there."
    return (
        f"Run commands with run_command. Each runs in your work folder, {folder}, with a "
        "time limit, and you see its output when it ends."
    )


def _level(level: str) -> str:
    if level == FULL:
        return "Commands run without asking the trader."
    return (
        "The trader approves each command before it runs, unless they saved that exact "
        "command; a command they deny did not run, so do not run it again unless asked."
    )


def section(grant: CommandGrant | None, model_kind: str) -> prompts.PromptSection | None:
    """The commands section, or None for a run with no commands."""
    if grant is None or model_kind not in (API, CLAUDE_CODE, CODEX):
        return None
    body = " ".join((_start(model_kind, grant.folder), _level(grant.level), ORDERS_RULE))
    return prompts.PromptSection(key=KEY, title=TITLE, body=body, order=ORDER)
