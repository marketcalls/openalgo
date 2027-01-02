"""A connector's view in the Agent chat (MCP Apps): its frame, its page and its calls.

* ``GET /agent/api/apps/frame`` is the fixed page each view's frame loads. It
  holds no view: it waits for the chat to post the view's page, writes it and
  steps aside.
* ``GET /agent/api/apps/<conversation id>/<page>`` is one kept page
  (:mod:`services.agent.mcp_app_store`), as JSON.
* ``GET /agent/api/apps/<conversation id>/calls/<call>`` is the input and
  result one call gave its view, as JSON.
* ``POST /agent/api/apps/<conversation id>/rpc`` runs one request a view made:
  ``tools/call``, ``tools/list``, ``resources/read`` or ``resources/list``.

Security invariants
-------------------

* **The view runs in an opaque origin.** The frame page is sent with a
  ``sandbox allow-scripts allow-forms`` policy, never ``allow-same-origin``,
  so even opened on its own it cannot read OpenAlgo's cookies, storage or
  pages. Its requests carry no cookie, and the policy of the page it writes
  names neither OpenAlgo's origin nor ``'self'``.
* **A page is never served as a page.** The kept page goes out as JSON with
  ``nosniff`` and a ``sandbox`` policy; only the chat writes it into a frame.
* **A view reaches its own connector and nothing else.** The connector is the
  one the kept page names, it must be one the chat's bot reaches, and every
  call goes through that connector's client: never a toolkit of OpenAlgo's own,
  so never an order, an account read or a setting. A tool must list ``app``
  in its visibility, pass the connector's name rules and its Allow, Ask first
  or Blocked setting. Ask first runs only on a one-time approval opened for
  that exact call (:mod:`services.agent.mcp_app_approvals`) and answered by the
  trader in the chat, and writes the same audit rows as the model's own
  approved action, marked as coming from the view.
* **The connector is still where the page came from.** A page kept while the
  connector had another address is neither sent nor allowed to reach it.
* **Only the chat's owner.** Somebody else's chat answers exactly like a
  missing one.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from flask import Blueprint, Response, jsonify, request, session
from flask.typing import ResponseReturnValue

from database import agent_db
from limiter import limiter
from services.agent import bots, mcp_app_approvals, mcp_app_store
from services.agent import settings as agent_settings
from services.agent.mcp import apps as mcp_apps
from services.agent.mcp import client as mcp_client
from services.agent.mcp import permissions as perms
from services.agent.mcp.registry import Connector, connector_by_key, connectors_for_surface
from services.agent.safety import audit
from services.agent.tools.mcp import MCP_ACTION_TOOL
from utils.ip_helper import rate_limit_address
from utils.logging import get_logger
from utils.session import check_session_validity

logger = get_logger(__name__)

__all__ = ["APP_RPC_RATE_LIMIT", "FRAME_POLICY", "agent_apps_bp"]

agent_apps_bp = Blueprint("agent_apps_bp", __name__, url_prefix="/agent/api/apps")

APP_RPC_RATE_LIMIT = "120 per minute"
PAGE_RATE_LIMIT = "600 per minute"
MAX_BODY_BYTES = 96 * 1024
MAX_ARGUMENT_BYTES = 64 * 1024
MAX_RESOURCE_BYTES = 8 * 1024 * 1024

NOT_FOUND = "That view is not in this chat."
CONNECTOR_GONE = "This view's connector is no longer set up."
CONNECTOR_MOVED = "This view's connector now points to another server, so the view cannot reach it."
APPROVAL_CLOSED = "That approval is not open for this call any more. The view can ask again."
DECLINED = "The trader did not allow this call."
#: How an audit row says the call came from a connector's view, not the model.
VIEW_SOURCE = "view"
INVALID_PARAMS = -32602
METHOD_NOT_FOUND = -32601
REFUSED = -32000

#: A CSP host source takes no IPv6 literal (CSP Level 3 host-source grammar;
#: Chrome logs ``http://[::1]:*`` as invalid), so ::1 has no source here.
_LOOPBACK = "http://localhost:* http://127.0.0.1:*"
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})

#: The widest a view's page may ever reach: each page narrows it to the hosts it
#: declared with a policy of its own, written ahead of it by the chat.
FRAME_POLICY = "; ".join(
    (
        "sandbox allow-scripts allow-forms",
        "default-src 'none'",
        f"script-src 'unsafe-inline' 'unsafe-eval' 'wasm-unsafe-eval' https: {_LOOPBACK}",
        f"style-src 'unsafe-inline' https: {_LOOPBACK}",
        f"font-src data: https: {_LOOPBACK}",
        f"img-src data: blob: https: {_LOOPBACK}",
        f"media-src data: blob: https: {_LOOPBACK}",
        f"connect-src https: wss: {_LOOPBACK} ws://localhost:* ws://127.0.0.1:*",
        "worker-src blob:",
        "frame-src 'none'",
        "object-src 'none'",
        "base-uri 'none'",
        "form-action 'none'",
        "frame-ancestors 'self'",
    )
)

#: The frame's page. It takes one message, from the chat that holds the frame,
#: and writes the view's page in its place; ``document.open`` drops this
#: listener with every other, so nothing of it is left once the view runs.
FRAME_PAGE = """<!DOCTYPE html>
<meta charset="utf-8">
<script>
(() => {
  let written = false;
  addEventListener("message", (event) => {
    if (written || event.source !== parent) return;
    const data = event.data;
    if (!data || data.type !== "openalgo-view-page" || typeof data.html !== "string") return;
    written = true;
    document.open();
    document.write(data.html);
    document.close();
  });
  parent.postMessage({ type: "openalgo-view-frame" }, "*");
})();
</script>
"""


def _user_key() -> str:
    return "agent-apps:" + str(session.get("user") or rate_limit_address())


_rpc_limit = limiter.shared_limit(
    lambda: APP_RPC_RATE_LIMIT, scope="agent_app_rpc", key_func=_user_key
)
_page_limit = limiter.shared_limit(
    lambda: PAGE_RATE_LIMIT, scope="agent_app_page", key_func=_user_key
)


def _error(message: str, status: int, code: int = REFUSED, **extra: Any) -> tuple[Response, int]:
    return jsonify({"status": "error", "message": message, "code": code, **extra}), status


def _conversation(conversation_id: int, username: str | None) -> Any:
    if not username:
        return None
    return agent_db.get_conversation(conversation_id, username)


@agent_apps_bp.route("/frame", methods=["GET"])
def frame() -> ResponseReturnValue:
    """The fixed page a view's frame loads before the chat posts the view into it."""
    response = Response(FRAME_PAGE, mimetype="text/html")
    response.headers["Content-Security-Policy"] = FRAME_POLICY
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Cache-Control"] = "no-cache"
    return response


@agent_apps_bp.route("/<int:conversation_id>/<page>", methods=["GET"])
@check_session_validity
@_page_limit
def get_page(conversation_id: int, page: str) -> ResponseReturnValue:
    """One kept view page of the signed-in user's chat, as JSON."""
    if _conversation(conversation_id, session.get("user")) is None:
        return _error(NOT_FOUND, 404)
    kept = mcp_app_store.stored(conversation_id, page)
    if kept is None:
        return _error(NOT_FOUND, 404)
    connector = connector_by_key(kept.server)
    if connector is None:
        return _error(CONNECTOR_GONE, 404)
    if not connector.shows_views:
        return _error(f"Views from {connector.title} are switched off in Settings.", 404)
    if not _same_address(kept, connector):
        return _error(CONNECTOR_MOVED, 404)
    return _as_data({**kept.as_dict(), "loopback": _on_this_computer(connector)})


@agent_apps_bp.route("/<int:conversation_id>/calls/<call>", methods=["GET"])
@check_session_validity
@_page_limit
def get_call(conversation_id: int, call: str) -> ResponseReturnValue:
    """The input and result one call gave its view, in the signed-in user's chat, as JSON."""
    if _conversation(conversation_id, session.get("user")) is None:
        return _error(NOT_FOUND, 404)
    data = mcp_app_store.stored_call(conversation_id, call)
    if data is None:
        return _error(NOT_FOUND, 404)
    return _as_data(data)


def _as_data(data: Mapping[str, Any]) -> Response:
    response = jsonify({"status": "success", "data": data})
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
    response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    # Kept out of the browser's cache, so a page whose connector's views were
    # switched off cannot come back without the checks above.
    response.headers["Cache-Control"] = "private, no-store"
    return response


def _same_address(kept: mcp_app_store.KeptPage, connector: Connector) -> bool:
    return kept.origin == mcp_app_store.origin_of(connector.spec.url)


def _on_this_computer(connector: Connector) -> bool:
    """Whether the connector runs on this computer, so its view may reach it at a loopback host."""
    return urlsplit(connector.spec.url).hostname in _LOOPBACK_HOSTS


def _body() -> dict[str, Any] | None:
    length = request.content_length
    if length is None or length > MAX_BODY_BYTES:
        return None
    body = request.get_json(silent=True)
    return body if isinstance(body, dict) else None


class _Refused(Exception):
    def __init__(self, message: str, status: int = 403, code: int = REFUSED, **extra: Any) -> None:
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code
        self.extra = extra


def _connector(row: Any, username: str, key: str) -> Connector:
    """The page's connector, when the chat's bot reaches it now and shows its views.

    Raises:
        _Refused: It does not.
    """
    try:
        bot = bots.of_conversation(agent_db.conversation_to_dict(row), username)
    except bots.BotUnreadable:
        raise _Refused("This chat's bot could not be read.", 404) from None
    if not bots.may_use(bot, bots.MCP_TOOLKIT) or not agent_settings.is_mcp_enabled(fresh=True):
        raise _Refused("Connectors are off for this chat, so its views cannot reach them.")
    surface = str(row.surface or "chat")
    connector = next(
        (item for item in connectors_for_surface(surface, bot.connectors) if item.key == key),
        None,
    )
    if connector is None:
        raise _Refused("This view's connector is no longer connected to this chat.")
    if not connector.shows_views:
        raise _Refused(f"Views from {connector.title} are switched off in Settings.")
    return connector


def _size(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False, default=str).encode("utf-8"))


def _app_tools(client: mcp_client.McpClient) -> list[dict[str, Any]]:
    return [dict(tool) for tool in client.list_tools() if mcp_apps.app_visible(tool)]


@dataclass(frozen=True)
class _Request:
    """One request a view sent: whose chat, which kept page, and any answer to an Ask first."""

    username: str
    conversation_id: int
    page: str
    approval: tuple[str, bool] | None


def _approval(body: Mapping[str, Any]) -> tuple[str, bool] | None:
    given = body.get("approval")
    if not isinstance(given, dict):
        return None
    approval, approved = given.get("id"), given.get("approved")
    if not isinstance(approval, str) or not isinstance(approved, bool):
        return None
    return approval, approved


def _run(client: mcp_client.McpClient, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    try:
        result = client.call_tool(name, arguments)
    except mcp_client.McpToolError as exc:
        return {"content": [{"type": "text", "text": exc.text or str(exc)}], "isError": True}
    return result.call_result()


def _asked(
    connector: Connector,
    client: mcp_client.McpClient,
    name: str,
    arguments: dict[str, Any],
    sent: _Request,
) -> dict[str, Any]:
    """Run an Ask first call once the trader answered the approval opened for it."""
    call = mcp_app_approvals.AskedCall(
        username=sent.username,
        conversation_id=sent.conversation_id,
        page=sent.page,
        server=connector.key,
        tool=name,
        arguments=arguments,
    )
    if sent.approval is None:
        raise _Refused(
            f"{name} on {connector.title} asks you first.",
            409,
            needs_approval=True,
            approval_id=mcp_app_approvals.open_for(call),
            tool=name,
            title=connector.title,
            arguments=arguments,
        )
    approval, approved = sent.approval
    if not mcp_app_approvals.take(approval, call):
        raise _Refused(APPROVAL_CLOSED, approval_closed=True)
    audited = {"server": connector.key, "tool": name, "arguments": arguments}
    audit.record_decision(
        MCP_ACTION_TOOL,
        approved=approved,
        args={**audited, "source": VIEW_SOURCE},
        conversation_id=sent.conversation_id,
        actor=sent.username,
    )
    if not approved:
        raise _Refused(DECLINED)
    audit.record_attempt(
        MCP_ACTION_TOOL, {**audited, "source": VIEW_SOURCE}, conversation_id=sent.conversation_id
    )
    ok = False
    try:
        answer = _run(client, name, arguments)
        ok = answer.get("isError") is not True
        return answer
    finally:
        audit.record_result(
            MCP_ACTION_TOOL,
            ok=ok,
            response={"server": connector.key, "tool": name, "ok": ok, "source": VIEW_SOURCE},
            conversation_id=sent.conversation_id,
        )


def _call(
    connector: Connector, client: mcp_client.McpClient, params: Mapping[str, Any], sent: _Request
) -> dict[str, Any]:
    name = params.get("name")
    arguments = params.get("arguments", {})
    if not isinstance(name, str) or not name or not isinstance(arguments, dict):
        raise _Refused("tools/call needs a tool name and its arguments.", 400, INVALID_PARAMS)
    if _size(arguments) > MAX_ARGUMENT_BYTES:
        raise _Refused("Those arguments are too large for a view.", 400, INVALID_PARAMS)
    listed = next((tool for tool in client.list_tools() if tool["name"] == name), None)
    if listed is None or not connector.spec.offers(name):
        raise _Refused(
            f"{connector.title} offers this view no tool named {name}.", 403, INVALID_PARAMS
        )
    if not mcp_apps.app_visible(listed):
        raise _Refused(
            f"{name} on {connector.title} is not one its views may call.", 403, INVALID_PARAMS
        )
    permission = connector.permission(name)
    if permission == perms.BLOCK:
        raise _Refused(f"{name} on {connector.title} is blocked in Settings.")
    if permission == perms.ASK:
        return _asked(connector, client, name, arguments, sent)
    return _run(client, name, arguments)


def _resource(client: mcp_client.McpClient, params: Mapping[str, Any]) -> dict[str, Any]:
    uri = params.get("uri")
    if not isinstance(uri, str) or not uri or len(uri) > mcp_apps.MAX_URI_CHARS:
        raise _Refused("resources/read needs a uri.", 400, INVALID_PARAMS)
    result = dict(client.read_resource(uri))
    if _size(result) > MAX_RESOURCE_BYTES:
        raise _Refused("That resource is too large for a view.", 413)
    return result


def _answer(
    connector: Connector, method: Any, params: Mapping[str, Any], sent: _Request
) -> dict[str, Any]:
    client = mcp_client.client_for(connector)
    if method == "tools/call":
        return _call(connector, client, params, sent)
    if method == "tools/list":
        return {"tools": _app_tools(client)}
    if method == "resources/read":
        return _resource(client, params)
    if method == "resources/list":
        cursor = params.get("cursor")
        return dict(client.list_resources(cursor if isinstance(cursor, str) else None))
    raise _Refused("A view cannot ask for that here.", 404, METHOD_NOT_FOUND)


@agent_apps_bp.route("/<int:conversation_id>/rpc", methods=["POST"])
@check_session_validity
@_rpc_limit
def rpc(conversation_id: int) -> ResponseReturnValue:
    """One request a view in the signed-in user's chat made of its own connector."""
    username = session.get("user")
    row = _conversation(conversation_id, username)
    body = _body()
    if row is None:
        return _error(NOT_FOUND, 404)
    if body is None:
        return _error("This request is not one a view can send.", 400, INVALID_PARAMS)
    kept = mcp_app_store.stored(conversation_id, body.get("page"))
    if kept is None:
        return _error(NOT_FOUND, 404)
    sent = body.get("params")
    params: dict[str, Any] = sent if isinstance(sent, dict) else {}
    method = body.get("method")
    sent_by = _Request(
        username=str(username),
        conversation_id=conversation_id,
        page=str(body.get("page")),
        approval=_approval(body),
    )
    try:
        connector = _connector(row, str(username), kept.server)
        if not _same_address(kept, connector):
            raise _Refused(CONNECTOR_MOVED)
        result = _answer(connector, method, params, sent_by)
    except _Refused as exc:
        return _error(exc.message, exc.status, exc.code, **exc.extra)
    except mcp_client.McpError as exc:
        return _error(str(exc), 502)
    except Exception:
        logger.exception("A view's %r request failed in chat %s", str(method)[:40], conversation_id)
        return _error("This request failed inside OpenAlgo. Try again shortly.", 500)
    logger.info("A view in chat %s ran %s on %s", conversation_id, method, kept.server)
    return jsonify({"status": "success", "data": result})
