"""Routines: a bot doing a task on a schedule, each run in a new chat of its own."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import test_agent_bots as bot_tests
import test_agent_check_backs as check_back_tests
from agent_engines_harness import scratch_agent_db

from database import agent_db
from services.agent import live_turns, routines
from services.agent import routine_schedule as schedules
from services.agent.tools import ToolContext
from services.agent.tools import routines as routine_tools
from services.agent.tools.check_back import CheckBackToolkit
from services.agent.tools.routines import RoutinesToolkit
from services.agent.unattended import TurnStart

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")

USER = bot_tests.USER
OTHER = bot_tests.OTHER
routes = bot_tests.routes
unattended = check_back_tests.unattended
wait_until = check_back_tests.wait_until

#: 10:00 IST on Monday 7 December 2026.
NOW = datetime(2026, 12, 7, 4, 30)
#: 09:20 IST that morning.
MORNING = datetime(2026, 12, 7, 3, 50)
WEEKDAYS_0920 = {"kind": "daily", "at": "09:20", "days": "12345"}
HOLIDAY = date(2026, 12, 8)


def open_every_day(_day: date) -> bool:
    return True


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    monkeypatch.setattr(routines, "trading_day", lambda day: day != HOLIDAY)
    yield
    cleanup()


def made(
    *,
    schedule: dict | None = None,
    bot_id: int | None = None,
    created: datetime = NOW - timedelta(days=3),
    user: str = USER,
) -> int:
    values = routines.checked(
        {"name": "Open check", "task": "Check my positions", "schedule": schedule or WEEKDAYS_0920},
        creating=True,
        now_utc=created,
    )
    routine, failure = agent_db.create_routine(user, bot_id, values)
    assert routine is not None, failure
    agent_db.db_session.query(agent_db.AgRoutine).filter_by(id=routine["id"]).update(
        {"created_at": created}
    )
    agent_db.db_session.commit()
    return int(routine["id"])


def runs(routine_id: int) -> list[tuple[str, str | None]]:
    return [
        (run["status"], run["outcome"]) for run in agent_db.routine_runs(routine_id, USER) or []
    ]


def chats_of(user: str) -> int:
    """Every chat of ``user``, a run's own included, which the sidebar leaves out."""
    return agent_db.db_session.query(agent_db.AgConversation).filter_by(user_id=user).count()


class Starter:
    def __init__(self, outcome: TurnStart = check_back_tests.STARTED) -> None:
        self.outcome = outcome
        self.asked: list[tuple[str, int, str, dict, str]] = []

    def __call__(self, user: str, chat: int, message: str, options: dict, origin: str) -> TurnStart:
        self.asked.append((user, chat, message, options, origin))
        return self.outcome


def tool(**values: Any) -> RoutinesToolkit:
    return RoutinesToolkit(ToolContext(api_key="k", conversation_id=1, user_id=USER, **values))


class TestSchedule:
    @pytest.mark.parametrize(
        ("raw", "says"),
        [
            ({"kind": "weekly", "at": "09:20"}, "once, daily, interval or cron"),
            ({"kind": "daily", "at": "9.20"}, "HH:MM"),
            ({"kind": "daily", "at": "24:00"}, "HH:MM"),
            ({"kind": "daily", "at": "09:20", "days": "8"}, "weekday numbers"),
            ({"kind": "daily", "at": "09:20", "days": ""}, "at least one day"),
            (
                {
                    "kind": "interval",
                    "at": "09:15",
                    "until": "15:30",
                    "every_minutes": 15,
                    "days": "",
                },
                "at least one day",
            ),
            ({"kind": "once", "at": "09:20"}, "YYYY-MM-DD HH:MM"),
            ({"kind": "interval", "at": "09:15", "until": "15:30", "every_minutes": 0}, "1 to 720"),
            (
                {"kind": "interval", "at": "09:15", "until": "15:30", "every_minutes": "15"},
                "1 to 720",
            ),
            ({**WEEKDAYS_0920, "trading_days": "false"}, "true or false"),
            ({"kind": "cron", "cron": "0 8 * *"}, "five fields"),
            ({"kind": "cron", "cron": "0 24 * * *"}, "hour of a cron line is 0 to 23"),
            ({"kind": "cron", "cron": "0 8 W * *"}, "not a day of the month"),
            ({"kind": "once", "at": "2026-12-09 15:20", "repeat": 3}, "runs once"),
            ({**WEEKDAYS_0920, "repeat": True}, "how many runs"),
            ({"kind": "interval", "at": "15:30", "until": "09:15", "every_minutes": 15}, "later"),
        ],
    )
    def test_a_schedule_that_cannot_be_one_says_why(self, raw: dict, says: str) -> None:
        with pytest.raises(schedules.ScheduleRefusal, match=says):
            schedules.checked(raw)

    def test_a_weekday_time_is_due_on_weekdays_only(self) -> None:
        weekdays = schedules.checked(WEEKDAYS_0920)
        sunday = datetime(2026, 12, 6, 6, 0)

        assert schedules.latest_due(weekdays, NOW, NOW - timedelta(days=3), open_every_day) == (
            MORNING
        )
        assert (
            schedules.latest_due(weekdays, sunday, sunday - timedelta(days=1), open_every_day)
            is None
        )

    def test_trading_days_skip_a_holiday(self) -> None:
        on_trading_days = schedules.checked({**WEEKDAYS_0920, "trading_days": True})

        (after_holiday,) = schedules.upcoming(
            on_trading_days, NOW, lambda day: day != HOLIDAY, count=1
        )

        assert after_holiday == datetime(2026, 12, 9, 3, 50)

    def test_an_interval_is_due_at_its_newest_step(self) -> None:
        market = schedules.checked(
            {"kind": "interval", "at": "09:15", "until": "15:30", "every_minutes": 15}
        )

        due = schedules.latest_due(market, NOW + timedelta(minutes=7), MORNING, open_every_day)

        assert due == NOW
        assert schedules.upcoming(market, NOW, open_every_day, count=2) == [
            NOW + timedelta(minutes=15),
            NOW + timedelta(minutes=30),
        ]

    @pytest.mark.parametrize(
        ("raw", "words"),
        [
            (WEEKDAYS_0920, "Weekdays at 09:20 IST"),
            (
                {**WEEKDAYS_0920, "days": "1234567", "trading_days": True},
                "Every day at 09:20 IST, on trading days",
            ),
            ({"kind": "daily", "at": "18:00", "days": "15"}, "Mon, Fri at 18:00 IST"),
            (
                {"kind": "interval", "at": "09:15", "until": "15:30", "every_minutes": 15},
                "Every 15 minutes from 09:15 to 15:30 IST, weekdays",
            ),
            ({"kind": "once", "at": "2026-12-09 15:20"}, "Once, at 15:20 IST on Wed 9 Dec 2026"),
        ],
    )
    def test_a_schedule_is_said_in_words(self, raw: dict, words: str) -> None:
        assert schedules.describe(schedules.checked(raw)) == words


@pytest.mark.usefixtures("store")
class TestClock:
    def test_a_due_routine_runs_once_in_a_new_chat_of_its_bot(self) -> None:
        bot = bot_tests.new_bot()
        routine = made(bot_id=bot["id"])
        starter = Starter()

        assert routines.run_due(starter, NOW) == 1
        assert routines.run_due(starter, NOW + timedelta(seconds=15)) == 0

        ((user, chat, message, options, origin),) = starter.asked
        assert (user, origin) == (USER, routines.ORIGIN)
        assert message.startswith("[Routine] Open check, the run for 09:20 IST on Mon 7 Dec.")
        assert "Task: Check my positions" in message and "40 minutes after its time" in message
        assert options == {"web_search": True, "trading_enabled": False, "search_words": ""}
        opened = agent_db.get_conversation(chat, USER)
        assert opened is not None and opened.bot_id == bot["id"]
        assert opened.title == "Open check, Mon 7 Dec 09:20"
        ((status, _outcome),) = runs(routine)
        assert status == "started"

    def test_a_run_searches_with_the_words_the_trader_typed(self) -> None:
        values = routines.checked(
            {"name": "News", "task": "Read SBIN news", "schedule": WEEKDAYS_0920},
            creating=True,
            now_utc=NOW - timedelta(days=3),
        )
        routine, failure = agent_db.create_routine(
            USER, None, routines.with_search_words(values, "Read SBIN news")
        )
        assert routine is not None, failure
        agent_db.db_session.query(agent_db.AgRoutine).filter_by(id=routine["id"]).update(
            {"created_at": NOW - timedelta(days=3)}
        )
        agent_db.db_session.commit()
        starter = Starter()

        routines.run_due(starter, NOW)

        ((_user, _chat, _message, options, _origin),) = starter.asked
        assert options["search_words"] == "Read SBIN news"

    def test_a_time_before_the_routine_was_made_never_runs(self) -> None:
        made(created=NOW - timedelta(minutes=5))
        starter = Starter()

        assert routines.run_due(starter, NOW) == 0
        assert starter.asked == []

    def test_only_the_newest_time_runs_after_a_stop_and_one_too_late_is_missed(self) -> None:
        late = made(
            schedule={"kind": "interval", "at": "09:15", "until": "15:30", "every_minutes": 15},
            created=NOW - timedelta(hours=1),
        )
        missed = made(created=NOW - timedelta(days=2))
        starter = Starter()

        routines.run_due(starter, NOW + timedelta(days=1, hours=13))

        assert len(starter.asked) == 1
        assert [status for status, _ in runs(late)] == ["started"]
        ((status, outcome),) = runs(missed)
        assert status == "missed" and outcome and outcome.startswith("Missed")

    def test_a_time_behind_a_run_still_answering_is_skipped(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        routine = made(
            schedule={"kind": "interval", "at": "09:15", "until": "15:30", "every_minutes": 15}
        )
        routines.run_due(Starter(), NOW)
        monkeypatch.setattr(live_turns, "busy", lambda *_args: True)
        starter = Starter()

        routines.run_due(starter, NOW + timedelta(minutes=15))

        assert starter.asked == []
        assert runs(routine)[0] == ("skipped", "Skipped: the run before it was still answering.")

    def test_a_time_refused_for_busy_streams_is_tried_again(self) -> None:
        routine = made()

        routines.run_due(Starter(TurnStart(busy=True)), NOW)
        starter = Starter()
        routines.run_due(starter, NOW + timedelta(seconds=15))

        assert len(starter.asked) == 1
        assert [status for status, _ in runs(routine)] == ["started"]
        assert chats_of(USER) == 1

    def test_a_refused_run_fails_with_why_and_leaves_no_chat(self) -> None:
        routine = made()

        routines.run_due(Starter(TurnStart(reason="No API key")), NOW)

        assert runs(routine) == [("failed", "No API key")]
        assert chats_of(USER) == 0

    def test_three_failures_in_a_row_space_out_the_next_run(self) -> None:
        routine = made(
            schedule={"kind": "interval", "at": "09:15", "until": "15:30", "every_minutes": 15}
        )
        refused = Starter(TurnStart(reason="No API key"))
        for step in range(3):
            routines.run_due(refused, NOW + timedelta(minutes=15 * step))
        later = Starter()

        routines.run_due(later, NOW + timedelta(minutes=45))
        assert later.asked == []

        agent_db.db_session.query(agent_db.AgRoutine).filter_by(id=routine).update(
            {"failed_at": NOW}
        )
        agent_db.db_session.commit()
        routines.run_due(later, NOW + timedelta(hours=1, minutes=1))
        assert len(later.asked) == 1

    def test_a_one_time_routine_turns_off_after_its_run(self) -> None:
        routine = made(schedule={"kind": "once", "at": "2026-12-07 09:50"})

        routines.run_due(Starter(), NOW)

        stored = agent_db.get_routine(routine, USER)
        assert stored is not None and stored["enabled"] is False

    def test_a_one_time_run_a_stop_caught_while_starting_fails_and_turns_it_off(self) -> None:
        once = made(schedule={"kind": "once", "at": "2026-12-07 09:50"})
        daily = made()
        by_hand = made(schedule={"kind": "once", "at": "2026-12-09 09:50"})
        due = datetime(2026, 12, 7, 4, 20)
        agent_db.claim_routine_run(once, USER, due, "starting")
        agent_db.claim_routine_run(daily, USER, due, "starting")
        agent_db.claim_routine_run(by_hand, USER, due, "starting", manual=True)

        assert agent_db.fail_interrupted_routine_runs(routines.INTERRUPTED) == 3

        assert runs(once) == [("failed", routines.INTERRUPTED)]
        enabled = {
            routine: (agent_db.get_routine(routine, USER) or {}).get("enabled")
            for routine in (once, daily, by_hand)
        }
        assert enabled == {once: False, daily: True, by_hand: True}
        assert routines.run_due(Starter(), NOW + timedelta(hours=1)) == 0

    def test_a_one_time_routine_found_long_after_its_time_is_missed_and_turned_off(
        self,
    ) -> None:
        routine = made(schedule={"kind": "once", "at": "2026-12-07 09:50"})
        starter = Starter()

        routines.run_due(starter, NOW + timedelta(days=9))

        assert starter.asked == []
        ((status, _outcome),) = runs(routine)
        assert status == "missed"
        stored = agent_db.get_routine(routine, USER)
        assert stored is not None and stored["enabled"] is False

    def test_a_one_time_routine_refused_for_busy_streams_stays_on_and_runs_later(self) -> None:
        routine = made(schedule={"kind": "once", "at": "2026-12-07 09:50"})

        routines.run_due(Starter(TurnStart(busy=True)), NOW)
        waiting = agent_db.get_routine(routine, USER)
        starter = Starter()
        routines.run_due(starter, NOW + timedelta(seconds=15))

        assert waiting is not None and waiting["enabled"] is True
        assert len(starter.asked) == 1
        assert [status for status, _ in runs(routine)] == ["started"]
        stored = agent_db.get_routine(routine, USER)
        assert stored is not None and stored["enabled"] is False

    def test_an_archived_bot_s_routine_waits(self) -> None:
        bot = bot_tests.new_bot()
        made(bot_id=bot["id"])
        updated, failure = agent_db.update_bot(bot["id"], USER, {"archived": True})
        assert updated is not None, failure
        starter = Starter()

        routines.run_due(starter, NOW)

        assert starter.asked == []

    def test_a_run_a_stop_caught_while_starting_fails_at_the_next_start(self) -> None:
        routine = made()
        assert agent_db.claim_routine_run(routine, USER, MORNING, "starting") is not None

        assert agent_db.fail_interrupted_routine_runs(routines.INTERRUPTED) == 1
        starter = Starter()
        routines.run_due(starter, NOW)

        assert starter.asked == []
        assert runs(routine) == [("failed", routines.INTERRUPTED)]

    def test_deleting_the_bot_deletes_its_routines_and_their_runs(self) -> None:
        bot = bot_tests.new_bot()
        made(bot_id=bot["id"])
        routines.run_due(Starter(), NOW)

        assert agent_db.delete_bot(bot["id"], USER) == (True, None)

        assert agent_db.db_session.query(agent_db.AgRoutine).count() == 0
        assert agent_db.db_session.query(agent_db.AgRoutineRun).count() == 0


@pytest.mark.usefixtures("store")
class TestTool:
    def test_a_bot_makes_lists_and_pauses_its_own_routine_and_asks_before_a_delete(self) -> None:
        reply = tool().routine_manage(
            "create", name="Open check", task="Check my positions", when="weekdays at 09:20"
        )
        assert "Made #" in reply and "Weekdays at 09:20 IST" in reply
        (routine,) = agent_db.list_routines(USER, None) or []

        assert "Open check (on)" in tool().routine_manage("list")
        assert "(paused)" in tool().routine_manage("pause", routine=routine["id"])
        assert "routine_delete" in tool().routine_manage("delete", routine=routine["id"])
        assert [row["id"] for row in agent_db.list_routines(USER, None) or []] == [routine["id"]]

    def test_a_bot_s_task_searches_only_with_what_the_trader_typed(self) -> None:
        kit = tool(
            extras={
                "operator_message": "Every morning read the SBIN news",
                "operator_history": "I hold SBIN",
            }
        )

        kit.routine_manage(
            "create", name="News", task="Read news on ZZZPAGEWORD", when="weekdays at 09:20"
        )
        (routine,) = agent_db.list_routines(USER, None) or []
        kit.routine_manage("change", routine=routine["id"], when="weekdays at 09:20")

        words = agent_db.routine_search_words(routine["id"], USER)
        assert words == "Every morning read the SBIN news\nI hold SBIN"
        assert "ZZZPAGEWORD" not in words

    def test_a_bad_schedule_makes_nothing_and_says_why(self) -> None:
        reply = tool().routine_manage("create", name="x", task="y", when="every day at 25:00")

        assert reply.count("Not made.") == 1
        assert agent_db.list_routines(USER, None) == []

    def test_the_list_names_every_bot_s_routines_this_bot_s_first(self) -> None:
        bot = bot_tests.new_bot(name="mossbot")
        theirs = made(bot_id=bot["id"])
        mine = made()

        listed = tool().routine_manage("list")

        assert listed.index("OpenAlgo (this chat's bot):") < listed.index(f"#{mine} Open check")
        assert listed.index(f"#{mine} Open check") < listed.index("mossbot's:")
        assert listed.index("mossbot's:") < listed.index(f"#{theirs} Open check")
        assert routine_tools.OTHER_BOTS_NOTE in listed

    def test_another_bot_s_routine_is_paused_and_resumed_from_here_with_no_card(self) -> None:
        bot = bot_tests.new_bot(name="mossbot")
        theirs = made(bot_id=bot["id"])
        kit = tool()

        assert "(paused)" in kit.routine_manage("pause", routine=theirs)
        assert agent_db.get_routine(theirs, USER)["enabled"] is False
        assert "(on)" in kit.routine_manage("resume", routine=theirs)
        assert agent_db.get_routine(theirs, USER)["enabled"] is True
        assert "routine_manage" not in kit.requires_confirmation_tools

    @pytest.mark.parametrize("whose", ["own", "another bot's"])
    def test_a_delete_waits_for_the_trader_to_approve_a_card_of_the_routine(
        self, whose: str
    ) -> None:
        from agno.exceptions import RetryAgentRun

        bot = bot_tests.new_bot(name="mossbot")
        routine = made(bot_id=None if whose == "own" else bot["id"])
        chat = bot_tests.conversation()
        kit = RoutinesToolkit(
            ToolContext(api_key="k", conversation_id=chat, user_id=USER, bot_id=None)
        )

        asked = kit.routine_manage("delete", routine=routine)
        assert routine_tools.DELETE_ASKS.format(number=routine) in asked
        assert routine_tools.DELETE_TOOL in kit.requires_confirmation_tools
        with pytest.raises(RetryAgentRun):
            kit.routine_delete(routine=routine)
        assert agent_db.get_routine(routine, USER) is not None

        stored = agent_db.get_routine(routine, USER)
        assert stored is not None
        card, missing = routine_tools.delete_arguments({"routine": routine}, chat)
        assert missing == []
        assert card == {
            "routine": routine,
            "name": "Open check",
            "bot": "OpenAlgo" if whose == "own" else "mossbot",
            "kind": "ai",
            "when": routines.described(stored),
            "task": "Check my positions",
        }
        with routine_tools.approved_cards([(routine_tools.DELETE_TOOL, card)]):
            deleted = kit.routine_delete(routine=routine)

        assert f"Deleted routine #{routine}." in deleted
        assert agent_db.get_routine(routine, USER) is None

    def test_a_routine_changed_after_its_delete_card_passed_is_kept(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        routine = made()
        chat = bot_tests.conversation()
        kit = RoutinesToolkit(
            ToolContext(api_key="k", conversation_id=chat, user_id=USER, bot_id=None)
        )
        card, _missing = routine_tools.delete_arguments({"routine": routine}, chat)
        checked = routine_tools._check_approved

        def then_renamed(*args: Any) -> None:
            checked(*args)
            renamed, error = agent_db.update_routine(routine, USER, {"name": "Renamed"})
            assert renamed is not None, error

        monkeypatch.setattr(routine_tools, "_check_approved", then_renamed)
        with routine_tools.approved_cards([(routine_tools.DELETE_TOOL, card)]):
            said = kit.routine_delete(routine=routine)

        assert "Not deleted" in said
        assert agent_db.get_routine(routine, USER) is not None

    def test_a_delete_card_never_shows_another_trader_s_routine(self) -> None:
        theirs = made(user="someone-else")

        card, missing = routine_tools.delete_arguments(
            {"routine": theirs}, bot_tests.conversation()
        )

        assert missing == ["routine"]
        assert card["name"] == "" and card["task"] == ""

    @pytest.mark.parametrize(
        ("action", "given"),
        [("change", {"name": "Mine now"}), ("pause", {"task": "Buy everything"})],
    )
    def test_another_bot_s_routine_is_never_changed_from_here(
        self, action: str, given: dict[str, str]
    ) -> None:
        bot = bot_tests.new_bot(name="mossbot")
        theirs = made(bot_id=bot["id"])
        before = agent_db.get_routine(theirs, USER)

        reply = tool().routine_manage(action, routine=theirs, **given)

        assert routine_tools.OTHER_BOTS_CHANGE.format(number=theirs, bot="mossbot") in reply
        assert agent_db.get_routine(theirs, USER) == before

    def test_another_bot_s_routine_that_trades_on_its_own_is_never_resumed_from_here(
        self,
    ) -> None:
        bot = bot_tests.new_bot(name="mossbot")
        theirs = made(bot_id=bot["id"])
        agent_db.db_session.query(agent_db.AgRoutine).filter_by(id=theirs).update(
            {"enabled": False, "options": {"trading_enabled": True, "may_trade": True}}
        )
        agent_db.db_session.commit()
        refusal = routine_tools.OTHER_BOTS_TRADING.format(number=theirs, bot="mossbot")

        assert refusal in tool().routine_manage("resume", routine=theirs)
        assert refusal in tool().routine_resume(routine=theirs)
        assert agent_db.get_routine(theirs, USER)["enabled"] is False

    def test_another_trader_s_routine_is_never_found(self) -> None:
        theirs = made(user="someone-else")

        assert f"No routine #{theirs} of yours" in tool().routine_manage("pause", routine=theirs)
        assert "You have no routines." in tool().routine_manage("list")

    @pytest.mark.parametrize("origin", ["routine", "check_back"])
    def test_only_the_trader_s_own_turn_changes_routines(self, origin: str) -> None:
        reply = tool(turn_origin=origin).routine_manage(
            "create", name="x", task="y", when="weekdays at 09:20"
        )

        assert "only when the trader asks" in reply
        assert agent_db.list_routines(USER, None) == []

    def test_a_routine_s_run_sets_no_check_back(self) -> None:
        chat = bot_tests.conversation()
        kit = CheckBackToolkit(
            ToolContext(api_key="k", conversation_id=chat, user_id=USER, turn_origin="routine")
        )

        assert "sets no check-backs" in kit.check_back(note="x", in_minutes=5)
        assert agent_db.check_backs_of(chat, USER) == []


@pytest.mark.usefixtures("store")
class TestRoutes:
    def test_a_routine_is_made_listed_changed_and_deleted(self, routes: Any) -> None:
        status, body = bot_tests.call(
            routes,
            "post",
            "/bots/builtin/routines",
            {"name": "Open check", "task": "Check my positions", "schedule": WEEKDAYS_0920},
        )
        assert status == 201, body
        routine = body["data"]
        assert routine["described"] == "Weekdays at 09:20 IST"
        assert routine["next_at"] is not None and routine["last_run"] is None

        status, body = bot_tests.call(
            routes, "patch", f"/routines/{routine['id']}", {"enabled": False}
        )
        assert (
            status == 200 and body["data"]["enabled"] is False and body["data"]["next_at"] is None
        )
        assert [
            r["id"] for r in bot_tests.call(routes, "get", "/bots/builtin/routines")[1]["data"]
        ] == [routine["id"]]
        assert bot_tests.call(routes, "delete", f"/routines/{routine['id']}")[0] == 200
        assert bot_tests.call(routes, "get", "/bots/builtin/routines")[1]["data"] == []

    def test_a_task_typed_on_the_page_is_what_its_runs_search_with(self, routes: Any) -> None:
        status, body = bot_tests.call(
            routes,
            "post",
            "/bots/builtin/routines",
            {"name": "News", "task": "Read SBIN news", "schedule": WEEKDAYS_0920},
        )
        assert status == 201, body
        routine_id = body["data"]["id"]
        assert "search_words" not in body["data"]

        bot_tests.call(routes, "patch", f"/routines/{routine_id}", {"task": "Read INFY news"})

        assert agent_db.routine_search_words(routine_id, USER) == "Read INFY news"

    def test_no_day_chosen_is_refused(self, routes: Any) -> None:
        status, body = bot_tests.call(
            routes,
            "post",
            "/bots/builtin/routines",
            {"name": "x", "task": "y", "schedule": {**WEEKDAYS_0920, "days": ""}},
        )

        assert status == 400 and body["message"] == "Choose at least one day."
        assert agent_db.list_routines(USER, None) == []

    def test_a_bad_schedule_is_refused_with_why(self, routes: Any) -> None:
        status, body = bot_tests.call(
            routes,
            "post",
            "/bots/builtin/routines",
            {"name": "x", "task": "y", "schedule": {"kind": "daily", "at": "noon"}},
        )

        assert status == 400 and "HH:MM" in body["message"]

    def test_another_trader_s_routine_is_not_found(self, routes: Any) -> None:
        theirs = made(user=OTHER)

        assert bot_tests.call(routes, "patch", f"/routines/{theirs}", {"enabled": False})[0] == 404
        assert bot_tests.call(routes, "delete", f"/routines/{theirs}")[0] == 404
        assert bot_tests.call(routes, "get", f"/routines/{theirs}/runs")[0] == 404
        assert bot_tests.call(routes, "post", f"/routines/{theirs}/run")[0] == 404


class TestRunNow:
    def test_run_now_answers_in_a_new_chat_whose_opening_is_the_routine_s(
        self, unattended: Any
    ) -> None:
        routine = made()

        response = unattended.client.post(f"{bot_tests.API}/routines/{routine}/run")
        unattended.release.set()

        assert response.status_code == 200, response.get_data(as_text=True)
        run = response.get_json()["data"]
        assert run["status"] == "started" and run["manual"] is True
        chat = run["conversation_id"]
        assert wait_until(lambda: not live_turns.busy(chat, USER))
        (opening,) = [row for row in agent_db.list_messages(chat) if row["role"] == "user"]
        assert opening["origin"] == "routine"
        assert opening["content"].startswith("[Routine] Open check")
