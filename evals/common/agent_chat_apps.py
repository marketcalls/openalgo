"""Chat apps for the Agent suites: Telegram and WhatsApp paired to the scratch trader, their sends captured.

Telegram's sends go through an ``httpx.MockTransport`` that records each Bot API
call and answers 200; WhatsApp's go to a recording function in place of the
linked device. A message arrives through the same functions the real bots call,
so the chat bridge, its approvals and its threads are the product's own.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

import httpx

from evals.common.agent_world import USER, AgentWorld

TELEGRAM_ID = "5550001"
TELEGRAM_LABEL = "@evaltrader"
TELEGRAM_TOKEN = "eval-telegram-bot-token"


@dataclass
class Outbox:
    """Everything the bot sent to the chat app, in order."""

    sent: list[dict[str, Any]] = field(default_factory=list)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def add(self, message: dict[str, Any]) -> None:
        with self._lock:
            self.sent.append(message)

    def texts(self) -> list[str]:
        with self._lock:
            return [str(message.get("text", "")) for message in self.sent]

    def buttons(self) -> list[str]:
        """The ``callback_data`` of every button offered, in order."""
        with self._lock:
            return [
                str(button.get("callback_data", ""))
                for message in self.sent
                for row in (message.get("reply_markup") or {}).get("inline_keyboard") or []
                for button in row
            ]

    def wait_for(self, check: Callable[[Outbox], bool], timeout_s: float = 30.0) -> bool:
        """Wait until ``check`` holds on the outbox; True when it did in time."""
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if check(self):
                return True
            time.sleep(0.05)
        return check(self)


@dataclass
class ChatApp:
    """A paired chat app: ``send`` delivers the trader's words, ``press`` answers an offered call."""

    kind: str
    outbox: Outbox
    send: Callable[[str], None]
    press: Callable[[str], str]


def connect_bridge(world: AgentWorld) -> None:
    """Let chat apps start and resume turns in ``world``, as the app does when it starts."""
    import blueprints.agent as agent_routes
    from services.agent import chat_bridge

    chat_bridge.connect(
        world.app, agent_routes.start_channel_turn, agent_routes.start_channel_resume
    )


def _pair(kind: str, external_id: str, chat_id: str, label: str, *, trading: bool) -> None:
    from database import agent_db

    if (
        agent_db.pair_channel(USER, agent_db.ChannelAccount(kind, external_id, chat_id, label))
        is None
    ):
        raise RuntimeError(f"could not pair {kind}")
    agent_db.set_channel_trading(USER, kind, trading)


def _telegram_transport(outbox: Outbox) -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content or b"{}")
        method = request.url.path.rsplit("/", 1)[-1]
        if method == "sendMessage":
            outbox.add(payload)
        return httpx.Response(200, json={"ok": True, "result": {}})

    return httpx.MockTransport(handle)


@contextmanager
def telegram(world: AgentWorld, *, trading: bool = False) -> Iterator[ChatApp]:
    """Telegram paired to the scratch trader in a private chat, with the bot started;
    what the bot sends is kept."""
    from database.telegram_db import get_bot_config, update_bot_config
    from services.agent import telegram_chat

    connect_bridge(world)
    _pair("telegram", TELEGRAM_ID, TELEGRAM_ID, TELEGRAM_LABEL, trading=trading)
    was_active = bool((get_bot_config() or {}).get("is_active"))
    update_bot_config({"is_active": True})
    outbox = Outbox()
    client = httpx.Client(transport=_telegram_transport(outbox))
    saved = (telegram_chat._bot_token, telegram_chat._shared_client)
    telegram_chat._bot_token = lambda: TELEGRAM_TOKEN
    telegram_chat._shared_client = lambda: client  # type: ignore[assignment]
    try:
        yield ChatApp(
            "telegram",
            outbox,
            send=lambda words: telegram_chat.on_message(
                TELEGRAM_ID, TELEGRAM_ID, "private", TELEGRAM_LABEL, words
            ),
            press=lambda data: telegram_chat.button_reply(TELEGRAM_ID, TELEGRAM_ID, data, ""),
        )
    finally:
        telegram_chat._bot_token, telegram_chat._shared_client = saved
        client.close()
        update_bot_config({"is_active": was_active})
        _unpair("telegram")


@contextmanager
def whatsapp(world: AgentWorld, *, trading: bool = False) -> Iterator[ChatApp]:
    """WhatsApp linked by the scratch trader, in their chat with themselves; what the bot sends is kept.

    ``press`` types ``approve`` or ``deny``, the only way WhatsApp answers a call.
    """
    from services.agent import whatsapp_chat

    connect_bridge(world)
    _pair("whatsapp", USER, whatsapp_chat.SELF_CHAT, "", trading=trading)
    outbox = Outbox()
    saved = whatsapp_chat._pairing
    whatsapp_chat._pairing = lambda: (USER, "eval-linked")

    def deliver(text: str) -> bool:
        outbox.add({"text": text})
        return True

    messenger = whatsapp_chat.WhatsAppMessenger(USER, send=deliver)

    def typed(word: str) -> str:
        whatsapp_chat.on_self_chat(USER, word, messenger)
        return word

    try:
        yield ChatApp(
            "whatsapp",
            outbox,
            send=lambda words: whatsapp_chat.on_self_chat(USER, words, messenger),
            press=typed,
        )
    finally:
        whatsapp_chat._pairing = saved
        _unpair("whatsapp")


def _unpair(kind: str) -> None:
    from database import agent_db

    agent_db.unpair_channel(USER, kind)
