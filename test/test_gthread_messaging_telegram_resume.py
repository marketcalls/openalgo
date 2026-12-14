"""A Telegram bot the trader left running comes back after a restart.

OpenAlgo saves ``is_active`` when the bot starts polling and starts the bot
again at boot. That boot used to try once: when Telegram could not be reached
for longer than five attempts, answered the token check with a 502 or a 429,
or asked the bot to wait (flood control), the bot stayed stopped until someone
pressed Start Bot. A failed save of ``is_active`` went unnoticed, so the next
restart left a bot that had been running stopped, and a start slower than five
seconds was logged as an ERROR although the bot came up.

The boot here is the auto-start block taken from ``app.py`` and run as it is,
on a fresh service: one restart. Telegram is a fake, for the token check and
for python-telegram-bot's Application alike, and the database is a dict. No
network.
"""

from __future__ import annotations

import ast
import asyncio
import inspect
import logging
import threading
import time
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
import telegram.error
from telegram.ext import Application

import services.telegram_bot_service as tg
from services import telegram_bot_reconnect as reconnect

REPO = Path(__file__).resolve().parents[1]
TOKEN = "123:probe-token"
WAIT_LIMIT_S = 20.0
LONG_WAIT_S = 300.0


def _boot_block() -> ast.Module:
    """The innermost ``try`` of app.py that starts the Telegram bot at boot."""
    tree = ast.parse((REPO / "app.py").read_text(encoding="utf-8"))
    blocks = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Try) and "telegram_bot_service." in ast.unparse(node)
    ]
    innermost: list[ast.stmt] = [
        node for node in blocks if not any(o is not node and o in ast.walk(node) for o in blocks)
    ]
    assert len(innermost) == 1, "app.py should start the Telegram bot from one try block"
    return ast.Module(body=innermost, type_ignores=[])


BOOT = compile(_boot_block(), str(REPO / "app.py"), "exec")


class _Response:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


class FakeTelegram:
    """Telegram as both the token check and python-telegram-bot see it.

    ``answers`` scripts the next requests, one per token check or connect:
    ``"unreachable"``, ``502``, ``(429, seconds)`` or ``401``. Past the
    script every request succeeds.
    """

    def __init__(self):
        self.answers = []
        self.requests = 0
        self.apps = []
        self.gate = None
        self.lock = threading.Lock()

    def _next(self):
        with self.lock:
            self.requests += 1
            return self.answers.pop(0) if self.answers else 200

    def get(self, url, timeout=None):
        answer = self._next()
        if answer == "unreachable":
            raise httpx.ConnectError("unreachable")
        if answer == 200:
            return _Response(200, {"ok": True, "result": {"username": "probe_bot"}})
        status, retry_after = answer if isinstance(answer, tuple) else (answer, None)
        payload = {"ok": False, "error_code": status, "description": "refused"}
        if retry_after is not None:
            payload["parameters"] = {"retry_after": retry_after}
        return _Response(status, payload)

    def connect(self):
        answer = self._next()
        if answer == "unreachable":
            raise telegram.error.NetworkError("httpx.ConnectError: unreachable")
        if answer == 502:
            raise telegram.error.NetworkError("Bad Gateway")
        if isinstance(answer, tuple):
            raise telegram.error.RetryAfter(answer[1])
        if answer == 401:
            raise telegram.error.InvalidToken(f"The token `{TOKEN}` was rejected by the server.")

    def polling(self):
        return [app for app in self.apps if app.updater.running]


class _FakeUpdater:
    def __init__(self):
        self.running = False

    async def start_polling(self, **_kwargs):
        self.running = True

    async def stop(self):
        self.running = False


class _FakeBot:
    username = "probe_bot"

    def __init__(self):
        self.closed = False

    async def shutdown(self):
        self.closed = True


class FakeApplication:
    def __init__(self, fake):
        self.fake = fake
        self.running = False
        self.updater = _FakeUpdater()
        self.bot = _FakeBot()

    def add_handler(self, _handler):
        pass

    def add_error_handler(self, _handler):
        pass

    async def initialize(self):
        while self.fake.gate is not None and not self.fake.gate.is_set():
            await asyncio.sleep(0.01)
        self.fake.connect()

    async def start(self):
        self.running = True

    async def stop(self):
        self.running = False

    async def shutdown(self):
        pass


class _Builder:
    def __init__(self, fake):
        self.fake = fake

    def token(self, _token):
        return self

    def build(self):
        app = FakeApplication(self.fake)
        self.fake.apps.append(app)
        return app


class Store:
    """The saved bot configuration, as get_bot_config and update_bot_config see it."""

    def __init__(self):
        self.saved = {"bot_token": TOKEN, "bot_username": "probe_bot", "is_active": True}
        self.refusals = []

    def get(self):
        return dict(self.saved)

    def update(self, values):
        if self.refusals and values == self.refusals[0]:
            self.refusals.pop(0)
            return False
        self.saved.update(values)
        return True


@pytest.fixture
def store(monkeypatch):
    saved = Store()
    monkeypatch.setattr(tg, "get_bot_config", saved.get)
    monkeypatch.setattr(tg, "update_bot_config", saved.update)
    return saved


@pytest.fixture
def fake(monkeypatch):
    import utils.httpx_client as httpx_client

    telegram_fake = FakeTelegram()
    monkeypatch.setattr(Application, "builder", staticmethod(lambda: _Builder(telegram_fake)))
    monkeypatch.setattr(httpx_client, "get_httpx_client", lambda: telegram_fake)
    return telegram_fake


@pytest.fixture
def started(store, fake):
    """The services a test starts; each bot thread is stopped and joined after it."""
    services: list[tg.TelegramBotService] = []
    yield services
    for svc in services:
        svc._gen_stop.set()
        thread = svc.bot_thread
        if thread is not None and thread.ident is not None:
            thread.join(10)
            assert not thread.is_alive(), "a bot thread outlived its test"


@pytest.fixture
def waits(monkeypatch):
    """Record each wait the bot asks for and keep it short; stop and Start still end it."""
    asked = []
    original = tg.TelegramBotService._sleep_unless_stopped

    async def short(self, stop, seconds, *wake):
        asked.append(seconds)
        return await original(self, stop, min(seconds, 0.01), *wake)

    monkeypatch.setattr(tg.TelegramBotService, "_sleep_unless_stopped", short)
    return asked


def _service(started):
    svc = tg.TelegramBotService()
    started.append(svc)
    return svc


def boot(svc):
    """One OpenAlgo boot: app.py's Telegram block, verbatim, on a fresh service."""
    namespace = {
        "telegram_bot_service": svc,
        "get_bot_config": tg.get_bot_config,
        "logger": logging.getLogger("app"),
    }
    exec(BOOT, namespace)


def wait_until(condition, what):
    deadline = time.monotonic() + WAIT_LIMIT_S
    while not condition():
        assert time.monotonic() < deadline, f"timed out waiting for {what}"
        time.sleep(0.01)


def _messages(caplog, level):
    return [r.getMessage() for r in caplog.records if r.levelno == level]


def _wait_for_log(caplog, level, message):
    wait_until(lambda: message in _messages(caplog, level), repr(message))


def _wait_for_retry(svc):
    wait_until(lambda: svc.connection_status()["state"] == "retrying", "the wait to retry")


# --- the boot brings the bot back ------------------------------------------------


def test_unreachable_longer_than_five_attempts_then_reachable_resumes(
    store, fake, started, waits, caplog
):
    """THE DEFECT: five failed attempts and the bot stayed stopped for good."""
    caplog.set_level(logging.INFO)
    fake.answers = ["unreachable"] * 7
    svc = _service(started)

    boot(svc)
    wait_until(lambda: svc.is_running, "the bot to resume")

    assert [round(seconds) for seconds in waits[:7]] == [10, 20, 40, 80, 160, 300, 300]
    assert len(fake.polling()) == 1
    assert all(app.bot.closed for app in fake.apps[:-1]), "a failed attempt left its clients open"
    warnings = _messages(caplog, logging.WARNING)
    assert (
        "Telegram bot was running before the restart and could not reach Telegram "
        "(attempt 7). Trying again in 300 s; Start Bot on /telegram tries now."
    ) in warnings
    _wait_for_log(caplog, logging.INFO, "Telegram bot @probe_bot resumed after restart.")
    assert _messages(caplog, logging.ERROR) == []


def test_a_bad_gateway_at_boot_resumes_later(store, fake, started, waits, caplog):
    """THE DEFECT: a 502 to the boot's token check dropped the auto start."""
    caplog.set_level(logging.INFO)
    fake.answers = [502, 502]
    svc = _service(started)

    boot(svc)
    wait_until(lambda: svc.is_running, "the bot to resume")

    assert [round(seconds) for seconds in waits[:2]] == [10, 20]
    assert len(fake.polling()) == 1
    assert _messages(caplog, logging.ERROR) == []


def test_flood_control_at_boot_waits_as_long_as_telegram_says(store, fake, started, waits, caplog):
    """THE DEFECT: a 429 dropped the auto start, and flood control was never retried."""
    caplog.set_level(logging.INFO)
    fake.answers = [(429, 37)]
    svc = _service(started)

    boot(svc)
    wait_until(lambda: svc.is_running, "the bot to resume")

    assert 36 < waits[0] <= 37
    assert (
        "Telegram bot was running before the restart and was told by Telegram to wait "
        "before connecting (attempt 1). Trying again in 37 s; Start Bot on /telegram "
        "tries now."
    ) in _messages(caplog, logging.WARNING)
    assert len(fake.polling()) == 1


def test_a_slow_start_at_boot_logs_no_error_and_does_not_hold_the_boot(
    store, fake, started, monkeypatch, caplog
):
    """THE DEFECT: polling after more than five seconds was logged as a failed start."""
    caplog.set_level(logging.INFO)
    monkeypatch.setattr(tg, "BOT_START_WAIT_SECONDS", 0.3)
    fake.gate = threading.Event()
    svc = _service(started)

    boot(svc)
    assert svc.is_running is False, "the boot waited for Telegram"

    fake.gate.set()
    _wait_for_log(caplog, logging.INFO, "Telegram bot @probe_bot resumed after restart.")
    assert svc.is_running is True
    assert _messages(caplog, logging.ERROR) == []


def test_a_bot_the_trader_stopped_stays_stopped_after_a_restart(store, fake, started):
    store.saved["is_active"] = False
    svc = _service(started)

    boot(svc)

    assert svc.bot_thread is None
    assert fake.requests == 0
    assert svc.connection_status()["state"] == "stopped"


# --- what ends the attempts ------------------------------------------------------------


def test_a_rejected_token_ends_the_attempts_and_is_never_logged(
    store, fake, started, waits, caplog
):
    caplog.set_level(logging.DEBUG)
    fake.answers = [401]
    svc = _service(started)

    boot(svc)
    wait_until(lambda: svc.connection_status()["state"] == "token_rejected", "the refusal")

    assert len(fake.apps) == 1
    assert fake.apps[0].bot.closed
    assert store.saved["is_active"] is True, "the trader's choice was overwritten"
    assert svc.is_running is False
    assert any("did not accept the bot token" in m for m in _messages(caplog, logging.ERROR))
    assert TOKEN not in caplog.text, "the bot token reached the log"


def test_stop_during_a_wait_ends_it_at_once_and_no_attempt_follows(
    store, fake, started, monkeypatch
):
    monkeypatch.setattr(tg, "retry_delay", lambda attempt: LONG_WAIT_S)
    fake.answers = ["unreachable"] * 100
    svc = _service(started)
    boot(svc)
    _wait_for_retry(svc)
    thread = svc.bot_thread
    requests = fake.requests

    assert svc.stop_bot() == (True, "Bot stopped successfully")

    assert not thread.is_alive(), "the stop waited out the retry"
    assert fake.requests == requests
    assert store.saved["is_active"] is False
    assert svc.connection_status()["state"] == "stopped"


def test_start_bot_during_a_wait_tries_at_once(store, fake, started, monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    monkeypatch.setattr(tg, "retry_delay", lambda attempt: LONG_WAIT_S)
    fake.answers = ["unreachable"]
    svc = _service(started)
    boot(svc)
    _wait_for_retry(svc)
    thread = svc.bot_thread

    assert svc.start_bot() == (True, "Bot started successfully")

    assert svc.bot_thread is thread
    assert len(fake.apps) == 2
    assert len(fake.polling()) == 1


def test_start_bot_during_a_wait_says_so_when_telegram_still_does_not_answer(
    store, fake, started, monkeypatch
):
    monkeypatch.setattr(tg, "retry_delay", lambda attempt: LONG_WAIT_S)
    fake.answers = ["unreachable", "unreachable"]
    svc = _service(started)
    boot(svc)
    _wait_for_retry(svc)

    assert svc.start_bot() == (
        False,
        "Telegram has not answered yet. The bot keeps trying and starts on its own once "
        "Telegram answers; the Telegram page shows the next attempt.",
    )

    status = svc.connection_status()
    assert status["state"] == "retrying"
    assert status["attempt"] == 2
    assert fake.polling() == []


def test_many_starts_during_a_wait_leave_one_poller(store, fake, started, monkeypatch):
    monkeypatch.setattr(tg, "retry_delay", lambda attempt: LONG_WAIT_S)
    fake.answers = ["unreachable"]
    svc = _service(started)
    boot(svc)
    _wait_for_retry(svc)
    thread = svc.bot_thread
    callers = 6
    barrier = threading.Barrier(callers)
    answers = []

    def start():
        barrier.wait()
        answers.append(svc.start_bot())

    starters = [threading.Thread(target=start) for _ in range(callers)]
    for starter in starters:
        starter.start()
    for starter in starters:
        starter.join(WAIT_LIMIT_S)

    assert svc.bot_thread is thread
    assert len(fake.polling()) == 1
    assert len(answers) == callers
    assert (True, "Bot started successfully") in answers
    allowed = {
        (True, "Bot started successfully"),
        (False, "Bot is already running"),
        (False, tg.BOT_BUSY_MESSAGE),
    }
    assert set(answers) <= allowed, answers


# --- the running state is saved, or the trader hears why not ---------------------------


def test_a_failed_save_of_the_running_state_is_warned_and_tried_again(
    store, fake, started, monkeypatch, caplog
):
    """THE DEFECT: the bot polled, the save failed, and the next restart left it stopped."""
    caplog.set_level(logging.INFO)
    monkeypatch.setattr(tg, "ACTIVE_FLAG_RECHECK_SECONDS", 0.05, raising=False)
    store.saved["is_active"] = False
    store.refusals.append({"is_active": True})
    first = _service(started)

    assert first.start_bot() == (True, "Bot started successfully")

    _wait_for_log(
        caplog,
        logging.WARNING,
        "The Telegram bot is running, but its running state could not be saved, so it "
        "will not resume after a restart. Trying to save it again in 30 s.",
    )
    _wait_for_log(
        caplog,
        logging.INFO,
        "The Telegram bot's running state is saved now, so it resumes after a restart.",
    )
    assert store.saved["is_active"] is True

    first._gen_stop.set()
    first.bot_thread.join(10)
    second = _service(started)
    boot(second)
    wait_until(lambda: second.is_running, "the bot to resume")


def test_a_save_that_fails_twice_is_warned_twice(store, fake, started, monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    monkeypatch.setattr(tg, "ACTIVE_FLAG_RECHECK_SECONDS", 0.05)
    store.saved["is_active"] = False
    store.refusals += [{"is_active": True}, {"is_active": True}]
    svc = _service(started)

    assert svc.start_bot() == (True, "Bot started successfully")

    wait_until(
        lambda: any("still could not be saved" in m for m in _messages(caplog, logging.WARNING)),
        "the second warning",
    )
    assert store.saved["is_active"] is False


# --- what the Telegram page reads ------------------------------------------------------


def test_the_status_route_says_when_the_next_attempt_is(store, fake, started, monkeypatch):
    from flask import Flask

    import blueprints.telegram as telegram_bp

    monkeypatch.setattr(tg, "retry_delay", lambda attempt: LONG_WAIT_S)
    monkeypatch.setattr(telegram_bp, "get_bot_config", tg.get_bot_config)
    fake.answers = ["unreachable"]
    svc = _service(started)
    monkeypatch.setattr(telegram_bp, "telegram_bot_service", svc)
    boot(svc)
    _wait_for_retry(svc)

    view = inspect.unwrap(telegram_bp.bot_status)
    with Flask(__name__).test_request_context("/telegram/bot/status"):
        data = view().get_json()["data"]

    assert data["is_running"] is False
    assert data["connection"]["state"] == "retrying"
    assert data["connection"]["attempt"] == 1
    assert 0 < data["connection"]["retry_in_seconds"] <= LONG_WAIT_S


@pytest.mark.parametrize(
    ("running", "alive", "wait", "rejected", "expected"),
    [
        (False, False, None, False, ("stopped", 0, None)),
        (False, True, None, False, ("connecting", 0, None)),
        (False, True, reconnect.RetryWait(attempt=3, retry_at=141.2), False, ("retrying", 3, 42)),
        (False, True, reconnect.RetryWait(attempt=3, retry_at=90.0), False, ("retrying", 3, 0)),
        (True, True, None, False, ("running", 0, None)),
        (False, False, None, True, ("token_rejected", 0, None)),
        (False, False, reconnect.RetryWait(attempt=2, retry_at=150.0), False, ("stopped", 0, None)),
    ],
)
def test_the_connection_state(running, alive, wait, rejected, expected):
    status = reconnect.describe_connection(
        running=running, thread_alive=alive, wait=wait, token_rejected=rejected, now=100.0
    )
    assert (status["state"], status["attempt"], status["retry_in_seconds"]) == expected


def test_the_wait_doubles_to_five_minutes_and_never_overflows():
    assert [reconnect.retry_delay(n) for n in range(1, 8)] == [10, 20, 40, 80, 160, 300, 300]
    assert reconnect.retry_delay(100_000) == 300


@pytest.mark.parametrize(
    ("named", "seconds"), [(37, 37.0), (timedelta(seconds=90), 90.0), (0, 1.0)]
)
def test_the_flood_control_wait_is_the_one_telegram_names(named, seconds):
    import warnings

    from telegram.warnings import PTBDeprecationWarning

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", PTBDeprecationWarning)
        flood_control = telegram.error.RetryAfter(named)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        assert reconnect.flood_control_delay(flood_control) == seconds
    assert [w.message for w in caught if issubclass(w.category, PTBDeprecationWarning)] == []


def test_app_starts_the_bot_through_the_one_resume_call():
    source = ast.unparse(_boot_block())
    assert "telegram_bot_service.resume_after_restart()" in source
    assert "start_bot" not in source
