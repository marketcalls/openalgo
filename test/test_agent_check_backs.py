"""Check-backs: a bot coming back to a chat at a time it set, to check on something."""

from __future__ import annotations

import threading
import time
import types
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import test_agent_bots as bot_tests
from agent_engines_harness import agent_app, scratch_agent_db, signed_in

import blueprints.agent as agent_routes
from database import agent_db
from database.agent_db import ChannelAccount
from limiter import limiter
from services.agent import (
    builder,
    channels,
    check_backs,
    clock,
    inbox,
    live_turns,
    prompts,
    report_delivery,
)
from services.agent.tools import ToolContext, build_toolkits
from services.agent.tools.check_back import CheckBackToolkit
from services.agent.unattended import TurnStart
from utils import stream_registry

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")

USER = bot_tests.USER
OTHER = bot_tests.OTHER
API = bot_tests.API
DONE = bot_tests.DONE
routes = bot_tests.routes

#: 10:00 IST on Monday 7 December 2026.
NOW = datetime(2026, 12, 7, 4, 30)


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    yield
    cleanup()


def conversation(user: str = USER, bot_id: int | None = None) -> int:
    return bot_tests.conversation(user, bot_id)


def stored(chat: int, *, due: datetime = NOW, note: str = "NIFTY at 24000", **values: Any) -> int:
    row, failure = agent_db.add_check_back(
        values.get("user", USER), values.get("bot_id"), chat, note, due, values.get("options")
    )
    assert row is not None, failure
    return int(row["id"])


def status_of(check_back_id: int) -> tuple[str, str | None]:
    row = agent_db.db_session.get(agent_db.AgCheckBack, check_back_id)
    assert row is not None
    agent_db.db_session.refresh(row)
    return str(row.status), None if row.outcome is None else str(row.outcome)


def paired_app(kind: str, *, bot_id: int | None = None, conversation_id: int | None) -> None:
    """The trader's chat app, paired to ``bot_id`` with its messages going to ``conversation_id``."""
    account = ChannelAccount(kind, f"{kind}-1", f"{kind}-1", "@trader")
    assert channels.pair(account, channels.new_code(USER, kind).text).user_id == USER
    assert agent_db.point_channel(USER, kind, bot_id, conversation_id)


def toolkit(chat: int | None, **values: Any) -> CheckBackToolkit:
    return CheckBackToolkit(ToolContext(api_key="k", conversation_id=chat, user_id=USER, **values))


STARTED = TurnStart(started=True)


class Starter:
    """A turn starter that records what it was asked and answers ``outcome``."""

    def __init__(self, outcome: TurnStart = STARTED) -> None:
        self.outcome = outcome
        self.asked: list[tuple[str, int, str, dict]] = []

    def __call__(self, user: str, chat: int, message: str, options: dict, origin: str) -> TurnStart:
        assert origin == check_backs.ORIGIN
        self.asked.append((user, chat, message, options))
        return self.outcome


class TestWhen:
    @pytest.mark.parametrize(
        ("at", "minutes", "due"),
        [
            ("10:30", 0, datetime(2026, 12, 7, 5, 0)),
            ("09:15", 0, datetime(2026, 12, 8, 3, 45)),
            ("2026-12-09 15:20", 0, datetime(2026, 12, 9, 9, 50)),
            ("", 45, NOW + timedelta(minutes=45)),
        ],
    )
    def test_a_time_is_ist_and_a_clock_time_already_past_is_tomorrow_s(
        self, at: str, minutes: int, due: datetime
    ) -> None:
        assert check_backs.due_time(at, minutes, NOW) == due

    @pytest.mark.parametrize(
        ("at", "minutes", "says"),
        [
            ("", 0, "one of the two"),
            ("10:30", 5, "one of the two"),
            ("soon", 0, "HH:MM"),
            ("25:00", 0, "is not a time"),
            ("2026-12-07 10:00", 0, "at least a minute"),
            ("2027-02-01 10:00", 0, "at most 30 days"),
        ],
    )
    def test_a_time_that_cannot_be_one_is_refused_with_why(
        self, at: str, minutes: int, says: str
    ) -> None:
        with pytest.raises(check_backs.CheckBackRefusal, match=says):
            check_backs.due_time(at, minutes, NOW)

    def test_the_opening_says_when_it_was_set_for_and_how_late_it_starts(self) -> None:
        row = agent_db.DueCheckBack(
            id=1, user_id=USER, conversation_id=1, note="NIFTY at 24000", due_at=NOW, options={}
        )

        on_time = check_backs.opening(row, NOW + timedelta(seconds=30))
        late = check_backs.opening(row, NOW + timedelta(minutes=40))

        assert "10:00 IST on Mon 7 Dec" in on_time and "NIFTY at 24000" in on_time
        assert "late" not in on_time
        assert "40 minutes after its time" in late


@pytest.mark.usefixtures("store")
class TestTool:
    def test_setting_one_stores_it_with_the_turn_s_switches(self) -> None:
        chat = conversation()

        reply = toolkit(chat, trading_enabled=True, web_search_enabled=False).check_back(
            note="  Has  NIFTY held 24000? ", in_minutes=30
        )

        (row,) = agent_db.check_backs_of(chat, USER) or []
        assert row["note"] == "Has NIFTY held 24000?"
        assert f"Check-back #{row['id']} is set for" in reply
        stored_row = agent_db.db_session.get(agent_db.AgCheckBack, row["id"])
        assert stored_row is not None
        assert stored_row.options == {"trading_enabled": True, "web_search": False, "send_to": []}

    def test_it_is_sent_nowhere_else_by_default_even_with_the_bot_s_chat_apps(self) -> None:
        chat = conversation()
        paired_app("telegram", conversation_id=None)

        toolkit(chat).check_back(note="Has NIFTY held?", in_minutes=30)

        (row,) = agent_db.check_backs_of(chat, USER) or []
        assert row["send_to"] == []

    def test_one_set_from_a_chat_app_s_chat_goes_back_to_that_app(self) -> None:
        chat = conversation()
        paired_app("telegram", conversation_id=chat)

        toolkit(chat).check_back(note="Has NIFTY held?", in_minutes=30)

        (row,) = agent_db.check_backs_of(chat, USER) or []
        assert row["send_to"] == ["telegram"]

    def test_where_it_is_also_sent_is_chosen_and_changed_from_the_chat(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(report_delivery, "set_up", lambda _name: True)
        chat = conversation()

        toolkit(chat).check_back(note="Has NIFTY held?", in_minutes=30, send_to=["slack"])
        (row,) = agent_db.check_backs_of(chat, USER) or []
        assert row["send_to"] == ["slack"]

        reply = toolkit(chat).check_back(change=row["id"], send_to=["telegram", "slack"])

        assert "also sent to Telegram and Slack" in reply
        (row,) = agent_db.check_backs_of(chat, USER) or []
        assert row["send_to"] == ["telegram", "slack"]

    def test_a_chat_keeps_a_chosen_channel_that_stopped_being_set_up(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(report_delivery, "set_up", lambda name: name != "slack")
        chat = conversation()
        due = stored(chat, due=NOW + timedelta(days=1), options={"send_to": ["slack"]})

        reply = toolkit(chat).check_back(change=due, send_to=["telegram", "slack"])

        assert "also sent to Telegram and Slack" in reply
        (row,) = agent_db.check_backs_of(chat, USER) or []
        assert row["send_to"] == ["telegram", "slack"]

    def test_an_unknown_channel_is_refused_and_says_which(self) -> None:
        chat = conversation()

        reply = toolkit(chat).check_back(note="x", in_minutes=30, send_to=["pager"])

        assert reply.count("Not set.") == 1 and "pager" in reply
        assert agent_db.check_backs_of(chat, USER) == []

    def test_a_note_is_needed_and_a_bad_time_sets_nothing(self) -> None:
        chat = conversation()

        assert "Not set. Say what to check" in toolkit(chat).check_back(in_minutes=5)
        assert "Not set." in toolkit(chat).check_back(note="x", at="later")
        assert agent_db.check_backs_of(chat, USER) == []

    def test_a_chat_waits_on_at_most_ten(self) -> None:
        chat = conversation()
        for minute in range(agent_db.CHECK_BACKS_PER_CHAT):
            assert "is set" in toolkit(chat).check_back(note="x", in_minutes=minute + 5)

        reply = toolkit(chat).check_back(note="one more", in_minutes=90)

        assert "already has 10 check-backs waiting" in reply

    def test_cancel_drops_one_set_in_this_chat_only(self) -> None:
        chat, elsewhere = conversation(), conversation()
        mine, theirs = stored(chat), stored(elsewhere)

        assert "is cancelled" in toolkit(chat).check_back(cancel=mine)
        assert toolkit(chat).check_back(cancel=theirs) == toolkit(chat)._reply(
            agent_db.CHECK_BACK_NOT_FOUND
        )
        assert status_of(mine)[0] == "cancelled"
        assert status_of(theirs)[0] == "pending"

    def test_a_turn_with_no_chat_sets_nothing(self) -> None:
        assert "no chat to come back to" in toolkit(None).check_back(note="x", in_minutes=5)

    def test_it_is_offered_on_the_typed_surfaces_only(self) -> None:
        def names(surface: str) -> set[str]:
            context = ToolContext(api_key="k", conversation_id=1, surface=surface)
            return {kit.name for kit in build_toolkits(context)}

        assert check_backs.TOOLKIT in names("chat")
        assert check_backs.TOOLKIT in names("chart")
        assert check_backs.TOOLKIT not in names("voice")


@pytest.mark.usefixtures("store")
class TestClock:
    def test_a_due_one_starts_once_in_its_chat_with_its_switches(self) -> None:
        chat = conversation()
        due = stored(chat, options={"trading_enabled": True})
        stored(chat, due=NOW + timedelta(hours=1))
        starter = Starter()

        assert check_backs.run_due(starter, NOW) == 1
        assert check_backs.run_due(starter, NOW) == 0

        ((user, asked_chat, message, options),) = starter.asked
        assert (user, asked_chat, options) == (
            USER,
            chat,
            {"trading_enabled": True, "check_back": due},
        )
        assert message.startswith("[Check back]") and "NIFTY at 24000" in message
        assert status_of(due)[0] == "started"

    def test_a_busy_chat_is_tried_again_after_a_short_wait(self) -> None:
        chat = conversation()
        due = stored(chat)
        busy = Starter(TurnStart(busy=True))

        check_backs.run_due(busy, NOW)
        check_backs.run_due(busy, NOW + timedelta(seconds=5))
        started = Starter()
        check_backs.run_due(started, NOW + check_backs.RETRY)

        assert len(busy.asked) == 1
        assert len(started.asked) == 1
        assert status_of(due)[0] == "started"

    def test_a_refused_turn_is_tried_each_minute_for_an_hour_then_fails_with_why(self) -> None:
        due = stored(conversation())
        refused = Starter(TurnStart(reason="No API key"))

        check_backs.run_due(refused, NOW)
        check_backs.run_due(refused, NOW + timedelta(seconds=30))
        assert len(refused.asked) == 1
        assert status_of(due) == ("pending", "No API key")

        check_backs.run_due(refused, NOW + check_backs.REFUSED_RETRY)
        assert len(refused.asked) == 2
        check_backs.run_due(refused, NOW + check_backs.REFUSED_FOR)

        assert len(refused.asked) == 3
        assert status_of(due) == ("failed", "No API key")

    def test_a_refused_turn_that_starts_on_a_retry_is_started(self) -> None:
        due = stored(conversation())

        check_backs.run_due(Starter(TurnStart(reason="Spend cap reached")), NOW)
        check_backs.run_due(Starter(), NOW + check_backs.REFUSED_RETRY)

        assert status_of(due)[0] == "started"

    def test_a_start_that_raises_waits_to_retry_that_one_and_starts_the_rest(self) -> None:
        chat = conversation()
        first, second = stored(chat), stored(chat, note="second")
        calls: list[str] = []

        def start(_user: str, _chat: int, message: str, _options: dict, _origin: str) -> TurnStart:
            calls.append(message)
            if len(calls) == 1:
                raise RuntimeError("boom")
            return TurnStart(started=True)

        assert check_backs.run_due(start, NOW) == 1
        assert status_of(first) == ("pending", "The turn could not start.")
        assert status_of(second)[0] == "started"

    def test_one_missed_by_more_than_twelve_hours_fails_without_a_turn(self) -> None:
        due = stored(conversation())
        starter = Starter()

        check_backs.run_due(starter, NOW + check_backs.LATE_LIMIT + timedelta(minutes=1))

        assert starter.asked == []
        status, outcome = status_of(due)
        assert status == "failed" and outcome and outcome.startswith("Missed")

    def test_one_a_stop_caught_while_starting_is_failed_never_started_again(self) -> None:
        due = stored(conversation())
        assert agent_db.claim_check_back(due)

        assert agent_db.fail_interrupted_check_backs(check_backs.INTERRUPTED) == 1
        starter = Starter()
        check_backs.run_due(starter, NOW)

        assert starter.asked == []
        assert status_of(due) == ("failed", check_backs.INTERRUPTED)

    def test_a_claimed_one_cannot_be_claimed_again(self) -> None:
        due = stored(conversation())

        assert agent_db.claim_check_back(due) is True
        assert agent_db.claim_check_back(due) is False

    def test_a_tick_never_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def broken(*_args: Any) -> int:
            raise RuntimeError("boom")

        monkeypatch.setattr(check_backs, "due_work", broken)

        clock.tick(Starter(), NOW)

    def test_deleting_the_chat_or_the_bot_deletes_its_check_backs(self) -> None:
        bot = bot_tests.new_bot()
        chat, bots_chat = conversation(), conversation(bot_id=bot["id"])
        stored(chat)
        stored(bots_chat, bot_id=bot["id"])

        assert agent_db.delete_conversation(chat, USER) == (True, None)
        assert agent_db.delete_bot(bot["id"], USER) == (True, None)

        assert agent_db.db_session.query(agent_db.AgCheckBack).count() == 0


@pytest.mark.usefixtures("store")
class TestSection:
    def test_the_bot_is_shown_what_it_set_in_this_chat(self) -> None:
        chat = conversation()
        due = stored(chat, due=NOW + timedelta(hours=1))

        section = check_backs.section(chat, USER)

        assert section is not None
        assert f"#{due} at 11:00 IST on Mon 7 Dec: NIFTY at 24000" in section.body

    def test_a_chat_with_none_waiting_has_no_section(self) -> None:
        chat = conversation()
        agent_db.cancel_check_back(stored(chat), chat, USER)

        assert check_backs.section(chat, USER) is None
        assert check_backs.section(None, USER) is None


@pytest.mark.usefixtures("store")
class TestRoutes:
    def test_a_chat_lists_and_cancels_its_own(self, routes: Any) -> None:
        chat = conversation()
        due = stored(chat)

        assert (
            bot_tests.call(routes, "get", f"/conversations/{chat}/check-backs")[1]["data"][0]["id"]
            == due
        )
        status, _body = bot_tests.call(routes, "delete", f"/conversations/{chat}/check-backs/{due}")

        assert status == 200
        assert status_of(due)[0] == "cancelled"
        assert bot_tests.call(routes, "get", f"/conversations/{chat}/check-backs")[1]["data"] == []

    def test_the_page_changes_where_one_is_also_sent(
        self, routes: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(report_delivery, "set_up", lambda name: name != "discord")
        chat = conversation()
        due = stored(chat, due=NOW + timedelta(days=1))
        path = f"/conversations/{chat}/check-backs/{due}"

        status, body = bot_tests.call(routes, "patch", path, {"send_to": ["slack"]})
        refused, said = bot_tests.call(routes, "patch", path, {"send_to": ["discord"]})

        assert status == 200, body
        assert refused == 400 and "not set up" in said["message"]
        (row,) = bot_tests.call(routes, "get", f"/conversations/{chat}/check-backs")[1]["data"]
        assert row["send_to"] == ["slack"]

    def test_a_chosen_channel_that_stopped_being_set_up_may_stay(
        self, routes: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(report_delivery, "set_up", lambda _name: True)
        chat = conversation()
        due = stored(chat, due=NOW + timedelta(days=1))
        path = f"/conversations/{chat}/check-backs/{due}"
        assert bot_tests.call(routes, "patch", path, {"send_to": ["slack"]})[0] == 200
        monkeypatch.setattr(report_delivery, "set_up", lambda name: name != "slack")

        status, body = bot_tests.call(routes, "patch", path, {"send_to": ["telegram", "slack"]})

        assert status == 200, body
        assert body["data"]["send_to"] == ["telegram", "slack"]

    def test_another_trader_s_chat_is_not_found(self, routes: Any) -> None:
        theirs = conversation(OTHER)
        due = stored(theirs, user=OTHER)
        assert (
            bot_tests.call(
                routes, "patch", f"/conversations/{theirs}/check-backs/{due}", {"send_to": []}
            )[0]
            == 404
        )

        assert bot_tests.call(routes, "get", f"/conversations/{theirs}/check-backs")[0] == 404
        assert (
            bot_tests.call(routes, "delete", f"/conversations/{theirs}/check-backs/{due}")[0] == 404
        )
        assert status_of(due)[0] == "pending"


def wait_until(check: Callable[[], bool], seconds: float = 10) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.02)
    return check()


@pytest.fixture
def unattended(monkeypatch: pytest.MonkeyPatch, store: None) -> Iterator[Any]:
    """The chat route on a default API model whose answers wait for ``release``."""
    monkeypatch.setattr(limiter, "enabled", False)
    monkeypatch.setattr(agent_routes, "_openalgo_api_key", lambda _username: "oa-test-key")
    built: list[tuple[ToolContext, dict]] = []

    def build_agent(asked: ToolContext, **kwargs: Any) -> object:
        built.append((asked, kwargs))
        return object()

    monkeypatch.setattr(agent_routes.builder, "build_agent", build_agent)
    stream_registry._reset_for_tests()
    live_turns._reset_for_tests()
    release = threading.Event()

    def stream_run(*_args: Any, **_kwargs: Any) -> Iterator[str]:
        release.wait(10)
        yield DONE

    monkeypatch.setattr(agent_routes.agent_stream, "stream_run", stream_run)
    bot_tests.model_row("default-model")
    (model,) = agent_db.list_models()
    assert agent_db.record_model_test(model["id"], True) == (True, None)
    assert agent_db.set_default_model(model["id"]) == (True, None)
    app = agent_app()
    with app.app_context():
        yield types.SimpleNamespace(
            app=app, client=signed_in(app, USER), release=release, built=built
        )
    release.set()
    live_turns._reset_for_tests()
    stream_registry._reset_for_tests()


class TestUnattendedTurn:
    def test_its_answer_is_also_sent_where_it_was_chosen_and_says_how_it_went(
        self, unattended: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        chat = conversation()
        due = stored(chat, options={"send_to": ["telegram", "slack"]})
        sent: list[tuple[str, str]] = []

        def send_one(name: str, _user: str, text: str, _place: str | None = None) -> str:
            sent.append((name, text))
            return report_delivery.DELIVERED if name == "telegram" else "Slack refused it."

        def stream_run(*_args: Any, **_kwargs: Any) -> Iterator[str]:
            yield 'data: {"type": "token", "delta": "NIFTY held 24,000."}\n\n'
            yield DONE

        monkeypatch.setattr(report_delivery, "send_one", send_one)
        monkeypatch.setattr(agent_routes.agent_stream, "stream_run", stream_run)

        outcome = agent_routes.start_unattended_turn(
            USER,
            chat,
            "[Check back] Has NIFTY held 24,000?",
            {"send_to": ["telegram", "slack"], "check_back": due},
            "check_back",
        )

        assert outcome == TurnStart(started=True)
        assert wait_until(lambda: len(sent) == 2)
        assert sorted(name for name, _text in sent) == ["slack", "telegram"]
        assert all("NIFTY held 24,000." in text for _name, text in sent)

        def kept() -> Any:
            agent_db.db_session.expire_all()
            (row,) = agent_db.check_backs_of(chat, USER) or []
            return row["sent"]

        assert wait_until(lambda: kept() == {"telegram": "delivered", "slack": "Slack refused it."})

    def test_one_also_sent_as_text_is_told_in_its_prompt_and_its_heading_stays_its_own(
        self, unattended: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        chat = conversation()
        stored(chat, options={"send_to": ["telegram"]})
        headings: list[str] = []

        def deliver_answer(
            _id: int, _user: str, _to: Any, heading: str, _answer: str, *, places: Any
        ) -> None:
            headings.append(heading)

        def stream_run(*_args: Any, **_kwargs: Any) -> Iterator[str]:
            yield 'data: {"type": "token", "delta": "NIFTY held 24,000."}\n\n'
            yield DONE

        monkeypatch.setattr(report_delivery, "deliver_answer", deliver_answer)
        monkeypatch.setattr(agent_routes.agent_stream, "stream_run", stream_run)

        assert check_backs.run_due(agent_routes.start_unattended_turn, NOW) == 1

        assert wait_until(lambda: len(headings) == 1)
        (opening,) = [row for row in agent_db.list_messages(chat) if row["role"] == "user"]
        assert opening["content"] == (
            f"[Check back] Check-back set for {check_backs.label(NOW)}: NIFTY at 24000"
        )
        assert headings == [inbox.subject_of(opening["content"])]
        assert "chat apps" not in headings[0]
        ((asked, _kwargs),) = unattended.built
        assert prompts.SENT_AS_TEXT_SECTION in builder.tool_prompt_sections(asked)

    def test_one_only_in_its_chat_is_not_told_it_is_sent_as_text(self, unattended: Any) -> None:
        chat = conversation()
        stored(chat)
        unattended.release.set()

        assert check_backs.run_due(agent_routes.start_unattended_turn, NOW) == 1

        assert wait_until(lambda: not live_turns.busy(chat, USER))
        ((asked, _kwargs),) = unattended.built
        assert prompts.SENT_AS_TEXT_SECTION not in builder.tool_prompt_sections(asked)

    def test_it_answers_in_the_chat_with_no_page_and_marks_its_message(
        self, unattended: Any
    ) -> None:
        chat = conversation()

        outcome = agent_routes.start_unattended_turn(
            USER,
            chat,
            "[Check back] look again",
            {"trading_enabled": True, "web_search": False},
            "check_back",
        )
        unattended.release.set()

        assert outcome == TurnStart(started=True)
        assert wait_until(lambda: not live_turns.busy(chat, USER))
        (opening,) = [row for row in agent_db.list_messages(chat) if row["role"] == "user"]
        assert (opening["content"], opening["origin"]) == ("[Check back] look again", "check_back")
        ((asked, _kwargs),) = unattended.built
        assert asked.trading_enabled is True
        assert asked.web_search_enabled is False

    def test_its_search_boundary_is_the_trader_s_own_words_never_the_bot_s(
        self, unattended: Any
    ) -> None:
        chat = conversation()
        agent_db.add_message(chat, "user", "Watch NIFTY 24000")
        agent_db.add_message(chat, "assistant", "Will do")
        agent_db.add_message(chat, "user", "[Check back] earlier-model-words", origin="check_back")

        agent_routes.start_unattended_turn(
            USER, chat, "[Check back] model-chosen-words", {}, "check_back"
        )
        unattended.release.set()

        assert wait_until(lambda: not live_turns.busy(chat, USER))
        ((asked, _kwargs),) = unattended.built
        assert asked.extras["user_message"] == "Watch NIFTY 24000"
        history = asked.extras.get("operator_history", "")
        assert "Watch NIFTY 24000" in history
        assert "model" not in history

    def test_a_routine_s_run_searches_with_the_words_it_was_started_with(
        self, unattended: Any
    ) -> None:
        chat = conversation()

        agent_routes.start_unattended_turn(
            USER,
            chat,
            "[Routine] News. Task: model-written-words",
            {"search_words": "Read SBIN news"},
            "routine",
        )
        unattended.release.set()

        assert wait_until(lambda: not live_turns.busy(chat, USER))
        ((asked, _kwargs),) = unattended.built
        assert asked.extras["user_message"] == "Read SBIN news"

    def test_a_message_from_nobody_known_is_refused(self, store: None) -> None:
        stored_row, failure = agent_db.add_message(conversation(), "user", "x", origin="robot")

        assert stored_row is None and failure == "Unknown message origin 'robot'"

    def test_a_chat_already_answering_is_busy(self, unattended: Any) -> None:
        chat = conversation()
        first = agent_routes.start_unattended_turn(USER, chat, "first", {}, "check_back")

        second = agent_routes.start_unattended_turn(USER, chat, "second", {}, "check_back")

        assert first.started is True
        assert second.busy is True and second.started is False
        unattended.release.set()

    def test_a_chat_that_is_gone_says_so(self, unattended: Any) -> None:
        outcome = agent_routes.start_unattended_turn(USER, 999, "x", {}, "check_back")

        assert outcome.started is False and outcome.busy is False
        assert outcome.reason == agent_routes.NOT_FOUND

    def test_a_turn_in_a_chat_with_one_waiting_is_shown_it(self, unattended: Any) -> None:
        chat = conversation()
        stored(chat, due=check_backs.utcnow() + timedelta(hours=1))
        unattended.release.set()

        response = unattended.client.post(
            f"{API}/chat/stream", json={"message": "Hi", "conversation_id": chat}
        )
        response.get_data()

        ((_asked, kwargs),) = unattended.built
        keys = [section.key for section in kwargs["extra_sections"]]
        assert check_backs.SECTION_KEY in keys
