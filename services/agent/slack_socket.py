"""Slack's Socket Mode, served on the Slack connection's own loop.

The app-level token asks Slack for a websocket address (``apps.connections.open``),
and Slack sends each event over it inside an envelope that must be acknowledged
within three seconds. So this acknowledges each envelope at once, on the loop,
and hands what it carries to :mod:`services.agent.slack_chat` as the web app's
own code. Slack sends the same event again when an acknowledgement is late, so
an event already handed over is not handed over twice.

Slack ends a socket now and then with a ``disconnect`` envelope; the connection
then opens a new one (:mod:`services.agent.chat_app_socket`).
"""

from __future__ import annotations

import json
from collections import OrderedDict
from typing import Any

import httpx

from services.agent import slack_chat
from services.agent.chat_app_socket import Refused, Session
from services.agent.chat_app_store import APP_TOKEN
from utils.logging import get_logger

logger = get_logger(__name__)

OPEN_URL = f"{slack_chat.API_BASE}/apps.connections.open"
REFUSALS = frozenset({"invalid_auth", "not_authed", "account_inactive", "token_revoked"})
SEEN_EVENTS = 512


class _Seen:
    """The ids of the events handed over lately, oldest first."""

    def __init__(self) -> None:
        self._ids: OrderedDict[str, None] = OrderedDict()

    def first_time(self, event_id: str) -> bool:
        """Whether ``event_id`` is new; it is remembered from now on."""
        if not event_id:
            return True
        if event_id in self._ids:
            return False
        self._ids[event_id] = None
        while len(self._ids) > SEEN_EVENTS:
            self._ids.popitem(last=False)
        return True


async def socket_url(session: Session) -> str:
    """The websocket address Slack gives the app-level token.

    Raises:
        Refused: Slack does not accept the token.
        ConnectionError: Slack could not be asked; the connection tries again.
    """
    try:
        response = await session.http.post(
            OPEN_URL, headers={"Authorization": f"Bearer {session.config.get(APP_TOKEN, '')}"}
        )
        body = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise ConnectionError(type(exc).__name__) from exc
    if (
        isinstance(body, dict)
        and body.get("ok") is True
        and str(body.get("url", "")).startswith("wss://")
    ):
        return str(body["url"])
    error = body.get("error") if isinstance(body, dict) else None
    if error in REFUSALS:
        raise Refused(slack_chat.APP_TOKEN_REFUSED)
    raise ConnectionError(str(error or response.status_code))


async def serve(session: Session) -> None:
    """Serve one Socket Mode websocket until Slack or Disconnect ends it."""
    socket = await session.open(await socket_url(session))
    seen = _Seen()
    try:
        while not session.stopping:
            envelope = _parsed(await socket.recv())
            if envelope is None:
                continue
            kind = envelope.get("type")
            if kind == "hello":
                session.connected()
                continue
            if kind == "disconnect":
                return
            envelope_id = envelope.get("envelope_id")
            if isinstance(envelope_id, str) and envelope_id:
                await socket.send(json.dumps({"envelope_id": envelope_id}))
            _hand(session, kind, envelope.get("payload"), seen)
    finally:
        await socket.close()


def _parsed(raw: str | bytes) -> dict[str, Any] | None:
    try:
        envelope = json.loads(raw)
    except ValueError:
        return None
    return envelope if isinstance(envelope, dict) else None


def _hand(session: Session, kind: Any, payload: Any, seen: _Seen) -> None:
    if not isinstance(payload, dict):
        return
    if kind == "events_api":
        event = payload.get("event")
        if isinstance(event, dict) and seen.first_time(str(payload.get("event_id") or "")):
            session.hand(slack_chat.on_event, event, str(session.config.get("bot_user_id") or ""))
    elif kind == "interactive":
        session.hand(slack_chat.on_action, payload)
    elif kind == "slash_commands":
        session.hand(slack_chat.on_command, payload)
