"""Slack as a chat app the trader talks to their bots from, in a direct message with the app.

Slack's Socket Mode connection (:mod:`services.agent.slack_socket`) hands each
event here, as the web app's own code. A direct message from the paired member
goes to :mod:`services.agent.chat_bridge`, answered through
:class:`SlackMessenger`; a command (:mod:`services.agent.chat_app_commands`),
typed in the direct message or sent as ``/openalgo <command>``, is answered with
its words. A call waiting on the trader comes with Block Kit buttons, which the
same connection brings back as an action.

Messages in channels, from other members, from bots (this one included) and
edits are ignored, so nothing anyone else writes reaches a bot or answers one
of its calls.

SECURITY: the bot token goes only in the ``Authorization`` header of a request
to Slack's own API, and is never logged. Every text sent has Slack's control
characters escaped, so nothing the bot repeats can ping a channel or hide a link,
and with link and media previews off, so Slack fetches no address a bot writes:
a fetch would hand whoever runs that address whatever its link holds.
"""

from __future__ import annotations

import functools
import re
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
from services.alerts.channels.slack import escape
from utils.logging import get_logger

logger = get_logger(__name__)

KIND = chat_app_store.SLACK
API_BASE = "https://slack.com/api"
RESPONSE_HOST = "https://hooks.slack.com/"
SLASH_COMMAND = "/openalgo"
#: Slack cuts a message's text at 40,000 characters; this leaves room to spare.
MESSAGE_CHARS = 39_000
#: Slack's limits on a message with blocks: the text of one section, and blocks in all.
SECTION_CHARS = 3000
BLOCKS_PER_MESSAGE = 50
FILE_BYTES = 50 * 1024 * 1024
UPLOAD_TIMEOUT_S = 120.0
ALT_CHARS = 1000
#: Methods that ignore a JSON body.
FORM_METHODS = frozenset({"files.getUploadURLExternal", "users.info"})
NO_PREVIEWS = {"unfurl_links": False, "unfurl_media": False}
#: What Slack turns into another character, in plain text too.
_ENTITY = re.compile(r"&(?=(?:amp|lt|gt);)")
NOTIFY = "Your bot asks you to approve a call."

#: The section that says what a press did, replaced by the next press.
SAID_BLOCK = "agent_said"
PART_LOST = (
    "Part of this request did not reach you, so it cannot be approved here. "
    "Deny it, or answer it in the chat in OpenAlgo."
)
APP_TOKEN_REFUSED = (
    "Slack did not accept the app-level token. Make a new one under Basic Information, "
    "App-Level Tokens, with the connections:write scope, and turn on Socket Mode."
)
BOT_TOKEN_REFUSED = (
    "Slack did not accept the bot token. Install the app to your workspace, then copy the "
    "Bot User OAuth Token from OAuth and Permissions."
)
NOT_RECORDED = (
    "OpenAlgo could not record this message, so nothing was done with it. Send it again in a "
    "moment."
)
NOT_REACHED = (
    "OpenAlgo could not reach Slack. Check this server's internet connection and try again."
)
SLASH_PAIR = "Send pair and the code in your direct message with this app, not as a slash command."


@functools.cache
def _shared_client() -> httpx.Client:
    return httpx.Client(timeout=15.0)


def _connection_active() -> bool:
    from services.agent import chat_app_service

    return chat_app_service.active(KIND)


def unescaped(text: str) -> str:
    """A message's words as typed: Slack sends ``&``, ``<`` and ``>`` escaped."""
    return text.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")


class SlackApi:
    """Calls to Slack's Web API with one token; each answers its reply, or None when refused."""

    def __init__(self, token: str | None, client: httpx.Client | None = None) -> None:
        self._token = token
        self._client = client or _shared_client()

    def call(self, method: str, payload: Mapping[str, Any]) -> dict[str, Any] | None:
        """Slack's answer to ``method``, or None when it did not take the call."""
        if not self._token:
            logger.warning("No Slack token, so %s was not called", method)
            return None
        try:
            url = f"{API_BASE}/{method}"
            headers = {"Authorization": f"Bearer {self._token}"}
            if method in FORM_METHODS:
                response = self._client.post(url, data=dict(payload), headers=headers)
            else:
                response = self._client.post(url, json=dict(payload), headers=headers)
            body = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("Slack %s failed: %s", method, type(exc).__name__)
            return None
        if response.status_code != 200 or not isinstance(body, dict) or body.get("ok") is not True:
            error = body.get("error") if isinstance(body, dict) else None
            logger.warning("Slack %s answered %s", method, error or response.status_code)
            return None
        return body


def verify(
    app_token: str, bot_token: str, client: httpx.Client | None = None
) -> chat_app_store.Identity | str:
    """The bot both tokens belong to, or why Slack refused them, for the trader."""
    try:
        bot = _shared_or(client).post(
            f"{API_BASE}/auth.test", headers={"Authorization": f"Bearer {bot_token}"}
        )
        app = _shared_or(client).post(
            f"{API_BASE}/apps.connections.open", headers={"Authorization": f"Bearer {app_token}"}
        )
        bot_body, app_body = bot.json(), app.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("Could not check the Slack tokens: %s", type(exc).__name__)
        return NOT_REACHED
    if not isinstance(bot_body, dict) or bot_body.get("ok") is not True:
        return BOT_TOKEN_REFUSED
    if not isinstance(app_body, dict) or app_body.get("ok") is not True:
        return APP_TOKEN_REFUSED
    return chat_app_store.Identity(
        bot_user_id=str(bot_body.get("user_id") or ""),
        bot_name=str(bot_body.get("user") or "OpenAlgo"),
        workspace=str(bot_body.get("team") or ""),
    )


def _shared_or(client: httpx.Client | None) -> httpx.Client:
    return client or _shared_client()


def _section(text: str) -> dict[str, Any]:
    return {"type": "section", "text": {"type": "plain_text", "text": text, "emoji": False}}


def _card_section(text: str) -> dict[str, Any]:
    """A section Slack shows whole, never folded behind a "See more"."""
    return {**_section(text), "expand": True}


def _button(label: str, action_id: str, value: str, style: str | None = None) -> dict[str, Any]:
    button: dict[str, Any] = {
        "type": "button",
        "text": {"type": "plain_text", "text": label[:75], "emoji": False},
        "action_id": action_id,
        "value": value,
    }
    if style:
        button["style"] = style
    return button


def approval_buttons(token: str, can_approve: bool, can_save: bool) -> dict[str, Any]:
    """The actions block of a call waiting on the trader: Deny, and Approve when it may be."""
    deny = _button("Deny", "agent_no", f"{chat_app_commands.DENY_PREFIX}{token}", "danger")
    if not can_approve:
        return {"type": "actions", "block_id": "agent_approval", "elements": [deny]}
    approve = _button(
        "Approve once" if can_save else "Approve",
        "agent_ok",
        f"{chat_app_commands.APPROVE_PREFIX}{token}",
        "primary",
    )
    always = _button("Always allow", "agent_always", f"{chat_app_commands.ALWAYS_PREFIX}{token}")
    elements = [approve, always, deny] if can_save else [approve, deny]
    return {"type": "actions", "block_id": "agent_approval", "elements": elements}


def bot_blocks(reply: Reply) -> list[dict[str, Any]]:
    """A ``bots`` reply as blocks: its words, then a button for each bot."""
    blocks: list[dict[str, Any]] = [
        _section(piece) for piece in chat_markdown.pieces(reply.text, SECTION_CHARS)
    ]
    if reply.bots:
        blocks.append(
            {
                "type": "actions",
                "block_id": "agent_bots",
                "elements": [
                    _button(bot.label, f"agent_bot_{n}", bot.data)
                    for n, bot in enumerate(reply.bots)
                ],
            }
        )
    return blocks


class SlackMessenger:
    """Sends a bot's words to one Slack direct message, in Slack's own formatting.

    Each send checks the connection is still on, so a turn still running after
    Disconnect says nothing more. A bot's words are for one ``account``: each
    send checks it is still paired too, since unpairing leaves the connection on.
    """

    def __init__(
        self,
        channel: str,
        client: httpx.Client | None = None,
        *,
        account: ChannelAccount | None = None,
    ) -> None:
        self.channel = channel
        self._account = account
        self._client = client or _shared_client()

    @functools.cached_property
    def _api(self) -> SlackApi:
        return SlackApi(chat_app_store.token(KIND, chat_app_store.BOT_TOKEN), self._client)

    def _may_send(self, what: str) -> bool:
        if not _connection_active():
            logger.warning("Slack is disconnected, so an agent's %s was not sent", what)
            return False
        if self._account is not None and not channels.still_paired(self._account):
            logger.warning("A Slack pairing ended, so an agent's %s was not sent", what)
            return False
        return True

    def _post(self, method: str, payload: Mapping[str, Any]) -> dict[str, Any] | None:
        return self._api.call(method, payload) if self._may_send(method) else None

    def update(self, ts: str, text: str, blocks: list[dict[str, Any]]) -> bool:
        """Whether Slack replaced the message sent at ``ts`` with ``text`` and ``blocks``."""
        payload = {"channel": self.channel, "ts": ts, "text": escape(text), "blocks": blocks}
        return self._post("chat.update", payload) is not None

    def post(self, text: str, blocks: list[dict[str, Any]] | None = None) -> bool:
        """Whether Slack took one message: ``text`` escaped, and its ``blocks`` if any."""
        payload: dict[str, Any] = {"channel": self.channel, "text": escape(text), **NO_PREVIEWS}
        if blocks:
            payload["blocks"] = blocks
        return self._post("chat.postMessage", payload) is not None

    def say(self, text: str) -> None:
        for piece in chat_markdown.messages(text, MESSAGE_CHARS, chat_markdown.SLACK):
            self.post(piece)

    def working(self) -> None:
        """Slack shows no typing for an app's bot, so the answer is the only sign of it."""

    def show(self, media: media_store.Stored) -> bool:
        """One file, uploaded to Slack and shared in the direct message, then its description.

        The description is a message of its own: Slack takes no setting for previews of links in
        a file's comment.
        """
        try:
            data = media.path.read_bytes()
        except OSError:
            return False
        if len(data) > FILE_BYTES:
            return False
        slot = self._post(
            "files.getUploadURLExternal",
            {
                "filename": media.path.name,
                "length": len(data),
                "alt_txt": media.alt[:ALT_CHARS],
            },
        )
        if slot is None or not str(slot.get("upload_url") or "").startswith("https://"):
            return False
        if not self._may_send("file"):
            return False
        try:
            uploaded = self._client.post(
                str(slot["upload_url"]),
                files={"file": (media.path.name, data, media.mime)},
                timeout=UPLOAD_TIMEOUT_S,
            )
        except httpx.HTTPError as exc:
            logger.warning("A Slack upload failed: %s", type(exc).__name__)
            return False
        if uploaded.status_code != 200:
            return False
        shared = self._post(
            "files.completeUploadExternal",
            {
                "files": [{"id": slot.get("file_id"), "title": media.path.name}],
                "channel_id": self.channel,
            },
        )
        if shared is None:
            return False
        if media.alt.strip():
            self.post(media.alt)
        return True

    def ask(self, text: str, token: str, can_approve: bool, can_save: bool = False) -> None:
        """Send all of ``text`` as sections, the buttons under the last; a part that did not
        arrive leaves Deny alone."""
        shown = card_text.visible(text, _ENTITY)
        sections = [_card_section(piece) for piece in card_text.parts(shown, SECTION_CHARS)]
        per_message = BLOCKS_PER_MESSAGE - 1
        groups = [sections[i : i + per_message] for i in range(0, len(sections), per_message)]
        *before, last = groups or [[_section(NOTIFY)]]
        for group in before:
            if not self.post(NOTIFY, group):
                last, can_approve = [_section(PART_LOST)], False
                break
        self.post(NOTIFY, [*last, approval_buttons(token, can_approve, can_save)])


def _account(user: str, channel: str, label: str = "") -> ChannelAccount:
    return ChannelAccount(KIND, user, channel, label or user)


def _label(user: str, client: httpx.Client | None = None) -> str:
    """The member's name as the settings page shows it; their id when Slack does not say."""
    api = SlackApi(chat_app_store.token(KIND, chat_app_store.BOT_TOKEN), client)
    found = api.call("users.info", {"user": user})
    member = (found or {}).get("user")
    if not isinstance(member, dict):
        return user
    profile = object_at(member, "profile")
    name = profile.get("display_name") or profile.get("real_name") or member.get("name")
    return f"@{name}" if name else user


def on_event(event: Mapping[str, Any], bot_user_id: str = "", event_id: str = "") -> None:
    """One Events API event: a direct message from a member, or nothing.

    Only a new message in a direct message with the app counts: an edit, a
    channel message, and anything a bot or this app sent are ignored. So are the
    words of a member who is not paired, and an event acted on before: Slack
    sends one again when its acknowledgement was lost, also after a restart.
    """
    if event.get("type") != "message" or event.get("channel_type") != "im":
        return
    if event.get("subtype") or event.get("bot_id") or event.get("app_id"):
        return
    user, channel = str(event.get("user") or ""), str(event.get("channel") or "")
    words = unescaped(str(event.get("text") or ""))
    if not user or not channel or user == bot_user_id or not words.strip():
        return
    messenger = SlackMessenger(channel)
    command = chat_app_commands.parse(words)
    if agent_db.channel_link(KIND, user, channel) is not None:
        mine = chat_app_store.claim_event(KIND, event_id)
        if mine is None:
            messenger.say(NOT_RECORDED)
        if not mine:
            return
    elif command is None:
        return
    if command is None:
        account = _account(user, channel)
        chat_bridge.take(account, words, SlackMessenger(channel, account=account))
        return
    label = _label(user) if command.name == "pair" else ""
    reply = chat_app_commands.reply(_account(user, channel, label), command, private=True)
    messenger.post(reply.text, bot_blocks(reply) if reply.bots else None)


def on_command(payload: Mapping[str, Any]) -> None:
    """``/openalgo <command>``: answered to the member alone, through the command's reply address."""
    if payload.get("command") != SLASH_COMMAND:
        return
    user, channel = str(payload.get("user_id") or ""), str(payload.get("channel_id") or "")
    command = chat_app_commands.parse(str(payload.get("text") or "")) or Command("help")
    if command.name == "pair":
        reply = Reply(SLASH_PAIR)
    else:
        reply = chat_app_commands.reply(_account(user, channel), command, private=False)
    _respond(
        str(payload.get("response_url") or ""),
        reply.text,
        bot_blocks(reply) if reply.bots else None,
    )


def _respond(url: str, text: str, blocks: list[dict[str, Any]] | None = None) -> bool:
    """Answer through a reply address Slack gave, seen by the member alone."""
    if not url.startswith(RESPONSE_HOST) or not _connection_active():
        return False
    body: dict[str, Any] = {
        "response_type": "ephemeral",
        "replace_original": False,
        "text": escape(text),
        **NO_PREVIEWS,
    }
    if blocks:
        body["blocks"] = blocks
    try:
        response = _shared_client().post(url, json=body)
    except httpx.HTTPError as exc:
        logger.warning("A Slack reply failed: %s", type(exc).__name__)
        return False
    return response.status_code == 200


def on_action(payload: Mapping[str, Any]) -> None:
    """A pressed button: Approve, Always allow or Deny on a call, or a bot to talk to."""
    if payload.get("type") != "block_actions":
        return
    actions = list_at(payload, "actions")
    user, channel = object_at(payload, "user"), object_at(payload, "channel")
    message = object_at(payload, "message")
    if not actions or not isinstance(actions[0], dict):
        return
    user_id, channel_id = str(user.get("id") or ""), str(channel.get("id") or "")
    account = _account(user_id, channel_id)
    messenger = SlackMessenger(channel_id, account=account)
    pressed = chat_app_commands.press(account, str(actions[0].get("value") or ""), messenger)
    if not pressed.edit:
        _respond(str(payload.get("response_url") or ""), pressed.text)
        return
    _edit(messenger, str(message.get("ts") or ""), message.get("blocks"), pressed)


def _edit(messenger: SlackMessenger, ts: str, blocks: Any, pressed: Pressed) -> None:
    """Show what a press did in place of the pressed message's buttons, keeping them when
    the press may be tried again."""
    kept = [
        block
        for block in blocks or []
        if isinstance(block, dict)
        and block.get("type") != "actions"
        and block.get("block_id") != SAID_BLOCK
    ]
    buttons = [
        block
        for block in blocks or []
        if isinstance(block, dict) and block.get("type") == "actions"
    ]
    is_bots = any(block.get("block_id") == "agent_bots" for block in buttons)
    shown = [] if is_bots else kept
    said = {**_section(pressed.text[:SECTION_CHARS]), "block_id": SAID_BLOCK}
    after = [*shown, said]
    if pressed.keep:
        after.extend(buttons)
    if not ts or not messenger.update(ts, pressed.text, after):
        messenger.post(pressed.text)
