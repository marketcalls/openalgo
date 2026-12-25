"""A routine's "Also send to": its results sent on, redacted, and a failed send kept apart."""

from __future__ import annotations

import threading
import types
from typing import Any

import pytest
import test_agent_bots as bot_tests
import test_agent_check_backs as check_back_tests
import test_agent_inbox as inbox_tests
import test_agent_routines as routine_tests

from database import agent_db
from database import telegram_db as telegram_db_module
from database import whatsapp_db as whatsapp_db_module
from events.agent_events import NeedsYouEvent
from services import telegram_alert_service as telegram_module
from services import whatsapp_alert_service as whatsapp_module
from services import whatsapp_bot_service as whatsapp_bot_module
from services.agent import inbox as inbox_module
from services.agent import outbound, report_delivery, routines
from services.agent.report_delivery import Outgoing
from services.alerts import settings as alert_settings
from services.alerts.channels.base import DeliveryResult

USER = bot_tests.USER
store = inbox_tests.store
SECRET = "sk-" + "a" * 40
HEX = "0123456789abcdef" * 4


class Channel:
    def __init__(self, name: str, *, configured: bool = True, accepts: bool = True) -> None:
        self.name = name
        self.label = {"whatsapp": "WhatsApp"}.get(name, name.capitalize())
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


WEBHOOKS = {"slack": report_delivery.WEBHOOK, "discord": report_delivery.WEBHOOK}


def send_now(report: Outgoing, names: list[str]) -> dict[str, str]:
    """Queue a report on each channel's own worker, as a run does, and wait for every send."""
    outcomes: dict[str, str] = {}
    ended = report_delivery._ended

    def keep(name: str, outcome: str, queued: Outgoing, asks_here: bool = False) -> None:
        outcomes[name] = outcome
        ended(name, outcome, queued, asks_here)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(report_delivery, "_ended", keep)
        for name in names:
            report_delivery._queue(name, report)
        assert report_delivery.drain(10)
    return outcomes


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
    monkeypatch.setattr(telegram_module.telegram_alert_service, "is_bot_active", lambda: True)
    monkeypatch.setattr(whatsapp_db_module, "get_bot_config", lambda: {"owner_username": USER})
    monkeypatch.setattr(whatsapp_module.whatsapp_alert_service, "send_alert_sync", whatsapp)
    monkeypatch.setattr(
        whatsapp_bot_module.WhatsAppBotService, "is_running", property(lambda _self: True)
    )
    return sent


def two_runs(monkeypatch: pytest.MonkeyPatch) -> tuple[int, int, int]:
    """A routine and two of its runs, the older first."""
    monkeypatch.setattr(routines, "trading_day", lambda _day: True)
    routine_id = routine_tests.made()
    routines.run_due(routine_tests.Starter(), routine_tests.NOW)
    (older,) = agent_db.routine_runs(routine_id, USER, limit=1) or []
    newer = agent_db.claim_routine_run(
        routine_id, USER, routine_tests.NOW, "started", manual=True, source="manual"
    )
    assert newer is not None and newer > older["id"]
    return routine_id, int(older["id"]), newer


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

        outcomes = send_now(
            Outgoing(
                run["id"],
                routine_id,
                USER,
                "Open check, 09:20 IST",
                f"Found it. Key {SECRET}",
                places=WEBHOOKS,
            ),
            ["telegram", "whatsapp", "slack"],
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

        outcomes = send_now(
            Outgoing(run["id"], routine_id, USER, "Scan", "Found it.", places=WEBHOOKS),
            ["slack", "discord"],
        )

        assert outcomes == {
            "slack": "Slack refused the message.",
            "discord": report_delivery.NOT_SET_UP.format(label="Discord"),
        }
        routine = agent_db.get_routine(routine_id, USER)
        assert routine is not None
        assert routine["delivery_error"] == (
            "slack: Slack refused the message.; discord: "
            + report_delivery.NOT_SET_UP.format(label="Discord")
        )
        assert routine["delivery_failed_at"] is not None
        assert routine["failures"] == 0
        (after,) = agent_db.routine_runs(routine_id, USER, limit=1) or []
        assert after["status"] == "started"

        channels["slack"].accepts = True
        channels["discord"].configured = True
        send_now(
            Outgoing(run["id"], routine_id, USER, "Scan", "Again.", places=WEBHOOKS),
            ["slack", "discord"],
        )

        routine = agent_db.get_routine(routine_id, USER)
        assert routine is not None
        assert routine["delivery_error"] is None

    @pytest.mark.parametrize("first", ["slack", "discord"])
    def test_the_delivery_error_names_channels_in_one_order_whichever_finished_first(
        self, first: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(routines, "trading_day", lambda _day: True)
        routine_id = routine_tests.made()
        routines.run_due(routine_tests.Starter(), routine_tests.NOW)
        (run,) = agent_db.routine_runs(routine_id, USER, limit=1) or []
        failed = {"slack": "Slack refused the message.", "discord": "Discord timed out."}
        second = "discord" if first == "slack" else "slack"

        report_delivery._record(run["id"], routine_id, {first: failed[first]})
        report_delivery._record(run["id"], routine_id, {second: failed[second]})

        routine = agent_db.get_routine(routine_id, USER)
        assert routine is not None
        assert routine["delivery_error"] == (
            "slack: Slack refused the message.; discord: Discord timed out."
        )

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

        assert report_delivery.send_one(
            "slack", USER, "x", "webhook"
        ) == report_delivery.SWITCHED_OFF.format(label="Slack")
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

    @pytest.mark.parametrize(
        ("name", "said"),
        [("telegram", "Telegram bot is stopped"), ("whatsapp", "WhatsApp bot is stopped")],
    )
    def test_a_stopped_bot_sends_nothing_and_the_run_says_why(
        self,
        channels: dict[str, Channel],
        phones: dict[str, list[tuple[Any, ...]]],
        monkeypatch: pytest.MonkeyPatch,
        name: str,
        said: str,
    ) -> None:
        monkeypatch.setattr(telegram_module.telegram_alert_service, "is_bot_active", lambda: False)
        monkeypatch.setattr(
            whatsapp_bot_module.WhatsAppBotService, "is_running", property(lambda _self: False)
        )

        outcome = report_delivery.send_one(name, USER, "Found it.")

        assert outcome.startswith(said)
        assert phones == {"telegram": [], "whatsapp": []}

    def test_a_secret_where_the_text_is_cut_is_masked_whole(
        self, channels: dict[str, Channel], phones: dict[str, list[tuple[Any, ...]]]
    ) -> None:
        room = (
            report_delivery.LIMITS["slack"]
            - len("Scan")
            - 2
            - len(report_delivery.REST_IN_OPENALGO)
            - 2
        )
        text = "x" * (room - 21) + " " + HEX + " " + "y" * 300

        send_now(Outgoing(1, 1, USER, "Scan", text, places=WEBHOOKS), ["slack"])

        (sent,) = channels["slack"].sent
        assert HEX[:20] not in sent

    def test_telegram_gets_the_markdown_characters_escaped(
        self, channels: dict[str, Channel], phones: dict[str, list[tuple[Any, ...]]]
    ) -> None:
        send_now(Outgoing(1, 1, USER, "Gap_scan", "NIFTY_50 at [24,450]"), ["telegram"])

        ((_chat, text),) = phones["telegram"]
        assert text == "Gap\\_scan\n\nNIFTY\\_50 at \\[24,450]"

    def test_an_older_run_s_failure_never_hides_a_newer_success(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        routine_id, older, newer = two_runs(monkeypatch)

        agent_db.record_sent(newer, routine_id, {"slack": "delivered"})
        agent_db.record_sent(older, routine_id, {"slack": "Slack refused the message."})

        routine = agent_db.get_routine(routine_id, USER)
        assert routine is not None
        assert routine["delivery_error"] is None


@pytest.mark.usefixtures("store")
class TestQuestions:
    def test_a_question_sent_to_a_chat_app_says_how_to_answer_it_there(
        self, channels: dict[str, Channel], phones: dict[str, list[tuple[Any, ...]]]
    ) -> None:
        send_now(
            Outgoing(1, 1, USER, "Gap scan", "Question: Buy SBIN?", "Buy SBIN?"),
            ["telegram", "whatsapp"],
        )

        ((_chat, telegram),) = phones["telegram"]
        ((_to, whatsapp),) = phones["whatsapp"]
        assert telegram.endswith(report_delivery.ANSWER_HERE)
        assert whatsapp.endswith(report_delivery.ANSWER_HERE)

    def test_a_question_that_did_not_reach_a_channel_pings_it_as_needs_you(
        self,
        channels: dict[str, Channel],
        phones: dict[str, list[tuple[Any, ...]]],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(telegram_module.telegram_alert_service, "is_bot_active", lambda: False)
        pings: list[Any] = []
        monkeypatch.setattr(
            inbox_module.bus,
            "publish",
            lambda event: pings.append(event) if isinstance(event, NeedsYouEvent) else None,
        )

        send_to = ("telegram", "whatsapp")
        send_now(
            Outgoing(1, 1, USER, "Gap scan", "Question: Buy SBIN?", "Buy SBIN?", send_to=send_to),
            list(send_to),
        )

        (ping,) = pings
        assert (ping.kind, ping.subject, ping.text) == ("question", "Gap scan", "Buy SBIN?")
        assert set(ping.skip) == {"whatsapp"}

    def test_a_question_only_a_stopped_telegram_bot_was_to_carry_pings_the_other_channels(
        self,
        channels: dict[str, Channel],
        phones: dict[str, list[tuple[Any, ...]]],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(telegram_module.telegram_alert_service, "is_bot_active", lambda: False)
        pings: list[Any] = []
        monkeypatch.setattr(
            inbox_module.bus,
            "publish",
            lambda event: pings.append(event) if isinstance(event, NeedsYouEvent) else None,
        )

        send_now(
            Outgoing(
                1, 1, USER, "Gap scan", "Question: Buy SBIN?", "Buy SBIN?", send_to=("telegram",)
            ),
            ["telegram"],
        )

        (ping,) = pings
        assert "whatsapp" not in ping.skip
        assert "slack" not in ping.skip

    def test_a_report_without_a_question_pings_nobody_when_it_fails(
        self,
        channels: dict[str, Channel],
        phones: dict[str, list[tuple[Any, ...]]],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(telegram_module.telegram_alert_service, "is_bot_active", lambda: False)
        pings: list[Any] = []
        monkeypatch.setattr(inbox_module.bus, "publish", pings.append)

        send_now(Outgoing(1, 1, USER, "Gap scan", "All quiet."), ["telegram"])

        assert pings == []


class TestWorkers:
    def test_draining_waits_until_every_report_is_sent(self, channels: dict[str, Channel]) -> None:
        routine = {"id": 1, "options": {"send_to": ["slack", "discord"], "send_places": WEBHOOKS}}
        report_delivery.deliver(1, routine, USER, "Scan", "Found it.")

        assert report_delivery.drain(10) is True
        assert channels["slack"].sent == channels["discord"].sent == ["Scan\n\nFound it."]

    def test_a_store_going_away_lets_a_send_finish_and_drops_what_had_not_started(
        self, channels: dict[str, Channel], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        release = threading.Event()
        started = threading.Event()
        stalled = channels["slack"]
        sent = stalled.send_text

        def stall(text: str, *, wait: bool) -> DeliveryResult:
            started.set()
            release.wait(30)
            return sent(text, wait=wait)

        monkeypatch.setattr(stalled, "send_text", stall)
        routine = {"id": 1, "options": {"send_to": ["slack"], "send_places": WEBHOOKS}}
        report_delivery.deliver(1, routine, USER, "Scan", "First.")
        report_delivery.deliver(2, routine, USER, "Scan", "Second.")
        assert started.wait(10)

        report_delivery.forget_waiting(0.05)
        release.set()

        assert report_delivery.drain(10) is True
        assert stalled.sent == ["Scan\n\nFirst."]

    def test_a_stalled_channel_never_delays_the_others(
        self, channels: dict[str, Channel], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        release = threading.Event()
        stalled = channels["slack"]
        sent = stalled.send_text

        def stall(text: str, *, wait: bool) -> DeliveryResult:
            release.wait(30)
            return sent(text, wait=wait)

        monkeypatch.setattr(stalled, "send_text", stall)
        routine = {"id": 1, "options": {"send_to": ["slack", "discord"], "send_places": WEBHOOKS}}
        try:
            assert report_delivery.deliver(1, routine, USER, "Scan", "Found it.") is True
            assert check_back_tests.wait_until(
                lambda: channels["discord"].sent == ["Scan\n\nFound it."], 10
            )
        finally:
            release.set()

    def test_a_channel_with_too_many_reports_waiting_records_the_one_it_drops(
        self, channels: dict[str, Channel], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        release = threading.Event()
        recorded: list[tuple[Any, ...]] = []
        monkeypatch.setattr(agent_db, "record_sent", lambda *args, **_kw: recorded.append(args))
        stalled = channels["slack"]

        def stall(text: str, *, wait: bool) -> DeliveryResult:
            release.wait(30)
            return DeliveryResult(delivered=True, message="Sent.")

        monkeypatch.setattr(stalled, "send_text", stall)
        routine = {"id": 1, "options": {"send_to": ["slack"], "send_places": WEBHOOKS}}
        try:
            for run_id in range(1, 41):
                report_delivery.deliver(run_id, routine, USER, "Scan", "Found it.")
            dropped = [args for args in recorded if "waiting" in str(args[-1].get("slack", ""))]
            assert dropped
        finally:
            release.set()
