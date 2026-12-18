"""A chat app's bot stopped on its page sends nothing more for the agent, even
for a turn that was still running at the Stop, and the log says why."""

from __future__ import annotations

import json
import logging
import queue
from collections.abc import Callable, Iterator
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from services import whatsapp_bot_service as wbs
from services.agent import chat_bridge, media_store, telegram_chat, whatsapp_chat
from services.agent.media_found import MediaRef
from services.telegram_alert_service import telegram_alert_service
from services.telegram_bot_service import telegram_bot_service
from utils import real_threading

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 200
OWNER = "alice"

SENDS: dict[str, tuple[str, Callable[[Any, media_store.Stored], object]]] = {
    "text": ("sendMessage", lambda messenger, _picture: messenger.say("Done.")),
    "typing": ("sendChatAction", lambda messenger, _picture: messenger.working()),
    "photo": ("sendPhoto", lambda messenger, picture: messenger.show(picture)),
    "document": ("sendDocument", lambda messenger, picture: messenger.show(picture)),
    "approval card": (
        "sendMessage",
        lambda messenger, _picture: messenger.ask("Buy 1 RELIANCE?", "tok", True),
    ),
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
        self.saved_running = True
        self.requests: list[httpx.Request] = []
        self.stop_after: int | None = None
        self._monkeypatch = monkeypatch
        monkeypatch.setattr(telegram_chat, "_bot_token", lambda: "123:abc")
        monkeypatch.setattr(telegram_alert_service, "is_bot_active", lambda: self.saved_running)
        monkeypatch.setattr(telegram_bot_service, "_gen_stop", real_threading.Event())
        self.client = httpx.Client(transport=httpx.MockTransport(self._answer))

    @property
    def methods(self) -> list[str]:
        return [request.url.path.rsplit("/", 1)[-1] for request in self.requests]

    def stop(self, how: str) -> None:
        """Press Stop: ``saved`` once its state is saved, ``pressed`` before then."""
        if how == "saved":
            self.saved_running = False
        else:
            telegram_bot_service._gen_stop.set()

    def _answer(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.stop_after is not None and len(self.requests) == self.stop_after:
            self.stop("pressed")
        return httpx.Response(200, json={"ok": True})


@pytest.mark.parametrize("how", ["saved", "pressed"])
@pytest.mark.parametrize("path", sorted(SENDS))
def test_telegram_sends_while_its_bot_runs_and_nothing_once_it_is_stopped(
    path: str,
    how: str,
    picture: media_store.Stored,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    if path == "document":
        monkeypatch.setattr(telegram_chat, "PHOTO_BYTES", 10)
    api = BotApi(monkeypatch)
    messenger = telegram_chat.TelegramMessenger("42", api.client)
    method, send = SENDS[path]

    send(messenger, picture)
    api.stop(how)
    with caplog.at_level(logging.DEBUG, logger=telegram_chat.logger.name):
        send(messenger, picture)

    assert api.methods == [method]
    assert "Telegram bot is stopped" in caplog.text


def test_a_stop_part_way_through_an_approval_card_sends_no_buttons(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    api = BotApi(monkeypatch)
    api.stop_after = 1
    calls = "\n".join(f"Send this to a connector: {n} " + "z" * 1361 for n in range(4))

    telegram_chat.TelegramMessenger("42", api.client).ask(
        chat_bridge.ASKS.format(what=calls), "tok", True
    )

    assert len(api.requests) == 1
    assert "reply_markup" not in json.loads(api.requests[0].content)


@pytest.fixture
def no_offers() -> Iterator[None]:
    whatsapp_chat._reset_for_tests()
    yield
    whatsapp_chat._reset_for_tests()


@pytest.mark.usefixtures("no_offers")
def test_whatsapp_sends_while_its_bot_runs_and_nothing_once_it_is_stopped(
    picture: media_store.Stored,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    service = wbs.whatsapp_bot_service
    commands: queue.Queue[Any] = queue.Queue()
    monkeypatch.setattr(service, "_gen", SimpleNamespace(cmd_queue=commands))
    monkeypatch.setattr(service, "_wa", object())
    monkeypatch.setattr(service, "_is_running", True)
    monkeypatch.setattr(service, "SEND_TIMEOUT", 0.0)
    monkeypatch.setattr(whatsapp_chat, "_pairing", lambda: (OWNER, datetime(2026, 12, 8, 9, 0)))
    messenger = whatsapp_chat.WhatsAppMessenger(OWNER)

    for _method, send in SENDS.values():
        send(messenger, picture)
    queued_while_running = commands.qsize()
    service._is_running = False
    with caplog.at_level(logging.WARNING):
        for _method, send in SENDS.values():
            send(messenger, picture)

    assert queued_while_running >= 1
    assert commands.qsize() == queued_while_running
    assert "did not reach WhatsApp" in caplog.text
    held = whatsapp_chat._take_offer(OWNER)
    assert held is not None and held.can_approve is False
