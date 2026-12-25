"""Telegram as a chat app the trader talks to their bots from.

The OpenAlgo Telegram bot hands each message and command here from its own
thread. A message goes to :mod:`services.agent.chat_bridge`, which answers it
through :class:`TelegramMessenger`; each command answers with the words to send
back, and never raises.
"""

from __future__ import annotations

import functools
from dataclasses import dataclass

import httpx

from database.agent_db import ChannelAccount
from services.agent import (
    channel_approvals,
    channels,
    chat_bridge,
    chat_markdown,
    media_store,
    usage_report,
)
from utils.db_sessions import session_cleanup
from utils.logging import get_logger

logger = get_logger(__name__)

KIND = "telegram"
API_BASE = "https://api.telegram.org"
MESSAGE_CHARS = 4000
BUTTON_PREFIX = "agent:bot:"
APPROVE_PREFIX = "agent:ok:"
DENY_PREFIX = "agent:no:"
ALWAYS_PREFIX = "agent:always:"
BUILTIN_REF = "builtin"

#: Bot API upload limits: a photo, and any other file a bot sends.
PHOTO_BYTES = 10 * 1024 * 1024
FILE_BYTES = 50 * 1024 * 1024
CAPTION_CHARS = 1024
UPLOAD_TIMEOUT_S = 120.0

PRIVATE_ONLY = "Pair in a private chat with this bot, not in a group."
HOW = (
    "Send /pair and the code from OpenAlgo (Agent, Settings, Chat apps), "
    "such as /pair ABCD-EFGH-JKMN."
)
PAIRED = (
    "Paired with OpenAlgo as {user}. Messages you send here go to your bots. "
    "/unpair ends the pairing."
)
UNPAIRED = "Unpaired. This account no longer reaches your bots."
NEW_CHAT = "Your next message starts a new chat with {bot}."
STOPPED = "Stopped."
NOTHING_RUNS = "Nothing is running."
PICK_BOT = "Which bot do you want to talk to? Your next message starts a new chat with it."
SWITCHED = "Now talking to {bot}. Your next message starts a new chat with it."
NO_SUCH_BOT = "That bot is not there any more. Send /bots to pick again."
NOT_READ = "OpenAlgo could not read this pairing. Try again in a moment."
NOT_DECIDED = "OpenAlgo could not take that answer. Answer it in the chat in OpenAlgo."
NOT_PAIRED = "This account is not paired."
PART_LOST = (
    "Part of this request did not reach you, so it cannot be approved here. "
    "Deny it, or answer it in the chat in OpenAlgo."
)
NOT_UNPAIRED = "OpenAlgo could not unpair this account. Try again in a moment."


def label_of(username: str | None, full_name: str | None, user_id: int) -> str:
    """How the settings page names a Telegram account."""
    if username:
        return f"@{username}"
    return full_name or str(user_id)


def pair_reply(external_id: str, chat_id: str, chat_type: str, label: str, typed: str) -> str:
    """Pair the account that sent ``/pair <code>``, from a private chat only."""
    if chat_type != "private":
        return PRIVATE_ONLY
    if not typed.strip():
        return HOW
    try:
        with session_cleanup():
            result = channels.pair(ChannelAccount(KIND, external_id, chat_id, label), typed)
    except Exception:
        logger.exception("Could not pair a Telegram account")
        return channels.NOT_STORED
    if result.user_id is None:
        return result.refusal or channels.WRONG
    return PAIRED.format(user=result.user_id)


def unpair_reply(external_id: str) -> str:
    """Unpair the account that sent ``/unpair``."""
    try:
        with session_cleanup():
            user_id = channels.unpair_account(KIND, external_id)
    except Exception:
        logger.exception("Could not unpair a Telegram account")
        return NOT_UNPAIRED
    return UNPAIRED if user_id is not None else NOT_PAIRED


@functools.cache
def _shared_client() -> httpx.Client:
    return httpx.Client(timeout=15.0)


def _bot_token() -> str | None:
    from database.telegram_db import get_bot_config

    return (get_bot_config() or {}).get("bot_token") or None


def _stop_pressed() -> bool:
    """Whether Stop was pressed for the bot running in this process, whose stopped
    state is saved only once its thread has ended."""
    from services.telegram_bot_service import telegram_bot_service

    return telegram_bot_service.stopping


class TelegramMessenger:
    """Sends a bot's words to one Telegram chat as plain text, laid out for a phone."""

    def __init__(self, chat_id: str, client: httpx.Client | None = None) -> None:
        self.chat_id = chat_id
        self._client = client or _shared_client()

    @functools.cached_property
    def _token(self) -> str | None:
        return _bot_token()

    def _address(self, method: str, what: str) -> str | None:
        """The Bot API address of ``method``, or None while there is no bot token or the
        bot is stopped, checked at each send so a turn running at the Stop sends
        nothing more."""
        from services.telegram_alert_service import telegram_alert_service

        log = logger.debug if what == "typing" else logger.warning
        if not self._token:
            log("No Telegram bot token, so an agent's %s was not sent", what)
            return None
        if not telegram_alert_service.is_bot_active() or _stop_pressed():
            log("The Telegram bot is stopped, so an agent's %s was not sent", what)
            return None
        return f"{API_BASE}/bot{self._token}/{method}"

    def _call(self, method: str, payload: dict, what: str = "reply") -> bool:
        """Whether Telegram took the call."""
        address = self._address(method, what)
        if address is None:
            return False
        response = self._client.post(address, json=payload)
        if response.status_code != 200:
            logger.warning("Telegram %s answered %s", method, response.status_code)
            return False
        return True

    def _upload(self, method: str, field: str, media: media_store.Stored) -> bool:
        """Whether Telegram took the file, sent as a multipart upload."""
        address = self._address(method, "media")
        if address is None:
            return False
        data = {"chat_id": self.chat_id, "caption": media.alt[:CAPTION_CHARS]}
        try:
            with media.path.open("rb") as handle:
                response = self._client.post(
                    address,
                    data=data,
                    files={field: (media.path.name, handle, media.mime)},
                    timeout=UPLOAD_TIMEOUT_S,
                )
        except (OSError, httpx.HTTPError) as exc:
            logger.warning("Telegram %s failed: %s", method, type(exc).__name__)
            return False
        if response.status_code != 200:
            logger.warning("Telegram %s answered %s", method, response.status_code)
            return False
        return True

    def say(self, text: str) -> None:
        for piece in chat_markdown.messages(text, MESSAGE_CHARS, chat_markdown.PLAIN):
            self._call("sendMessage", {"chat_id": self.chat_id, "text": piece})

    def show(self, media: media_store.Stored) -> bool:
        """A photo, animation, video or audio clip; a photo Telegram refuses goes as a file."""
        try:
            size = media.path.stat().st_size
        except OSError:
            return False
        if size > FILE_BYTES:
            return False
        if media.mime == "image/gif":
            return self._upload("sendAnimation", "animation", media)
        if media.kind == "image":
            if size <= PHOTO_BYTES and self._upload("sendPhoto", "photo", media):
                return True
            return self._upload("sendDocument", "document", media)
        if media.kind == "video":
            return self._upload("sendVideo", "video", media)
        return self._upload("sendAudio", "audio", media)

    def working(self) -> None:
        self._call("sendChatAction", {"chat_id": self.chat_id, "action": "typing"}, "typing")

    def ask(self, text: str, token: str, can_approve: bool, can_save: bool = False) -> None:
        approve = {"text": "Approve once", "callback_data": f"{APPROVE_PREFIX}{token}"}
        if not can_save:
            approve["text"] = "Approve"
        always = {"text": "Always allow", "callback_data": f"{ALWAYS_PREFIX}{token}"}
        deny = {"text": "Deny", "callback_data": f"{DENY_PREFIX}{token}"}
        *before, last = chat_markdown.pieces(text, MESSAGE_CHARS) or [""]
        card = "approval card"
        for piece in before:
            if not self._call("sendMessage", {"chat_id": self.chat_id, "text": piece}, card):
                last, can_approve = PART_LOST, False
                break
        self._call(
            "sendMessage",
            {
                "chat_id": self.chat_id,
                "text": last,
                "reply_markup": {
                    "inline_keyboard": [_buttons(approve, always, deny, can_approve, can_save)]
                },
            },
            card,
        )


def _buttons(
    approve: dict, always: dict, deny: dict, can_approve: bool, can_save: bool
) -> list[dict]:
    if not can_approve:
        return [deny]
    return [approve, always, deny] if can_save else [approve, deny]


def on_message(external_id: str, chat_id: str, chat_type: str, label: str, words: str) -> None:
    """Hand a private chat's message to the bridge; groups and blank messages are ignored."""
    if chat_type != "private" or not words.strip():
        return
    account = ChannelAccount(KIND, external_id, chat_id, label)
    chat_bridge.take(account, words, TelegramMessenger(chat_id))


def _link(external_id: str, chat_id: str) -> dict | None:
    from database import agent_db

    return agent_db.channel_link(KIND, external_id, chat_id)


def new_chat_reply(external_id: str, chat_id: str) -> str:
    """``/new``: the pairing's next message opens a new chat."""
    try:
        with session_cleanup():
            link = _link(external_id, chat_id)
            if link is None:
                return NOT_PAIRED
            return NEW_CHAT.format(bot=chat_bridge.new_chat(link))
    except Exception:
        logger.exception("Could not start a new chat from Telegram")
        return NOT_READ


def stop_reply(external_id: str, chat_id: str) -> str:
    """``/stop``: stop the turn running in the pairing's chat."""
    try:
        with session_cleanup():
            link = _link(external_id, chat_id)
            if link is None:
                return NOT_PAIRED
            return STOPPED if chat_bridge.stop_turn(link) else NOTHING_RUNS
    except Exception:
        logger.exception("Could not stop a turn from Telegram")
        return NOT_READ


def usage_reply(external_id: str, chat_id: str) -> str:
    """``/usage``: this week's agent usage, by source and by bot."""
    try:
        with session_cleanup():
            link = _link(external_id, chat_id)
            if link is None:
                return NOT_PAIRED
            return usage_report.report_for(str(link["user_id"]))
    except Exception:
        logger.exception("Could not report the agent usage to Telegram")
        return NOT_READ


@dataclass(frozen=True)
class BotButtons:
    """``/bots``: the words, and one button per bot as ``(label, callback data)``."""

    text: str
    buttons: tuple[tuple[str, str], ...] = ()


def bots_reply(external_id: str, chat_id: str) -> BotButtons:
    """``/bots``: the bots the trader can talk to, one button each."""
    try:
        with session_cleanup():
            link = _link(external_id, chat_id)
            if link is None:
                return BotButtons(NOT_PAIRED)
            choices = chat_bridge.bot_choices(str(link["user_id"]))
    except Exception:
        logger.exception("Could not list the bots for Telegram")
        return BotButtons(NOT_READ)
    return BotButtons(
        PICK_BOT,
        tuple(
            (
                choice.name,
                f"{BUTTON_PREFIX}{BUILTIN_REF if choice.bot_id is None else choice.bot_id}",
            )
            for choice in choices
        ),
    )


def button_reply(external_id: str, chat_id: str, data: str, shown: str) -> str:
    """A pressed button of the agent's: the text to show in place of its message."""
    if data.startswith(BUTTON_PREFIX):
        return switch_reply(external_id, chat_id, data)
    if data.startswith((APPROVE_PREFIX, DENY_PREFIX, ALWAYS_PREFIX)):
        return f"{shown}\n\n{decide_reply(external_id, chat_id, data)}".strip()
    return shown


def buttons_open(data: str) -> bool:
    """Whether the Approve and Deny of a pressed message may be pressed again: a press that
    failed for a passing reason keeps them."""
    if not data.startswith((APPROVE_PREFIX, DENY_PREFIX)):
        return False
    token = data.removeprefix(APPROVE_PREFIX).removeprefix(DENY_PREFIX)
    return channel_approvals.is_held(token)


def decide_reply(external_id: str, chat_id: str, data: str) -> str:
    """An Approve, Always allow or Deny press: answer the call it names."""
    remember = data.startswith(ALWAYS_PREFIX)
    approve = remember or data.startswith(APPROVE_PREFIX)
    prefix = ALWAYS_PREFIX if remember else APPROVE_PREFIX if approve else DENY_PREFIX
    token = data.removeprefix(prefix)
    try:
        with session_cleanup():
            link = _link(external_id, chat_id)
            if link is None:
                return NOT_PAIRED
            sender = TelegramMessenger(chat_id)
            if remember:
                return chat_bridge.decide(link, token, True, sender, remember=True)
            return chat_bridge.decide(link, token, approve, sender)
    except Exception:
        logger.exception("Could not take an approval from Telegram")
        return NOT_DECIDED


def switch_reply(external_id: str, chat_id: str, data: str) -> str:
    """A ``/bots`` button press: talk to that bot from the next message."""
    ref = data.removeprefix(BUTTON_PREFIX)
    if ref != BUILTIN_REF and not ref.isdigit():
        return NO_SUCH_BOT
    bot_id = None if ref == BUILTIN_REF else int(ref)
    try:
        with session_cleanup():
            link = _link(external_id, chat_id)
            if link is None:
                return NOT_PAIRED
            name = chat_bridge.switch_bot(link, bot_id)
    except Exception:
        logger.exception("Could not switch bots from Telegram")
        return NOT_READ
    return NO_SUCH_BOT if name is None else SWITCHED.format(bot=name)
