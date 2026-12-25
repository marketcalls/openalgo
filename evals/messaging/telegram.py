"""The OpenAlgo Telegram bot, started for real against the fake Bot API, with a fake SDK behind it.

The bot is the product's own ``telegram_bot_service`` singleton: its start and
stop, its handlers, python-telegram-bot's polling and dispatch, and its error
handler all run as they do in production. Only the edges are fakes: the Bot API
(:mod:`evals.common.fake_telegram`), the OpenAlgo SDK the commands call
(:mod:`evals.messaging.sdk`), and the chart renderer, which needs a browser.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from typing import Any

from evals.common.fake_telegram import REPLIES, FakeTelegramApi, bot_requests_answered_by
from evals.messaging.sdk import FakeOpenAlgoSdk

USER = "evaltrader"
TRADER_ID = 5550001
BOT_TOKEN = "7000001:eval-telegram-bot-token"
LINK_HOST = "http://127.0.0.1:9"
PNG = b"\x89PNG\r\n\x1a\n" + bytes(64)
PROCESS_TIMEOUT_S = 30.0
QUIET_S = 0.1
SETTLE_TIMEOUT_S = 5.0


@dataclass
class Exchange:
    """What one update brought back from the bot."""

    sent: str
    replies: list[str] = field(default_factory=list)
    photos: int = 0
    buttons: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    tracebacks: list[str] = field(default_factory=list)
    finished: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "sent": self.sent,
            "replies": [reply[:400] for reply in self.replies],
            "photos": self.photos,
            "buttons": self.buttons,
            "errors": self.errors,
            "tracebacks": self.tracebacks,
            "finished": self.finished,
        }


class LogTrap(logging.Handler):
    """Every error OpenAlgo's own code logs with a stack trace."""

    PREFIXES = ("services.", "blueprints.", "restx_api.", "database.", "utils.")

    def __init__(self) -> None:
        super().__init__(level=logging.ERROR)
        self.records: list[str] = []
        self._lock_records = threading.Lock()

    def emit(self, record: logging.LogRecord) -> None:
        if record.exc_info and record.name.startswith(self.PREFIXES):
            error = record.exc_info[1]
            with self._lock_records:
                self.records.append(
                    f"{record.name}: {record.getMessage()[:200]} ({type(error).__name__}: {error})"
                )

    def mark(self) -> int:
        with self._lock_records:
            return len(self.records)

    def since(self, mark: int) -> list[str]:
        with self._lock_records:
            return list(self.records[mark:])


@contextmanager
def _attribute(owner: Any, name: str, value: Any) -> Iterator[None]:
    had = name in vars(owner)
    saved = vars(owner).get(name)
    setattr(owner, name, value)
    try:
        yield
    finally:
        if had:
            setattr(owner, name, saved)
        else:
            delattr(owner, name)


class TelegramSession:
    """The bot with every send it makes kept in :attr:`api`, and its commands answered by :attr:`sdk`."""

    def __init__(self, api_key: str) -> None:
        self.api_key = api_key
        self.api = FakeTelegramApi()
        self.sdk = FakeOpenAlgoSdk()
        self.trap = LogTrap()
        self.errors: list[str] = []
        self.processed: set[int] = set()
        self._processed_lock = threading.Lock()
        self._stack = ExitStack()

    def __enter__(self) -> TelegramSession:
        from telegram.ext import Application

        from services import telegram_alert_service
        from services.agent import telegram_chat
        from services.telegram_bot_service import telegram_bot_service

        self.service = telegram_bot_service
        self.relink()
        alerts_client = self.api.client("alerts")
        agent_client = self.api.client("agent")
        self._stack.callback(alerts_client.close)
        self._stack.callback(agent_client.close)
        self._stack.enter_context(bot_requests_answered_by(self.api))
        for owner, name, value in (
            (self.service, "_get_sdk_client", lambda _telegram_id: self.sdk),
            (self.service, "_render_plotly_png", lambda _figure: PNG),
            (self.service, "handle_error", self._recorded_error(self.service.handle_error)),
            (telegram_alert_service, "_http_client", alerts_client),
            (telegram_chat, "_shared_client", lambda: agent_client),
            (Application, "process_update", self._counted(Application.process_update)),
        ):
            self._stack.enter_context(_attribute(owner, name, value))
        logging.getLogger().addHandler(self.trap)
        self._stack.callback(logging.getLogger().removeHandler, self.trap)
        return self

    def __exit__(self, *_exc: object) -> None:
        try:
            self.stop()
        finally:
            self._stack.close()

    def relink(self) -> None:
        """Link the trader's Telegram account with their current API key, as /link does."""
        from database.telegram_db import create_or_update_telegram_user, update_bot_config

        update_bot_config({"bot_token": BOT_TOKEN, "bot_username": "openalgo_eval_bot"})
        linked = create_or_update_telegram_user(
            telegram_id=TRADER_ID,
            username=USER,
            api_key=self.api_key,
            host_url=LINK_HOST,
            first_name="Eval",
            telegram_username="evaltrader",
        )
        if not linked:
            raise RuntimeError("could not link the eval's Telegram account")

    def _recorded_error(self, original: Callable[..., Any]) -> Callable[..., Any]:
        async def recorded(update: Any, context: Any) -> None:
            self.errors.append(f"{type(context.error).__name__}: {context.error}")
            await original(update, context)

        return recorded

    def _counted(self, original: Callable[..., Any]) -> Callable[..., Any]:
        async def process_update(application: Any, update: Any) -> None:
            try:
                await original(application, update)
            finally:
                update_id = getattr(update, "update_id", None)
                if isinstance(update_id, int):
                    with self._processed_lock:
                        self.processed.add(update_id)

        return process_update

    @property
    def running(self) -> bool:
        return bool(self.service.is_running)

    def start(self) -> tuple[bool, str]:
        """The bot's Start, as the Telegram page presses it."""
        if self.running:
            return True, "Bot is already running"
        return self.service.start_bot()

    def stop(self) -> tuple[bool, str]:
        """The bot's Stop, as the Telegram page presses it."""
        if not self.running and not self.service._bot_thread_alive():
            return True, "Bot is not running"
        return self.service.stop_bot()

    def command(self, words: str) -> Exchange:
        return self._exchange(words, self.api.command(words, TRADER_ID, TRADER_ID))

    def press(self, data: str) -> Exchange:
        return self._exchange(f"button {data}", self.api.press(data, TRADER_ID, TRADER_ID))

    def silence(self, words: str, wait_s: float) -> Exchange:
        """Send ``words`` while the bot is stopped and keep what came back within ``wait_s``."""
        mark, errors, logs = self.api.mark(), len(self.errors), self.trap.mark()
        self.api.command(words, TRADER_ID, TRADER_ID)
        time.sleep(wait_s)
        return self._collect(words, mark, errors, logs, finished=True)

    def press_while_stopped(self, data: str, wait_s: float) -> bool:
        """Press the button ``data`` while the bot is stopped; whether the bot took the press within ``wait_s``."""
        update_id = self.api.press(data, TRADER_ID, TRADER_ID)
        time.sleep(wait_s)
        return self._done(update_id)

    def _exchange(self, label: str, update_id: int) -> Exchange:
        mark, errors, logs = self.api.mark(), len(self.errors), self.trap.mark()
        finished = self._wait(lambda: self._done(update_id), PROCESS_TIMEOUT_S)
        self.settle()
        return self._collect(label, mark, errors, logs, finished=finished)

    def _done(self, update_id: int) -> bool:
        with self._processed_lock:
            return update_id in self.processed

    def _collect(
        self, label: str, mark: int, errors: int, logs: int, *, finished: bool
    ) -> Exchange:
        calls = self.api.since(mark, REPLIES)
        return Exchange(
            sent=label,
            replies=[call.text for call in calls if call.text],
            photos=sum(1 for call in calls if call.method in ("sendPhoto", "sendMediaGroup")),
            buttons=[button for call in calls for button in call.buttons],
            errors=self.errors[errors:],
            tracebacks=self.trap.since(logs),
            finished=finished,
        )

    def settle(self) -> None:
        """Wait until no Bot API call has come for a moment: replies sent from a pool land too."""
        deadline = time.monotonic() + SETTLE_TIMEOUT_S
        seen, quiet_since = self.api.mark(), time.monotonic()
        while time.monotonic() < deadline:
            now = self.api.mark()
            if now != seen:
                seen, quiet_since = now, time.monotonic()
            elif time.monotonic() - quiet_since >= QUIET_S:
                return
            time.sleep(0.02)

    @staticmethod
    def _wait(check: Callable[[], bool], timeout_s: float) -> bool:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if check():
                return True
            time.sleep(0.02)
        return check()

    def registered_commands(self) -> list[str]:
        """Every command the running bot has a handler for, read from python-telegram-bot itself."""
        from telegram.ext import CommandHandler

        application = self.service.application
        if application is None:
            return []
        return sorted(
            command
            for handlers in application.handlers.values()
            for handler in handlers
            if isinstance(handler, CommandHandler)
            for command in handler.commands
        )

    def takes_plain_text(self) -> bool:
        """Whether the running bot has a handler for a message that is not a command."""
        from telegram.ext import MessageHandler

        application = self.service.application
        return application is not None and any(
            isinstance(handler, MessageHandler)
            for handlers in application.handlers.values()
            for handler in handlers
        )
