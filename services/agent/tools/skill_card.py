"""A card with a button to a bot's Skills settings, for a skill that is off.

The card is the settings card every switch that keeps an ability off shows
(viz kind :data:`SETTING_CARD`, spec ``{switch, ability, name, where, path}``),
so the chat draws one component for all of them. Security invariant: nothing
here turns a skill on; only the trader does, on that page.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from services.agent.prompts import SKILL_SETTING_TOOL, wrap_tool_result
from services.agent.tools.base import OpenAlgoToolkit
from services.agent.viz_sink import emit, no_sink_message, sink_of

if TYPE_CHECKING:  # pragma: no cover - typing only
    from services.agent.tools import ToolContext

#: The viz kind of the card a run shows for a switch that is off.
SETTING_CARD = "setting_off"
TOOL = SKILL_SETTING_TOOL
SKILL_SWITCH = "skill"

_NO_SINK = no_sink_message("settings card")
_SKILLS_PATH = re.compile(r"/agent\?(?:bot=\d+&)?settings=skills")


def skills_path(bot_id: int | None) -> str:
    """The address of a bot's Skills settings; the built-in bot's for None."""
    return "/agent?settings=skills" if bot_id is None else f"/agent?bot={bot_id}&settings=skills"


def card_spec(name: str, title: str, bot_id: int | None, bot_name: str) -> dict[str, str]:
    """The settings card for skill ``name`` off on a bot."""
    return {
        "switch": SKILL_SWITCH,
        "skill": name,
        "bot": bot_name,
        "ability": f"The {title} skill",
        "name": title,
        "where": f"{bot_name}'s Skills settings",
        "path": skills_path(bot_id),
    }


def chat_app_line(spec: Any) -> str | None:
    """The card as one line a chat app sends, with the Skills page's whole address.

    None for a spec that is not a skill's card, or whose button would open any
    page but a bot's Skills settings.
    """
    if not isinstance(spec, dict) or spec.get("switch") != SKILL_SWITCH:
        return None
    ability, name, where, path = (spec.get(key) for key in ("ability", "name", "where", "path"))
    words = (ability, name, where)
    if not all(isinstance(word, str) and word.strip() for word in words):
        return None
    if not isinstance(path, str) or _SKILLS_PATH.fullmatch(path) is None:
        return None
    from utils.config import build_external_url

    return f'{ability} is off. Turn on "{name}" in {where}: {build_external_url(path)}'


class SkillCardToolkit(OpenAlgoToolkit):
    """Offered only to a run whose surface offers a skill that is off for its bot."""

    def __init__(self, context: ToolContext) -> None:
        self._off = dict(context.skills_off)
        self._bot_id = context.bot_id
        self._sink = sink_of(context)
        super().__init__(context, name="skill_card", tools=[self.show_skill_setting])

    def show_skill_setting(self, skill_name: str) -> str:
        """Show a button to your Skills settings for a skill that is off. Changes nothing.

        Args:
            skill_name: A skill off for you, such as ``openscript``.
        """
        name = str(skill_name or "").strip().lower()
        title = self._off.get(name)
        if title is None:
            listed = ", ".join(sorted(self._off)) or "none"
            return wrap_tool_result(TOOL, f"No card shown. The skills off here are: {listed}.")
        bot_name = self._bot_name()
        spec = card_spec(name, title, self._bot_id, bot_name)
        if not emit(self._sink, tool=TOOL, kind=SETTING_CARD, spec=spec, title=spec["ability"]):
            return _NO_SINK
        return wrap_tool_result(
            TOOL,
            f"The card is shown: the {title} skill is off for {bot_name} until the trader turns "
            f"it on in {spec['where']}. Nothing was changed.",
        )

    def _bot_name(self) -> str:
        from services.agent import bots

        try:
            found = bots.by_id(self._bot_id, str(self.context.user_id or ""))
        except bots.BotUnreadable:
            found = None
        return found.name if found is not None else bots.builtin_name()
