"""A fake Telegram Bot API: every call any sender makes is recorded and answered as Telegram would.

Three clients reach Telegram in OpenAlgo, and each can be pointed here:

- the polling bot (python-telegram-bot), through the ``BaseRequest`` that
  :func:`bot_requests_answered_by` hands every ``ApplicationBuilder`` it builds;
- the alert service and the Agent's Telegram replies, through
  :meth:`FakeTelegramApi.client`, an ``httpx.Client`` on a mock transport.

What the bot's next ``getUpdates`` returns is queued with :meth:`FakeTelegramApi.command`,
:meth:`FakeTelegramApi.text` and :meth:`FakeTelegramApi.press`.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import threading
import time
from collections import deque
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any
from unittest.mock import patch

import httpx

BOT_ID = 7000001
BOT_USERNAME = "openalgo_eval_bot"
POLL_WAIT_S = 0.2
DELIVERING = frozenset(
    {
        "sendMessage",
        "sendPhoto",
        "sendMediaGroup",
        "sendDocument",
        "editMessageText",
        "editMessageReplyMarkup",
        "sendChatAction",
    }
)
REPLIES = DELIVERING - {"sendChatAction"}


@dataclass(frozen=True)
class ApiCall:
    """One Bot API call: its method, its parameters, which client made it, and when."""

    method: str
    params: dict[str, Any]
    via: str
    seq: int

    @property
    def text(self) -> str:
        return str(self.params.get("text") or self.params.get("caption") or "")

    @property
    def buttons(self) -> list[str]:
        """The ``callback_data`` of every inline button the call offered."""
        markup = self.params.get("reply_markup")
        if isinstance(markup, str):
            try:
                markup = json.loads(markup)
            except json.JSONDecodeError:
                return []
        rows = (markup or {}).get("inline_keyboard") if isinstance(markup, Mapping) else None
        return [
            str(button.get("callback_data"))
            for row in rows or []
            for button in row
            if isinstance(button, Mapping) and button.get("callback_data")
        ]


def _user(user_id: int, name: str) -> dict[str, Any]:
    return {"id": user_id, "is_bot": False, "first_name": name, "username": name.lower()}


def _chat(chat_id: Any) -> dict[str, Any]:
    return {"id": int(chat_id), "type": "private"}


@dataclass
class FakeTelegramApi:
    """The Bot API as one recorder: what was sent, and the updates the bot has still to fetch."""

    calls: list[ApiCall] = field(default_factory=list)
    _updates: deque[dict[str, Any]] = field(default_factory=deque)
    _update_ids: Iterator[int] = field(default_factory=lambda: itertools.count(1))
    _message_ids: Iterator[int] = field(default_factory=lambda: itertools.count(100))
    _seq: Iterator[int] = field(default_factory=itertools.count)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def record(self, method: str, params: Mapping[str, Any], via: str) -> Any:
        """Keep one call and return the ``result`` Telegram would."""
        with self._lock:
            if method != "getUpdates":
                self.calls.append(ApiCall(method, dict(params), via, next(self._seq)))
            return self._result(method, params)

    def _result(self, method: str, params: Mapping[str, Any]) -> Any:
        if method == "getMe":
            return {
                "id": BOT_ID,
                "is_bot": True,
                "first_name": "OpenAlgo Eval",
                "username": BOT_USERNAME,
                "can_join_groups": False,
                "can_read_all_group_messages": False,
                "supports_inline_queries": False,
            }
        if method == "deleteWebhook" and params.get("drop_pending_updates"):
            self._updates.clear()
            return True
        if method == "getUpdates":
            offset = int(params.get("offset") or 0)
            while self._updates and self._updates[0]["update_id"] < offset:
                self._updates.popleft()
            return list(self._updates)
        if method in ("sendMessage", "editMessageText", "sendPhoto", "sendDocument"):
            return self._message(params)
        if method == "sendMediaGroup":
            media = params.get("media")
            count = len(media) if isinstance(media, list) else 1
            return [self._message(params) for _ in range(count)]
        return True

    def _message(self, params: Mapping[str, Any]) -> dict[str, Any]:
        message: dict[str, Any] = {
            "message_id": int(params.get("message_id") or next(self._message_ids)),
            "date": int(time.time()),
            "chat": _chat(params.get("chat_id") or 1),
            "from": {"id": BOT_ID, "is_bot": True, "first_name": "OpenAlgo Eval"},
        }
        if params.get("text"):
            message["text"] = str(params["text"])
        return message

    def pending(self) -> int:
        with self._lock:
            return len(self._updates)

    def _queue(self, body: dict[str, Any]) -> int:
        with self._lock:
            update_id = next(self._update_ids)
            self._updates.append({"update_id": update_id, **body})
            return update_id

    def command(self, words: str, user_id: int, chat_id: int, name: str = "Trader") -> int:
        """Queue a message whose first word is a command, as a trader types it; its update id."""
        command = words.split()[0]
        return self._queue(
            {
                "message": {
                    "message_id": next(self._message_ids),
                    "date": int(time.time()),
                    "chat": _chat(chat_id),
                    "from": _user(user_id, name),
                    "text": words,
                    "entities": [{"type": "bot_command", "offset": 0, "length": len(command)}],
                }
            }
        )

    def text(self, words: str, user_id: int, chat_id: int, name: str = "Trader") -> int:
        """Queue a plain message; its update id."""
        return self._queue(
            {
                "message": {
                    "message_id": next(self._message_ids),
                    "date": int(time.time()),
                    "chat": _chat(chat_id),
                    "from": _user(user_id, name),
                    "text": words,
                }
            }
        )

    def press(self, data: str, user_id: int, chat_id: int, name: str = "Trader") -> int:
        """Queue a press of the inline button ``data`` on a bot message; its update id."""
        return self._queue(
            {
                "callback_query": {
                    "id": f"cq{next(self._message_ids)}",
                    "from": _user(user_id, name),
                    "chat_instance": "eval",
                    "data": data,
                    "message": {
                        "message_id": next(self._message_ids),
                        "date": int(time.time()),
                        "chat": _chat(chat_id),
                        "from": {"id": BOT_ID, "is_bot": True, "first_name": "OpenAlgo Eval"},
                        "text": "OpenAlgo",
                    },
                }
            }
        )

    def since(self, seq: int, methods: frozenset[str] = DELIVERING) -> list[ApiCall]:
        """The calls from ``seq`` on whose method is in ``methods``."""
        with self._lock:
            return [call for call in self.calls if call.seq >= seq and call.method in methods]

    def mark(self) -> int:
        """The sequence number the next call will carry."""
        with self._lock:
            return self.calls[-1].seq + 1 if self.calls else 0

    def client(self, via: str) -> httpx.Client:
        """An ``httpx.Client`` whose Bot API calls are recorded as made by ``via``."""

        def handle(request: httpx.Request) -> httpx.Response:
            try:
                params = json.loads(request.content or b"{}")
            except json.JSONDecodeError:
                params = {}
            method = request.url.path.rsplit("/", 1)[-1]
            result = self.record(method, params if isinstance(params, dict) else {}, via)
            return httpx.Response(200, json={"ok": True, "result": result})

        return httpx.Client(transport=httpx.MockTransport(handle))


def _request_class() -> type:
    from telegram.request import BaseRequest

    class FakeTelegramRequest(BaseRequest):
        """python-telegram-bot's HTTP layer, answered by a :class:`FakeTelegramApi`."""

        def __init__(self, api: FakeTelegramApi) -> None:
            self._api = api

        @property
        def read_timeout(self) -> float:
            return 5.0

        async def initialize(self) -> None:
            return None

        async def shutdown(self) -> None:
            return None

        async def do_request(
            self, url: str, method: str, request_data: Any = None, *args: Any, **kwargs: Any
        ) -> tuple[int, bytes]:
            name = url.rsplit("/", 1)[-1]
            params = dict(request_data.parameters) if request_data is not None else {}
            result = self._api.record(name, params, "bot")
            if name == "getUpdates" and not result:
                await asyncio.sleep(POLL_WAIT_S)
                result = self._api.record(name, params, "bot")
            return 200, json.dumps({"ok": True, "result": result}).encode()

    return FakeTelegramRequest


@contextmanager
def bot_requests_answered_by(api: FakeTelegramApi) -> Iterator[None]:
    """Every python-telegram-bot ``Application`` built in the block talks to ``api``."""
    from telegram.ext import ApplicationBuilder

    request_class = _request_class()
    original = ApplicationBuilder.build

    def build(builder: Any) -> Any:
        builder.request(request_class(api)).get_updates_request(request_class(api))
        return original(builder)

    with patch.object(ApplicationBuilder, "build", build):
        yield
