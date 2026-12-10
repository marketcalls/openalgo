"""Bot reports: each inbox line also reaches the alert channels routed "Bot reports"."""

from __future__ import annotations

import types
from datetime import datetime
from typing import Any

import pytest
import test_agent_bots as bot_tests
import test_agent_check_backs as check_back_tests
import test_agent_inbox as inbox_tests

from database import agent_db
from events.agent_events import BOT_REPORT_TOPIC, BotReportEvent
from events.alert_events import AlertRaisedEvent
from services import telegram_alert_service as telegram_module
from services import whatsapp_alert_service as whatsapp_module
from services.agent import bots, inbox
from services.alerts import router, settings
from services.alerts.categories import BOT_REPORTS, CATEGORIES, CATEGORY_BY_TOPIC
from services.alerts.channels.discord import DiscordChannel
from services.alerts.channels.slack import SlackChannel
from services.alerts.channels.telegram import TelegramChannel
from services.alerts.channels.whatsapp import WhatsAppChannel
from services.alerts.formatting import BOT_REPORT, build_message
from services.alerts.registry import CHANNELS

USER = bot_tests.USER
AT = datetime(2026, 12, 7, 9, 15, 30)
store = inbox_tests.store
conversation = check_back_tests.conversation


@pytest.fixture
def reports(monkeypatch: pytest.MonkeyPatch, store: list[str]) -> list[Any]:
    published: list[Any] = []
    monkeypatch.setattr(inbox, "bus", types.SimpleNamespace(publish=published.append))
    return published


def report(**values: Any) -> dict[str, str]:
    return {
        "bot": "Options desk",
        "kind": "result",
        "origin": "routine",
        "subject": "Scan NIFTY at the open",
        "text": "NIFTY is at 24,452.",
        **values,
    }


def report_alert(**values: Any) -> AlertRaisedEvent:
    alert = router.alert_for(BotReportEvent(username="trader", **report(**values)))
    assert alert is not None
    return alert


class TestTheInboxReports:
    def test_a_turns_line_goes_out_as_a_bot_report(self, reports: list[Any]) -> None:
        bot = bot_tests.new_bot()
        chat = conversation(bot_id=bot["id"])

        inbox.turn_ended(
            USER,
            chat,
            "routine",
            "[Routine] Scan NIFTY at the open",
            paused=False,
            answer="NIFTY is at 24,452.",
        )

        assert reports == [BotReportEvent(username=USER, **report())]

    def test_the_built_in_bots_report_carries_its_name(self, reports: list[Any]) -> None:
        inbox.turn_ended(USER, conversation(), "watch", "[Watch] NIFTY", paused=False, answer="x")

        (sent,) = reports
        assert sent.bot == bots.builtin_name()

    def test_a_run_that_waits_or_could_not_start_says_so(self, reports: list[Any]) -> None:
        bot = bot_tests.new_bot()

        inbox.turn_ended(
            USER, conversation(bot_id=bot["id"]), "watch", "Buy", paused=True, answer=""
        )
        inbox.start_failed(USER, None, "routine", "Morning scan", "Missed.", bot_id=bot["id"])

        waits, failed = reports
        assert (waits.kind, waits.text) == ("approval", inbox.WAITS)
        assert (failed.kind, failed.bot, failed.subject, failed.text) == (
            "failed",
            "Options desk",
            "Morning scan",
            "Missed.",
        )

    def test_a_line_that_was_not_kept_reports_nothing(
        self, reports: list[Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(agent_db, "add_inbox_line", lambda *_args: None)

        inbox.turn_ended(USER, conversation(), "routine", "Scan", paused=False, answer="x")

        assert reports == []

    def test_a_bot_that_cannot_be_read_still_reports(
        self, reports: list[Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def unreadable(*_args: Any) -> Any:
            raise bots.BotUnreadable("locked")

        monkeypatch.setattr(bots, "by_id", unreadable)

        inbox.turn_ended(USER, conversation(), "routine", "Scan", paused=False, answer="x")

        (sent,) = reports
        assert sent.bot == ""


class TestTheAlert:
    def test_a_report_raises_a_bot_reports_alert_for_its_trader(self) -> None:
        alert = report_alert()

        assert (alert.category, alert.source_topic, alert.api_type) == (
            BOT_REPORTS,
            BOT_REPORT_TOPIC,
            BOT_REPORT,
        )
        assert (alert.username, alert.api_key) == ("trader", "")
        assert alert.request_data == report()

    def test_bot_reports_is_a_group_of_its_own_on_by_default(self) -> None:
        (group,) = [category for category in CATEGORIES if category.id == BOT_REPORTS]

        assert group.label == "Bot reports"
        assert CATEGORY_BY_TOPIC[BOT_REPORT_TOPIC] == BOT_REPORTS
        for channel in CHANNELS:
            assert settings.defaults(channel).receives(BOT_REPORTS) == channel.enabled_by_default


class TestTheWords:
    @pytest.mark.parametrize(
        ("kind", "title", "label"),
        [
            ("result", "Bot Report", "Answer"),
            ("approval", "Bot Waits On You", "Answer"),
            ("failed", "Bot Could Not Start", "Reason"),
        ],
    )
    def test_a_report_names_the_bot_and_has_no_mode_banner(
        self, kind: str, title: str, label: str
    ) -> None:
        message = build_message(BOT_REPORT, report(kind=kind, text="Found it"), {}, now=AT)

        assert message.title == title
        assert (message.banner, message.strategy) == (None, None)
        assert message.lines == (
            "Bot: Options desk",
            "From: Routine",
            "Asked: Scan NIFTY at the open",
            f"{label}: Found it",
            "Time: 09:15:30",
        )

    def test_a_report_without_a_subject_or_bot_still_reads(self) -> None:
        message = build_message(BOT_REPORT, report(bot="", subject="", origin="watch"), {}, now=AT)

        assert message.lines[:3] == ("Bot: A bot", "From: Watch", "Answer: NIFTY is at 24,452.")

    def test_an_engine_report_is_from_the_safety_test_and_names_no_bot(self) -> None:
        engine = report(
            bot=inbox.ENGINE_SENDER,
            origin=inbox.ENGINE_ORIGIN,
            subject="Claude Code 2.1.341 needs its safety test",
            text="Press Test in Agent settings, Engines.",
        )

        message = build_message(BOT_REPORT, engine, {}, now=AT)

        assert message.title == "Engine Safety Test"
        assert message.lines == (
            "From: Engine safety test",
            "Engine: Claude Code 2.1.341 needs its safety test",
            "Details: Press Test in Agent settings, Engines.",
            "Time: 09:15:30",
        )

    def test_slack_and_discord_show_what_a_bot_wrote_literally(self) -> None:
        message = build_message(BOT_REPORT, report(text="<!channel> *sell* @everyone"), {}, now=AT)

        assert "Answer: &lt;!channel&gt; *sell* @everyone" in SlackChannel().render(message)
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
    raise AssertionError("a bot report names its trader; no API key is looked up")


class TestTheChannels:
    def test_telegram_sends_it_to_the_traders_linked_account(
        self, telegram: list[tuple[Any, ...]]
    ) -> None:
        TelegramChannel().deliver(
            report_alert(bot="Desk_1", kind="approval", subject="Buy *NIFTY*", text="Approve")
        )

        ((_send, telegram_id, message),) = telegram
        assert telegram_id == 777
        assert message.startswith("*Bot Waits On You*\nBot: Desk\\_1\nFrom: Routine\n")
        assert "Asked: Buy \\*NIFTY\\*\nAnswer: Approve\n" in message
        assert "MODE" not in message

    def test_telegram_sends_nothing_to_a_trader_with_no_linked_account(
        self, telegram: list[tuple[Any, ...]]
    ) -> None:
        alert = router.alert_for(BotReportEvent(username="someone-else", **report()))
        assert alert is not None

        TelegramChannel().deliver(alert)

        assert telegram == []

    def test_whatsapp_sends_it_to_the_paired_owner(self, whatsapp: list[tuple[Any, ...]]) -> None:
        WhatsAppChannel().deliver(report_alert())

        ((_send, recipient, message),) = whatsapp
        assert recipient == ""
        assert message.startswith("*Bot Report*\nBot: Options desk\n")

    def test_whatsapp_sends_nothing_for_another_trader(
        self, whatsapp: list[tuple[Any, ...]]
    ) -> None:
        alert = router.alert_for(BotReportEvent(username="someone-else", **report()))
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
