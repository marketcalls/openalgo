"""The approval level a bot runs at, and what each level lets a tool do without asking.

One level per bot, which a chat may set for itself, decides when any tool asks
the trader: OpenAlgo's own tools, a connector's and a command. The command
levels are the same setting: a bot's or chat's ``command_level`` is the level
its commands run at, and ``approval_level`` the level of everything else.
Choosing a level writes both.

========================  ====================  =====================  =====================
Tool class                Ask for approval      Approve for me         Full access
========================  ====================  =====================  =====================
read                      runs                  runs                   runs
the bot's own settings    runs, in its history  runs, in its history   runs, in its history
write (a strategy,        a card                a card                 runs, approved by
OpenScript or flow                                                     the level
save)
a routine's code or       a card                a card                 a card
its delete
connector                 Allow runs, Ask       as Ask                 as Ask
                          first asks, Blocked
                          is never offered; a
                          tool OpenAlgo's
                          review marks as
                          changing something
                          asks
command                   a card; a saved       the engine's own       runs
                          command runs          reviewer where it
                                                has one, else a card
order and money           the order rules       the order rules        the order rules
========================  ====================  =====================  =====================

SECURITY: no level loosens an order. Placing, modifying, cancelling or closing
an order, resuming a routine that places orders on its own, and a connector
tool named for an order or a transfer keep the order path's own rules at every
level: the bot's ``may_trade`` switch, the order guard, the holds and the
card, or a trading routine's allowance (:data:`Verdict.ORDER_RULES`).

SECURITY: no level approves a routine's code or its delete. The code runs as
OpenAlgo's own user, outside any sandbox, so only code the trader approved on its
card runs; a delete removes a routine of any of the trader's bots for good
(:data:`ToolClass.ROUTINE`).

SECURITY: only the trader sets a level, through a signed-in settings or chat
route. No tool takes a level, so text a tool read, another bot relayed or a
webhook sent cannot raise one, and an approval it claims is information.

A bot or chat whose ``approval_level`` is null was set before approval levels:
everything but its commands asks as it did then (:data:`ASK`), and its commands
keep the level they had (:func:`resolve`).

SECURITY: a release from before approval levels, run on this store after this
one, writes ``command_level`` alone. This one always writes both columns with
one level, so where the two differ the trader last chose there, for commands
only: ``approval_level`` then counts for nothing, and everything but commands
asks until they choose a level here. So does a chat with only a
``command_level``, which that release may have lowered under a bot that is at
Full access here.

Every decision reads the level when it is made (:func:`current`), so a level
changed while the bot works applies to its next call: an API model's commands,
every call an engine sends through OpenAlgo's bridge, and an engine's commands.
An engine's own permission mode is set when its turn starts; a request it still
sends is answered at the new level, and the mode itself follows from its next
turn. An API model's saves are the one exception, because agno decides whether
a call pauses from the run's tools before any hook runs: a level lowered while
it works refuses its next save (:func:`level_guard`), but one raised to Full
access lets its saves run from the trader's next message, and a save in the
current run still shows its card, labelled with the new level.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from sqlalchemy.exc import SQLAlchemyError

from services.agent.commands.claude_turn import PERMISSION_MODES
from services.agent.commands.levels import (
    API,
    ASK,
    AUTO,
    CLAUDE_CODE,
    CODEX,
    CODEX_POLICIES,
    FULL,
    LEVELS,
    CodexPolicy,
)
from utils.logging import get_logger

logger = get_logger(__name__)

LABELS: Mapping[str, str] = {
    ASK: "Ask for approval",
    AUTO: "Approve for me",
    FULL: "Full access",
}
HINTS: Mapping[str, str] = {
    ASK: (
        "Asks you before anything that changes something: a save, a connector tool that "
        "changes something, a command. Reads run. A command you saved with Always allow "
        "runs without asking."
    ),
    AUTO: (
        "Claude Code and Codex let their own reviewer approve routine commands and ask you "
        "about the rest. Everything else asks you as with Ask for approval."
    ),
    FULL: (
        "Runs strategy, OpenScript and flow saves and commands without asking you. Routine "
        "code, deleting a routine and a connector tool that changes something still ask, and "
        "orders keep their own rules."
    ),
}
ORDERS_KEPT = (
    "Orders keep their own approval at every level: the bot's switch to place orders, the "
    "order checks and your approval of each one, unless a routine you set to trade on its own "
    "places it."
)
APPROVED_BY_LEVEL = "Approved by the chat's Full access level."


class ToolClass(StrEnum):
    """What a tool call does, as the level reads it."""

    READ = "read"
    OWN = "own"
    WRITE = "write"
    #: A routine's code or its delete: a card at every level.
    ROUTINE = "routine"
    CONNECTOR = "connector"
    COMMAND = "command"
    ORDER = "order"


class Verdict(StrEnum):
    """What a call does at a level.

    ``run`` runs without a card. ``ask`` opens a card. ``reviewer`` leaves the
    call to the engine's own reviewer, which asks the trader about what it does
    not approve. ``block`` is never offered. ``order_rules`` keeps the order
    path's own rules, which no level changes.
    """

    RUN = "run"
    ASK = "ask"
    REVIEWER = "reviewer"
    BLOCK = "block"
    ORDER_RULES = "order_rules"


@dataclass(frozen=True)
class ModelKind:
    """One model kind, as the levels read it.

    Attributes:
        key: The kind's name, as a saved command and a turn name it.
        title: The kind in words.
        commands: Whether it runs commands on this computer.
        reviewer: Whether Approve for me hands its commands to its own reviewer.
        modes: Its own permission mode at each level, for its commands.
    """

    key: str
    title: str
    commands: bool
    reviewer: bool
    modes: Mapping[str, str]


OPENCODE = "opencode"
ANTIGRAVITY = "antigravity"
GROK = "grok"
GROK_BUILD = "grok_build"
_ASK_ONLY_MODES: Mapping[str, str] = {
    ASK: "OpenAlgo's bridge asks",
    AUTO: "OpenAlgo's bridge asks",
    FULL: "OpenAlgo's bridge runs",
}


def _codex_mode(policy: CodexPolicy) -> str:
    return f"{policy.approval_policy}, reviewer {policy.reviewer}, {policy.sandbox}"


MODEL_KINDS: Mapping[str, ModelKind] = {
    kind.key: kind
    for kind in (
        ModelKind(
            API,
            "API model",
            commands=True,
            reviewer=False,
            modes={ASK: "OpenAlgo asks", AUTO: "OpenAlgo asks", FULL: "runs"},
        ),
        ModelKind(
            CLAUDE_CODE,
            "Claude Code",
            commands=True,
            reviewer=True,
            modes=PERMISSION_MODES,
        ),
        ModelKind(
            CODEX,
            "Codex",
            commands=True,
            reviewer=True,
            modes={level: _codex_mode(policy) for level, policy in CODEX_POLICIES.items()},
        ),
        ModelKind(OPENCODE, "OpenCode", commands=False, reviewer=False, modes=_ASK_ONLY_MODES),
        ModelKind(
            ANTIGRAVITY, "Antigravity", commands=False, reviewer=False, modes=_ASK_ONLY_MODES
        ),
        ModelKind(GROK, "Grok Build", commands=False, reviewer=False, modes=_ASK_ONLY_MODES),
        ModelKind(
            GROK_BUILD, "Grok Build SDK", commands=False, reviewer=False, modes=_ASK_ONLY_MODES
        ),
    )
}


def model_kind(key: str) -> ModelKind:
    """The kind named ``key``; an unknown kind runs nothing on its own reviewer."""
    return MODEL_KINDS.get(key) or ModelKind(key, key, False, False, _ASK_ONLY_MODES)


def level_of(value: object) -> str:
    """A level as stored, with anything unknown read as Ask for approval."""
    return value if isinstance(value, str) and value in LEVELS else ASK


def decide(
    level: str,
    tool_class: ToolClass,
    kind: str,
    *,
    connector_state: str | None = None,
    saved: bool = False,
) -> Verdict:
    """What a call of ``tool_class`` does at ``level`` on model kind ``kind``.

    Args:
        level: The level the call is decided at; anything unknown is Ask.
        tool_class: What the call does.
        kind: The model kind the turn runs on.
        connector_state: For a connector tool, the trader's own setting for
            it: ``allow``, ``ask`` or ``block``.
        saved: For a command, the trader saved exactly this one with Always allow.
    """
    from services.agent.mcp import permissions

    level = level_of(level)
    if tool_class is ToolClass.ORDER:
        return Verdict.ORDER_RULES
    if tool_class in (ToolClass.READ, ToolClass.OWN):
        return Verdict.RUN
    if tool_class is ToolClass.ROUTINE:
        return Verdict.ASK
    if tool_class is ToolClass.CONNECTOR:
        if connector_state == permissions.BLOCK:
            return Verdict.BLOCK
        return Verdict.RUN if connector_state == permissions.ALLOW else Verdict.ASK
    if level == FULL:
        return Verdict.RUN
    if tool_class is ToolClass.COMMAND:
        if saved:
            return Verdict.RUN
        if level == AUTO and model_kind(kind).reviewer:
            return Verdict.REVIEWER
    return Verdict.ASK


def class_of(tool: str) -> ToolClass:
    """The class of one of OpenAlgo's own tools, by its bare name.

    ``request_mcp_action`` is the one way a connector tool that asks is called,
    and no level answers it; a connector's own tools keep the trader's setting
    for each (``Connector.permission``).
    """
    from services.agent import write_actions
    from services.agent.commands.asking import TOOL as COMMAND_TOOL
    from services.agent.tools.mcp import MCP_ACTION_TOOL
    from services.agent.tools.orders import MUTATING_TOOLS
    from services.agent.tools.routines import APPROVAL_VIEWS, RESUME_TOOL

    if tool in MUTATING_TOOLS or tool == RESUME_TOOL:
        return ToolClass.ORDER
    if tool in APPROVAL_VIEWS:
        return ToolClass.ROUTINE
    if tool == COMMAND_TOOL:
        return ToolClass.COMMAND
    if tool == MCP_ACTION_TOOL:
        return ToolClass.CONNECTOR
    if tool in level_approvable():
        return ToolClass.WRITE
    if write_actions.writes(tool, None):
        return ToolClass.OWN
    return ToolClass.READ


def level_approvable() -> frozenset[str]:
    """OpenAlgo's tools that ask below Full access and run at it: the strategy,
    OpenScript and flow saves. No routine card is one (:data:`ToolClass.ROUTINE`)."""
    from services.agent.approval_views import VIEWS
    from services.agent.tools.routines import APPROVAL_VIEWS

    return frozenset(VIEWS) - frozenset(APPROVAL_VIEWS)


@dataclass(frozen=True)
class Levels:
    """The levels one chat runs at.

    Attributes:
        level: Every call's level but a command's.
        commands: A command's level.
    """

    level: str
    commands: str

    @property
    def label(self) -> str:
        """The levels in words, as a card and the composer show them."""
        if self.level == self.commands or (self.level, self.commands) == (ASK, AUTO):
            return LABELS[self.commands]
        return f"{LABELS[self.level]}, commands at {LABELS[self.commands]}"


ASK_ALL = Levels(ASK, ASK)


def resolve(
    bot_level: str | None,
    bot_commands: str,
    chat_level: str | None = None,
    chat_commands: str | None = None,
) -> Levels:
    """The levels a chat runs at, from what its bot and the chat store.

    A chat's own level wins over its bot's. A level stored as null was set before
    approval levels: everything but commands asks, as it did, and commands keep
    the level stored for them.
    """
    bot = _of_row(bot_level, bot_commands)
    if chat_commands is not None:
        return _of_row(chat_level, chat_commands)
    return bot if chat_level is None else Levels(ASK, bot.commands)


def _of_row(level: str | None, commands: str) -> Levels:
    """The levels one row's two columns store: the level of both, else only its commands'."""
    commands = level_of(commands)
    return Levels(commands if level is not None and level_of(level) == commands else ASK, commands)


def shown_level(chat_level: str | None, chat_commands: str | None) -> str | None:
    """The level the page marks as a chat's own; None when it follows its bot."""
    if chat_commands is not None:
        return level_of(chat_commands)
    return None if chat_level is None else ASK


def current(user_id: str, bot_id: int | None, conversation_id: object) -> Levels:
    """The levels a chat runs at now, read for the decision about to be made.

    Fails closed: a bot or chat that cannot be read, or no longer exists, asks
    for everything.
    """
    from database import agent_commands_db

    try:
        bot = agent_commands_db.stored_commands(bot_id, user_id)
        chat = None
        if conversation_id is not None and str(conversation_id).isdigit():
            chat = agent_commands_db.chat_level(int(str(conversation_id)), user_id)
            if chat is None:
                return ASK_ALL
    except (SQLAlchemyError, agent_commands_db.BotNotFound):
        logger.exception("Could not read the approval level of bot %s", bot_id)
        return ASK_ALL
    return resolve(
        bot.approval,
        bot.level,
        None if chat is None else chat.approval,
        None if chat is None else chat.level,
    )


#: The attribute naming, on an API run's toolkit, the tools its Full access level
#: runs without pausing (:func:`for_api_run`).
LEVEL_APPROVED = "level_approved_tools"
LEVEL_LOWERED = (
    "This chat's approval level is now {level}, so {name} was not run. End your turn: the "
    "trader's next message runs at the new level, where it asks them first."
)
UNSHOWN = (
    "{name} was not run: its {missing} cannot be shown whole (missing, too long, of the wrong "
    "type, holding a character that reorders how it reads, or writing out a credential), "
    "and Full access runs only what a card could show. "
    "Call it again with that fixed."
)


def for_api_run(toolkits: list[Any], context: Any) -> list[Any]:
    """An API run's ``toolkits``, its saves run without pausing when the chat is at Full access.

    Called once the run's toolkits are built and sent, so a save never moves
    behind the tool directory, where :func:`level_guard` would not see it. Each
    save it lets run is named on its toolkit under :data:`LEVEL_APPROVED`, and
    :func:`level_guard` reads the level again before it runs.
    """
    level = getattr(context, "approval_level", None)
    if level is None:
        level = current(
            str(getattr(context, "user_id", "") or ""),
            getattr(context, "bot_id", None),
            getattr(context, "conversation_id", None),
        ).level
    if level != FULL:
        return toolkits
    approvable = level_approvable()
    for toolkit in toolkits:
        functions = getattr(toolkit, "functions", None) or {}
        named = frozenset(name for name in functions if name in approvable)
        for name in named:
            functions[name].requires_confirmation = False
        if named:
            setattr(toolkit, LEVEL_APPROVED, named)
    return toolkits


def level_guard(
    function_name: str,
    function_call: Callable[..., Any],
    arguments: dict[str, Any],
    run_context: Any = None,
) -> Any:
    """Run a save an API run's Full access level lets through, if the chat is still at it.

    SECURITY: the level is read again here, so a trader who lowered it while the
    bot worked is asked from the next save on: this one is refused, and the
    model is told to end its turn. A save runs only when its card could show it
    whole, and its decision is written to the audit trail as approved by the level.
    """
    toolkit = next(
        (
            toolkit
            for toolkit in getattr(run_context, "tools", None) or ()
            if function_name in getattr(toolkit, LEVEL_APPROVED, ())
        ),
        None,
    )
    if toolkit is None:
        return function_call(**arguments)
    return _run_by_level(toolkit, function_name, function_call, arguments)


def _run_by_level(
    toolkit: Any,
    name: str,
    function_call: Callable[..., Any],
    arguments: dict[str, Any],
) -> Any:
    from services.agent.approval_views import VIEWS
    from services.agent.safety import audit

    context = toolkit.context
    conversation_id = getattr(context, "conversation_id", None)
    levels = current(
        str(getattr(context, "user_id", "") or ""),
        getattr(context, "bot_id", None),
        conversation_id,
    )
    if levels.level != FULL:
        return LEVEL_LOWERED.format(level=LABELS[levels.level], name=name[:80])
    shown, missing = VIEWS[name](arguments, conversation_id)
    if missing:
        return UNSHOWN.format(name=name[:80], missing=", ".join(missing))
    audit.record_decision(
        name,
        approved=True,
        args=shown,
        conversation_id=conversation_id,
        run_id=getattr(context, "run_id", None),
        actor="level",
        note=APPROVED_BY_LEVEL,
    )
    return function_call(**arguments)


def label_now(context: Any) -> Callable[[], str]:
    """A reader of the approval level of ``context``'s chat in words, read when called."""

    def read() -> str:
        return current(
            str(getattr(context, "user_id", "") or ""),
            getattr(context, "bot_id", None),
            getattr(context, "conversation_id", None),
        ).label

    return read
