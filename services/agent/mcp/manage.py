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
* A connection test looks for an OAuth sign-in only after the connector's own
  server refused it with a 401 (or a 403 offering Bearer), and only for a
  custom connector whose trader saved no header that signs in, such as
  ``Authorization`` or ``X-Api-Key``. A server that answers is asked nothing
  more.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

from services.agent.mcp import adding, oauth, oauth_discovery, registry, store
from services.agent.mcp import apps as mcp_apps
from services.agent.mcp import client as mcp_client
from services.agent.mcp import modules as mcp_modules
from services.agent.mcp import permissions as perms
from services.agent.mcp import tool_names as tool_rules
from services.agent.mcp.oauth_store import StoreUnavailable
from services.agent.mcp.registry import (
    SOURCE_BUILTIN,
    SOURCE_CUSTOM,
    SOURCE_MODULE,
    Connector,
)
from services.agent.mcp.server_info import icon_of, tool_title, website_host
from services.agent.mcp.store import StoreError
from utils.logging import get_logger

logger = get_logger(__name__)

__all__ = [
    "MAX_TEST_DESCRIPTION_CHARS",
    "StoreError",
    "cancel_sign_in",
    "connector_payload",
    "create",
    "delete",
    "listing",
    "patch",
    "sign_in_status",
    "sign_out",
    "start_sign_in",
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


def _destructive_hint(tool: Mapping[str, Any]) -> bool | None:
    annotations = tool.get("annotations")
    hint = annotations.get("destructiveHint") if isinstance(annotations, Mapping) else None
    if hint is None:
        hint = tool.get("destructive_hint")
    return hint if isinstance(hint, bool) else None


def _tool_row(connector: Connector, name: str, tested: Mapping[str, Any], **fields: Any) -> dict:
    """One tool as the Permissions tab shows it.

    ``group`` is ``read`` for a module tool its review marks ``read``, and for
    a custom connector's tool whose server says it only reads; ``write``
    otherwise. It sorts the page and never sets a permission.
    """
    read_only_hint = _read_only_hint(tested)
    access = fields.get("access")
    reads = access == mcp_modules.ACCESS_READ if access else read_only_hint is True
    return {
        "name": name,
        "title": fields.get("title") or str(tested.get("title") or ""),
        "access": access,
        "description": str(tested.get("description") or ""),
        "read_only_hint": read_only_hint,
        "destructive_hint": _destructive_hint(tested),
        "group": "read" if reads else "write",
        "permission": connector.permission(name),
        "own_permission": connector.spec.own_permission(name),
        "locked": connector.locked_reason(name),
    }


def _unavailable_tools(connector: Connector) -> list[dict[str, str]]:
    """Tools the last test listed that read as an order or money action: never offered or called."""
    row = connector.row
    if row is None:
        return []
    return [
        {"name": str(tool.get("name")), "title": str(tool.get("title") or "")}
        for tool in row.last_test_tools
        if tool_rules.is_trading_action(tool.get("name"))
    ]


def _tools(connector: Connector) -> list[dict[str, Any]]:
    row = connector.row
    tested = {
        str(tool.get("name")): tool for tool in (row.last_test_tools if row is not None else ())
    }
    if connector.source == SOURCE_CUSTOM:
        return [
            _tool_row(connector, name, tool)
            for name, tool in tested.items()
            if connector.spec.could_offer(name)
        ]
    server = _module_server(connector)
    if server is None:
        return []
    return [
        _tool_row(
            connector, tool.name, tested.get(tool.name, {}), access=tool.access, title=tool.title
        )
        for tool in server.tools
    ]


def _has_views(connector: Connector) -> bool:
    """Whether a tool of the connector's last passing test ships its own view."""
    row = connector.row
    return row is not None and any(tool.get("view") is True for tool in row.last_test_tools)


def _signs_in(connector: Connector) -> bool:
    return connector.source == SOURCE_CUSTOM and connector.spec.oauth


def _oauth(connector: Connector) -> dict[str, Any] | None:
    """``{state, ended_at}`` for a connector that may sign in, else None. Never a token.

    ``ended_at`` is when a sign-in OpenAlgo held stopped working, for the
    ``expired`` state; null otherwise.
    """
    if not _signs_in(connector):
        return None
    try:
        sign_in = oauth.sign_in_state(connector.key, connector.spec.url)
    except StoreUnavailable:
        logger.warning("Could not read the sign-in of MCP connector %s", connector.key)
        sign_in = oauth.SignInState(oauth.STATE_NONE)
    return {"state": sign_in.state, "ended_at": sign_in.ended_at}


def _auth_method(connector: Connector, sign_in: Mapping[str, Any] | None) -> str | None:
    """How a custom connector proves who it is: ``oauth``, ``header`` or ``none``. None for others.

    A connector saved before the choice existed signs in once its server
    asked for it, and sends a key when one of its headers carries one.
    """
    row = connector.row
    if connector.source != SOURCE_CUSTOM or row is None:
        return None
    if row.auth_method is not None:
        return row.auth_method
    if not row.signs_in:
        return store.AUTH_HEADER
    asked = sign_in is not None and sign_in["state"] != oauth.STATE_NONE
    return store.AUTH_OAUTH if asked else store.AUTH_NONE


def _server_info(connector: Connector) -> dict[str, Any] | None:
    """What a custom connector's server said about itself, for display. Never markup."""
    row = connector.row
    if connector.source != SOURCE_CUSTOM or row is None:
        return None
    info = row.server_info
    website = str(info.get("website_url") or "")
    return {
        "name": str(info.get("name") or ""),
        "title": str(info.get("title") or ""),
        "version": str(info.get("version") or ""),
        "description": str(info.get("description") or ""),
        "website_url": website or None,
        "website_host": website_host(website) or None,
        "has_icon": icon_of(info) is not None,
    }


def module_payload(module: mcp_modules.ConnectorModule) -> dict[str, Any]:
    """One bundled module, for its card and page. Plain text only."""
    return {
        "slug": module.slug,
        "name": module.display_name,
        "vendor": module.vendor,
        "summary": module.summary,
        "description": module.description,
        "highlights": [{"title": item.title, "text": item.text} for item in module.highlights],
        "category": module.category or None,
        "homepage": module.homepage,
        "version": module.module_version,
        "terms_url": module.terms_url,
        "privacy_url": module.privacy_url,
        "data_disclaimer": module.data_disclaimer,
        "has_logo": module.logo is not None,
        "logo_notice": module.logo_notice or None,
        "keys": [server.key for server in module.servers],
        "hosts": sorted({server.host for server in module.servers}),
    }


def connector_payload(connector: Connector) -> dict[str, Any]:
    """One connector in the wire shape of ``McpConnector``. Never a header value."""
    module = connector.module
    row = connector.row
    spec = connector.spec
    status, status_message = _status(connector)
    sign_in = _oauth(connector)
    return {
        "key": connector.key,
        "source": connector.source,
        "title": spec.title,
        "description": spec.description,
        "use_for": spec.use_for,
        "url": spec.url,
        "host": _host(spec.url),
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
        "unavailable_tools": _unavailable_tools(connector),
        "default_permission": connector.spec.default_permission,
        "last_test_ok": row.last_test_ok if row is not None else None,
        "last_tested_at": store.iso(row.last_tested_at) if row is not None else None,
        "last_test_message": row.last_test_message if row is not None else None,
        "test_current": bool(row is not None and row.test_current),
        "oauth": sign_in,
        "auth_method": _auth_method(connector, sign_in),
        "server_info": _server_info(connector),
        "has_views": _has_views(connector),
        "show_views": connector.shows_views,
    }


def listing() -> dict[str, Any]:
    """Every connector, builtin first, then module, then custom, and the bundled modules."""
    return {
        "servers": [connector_payload(connector) for connector in registry.connectors()],
        "modules": [module_payload(module) for module in mcp_modules.loaded_modules()],
        "max_custom": store.MAX_CUSTOM,
    }


def _host(url: str) -> str:
    try:
        return urlsplit(url).hostname or ""
    except ValueError:
        return ""


def icon(key: str) -> tuple[str, bytes] | None:
    """A custom connector's icon as its server sent it, checked again; None without one."""
    connector = registry.connector_by_key(key)
    if connector is None or connector.key != key or connector.row is None:
        return None
    if connector.source != SOURCE_CUSTOM:
        return None
    return icon_of(connector.row.server_info)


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


def _asks_for_sign_in(connector: Connector, check: mcp_client.ServerCheck) -> bool:
    """After a failed test: whether the connector's own server asked for a sign-in it lacks."""
    if check.ok or not _signs_in(connector):
        return False
    if check.code == mcp_client.McpSignInNeeded.code:
        return True
    if not oauth.needs_sign_in_after(check.status, check.challenge):
        return False
    url = connector.spec.url
    try:
        if oauth.auth_state(connector.key, url) == oauth.STATE_SIGNED_IN:
            return False
        if oauth.discover(url, check.challenge or None) is None:
            return False
        oauth.require_sign_in(connector.key, url)
    except (StoreUnavailable, TimeoutError):
        logger.warning("Could not note that MCP connector %s needs a sign-in", connector.key)
        return False
    return True


def _test(connector: Connector) -> dict[str, Any]:
    """Test one connector now, record the outcome on its row, and describe it."""
    missing = _missing_key(connector)
    if missing is None and connector.source == SOURCE_CUSTOM:
        missing = store.address_refusal(connector.spec.url)
    if missing is not None:
        check = mcp_client.ServerCheck(
            key=connector.key, title=connector.title, ok=False, latency_ms=0, message=missing
        )
    else:
        check = _check_now(connector)
    return record_check(connector, check)


def record_check(connector: Connector, check: mcp_client.ServerCheck) -> dict[str, Any]:
    """Record a connection test of ``connector`` on its row, and describe it.

    Args:
        connector: The connector as saved when the test started.
        check: The test's outcome.

    Returns:
        The wire shape of ``McpConnectorCheck``.
    """
    rev = connector.row.config_rev if connector.row is not None else 0
    tools = [
        {
            "name": str(tool.get("name")),
            "title": tool_title(tool),
            "access": connector.access_of(str(tool.get("name"))),
            "description": str(tool.get("description") or "").strip()[:MAX_TEST_DESCRIPTION_CHARS],
            "read_only_hint": _read_only_hint(tool),
            "destructive_hint": _destructive_hint(tool),
            **({"view": True} if mcp_apps.resource_uri(tool) is not None else {}),
            **({"app_only": True} if not mcp_apps.model_visible(tool) else {}),
        }
        for tool in check.tools
    ]
    tools.extend(
        {"name": str(tool.get("name")), "title": str(tool.get("title") or ""), "withheld": True}
        for tool in check.withheld
    )
    message = (
        f"Connected to {connector.title}. It offers {len(check.tools)} tools."
        if check.ok
        else check.message
    )
    if _asks_for_sign_in(connector, check):
        message = f"{connector.title} asks you to sign in. Press Sign in to continue."
    if connector.row is not None:
        store.record_test(
            connector.key,
            rev=rev,
            ok=check.ok,
            message=message,
            tools=tools,
            server_info=check.server_info,
        )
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
        "tool_count": len(check.tools),
        "message": message,
        "tools": [tool for tool in tools if not tool.get("withheld")],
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


_PATCH_FIELDS = ("header_value", "default_permission", "permissions", "show_views", "enabled")


def _checked_permissions(connector: Connector, raw: Any) -> dict[str, str | None]:
    """``{tool: state or None}`` from a PATCH, every tool and state checked.

    Raises:
        StoreError: A tool is not one the connector offers, reads as an order
            or money action (409), or must ask and was set to allow (409).
    """
    if not isinstance(raw, Mapping):
        raise StoreError("permissions must map each tool name to allow, ask, block or null.")
    known = {tool["name"] for tool in _tools(connector)}
    checked: dict[str, str | None] = {}
    for tool, state in raw.items():
        if not isinstance(tool, str) or (state is not None and state not in perms.STATES):
            raise StoreError("permissions must map each tool name to allow, ask, block or null.")
        if tool_rules.is_trading_action(tool):
            raise StoreError(
                f"{tool[:64]} looks like an order or money action. Orders go only through "
                "OpenAlgo's own order tools, so a connector's tool of that kind is never offered.",
                409,
            )
        if tool not in known:
            raise StoreError(
                f"{tool[:64]} is not one of {connector.title}'s tools. Test the connector again."
            )
        reason = connector.locked_reason(tool)
        if state == perms.ALLOW and reason is not None:
            raise StoreError(
                f"{tool} cannot be set to Allow. {reason} Set it to Ask first or Blocked.", 409
            )
        checked[tool] = state
    return checked


def _checked_default(raw: Any) -> str:
    if raw not in perms.STATES:
        raise StoreError("default_permission must be allow, ask or block.")
    return str(raw)


def patch(key: str, body: Mapping[str, Any]) -> dict[str, Any]:
    """Apply ``{header_value?, default_permission?, permissions?, show_views?, enabled?}``, in that order.

    ``permissions`` maps a tool to ``allow``, ``ask`` or ``block``, or to null
    to put it back on the default; tools left out keep their setting.

    Raises:
        StoreError: A field is refused, or does not apply to this connector.
    """
    connector = _require(key)
    fields = [name for name in _PATCH_FIELDS if name in body]
    if not fields:
        raise StoreError(
            "Nothing to change: send enabled, default_permission, permissions, show_views or "
            "header_value."
        )
    if connector.source == SOURCE_BUILTIN and "header_value" in fields:
        raise StoreError(
            f"{connector.title} is part of OpenAlgo. You can switch it off or on and set its "
            "tools' permissions, nothing else.",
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

    if "default_permission" in body or "permissions" in body:
        current = _require(connector.key)
        tools = _checked_permissions(current, body["permissions"]) if "permissions" in body else {}
        default = (
            _checked_default(body["default_permission"]) if "default_permission" in body else None
        )
        store.set_permissions(
            current.key, tools, default=default, set_default="default_permission" in body
        )
        registry.invalidate()

    if "show_views" in body:
        show_views = body["show_views"]
        if not isinstance(show_views, bool):
            raise StoreError("show_views must be true or false.")
        store.set_show_views(connector.key, show_views)

    if "enabled" in body:
        enabled = body["enabled"]
        if not isinstance(enabled, bool):
            raise StoreError("enabled must be true or false.")
        current = _require(connector.key)
        if enabled and current.source == SOURCE_MODULE:
            _switch_on_module(current)
        store.set_enabled(connector.key, enabled)

    return _fresh(connector.key)


# ---------------------------------------------------------------------------
# OAuth sign-in
# ---------------------------------------------------------------------------

NO_CALLBACK_ORIGIN = (
    "Signing in needs OpenAlgo opened over https, or at 127.0.0.1 on this computer. Set "
    "HOST_SERVER to that address, restart OpenAlgo, and open it there."
)
NEEDS_PUBLIC_ADDRESS = (
    "OpenAlgo's client (CIMD) needs OpenAlgo at a public https address, where the service can "
    "read it. Set HOST_SERVER to that address, restart OpenAlgo and open it there, or choose "
    "another OAuth client."
)


def _signing_in(key: str) -> Connector:
    connector = _require(key)
    if not _signs_in(connector):
        raise StoreError(
            f"{connector.title} does not sign in from here. A connector you added signs in "
            "only when none of its saved headers is a key or token.",
            409,
        )
    return connector


def _host_server() -> str:
    """The address OpenAlgo is opened at, as ``HOST_SERVER`` names it; app.py's default when unset."""
    return os.getenv("HOST_SERVER") or "http://127.0.0.1:5000"


def public_origin() -> str | None:
    """``HOST_SERVER``'s origin when it is a public https address, else None."""
    return oauth_discovery.public_https_origin(_host_server())


def client_document() -> dict[str, Any] | None:
    """OpenAlgo's client ID metadata document; None unless OpenAlgo is at a public https address."""
    origin = public_origin()
    return oauth.client_document(origin) if origin is not None else None


def _client_document_for(origin: str) -> str:
    """The client ID for a sign-in coming back to ``origin``, which must be the public address."""
    public = public_origin()
    if public is None or public != origin:
        raise StoreError(NEEDS_PUBLIC_ADDRESS, 409)
    return oauth.client_document_url(public)


def _connected_now() -> dict[str, Any]:
    return {
        "flow_id": "",
        "state": "succeeded",
        "authorization_url": None,
        "expires_at": datetime.now(UTC).isoformat(),
        "message": None,
    }


def _reconnect_auto(connector: Connector) -> dict[str, Any]:
    try:
        oauth.reconnect_client(connector.key, connector.spec.url)
    except (StoreUnavailable, TimeoutError):
        raise StoreError("OpenAlgo could not reconnect just now. Try again.", 503) from None
    return _connected_now()


def _reuses_client_document(connector: Connector) -> bool:
    try:
        return oauth.reuses_client_document(connector.key, connector.spec.url)
    except StoreUnavailable:
        return False


def start_sign_in(key: str, *, owner: str, browser_origin: str | None) -> dict[str, Any]:
    """Start signing a custom connector in, for the browser session ``owner``.

    The browser comes back to ``HOST_SERVER``'s origin, or to its own when it
    is that one; it is refused up front when it would come back to an address
    it is not signed in at. A connector on Auto-connect gets new access with
    its saved client at once, and the status says it succeeded.

    Args:
        key: The connector key.
        owner: The session's sign-in owner token.
        browser_origin: The ``Origin`` the browser sent, when it names the
            host the request reached.

    Returns:
        The flow's status.

    Raises:
        StoreError: The connector is missing (404), cannot sign in (409), or
            the browser would not come back to an address it is signed in at.
        oauth.SignInError: The server cannot be signed in to.
    """
    connector = _signing_in(key)
    store.check_address(connector.spec.url)
    if connector.row is not None and connector.row.auth_method == store.AUTH_AUTO:
        return _reconnect_auto(connector)
    origin = sign_in_origin(browser_origin)
    document = _client_document_for(origin) if _reuses_client_document(connector) else None
    return oauth.start(
        connector.key,
        connector.spec.url,
        owner=owner,
        origin=origin,
        title=connector.title,
        client_document=document,
    )


def sign_in_origin(browser_origin: str | None) -> str:
    """Where a sign-in started from this browser comes back.

    Raises:
        StoreError: The browser would not come back to an address it is signed
            in at, or OpenAlgo is opened over plain http off this computer.
    """
    origin = oauth.callback_origin(browser_origin, _host_server())
    if origin is None:
        raise StoreError(NO_CALLBACK_ORIGIN, 409)
    browser = oauth_discovery.origin_of(browser_origin) if browser_origin else None
    if browser is not None and browser != origin:
        raise StoreError(
            f"Signing in comes back to OpenAlgo at {origin}. Open OpenAlgo at that address, then "
            "press Sign in again.",
            409,
        )
    return origin


# ---------------------------------------------------------------------------
# Adding a connector in two steps, and changing how one signs in
# ---------------------------------------------------------------------------


def probe(url: Any) -> dict[str, Any]:
    """What an address offers, without saving anything. See :func:`.adding.probe`.

    ``client_document_ready`` says whether OpenAlgo is at a public https
    address, where an authorization server can read its client document.
    """
    return {**adding.probe(url), "client_document_ready": public_origin() is not None}


def add(body: Mapping[str, Any]) -> dict[str, Any]:
    """Add a tested custom connector, switched on. Returns its payload. See :func:`.adding.add`."""
    return _fresh(adding.add(body).key)


def start_new_sign_in(
    body: Mapping[str, Any], *, owner: str, browser_origin: str | None
) -> dict[str, Any]:
    """Sign a new OAuth connector in before it is saved. See :func:`.adding.start_sign_in`.

    With ``client_id_metadata_document`` it signs in as OpenAlgo's published
    client, which needs OpenAlgo opened at its public https address.
    """
    origin = sign_in_origin(browser_origin)
    document = (
        _client_document_for(origin) if body.get("client_id_metadata_document") is True else None
    )
    return adding.start_sign_in(body, owner=owner, origin=origin, client_document=document)


def finish_new_sign_in(flow_id: str, *, owner: str) -> dict[str, Any]:
    """Save a new connector whose sign-in finished and whose test passed. Returns its payload."""
    return _fresh(adding.finish_sign_in(flow_id, owner=owner).key)


def cancel_new_sign_in(flow_id: str, *, owner: str) -> None:
    """Stop a new connector's sign-in; nothing was saved."""
    adding.cancel_sign_in(flow_id, owner=owner)


def change_auth(key: str, body: Mapping[str, Any]) -> dict[str, Any]:
    """Switch how a custom connector proves who it is, once the new way is known to work.

    Args:
        key: The connector key.
        body: ``{auth_method, headers?, client?, client_id_metadata_document?}``.
            ``headers`` maps a header to a new value or ``true`` to keep the
            saved one, as an edit does; with ``none``, ``oauth`` and ``auto``
            they are the extra headers the server needs, and with ``oauth`` and
            ``auto`` none of them may carry a key. Those two without
            ``headers`` keep the saved ones that carry no key. ``client`` is the
            trader's own OAuth client, which ``auto`` needs with its secret;
            ``oauth`` without one or ``client_id_metadata_document`` registers.

    Returns:
        Its payload. ``oauth`` leaves it needing a sign-in, and on a
        connector that signs in already it signs out first and replaces the
        client; ``auto``, ``header`` and ``none`` keep its switch as it was.

    Raises:
        StoreError: The connector is missing (404) or not one the trader
            added (409), or the server did not answer the new way (422).
    """
    connector = _require(key)
    row = connector.row
    if connector.source != SOURCE_CUSTOM or row is None:
        raise StoreError(f"{connector.title} signs in as OpenAlgo set it up.", 409)
    method = body.get("auth_method")
    if method not in store.AUTH_METHODS:
        raise StoreError("Choose how OpenAlgo signs in: oauth, header or none.")
    store.check_address(row.url)
    if method == store.AUTH_OAUTH:
        return _switch_to_oauth(connector, body)
    if method == store.AUTH_AUTO:
        return _switch_to_auto(connector, body)
    raw_headers = body.get("headers") or {}
    checked = store.check_headers(raw_headers, saved=row.header_names)
    if method == store.AUTH_HEADER and not checked:
        raise StoreError("Enter the header that carries the key, and its value.")
    values = _values_to_send(connector.key, row, checked)
    check = adding.trial(connector.key, connector.title, row.url, headers=values)
    if not check.ok:
        raise StoreError(check.message or adding.NOT_MCP, 422)
    _forget_sign_in(connector)
    store.update_custom(
        connector.key,
        title=row.title,
        url=row.url,
        description=row.description,
        use_for=row.use_for,
        headers=raw_headers,
        auth_method=method,
    )
    registry.invalidate()
    record_check(_require(connector.key), check)
    store.set_enabled(connector.key, row.enabled)
    return _fresh(connector.key)


_GETS_ITS_OWN_ACCESS = {
    store.AUTH_OAUTH: "A connector that signs in with OAuth",
    store.AUTH_AUTO: "A connector on Auto-connect",
}


def _keyless_headers(row: store.ConnectorRow, raw: Any, method: str) -> Mapping[str, Any]:
    """The extra headers a connector keeps as it moves to ``method``, which brings its own access.

    Those sent, checked as an edit checks them; without any, its saved ones that
    carry no key.

    Raises:
        StoreError: A header is refused as an edit refuses it, or carries a key.
    """
    if raw is None:
        return {name: True for name in row.header_names if not registry.is_credential_header(name)}
    checked = store.check_headers(raw, saved=row.header_names)
    keyed = next((name for name in checked if registry.is_credential_header(name)), None)
    if keyed is not None:
        raise StoreError(
            f"{_GETS_ITS_OWN_ACCESS[method]} sends no key of its own. Remove the {keyed} "
            "header, or choose API key to keep using it.",
            409,
        )
    return raw


def _values_to_send(
    key: str, row: store.ConnectorRow, checked: Mapping[str, str | None]
) -> dict[str, str]:
    """The header values a test sends: each new one, else the one saved for that name."""
    saved = store.header_values(key, row.header_names)
    return {
        name: saved.get(name, "") if value is None else value for name, value in checked.items()
    }


def _switch_to_auto(connector: Connector, body: Mapping[str, Any]) -> dict[str, Any]:
    row = connector.row
    assert row is not None
    client = oauth.own_client(body.get("client"))
    if client is None or not client.secret:
        raise StoreError(oauth.NEEDS_SECRET)
    headers = _keyless_headers(row, body.get("headers"), store.AUTH_AUTO)
    values = _values_to_send(
        connector.key, row, store.check_headers(headers, saved=row.header_names)
    )
    access = oauth.fetch_client_access(row.url, client)
    check = adding.trial(
        connector.key,
        connector.title,
        row.url,
        headers={**values, "Authorization": access.authorization},
    )
    if not check.ok:
        raise StoreError(check.message or adding.NOT_MCP, 422)
    _forget_sign_in(connector)
    store.update_custom(
        connector.key,
        title=row.title,
        url=row.url,
        description=row.description,
        use_for=row.use_for,
        headers=headers,
        auth_method=store.AUTH_AUTO,
    )
    try:
        oauth.save_client_access(connector.key, access)
    except (StoreUnavailable, TimeoutError):
        raise StoreError("OpenAlgo could not save the access just now. Try again.", 503) from None
    registry.invalidate()
    record_check(_require(connector.key), check)
    store.set_enabled(connector.key, row.enabled)
    return _fresh(connector.key)


def _switch_to_oauth(connector: Connector, body: Mapping[str, Any]) -> dict[str, Any]:
    row = connector.row
    assert row is not None
    headers = _keyless_headers(row, body.get("headers"), store.AUTH_OAUTH)
    found, meta = adding.look(row.url)
    if found["detected"] == store.AUTH_AUTO:
        raise StoreError(oauth.NOT_BROWSER, 409)
    if found["detected"] != store.AUTH_OAUTH or meta is None:
        raise StoreError(
            f"{connector.title} did not ask for a sign-in OpenAlgo can start. Keep its key or "
            "choose No sign-in.",
            409,
        )
    client = oauth.own_client(body.get("client"))
    document = body.get("client_id_metadata_document") is True
    if document and client is not None:
        raise StoreError("Choose one OAuth client.")
    if document and public_origin() is None:
        raise StoreError(NEEDS_PUBLIC_ADDRESS, 409)
    store.update_custom(
        connector.key,
        title=row.title,
        url=row.url,
        description=row.description,
        use_for=row.use_for,
        headers=headers,
        auth_method=store.AUTH_OAUTH,
    )
    try:
        if _signs_in(connector):
            oauth.replace_client(
                connector.key,
                row.url,
                client,
                client_document=document,
                issuer=meta.issuer,
                token_endpoint=meta.token_endpoint,
            )
        else:
            oauth.forget(connector.key)
            oauth.require_sign_in(
                connector.key,
                row.url,
                client=client,
                client_document=document,
                issuer=meta.issuer,
                token_endpoint=meta.token_endpoint,
            )
    except (StoreUnavailable, TimeoutError):
        raise StoreError("OpenAlgo could not save the sign-in just now. Try again.", 503) from None
    return _fresh(connector.key)


def _forget_sign_in(connector: Connector) -> None:
    """Sign a connector out, revoking where its server offers that, when it signed in."""
    if not _signs_in(connector):
        return
    try:
        oauth.sign_out(connector.key, connector.spec.url)
        oauth.forget(connector.key)
    except (StoreUnavailable, TimeoutError):
        raise StoreError("OpenAlgo could not sign out just now. Try again.", 503) from None


def sign_in_status(key: str, flow_id: str, owner: str) -> dict[str, Any]:
    """A sign-in's status, for the session that started it.

    Raises:
        oauth.SignInError: No such sign-in for this session (404).
    """
    return oauth.status(str(key), str(flow_id), owner)


def cancel_sign_in(key: str, flow_id: str, owner: str) -> dict[str, Any]:
    """Cancel a sign-in this session started.

    Raises:
        oauth.SignInError: No such sign-in for this session (404).
    """
    return oauth.cancel(str(key), str(flow_id), owner)


def sign_out(key: str) -> dict[str, Any]:
    """Forget a custom connector's tokens, revoking them where its server offers that.

    Returns:
        Its payload, now needing a sign-in.

    Raises:
        StoreError: The connector is missing (404) or cannot sign in (409),
            or the sign-in could not be changed now (503).
    """
    connector = _signing_in(key)
    try:
        oauth.sign_out(connector.key, connector.spec.url)
    except (StoreUnavailable, TimeoutError):
        raise StoreError("OpenAlgo could not sign out just now. Try again.", 503) from None
    return _fresh(connector.key)
