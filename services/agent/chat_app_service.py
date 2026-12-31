"""The Slack and Discord connections: connected from Agent settings, started with the server.

Connecting checks the tokens with the platform, seals them in the agent vault
(:mod:`services.agent.chat_app_store`) and opens the app's socket on a thread of
its own (:mod:`services.agent.chat_app_socket`). The server opens every saved
connection when it starts. Disconnecting closes the socket and waits for its
thread, removes the tokens and ends the trader's pairing there, and says it did
only once all three are confirmed. Changes to one app's connection run one at a
time, and Disconnect wins over a Connect still checking its tokens. So nothing more
is sent or read; a turn still running then sends nothing either, because each
send checks :func:`active`.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict
from typing import Any

import httpx

from services.agent import (
    channels,
    chat_app_store,
    discord_chat,
    discord_gateway,
    slack_chat,
    slack_socket,
)
from services.agent.chat_app_socket import STOP_JOIN_S, SocketConnection, State
from services.agent.chat_app_store import DISCORD, SLACK, Identity
from utils.keyed_locks import KeyedLocks
from utils.logging import get_logger

logger = get_logger(__name__)

DISCONNECTED_MEANWHILE = (
    "It was disconnected while the tokens were being checked, so they were not saved. "
    "Connect again to use them."
)
REPLACED = "Another change to this connection took its place. Refresh the page to see it."
NOT_SAVED_TOKENS = "Connect it first: no tokens are saved."
#: What closing every connection at shutdown may take.
STOP_ALL_BUDGET_S = len(chat_app_store.KINDS) * STOP_JOIN_S + 1

UNREADABLE = (
    "The saved tokens cannot be read on this install. Disconnect, then connect with them again."
)

_connections: dict[str, SocketConnection] = {
    SLACK: SocketConnection(SLACK, slack_socket.serve),
    DISCORD: SocketConnection(DISCORD, discord_gateway.serve),
}


_changing = KeyedLocks(name="chat-app-connection")
#: A new mark for each Disconnect, so a Connect that began before one can tell.
_disconnects: dict[str, object] = {}


def connection(kind: str) -> SocketConnection:
    """The connection of ``kind``."""
    return _connections[kind]


def active(kind: str) -> bool:
    """Whether ``kind`` is connected or connecting, and not disconnected since."""
    found = _connections.get(kind)
    return found is not None and found.active


def state(kind: str) -> State:
    """How ``kind``'s connection stands now."""
    return _connections[kind].state()


Verify = Callable[[dict[str, str], httpx.Client | None], Identity | str]


def _verify_slack(tokens: dict[str, str], client: httpx.Client | None) -> Identity | str:
    return slack_chat.verify(
        tokens[chat_app_store.APP_TOKEN], tokens[chat_app_store.BOT_TOKEN], client
    )


def _verify_discord(tokens: dict[str, str], client: httpx.Client | None) -> Identity | str:
    return discord_chat.verify(tokens[chat_app_store.BOT_TOKEN], client)


VERIFY: dict[str, Verify] = {SLACK: _verify_slack, DISCORD: _verify_discord}


def connect(kind: str, tokens: dict[str, str], client: httpx.Client | None = None) -> str | None:
    """Check ``tokens`` with the platform, save them and connect: None when connected,
    else why not, for the trader. A Discord channel picked before is kept."""
    asked_after = _disconnects.get(kind)
    who = VERIFY[kind](tokens, client)
    if isinstance(who, str):
        return who
    with _changing.hold(kind):
        if _disconnects.get(kind) is not asked_after:
            return DISCONNECTED_MEANWHILE
        before = chat_app_store.identity(kind)
        if before is not None and before.bot_user_id == who.bot_user_id:
            who = Identity(**{**asdict(who), "channel_id": before.channel_id})
        refused = chat_app_store.save(kind, tokens, who)
        if refused is not None:
            return refused
        return _open_saved(kind)


def start(kind: str) -> str | None:
    """Open ``kind``'s saved connection, ending any running one: None when started, else why not."""
    with _changing.hold(kind):
        return _open_saved(kind)


def _open_saved(kind: str) -> str | None:
    sealed = chat_app_store.token_state(kind)
    saved = chat_app_store.tokens(kind)
    who = chat_app_store.identity(kind)
    if sealed == "unreadable":
        return UNREADABLE
    if saved is None or who is None:
        return NOT_SAVED_TOKENS
    config = {**saved, **{key: str(value) for key, value in asdict(who).items()}}
    if not _connections[kind].start(config):
        return REPLACED
    logger.info("The %s chat app is connecting", kind)
    return None


NOT_CONNECTED = "Connect it first, then pick the channel."


def pick_channel(kind: str, channel_id: str) -> str | None:
    """Answer the trader in ``channel_id`` too (empty for none), and connect again with the
    intents it needs: None when done, else why not, for the trader."""
    with _changing.hold(kind):
        if chat_app_store.set_channel(kind, channel_id) is None:
            return NOT_CONNECTED
        return _open_saved(kind)


def disconnect(user_id: str, kind: str) -> bool:
    """Close ``kind``'s connection, remove its tokens and end the trader's pairing there:
    whether all of it is confirmed gone."""
    _disconnects[kind] = object()
    with _changing.hold(kind):
        closed = _connections[kind].stop()
        forgotten = chat_app_store.forget(kind)
        unpaired = channels.unpair(user_id, kind) is not None
    if closed and forgotten and unpaired:
        logger.info("The %s chat app was disconnected", kind)
        return True
    logger.error(
        "The %s chat app is not fully disconnected: closed %s, tokens removed %s, unpaired %s",
        kind,
        closed,
        forgotten,
        unpaired,
    )
    return False


def start_saved() -> None:
    """Open every saved connection; called once, when the server starts."""
    for kind in chat_app_store.KINDS:
        if chat_app_store.identity(kind) is None:
            continue
        refused = start(kind)
        if refused is not None:
            logger.warning("The %s chat app did not start: %s", kind, refused)


def stop_all() -> None:
    """Close every connection; for the server's shutdown."""
    for found in _connections.values():
        found.stop()


def status(kind: str) -> dict[str, Any]:
    """What the settings page shows about ``kind``: the saved connection and how it stands."""
    now = state(kind)
    return {
        **chat_app_store.describe(kind),
        "running": now.running,
        "connected": now.connected,
        "problem": now.problem or None,
    }
