"""A routine's "Also send to": its results sent on, redacted, and a failed send kept apart."""

from __future__ import annotations

import types
from typing import Any

import pytest
import test_agent_bots as bot_tests
import test_agent_inbox as inbox_tests
import test_agent_routines as routine_tests

from database import agent_db
from database import telegram_db as telegram_db_module
from database import whatsapp_db as whatsapp_db_module
from services import telegram_alert_service as telegram_module
from services import whatsapp_alert_service as whatsapp_module
from services.agent import outbound, report_delivery, routines
from services.alerts import settings as alert_settings
from services.alerts.channels.base import DeliveryResult

USER = bot_tests.USER
store = inbox_tests.store
SECRET = "sk-" + "a" * 40
HEX = "0123456789abcdef" * 4


class Channel:
    def __init__(self, name: str, *, configured: bool = True, accepts: bool = True) -> None:
        self.name = name
        self.label = name.capitalize()
        self.configured = configured
        self.accepts = accepts
        self.sent: list[str] = []

    def status(self) -> Any:
        return types.SimpleNamespace(configured=self.configured)

    def send_text(self, text: str, *, wait: bool) -> DeliveryResult:
        assert wait is True
        self.sent.append(text)
        if self.accepts:
            return DeliveryResult(delivered=True, message="Sent.")
        return DeliveryResult(delivered=False, message="Slack refused the message.")


@pytest.fixture
def channels(monkeypatch: pytest.MonkeyPatch) -> dict[str, Channel]:
    made = {name: Channel(name) for name in report_delivery.CHANNELS}
    monkeypatch.setattr(report_delivery, "_channel", made.get)
    monkeypatch.setattr(
        alert_settings, "settings_for", lambda _channel: types.SimpleNamespace(enabled=True)
    )
    return made


@pytest.fixture
def phones(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[tuple[Any, ...]]]:
    sent: dict[str, list[tuple[Any, ...]]] = {"telegram": [], "whatsapp": []}
    monkeypatch.setattr(
        telegram_db_module,
        "get_telegram_user_by_username",
        lambda name: {"telegram_id": 777, "notifications_enabled": True} if name == USER else None,
    )

    def telegram(chat_id: Any, text: str) -> bool:
        sent["telegram"].append((chat_id, text))
        return True

    def whatsapp(to: str, text: str) -> bool:
        sent["whatsapp"].append((to, text))
        return True

    monkeypatch.setattr(telegram_module.telegram_alert_service, "send_alert_sync", telegram)
    monkeypatch.setattr(whatsapp_db_module, "get_bot_config", lambda: {"owner_username": USER})
    monkeypatch.setattr(whatsapp_module.whatsapp_alert_service, "send_alert_sync", whatsapp)
    return sent


class TestRedaction:
    @pytest.mark.parametrize(
        "secret",
        [
            SECRET,
            HEX,
            "Bearer abcdefghijklmnopqrstuvwxyz",
            "ghp_" + "b" * 36,
            "xoxb-1234567890-abcdefghij",
            "AKIA" + "C" * 16,
        ],
    )
    def test_a_secret_shape_is_masked(self, secret: str) -> None:
        said = outbound.redacted(f"The run read {secret} and stopped.")

        assert secret not in said
        assert "The run read" in said

    def test_a_key_value_pair_is_masked(self) -> None:
        said = outbound.redacted("api_key=abc123def456 and password: hunter22")

        assert "abc123def456" not in said
        assert "hunter22" not in said

    def test_plain_words_pass(self) -> None:
        assert outbound.redacted("NIFTY closed at 24,452.30.") == "NIFTY closed at 24,452.30."

    def test_a_redactor_that_fails_sends_a_fixed_line(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def broken(_text: str) -> str:
            raise RuntimeError("bad pattern")

        monkeypatch.setattr(outbound, "redact_text", broken)

        assert outbound.redacted(f"secret {SECRET}") == outbound.UNCHECKED


class TestChoosing:
    def test_only_known_channels_that_are_set_up_may_be_chosen(
        self, channels: dict[str, Channel]
    ) -> None:
        channels["slack"].configured = False

        assert report_delivery.checked(["discord", "telegram"]) == ["telegram", "discord"]
        assert report_delivery.checked(None) == []
        with pytest.raises(report_delivery.SendToRefused, match="Slack is not set up"):
            report_delivery.checked(["slack"])
        with pytest.raises(report_delivery.SendToRefused, match="Unknown channel: email"):
            report_delivery.checked(["email"])
        with pytest.raises(report_delivery.SendToRefused):
            report_delivery.checked("telegram")

    def test_a_channel_already_chosen_stays_when_it_stops_being_set_up(
        self, channels: dict[str, Channel]
    ) -> None:
        channels["slack"].configured = False

        assert report_delivery.checked(["slack"], ["slack"]) == ["slack"]

    def test_a_routine_keeps_its_channels_when_another_option_changes(
        self, channels: dict[str, Channel], store: list[str]
    ) -> None:
        values = routines.checked(
            {
                "name": "Scan",
                "task": "Scan",
                "schedule": routine_tests.WEEKDAYS_0920,
                "options": {"send_to": ["telegram"], "report_to": "results"},
            },
            creating=True,
            now_utc=routine_tests.NOW,
        )
        stored = {"options": values["options"], "trigger": "schedule"}

        changed = routines.checked(
            {"options": {"web_search": False}}, creating=False, stored=stored
        )

        assert changed["options"]["send_to"] == ["telegram"]
        assert changed["options"]["report_to"] == "results"
        with pytest.raises(routines.RoutineRefusal):
            routines.checked({"options": {"report_to": "elsewhere"}}, creating=False, stored=stored)


@pytest.mark.usefixtures("store")
class TestSending:
    def test_each_channel_gets_the_report_redacted_and_the_run_keeps_how_it_went(
        self,
        channels: dict[str, Channel],
        phones: dict[str, list[tuple[Any, ...]]],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(routines, "trading_day", lambda _day: True)
        routine_id = routine_tests.made()
        routines.run_due(routine_tests.Starter(), routine_tests.NOW)
        (run,) = agent_db.routine_runs(routine_id, USER, limit=1) or []

        outcomes = report_delivery.send_all(
            run["id"],
            routine_id,
            USER,
            ["telegram", "whatsapp", "slack"],
            "Open check, 09:20 IST",
            f"Found it. Key {SECRET}",
        )

        assert outcomes == dict.fromkeys(("telegram", "whatsapp", "slack"), "delivered")
        ((telegram_id, telegram_text),) = phones["telegram"]
        ((whatsapp_to, whatsapp_text),) = phones["whatsapp"]
        (slack_text,) = channels["slack"].sent
        assert (telegram_id, whatsapp_to) == (777, "")
        for text in (telegram_text, whatsapp_text, slack_text):
            assert text.startswith("Open check, 09:20 IST\n\nFound it.")
            assert SECRET not in text
        (after,) = agent_db.routine_runs(routine_id, USER, limit=1) or []
        assert after["sent"] == outcomes
        routine = agent_db.get_routine(routine_id, USER)
        assert routine is not None
        assert routine["delivery_error"] is None

    def test_a_failed_send_is_the_routines_delivery_error_not_a_failure(
        self,
        channels: dict[str, Channel],
        phones: dict[str, list[tuple[Any, ...]]],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(routines, "trading_day", lambda _day: True)
        routine_id = routine_tests.made()
        routines.run_due(routine_tests.Starter(), routine_tests.NOW)
        (run,) = agent_db.routine_runs(routine_id, USER, limit=1) or []
        channels["slack"].accepts = False
        channels["discord"].configured = False

        outcomes = report_delivery.send_all(
            run["id"], routine_id, USER, ["slack", "discord"], "Scan", "Found it."
        )

        assert outcomes == {
            "slack": "Slack refused the message.",
            "discord": report_delivery.NOT_SET_UP.format(label="Discord"),
        }
        routine = agent_db.get_routine(routine_id, USER)
        assert routine is not None
        assert routine["delivery_error"].startswith("slack: Slack refused the message.")
        assert routine["delivery_failed_at"] is not None
        assert routine["failures"] == 0
        (after,) = agent_db.routine_runs(routine_id, USER, limit=1) or []
        assert after["status"] == "started"

        channels["slack"].accepts = True
        report_delivery.send_all(run["id"], routine_id, USER, ["slack"], "Scan", "Again.")

        routine = agent_db.get_routine(routine_id, USER)
        assert routine is not None
        assert routine["delivery_error"] is None

    def test_a_channel_switched_off_or_with_nobody_linked_says_why(
        self,
        channels: dict[str, Channel],
        phones: dict[str, list[tuple[Any, ...]]],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(
            alert_settings,
            "settings_for",
            lambda channel: types.SimpleNamespace(enabled=channel.name != "slack"),
        )

        assert report_delivery.send_one("slack", USER, "x") == report_delivery.SWITCHED_OFF.format(
            label="Slack"
        )
        assert report_delivery.send_one("telegram", "nobody", "x") == (
            report_delivery.NO_TELEGRAM_ACCOUNT
        )
        assert report_delivery.send_one("whatsapp", "nobody", "x") == (
            report_delivery.NOT_YOUR_WHATSAPP
        )
        assert phones == {"telegram": [], "whatsapp": []}

    def test_a_long_report_is_cut_between_lines_and_says_where_the_rest_is(self) -> None:
        text = "\n".join(f"Line {number} of the scan." for number in range(400))

        message = report_delivery.message("Scan", text, 1800)

        assert len(message) <= 1800
        assert message.endswith(report_delivery.REST_IN_OPENALGO)

    def test_a_routine_with_no_channels_sends_nothing(self) -> None:
        assert report_delivery.deliver(1, {"id": 1, "options": {}}, USER, "Scan", "x") is False
