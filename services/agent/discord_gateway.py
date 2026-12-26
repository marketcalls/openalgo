"""Discord's Gateway, served on the Discord connection's own loop.

The Gateway says how often it wants a heartbeat (``Hello``), the bot identifies
with its token and the intents it needs, and events arrive as dispatches.
Direct messages need no privileged intent; the server channel the trader may
pick needs Message Content, which the trader turns on in the Developer
Portal, so it is asked for only then. A message is handed to
:mod:`services.agent.discord_chat` as the web app's own code. An interaction
must be answered within three seconds, so it is deferred here, on the loop,
first: a slash command's answer is then seen by the trader alone, and a
pressed button's message is edited once its press is taken.

The slash commands are registered for the application once per process, when
the Gateway is first ready. On ``Reconnect`` or ``Invalid Session`` the
socket is closed and the connection identifies again on a new one
(:mod:`services.agent.chat_app_socket`), so nothing is resumed. A close code
that says the token or the intents are wrong stops the connection with the
reason.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx

from services.agent import discord_chat
from services.agent.chat_app_socket import Refused, Session, Socket
from services.agent.chat_app_store import BOT_TOKEN
from utils.logging import get_logger

logger = get_logger(__name__)

GATEWAY_URL = "wss://gateway.discord.gg/?v=10&encoding=json"
OP_DISPATCH, OP_HEARTBEAT, OP_IDENTIFY = 0, 1, 2
OP_RECONNECT, OP_INVALID_SESSION, OP_HELLO, OP_HEARTBEAT_ACK = 7, 9, 10, 11
INTENT_GUILD_MESSAGES = 1 << 9
INTENT_DIRECT_MESSAGES = 1 << 12
INTENT_MESSAGE_CONTENT = 1 << 15
DEFERRED_MESSAGE = 5
DEFERRED_UPDATE = 6
INTERACTION_COMMAND, INTERACTION_COMPONENT = 2, 3

TOKEN_CLOSE = 4004
INTENT_CLOSES = frozenset({4013, 4014})
INTENTS_REFUSED = (
    "Discord refused the Message Content intent. Turn it on for the bot on the Bot page "
    "of your application in the Discord Developer Portal, or clear the channel here."
)

#: Discord's application command contexts: a server, and a direct message with the bot.
CONTEXTS = [0, 1]
SLASH_COMMANDS: list[dict[str, Any]] = [
    {"name": "new", "description": "Start a new chat with your bot"},
    {"name": "stop", "description": "Stop the answer running"},
    {"name": "bots", "description": "Pick the bot to talk to"},
    {
        "name": "bot",
        "description": "Talk to a bot by its number in /bots",
        "options": [
            {
                "type": 4,
                "name": "number",
                "description": "The bot's number in /bots",
                "required": True,
                "min_value": 1,
            }
        ],
    },
    {"name": "usage", "description": "This week's agent usage"},
    {
        "name": "pair",
        "description": "Pair with OpenAlgo, in a direct message with this bot",
        "options": [
            {
                "type": 3,
                "name": "code",
                "description": "The code from OpenAlgo, Agent settings, Chat apps",
                "required": True,
                "max_length": 40,
            }
        ],
    },
    {"name": "unpair", "description": "End the pairing with OpenAlgo"},
    {"name": "help", "description": "How to talk to your bots here"},
]

_registered: set[str] = set()


def intents(config: dict[str, str] | Any) -> int:
    """The intents to identify with: direct messages, and the picked channel's when there is one."""
    wanted = INTENT_DIRECT_MESSAGES
    if config.get("channel_id"):
        wanted |= INTENT_GUILD_MESSAGES | INTENT_MESSAGE_CONTENT
    return wanted


def identify(config: dict[str, str] | Any) -> str:
    """The ``Identify`` frame."""
    return json.dumps(
        {
            "op": OP_IDENTIFY,
            "d": {
                "token": config.get(BOT_TOKEN, ""),
                "intents": intents(config),
                "properties": {"os": "linux", "browser": "openalgo", "device": "openalgo"},
            },
        }
    )


def _close_code(error: BaseException) -> int | None:
    received = getattr(error, "rcvd", None)
    code = getattr(received, "code", None)
    return code if isinstance(code, int) else None


async def serve(session: Session) -> None:
    """Serve one Gateway websocket until Discord or Disconnect ends it.

    Raises:
        Refused: Discord does not accept the token or the intents.
    """
    socket = await session.open(GATEWAY_URL)
    beating: asyncio.Task[None] | None = None
    sequence: list[int | None] = [None]
    acked = asyncio.Event()
    try:
        hello = json.loads(await socket.recv())
        if not isinstance(hello, dict) or hello.get("op") != OP_HELLO:
            raise ConnectionError("no hello")
        interval = float(hello["d"]["heartbeat_interval"]) / 1000.0
        acked.set()
        beating = asyncio.create_task(_beat(socket, interval, sequence, acked))
        await socket.send(identify(session.config))
        await _follow(session, socket, sequence, acked)
    except Exception as error:
        refused = _refusal(error)
        if refused is not None:
            raise refused from error
        raise
    finally:
        if beating is not None:
            beating.cancel()
        await socket.close()


def _refusal(error: BaseException) -> Refused | None:
    """The refusal a Gateway close code means, or None when it is not one."""
    code = _close_code(error)
    if code == TOKEN_CLOSE:
        return Refused(discord_chat.TOKEN_REFUSED)
    if code in INTENT_CLOSES:
        return Refused(INTENTS_REFUSED)
    return None


async def _follow(
    session: Session, socket: Socket, sequence: list[int | None], acked: asyncio.Event
) -> None:
    """Answer the Gateway's frames until it asks for a new connection or Disconnect ends it."""
    while not session.stopping:
        frame = json.loads(await socket.recv())
        if not isinstance(frame, dict):
            continue
        if isinstance(frame.get("s"), int):
            sequence[0] = frame["s"]
        op = frame.get("op")
        if op == OP_HEARTBEAT:
            await socket.send(json.dumps({"op": OP_HEARTBEAT, "d": sequence[0]}))
        elif op == OP_HEARTBEAT_ACK:
            acked.set()
        elif op in (OP_RECONNECT, OP_INVALID_SESSION):
            return
        elif op == OP_DISPATCH:
            await _dispatch(session, frame)


async def _beat(
    socket: Socket, interval: float, sequence: list[int | None], acked: asyncio.Event
) -> None:
    """Send a heartbeat every ``interval``; a beat not acknowledged closes the socket."""
    while True:
        await asyncio.sleep(interval)
        if not acked.is_set():
            logger.warning("Discord did not acknowledge a heartbeat; connecting again")
            await socket.close()
            return
        acked.clear()
        await socket.send(json.dumps({"op": OP_HEARTBEAT, "d": sequence[0]}))


async def _dispatch(session: Session, frame: dict[str, Any]) -> None:
    event, data = frame.get("t"), frame.get("d")
    if not isinstance(data, dict):
        return
    if event == "READY":
        session.connected()
        await _register(session)
    elif event == "MESSAGE_CREATE":
        session.hand(discord_chat.on_message, data, dict(session.config))
    elif event == "INTERACTION_CREATE" and await _defer(session, data):
        session.hand(discord_chat.on_interaction, data, dict(session.config))


async def _defer(session: Session, interaction: dict[str, Any]) -> bool:
    """Acknowledge an interaction within Discord's three seconds; whether Discord took it."""
    kind = interaction.get("type")
    if kind == INTERACTION_COMMAND:
        body: dict[str, Any] = {"type": DEFERRED_MESSAGE, "data": {"flags": discord_chat.EPHEMERAL}}
    elif kind == INTERACTION_COMPONENT:
        body = {"type": DEFERRED_UPDATE}
    else:
        return False
    url = (
        f"{discord_chat.API_BASE}/interactions/{interaction.get('id')}"
        f"/{interaction.get('token')}/callback"
    )
    try:
        response = await session.http.post(url, json=body)
    except httpx.HTTPError as exc:
        logger.warning("Could not acknowledge a Discord interaction: %s", type(exc).__name__)
        return False
    return response.status_code in (200, 204)


async def _register(session: Session) -> None:
    """Register the slash commands for the application, once per process."""
    application = str(session.config.get("application_id") or "")
    if not application or application in _registered:
        return
    try:
        response = await session.http.put(
            f"{discord_chat.API_BASE}/applications/{application}/commands",
            headers={"Authorization": f"Bot {session.config.get(BOT_TOKEN, '')}"},
            json=[
                {**command, "contexts": CONTEXTS, "integration_types": [0]}
                for command in SLASH_COMMANDS
            ],
        )
    except httpx.HTTPError as exc:
        logger.warning("Could not register the Discord commands: %s", type(exc).__name__)
        return
    if response.status_code == 200:
        _registered.add(application)
    else:
        logger.warning("Discord answered %s to the commands", response.status_code)
