"""What the card of a call that waits for the trader shows, on an API turn and an engine's alike.

SECURITY: an engine is offered a tool that asks for confirmation only when it
is named in :data:`VIEWS` (``bridge_tools.gated_kinds``), so its card shows
what approving runs exactly as the API turn's card does.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from services.agent.safety.audit import redact
from services.agent.tools import flow_gen, openscript_gen, strategy_gen
from services.agent.tools import routines as routine_tools

View = Callable[[Any, object], tuple[dict[str, Any], list[str]]]


def redacted(tool_args: Any, chat: object = None) -> tuple[dict[str, Any], list[str]]:
    """A call's arguments redacted and bounded, as a card shows a call with no view of its own.

    Args:
        tool_args: The paused call's arguments as the model wrote them.
        chat: Unused; a view takes the conversation the card is for.

    Returns:
        ``(the arguments as shown, [])``.
    """
    del chat
    if not isinstance(tool_args, Mapping):
        return {}, []
    safe = redact(dict(tool_args))
    return (safe if isinstance(safe, dict) else {}), []


#: The tools that wait for the trader's confirmation, with the view their card
#: is drawn from.
VIEWS: Mapping[str, View] = {
    **routine_tools.APPROVAL_VIEWS,
    strategy_gen.SAVE_TOOL: redacted,
    openscript_gen.SAVE_TOOL: redacted,
    flow_gen.SAVE_TOOL: redacted,
}


def shown(tool: str, tool_args: Any, chat: object = None) -> tuple[dict[str, Any], list[str]]:
    """The card of one paused call, and the fields it could not show whole.

    Args:
        tool: The tool's name.
        tool_args: The paused call's arguments as the model wrote them.
        chat: The conversation the card is for.

    Returns:
        ``(the arguments as shown, the fields that keep Approve off)``.
    """
    return VIEWS.get(tool, redacted)(tool_args, chat)
