"""Discord as a chat app the trader talks to their bots from.

The Gateway connection (:mod:`services.agent.discord_gateway`) hands each
message and interaction here, as the web app's own code. The trader talks to
their bot in a direct message with it and, when they pick one in Agent
settings, in one server channel, where only they are answered: a message
there belongs to the pairing of their direct message and its answer goes back
to the channel. Commands come as Discord slash commands or typed
(:mod:`services.agent.chat_app_commands`); a call waiting on the trader comes
with buttons, which come back as an interaction.

Messages from anyone else, from bots (this one included) and from webhooks
are ignored, and a button pressed by anyone else changes nothing: they are
told, privately, that only the paired trader can answer it.

SECURITY: the bot token goes only in the ``Authorization`` header of a request
to Discord's own API, and is never logged. Every message is sent with mentions
switched off, so nothing the bot repeats can ping anyone, and with embeds off, so
Discord shows no preview of an address a bot writes. An approval card is one
code block, where Discord reads no markdown: ``||`` hides nothing there, and
nothing in the call can close it.
"""

from __future__ import annotations

import functools
import json
import re
import time
from collections.abc import Mapping
from typing import Any

import httpx

from database import agent_db
from database.agent_db import ChannelAccount
from services.agent import (
    card_text,
    channels,
    chat_app_commands,
    chat_app_store,
    chat_bridge,
    chat_markdown,
    media_store,
)
from services.agent.chat_app_commands import Command, Pressed, Reply, list_at, object_at
from utils.logging import get_logger

logger = get_logger(__name__)

KIND = chat_app_store.DISCORD
API_BASE = "https://discord.com/api/v10"
#: Discord's longest message.
MESSAGE_CHARS = 2000
#: Discord's upload limit for a bot in a server with no boosts, and the most it waits.
FILE_BYTES = 10 * 1024 * 1024
UPLOAD_TIMEOUT_S = 120.0
RETRY_AFTER_MAX_S = 5.0
#: Buttons in one row, and rows in one message.
ROW_BUTTONS = 5
ROWS = 5
SUPPRESS_EMBEDS = 1 << 2
EPHEMERAL = 1 << 6
FENCE = "```"
#: What one part of a card holds, leaving room under it for what a press says.
CARD_CHARS = 1600
_FENCE_IN_TEXT = re.compile("`{3,}")

STYLE_PRIMARY, STYLE_SECONDARY, STYLE_SUCCESS, STYLE_DANGER = 1, 2, 3, 4
NO_MENTIONS: dict[str, list[str]] = {"parse": []}

PART_LOST = (
    "Part of this request did not reach you, so it cannot be approved here. "
    "Deny it, or answer it in the chat in OpenAlgo."
)
TOKEN_REFUSED = (
    "Discord did not accept the bot token. Copy it again from the Bot page of your "
    "application in the Discord Developer Portal."
)
NOT_REACHED = (
    "OpenAlgo could not reach Discord. Check this server's internet connection and try again."
)


@functools.cache
def _shared_client() -> httpx.Client:
    return httpx.Client(timeout=15.0)


def _connection_active() -> bool:
    from services.agent import chat_app_service

    return chat_app_service.active(KIND)


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bot {token}"}


def verify(token: str, client: httpx.Client | None = None) -> chat_app_store.Identity | str:
    """The bot the token belongs to, or why Discord refused it, for the trader."""
    http = client or _shared_client()
    try:
        me = http.get(f"{API_BASE}/users/@me", headers=_headers(token))
        app = http.get(f"{API_BASE}/applications/@me", headers=_headers(token))
        me_body, app_body = me.json(), app.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("Could not check the Discord token: %s", type(exc).__name__)
        return NOT_REACHED
    if me.status_code != 200 or app.status_code != 200:
        return TOKEN_REFUSED
    if not isinstance(me_body, dict) or not isinstance(app_body, dict):
        return TOKEN_REFUSED
    return chat_app_store.Identity(
        bot_user_id=str(me_body.get("id") or ""),
        bot_name=str(me_body.get("username") or "OpenAlgo"),
        application_id=str(app_body.get("id") or ""),
    )


def _button(label: str, custom_id: str, style: int) -> dict[str, Any]:
    return {"type": 2, "style": style, "label": label[:80], "custom_id": custom_id[:100]}


def _rows(buttons: list[dict[str, Any]]) -> list[dict[str, Any]]:
    capped = buttons[: ROW_BUTTONS * ROWS]
    return [
        {"type": 1, "components": capped[i : i + ROW_BUTTONS]}
        for i in range(0, len(capped), ROW_BUTTONS)
    ]


def approval_buttons(token: str, can_approve: bool, can_save: bool) -> list[dict[str, Any]]:
    """The button row of a call waiting on the trader: Deny, and Approve when it may be."""
    deny = _button("Deny", f"{chat_app_commands.DENY_PREFIX}{token}", STYLE_DANGER)
    if not can_approve:
        return _rows([deny])
    approve = _button(
        "Approve once" if can_save else "Approve",
        f"{chat_app_commands.APPROVE_PREFIX}{token}",
        STYLE_SUCCESS,
    )
    always = _button("Always allow", f"{chat_app_commands.ALWAYS_PREFIX}{token}", STYLE_SECONDARY)
    return _rows([approve, always, deny] if can_save else [approve, deny])


def card_blocks(text: str) -> list[str]:
    """``text`` as messages that are each one code block, holding every character of it."""
    shown = card_text.visible(text, _FENCE_IN_TEXT)
    return [f"{FENCE}\n{part}\n{FENCE}" for part in card_text.parts(shown, CARD_CHARS)]


def bot_buttons(reply: Reply) -> list[dict[str, Any]]:
    """One button for each bot a ``bots`` reply offers."""
    return _rows([_button(bot.label, bot.data, STYLE_PRIMARY) for bot in reply.bots])


class DiscordMessenger:
    """Sends a bot's words to one Discord channel, in Discord's own markdown.

    Each send checks the connection is still on, so a turn still running after
    Disconnect says nothing more. A bot's words are for one ``account``: each
    send checks it is still paired too, since unpairing leaves the connection on.
    ``direct`` is the trader's direct message, given when ``channel`` is the
    server channel they picked: what is sent after they cleared or changed that
    channel goes there instead.
    """

    def __init__(
        self,
        channel: str,
        client: httpx.Client | None = None,
        *,
        direct: str = "",
        account: ChannelAccount | None = None,
    ) -> None:
        self._channel = channel
        self._direct = direct
        self._account = account
        self._client = client or _shared_client()

    @property
    def channel(self) -> str:
        """Where the next message goes."""
        if self._direct:
            saved = chat_app_store.identity(KIND)
            if saved is None or saved.channel_id != self._channel:
                return self._direct
        return self._channel

    @functools.cached_property
    def _token(self) -> str | None:
        return chat_app_store.token(KIND, chat_app_store.BOT_TOKEN)

    def _may_send(self, what: str) -> bool:
        if not _connection_active():
            logger.warning("Discord is disconnected, so an agent's %s was not sent", what)
            return False
        if self._account is not None and not channels.still_paired(self._account):
            logger.warning("A Discord pairing ended, so an agent's %s was not sent", what)
            return False
        return True

    def _send(self, path: str, what: str, **request: Any) -> httpx.Response | None:
        """Discord's answer to one POST, sent again once after a rate limit it names."""
        token = self._token
        if not token:
            logger.warning("No Discord token, so an agent's %s was not sent", what)
            return None
        if not self._may_send(what):
            return None
        url = f"{API_BASE}{path}"
        try:
            response = self._client.post(url, headers=_headers(token), **request)
            if response.status_code == 429:
                time.sleep(min(_retry_after(response), RETRY_AFTER_MAX_S))
                if not self._may_send(what):
                    return None
                response = self._client.post(url, headers=_headers(token), **request)
        except (httpx.HTTPError, OSError) as exc:
            logger.warning("Discord %s failed: %s", what, type(exc).__name__)
            return None
        if response.status_code not in (200, 201, 204):
            logger.warning("Discord %s answered %s", what, response.status_code)
            return None
        return response

    def post(self, content: str, components: list[dict[str, Any]] | None = None) -> bool:
        """Whether Discord took one message of at most :data:`MESSAGE_CHARS` characters."""
        body: dict[str, Any] = {
            "content": content[:MESSAGE_CHARS],
            "allowed_mentions": NO_MENTIONS,
            "flags": SUPPRESS_EMBEDS,
        }
        if components:
            body["components"] = components
        return self._send(f"/channels/{self.channel}/messages", "reply", json=body) is not None

    def say(self, text: str) -> None:
        for piece in chat_markdown.messages(text, MESSAGE_CHARS, chat_markdown.DISCORD):
            self.post(piece)

    def working(self) -> None:
        self._send(f"/channels/{self.channel}/typing", "typing")

    def show(self, media: media_store.Stored) -> bool:
        """One file, attached to a message with its description."""
        try:
            data = media.path.read_bytes()
        except OSError:
            return False
        if len(data) > FILE_BYTES:
            return False
        body = {
            "content": media.alt[:MESSAGE_CHARS],
            "allowed_mentions": NO_MENTIONS,
            "flags": SUPPRESS_EMBEDS,
        }
        sent = self._send(
            f"/channels/{self.channel}/messages",
            "media",
            data={"payload_json": json.dumps(body)},
            files={"files[0]": (media.path.name, data, media.mime)},
            timeout=UPLOAD_TIMEOUT_S,
        )
        return sent is not None

    def ask(self, text: str, token: str, can_approve: bool, can_save: bool = False) -> None:
        """Send all of ``text``, the buttons under its last part; a part that did not arrive
        leaves Deny alone."""
        *before, last = card_blocks(text) or [""]
        for piece in before:
            if not self.post(piece):
                last, can_approve = PART_LOST, False
                break
        self.post(last, approval_buttons(token, can_approve, can_save))


def _retry_after(response: httpx.Response) -> float:
    try:
        return float(response.json().get("retry_after", 1.0))
    except (ValueError, AttributeError, TypeError):
        return 1.0


def messenger_of(account: ChannelAccount) -> DiscordMessenger:
    """What sends a bot's words to ``account``: where it wrote, while it stays paired."""
    if account.reply_to:
        return DiscordMessenger(account.reply_to, direct=account.chat_id, account=account)
    return DiscordMessenger(account.chat_id, account=account)


def _account(
    user: Mapping[str, Any], channel: str, guild: str, picked: str
) -> ChannelAccount | None:
    """The account a message or press in ``channel`` comes from, as its pairing knows it;
    None in a server channel that is not the one the trader picked.

    In the picked channel it is the pairing of the user's direct message,
    answered back in the channel.
    """
    user_id = str(user.get("id") or "")
    if not user_id or not channel:
        return None
    label = f"@{user['username']}" if user.get("username") else user_id
    if not guild:
        return ChannelAccount(KIND, user_id, channel, label)
    if not picked or channel != picked:
        return None
    paired = agent_db.paired_chat(KIND, user_id)
    return ChannelAccount(KIND, user_id, paired or channel, label, reply_to=channel)


def _words(content: str, bot_user_id: str) -> str:
    """The message's words, without a mention of the bot in front of them."""
    words = content.strip()
    for mention in (f"<@{bot_user_id}>", f"<@!{bot_user_id}>"):
        if bot_user_id and words.startswith(mention):
            return words[len(mention) :].strip()
    return words


def on_message(message: Mapping[str, Any], config: Mapping[str, str]) -> None:
    """One message: words for the paired trader's bot, a command, or nothing.

    A bot's, a webhook's or a system message is ignored, and so is one in a
    server channel other than the one the trader picked.
    """
    author = object_at(message, "author")
    bot_user_id = str(config.get("bot_user_id") or "")
    if author.get("bot") or message.get("webhook_id") or message.get("type") not in (0, 19):
        return
    if str(author.get("id") or "") == bot_user_id:
        return
    guild = str(message.get("guild_id") or "")
    account = _account(
        author, str(message.get("channel_id") or ""), guild, str(config.get("channel_id") or "")
    )
    words = _words(str(message.get("content") or ""), bot_user_id)
    if account is None or not words:
        return
    command = chat_app_commands.parse(words)
    paired = agent_db.channel_link(KIND, account.external_id, account.chat_id) is not None
    if command is None:
        if paired:
            chat_bridge.take(account, words, messenger_of(account))
        return
    if guild and not paired and command.name != "pair":
        return
    reply = chat_app_commands.reply(account, command, private=not guild)
    DiscordMessenger(account.reply_to or account.chat_id).post(
        reply.text, bot_buttons(reply) if reply.bots else None
    )


def _command_of(data: Mapping[str, Any]) -> Command | None:
    name = str(data.get("name") or "")
    options = {
        str(option.get("name")): option.get("value")
        for option in data.get("options") or ()
        if isinstance(option, dict)
    }
    if name == "bot" and isinstance(options.get("number"), int):
        return Command("bot", (str(options["number"]),))
    if name == "pair":
        return Command("pair", (str(options.get("code") or ""),))
    return chat_app_commands.parse(name)


def _hook(config: Mapping[str, str], interaction: Mapping[str, Any]) -> str:
    return (
        f"{API_BASE}/webhooks/{config.get('application_id') or interaction.get('application_id')}"
        f"/{interaction.get('token')}"
    )


def _answer(url: str, method: str, body: Mapping[str, Any]) -> bool:
    """Whether Discord took an interaction's answer; these need no bot token."""
    if not _connection_active():
        return False
    try:
        response = _shared_client().request(
            method,
            url,
            json={
                **body,
                "allowed_mentions": NO_MENTIONS,
                "flags": int(body.get("flags", 0)) | SUPPRESS_EMBEDS,
            },
        )
    except httpx.HTTPError as exc:
        logger.warning("A Discord interaction answer failed: %s", type(exc).__name__)
        return False
    return response.status_code in (200, 204)


def on_interaction(interaction: Mapping[str, Any], config: Mapping[str, str]) -> None:
    """A slash command or a pressed button, already acknowledged on the Gateway's thread."""
    user = object_at(interaction, "user") or object_at(object_at(interaction, "member"), "user")
    data = object_at(interaction, "data")
    guild = str(interaction.get("guild_id") or "")
    channel = str(interaction.get("channel_id") or "")
    hook = _hook(config, interaction)
    account = _account(user, channel, guild, str(config.get("channel_id") or ""))
    if interaction.get("type") == 2:
        command = _command_of(data) or Command("help")
        if account is not None:
            reply = chat_app_commands.reply(account, command, private=not guild)
        elif command.name == "pair":
            reply = Reply(chat_app_commands.PRIVATE_ONLY)
        else:
            reply = Reply(chat_app_commands.NOT_PAIRED)
        body = {"content": reply.text[:MESSAGE_CHARS], "components": bot_buttons(reply)}
        _answer(f"{hook}/messages/@original", "PATCH", body)
        return
    if interaction.get("type") != 3:
        return
    message = object_at(interaction, "message")
    pressed = (
        Pressed(chat_app_commands.NOT_YOURS, edit=False)
        if account is None
        else chat_app_commands.press(
            account,
            str(data.get("custom_id") or ""),
            messenger_of(account),
        )
    )
    if not pressed.edit:
        _answer(hook, "POST", {"content": pressed.text, "flags": EPHEMERAL})
        return
    _answer(f"{hook}/messages/@original", "PATCH", _after_press(message, pressed))


def _after_press(message: Mapping[str, Any], pressed: Pressed) -> dict[str, Any]:
    """The pressed message as it reads now: its whole card and what this press did, its
    buttons kept only when the press may be tried again."""
    shown = str(message.get("content") or "")
    rows = list_at(message, "components")
    picker = any(
        str(button.get("custom_id") or "").startswith(chat_app_commands.BOT_PREFIX)
        for row in rows
        if isinstance(row, dict)
        for button in row.get("components") or ()
        if isinstance(button, dict)
    )
    closed = shown.find(f"\n{FENCE}", len(FENCE)) if shown.startswith(FENCE) else -1
    card = shown[: closed + 1 + len(FENCE)] if closed >= 0 else ""
    before = "" if picker or not card else f"{card}\n\n"
    content = f"{before}{pressed.text.strip()}"[:MESSAGE_CHARS]
    return {"content": content, "components": rows if pressed.keep else []}
