"""A report chosen for the trader's Slack or Discord direct message is never sent to the
alert channel's webhook, which others read, whatever became of the direct message since."""

from __future__ import annotations

import types
from typing import Any

import pytest
import test_agent_bots as bot_tests
import test_agent_chat_app_routes as route_tests
import test_agent_report_delivery as delivery_tests
from sqlalchemy.exc import OperationalError

from database import agent_db
from events.agent_events import NeedsYouEvent
from services.agent import channels as pairing
from services.agent import inbox, report_delivery, routines
from services.agent.tools import ToolContext
from services.agent.tools.check_back import CheckBackToolkit

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")

store = route_tests.store
published = route_tests.published
apps = route_tests.apps
channels = delivery_tests.channels

USER = bot_tests.USER
PRIVATE = "P&L -42,000"
KINDS = ["slack", "discord"]
WHO = {"slack": ("U1", "D1"), "discord": ("111", "222")}
TOKENS = {"slack": route_tests.SLACK_TOKENS, "discord": route_tests.DISCORD_TOKENS}


def pair(apps: types.SimpleNamespace, kind: str) -> None:
    status, body = route_tests.call(apps, "put", f"/chat-apps/{kind}", {"tokens": TOKENS[kind]})
    assert status == 200, body
    code = pairing.new_code(USER, kind).text
    assert pairing.pair(agent_db.ChannelAccount(kind, *WHO[kind], "@t"), code).user_id == USER
    apps.platform.calls.clear()


def saved(send_to: list[str], stored: dict[str, Any] | None = None) -> dict[str, Any]:
    """A routine's options as the page saves them."""
    if stored is None:
        values = {
            "name": "Desk",
            "task": "Check my positions",
            "schedule": {"kind": "daily", "time": "09:20"},
            "options": {"send_to": send_to},
        }
        made: dict[str, Any] = routines.checked(values, creating=True, user_id=USER)["options"]
        return made
    routine = {"trigger": "schedule", "kind": "ai", "options": stored}
    changed: dict[str, Any] = routines.checked(
        {"options": {"send_to": send_to}}, creating=False, stored=routine, user_id=USER
    )["options"]
    return changed


def run_reports(
    options: dict[str, Any], monkeypatch: pytest.MonkeyPatch, question: str = ""
) -> dict[str, str]:
    """Deliver a run's report as the routine's options say: how each channel took it."""
    outcomes: dict[str, str] = {}
    monkeypatch.setattr(
        agent_db, "record_sent", lambda _run, _routine, sent, **_kw: outcomes.update(sent)
    )
    routine = {"id": 1, "options": options}
    report_delivery.deliver(1, routine, USER, "Desk", PRIVATE, question=question)
    assert report_delivery.drain(10)
    return outcomes


@pytest.mark.parametrize("kind", KINDS)
class TestTheDirectMessage:
    def test_a_report_goes_there_while_it_is_paired(
        self, apps: Any, channels: Any, monkeypatch: pytest.MonkeyPatch, kind: str
    ) -> None:
        pair(apps, kind)

        said = run_reports(saved([kind]), monkeypatch)

        assert said == {kind: report_delivery.DELIVERED}
        assert channels[kind].sent == []
        assert len(apps.platform.calls) == 1

    @pytest.mark.parametrize("how", ["disconnect", "unpair"])
    def test_once_it_is_gone_the_report_is_refused_not_sent_to_the_webhook(
        self, apps: Any, channels: Any, monkeypatch: pytest.MonkeyPatch, kind: str, how: str
    ) -> None:
        pair(apps, kind)
        options = saved([kind])
        if how == "disconnect":
            assert route_tests.call(apps, "delete", f"/chat-apps/{kind}")[0] == 200
        else:
            assert pairing.unpair(USER, kind)

        said = run_reports(options, monkeypatch)

        assert channels[kind].sent == []
        assert apps.platform.calls == []
        assert "nothing was sent" in said[kind]
        assert "Pair it again" in said[kind]

    def test_a_pairing_that_cannot_be_read_refuses_the_report(
        self, apps: Any, channels: Any, monkeypatch: pytest.MonkeyPatch, kind: str
    ) -> None:
        pair(apps, kind)
        options = saved([kind])

        def unread(*_args: Any) -> str | None:
            raise OperationalError("select", {}, Exception("database is locked"))

        monkeypatch.setattr(agent_db, "chat_of_trader", unread)

        said = run_reports(options, monkeypatch)

        assert channels[kind].sent == []
        assert "could not read" in said[kind]

    def test_saving_the_routine_again_after_it_is_gone_keeps_the_choice(
        self, apps: Any, channels: Any, monkeypatch: pytest.MonkeyPatch, kind: str
    ) -> None:
        pair(apps, kind)
        options = saved([kind])
        assert pairing.unpair(USER, kind)

        options = saved([kind, "telegram"], options)
        run_reports({**options, "send_to": [kind]}, monkeypatch)

        assert channels[kind].sent == []

    def test_a_routine_saved_without_the_choice_never_goes_to_the_webhook(
        self, apps: Any, channels: Any, monkeypatch: pytest.MonkeyPatch, kind: str
    ) -> None:
        said = run_reports({"send_to": [kind]}, monkeypatch)

        assert channels[kind].sent == []
        assert said == {kind: report_delivery.NOT_CHOSEN.format(label=kind.capitalize())}

    def test_its_question_is_not_pinged_to_the_webhook_when_it_was_not_delivered(
        self, apps: Any, channels: Any, monkeypatch: pytest.MonkeyPatch, kind: str
    ) -> None:
        pair(apps, kind)
        options = saved([kind])
        assert pairing.unpair(USER, kind)
        pings: list[NeedsYouEvent] = []
        monkeypatch.setattr(
            inbox.bus,
            "publish",
            lambda event: pings.append(event) if isinstance(event, NeedsYouEvent) else None,
        )

        run_reports(options, monkeypatch, question="Close it at -42,000?")

        (ping,) = pings
        assert kind in ping.skip and "telegram" not in ping.skip

    def test_a_check_back_and_its_change_keep_the_choice(
        self, apps: Any, channels: Any, kind: str
    ) -> None:
        pair(apps, kind)
        chat = bot_tests.conversation()
        tool = CheckBackToolkit(ToolContext(api_key="k", conversation_id=chat, user_id=USER))
        tool.check_back(note="Look again", in_minutes=30, send_to=[kind])
        (row,) = agent_db.check_backs_of(chat, USER) or []
        assert pairing.unpair(USER, kind)

        tool.check_back(change=row["id"], send_to=["telegram", kind])
        stored = agent_db.db_session.get(agent_db.AgCheckBack, row["id"])
        assert stored is not None
        also = report_delivery.also_send_of(
            {**stored.options, report_delivery.CHECK_BACK_OPTION: row["id"]}
        )
        assert also is not None and also.places == {kind: report_delivery.DIRECT}
        report_delivery.deliver_answer(
            also.check_back_id, USER, [kind], "Desk", PRIVATE, places=also.places
        )
        assert report_delivery.drain(10)

        assert channels[kind].sent == []


@pytest.mark.parametrize("kind", KINDS)
class TestTheWebhook:
    def test_chosen_before_pairing_it_stays_the_webhook_and_offers_no_answer_there(
        self, apps: Any, channels: Any, monkeypatch: pytest.MonkeyPatch, kind: str
    ) -> None:
        options = saved([kind])
        pair(apps, kind)
        held: list[Any] = []
        monkeypatch.setattr(
            report_delivery.channel_approvals, "hold_question", lambda *args: held.append(args)
        )

        said = run_reports(options, monkeypatch, question="Buy SBIN?")

        assert said == {kind: report_delivery.DELIVERED}
        (sent,) = channels[kind].sent
        assert report_delivery.ANSWER_HERE not in sent
        assert held == [] and apps.platform.calls == []

    def test_turning_it_off_and_on_after_pairing_moves_it_to_the_direct_message(
        self, apps: Any, channels: Any, monkeypatch: pytest.MonkeyPatch, kind: str
    ) -> None:
        options = saved([kind])
        pair(apps, kind)

        options = saved([kind], saved([], options))
        run_reports(options, monkeypatch)

        assert channels[kind].sent == []
        assert len(apps.platform.calls) == 1

    def test_choosing_it_while_the_pairing_cannot_be_read_is_refused(
        self, apps: Any, channels: Any, monkeypatch: pytest.MonkeyPatch, kind: str
    ) -> None:
        def unread(*_args: Any) -> str | None:
            raise OperationalError("select", {}, Exception("database is locked"))

        monkeypatch.setattr(agent_db, "chat_of_trader", unread)

        with pytest.raises(routines.RoutineRefusal, match="could not read"):
            saved([kind])
