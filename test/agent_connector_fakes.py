"""Connectors for tests that need one offered, built from the registry's own types.

A stand-in written field by field lacks every field the registry gains later,
and the code that reads it then fails in a test that never asked about it.
"""

from __future__ import annotations

from typing import Any

from services.agent.mcp.registry import SOURCE_BUILTIN, SOURCE_CUSTOM, Connector, McpServerSpec


def connector(key: str, *, asks_approval: bool = False, **spec: Any) -> Connector:
    """An enabled connector named ``key``, reached at an address that is never dialled.

    Args:
        key: Its key, also its title in capitals.
        asks_approval: A custom connector, whose ``asks_approval`` always
            holds; otherwise a builtin one with nothing set to ask first.
        **spec: Fields of its :class:`McpServerSpec` to set.
    """
    values: dict[str, Any] = {
        "key": key,
        "title": key.upper(),
        "url": f"https://{key}.example.invalid/mcp",
        "description": "",
        "use_for": f"{key} data",
        **spec,
    }
    source = SOURCE_CUSTOM if asks_approval else SOURCE_BUILTIN
    return Connector(spec=McpServerSpec(**values), source=source)
