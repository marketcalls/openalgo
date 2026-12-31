"""What the card of a call that waits for the trader shows, on an API turn and an engine's alike.

SECURITY: an engine is offered a tool that asks for confirmation only when it
is named in :data:`VIEWS` (``bridge_tools.gated_kinds``), so its card shows
what approving runs exactly as the API turn's card does. A save's card shows
everything the save writes, whole and unredacted; what it cannot show is named
in its ``hidden`` sentences and listed as missing, which keeps Approve off. The
audit log redacts; a card never does.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from pydantic import TypeAdapter, ValidationError

from services import openscript_store
from services.agent import reordering
from services.agent.safety.audit import redact
from services.agent.tools import flow_gen, openscript_gen, strategy_gen
from services.agent.tools import routines as routine_tools

View = Callable[[Any, object], tuple[dict[str, Any], list[str]]]

_BOOL: TypeAdapter[bool] = TypeAdapter(bool)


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


class _Card:
    """A save's card as it is drawn: the fields shown, the sentences naming what is
    not, and the fields those keep from being approved."""

    def __init__(self) -> None:
        self.hidden: list[str] = []
        self.missing: list[str] = []

    def hide(self, field: str, sentence: str) -> None:
        self.hidden.append(sentence)
        if field not in self.missing:
            self.missing.append(field)

    def document(self, field: str, value: Any, *, size: int, limit: int, unit: str) -> str:
        """``value`` whole, as the save writes it, or what the card says instead."""
        if not isinstance(value, str):
            self.hide(field, f"The {field} is not text, so the save refuses it.")
            return ""
        if size > limit:
            self.too_long(field, size, limit, unit)
            return ""
        return self.legible(field, value)

    def too_long(self, field: str, size: int, limit: int, unit: str) -> None:
        self.hide(
            field,
            f"The {field} is {size:,} {unit}, over the {limit:,} a save takes, so it is "
            "not shown and the save refuses it.",
        )

    def legible(self, field: str, text: str) -> str:
        """``text`` with any character that reorders how it reads written out."""
        where = reordering.first_reordering(text)
        if where is None:
            return text
        self.hide(
            field,
            f"The {field} holds an invisible character that reorders how text reads ({where}), "
            "shown here as its code point. The save refuses it.",
        )
        return reordering.visible(text)

    def done(self, shown: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
        return {**shown, "hidden": self.hidden}, self.missing


def _mapping(tool_args: Any) -> Mapping[str, Any]:
    return tool_args if isinstance(tool_args, Mapping) else {}


def _plain(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def strategy_card(tool_args: Any, chat: object = None) -> tuple[dict[str, Any], list[str]]:
    """The card of a ``save_python_strategy`` call: the source it writes, whole.

    Returns:
        ``({"filename", "description", "source", "hidden"}, missing)``.
    """
    del chat
    raw = _mapping(tool_args)
    card = _Card()
    source = raw.get("source")
    shown = card.document(
        "source",
        source,
        size=len(source) if isinstance(source, str) else 0,
        limit=strategy_gen.MAX_SOURCE_CHARS,
        unit="characters",
    )
    return card.done(
        {
            "filename": _plain(raw.get("filename")),
            "description": _plain(raw.get("description")),
            "source": shown,
        }
    )


def openscript_card(tool_args: Any, chat: object = None) -> tuple[dict[str, Any], list[str]]:
    """The card of a ``save_openscript`` call: the file and the source it writes, whole,
    and whether it replaces a script, read as the tool's own arguments are.

    Returns:
        ``({"filename", "replace", "source", "hidden"}, missing)``.
    """
    del chat
    raw = _mapping(tool_args)
    card = _Card()
    filename = raw.get("filename")
    sent = raw.get("source")
    written = openscript_gen.written_source(sent) if isinstance(sent, str) else sent
    source = card.document(
        "source",
        written,
        size=len(written.encode("utf-8")) if isinstance(written, str) else 0,
        limit=openscript_store.MAX_SOURCE_BYTES,
        unit="bytes",
    )
    try:
        replace = _BOOL.validate_python(raw.get("replace", False))
    except ValidationError:
        replace = False
        card.hide("replace", "Replace is neither true nor false, so the save refuses it.")
    return card.done(
        {
            "filename": openscript_gen.script_name(filename) if isinstance(filename, str) else "",
            "replace": replace,
            "source": source,
        }
    )


def flow_card(tool_args: Any, chat: object = None) -> tuple[dict[str, Any], list[str]]:
    """The card of a ``save_flow`` call: the name it stores and the workflow it writes,
    whole, as indented JSON once parsed and upgraded the way the save does.

    Returns:
        ``({"name", "workflow", "hidden"}, missing)``.
    """
    del chat
    from agno.exceptions import RetryAgentRun

    raw = _mapping(tool_args)
    card = _Card()
    name = card.legible("name", _plain(raw.get("name")))
    sent = raw.get("workflow_json")
    try:
        payload, _migrations = flow_gen.parsed_workflow(sent)
    except RetryAgentRun:
        size = flow_gen.sent_chars(sent)
        workflow = ""
        if size > flow_gen.MAX_JSON_CHARS:
            card.too_long("workflow", size, flow_gen.MAX_JSON_CHARS, "characters")
        else:
            card.hide(
                "workflow",
                "The workflow is not a JSON object the save can read, so it is shown as "
                "sent and the save refuses it.",
            )
            workflow = card.legible("workflow", sent if isinstance(sent, str) else "")
        return card.done({"name": _stored_name(name), "workflow": workflow})
    workflow = card.legible("workflow", flow_gen.written_text(payload))
    where = flow_gen.literal_secret(payload)
    if where is not None:
        card.hide(
            "workflow",
            f"The workflow writes out a password, key or token at {where}. The save refuses "
            "it: a flow holds a placeholder the trader fills in on /flow instead.",
        )
    return card.done({"name": _stored_name(name), "workflow": workflow})


def _stored_name(name: str) -> str:
    return f"{name}{flow_gen.IMPORT_SUFFIX}" if name else ""


#: The tools that wait for the trader's confirmation, with the view their card
#: is drawn from.
VIEWS: Mapping[str, View] = {
    **routine_tools.APPROVAL_VIEWS,
    strategy_gen.SAVE_TOOL: strategy_card,
    openscript_gen.SAVE_TOOL: openscript_card,
    flow_gen.SAVE_TOOL: flow_card,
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
