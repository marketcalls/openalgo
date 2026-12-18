"""The command levels, and the grant one turn runs its commands under.

No database or agno import: ``ToolContext`` carries a :class:`CommandGrant`.

Each model kind reads a level its own way (:mod:`services.agent.engines`
maps it for Claude Code and Codex):

========================  ==========================  ===========================  ==========================
Level                     API model                   Claude Code                  Codex
========================  ==========================  ===========================  ==========================
Ask for approval          a card for each command;    permission mode ``default``;  ``untrusted``,
                          a saved one runs            each Bash request is a card;  ``workspace-write``; each
                                                      a saved one is allowed        request is a card; a saved
                                                                                    one is allowed
Approve for me            as Ask: no reviewer         permission mode ``auto``;     ``on-request`` with the
                                                      what it would ask is a card   ``auto_review`` reviewer
Full access               runs every command          ``bypassPermissions``         ``never``,
                                                                                    ``danger-full-access``
========================  ==========================  ===========================  ==========================

Below Full access Claude Code also has an ask rule for its shell tools, so no
allow rule of the operator's runs a command unasked. Codex at ``untrusted``
runs the commands it counts as read-only without asking (codex-cli 0.174.0).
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


WORKSPACE_WRITE = "workspaceWrite"


@dataclass(frozen=True)
class CodexPolicy:
    """A level as Codex's ``thread/start`` and ``turn/start`` take it (codex-cli 0.174.0)."""

    approval_policy: str
    reviewer: str
    sandbox: str
    sandbox_policy: str

    @property
    def sandboxed(self) -> bool:
        """Whether Codex runs the level's commands in its sandbox: below Full access."""
        return self.sandbox_policy == WORKSPACE_WRITE

    def turn_sandbox(self, folder: str) -> dict[str, object]:
        """``sandboxPolicy`` for ``turn/start``: writes only in ``folder`` below Full access.

        SECURITY: codex-cli 0.174.0 also lets a workspace-write command write in
        ``/tmp`` and ``$TMPDIR`` unless told not to, and backtests and Code
        routines run in folders there (``openalgo-backtest-*``,
        ``openalgo-routine-*``), where a command could rewrite a running
        backtest's strategy or result.
        """
        if self.sandboxed:
            return {
                "type": WORKSPACE_WRITE,
                "writableRoots": [folder],
                "networkAccess": True,
                "excludeSlashTmp": True,
                "excludeTmpdirEnvVar": True,
            }
        return {"type": self.sandbox_policy}


CODEX_POLICIES: dict[str, CodexPolicy] = {
    ASK: CodexPolicy("untrusted", "user", "workspace-write", WORKSPACE_WRITE),
    AUTO: CodexPolicy("on-request", "auto_review", "workspace-write", WORKSPACE_WRITE),
    FULL: CodexPolicy("never", "user", "danger-full-access", "dangerFullAccess"),
}
