"""A view's read of a connector tool: ``mcp:<connector>/<tool>``.

Security invariants
-------------------

* **Allow and read only.** The tool must be one the chat's bot reaches, that
  the trader set to Allow (:meth:`Connector.permission`, which already turns a
  tool named for an action or not reviewed as a read into Ask first), and that
  reads: a reviewed ``read`` tool of a module connector, or a custom
  connector's tool whose server marks it ``readOnlyHint``. Nothing a view does
  ever needs an approval card, so a tool that would ask is refused, never asked.
* **The same name rules as the agent.** ``spec.offers`` runs the plain-name,
  trading-action, allowlist, denylist and block checks ``call_mcp_tool`` runs,
  and the tool must be in the server's current listing and one the model may
  call: a tool only the connector's own view calls (MCP Apps visibility) is
  never read.
* **Shown, never run.** The answer is data for the view; no media it names is
  fetched or kept.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from services.agent.mcp import apps as mcp_apps
from services.agent.mcp import client as mcp_client
from services.agent.mcp import permissions as perms
from services.agent.mcp import tool_names
from services.agent.mcp.registry import SOURCE_CUSTOM, Connector, connectors_for_surface
from services.agent.views import ViewRefused
from utils.logging import get_logger

if TYPE_CHECKING:  # pragma: no cover - typing only
    from services.agent.tools import ToolContext

logger = get_logger(__name__)

__all__ = ["CACHE_TTL_S", "checked_arguments", "permitted", "read", "reads_only"]

CACHE_TTL_S = 60.0


def checked_arguments(args: Any) -> dict[str, Any]:
    """The arguments to send, through the agent's own ``parse_arguments``.

    Raises:
        ViewRefused: They cannot be sent.
    """
    from services.agent.tools.mcp import ArgumentsRefused, parse_arguments

    if isinstance(args, str):
        raise ViewRefused(422, "A connector view's arguments must be a set of named values.")
    try:
        return parse_arguments(args)
    except ArgumentsRefused as exc:
        raise ViewRefused(422, f"The connector arguments are refused: {exc.reason}") from None


def reads_only(connector: Connector, listed: Mapping[str, Any]) -> bool:
    """Whether a listed tool only reads: reviewed so, or for a custom connector, marked so."""
    name = str(listed.get("name") or "")
    if connector.source != SOURCE_CUSTOM:
        return connector.access_of(name) == "read"
    annotations = listed.get("annotations")
    return isinstance(annotations, Mapping) and annotations.get("readOnlyHint") is True


def _connector(context: ToolContext, key: str) -> Connector:
    from services.agent import builder

    if not context.mcp_enabled or not builder.effective_tool_switches(context).mcp:
        raise ViewRefused(403, "Connectors are off for this chat.", "off")
    for connector in connectors_for_surface(context.surface, context.connectors):
        if connector.key == key:
            return connector
    raise ViewRefused(404, f"{key} is not a connector this chat reaches.", "off")


def permitted(context: ToolContext, key: str, tool: str) -> Connector:
    """The connector, when the chat reaches it and its tool is offered and set to Allow.

    Checked on every read, a kept answer included, so a tool switched to Ask
    first or Blocked stops reaching a view at once.

    Raises:
        ViewRefused: The tool is not one a view may read.
    """
    connector = _connector(context, key)
    if not tool_names.is_plain_tool_name(tool) or not connector.spec.offers(tool):
        raise ViewRefused(404, f"{connector.title} offers no tool named {tool}.", "off")
    if connector.permission(tool) != perms.ALLOW:
        raise ViewRefused(
            403,
            f"{tool} on {connector.title} is set to Ask first or Blocked, and a view reads only "
            "tools set to Allow.",
        )
    return connector


def read(context: ToolContext, key: str, tool: str, args: dict[str, Any]) -> tuple[Any, str]:
    """Read one connector tool for a view.

    Returns:
        ``(data, label)``: the tool's structured answer, else its text parsed
        as JSON, else the text; and the Sources line's words for it.

    Raises:
        ViewRefused: The tool is not one a view may read, or the call failed.
    """
    connector = permitted(context, key, tool)
    label = f"{connector.title} (connector) {tool}"
    client = mcp_client.client_for(connector)
    try:
        listed = {str(item.get("name")): item for item in client.list_tools()}
    except mcp_client.McpError as exc:
        raise ViewRefused(502, str(exc), "failed") from None
    item = listed.get(tool)
    if item is None:
        raise ViewRefused(404, f"{connector.title} offers no tool named {tool}.", "off")
    if not mcp_apps.model_visible(item):
        raise ViewRefused(403, mcp_apps.APP_ONLY_REFUSAL.format(tool=tool, server=connector.title))
    if not reads_only(connector, item):
        raise ViewRefused(
            403, f"{tool} on {connector.title} is not marked read-only, so a view cannot read it."
        )

    try:
        result = client.call_tool(tool, args)
    except mcp_client.McpSignInNeeded:
        raise ViewRefused(
            409, f"{connector.title} needs you to sign in on its page in Agent settings.", "failed"
        ) from None
    except mcp_client.McpError as exc:
        raise ViewRefused(502, str(exc), "failed") from None
    if result.structured is not None:
        return result.structured, label
    return _parsed(result.text), label


def _parsed(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return {"text": text}
