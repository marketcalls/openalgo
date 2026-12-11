"""The command levels, and the grant one turn runs its commands under.

No database or agno import: ``ToolContext`` carries a :class:`CommandGrant`.

Each model kind reads a level its own way (:mod:`services.agent.engines`
maps it for Claude Code and Codex):

========================  ==========================  ===========================  ==========================
Level                     API model                   Claude Code                  Codex
========================  ==========================  ===========================  ==========================
Ask for approval          a card for each command;    permission mode ``default``;  ``untrusted``,
                          a saved one runs            each Bash request is a card;  ``workspace-write``; each
                                                      a saved one is allowed        request is a card
Approve for me            as Ask: no reviewer         permission mode ``auto``      ``on-request`` with the
                                                                                    ``auto_review`` reviewer
Full access               runs every command          ``bypassPermissions``         ``never``,
                                                                                    ``danger-full-access``
========================  ==========================  ===========================  ==========================
"""

from __future__ import annotations

from dataclasses import dataclass

ASK = "ask"
AUTO = "auto"
FULL = "full"
LEVELS: tuple[str, ...] = (ASK, AUTO, FULL)

API = "api"
CLAUDE_CODE = "claude_code"
CODEX = "codex"
BUILTIN_REF = "builtin"
#: The model kinds a saved command belongs to.
MODEL_KINDS: tuple[str, ...] = (API, CLAUDE_CODE, CODEX)


@dataclass(frozen=True)
class CommandGrant:
    """What one turn may do with commands; a turn with none runs no command.

    Attributes:
        level: One of :data:`LEVELS`, the chat's own or its bot's.
        folder: The absolute working folder.
        bot_id: The bot, None for the built-in bot.
        bot_name: What the approval card calls the bot.
    """

    level: str
    folder: str
    bot_id: int | None
    bot_name: str

    @property
    def bot_ref(self) -> str:
        """The bot as a route names it: its id, or ``builtin``."""
        return BUILTIN_REF if self.bot_id is None else str(self.bot_id)


def api_asks(level: str) -> bool:
    """Whether an API model asks the trader before a command that is not saved.

    An API model has no reviewer of its own, so Approve for me asks as Ask for
    approval does; any level that is not Full access asks.
    """
    return level != FULL
