"""Serving the images, videos and audio a connector made, to the chat they belong to.

``GET /agent/api/media/<conversation id>/<id>`` answers with one file kept by
:mod:`services.agent.media_store`. The chat loads every item from here, on this
server, so the browser never asks the media's own host for anything.

Security invariants
-------------------

* **Only the chat's owner.** The conversation is looked up with the signed-in
  user's name; somebody else's chat answers 404 exactly like a missing one.
* **The path is never built from the request alone.** The chat's number is an
  int and the id must match the store's random-id pattern before any path is
  made (:func:`services.agent.media_store.stored`).
* **The file cannot run as a page.** It is sent with its kept type, ``nosniff``
  and ``Content-Security-Policy: default-src 'none'; sandbox``, and only image,
  video and audio types are ever kept (no SVG).
* **No other site embeds it.** ``Cross-Origin-Resource-Policy: same-site`` lets
  the chat load it when its page comes from another port or subdomain of the
  same site (``VITE_API_URL``); a page on any other site is refused it. Chrome
  149 also refused it between two ports of ``127.0.0.1``.
"""

from __future__ import annotations

from flask import Blueprint, Response, jsonify, request, send_file, session
from flask.typing import ResponseReturnValue

from database import agent_db
from limiter import limiter
from services.agent import media_store
from utils.logging import get_logger
from utils.session import check_session_validity

logger = get_logger(__name__)

__all__ = ["MEDIA_CACHE_SECONDS", "MEDIA_RATE_LIMIT", "agent_media_bp"]

agent_media_bp = Blueprint("agent_media_bp", __name__, url_prefix=media_store.ROUTE)

#: A chat page with many images loads them all at once, and a video seeks with
#: one request per jump.
MEDIA_RATE_LIMIT = "600 per minute"
MEDIA_CACHE_SECONDS = 86400

NOT_FOUND = "That file is not in this chat."

_media_limit = limiter.shared_limit(MEDIA_RATE_LIMIT, scope="agent_media")


def _not_found() -> tuple[Response, int]:
    return jsonify({"status": "error", "message": NOT_FOUND}), 404


def _download_name(item: media_store.Stored, media_id: str) -> str:
    return f"openalgo-{item.kind}-{media_id[:8]}{item.path.suffix}"


@agent_media_bp.route("/<int:conversation_id>/<media_id>", methods=["GET"])
@check_session_validity
@_media_limit
def get_media(conversation_id: int, media_id: str) -> ResponseReturnValue:
    """One kept file of the signed-in user's chat; ``?download=1`` saves it."""
    username = session.get("user")
    if not username or agent_db.get_conversation(conversation_id, username) is None:
        return _not_found()
    item = media_store.stored(conversation_id, media_id)
    if item is None:
        return _not_found()
    try:
        response = send_file(
            item.path,
            mimetype=item.mime,
            as_attachment=request.args.get("download") == "1",
            download_name=_download_name(item, media_id),
            conditional=True,
            max_age=MEDIA_CACHE_SECONDS,
        )
    except OSError:
        logger.warning("A kept %s of chat %s could not be read", item.kind, conversation_id)
        return _not_found()
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
    response.headers["Cross-Origin-Resource-Policy"] = "same-site"
    response.headers["Cache-Control"] = f"private, max-age={MEDIA_CACHE_SECONDS}"
    return response
