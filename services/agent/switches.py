"""The switches a trader sets that keep an ability off, and the page each is on.

A run with an ability off names the switch and its page instead of saying the
ability does not exist, and the settings card (:data:`SETTING_CARD`) opens that
page. Nothing here turns a switch on: security invariant, a switch changes only
on its own page, by the trader's hand.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from utils.logging import get_logger

logger = get_logger(__name__)

#: The viz kind of the settings card a run shows for a switch that is off.
SETTING_CARD = "setting_off"
#: The tool that shows it.
SETTING_TOOL = "show_setting"
#: The toolkit that offers it.
SETTING_TOOLKIT = "settings_card"


class Switch(StrEnum):
    """One switch the trader sets, by the ability it keeps off."""

    TRADING = "trading"
    BOT_TRADING = "bot_trading"
    CHAT_APP_TRADING = "chat_app_trading"
    VOICE_TRADING = "voice_trading"
    BOT_ACCOUNT = "bot_account"
    CONNECTORS = "connectors"
    BOT_CONNECTORS = "bot_connectors"
    BOT_COMMANDS = "bot_commands"
    BOT_COMMAND_LEVEL = "bot_command_level"
    CHAT_COMMAND_LEVEL = "chat_level"


#: The switches that keep a bot's commands off: its commands switch, or, in a
#: container, a level below Full access, the chat's own or else the bot's. Only
#: one at a time, since a level applies only once the switch is on.
COMMAND_SWITCHES = frozenset(
    {Switch.BOT_COMMANDS, Switch.BOT_COMMAND_LEVEL, Switch.CHAT_COMMAND_LEVEL}
)


#: The switches that keep orders off, each enough on its own.
ORDER_SWITCHES = frozenset(
    {Switch.TRADING, Switch.BOT_TRADING, Switch.CHAT_APP_TRADING, Switch.VOICE_TRADING}
)


@dataclass(frozen=True)
class Place:
    """Where a switch is, as the trader reads it.

    Attributes:
        ability: What it turns on, as the start of a sentence.
        name: The switch as its page labels it.
        where: The page, as the trader finds it.
        path: The page's address on this server; a bot's own page carries its id,
            a chat's own control its chat's page on the Agent page, empty when
            that chat is not known.
        said: How a run's prompt names it, when the page's label is a long
            sentence; empty to quote ``name``.
    """

    ability: str
    name: str
    where: str
    path: str
    said: str = ""

    @property
    def told(self) -> str:
        """The switch as a run's prompt names it."""
        return self.said or f'"{self.name}"'


#: A chat's page on the Agent page: the only place its own command menu is.
CHAT_PAGE = "/agent/c/"


def chat_page(conversation_id: object) -> str:
    """The Agent page address of chat ``conversation_id``; empty when it is not one."""
    chat = str(conversation_id or "")
    return CHAT_PAGE + chat if chat.isdigit() else ""


def place(switch: Switch, bot_id: int | None = None, conversation_id: object = None) -> Place:
    """Where ``switch`` is; a bot's switch on the page of bot ``bot_id``, a chat's own
    on the page of chat ``conversation_id``."""
    bot_page = f"/agent?bot={bot_id}&settings=" if bot_id is not None else "/agent?settings="
    bot_tools = "this bot's settings, Tools"
    return {
        Switch.TRADING: Place(
            "Placing orders",
            "Let the agent place orders",
            "Agent settings, Trading",
            "/agent/config/trading",
        ),
        Switch.BOT_TRADING: Place(
            "Placing orders for this bot",
            "May place orders",
            "this bot's settings",
            bot_page + "details",
        ),
        Switch.CHAT_APP_TRADING: Place(
            "Placing orders from this chat app",
            "Trade from Telegram, Trade from WhatsApp, Trade from Slack, or Trade from Discord",
            "Agent settings, Chat apps",
            "/agent/config/chat-apps",
        ),
        Switch.VOICE_TRADING: Place(
            "Placing orders by voice",
            "Let a spoken request reach the order tools",
            "Agent settings, Voice",
            "/agent/config/voice",
        ),
        Switch.BOT_ACCOUNT: Place(
            "Funds, positions, holdings and the order and trade books for this bot",
            _toolkit_label("account"),
            bot_tools,
            bot_page + "tools",
            said="the account tools",
        ),
        Switch.CONNECTORS: Place(
            "Connectors",
            "Let the agent use connectors",
            "Agent settings, Connectors",
            "/agent/config/connectors",
        ),
        Switch.BOT_CONNECTORS: Place(
            "Connectors for this bot",
            _toolkit_label("mcp"),
            bot_tools,
            bot_page + "tools",
            said="the connector tools",
        ),
        Switch.BOT_COMMANDS: Place(
            "Running commands on this computer for this bot",
            "Run commands",
            "this bot's settings",
            bot_page + "commands",
        ),
        Switch.BOT_COMMAND_LEVEL: Place(
            "Running commands in a container below Full access",
            "Full access",
            "this bot's settings",
            bot_page + "commands",
        ),
        Switch.CHAT_COMMAND_LEVEL: Place(
            "Running commands in a container below Full access",
            "Full access",
            "this chat",
            chat_page(conversation_id),
        ),
    }[switch]


def _toolkit_label(key: str) -> str:
    """A toolkit as a bot's Tools page lists it."""
    from services.agent import tools

    return next(spec.description for spec in tools.TOOLKITS if spec.key == key).rstrip(".")


def off_for(context: Any) -> tuple[Switch, ...]:
    """The switches that keep one of this run's abilities off, in :class:`Switch` order.

    The run's own (its bot's, its chat app's, its voice setting's) come on the
    context; the platform's two are read here, each counted off when it cannot
    be read, as the builder counts it.
    """
    off = {Switch(value) for value in getattr(context, "switches_off", ()) or ()}
    if not _platform_trading():
        off.add(Switch.TRADING)
    if _has_connectors(str(getattr(context, "surface", "chat"))):
        if not _platform_connectors():
            off.add(Switch.CONNECTORS)
    else:
        off.discard(Switch.BOT_CONNECTORS)
    return tuple(switch for switch in Switch if switch in off)


def _platform_trading() -> bool:
    from services.agent import settings

    try:
        return bool(settings.is_trading_enabled(fresh=True))
    except Exception:
        logger.exception("Could not read the agent trading setting to name it")
        return False


def _platform_connectors() -> bool:
    from services.agent import settings

    try:
        return bool(settings.is_mcp_enabled(fresh=True))
    except Exception:
        logger.exception("Could not read the agent connector setting to name it")
        return False


def _has_connectors(surface: str) -> bool:
    """Whether the trader has set up a connector offered on ``surface``."""
    from services.agent.mcp.registry import servers_for_surface

    try:
        return bool(servers_for_surface(surface))
    except Exception:
        logger.exception("Could not read the agent connectors to name their switch")
        return False


def prompt_lines(switches: Iterable[Switch], bot_id: int | None, *, card: bool) -> list[str]:
    """What a run is told about the switches that keep its abilities off.

    Args:
        switches: The switches off, from :func:`off_for`.
        bot_id: The run's bot, whose own switches are on its page.
        card: The run offers :data:`SETTING_TOOL`.

    Returns:
        One line naming every switch off and how to answer a request one of
        them keeps off; nothing when none is off.
    """
    listed = list(dict.fromkeys(switches))
    if not listed:
        return []
    pages: dict[str, list[str]] = {}
    for switch in listed:
        where = place(switch, bot_id)
        tag = f" [{switch.value}]" if card else ""
        pages.setdefault(where.where, []).append(f"{where.told}{tag}")
    named = "; ".join(f"{' and '.join(names)} in {where}" for where, names in pages.items())
    show = f", call {SETTING_TOOL} with its [name]" if card else ""
    return [
        f"- Switches off: {named}. If one blocks a request, name it and its page in one "
        f"line{show} and offer the closest thing; never turn one on or say it was done."
    ]


def card_spec(switch: Switch, bot_id: int | None, conversation_id: object = None) -> dict[str, str]:
    """The settings card's spec: the switch, its words and the page its button opens."""
    where = place(switch, bot_id, conversation_id)
    return {
        "switch": switch.value,
        "ability": where.ability,
        "name": where.name,
        "where": where.where,
        "path": where.path,
    }


def chat_app_line(spec: Any) -> str | None:
    """The settings card as one line a chat app sends, with the page's whole address."""
    if not isinstance(spec, dict):
        return None
    try:
        switch = Switch(str(spec.get("switch")))
    except ValueError:
        return None
    path = spec.get("path")
    if not isinstance(path, str) or not path.startswith("/agent"):
        return None
    from utils.config import build_external_url

    where = place(switch, None)
    page = f"{where.where} on the Agent page" if path.startswith(CHAT_PAGE) else where.where
    return f'{where.ability} is off. Turn on "{where.name}" in {page}: {build_external_url(path)}'
