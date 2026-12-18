"""A connector tool's own view (MCP Apps) in the chat, and what the model is told about it.

After a connector call whose tool names a view, the view's page is read from
the same server, kept for the chat (:mod:`services.agent.mcp_app_store`) and
sent as a :class:`~services.agent.frames.McpApp` frame on the run's sink, which
the chat draws in place of the call's step. The model still reads the tool's
text answer, with a note saying whether the trader sees the view.

Where a view is not shown, the note says so, so the model never tells the
trader a card or diagram appeared:

* a turn whose answer goes to a chat app, or is also sent as text: its run
  carries no :data:`KEY`;
* a run with no chat or no sink;
* a connector whose views the trader switched off;
* a turn that already shows :data:`~services.agent.viz_sink.MAX_TURN_APPS` views;
* a page the server did not send, one too large, or one that could not be kept.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from services.agent import mcp_app_store, viz_sink
from services.agent.frames import McpApp
from services.agent.mcp import apps
from services.agent.mcp.client import McpClient, McpError, ToolResult
from services.agent.mcp.registry import Connector
from services.agent.mcp.server_info import tool_title
from services.agent.tools import context_value
from services.agent.tools.mcp_media import Chat
from utils.logging import get_logger

logger = get_logger(__name__)

__all__ = ["KEY", "FinishedCall", "show"]

#: Where a run whose chat shows views says so, in ``ToolContext.extras``.
KEY = "mcp_views"

_NOT_SEEN = (
    "The trader does not see it: answer in words, and never say a card, view or diagram appeared."
)
SHOWN = (
    "The trader sees {title}'s own view of this answer in the chat, in place of this step. "
    "Refer to it in words; do not repeat what it draws."
)
NOT_HERE = "This chat cannot show {title}'s view: the answer goes out as text. " + _NOT_SEEN
SWITCHED_OFF = (
    "Views from {title} are switched off in Settings, so its view is not shown. " + _NOT_SEEN
)
NO_PAGE = "{title} did not send this view's page, so it is not shown. " + _NOT_SEEN
TOO_LARGE = "This view of {title} is too large to show in the chat. " + _NOT_SEEN
TOO_MANY = (
    "This answer already shows {count} views, so this view of {title} is not shown. " + _NOT_SEEN
)
NOT_KEPT = (
    "OpenAlgo could not keep this view of {title} for the chat, so it is not shown. " + _NOT_SEEN
)


def _shows_views(context: Any) -> bool:
    return context_value(context, KEY) is True


@dataclass(frozen=True)
class FinishedCall:
    """One connector call that finished, as :func:`show` reads it.

    Attributes:
        label: The toolkit tool the model called.
        connector: The connector the call ran on.
        client: That connector's client, which reads the page from the same server.
        listed: The tool as the server listed it.
        arguments: The arguments the tool ran with.
        result: Its answer.
    """

    label: str
    connector: Connector
    client: McpClient
    listed: Mapping[str, Any]
    arguments: Mapping[str, Any]
    result: ToolResult


def show(context: Any, chat: Chat | None, call: FinishedCall) -> str:
    """Show the view of one finished call when its tool has one, and say what the trader sees.

    Args:
        context: The run's tool context.
        chat: The run's chat and sink, None when it has either not.
        call: The call.

    Returns:
        The note for the model, or "" when the tool has no view.
    """
    listed, connector = call.listed, call.connector
    uri = apps.resource_uri(listed)
    if uri is None:
        return ""
    title = connector.title
    if not _shows_views(context) or chat is None:
        return NOT_HERE.format(title=title)
    if not connector.shows_views:
        return SWITCHED_OFF.format(title=title)
    if not viz_sink.app_room(chat.sink):
        return TOO_MANY.format(count=viz_sink.MAX_TURN_APPS, title=title)
    data = apps.view_data(call.arguments, call.result.call_result())
    if data is None:
        return TOO_LARGE.format(title=title)
    try:
        page = apps.read_view(call.client, uri)
    except apps.ViewUnreadable as exc:
        logger.info("MCP %s view %s not shown: %s", connector.key, uri[:200], exc.reason)
        return (TOO_LARGE if exc.reason == apps.TOO_LARGE else NO_PAGE).format(title=title)
    except McpError as exc:
        logger.info("MCP %s view %s not read: %s", connector.key, uri[:200], exc.code)
        return NO_PAGE.format(title=title)
    origin = mcp_app_store.origin_of(connector.spec.url)
    digest = mcp_app_store.keep(chat.conversation_id, connector.key, page, origin)
    kept_call = mcp_app_store.keep_call(chat.conversation_id, data)
    if digest is None or kept_call is None:
        return NOT_KEPT.format(title=title)
    name = str(listed.get("name") or "")
    frame = McpApp(
        server=connector.key,
        server_title=title,
        tool=name,
        tool_title=tool_title(listed) or name,
        page=digest,
        call=kept_call,
    )
    if not viz_sink.emit_frame(chat.sink, tool=call.label, frame=frame):
        if not viz_sink.app_room(chat.sink):
            return TOO_MANY.format(count=viz_sink.MAX_TURN_APPS, title=title)
        return NOT_HERE.format(title=title)
    return SHOWN.format(title=title)
