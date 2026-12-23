"""A bot's command switch, approval level and working folder, and the grant one turn runs under.

Commands are off for every bot, the built-in bot included, until the trader
turns them on. They run at the bot's approval level
(:mod:`services.agent.approval_levels`), the one level every tool asks at; a
bot saved before approval levels starts at Ask for approval when they are
turned on, as it did. A chat may run at its own level
(``ag_conversation.command_level``), and follows its bot's when it has none;
the bot's switch is the master, so a chat never runs commands for a bot that
has them off. Only a surface that shows the approval card runs commands: never
voice.

The working folder is the bot's own under this user's data folder
(:func:`workspaces_root`) unless the trader names another. SECURITY: every
working folder is outside OpenAlgo's folder and does not contain it, so a
relative path from it does not reach ``.env`` or the database. A folder the
trader names is absolute, and is compared and saved exactly as written.
"""

from __future__ import annotations

import ntpath
import os
import posixpath
import re
import tempfile
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sqlalchemy.exc import SQLAlchemyError

from database import agent_commands_db, agent_db
from database.agent_commands_db import StoredCommands
from services.agent import approval_levels
from services.agent.commands import sandbox
from services.agent.commands.levels import ASK, BUILTIN_REF, FULL, LEVELS, CommandGrant
from services.agent.switches import Switch
from utils import install_kind
from utils.logging import get_logger

if TYPE_CHECKING:  # pragma: no cover - typing only
    from services.agent.tools import ToolContext

logger = get_logger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[3]
MAX_FOLDER_CHARS = 1024
IS_WINDOWS = os.name == "nt"


def workspaces_root(source: Mapping[str, str] | None = None) -> Path:
    """Where the bots' own folders are: ``%LOCALAPPDATA%\\OpenAlgo\\agent_workspaces`` on
    Windows, ``$XDG_DATA_HOME/openalgo/agent_workspaces`` (``~/.local/share``) elsewhere."""
    source = os.environ if source is None else source
    if IS_WINDOWS:
        local = source.get("LOCALAPPDATA")
        base = Path(local) if local else Path.home() / "AppData" / "Local"
        return base / "OpenAlgo" / "agent_workspaces"
    data = source.get("XDG_DATA_HOME")
    base = Path(data) if data else Path.home() / ".local" / "share"
    return base / "openalgo" / "agent_workspaces"


WORKSPACES = workspaces_root()

LEVEL_LABELS: Mapping[str, str] = {
    "ask": "Ask for approval",
    "auto": "Approve for me",
    "full": "Full access",
}
LEVEL_HINTS: Mapping[str, str] = {
    "ask": "Asks you before each command. A command you saved with Always allow runs without "
    "asking. Codex runs the commands it counts as read-only without asking: listing and "
    "reading files (ls, cat, head, tail, grep, rg, find, wc), git status, log, diff and show, "
    "and their PowerShell forms. Those can read any file OpenAlgo's user can, .env and the "
    "database included. When Codex's sandbox blocks a command you approved, Codex may run it "
    "again outside its sandbox without asking you again.",
    "auto": "Claude Code (2.1.345 or later) and Codex (0.174.0 or later) let their own reviewer "
    "approve routine commands and ask you about the rest. When the model asks to run a command "
    "outside Codex's sandbox, Codex's own reviewer answers, not you. An older engine, and an "
    "API model, ask you as with Ask for approval.",
    "full": "Runs every command without asking.",
}
#: SECURITY: the known open risk, shown on the switch and on Full access
#: wherever a command is not boxed, which is always for Claude Code and Codex.
UNBOXED_RISK = (
    "A command that is not boxed, at any level, can read OpenAlgo's keys and call OpenAlgo's "
    "own API on 127.0.0.1. That means it could place an order without the order approval card."
)
ENGINE_SIGN_INS = (
    "It can also read the sign-ins of your AI engines on this computer: Codex's and Claude "
    "Code's in your home folder, Grok's, and the ones OpenAlgo keeps for Antigravity and "
    "OpenCode, so it could use those accounts until you sign out of them."
)
WARNING = (
    "A command runs on this computer as OpenAlgo's own user, and can read and change what that "
    "user can: the broker session, the keys in .env and OpenAlgo's database. "
    + UNBOXED_RISK
    + " "
    + ENGINE_SIGN_INS
    + " Turn this on only for a bot you trust with this computer."
)
FULL_RISK = "Full access runs every command without asking you. " + UNBOXED_RISK
NOT_HIDDEN = (
    "Commands are not boxed on this computer: OpenAlgo cannot hide its own folder from them, so "
    "a command can read OpenAlgo's files, the .env keys and the database."
)
CODEX_WINDOWS_SANDBOX = (
    "On Windows, Codex runs commands below Full access in its own Windows sandbox, which keeps "
    "what a command writes in its work folder but not what it reads. A Codex that does not "
    "turn that sandbox on runs no command."
)
CODEX_SANDBOX_CHECKED = (
    "Before Codex's first command turn below Full access after each Codex update or change of "
    "its Windows sandbox, OpenAlgo runs a check command in Codex's sandbox. If it writes outside "
    "its folder, Codex runs commands only at Full access until either changes. On Windows, a "
    "check that cannot run stops that turn, and the next turn checks again."
)
#: SECURITY: the known open risk of the floor, which reads a command's words only.
FLOOR = (
    "At every level, OpenAlgo refuses without asking a command that names a .env file, its "
    "database, its key vault, the folders it keeps its AI engines in or an AI engine's sign-in "
    "folder. It reads the command's words only: a command that builds such a path while it "
    "runs still reaches it, and so do the commands an engine runs without asking OpenAlgo: "
    "Codex's read-only commands at Ask for approval, those an engine's own reviewer approves "
    "at Approve for me, and every Claude Code and Codex command at Full access."
)
ENGINES_NOT_BOXED = (
    "Claude Code and Codex run commands with their own shell, which OpenAlgo does not box on any "
    "computer."
)
INSTALL_BWRAP = (
    "Install bubblewrap and restart OpenAlgo to box an API model's commands (Ubuntu and Debian: "
    "sudo apt install bubblewrap)."
)
HIDDEN = (
    "An API model's commands are boxed: OpenAlgo's folder, its .env keys and its database are "
    "hidden from them, which OpenAlgo checked on this computer when it started. They can still "
    "reach the network, including OpenAlgo's own port on 127.0.0.1, but without OpenAlgo's keys. "
    "Your AI engines' sign-ins in your home folder are not hidden from them."
)
REFUSING: Mapping[str, str] = {
    sandbox.SELF_CHECK_FAILED: (
        "Commands are refused on this computer: bubblewrap is installed, but its self-check "
        "could still see OpenAlgo's folder from inside the box. Update bubblewrap, then restart "
        "OpenAlgo. To run commands without the box instead, uninstall bubblewrap."
    ),
    sandbox.USERNS_REFUSED: (
        "Commands are refused on this computer: bubblewrap is installed, but this system does "
        "not let it start a box (unprivileged user namespaces are off). On Ubuntu 24.04 and "
        "later, allow them for bubblewrap with an AppArmor profile, or run "
        "sudo sysctl kernel.apparmor_restrict_unprivileged_userns=0, then restart OpenAlgo. To "
        "run commands without the box instead, uninstall bubblewrap."
    ),
}
CHECKING = "OpenAlgo is checking whether it can box commands on this computer."
IN_CONTAINER = (
    "Commands run inside the OpenAlgo container, which holds .env and the database. The "
    "container does not keep a command away from them. A bot's own folder is inside the "
    "container too, so it is emptied when the container is made again."
)
#: Docker's default seccomp profile refuses the user namespace bubblewrap needs,
#: for OpenAlgo's box and Codex's own sandbox alike (CI's image steps).
CONTAINER_FULL_ONLY = (
    "In a container, commands run only at Full access. OpenAlgo cannot box a command there, "
    "and Docker's default settings stop Codex's own sandbox too, so at Ask for approval and "
    "Approve for me a bot runs no command, in any chat. Choose Full access for the bot, and "
    "for a chat that has its own level, to run commands in the container."
)
#: SECURITY: the known open risk of Full access in a container, where the
#: user every command runs as owns OpenAlgo's folder (appuser and /app).
CONTAINER_FULL_RISK = (
    "In a container, Full access runs every command without a sandbox and without approval "
    "cards, as the user that owns OpenAlgo's folder, so a command can read OpenAlgo's own "
    "files, .env and the broker keys in it, and could place an order without the order "
    "approval card."
)
CONTAINER_BWRAP_REFUSED = (
    "This container has bubblewrap installed but does not let it start a box, so an API model "
    "runs no command here, at Full access too; Claude Code and Codex still run theirs at Full "
    "access. Remove bubblewrap from the container to let an API model run commands at Full "
    "access."
)
#: The field a request sets to true to confirm Full access in a container.
CONFIRMED_FIELD = "full_access_confirmed"
FULL_ACCESS_CHANGE = "command_full_access"
ENGINE_CHILDREN = (
    "Stop ends the command Claude Code or Codex is running, but not a process that command "
    "started on its own to outlive it (Start-Process, nohup, setsid)."
)
ALWAYS_ALLOW_TRUSTS_FILES = (
    "Always allow saves the exact command, not what it does: a saved git status or npm test "
    "also runs what the bot's files tell it to, such as .home/.gitconfig or package.json, and "
    "the bot can change those files."
)
VAULT_READABLE = (
    "A command that is not boxed runs as OpenAlgo's user, so it can read the key that seals "
    "the agent's saved keys: from Credential Manager on Windows, the Keychain on macOS, or its "
    "file elsewhere."
)
DISK_NOT_CAPPED = (
    "OpenAlgo caps a command's time, output, memory and process count, not how much it writes "
    "in the work folder."
)
ENGINE_SETTINGS_PERSIST = (
    "Claude Code and Codex read their own settings in your home folder (.claude/settings.json, "
    ".codex) every time they start, for every bot and when you use them yourself. A command "
    "that writes there, such as an apiKeyHelper or env entry, runs again at every later start, "
    "so read what a command writes before you approve it."
)
MEMORY_CAP_PARTIAL = (
    "The memory cap counts what a command's processes reserve for themselves: memory they share, "
    "and files they write to /tmp or /dev/shm, are not counted, and on macOS only the check "
    "every half second stops a command over it."
)


class FullAccessUnconfirmed(Exception):
    """Full access was asked for in a container without the trader confirming what it
    means; the message is the sentence to confirm."""


CHANGE_FIELDS: Mapping[str, str] = {
    "commands_on": "Commands",
    "command_level": "Approval level",
    "command_folder": "Command folder",
}


def bot_key(bot_id: int | None) -> str:
    """The name of a bot's own folder under :data:`WORKSPACES`."""
    return BUILTIN_REF if bot_id is None else f"bot-{int(bot_id)}"


def default_folder(bot_id: int | None) -> str:
    """A bot's own working folder under :data:`WORKSPACES`."""
    return str(WORKSPACES / bot_key(bot_id))


def folder_of(bot_id: int | None, stored: StoredCommands) -> str:
    """The folder a bot's commands run in."""
    return stored.folder or default_folder(bot_id)


def _flavour() -> Any:
    return ntpath if IS_WINDOWS else posixpath


def _real(path: str) -> str:
    """``path`` as the folder it names: links, junctions, short names and case resolved
    where it exists on this computer."""
    flavour = _flavour()
    if flavour is not os.path:
        return flavour.normcase(flavour.normpath(path))
    try:
        resolved = os.path.realpath(path)
    except (OSError, ValueError):
        resolved = os.path.abspath(path)
    return os.path.normcase(resolved).casefold()


def _within(path: str, root: str) -> bool:
    flavour = _flavour()
    child, parent = _real(path), _real(root)
    return child == parent or child.startswith(parent.rstrip("\\/") + flavour.sep)


def _windows_form_refusal(folder: str) -> str | None:
    """Why a Windows path names its folder in a form that hides which folder it is.

    SECURITY: Windows reads ``D:\\x.\\y`` as ``D:\\x\\y`` and reaches a drive through
    ``\\\\?\\`` and ``\\\\localhost\\D$``, so a text comparison would let such a path
    name OpenAlgo's own folder.
    """
    if folder.startswith(("\\\\", "//", "\\/", "/\\")):
        return (
            "Write the folder's path from its drive letter, such as D:\\work, not a network path."
        )
    rest = ntpath.splitdrive(folder)[1]
    if ":" in rest:
        return "A folder path holds no colon after its drive letter."
    names = [name for name in re.split(r"[\\/]", rest) if name not in ("", ".", "..")]
    if any(name != name.rstrip(". ") for name in names):
        return "A folder name cannot end with a dot or a space."
    return None


def _made(folder: str) -> bool:
    try:
        Path(folder).mkdir(parents=True, exist_ok=True)
    except OSError:
        logger.exception("Could not make the command folder %s", folder)
        return False
    return True


def folder_refusal(folder: str) -> str | None:
    """Why ``folder`` cannot be a working folder, or None when it can."""
    flavour = _flavour()
    if not folder.strip() or folder != folder.strip():
        return "Write the folder's full path, with no spaces before or after it."
    if len(folder) > MAX_FOLDER_CHARS or any(ord(char) < 32 for char in folder):
        return "That folder path is too long or holds characters a path cannot."
    if IS_WINDOWS and (refusal := _windows_form_refusal(folder)) is not None:
        return refusal
    if not flavour.isabs(folder) or (IS_WINDOWS and not ntpath.splitdrive(folder)[0]):
        return "Write the folder's full path, starting from its drive or from /."
    parts = folder.replace("\\", "/").split("/")
    if ".." in parts:
        return "Write the folder's full path without .. in it."
    if flavour.normpath(folder) == flavour.normpath(flavour.splitdrive(folder)[0] + flavour.sep):
        return "Choose a folder, not the whole drive."
    root = str(PROJECT_ROOT)
    if _within(root, folder):
        return "Choose a folder outside OpenAlgo's own folder, not one that holds it."
    if _within(folder, root):
        return "Choose a folder outside OpenAlgo's own folder."
    return _scratch_refusal(folder)


def _scratch_refusal(folder: str) -> str | None:
    """Why ``folder`` would reach the folders backtests and Code routines run in.

    SECURITY: each run writes its inputs and result in a folder of its own in the
    system temp folder, and a command confined to a work folder that holds it, or
    lies in one of those folders, could rewrite a running backtest's strategy or
    result.
    """
    from services.agent import routine_code
    from services.agent.backtest import runner

    temp = tempfile.gettempdir()
    if _within(temp, folder):
        return f"Choose a folder that does not hold {temp}, where backtests and routines run."
    if _within(folder, temp):
        first = _real(folder)[len(_real(temp)) :].lstrip("\\/").split(_flavour().sep)[0]
        if first.startswith((runner.SCRATCH_PREFIX, routine_code.SCRATCH_PREFIX)):
            return "Choose a folder outside the folders backtests and routines run in."
    return None


def _refusal_note(status: sandbox.Status) -> str:
    """Why a box that cannot start refuses an API model's commands, and what to do."""
    if install_kind.in_container():
        return CONTAINER_BWRAP_REFUSED
    return REFUSING.get(status.reason or "", REFUSING[sandbox.SELF_CHECK_FAILED])


def platform_notes() -> list[str]:
    """What the setting says about where commands run on this computer."""
    status = sandbox.status()
    container = install_kind.in_container()
    notes = [IN_CONTAINER, CONTAINER_FULL_ONLY] if container else []
    if status.state == sandbox.ON:
        notes.append(HIDDEN)
    elif status.state == sandbox.REFUSING:
        notes.append(_refusal_note(status))
    elif status.state == sandbox.CHECKING:
        notes.append(CHECKING)
    else:
        notes.append(NOT_HIDDEN)
        if status.reason == sandbox.NO_BWRAP and not container:
            notes.append(INSTALL_BWRAP)
    notes.append(ENGINES_NOT_BOXED)
    if IS_WINDOWS:
        notes.append(CODEX_WINDOWS_SANDBOX)
    notes += [
        CODEX_SANDBOX_CHECKED,
        FLOOR,
        ENGINE_CHILDREN,
        ENGINE_SETTINGS_PERSIST,
        ALWAYS_ALLOW_TRUSTS_FILES,
        VAULT_READABLE,
        DISK_NOT_CAPPED,
    ]
    if not IS_WINDOWS:
        notes.append(MEMORY_CAP_PARTIAL)
    return notes


def view(bot_id: int | None, user_id: str) -> dict[str, Any]:
    """A bot's command settings as the settings page shows them.

    Raises:
        BotNotFound: ``bot_id`` names no bot of ``user_id``.
    """
    stored = agent_commands_db.stored_commands(bot_id, user_id)
    levels = approval_levels.resolve(stored.approval, stored.level)
    return {
        "on": stored.on,
        "level": stored.level,
        "approval_level": levels.level,
        "approval_label": levels.label,
        "set_before_levels": stored.approval != stored.level,
        "folder": folder_of(bot_id, stored),
        "own_folder": stored.folder is None,
        "default_folder": default_folder(bot_id),
        "levels": [
            {
                "level": level,
                "label": LEVEL_LABELS[level],
                "hint": full_risk() if level == FULL else LEVEL_HINTS[level],
                "approval_hint": approval_levels.HINTS[level],
            }
            for level in LEVELS
        ],
        "orders_kept": approval_levels.ORDERS_KEPT,
        "warning": WARNING,
        "notes": platform_notes(),
        "sandbox": sandbox.status().state,
        "full_access_confirmation": full_access_confirmation(),
    }


def full_access_confirmation() -> str | None:
    """What the trader confirms before Full access, for a bot or a chat; None where
    choosing it needs no confirmation."""
    return CONTAINER_FULL_RISK if install_kind.in_container() else None


def full_risk() -> str:
    """Full access's hint on the level picker."""
    return full_access_confirmation() or FULL_RISK


def confirmed(body: Mapping[str, Any]) -> bool:
    """Whether ``body`` confirms Full access.

    Raises:
        ValueError: :data:`CONFIRMED_FIELD` is there but not true or false.
    """
    value = body.get(CONFIRMED_FIELD, False)
    if not isinstance(value, bool):
        raise ValueError(f"{CONFIRMED_FIELD} must be true or false")
    return value


def _confirmation_change(summary: str, confirmation: str) -> agent_db.BotChange:
    return agent_db.BotChange(FULL_ACCESS_CHANGE, summary, "", confirmation)


def _checked(body: Mapping[str, Any], stored: StoredCommands) -> StoredCommands:
    unknown = sorted(set(body) - {"on", "level", "folder", CONFIRMED_FIELD})
    if unknown:
        raise ValueError(f"Unknown command settings: {', '.join(unknown)}")
    on, level, folder = stored.on, stored.level, stored.folder
    approval = stored.approval if stored.approval == level else None
    if "on" in body:
        if not isinstance(body["on"], bool):
            raise ValueError("on must be true or false")
        on = body["on"]
        if on and not stored.on and approval is None:
            level = ASK
    if "level" in body:
        if body["level"] not in LEVELS:
            raise ValueError(f"level must be one of {', '.join(LEVELS)}")
        level = approval = body["level"]
    if "folder" in body:
        raw = body["folder"]
        if raw is not None and not isinstance(raw, str):
            raise ValueError("folder must be a full path, or null for the bot's own folder")
        if raw is not None:
            refusal = folder_refusal(raw)
            if refusal is not None:
                raise ValueError(refusal)
        folder = raw
    return StoredCommands(on=on, level=level, folder=folder, approval=approval)


def _changes(
    before: StoredCommands, after: StoredCommands, bot_id: int | None
) -> list[agent_db.BotChange]:
    shown = {
        "commands_on": (
            "on" if before.on else "off",
            "on" if after.on else "off",
        ),
        "command_level": (
            approval_levels.resolve(before.approval, before.level).label,
            approval_levels.resolve(after.approval, after.level).label,
        ),
        "command_folder": (folder_of(bot_id, before), folder_of(bot_id, after)),
    }
    changes = []
    for field, (old, new) in shown.items():
        if old != new:
            label = CHANGE_FIELDS[field]
            changes.append(agent_db.BotChange(field, f"{label}: {old} to {new}", old, new))
    return changes


def update(bot_id: int | None, user_id: str, body: Mapping[str, Any]) -> dict[str, Any]:
    """Change a bot's command settings from a request body.

    Raises:
        ValueError: A field of the wrong type, an unknown field or level, or a
            folder that cannot be a working folder. The message says which.
        BotNotFound: ``bot_id`` names no bot of ``user_id``.
        OSError: The settings could not be stored.
    """
    before = agent_commands_db.stored_commands(bot_id, user_id)
    after = _checked(body, before)
    trader_confirmed = confirmed(body)
    changes = _changes(before, after, bot_id)
    confirmation = full_access_confirmation()
    if confirmation is not None and _on_at_full(after) and not trader_confirmed:
        if not _on_at_full(before):
            raise FullAccessUnconfirmed(confirmation)
        saved = _save_held_full(bot_id, user_id, after, changes, confirmation)
    else:
        if confirmation is not None and _on_at_full(after) and not _on_at_full(before):
            changes.append(
                _confirmation_change("Full access confirmed in a container", confirmation)
            )
        saved = agent_commands_db.save_commands(bot_id, user_id, after, changes)
    if not saved:
        raise OSError("Could not save the command settings")
    return view(bot_id, user_id)


def _on_at_full(stored: StoredCommands) -> bool:
    return stored.on and stored.level == FULL


def _save_held_full(
    bot_id: int | None,
    user_id: str,
    after: StoredCommands,
    changes: list[agent_db.BotChange],
    confirmation: str,
) -> bool:
    """Save, in a container and unconfirmed, settings that keep the bot on at Full
    access: one write that matches only while it still is, so a request that lowered
    the level in the meantime is never undone."""
    try:
        return agent_commands_db.save_commands(bot_id, user_id, after, changes, require_full=True)
    except agent_commands_db.NotAtFull:
        raise FullAccessUnconfirmed(confirmation) from None


def set_chat_level(
    conversation_id: int, user_id: str, level: str | None, *, confirmed_full: bool
) -> bool:
    """Store a chat's own level, None to follow its bot. False when there is no such chat.

    In a container a move to Full access is one conditional write. Unconfirmed, it
    matches only a chat already at Full access, so a request that lowered the level
    in the meantime is never undone; confirmed, it records the confirmation when the
    level moves.

    Raises:
        FullAccessUnconfirmed: The chat moves to Full access in a container, not confirmed.
        SQLAlchemyError: The read or the write failed.
    """
    confirmation = full_access_confirmation()
    if level != FULL or confirmation is None:
        return agent_commands_db.set_conversation_level(conversation_id, user_id, level)
    if confirmed_full:
        change = _confirmation_change(
            f"Full access confirmed in a container for chat {conversation_id}", confirmation
        )
        moved = agent_commands_db.set_conversation_level(
            conversation_id, user_id, FULL, change, from_full=False
        )
    else:
        moved = agent_commands_db.set_conversation_level(
            conversation_id, user_id, FULL, from_full=True
        )
    if moved:
        return True
    if agent_commands_db.chat_level(conversation_id, user_id) is None:
        return False
    if not confirmed_full:
        raise FullAccessUnconfirmed(confirmation)
    return True


def grant_for(
    bot_id: int | None, bot_name: str, conversation: Mapping[str, Any] | None, user_id: str
) -> CommandGrant | None:
    """The commands a turn of this bot in this chat may run; None when they are off.

    A chat's own level wins over its bot's. Fails closed: a bot whose settings
    cannot be read, or that no longer exists, runs no command.
    """
    try:
        stored = agent_commands_db.stored_commands(bot_id, user_id)
    except agent_commands_db.BotNotFound:
        return None
    return _grant(bot_id, bot_name, stored, conversation)


def _grant(
    bot_id: int | None,
    bot_name: str,
    stored: StoredCommands,
    conversation: Mapping[str, Any] | None,
) -> CommandGrant | None:
    if not stored.on:
        return None
    if stored.folder is not None and folder_refusal(stored.folder) is not None:
        return None
    if stored.folder is None and not _made(default_folder(bot_id)):
        return None
    level = _level(stored, conversation)
    if container_refuses(level):
        return None
    return CommandGrant(
        level=level, folder=folder_of(bot_id, stored), bot_id=bot_id, bot_name=bot_name
    )


def _level(stored: StoredCommands, conversation: Mapping[str, Any] | None) -> str:
    own = conversation.get("command_level") if conversation is not None else None
    return agent_commands_db.level_of(own) if own is not None else stored.level


def container_refuses(level: str) -> bool:
    """Whether running in a container keeps a command at ``level`` from running.

    SECURITY: nothing can box a command inside the container, so below Full
    access, where the trader expects a limit, it runs none.
    """
    return level != FULL and install_kind.in_container()


def _offers_commands(surface: str) -> bool:
    from services.agent import bots, tools

    return any(
        spec.key == bots.COMMANDS_TOOLKIT and surface in spec.surfaces for spec in tools.TOOLKITS
    )


def granted(
    context: ToolContext, bot_id: int | None, bot_name: str, *, trades_alone: bool
) -> ToolContext:
    """``context`` with the commands its turn may run.

    SECURITY: a run that may place orders without asking (``trades_alone``, a
    trading routine's allowance) runs no command, whatever the bot's level, and
    neither does a surface with no approval card (voice), whatever the model.
    Fails closed: a chat or setting that cannot be read gives no commands. A
    bot whose commands are off has :attr:`Switch.BOT_COMMANDS` named off; a
    level a container refuses (:func:`container_refuses`) has
    :attr:`Switch.CHAT_COMMAND_LEVEL` named off when it is the chat's own, else
    :attr:`Switch.BOT_COMMAND_LEVEL`; each on a surface that offers commands.
    """
    if trades_alone or not context.user_id or not _offers_commands(context.surface):
        return replace(context, commands=None)
    level: str | None = None
    approval: str | None = None
    if context.conversation_id is not None and str(context.conversation_id).isdigit():
        try:
            found = agent_commands_db.chat_level(int(context.conversation_id), context.user_id)
        except SQLAlchemyError:
            logger.exception("Could not read the command level of chat %s", context.conversation_id)
            return replace(context, commands=None)
        if found is None:
            return replace(context, commands=None)
        level, approval = found.level, found.approval
    try:
        stored = agent_commands_db.stored_commands(bot_id, context.user_id)
    except agent_commands_db.BotNotFound:
        return replace(context, commands=None)
    context = replace(
        context,
        approval_level=approval_levels.resolve(
            stored.approval, stored.level, approval, level
        ).level,
    )
    if not stored.on:
        off = context.switches_off | {Switch.BOT_COMMANDS.value}
        return replace(context, commands=None, switches_off=off)
    chat = {"command_level": level}
    if container_refuses(_level(stored, chat)):
        named = Switch.BOT_COMMAND_LEVEL if level is None else Switch.CHAT_COMMAND_LEVEL
        off = context.switches_off | {named.value}
        return replace(context, commands=None, switches_off=off)
    return replace(context, commands=_grant(bot_id, bot_name, stored, chat))
