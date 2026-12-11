"""A card with a button to the page of a switch that keeps an ability off."""

from __future__ import annotations

from services.agent import switches
from services.agent.prompts import wrap_tool_result
from services.agent.tools import ToolContext
from services.agent.tools.base import OpenAlgoToolkit
from services.agent.viz_sink import emit, no_sink_message, sink_of

_NO_SINK = no_sink_message("settings card")


class SettingsCardToolkit(OpenAlgoToolkit):
    """Offered only to a run that has a switch off: the card that names it."""

    def __init__(self, context: ToolContext) -> None:
        self._off = switches.off_for(context)
        self._bot_id = context.bot_id
        self._sink = sink_of(context)
        super().__init__(
            context,
            name=switches.SETTING_TOOLKIT,
            tools=[self.show_setting] if self._off else [],
        )

    def show_setting(self, switch: str) -> str:
        """Show the trader a card naming a switch that keeps what they asked for off,
        with a button to the page it is on. It changes no setting: only the trader
        turns a switch on, on that page.

        Args:
            switch: The switch's name for this tool, as THIS SESSION gives it,
                such as ``trading``.

        Returns:
            What the card says, or which switches can be shown.
        """
        named = next((off for off in self._off if off.value == str(switch).strip()), None)
        if named is None:
            names = ", ".join(off.value for off in self._off)
            return wrap_tool_result(
                switches.SETTING_TOOL, f"No card shown. The switches off here are: {names}."
            )
        spec = switches.card_spec(named, self._bot_id)
        if not emit(
            self._sink,
            tool=switches.SETTING_TOOL,
            kind=switches.SETTING_CARD,
            spec=spec,
            title=spec["ability"],
        ):
            return _NO_SINK
        return wrap_tool_result(
            switches.SETTING_TOOL,
            f'The card is shown: {spec["ability"]} is off until the trader turns on "{spec["name"]}" '
            f"in {spec['where']}. Nothing was changed.",
        )
