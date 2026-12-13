"""What the agent pages update on, pushed on the app's one Socket.IO connection.

An event names what changed and never carries the data: the page asks its
route again, so no event holds a secret, an account or a message, and one that
is missed costs only freshness (the page asks every route again each time the
socket connects). The connection itself is signed in
(``extensions.require_signed_in_session``).

The events, and what each payload holds:

- ``agent_engines`` ``{}``: an engine check finished, or an engine's safety Test
  after an update started or ended, so the engine listing changed.
- ``agent_conversations`` ``{"conversation_id": int, "running": bool}``: a turn
  started or ended in that conversation.
- ``agent_sign_in`` ``{"provider": str}``: a sign-in flow moved on;
  ``provider`` is an engine kind or ``"chatgpt"``.
- ``agent_bots`` ``{}``: a bot was made, changed, archived or deleted, or the
  built-in bot was renamed, by the trader or by the bot itself.
- ``agent_check_backs`` ``{"conversation_id": int}``: a check-back in that
  conversation was set, cancelled, started or failed.
- ``agent_watches`` ``{"conversation_id": int}``: a watch in that
  conversation was set, cancelled, fired or ended.
- ``agent_routines`` ``{}``: a routine was made, changed or deleted, or one of
  its runs started, failed, was missed or was skipped, or began to wait for a
  free background slot, moved up in that line or stopped waiting.
- ``agent_inbox`` ``{}``: a line reached the inbox, or lines were read or
  cleared.
- ``agent_channels`` ``{}``: a chat app was paired or unpaired.
- ``agent_queue`` ``{"conversation_id": int}``: a message sent while that
  conversation answered was queued, steered, taken in, sent or removed.
- ``agent_status`` ``{"conversation_id": int, "step": str}``: the kind of step
  a running turn is on, one of ``frames.STATUS_STEPS``. A fixed word, never a
  symbol, query or file, so it carries no data either.
"""

from __future__ import annotations

from typing import Any

import extensions
from utils.logging import get_logger

logger = get_logger(__name__)

ENGINES = "agent_engines"
CONVERSATIONS = "agent_conversations"
SIGN_IN = "agent_sign_in"
BOTS = "agent_bots"
CHECK_BACKS = "agent_check_backs"
ROUTINES = "agent_routines"
WATCHES = "agent_watches"
INBOX = "agent_inbox"

CHANNELS = "agent_channels"
QUEUE = "agent_queue"
STATUS = "agent_status"

CHATGPT = "chatgpt"


def publish(event: str, data: dict[str, Any] | None = None) -> None:
    """Push ``event`` to every signed-in page, from any thread; never raises.

    Nothing is sent while the Socket.IO server is not bound to an app, as in
    a test that builds no app.
    """
    try:
        if extensions.socketio.server is None:
            return
        extensions.emit_from_any_thread(event, data or {})
    except Exception:
        logger.exception(f"Could not push {event}")


def turn_started(conversation_id: int) -> None:
    publish(CONVERSATIONS, {"conversation_id": conversation_id, "running": True})


def turn_ended(conversation_id: int) -> None:
    publish(CONVERSATIONS, {"conversation_id": conversation_id, "running": False})


def report_written(conversation_id: int) -> None:
    """A routine's report was written into a chat, which a page showing it loads again."""
    publish(
        CONVERSATIONS, {"conversation_id": conversation_id, "running": False, "written": "report"}
    )


def engines_checked() -> None:
    publish(ENGINES)


def sign_in_moved(provider: str) -> None:
    publish(SIGN_IN, {"provider": provider})


def check_backs_changed(conversation_id: int) -> None:
    publish(CHECK_BACKS, {"conversation_id": conversation_id})


def watches_changed(conversation_id: int) -> None:
    publish(WATCHES, {"conversation_id": conversation_id})


def inbox_changed() -> None:
    publish(INBOX)


def channels_changed() -> None:
    publish(CHANNELS)


def routines_changed() -> None:
    publish(ROUTINES)


def bots_changed() -> None:
    publish(BOTS)


def queue_changed(conversation_id: int) -> None:
    publish(QUEUE, {"conversation_id": conversation_id})


def status_changed(conversation_id: int, step: str) -> None:
    publish(STATUS, {"conversation_id": conversation_id, "step": step})
