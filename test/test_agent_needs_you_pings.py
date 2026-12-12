"""Needs-you pings: what waits on the trader reaches their phone, and nothing else does."""

from __future__ import annotations

import types
from datetime import datetime
from typing import Any

import pytest
import test_agent_bots as bot_tests
import test_agent_check_backs as check_back_tests
import test_agent_inbox as inbox_tests

from events.agent_events import NEEDS_YOU_TOPIC, NeedsYouEvent
from events.alert_events import AlertRaisedEvent
from services import telegram_alert_service as telegram_module
from services import whatsapp_alert_service as whatsapp_module
from services.agent import bots, inbox
from services.alerts import router, settings
from services.alerts.categories import CATEGORIES, CATEGORY_BY_TOPIC, NEEDS_YOU
from services.alerts.channels.discord import DiscordChannel
from services.alerts.channels.slack import SlackChannel
from services.alerts.channels.telegram import TelegramChannel
from services.alerts.channels.whatsapp import WhatsAppChannel
from services.alerts.formatting import BOT_REPORT, build_message
from services.alerts.registry import CHANNELS
from subscribers import alert_subscriber

USER = bot_tests.USER
AT = datetime(2026, 12, 7, 9, 15, 30)
store = inbox_tests.store
conversation = check_back_tests.conversation
SECRET = "sk-" + "b" * 40


@pytest.fixture
def pings(monkeypatch: pytest.MonkeyPatch, store: list[str]) -> list[Any]:
    published: list[Any] = []
    monkeypatch.setattr(inbox, "bus", types.SimpleNamespace(publish=published.append))
    return published


def ping(**values: Any) -> dict[str, Any]:
    return {
        "bot": "Options desk",
        "kind": "approval",
        "origin": "routine",
        "subject": "Scan NIFTY at the open",
        "text": "Buy 1 NIFTY call.",
        **values,
    }


def ping_alert(**values: Any) -> AlertRaisedEvent:
    alert = router.alert_for(NeedsYouEvent(username="trader", **ping(**values)))
    assert alert is not None
    return alert


def left(**values: Any) -> inbox.TurnLeft:
    return inbox.TurnLeft(**{"confirm": None, "questions": (), "link": None, **values})


class TestWhatPings:
    def test_an_approval_a_routine_left_pings_with_its_bot(self, pings: list[Any]) -> None:
        bot = bot_tests.new_bot()
        chat = conversation(bot_id=bot["id"])

        inbox.turn_ended(
            USER,
            chat,
            "routine",
            "Scan NIFTY at the open",
            left(confirm=inbox_tests.CONFIRM),
        )

        (sent,) = pings
        assert (sent.username, sent.bot, sent.kind, sent.origin, sent.subject) == (
            USER,
            "Options desk",
            "approval",
            "routine",
            "Scan NIFTY at the open",
        )

    def test_a_question_a_watch_left_pings_from_the_built_in_bot(self, pings: list[Any]) -> None:
        inbox.turn_ended(
            USER, conversation(), "watch", "NIFTY", left(questions=(inbox_tests.QUESTION,))
        )

        (sent,) = pings
        assert (sent.kind, sent.bot) == ("question", bots.builtin_name())

    def test_a_turns_answer_pings_nothing(self, pings: list[Any]) -> None:
        inbox.turn_ended(USER, conversation(), "routine", "Scan", left())

        assert pings == []

    def test_what_the_trader_was_asked_in_a_chat_they_are_in_pings_nothing(
        self, pings: list[Any]
    ) -> None:
        inbox.turn_ended(USER, conversation(), None, "", left(confirm=inbox_tests.CONFIRM))

        assert pings == []
        assert len(inbox_tests.items()) == 1

    def test_a_routine_that_could_not_run_pings_once_per_streak(self, pings: list[Any]) -> None:
        for failures in (1, 2, 3):
            inbox.routine_failed(USER, None, 7, "Morning scan", "No API key.", failures)

        (sent,) = pings
        assert (sent.kind, sent.subject) == ("failed", "Morning scan")
        assert sent.text == "It could not run (once). No API key."

    def test_a_ping_leaves_no_secret_in_what_it_says(self, pings: list[Any]) -> None:
        inbox.routine_failed(USER, None, 7, "Scan", f"The key {SECRET} was refused.", 1)

        (sent,) = pings
        assert SECRET not in sent.text

    def test_a_bot_that_cannot_be_read_still_pings(
        self, pings: list[Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def unreadable(*_args: Any) -> Any:
            raise bots.BotUnreadable("locked")

        monkeypatch.setattr(bots, "by_id", unreadable)

        inbox.turn_ended(USER, conversation(), "routine", "Scan", left(confirm=inbox_tests.CONFIRM))

        (sent,) = pings
        assert sent.bot == ""


class TestTheAlert:
    def test_a_ping_raises_a_needs_you_alert_for_its_trader(self) -> None:
        alert = ping_alert(skip=("telegram",))

        assert (alert.category, alert.source_topic, alert.api_type) == (
            NEEDS_YOU,
            NEEDS_YOU_TOPIC,
            BOT_REPORT,
        )
        assert (alert.username, alert.api_key) == ("trader", "")
        assert alert.request_data == {**ping(), "skip": ["telegram"]}

    def test_needs_you_is_a_group_of_its_own_on_by_default(self) -> None:
        (group,) = [category for category in CATEGORIES if category.id == NEEDS_YOU]

        assert group.label == "Needs you"
        assert CATEGORY_BY_TOPIC[NEEDS_YOU_TOPIC] == NEEDS_YOU
        for channel in CHANNELS:
            assert settings.defaults(channel).receives(NEEDS_YOU) == channel.enabled_by_default

    def test_a_channel_that_carries_the_routines_report_is_not_pinged_again(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        reached: list[str] = []

        class Channel:
            def __init__(self, name: str) -> None:
                self.name = name

            def deliver(self, _alert: AlertRaisedEvent) -> None:
                reached.append(self.name)

        monkeypatch.setattr(
            alert_subscriber, "CHANNELS", tuple(Channel(name) for name in ("telegram", "slack"))
        )
        monkeypatch.setattr(router, "receivers", lambda _group, channels: list(channels))

        alert_subscriber.deliver_alert(ping_alert(skip=("telegram",)))

        assert reached == ["slack"]


class TestTheWords:
    @pytest.mark.parametrize(
        ("kind", "title", "label"),
        [
            ("approval", "Bot Waits On Your Approval", "Details"),
            ("question", "Bot Asks You", "Details"),
            ("sign_in", "Bot Needs A Sign-In", "Details"),
            ("failed", "Routine Could Not Run", "Reason"),
        ],
    )
    def test_a_ping_names_the_bot_says_where_to_answer_and_has_no_mode_banner(
        self, kind: str, title: str, label: str
    ) -> None:
        message = build_message(BOT_REPORT, ping(kind=kind, text="Found it"), {}, now=AT)

        assert message.title == title
        assert (message.banner, message.strategy) == (None, None)
        assert message.lines == (
            "Bot: Options desk",
            "From: Routine",
            "About: Scan NIFTY at the open",
            f"{label}: Found it",
            "Open the Inbox in OpenAlgo.",
            "Time: 09:15:30",
        )

    def test_a_ping_from_a_chat_without_a_subject_still_reads(self) -> None:
        message = build_message(BOT_REPORT, ping(bot="", subject="", origin=""), {}, now=AT)

        assert message.lines[:3] == ("Bot: A bot", "From: A chat", "Details: Buy 1 NIFTY call.")

    def test_an_engine_ping_is_from_the_safety_test_and_names_no_bot(self) -> None:
        engine = ping(
            bot=inbox.ENGINE_SENDER,
            kind="engine",
            origin=inbox.ENGINE_ORIGIN,
            subject="Claude Code was switched off",
            text="Its safety test failed after the update.",
        )

        message = build_message(BOT_REPORT, engine, {}, now=AT)

        assert message.title == "Engine Safety Test"
        assert message.lines == (
            "From: Engine safety test",
            "Engine: Claude Code was switched off",
            "Details: Its safety test failed after the update.",
            "Time: 09:15:30",
        )

    def test_slack_and_discord_show_what_a_bot_wrote_literally(self) -> None:
        message = build_message(BOT_REPORT, ping(text="<!channel> *sell* @everyone"), {}, now=AT)

        assert "Details: &lt;!channel&gt; *sell* @everyone" in SlackChannel().render(message)
        assert "\\*sell\\*" in DiscordChannel().render(message)


@pytest.fixture
def telegram(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Any, ...]]:
    sent: list[tuple[Any, ...]] = []
    service = telegram_module.telegram_alert_service
    monkeypatch.setattr(service, "enabled", True)
    monkeypatch.setattr(service, "is_bot_active", lambda: True)
    monkeypatch.setattr(
        telegram_module,
        "get_telegram_user_by_username",
        lambda name: (
            {"telegram_id": 777, "notifications_enabled": True} if name == "trader" else None
        ),
    )
    monkeypatch.setattr(telegram_module, "get_username_by_apikey", _no_api_key_lookup)
    monkeypatch.setattr(
        telegram_module, "alert_executor", types.SimpleNamespace(submit=lambda *a: sent.append(a))
    )
    return sent


@pytest.fixture
def whatsapp(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Any, ...]]:
    sent: list[tuple[Any, ...]] = []
    monkeypatch.setattr(whatsapp_module.whatsapp_alert_service, "enabled", True)
    monkeypatch.setattr(
        whatsapp_module, "get_bot_config", lambda: {"is_paired": True, "owner_username": "trader"}
    )
    monkeypatch.setattr(whatsapp_module, "get_whatsapp_user_by_username", lambda _name: None)
    monkeypatch.setattr(whatsapp_module, "get_username_by_apikey", _no_api_key_lookup)
    monkeypatch.setattr(
        whatsapp_module, "alert_executor", types.SimpleNamespace(submit=lambda *a: sent.append(a))
    )
    return sent


def _no_api_key_lookup(_api_key: str) -> str:
    raise AssertionError("a needs-you ping names its trader; no API key is looked up")


class TestTheChannels:
    def test_telegram_sends_it_to_the_traders_linked_account(
        self, telegram: list[tuple[Any, ...]]
    ) -> None:
        TelegramChannel().deliver(ping_alert(bot="Desk_1", subject="Buy *NIFTY*", text="Approve"))

        ((_send, telegram_id, message),) = telegram
        assert telegram_id == 777
        assert message.startswith("*Bot Waits On Your Approval*\nBot: Desk\\_1\nFrom: Routine\n")
        assert "About: Buy \\*NIFTY\\*\nDetails: Approve\n" in message
        assert "MODE" not in message

    def test_telegram_sends_nothing_to_a_trader_with_no_linked_account(
        self, telegram: list[tuple[Any, ...]]
    ) -> None:
        alert = router.alert_for(NeedsYouEvent(username="someone-else", **ping()))
        assert alert is not None

        TelegramChannel().deliver(alert)

        assert telegram == []

    def test_whatsapp_sends_it_to_the_paired_owner(self, whatsapp: list[tuple[Any, ...]]) -> None:
        WhatsAppChannel().deliver(ping_alert())

        ((_send, recipient, message),) = whatsapp
        assert recipient == ""
        assert message.startswith("*Bot Waits On Your Approval*\nBot: Options desk\n")

    def test_whatsapp_sends_nothing_for_another_trader(
        self, whatsapp: list[tuple[Any, ...]]
    ) -> None:
        alert = router.alert_for(NeedsYouEvent(username="someone-else", **ping()))
        assert alert is not None

        WhatsAppChannel().deliver(alert)

        assert whatsapp == []

    def test_an_order_alert_still_finds_its_trader_by_api_key(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        handed: list[dict[str, Any]] = []
        for service in (
            telegram_module.telegram_alert_service,
            whatsapp_module.whatsapp_alert_service,
        ):
            monkeypatch.setattr(
                service, "send_order_alert", lambda *args, **kwargs: handed.append(kwargs)
            )
        alert = AlertRaisedEvent(api_type="placeorder", api_key="key", category="orders_placed")

        TelegramChannel().deliver(alert)
        WhatsAppChannel().deliver(alert)

        assert handed == [{"username": None}, {"username": None}]
