"""WhatsApp as a chat app: the trader talks to their bots in their chat with themselves.

OpenAlgo's WhatsApp bot is a device linked to the trader's own account, so it
sees every chat they write in. Only their chat with themselves ("Message
yourself") reaches the agent: :mod:`services.whatsapp_bot_service` decides
that, and hands each of its messages here. No code pairs it: the OpenAlgo user
who linked the device turns it on from the Agent's settings, so the pairing's
account is that user. Approve and Deny are typed, since a linked device sends
no buttons.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from database import agent_db, whatsapp_db
from database.agent_db import ChannelAccount
from services.agent import (
    channel_approvals,
    chat_bridge,
    chat_markdown,
    media_store,
    usage_report,
)
from utils.logging import get_logger

logger = get_logger(__name__)

KIND = "whatsapp"
SELF_CHAT = "self"
MESSAGE_CHARS = 3500
COMMANDS = frozenset({"new", "stop", "bots", "bot", "usage"})
APPROVE = "approve"
DENY = "deny"
ALWAYS = "always"

REPLY_EITHER = "Reply approve or deny."
REPLY_ANY = "Reply approve to run it once, always to always allow this exact command, or deny."
REPLY_DENY = "Reply deny."
CANNOT_APPROVE = (
    "That one cannot be approved from WhatsApp. Reply deny, or answer it in the chat in OpenAlgo."
)
CANNOT_SAVE = "That one cannot be saved. Reply approve to run it once, or deny."
PART_LOST = (
    "Part of this request did not reach you, so it cannot be approved from WhatsApp. "
    "Reply deny, or answer it in the chat in OpenAlgo."
)
NOT_ON = "Your bots are not on WhatsApp. Turn them on in OpenAlgo: Agent, Settings, Chat apps."
NEW_CHAT = "Your next message starts a new chat with {bot}."
STOPPED = "Stopped."
NOTHING_RUNS = "Nothing is running."
PICK_BOT = (
    "Send /bot and a number to talk to that bot. Your next message starts a new chat with it."
)
SWITCHED = "Now talking to {bot}. Your next message starts a new chat with it."
NO_SUCH_BOT = "There is no bot {number}. Send /bots for the list."
HOW_TO_PICK = "Send /bot and a number from /bots, such as /bot 2."
NOT_READ = "OpenAlgo could not read your bots. Try again in a moment."
NOT_DECIDED = "OpenAlgo could not take that answer. Answer it in the chat in OpenAlgo."


def label_of(phone: str | None) -> str:
    """How the settings page names the linked WhatsApp account."""
    return f"+{phone}" if phone else "Your WhatsApp"


def account_of(owner: str) -> ChannelAccount:
    """The pairing of the OpenAlgo user who linked WhatsApp, in their chat with themselves."""
    return ChannelAccount(KIND, owner, SELF_CHAT, "")


@dataclass(frozen=True)
class _Offer:
    token: str
    can_approve: bool
    can_save: bool = False


_offers_lock = threading.Lock()
_offers: dict[str, _Offer] = {}


def _hold_offer(owner: str, offer: _Offer) -> None:
    with _offers_lock:
        _offers[owner] = offer


def _take_offer(owner: str) -> _Offer | None:
    with _offers_lock:
        return _offers.pop(owner, None)


def _keep_offer(owner: str, offer: _Offer) -> None:
    """Hold ``offer`` again, unless a newer one came meanwhile."""
    with _offers_lock:
        _offers.setdefault(owner, offer)


def _allow_approve(owner: str, token: str, can_save: bool = False) -> None:
    """Let a typed approve answer the offer of ``token``, unless a newer one came meanwhile."""
    with _offers_lock:
        held = _offers.get(owner)
        if held is not None and held.token == token:
            _offers[owner] = _Offer(token, can_approve=True, can_save=can_save)


def _pairing() -> tuple[str | None, Any]:
    """Who linked the WhatsApp device and when; a new link differs, even by the same trader."""
    config = whatsapp_db.get_bot_config()
    return config.get("owner_username"), config.get("paired_at")


def _send_to_self(text: str) -> bool:
    """Whether WhatsApp took ``text``."""
    from services.whatsapp_bot_service import whatsapp_bot_service

    report = whatsapp_bot_service.send_sync(None, text)
    if report.get("failed"):
        logger.warning("An agent reply did not reach WhatsApp: %s", report["failed"])
        return False
    return True


def _send_file_to_self(media: media_store.Stored) -> bool:
    """Whether WhatsApp took the file: an image as an image, anything else as a document."""
    from services.whatsapp_bot_service import whatsapp_bot_service

    path = str(media.path)
    if media.kind == "image":
        report = whatsapp_bot_service.send_sync(None, image=path, caption=media.alt)
    else:
        report = whatsapp_bot_service.send_sync(
            None, document=path, caption=media.alt, filename=media.path.name
        )
    if report.get("failed"):
        logger.warning("An agent's %s did not reach WhatsApp: %s", media.kind, report["failed"])
        return False
    return True


class WhatsAppMessenger:
    """Sends a bot's words to the trader's chat with themselves, in WhatsApp's own formatting.

    The latest call it offers is the one a typed approve or deny answers.

    SECURITY: it sends only while the device is linked as it was when the
    messenger was made. A send resolves to whoever's device is linked now, so
    a turn still running after the device was linked again, by anyone, says
    nothing more there.
    """

    def __init__(
        self,
        owner: str,
        send: Callable[[str], bool] = _send_to_self,
        send_file: Callable[[media_store.Stored], bool] = _send_file_to_self,
    ) -> None:
        self.owner = owner
        self._send = send
        self._send_file = send_file
        self._linked = _pairing()

    def _still_linked(self) -> bool:
        current = _pairing()
        if current != self._linked or current[0] != self.owner:
            logger.warning("WhatsApp was linked again during a turn; its reply was not sent")
            return False
        return True

    def _deliver(self, text: str) -> bool:
        return self._still_linked() and self._send(text)

    def say(self, text: str) -> None:
        for piece in chat_markdown.messages(text, MESSAGE_CHARS, chat_markdown.WHATSAPP):
            self._deliver(piece)

    def working(self) -> None:
        """A linked device shows no typing, so the bot's answer is the only sign of it."""

    def show(self, media: media_store.Stored) -> bool:
        """An image as an image; a video or audio clip as a document, which WhatsApp's
        linked-device library sends where it sends no video."""
        return self._still_linked() and self._send_file(media)

    def ask(self, text: str, token: str, can_approve: bool, can_save: bool = False) -> None:
        """Offer a call, approvable only once every part of it reached WhatsApp.

        SECURITY: the offer is held deny-only while its last part is sent, so a
        typed approve never answers a call whose words did not all arrive.
        """
        can_save = can_save and can_approve
        reply = REPLY_ANY if can_save else REPLY_EITHER if can_approve else REPLY_DENY
        *before, last = chat_markdown.pieces(f"{text}\n\n{reply}", MESSAGE_CHARS) or [reply]
        if not all(self._deliver(piece) for piece in before):
            last, can_approve = PART_LOST, False
        _hold_offer(self.owner, _Offer(token, can_approve=False))
        if self._deliver(last) and can_approve:
            _allow_approve(self.owner, token, can_save)


def is_command(text: str) -> bool:
    """Whether ``text`` is one of the agent's own commands, such as ``/bots``."""
    words = text.split()
    return bool(words) and words[0].startswith("/") and words[0][1:].lower() in COMMANDS


def _decision(text: str) -> bool | None:
    word = text.strip().lower().rstrip(".!")
    if word in (APPROVE, ALWAYS):
        return True
    if word == DENY:
        return False
    return None


def on_self_chat(owner: str, text: str, messenger: WhatsAppMessenger | None = None) -> None:
    """Take a message the trader sent themselves: a command, an answer, or words for their bot.

    Called on the WhatsApp bot's own thread, so the work runs inside the web
    app on a thread of its own. Without a pairing only a command is answered,
    since the chat with oneself is often a notebook.
    """
    messenger = messenger or WhatsAppMessenger(owner)
    if is_command(text):
        chat_bridge.run_in_app(lambda: _command(owner, text, messenger), "AgentChat-whatsapp")
        return
    approve = _decision(text)
    offer = None if approve is None else _take_offer(owner)
    if approve is None or offer is None:
        chat_bridge.run_in_app(
            lambda: chat_bridge.answer(account_of(owner), text, messenger), "AgentChat-whatsapp"
        )
        return
    remember = text.strip().lower().rstrip(".!") == ALWAYS
    if (approve and not offer.can_approve) or (remember and not offer.can_save):
        _keep_offer(owner, offer)
        messenger.say(CANNOT_APPROVE if not offer.can_approve else CANNOT_SAVE)
        return
    chat_bridge.run_in_app(
        lambda: _decide(owner, offer, approve, messenger, remember), "AgentChatDecide"
    )


def _link(owner: str) -> dict | None:
    return agent_db.channel_link(KIND, owner, SELF_CHAT)


def _decide(
    owner: str, offer: _Offer, approve: bool, messenger: WhatsAppMessenger, remember: bool = False
) -> None:
    try:
        link = _link(owner)
        if link is None:
            return
        said = (
            chat_bridge.decide(link, offer.token, True, messenger, remember=True)
            if remember
            else chat_bridge.decide(link, offer.token, approve, messenger)
        )
    except Exception:
        logger.exception("Could not take an approval from WhatsApp")
        said = NOT_DECIDED
    if channel_approvals.is_held(offer.token):
        _keep_offer(owner, offer)
    messenger.say(said)


def _command(owner: str, text: str, messenger: WhatsAppMessenger) -> None:
    try:
        link = _link(owner)
        said = NOT_ON if link is None else command_reply(link, text)
    except Exception:
        logger.exception("Could not answer an agent command from WhatsApp")
        said = NOT_READ
    messenger.say(said)


def command_reply(link: dict, text: str) -> str:
    """What ``/new``, ``/stop``, ``/bots``, ``/bot N`` or ``/usage`` does for the pairing,
    as words."""
    name, *args = text.split()
    name = name[1:].lower()
    if name == "usage":
        return usage_report.report_for(str(link["user_id"]))
    if name == "new":
        return NEW_CHAT.format(bot=chat_bridge.new_chat(link))
    if name == "stop":
        return STOPPED if chat_bridge.stop_turn(link) else NOTHING_RUNS
    choices = chat_bridge.bot_choices(str(link["user_id"]))
    if name == "bots":
        listed = "\n".join(f"{n}. {choice.name}" for n, choice in enumerate(choices, start=1))
        return f"{listed}\n\n{PICK_BOT}"
    if not args or not args[0].isdigit():
        return HOW_TO_PICK
    number = int(args[0])
    if not 1 <= number <= len(choices):
        return NO_SUCH_BOT.format(number=number)
    switched = chat_bridge.switch_bot(link, choices[number - 1].bot_id)
    return NO_SUCH_BOT.format(number=number) if switched is None else SWITCHED.format(bot=switched)


def _reset_for_tests() -> None:
    with _offers_lock:
        _offers.clear()
