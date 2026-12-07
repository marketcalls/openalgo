"""What the agent pages update on, pushed on the app's one Socket.IO connection.

An event names what changed and never carries the data: the page asks its
route again, so no event holds a secret, an account or a message, and one that
is missed costs only freshness (the page asks every route again when the
socket reconnects). The connection itself is signed in
(``extensions.require_signed_in_session``).

The events, and what each payload holds:

- ``agent_engines`` ``{}``: an engine check finished, so the engine listing
  changed.
- ``agent_conversations`` ``{"conversation_id": int, "running": bool}``: a turn
  started or ended in that conversation.
- ``agent_sign_in`` ``{"provider": str}``: a sign-in flow moved on;
  ``provider`` is an engine kind or ``"chatgpt"``.
"""

from __future__ import annotations

from typing import Any

from utils.logging import get_logger

logger = get_logger(__name__)

ENGINES = "agent_engines"
CONVERSATIONS = "agent_conversations"
SIGN_IN = "agent_sign_in"

CHATGPT = "chatgpt"


def publish(event: str, data: dict[str, Any] | None = None) -> None:
    """Push ``event`` to every signed-in page, from any thread; never raises.

    Nothing is sent while the Socket.IO server is not bound to an app, as in
    a test that builds no app.
    """
    try:
        from extensions import emit_from_any_thread, socketio

        if socketio.server is None:
            return
        emit_from_any_thread(event, data or {})
    except Exception:
        logger.exception(f"Could not push {event}")


def turn_started(conversation_id: int) -> None:
    publish(CONVERSATIONS, {"conversation_id": conversation_id, "running": True})


def turn_ended(conversation_id: int) -> None:
    publish(CONVERSATIONS, {"conversation_id": conversation_id, "running": False})


def engines_checked() -> None:
    publish(ENGINES)


def sign_in_moved(provider: str) -> None:
    publish(SIGN_IN, {"provider": provider})
