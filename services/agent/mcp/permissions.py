"""What a connector's tools may do without the trader: allow, ask first, or blocked.

Each connector has a default and the tools the trader set one by one. A tool
without its own setting takes the default, so a tool the server adds later
follows it. The default is :data:`ALLOW` until the trader changes it.

* :data:`ALLOW`: the model calls the tool with ``call_mcp_tool``.
* :data:`ASK`: the call runs only through ``request_mcp_action``, after the
  trader approves the exact request.
* :data:`BLOCK`: the tool is never listed to the model and a call naming it
  is refused before anything is sent.

Security invariant: a tool that places, modifies, cancels or exits an order,
or moves money, never runs without asking, whatever the trader set
(:meth:`services.agent.mcp.registry.Connector.locked_reason`).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

__all__ = [
    "ALLOW",
    "ASK",
    "BLOCK",
    "DEFAULT",
    "STATES",
    "chosen",
    "from_trusted",
    "own_settings",
]

ALLOW = "allow"
ASK = "ask"
BLOCK = "block"
STATES: tuple[str, ...] = (ALLOW, ASK, BLOCK)

#: A connector's default before the trader sets one.
DEFAULT = ALLOW


def own_settings(value: Any) -> dict[str, str]:
    """The valid ``{tool: state}`` pairs of a stored map; anything else is dropped."""
    if not isinstance(value, Mapping):
        return {}
    return {
        str(name): str(state)
        for name, state in value.items()
        if isinstance(name, str) and name and state in STATES
    }


def from_trusted(trusted: Iterable[str], tested: Iterable[str]) -> dict[str, str]:
    """The settings of a connector saved when a tool was either trusted or asked first.

    A trader who ticked a tool chose it: the ticked tools are allowed and the
    other tools the last test listed ask first. With nothing ticked there was
    no choice to keep, so every tool takes the default.
    """
    ticked = {str(name) for name in trusted if name}
    if not ticked:
        return {}
    settings = {str(name): ASK for name in tested if name}
    settings.update(dict.fromkeys(ticked, ALLOW))
    return settings


def chosen(settings: Mapping[str, str], default: str, tool: str) -> str:
    """The tool's own setting, else the connector's default."""
    return settings.get(tool, default)
