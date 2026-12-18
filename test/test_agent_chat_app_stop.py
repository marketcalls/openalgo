"""A chat app's bot stopped on its page sends nothing more for the agent, even
for a turn that was still running at the Stop, and the log says why."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from services import whatsapp_bot_service as wbs
from services.agent import media_store, telegram_chat, whatsapp_chat
from services.agent.media_found import MediaRef
from services.telegram_alert_service import telegram_alert_service

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 200
OWNER = "alice"

SENDS: dict[str, Callable[[Any, media_store.Stored], object]] = {
    "text": lambda messenger, _picture: messenger.say("Done."),
    "typing": lambda messenger, _picture: messenger.working(),
    "photo": lambda messenger, picture: messenger.show(picture),
    "document": lambda messenger, picture: messenger.show(picture),
    "approval card": lambda messenger, _picture: messenger.ask("Buy 1 RELIANCE?", "tok", True),
}


@pytest.fixture
def picture(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> media_store.Stored:
    monkeypatch.setattr(media_store, "MEDIA_ROOT", tmp_path / "agent_media")
    kept = media_store.keep(
        [MediaRef("image", "image/png", data=PNG)],
        conversation_id=7,
        describe=lambda _ref: "a chart",
    )
    stored = media_store.stored(7, kept.items[0].id)
    assert stored is not None
    return stored


class BotApi:
    """Telegram's Bot API as the messenger reaches it, and the bot's switch."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.running = True
        self.methods: list[str] = []
        monkeypatch.setattr(telegram_chat, "_bot_token", lambda: "123:abc")
        monkeypatch.setattr(telegram_alert_service, "is_bot_active", lambda: self.running)
        self.client = httpx.Client(transport=httpx.MockTransport(self._answer))

    def _answer(self, request: httpx.Request) -> httpx.Response:
        self.methods.append(request.url.path.rsplit("/", 1)[-1])
        return httpx.Response(200, json={"ok": True})


@pytest.mark.parametrize("path", sorted(SENDS))
def test_telegram_sends_while_its_bot_runs_and_nothing_once_it_is_stopped(
    path: str,
    picture: media_store.Stored,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    if path == "document":
        monkeypatch.setattr(telegram_chat, "PHOTO_BYTES", 10)
    api = BotApi(monkeypatch)
    messenger = telegram_chat.TelegramMessenger("42", api.client)
    send = SENDS[path]

    send(messenger, picture)
    sent_while_running = len(api.methods)
    api.running = False
    with caplog.at_level(logging.WARNING):
        send(messenger, picture)

    assert sent_while_running >= 1
    assert len(api.methods) == sent_while_running
    assert "Telegram bot is stopped" in caplog.text


def test_whatsapp_sends_nothing_while_its_bot_is_stopped(
    picture: media_store.Stored,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    sent: list[tuple[Any, ...]] = []

    class Wars:
        def send(self, *args: Any, **kwargs: Any) -> None:
            sent.append(args)

    monkeypatch.setattr(wbs.whatsapp_bot_service, "_wa", Wars())
    monkeypatch.setattr(wbs.whatsapp_bot_service, "_is_running", False)
    monkeypatch.setattr(whatsapp_chat, "_pairing", lambda: (OWNER, datetime(2026, 12, 8, 9, 0)))
    messenger = whatsapp_chat.WhatsAppMessenger(OWNER)

    with caplog.at_level(logging.WARNING):
        for send in SENDS.values():
            send(messenger, picture)

    assert sent == []
    assert "did not reach WhatsApp" in caplog.text
