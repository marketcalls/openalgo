"""Bots: a name, instructions of their own, a model and the tools they may use.

Every chat conversation belongs to a bot. One with no ``bot_id`` belongs to the
built-in bot, :func:`builtin`: a bot like any other, kept in a row of its own
(``ag_builtin_bot``) that can be neither archived nor deleted. Every feature
reads it through :func:`by_id` with None and changes it through
``agent_db.update_bot`` with None, as it does another bot by its id.

A bot's row narrows a run and never widens it: its toolkits and connectors are
an allow-list over what the run would otherwise get, and ``may_trade`` can only
take the order tools away. The built-in bot starts with every toolkit and
connector and ``may_trade`` on, as it ran before it had a row, so until the
trader narrows it its trading follows the request and the operator's switch.

Skills are the other way round: none is on until the trader turns it on for a
bot. A skill on adds its guidance and the toolkits it brings, never the order tools.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import Any

from sqlalchemy.exc import SQLAlchemyError

from database import agent_db
from services.agent import prompts
from services.agent import tools as agent_tools
from services.agent.skills import registry as skill_registry
from services.agent.switches import SETTING_TOOLKIT, Switch
from services.agent.tools import ToolContext
from utils.logging import get_logger

logger = get_logger(__name__)

NAME_CHARS = 80
DESCRIPTION_CHARS = 300
INSTRUCTIONS_CHARS = 6000
COLOR_CHARS = 20
MAX_BOTS = 50
BUILTIN_NAME = agent_db.BUILTIN_BOT_NAME
#: How a route or a page names the built-in bot where another bot is named by its id.
BUILTIN_REF = "builtin"
SECTION_KEY = "bot"
WEB_TOOLKIT = "websearch"
MCP_TOOLKIT = "mcp"
ORDERS_TOOLKIT = "orders"
ACCOUNT_TOOLKIT = "account"
SKILLS_TOOLKIT = "skills"
SKILL_CARD_TOOLKIT = "skill_card"
#: Follows the bot's command switch (``services.agent.commands``), not its
#: toolkit list.
COMMANDS_TOOLKIT = "commands"
#: Draws only what the turn's own reads returned, so it adds nothing a bot may reach.
SHOW_DATA_TOOLKIT = "show_data"
#: Reads only the usage ledger's totals, never a chat's words.
USAGE_TOOLKIT = "usage"
#: Offered to every bot, never listed among the tools a bot is set up with.
ALWAYS_OFFERED = frozenset(
    {ORDERS_TOOLKIT, SETTING_TOOLKIT, COMMANDS_TOOLKIT, SHOW_DATA_TOOLKIT, USAGE_TOOLKIT}
)


@dataclass(frozen=True)
class Bot:
    """One bot, as a run reads it.

    Attributes:
        id: The ``ag_bot`` row, None for the built-in bot (``ag_builtin_bot``).
        name: What the chat calls it.
        description: Its one-line job, empty for none.
        instructions: Its own instructions, added to the system prompt.
        model_id: Its model row, None for the default model.
        reasoning_effort: Its effort, None for the model row's own.
        toolkits: The toolkit keys it may use, None for every one. The order
            toolkit is never listed: ``may_trade`` alone decides it.
        connectors: The connector keys it may reach, None for every enabled one.
        skills: The skills turned on for it; empty for none.
        may_trade: Whether its runs may be offered the order tools at all.
        paper: Whether its orders and account reads go to the sandbox, whatever
            the platform's mode.
        archived: Whether it is put away: it answers nothing until restored.
    """

    id: int | None
    name: str
    description: str = ""
    instructions: str = ""
    model_id: int | None = None
    reasoning_effort: str | None = None
    toolkits: frozenset[str] | None = None
    connectors: frozenset[str] | None = None
    skills: frozenset[str] = frozenset()
    may_trade: bool = True
    paper: bool = False
    archived: bool = False


class BotUnreadable(RuntimeError):
    """A chat's bot could not be read, so what it may do is unknown and its turn must not run."""


def _keys(value: Any) -> frozenset[str] | None:
    return frozenset(str(item) for item in value) if isinstance(value, list) else None


def from_row(row: Mapping[str, Any]) -> Bot:
    """A bot from its :func:`agent_db.bot_to_dict` payload."""
    return Bot(
        id=None if row["id"] is None else int(row["id"]),
        name=str(row["name"]),
        description=str(row.get("description") or ""),
        instructions=str(row.get("instructions") or ""),
        model_id=row.get("model_id"),
        reasoning_effort=row.get("reasoning_effort"),
        toolkits=_keys(row.get("toolkits")),
        connectors=_keys(row.get("connectors")),
        skills=_keys(row.get("skills")) or frozenset(),
        may_trade=bool(row.get("may_trade")),
        paper=bool(row.get("paper")),
        archived=bool(row.get("archived")),
    )


def ref(bot_id: int | None) -> str:
    """How a route or a page names bot ``bot_id``: its id as text, or :data:`BUILTIN_REF`."""
    return BUILTIN_REF if bot_id is None else str(bot_id)


def of_ref(raw: str) -> int | None:
    """The bot a route names: None for :data:`BUILTIN_REF`, else its id.

    Raises:
        ValueError: ``raw`` names neither.
    """
    if raw == BUILTIN_REF:
        return None
    if not raw.isdigit():
        raise ValueError(f"{raw} is not a bot")
    return int(raw)


def builtin() -> Bot:
    """The built-in bot, as its row says.

    Raises:
        BotUnreadable: The row could not be read or made.
    """
    found = by_id(None, "")
    if found is None:
        raise BotUnreadable("The built-in bot has no row")
    return found


def by_id(bot_id: int | None, user_id: str) -> Bot | None:
    """The bot ``bot_id`` of ``user_id``, the built-in bot for None; None for a missing row.

    Raises:
        BotUnreadable: The read failed.
    """
    row = payload(bot_id, user_id)
    return from_row(row) if row is not None else None


def payload(bot_id: int | None, user_id: str) -> dict[str, Any] | None:
    """Bot ``bot_id`` as a page reads it, look included; the built-in bot's for None.

    Raises:
        BotUnreadable: The read failed.
    """
    try:
        row = agent_db.bot_row(bot_id, user_id)
    except SQLAlchemyError as exc:
        logger.exception("Could not read agent bot %s", bot_id)
        raise BotUnreadable(f"Could not read bot {bot_id}") from exc
    return agent_db.bot_to_dict(row) if row is not None else None


def name_of(bot_id: int | None, user_id: str) -> str:
    """What a page or a message calls bot ``bot_id``: its name, or the built-in bot's
    first name when it is gone or cannot be read."""
    try:
        found = by_id(bot_id, user_id)
    except BotUnreadable:
        found = None
    return found.name if found is not None else BUILTIN_NAME


def builtin_name() -> str:
    """The built-in bot's name, or :data:`BUILTIN_NAME` when its row cannot be read."""
    return name_of(None, "")


def set_skills(bot_id: int | None, user_id: str, names: Any) -> frozenset[str]:
    """Turn on exactly the skills ``names`` for a bot, None for the built-in bot.

    Raises:
        ValueError: ``names`` is not a list of skills that exist, or the
            switches could not be stored. The message says which.
    """
    from services.agent import bot_history

    checked_names = frozenset(_skill_names({"skills": names}))
    updated, message = agent_db.update_bot(
        bot_id, user_id, {"skills": sorted(checked_names)}, journal=bot_history.changes
    )
    if updated is None:
        raise ValueError(message or "Could not save the bot's skills")
    return checked_names


def of_conversation(conversation: Mapping[str, Any] | None, user_id: str) -> Bot:
    """The bot a conversation belongs to.

    Deleting a bot moves its chats to the built-in bot in the same write, so a
    chat that still names a bot nobody can read is never given the built-in
    bot's freedom to trade.

    Raises:
        BotUnreadable: The conversation names a bot that could not be read.
    """
    if conversation is None:
        return builtin()
    bot_id = conversation.get("bot_id")
    found = by_id(bot_id, user_id)
    if found is None:
        raise BotUnreadable(f"Bot {bot_id} of this chat no longer exists")
    return found


def archived_refusal(bot: Bot) -> str:
    """Why an archived bot does not answer, and how to bring it back."""
    return f"{bot.name} is archived. Restore it from Archived bots in the sidebar to chat with it."


def model_for(bot: Bot, conversation: Mapping[str, Any] | None) -> int | None:
    """The model row a turn runs on: the conversation's own, else its bot's, else None.

    None is the default model.
    """
    moved = conversation.get("model_id") if conversation is not None else None
    return moved if moved is not None else bot.model_id


def may_use(bot: Bot, toolkit: str) -> bool:
    """Whether ``bot`` may use the toolkit keyed ``toolkit``."""
    return bot.toolkits is None or toolkit in bot.toolkits


def scoped(context: ToolContext, bot: Bot, *, trades_alone: bool = False) -> ToolContext:
    """``context`` narrowed to what ``bot`` may use.

    The web and connector switches go off with their toolkits, which also keeps
    their prompt sections and an engine's own web tools out of the run. A paper
    bot's run is a paper run, and never the other way round. The bot's own
    switches that keep orders, account reads or connectors off are named on the
    context (:func:`switches_off`).

    SECURITY: a run that places orders without asking (``trades_alone``) is
    offered no skill and no toolkit a skill brings, such as the backtest code
    runner, which runs without asking the trader first.
    """
    from services.agent.skills import catalog

    skills = catalog.NO_SKILLS if trades_alone else catalog.for_run(bot.skills, context.surface)
    brought = (
        skills.toolkits
        | ({SKILLS_TOOLKIT} if skills.on else frozenset())
        | ({SKILL_CARD_TOOLKIT} if skills.off else frozenset())
    )
    return replace(
        context,
        paper=context.paper or bot.paper,
        trading_enabled=context.trading_enabled and bot.may_trade,
        web_search_enabled=context.web_search_enabled and may_use(bot, WEB_TOOLKIT),
        mcp_enabled=context.mcp_enabled and may_use(bot, MCP_TOOLKIT),
        toolkits=bot.toolkits | ALWAYS_OFFERED | brought if bot.toolkits is not None else None,
        connectors=bot.connectors,
        bot_id=bot.id,
        switches_off=context.switches_off | switches_off(bot),
        skills=skills.on,
        skill_toolkits=brought,
        skills_off=skills.off,
    )


def switches_off(bot: Bot) -> frozenset[str]:
    """The switches of ``bot`` that keep one of its abilities off."""
    off = {
        Switch.BOT_TRADING: not bot.may_trade,
        Switch.BOT_ACCOUNT: not may_use(bot, ACCOUNT_TOOLKIT),
        Switch.BOT_CONNECTORS: not may_use(bot, MCP_TOOLKIT),
    }
    return frozenset(switch.value for switch, is_off in off.items() if is_off)


def run_the_sandbox() -> None:
    """Start the sandbox's execution engine and square-off scheduler for a paper bot.

    The platform starts them with analyzer mode, and a paper bot on a live
    platform needs them as much: they fill its pending orders and square off
    its positions. Both starts do nothing when already running.
    """
    from sandbox.execution_thread import start_execution_engine
    from sandbox.squareoff_thread import start_squareoff_scheduler

    try:
        started, message = start_execution_engine()
        if not started:
            logger.warning(
                "The sandbox execution engine did not start for a paper bot: %s", message
            )
        start_squareoff_scheduler()
    except Exception:
        logger.exception("Could not start the sandbox for a paper bot")


def section(bot: Bot) -> prompts.PromptSection:
    """The system prompt section that names the bot, its job and its own instructions."""
    lines = [f"Your name is {bot.name}."]
    if bot.description.strip():
        lines.append(f"Your job: {bot.description.strip()}")
    if bot.instructions.strip():
        lines.extend(("", bot.instructions.strip()))
    return prompts.PromptSection(
        key=SECTION_KEY,
        title=f"YOU ARE {bot.name.upper()}",
        body="\n".join(lines),
        order=12,
    )


#: Toolkits a bot's Tools page does not list: those offered to every bot, and the
#: skill tools, a skill's own toolkits among them, which come with a skill turned on.
NOT_CHOSEN = (
    ALWAYS_OFFERED | {SKILLS_TOOLKIT, SKILL_CARD_TOOLKIT} | skill_registry.brought_toolkits()
)


def toolkit_choices() -> dict[str, str]:
    """The toolkits a chat bot can be given, key to description, in registry order."""
    return {
        spec.key: spec.description
        for spec in agent_tools.registered_specs()
        if agent_tools.SURFACE_CHAT in spec.surfaces and spec.key not in NOT_CHOSEN
    }


def _toolkit_keys(values: Mapping[str, Any]) -> list[str] | None:
    known = frozenset(toolkit_choices()) | {SKILLS_TOOLKIT}
    return _key_list(values, "toolkits", known)


def _skill_names(values: Mapping[str, Any]) -> list[str]:
    """The skills a request turns on: a list of names that exist; null is none."""
    from services.agent.skills import catalog

    raw = values.get("skills")
    if raw is None:
        return []
    if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
        raise ValueError("skills must be a list of skill names")
    unknown = sorted(set(raw) - catalog.known_names())
    if unknown:
        raise ValueError(f"skills names what does not exist: {', '.join(unknown)}")
    return sorted(set(raw))


def _text(values: Mapping[str, Any], field: str, limit: int, *, required: bool) -> str | None:
    raw = values.get(field)
    text = str(raw).strip() if raw is not None else ""
    if not text:
        if required:
            raise ValueError(f"{field} is required")
        return None
    if len(text) > limit:
        raise ValueError(f"{field} is longer than {limit} characters")
    return text


def _key_list(values: Mapping[str, Any], field: str, known: frozenset[str]) -> list[str] | None:
    raw = values.get(field)
    if raw is None:
        return None
    if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
        raise ValueError(f"{field} must be a list of names, or null for all of them")
    unknown = sorted(set(raw) - known)
    if unknown:
        raise ValueError(f"{field} names what does not exist: {', '.join(unknown)}")
    return sorted(set(raw))


def checked_model(raw: Any) -> int | None:
    """``raw`` as an enabled model's id; None stays None, the default model.

    Raises:
        ValueError: ``raw`` is not a whole number or names no enabled model.
    """
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ValueError("model_id must be a model's id, or null for the default model")
    row = agent_db.get_model(raw)
    if row is None or not row.enabled:
        raise ValueError("model_id names no enabled model")
    return raw


def _effort(values: Mapping[str, Any]) -> str | None:
    effort = values.get("reasoning_effort")
    if effort is not None and effort not in agent_db.REASONING_EFFORTS:
        raise ValueError(
            f"reasoning_effort must be one of {', '.join(agent_db.REASONING_EFFORTS)}, or null"
        )
    return effort


FACE_COLORS = ("white", "black")


def _face_color(values: Mapping[str, Any]) -> str | None:
    face = values.get("face_color")
    if face is not None and face not in FACE_COLORS:
        raise ValueError(f"face_color must be one of {', '.join(FACE_COLORS)}, or null")
    return face


#: The mascot bodies, in the picker's order; the frontend draws each one.
BODY_SHAPES = (
    "candle",
    "circle",
    "squircle",
    "capsule",
    "blob",
    "egg",
    "drop",
    "cloud",
    "ghost",
    "shield",
    "hexagon",
    "diamond",
    "star",
)


def _shape(values: Mapping[str, Any]) -> str | None:
    shape = values.get("shape")
    if shape is not None and shape not in BODY_SHAPES:
        raise ValueError(f"shape must be one of {', '.join(BODY_SHAPES)}, or null")
    return shape


def _connectors(values: Mapping[str, Any]) -> list[str] | None:
    from services.agent.mcp import registry

    known = frozenset(item.spec.key for item in registry.connectors())
    return _key_list(values, "connectors", known)


def _flag(values: Mapping[str, Any], field: str) -> bool:
    value = values.get(field, False)
    if not isinstance(value, bool):
        raise ValueError(f"{field} must be true or false")
    return value


def _on_unless_off(values: Mapping[str, Any], field: str) -> bool:
    value = values.get(field, True)
    if not isinstance(value, bool):
        raise ValueError(f"{field} must be true or false")
    return value


def _position(values: Mapping[str, Any]) -> int:
    position = values.get("position", 0)
    if isinstance(position, bool) or not isinstance(position, int):
        raise ValueError("position must be a whole number")
    return position


_CHECKS: dict[str, Callable[[Mapping[str, Any]], Any]] = {
    "name": lambda values: _text(values, "name", NAME_CHARS, required=True),
    "description": lambda values: _text(values, "description", DESCRIPTION_CHARS, required=False),
    "instructions": lambda values: _text(
        values, "instructions", INSTRUCTIONS_CHARS, required=False
    ),
    "color": lambda values: _text(values, "color", COLOR_CHARS, required=False),
    "face_color": _face_color,
    "shape": _shape,
    "model_id": lambda values: checked_model(values.get("model_id")),
    "reasoning_effort": _effort,
    "toolkits": _toolkit_keys,
    "connectors": _connectors,
    "skills": _skill_names,
    "may_trade": lambda values: _flag(values, "may_trade"),
    "paper": lambda values: _flag(values, "paper"),
    "archived": lambda values: _flag(values, "archived"),
    "automations_on": lambda values: _on_unless_off(values, "automations_on"),
    "position": _position,
}


def checked(values: Mapping[str, Any], *, creating: bool) -> dict[str, Any]:
    """The bot fields in ``values``, checked; every field when ``creating``.

    Raises:
        ValueError: A field is missing, too long, of the wrong type, or names a
            model, toolkit or connector that does not exist. The message says which.
    """
    return {field: check(values) for field, check in _CHECKS.items() if creating or field in values}
