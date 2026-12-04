"""What the Connectors section of /agent/config does, behind its routes.

The routes in ``blueprints/agent.py`` parse the request and call these; every
rule lives here or in :mod:`services.agent.mcp.store`. Each answer is the wire
shape ``frontend/src/api/agentMcp.ts`` declares.

Security invariants
-------------------

* No answer carries a header value: a header is described by its name, whether
  a value is saved and its display-safe fingerprint.
* A connection test sends the saved headers and removes their values from
  every tool name, description and message it returns (the client does this
  before anything is parsed).
* A module connector is switched on only after a test passes now; a custom one
  only while its last test passed against the address and headers saved now.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from services.agent.mcp import client as mcp_client
from services.agent.mcp import modules as mcp_modules
from services.agent.mcp import registry, store
from services.agent.mcp.registry import (
    SOURCE_BUILTIN,
    SOURCE_CUSTOM,
    SOURCE_MODULE,
    Connector,
)
from services.agent.mcp.store import StoreError
from utils.logging import get_logger

logger = get_logger(__name__)

__all__ = [
    "MAX_TEST_DESCRIPTION_CHARS",
    "StoreError",
    "connector_payload",
    "create",
    "delete",
    "listing",
    "patch",
    "test",
    "update",
]

MAX_TEST_DESCRIPTION_CHARS = 1000


def _require(key: str) -> Connector:
    connector = registry.connector_by_key(key)
    if connector is None or connector.key != str(key):
        raise StoreError("That connector is not there any more.", 404)
    return connector


def _module_server(connector: Connector) -> mcp_modules.ModuleServer | None:
    module = connector.module
    return module.server(connector.key) if module is not None else None


def _auth(connector: Connector) -> dict[str, Any]:
    server = _module_server(connector)
    if server is None or server.auth.kind != mcp_modules.AUTH_HEADER:
        return {"type": "none"}
    return {
        "type": "header",
        "header_name": server.auth.header_name,
        "label": server.auth.label,
        "help": server.auth.help,
    }


def _status(connector: Connector) -> tuple[str, str | None]:
    """The most recent evidence: the client's last operation, else the row's last test."""
    client = mcp_client.peek_client(connector.key)
    if client is not None and client.spec == connector.spec:
        state, message = client.status()
        if state != "available" or client.answered_last() is True:
            return state, message
    row = connector.row
    if row is not None and row.last_test_ok is False and row.tested_rev == row.config_rev:
        return "unavailable", row.last_test_message
    return "available", None


def _read_only_hint(tool: Mapping[str, Any]) -> bool | None:
    annotations = tool.get("annotations")
    hint = annotations.get("readOnlyHint") if isinstance(annotations, Mapping) else None
    if hint is None:
        hint = tool.get("read_only_hint")
    return hint if isinstance(hint, bool) else None


def _tools(connector: Connector) -> list[dict[str, Any]]:
    row = connector.row
    tested = {
        str(tool.get("name")): tool for tool in (row.last_test_tools if row is not None else ())
    }
    if connector.source == SOURCE_CUSTOM:
        return [
            {
                "name": name,
                "access": None,
                "description": str(tool.get("description") or ""),
                "read_only_hint": _read_only_hint(tool),
            }
            for name, tool in tested.items()
            if connector.spec.offers(name)
        ]
    server = _module_server(connector)
    if server is None:
        return []
    return [
        {
            "name": tool.name,
            "access": tool.access,
            "description": str(tested.get(tool.name, {}).get("description") or ""),
            "read_only_hint": None,
        }
        for tool in server.tools
    ]


def connector_payload(connector: Connector) -> dict[str, Any]:
    """One connector in the wire shape of ``McpConnector``. Never a header value."""
    module = connector.module
    row = connector.row
    spec = connector.spec
    status, status_message = _status(connector)
    return {
        "key": connector.key,
        "source": connector.source,
        "title": spec.title,
        "description": spec.description,
        "use_for": spec.use_for,
        "url": spec.url,
        "enabled": connector.enabled,
        "status": status,
        "status_message": status_message,
        "vendor": module.vendor if module is not None else None,
        "module_slug": module.slug if module is not None else None,
        "has_logo": bool(module is not None and module.logo is not None),
        "logo_notice": (module.logo_notice or None) if module is not None else None,
        "data_disclaimer": (module.data_disclaimer or None) if module is not None else None,
        "terms_url": (module.terms_url or None) if module is not None else None,
        "privacy_url": (module.privacy_url or None) if module is not None else None,
        "auth": _auth(connector),
        "headers": store.header_states(connector.key, spec.header_names),
        "tools": _tools(connector),
        "trusted_tools": sorted(connector.read_tools) if connector.source == SOURCE_CUSTOM else [],
        "last_test_ok": row.last_test_ok if row is not None else None,
        "last_tested_at": store.iso(row.last_tested_at) if row is not None else None,
        "last_test_message": row.last_test_message if row is not None else None,
        "test_current": bool(row is not None and row.test_current),
    }


def listing() -> dict[str, Any]:
    """Every connector, builtin first, then module, then custom."""
    return {
        "servers": [connector_payload(connector) for connector in registry.connectors()],
        "max_custom": store.MAX_CUSTOM,
    }


def _fresh(key: str) -> dict[str, Any]:
    registry.invalidate()
    return connector_payload(_require(key))


# ---------------------------------------------------------------------------
# The connection test
# ---------------------------------------------------------------------------


def _missing_key(connector: Connector) -> str | None:
    """The sentence for a module connector whose key is not saved, else None."""
    server = _module_server(connector)
    if server is None or server.auth.kind != mcp_modules.AUTH_HEADER:
        return None
    saved = store.header_states(connector.key, (server.auth.header_name,))
    if saved and saved[0]["set"]:
        return None
    return f"Enter your {server.auth.label} for {connector.title} first."


def _check_now(connector: Connector) -> mcp_client.ServerCheck:
    """Run the connection test; a connector deleted meanwhile, or a test that raised, fails."""
    client = mcp_client.get_client(connector.key)
    if client is not None:
        try:
            return client.check()
        except Exception:
            logger.exception("MCP connection test for %s raised", connector.key)
    return mcp_client.ServerCheck(
        key=connector.key,
        title=connector.title,
        ok=False,
        latency_ms=0,
        message=f"The test for {connector.title} could not be run. Try again in a moment.",
    )


def _test(connector: Connector) -> dict[str, Any]:
    """Test one connector now, record the outcome on its row, and describe it."""
    rev = connector.row.config_rev if connector.row is not None else 0
    missing = _missing_key(connector)
    if missing is not None:
        check = mcp_client.ServerCheck(
            key=connector.key, title=connector.title, ok=False, latency_ms=0, message=missing
        )
    else:
        check = _check_now(connector)
    tools = [
        {
            "name": str(tool.get("name")),
            "access": connector.access_of(str(tool.get("name"))),
            "description": str(tool.get("description") or "").strip()[:MAX_TEST_DESCRIPTION_CHARS],
            "read_only_hint": _read_only_hint(tool),
        }
        for tool in check.tools
    ]
    message = (
        f"Connected to {connector.title}. It offers {len(tools)} tools."
        if check.ok
        else check.message
    )
    if connector.row is not None:
        store.record_test(connector.key, rev=rev, ok=check.ok, message=message, tools=tools)
    level = logger.info if check.ok else logger.warning
    level(
        "MCP connection test %s: ok=%s latency_ms=%d tools=%d",
        connector.key,
        check.ok,
        check.latency_ms,
        len(tools),
    )
    return {
        "key": connector.key,
        "title": connector.title,
        "ok": check.ok,
        "latency_ms": check.latency_ms,
        "tool_count": len(tools),
        "message": message,
        "tools": tools,
    }


def test(key: str | None = None) -> list[dict[str, Any]]:
    """Test one connector, or every enabled one, one after another.

    Each test starts a fresh session and lists the tools, ignoring the breaker
    and the caches, because the trader asked whether the server answers now.

    Raises:
        StoreError: ``key`` names no connector (404).
    """
    if key is not None:
        return [_test(_require(key))]
    return [_test(connector) for connector in registry.connectors() if connector.enabled]


# ---------------------------------------------------------------------------
# Changes
# ---------------------------------------------------------------------------


def create(body: Mapping[str, Any]) -> dict[str, Any]:
    """Add a custom connector, saved off. Returns its payload."""
    row = store.create_custom(
        key=body.get("key"),
        title=body.get("title"),
        url=body.get("url"),
        description=body.get("description"),
        use_for=body.get("use_for"),
        headers=body.get("headers"),
    )
    return _fresh(row.key)


def update(key: str, body: Mapping[str, Any]) -> dict[str, Any]:
    """Edit a custom connector: saved off, its test cleared. Returns its payload."""
    row = store.update_custom(
        key,
        title=body.get("title"),
        url=body.get("url"),
        description=body.get("description"),
        use_for=body.get("use_for"),
        headers=body.get("headers"),
    )
    return _fresh(row.key)


def delete(key: str) -> None:
    """Delete a custom connector and its secrets."""
    store.delete_custom(key)


def _switch_on_module(connector: Connector) -> None:
    missing = _missing_key(connector)
    if missing is not None:
        raise StoreError(missing, 409)
    result = _test(connector)
    if not result["ok"]:
        raise StoreError(result["message"], 409)
    registry.invalidate()


def patch(key: str, body: Mapping[str, Any]) -> dict[str, Any]:
    """Apply ``{header_value?, trusted_tools?, enabled?}``, in that order.

    Raises:
        StoreError: A field is refused, or does not apply to this connector.
    """
    connector = _require(key)
    fields = [name for name in ("header_value", "trusted_tools", "enabled") if name in body]
    if not fields:
        raise StoreError("Nothing to change: send enabled, trusted_tools or header_value.")
    if connector.source == SOURCE_BUILTIN and fields != ["enabled"]:
        raise StoreError(
            f"{connector.title} is part of OpenAlgo. You can switch it off or on, nothing else.",
            409,
        )

    if "header_value" in body:
        value = body["header_value"]
        if value is not None and not isinstance(value, str):
            raise StoreError("The key must be text, or null to remove it.")
        store.set_module_header(connector.key, value)
        if value is not None:
            result = _test(_require(connector.key))
            if not result["ok"] and connector.enabled:
                store.set_enabled(connector.key, False)

    if "trusted_tools" in body:
        store.set_trusted_tools(connector.key, body["trusted_tools"])

    if "enabled" in body:
        enabled = body["enabled"]
        if not isinstance(enabled, bool):
            raise StoreError("enabled must be true or false.")
        current = _require(connector.key)
        if enabled and current.source == SOURCE_MODULE:
            _switch_on_module(current)
        store.set_enabled(connector.key, enabled)

    return _fresh(connector.key)
