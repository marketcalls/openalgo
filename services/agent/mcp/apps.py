# Partly ported from OpenMausBot (server/mcp-app-observer.ts, server/chat-apps-mcp.ts, packages/phone-protocol/src/app.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to Python and adapted to OpenAlgo's connector client.
"""A connector tool that ships its own view: MCP Apps.

Protocol facts, from the MCP Apps extension (SEP-1865,
``io.modelcontextprotocol/ui``, stable version ``2026-01-26``):

* A tool names its view in ``_meta.ui.resourceUri``; servers written before the
  stable version use the flat ``_meta["ui/resourceUri"]``. Only a ``ui://``
  address of at most 2048 characters is a view.
* ``_meta.ui.visibility`` lists who may call the tool, ``model``, ``app`` or
  both. Absent means both. A tool without ``model`` is never offered to the
  model, and a tool without ``app`` is never called by a view.
* The view is the answer to ``resources/read`` of that address, with the mime
  type :data:`APP_MIME`, as ``text`` or a base64 ``blob``. Its ``_meta.ui``,
  on the content item or else on the ``resources/list`` entry, declares the
  hosts it may load from (``csp.resourceDomains``) and talk to
  (``csp.connectDomains``) and whether it wants a border (``prefersBorder``).
* A client that shows views says so in ``initialize``:
  ``capabilities.extensions["io.modelcontextprotocol/ui"] = {"mimeTypes": [APP_MIME]}``.

Nothing here does network work: :func:`read_view` takes the client.
"""

from __future__ import annotations

import base64
import binascii
import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

__all__ = [
    "APP_MIME",
    "APP_ONLY_REFUSAL",
    "EXTENSION",
    "EXTENSION_KEY",
    "MAX_DOMAINS",
    "MAX_HTML_BYTES",
    "MAX_URI_CHARS",
    "MAX_VIEW_DATA_BYTES",
    "UNAVAILABLE",
    "TOO_LARGE",
    "ViewPage",
    "ViewUnreadable",
    "app_visible",
    "model_visible",
    "read_view",
    "resource_uri",
    "ui_meta",
    "view_data",
    "visibility",
]

APP_MIME = "text/html;profile=mcp-app"
EXTENSION_KEY = "io.modelcontextprotocol/ui"
EXTENSION: Mapping[str, Any] = {"mimeTypes": [APP_MIME]}

MAX_URI_CHARS = 2048

#: Most bytes of a view's page.
MAX_HTML_BYTES = 1_500_000

#: Most bytes of the call's input and result a view is given, together.
MAX_VIEW_DATA_BYTES = 900 * 1024

#: Most hosts a view may declare in each of its two lists.
MAX_DOMAINS = 64

_DOMAIN_CHARS = 253

UNAVAILABLE = "unavailable"
TOO_LARGE = "too_large"

APP_ONLY_REFUSAL = (
    "{tool} on {server} belongs to that connector's own view in the chat: only the view calls "
    "it, never the bot."
)

_BOTH = ("model", "app")


class ViewUnreadable(Exception):
    """The server did not send a page this client can show.

    Attributes:
        reason: :data:`UNAVAILABLE` or :data:`TOO_LARGE`.
    """

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class ViewPage:
    """One view's page as the server sent it.

    Attributes:
        uri: Its ``ui://`` address.
        html: The page.
        connect_domains: Hosts it declared it talks to, unchecked.
        resource_domains: Hosts it declared it loads from, unchecked.
        border: Whether it wants the chat to draw a border round it.
    """

    uri: str
    html: str
    connect_domains: tuple[str, ...] = ()
    resource_domains: tuple[str, ...] = ()
    border: bool = True


def ui_meta(item: Any) -> Mapping[str, Any]:
    """``item._meta.ui``, or an empty mapping."""
    meta = item.get("_meta") if isinstance(item, Mapping) else None
    ui = meta.get("ui") if isinstance(meta, Mapping) else None
    return ui if isinstance(ui, Mapping) else {}


def resource_uri(tool: Any) -> str | None:
    """The ``ui://`` address of a listed tool's view, or None when it has none."""
    meta = tool.get("_meta") if isinstance(tool, Mapping) else None
    ui = ui_meta(tool)
    uri = ui.get("resourceUri")
    if not isinstance(uri, str) and isinstance(meta, Mapping):
        uri = meta.get("ui/resourceUri")
    if isinstance(uri, str) and uri.startswith("ui://") and len(uri) <= MAX_URI_CHARS:
        return uri
    return None


def visibility(tool: Any) -> tuple[str, ...]:
    """Who may call a listed tool: ``model``, ``app``, both or neither."""
    listed = ui_meta(tool).get("visibility")
    if not isinstance(listed, list):
        return _BOTH
    return tuple(who for who in _BOTH if who in listed)


def model_visible(tool: Any) -> bool:
    """Whether the model may be offered and call a listed tool."""
    return "model" in visibility(tool)


def app_visible(tool: Any) -> bool:
    """Whether a view may call a listed tool."""
    return "app" in visibility(tool)


def _domains(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(
        item.strip()[:_DOMAIN_CHARS] for item in value[: MAX_DOMAINS * 2] if isinstance(item, str)
    )


def _page_of(item: Mapping[str, Any]) -> str:
    text = item.get("text")
    if isinstance(text, str):
        html = text
    else:
        blob = item.get("blob")
        if not isinstance(blob, str) or len(blob) > (MAX_HTML_BYTES + 2) // 3 * 4 + 4:
            raise ViewUnreadable(TOO_LARGE if isinstance(blob, str) else UNAVAILABLE)
        try:
            html = base64.b64decode(blob, validate=True).decode("utf-8")
        except (binascii.Error, ValueError):
            raise ViewUnreadable(UNAVAILABLE) from None
    if len(html.encode("utf-8")) > MAX_HTML_BYTES:
        raise ViewUnreadable(TOO_LARGE)
    return html


def _listed_meta(client: Any, uri: str) -> Mapping[str, Any]:
    """The ``_meta.ui`` of ``uri``'s ``resources/list`` entry, or empty."""
    from services.agent.mcp.client import McpError

    try:
        listed = client.list_resources()
    except McpError:
        return {}
    resources = listed.get("resources") if isinstance(listed, Mapping) else None
    if not isinstance(resources, list):
        return {}
    entry = next(
        (item for item in resources if isinstance(item, Mapping) and item.get("uri") == uri), None
    )
    return ui_meta(entry)


def read_view(client: Any, uri: str) -> ViewPage:
    """Read one view's page from the server that listed the tool.

    Args:
        client: That server's :class:`~services.agent.mcp.client.McpClient`.
        uri: The tool's ``ui://`` address, from :func:`resource_uri`.

    Raises:
        ViewUnreadable: The server sent no page of :data:`APP_MIME`, or one
            over :data:`MAX_HTML_BYTES`.
        McpError: The read failed; the caller decides what the model is told.
    """
    result = client.read_resource(uri)
    contents = result.get("contents") if isinstance(result, Mapping) else None
    items = (
        [item for item in contents if isinstance(item, Mapping)]
        if isinstance(contents, list)
        else []
    )
    item = next((content for content in items if content.get("uri") == uri), None)
    if item is None and items:
        item = items[0]
    if item is None or item.get("mimeType") != APP_MIME:
        raise ViewUnreadable(UNAVAILABLE)
    html = _page_of(item)
    ui = ui_meta(item) or _listed_meta(client, uri)
    csp = ui.get("csp")
    csp = csp if isinstance(csp, Mapping) else {}
    return ViewPage(
        uri=uri,
        html=html,
        connect_domains=_domains(csp.get("connectDomains")),
        resource_domains=_domains(csp.get("resourceDomains")),
        border=ui.get("prefersBorder") is not False,
    )


def _size(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False, default=str).encode("utf-8"))


def view_data(arguments: Mapping[str, Any], result: Mapping[str, Any]) -> dict[str, Any] | None:
    """The call's input and result as a view is given them, or None when they cannot fit.

    ``result`` is the server's ``CallToolResult``. Past
    :data:`MAX_VIEW_DATA_BYTES` its ``structuredContent`` goes first, then
    every content block that is not text.
    """
    kept: dict[str, Any] = {}
    content = result.get("content")
    kept["content"] = list(content) if isinstance(content, list) else []
    if "structuredContent" in result:
        kept["structuredContent"] = result["structuredContent"]
    meta = result.get("_meta")
    if isinstance(meta, Mapping):
        kept["_meta"] = dict(meta)
    data = {"input": dict(arguments), "result": kept}
    if _size(data) <= MAX_VIEW_DATA_BYTES:
        return data
    kept.pop("structuredContent", None)
    if _size(data) <= MAX_VIEW_DATA_BYTES:
        return data
    kept["content"] = [
        block
        for block in kept["content"]
        if isinstance(block, Mapping) and block.get("type") == "text"
    ]
    return data if _size(data) <= MAX_VIEW_DATA_BYTES else None
