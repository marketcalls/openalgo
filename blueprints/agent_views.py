"""The data an interactive view reads, and the values a trader picked in one.

``POST /agent/api/view-data`` answers one read of a view drawn by
``render_ui``: a ``Query`` on a registry name, a market component's card, or a
connector tool set to Allow (:mod:`services.agent.views`, read through
:mod:`services.agent.view_reads`).
``PUT /agent/api/views/<conversation id>/<view>/state`` keeps the values the
trader picked in a view, so a reload shows the same timeframe.

Security invariants
-------------------

* **Only the chat's owner.** The conversation is looked up with the signed-in
  user's name; somebody else's chat answers 404 exactly like a missing one.
  Session and CSRF checks are the app's, as on every agent route.
* **Read-only by construction.** The route reads only what the registry lists,
  in a context narrowed to the chat's bot with trading and web search off; a
  name outside the registry is refused before anything runs.
* **Bounded.** A per-user rate limit and a short per-arguments cache keep a
  screen of views from running a broker past its limits, and request and
  answer sizes are capped.
* **State is values, not code.** Only ``$name`` keys with short scalar values
  are kept, and only on a view the chat's own message drew.
"""

from __future__ import annotations

import re
from typing import Any

from flask import Blueprint, Response, jsonify, request, session
from flask.typing import ResponseReturnValue

from database import agent_db
from database.auth_db import get_api_key_for_tradingview
from limiter import limiter
from services.agent import bots, view_reads, views
from services.agent.tools import SURFACE_CHAT, ToolContext
from utils.ip_helper import rate_limit_address
from utils.logging import get_logger
from utils.session import check_session_validity

logger = get_logger(__name__)

__all__ = ["VIEW_DATA_RATE_LIMIT", "VIEW_STATE_RATE_LIMIT", "agent_views_bp"]

agent_views_bp = Blueprint("agent_views_bp", __name__, url_prefix="/agent/api")

#: Ten views on screen, each with a couple of reads rerunning no faster than
#: every five seconds, stay well inside this.
VIEW_DATA_RATE_LIMIT = "300 per minute"
VIEW_STATE_RATE_LIMIT = "60 per minute"
MAX_BODY_BYTES = 16_384
MAX_STATE_KEYS = 48
MAX_STATE_VALUE_CHARS = 200

NOT_FOUND = "That chat is not here."
_VIEW_ID = re.compile(r"^[0-9a-f]{12}$")
_STATE_KEY = re.compile(r"^\$[A-Za-z_][A-Za-z0-9_]{0,40}$")


def _user_key() -> str:
    return "agent-views:" + str(session.get("user") or rate_limit_address())


_data_limit = limiter.shared_limit(
    lambda: VIEW_DATA_RATE_LIMIT, scope="agent_view_data", key_func=_user_key
)
_state_limit = limiter.shared_limit(
    lambda: VIEW_STATE_RATE_LIMIT, scope="agent_view_state", key_func=_user_key
)


def _error(message: str, status: int, state: str = "refused") -> tuple[Response, int]:
    return jsonify({"status": "error", "message": message, "state": state}), status


def _body() -> dict[str, Any] | None:
    length = request.content_length
    if length is None or length > MAX_BODY_BYTES:
        return None
    body = request.get_json(silent=True)
    return body if isinstance(body, dict) else None


def _conversation(conversation_id: Any, username: str) -> Any:
    if isinstance(conversation_id, bool) or not isinstance(conversation_id, int):
        return None
    return agent_db.get_conversation(conversation_id, username)


@agent_views_bp.route("/view-data", methods=["POST"])
@check_session_validity
@_data_limit
def view_data() -> ResponseReturnValue:
    """One read of a view in the signed-in user's chat."""
    username = session.get("user")
    body = _body()
    if not username or body is None:
        return _error("This read is not one a view can send.", 400)
    row = _conversation(body.get("conversation_id"), username)
    if row is None:
        return _error(NOT_FOUND, 404)
    name = body.get("tool")
    if not isinstance(name, str) or not name:
        return _error("This read names nothing.", 400)
    try:
        bot = bots.of_conversation(agent_db.conversation_to_dict(row), username)
    except bots.BotUnreadable:
        return _error("This chat's bot could not be read.", 404)
    api_key = get_api_key_for_tradingview(username)
    if not api_key:
        return _error(
            "OpenAlgo has no API key for you yet. Generate one on the API Key page.", 409, "off"
        )
    context = ToolContext(
        api_key=api_key,
        conversation_id=row.id,
        surface=SURFACE_CHAT,
        user_id=username,
        trading_enabled=False,
        web_search_enabled=False,
    )
    try:
        answer = view_reads.read(context, bot, name, body.get("args"))
    except views.ViewRefused as exc:
        return _error(exc.message, exc.status, exc.state)
    except Exception:
        logger.exception("A view read of %r failed in chat %s", name[:80], row.id)
        return _error("This read failed inside OpenAlgo. Try again shortly.", 500, "failed")
    return jsonify(
        {
            "status": "success",
            "data": answer.data,
            "source": answer.source,
            "as_of": answer.as_of,
            "cached": answer.cached,
        }
    )


def _checked_state(state: Any) -> dict[str, Any] | None:
    if not isinstance(state, dict):
        return None
    kept: dict[str, Any] = {}
    for key, value in state.items():
        if not isinstance(key, str) or not _STATE_KEY.match(key):
            return None
        if isinstance(value, str) and len(value) > MAX_STATE_VALUE_CHARS:
            return None
        if value is not None and not isinstance(value, (str, int, float, bool)):
            return None
        kept[key] = value
    return kept


@agent_views_bp.route("/views/<int:conversation_id>/<view>/state", methods=["PUT"])
@check_session_validity
@_state_limit
def save_view_state(conversation_id: int, view: str) -> ResponseReturnValue:
    """Keep the values the trader picked in one view of their chat."""
    username = session.get("user")
    body = _body()
    if not username or body is None or not _VIEW_ID.match(view):
        return _error("These values are not ones a view keeps.", 400)
    if agent_db.get_conversation(conversation_id, username) is None:
        return _error(NOT_FOUND, 404)
    picked = body.get("state")
    if isinstance(picked, dict) and len(picked) > MAX_STATE_KEYS:
        return _error(f"A view keeps at most {MAX_STATE_KEYS} picked values.", 400)
    state = _checked_state(picked)
    if state is None:
        return _error("These values are not ones a view keeps.", 400)
    if not agent_db.save_view_state(conversation_id, view, state):
        return _error("That view is not saved in this chat yet.", 404)
    return jsonify({"status": "success"})
