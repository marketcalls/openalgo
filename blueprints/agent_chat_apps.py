"""Connecting Slack and Discord as chat apps, from Agent settings, Chat apps.

``PUT /agent/api/chat-apps/<kind>`` checks the tokens with the platform, seals
them and connects (``{"tokens": {...}}``: Slack's ``app_token`` and
``bot_token``, Discord's ``bot_token``). ``PATCH /agent/api/chat-apps/discord``
picks the one server channel the trader is also answered in
(``{"channel_id": "..."}``, or null for none). ``DELETE`` disconnects: the
socket closes, the tokens are removed and the trader's pairing there ends.
Pairing itself, the switches and the listing are the chat apps' shared routes
in :mod:`blueprints.agent`.

SECURITY: no answer carries a token; a refusal names what to change, never a value.
"""

from __future__ import annotations

from typing import Any

from flask import Blueprint, jsonify, request, session
from flask.typing import ResponseReturnValue

from limiter import limiter
from services.agent import chat_app_service, chat_app_store
from utils.session import check_session_validity

__all__ = ["CHAT_APPS_RATE_LIMIT", "agent_chat_apps_bp"]

agent_chat_apps_bp = Blueprint("agent_chat_apps_bp", __name__, url_prefix="/agent/api")

CHAT_APPS_RATE_LIMIT = "20 per minute"
MAX_BODY_BYTES = 8 * 1024

UNKNOWN = "Unknown chat app"
NOT_JSON = "Send a JSON object."
TOKENS_REQUIRED = "Send tokens: an object of the app's tokens, each as text."
CHANNEL_REQUIRED = "Send channel_id: the channel's id as text, or null for none."
CHANNEL_SHAPE = (
    "That is not a Discord channel id. Turn on Developer Mode in Discord, right-click "
    "the channel and choose Copy Channel ID."
)
ONLY_DISCORD = "Only Discord answers in a channel; Slack answers in its direct message."
NOT_DISCONNECTED = "OpenAlgo could not remove everything. Try Disconnect again."


def _error(message: str, code: int) -> ResponseReturnValue:
    return jsonify({"status": "error", "message": message}), code


def _body() -> dict[str, Any] | None:
    if (request.content_length or 0) > MAX_BODY_BYTES:
        return None
    body = request.get_json(silent=True)
    return body if isinstance(body, dict) else None


def _status(kind: str) -> ResponseReturnValue:
    return jsonify({"status": "success", "data": chat_app_service.status(kind)})


@agent_chat_apps_bp.route("/chat-apps/<kind>", methods=["PUT"])
@check_session_validity
@limiter.limit(CHAT_APPS_RATE_LIMIT)
def connect_chat_app(kind: str) -> ResponseReturnValue:
    """Check the tokens with the platform, seal them and connect."""
    if kind not in chat_app_store.KINDS:
        return _error(UNKNOWN, 404)
    body = _body()
    if body is None:
        return _error(NOT_JSON, 400)
    tokens = body.get("tokens")
    if not isinstance(tokens, dict):
        return _error(TOKENS_REQUIRED, 400)
    refused = chat_app_store.shape_refusal(kind, tokens)
    if refused is not None:
        return _error(refused, 400)
    refused = chat_app_service.connect(kind, {name: str(value) for name, value in tokens.items()})
    if refused is not None:
        return _error(refused, 409)
    return _status(kind)


@agent_chat_apps_bp.route("/chat-apps/<kind>", methods=["PATCH"])
@check_session_validity
@limiter.limit(CHAT_APPS_RATE_LIMIT)
def pick_chat_app_channel(kind: str) -> ResponseReturnValue:
    """Pick the Discord channel the trader is also answered in, or none."""
    if kind not in chat_app_store.KINDS:
        return _error(UNKNOWN, 404)
    if kind != chat_app_store.DISCORD:
        return _error(ONLY_DISCORD, 400)
    body = _body()
    if body is None or "channel_id" not in body:
        return _error(CHANNEL_REQUIRED, 400)
    channel_id = body["channel_id"]
    if channel_id is not None and not isinstance(channel_id, str):
        return _error(CHANNEL_REQUIRED, 400)
    if channel_id and not chat_app_store.CHANNEL_ID.fullmatch(channel_id):
        return _error(CHANNEL_SHAPE, 400)
    refused = chat_app_service.pick_channel(kind, channel_id or "")
    if refused is not None:
        return _error(refused, 409)
    return _status(kind)


@agent_chat_apps_bp.route("/chat-apps/<kind>", methods=["DELETE"])
@check_session_validity
@limiter.limit(CHAT_APPS_RATE_LIMIT)
def disconnect_chat_app(kind: str) -> ResponseReturnValue:
    """Close the connection, remove its tokens and end the trader's pairing there."""
    if kind not in chat_app_store.KINDS:
        return _error(UNKNOWN, 404)
    if not chat_app_service.disconnect(str(session.get("user") or ""), kind):
        return _error(NOT_DISCONNECTED, 500)
    return _status(kind)
