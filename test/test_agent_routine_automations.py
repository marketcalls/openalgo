"""The Automations page: done and waiting one-time routines, undo, the calendar and next runs.

Also the clock's due-from point: a change that turns a routine on or moves it
never brings back a time already passed.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
import test_agent_bots as bot_tests
import test_agent_routine_kinds as kinds_tests
import test_agent_routines as routine_tests
from agent_engines_harness import scratch_agent_db
from flask import Flask
from werkzeug.exceptions import NotFound

from blueprints.react_app import react_bp
from database import agent_db
from services.agent import routine_calendar, routine_limits, routine_undo, routines
from services.agent.unattended import TurnStart

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")

USER = bot_tests.USER
OTHER = bot_tests.OTHER
routes = bot_tests.routes
NOW = routine_tests.NOW
HOLIDAY = routine_tests.HOLIDAY
WEEKDAYS_0920 = routine_tests.WEEKDAYS_0920
tool = routine_tests.tool
#: 11:00 IST on the day of NOW, the time LATER_ONCE runs.
LATER_ONCE_AT = NOW + timedelta(minutes=60)
#: 09:00 IST on the day of NOW, an hour before it.
PASSED_ONCE = {"kind": "once", "at": "2026-12-07 09:00"}
LATER_ONCE = {"kind": "once", "at": "2026-12-07 11:00"}
TRADING_DAYS_0920 = {**WEEKDAYS_0920, "trading_days": True}
EVERY_MARKET_MINUTE = {"kind": "interval", "at": "09:15", "until": "15:30", "every_minutes": 1}
#: 08:00 IST on the day of NOW, before WEEKDAYS_0920's time.
EARLY = NOW - timedelta(hours=2)
#: 13:00 IST on the day of NOW, after it.
AFTERNOON = NOW + timedelta(hours=3)
MORNING = routine_tests.MORNING
NEXT_MORNING = MORNING + timedelta(days=1)
TRADES_ALONE = {"web_search": True, "trading_enabled": True, "may_trade": True}


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    monkeypatch.setattr(routines, "trading_day", lambda day: day != HOLIDAY)
    monkeypatch.setattr(routines, "utcnow", lambda: NOW)
    yield
    cleanup()


def made(schedule: Any = None, user: str = USER, bot_id: int | None = None, **values: Any) -> int:
    checked = routines.checked(
        {
            "name": "Open check",
            "task": "Check my positions",
            "schedule": WEEKDAYS_0920 if schedule is None else schedule,
            **values,
        },
        creating=True,
        now_utc=NOW - timedelta(days=1),
    )
    routine, failure = agent_db.create_routine(user, bot_id, checked)
    assert routine is not None, failure
    return int(routine["id"])


def patch(routes: Any, routine_id: int, body: Any) -> Any:
    return bot_tests.call(routes, "patch", f"/routines/{routine_id}", body)


def undo(routes: Any, routine_id: int) -> Any:
    return bot_tests.call(routes, "post", f"/routines/{routine_id}/undo")


def calendar(routes: Any, query: str = "start=2026-12-07&days=7", bot: str = "builtin") -> Any:
    response = routes.client.get(f"{bot_tests.API}/bots/{bot}/routines/calendar?{query}")
    return response.status_code, response.get_json(silent=True)


def stored(routine_id: int, user: str = USER) -> dict[str, Any]:
    routine = agent_db.get_routine(routine_id, user)
    assert routine is not None
    return routine


def lasting(routine: dict[str, Any]) -> dict[str, Any]:
    return {field: value for field, value in routine.items() if field != "updated_at"}


def listed(routes: Any) -> dict[str, Any]:
    (view,) = bot_tests.call(routes, "get", "/bots/builtin/routines")[1]["data"]
    return view


def made_days_ago(schedule: Any = None, bot_id: int | None = None, **values: Any) -> int:
    """A routine made on the Friday before NOW, its 09:20 that day run."""
    routine_id = made(schedule, bot_id=bot_id, **values)
    agent_db.db_session.query(agent_db.AgRoutine).filter_by(id=routine_id).update(
        {"created_at": NOW - timedelta(days=3)}
    )
    agent_db.db_session.commit()
    friday = MORNING - timedelta(days=3)
    claimed = agent_db.claim_routine_run(routine_id, USER, friday, "starting", source="schedule")
    assert claimed is not None
    agent_db.settle_routine_run(claimed, routine_id, "started", started_at=friday)
    return routine_id


def ticked(moment: Any, outcome: TurnStart | None = None) -> list[str]:
    """What the clock asked a bot a few seconds after ``moment``."""
    starter = routine_tests.Starter() if outcome is None else routine_tests.Starter(outcome)
    routines.run_due(starter, moment + timedelta(seconds=5))
    return [message for _user, _chat, message, _options, _origin in starter.asked]


def at(monkeypatch: pytest.MonkeyPatch, moment: Any) -> None:
    monkeypatch.setattr(routines, "utcnow", lambda: moment)


def archive(routes: Any, bot_id: int, archived: bool) -> int:
    return bot_tests.call(routes, "patch", f"/bots/{bot_id}", {"archived": archived})[0]


@pytest.mark.usefixtures("store")
class TestDone:
    def test_a_one_time_routine_on_after_its_time_waits_and_is_done_once_off(
        self, routes: Any
    ) -> None:
        routine_id = made(PASSED_ONCE)

        (view,) = bot_tests.call(routes, "get", "/bots/builtin/routines")[1]["data"]
        assert (view["waiting"], view["done"], view["next_at"]) == (True, False, None)
        assert patch(routes, routine_id, {"enabled": False})[0] == 200
        (view,) = bot_tests.call(routes, "get", "/bots/builtin/routines")[1]["data"]
        assert (view["waiting"], view["done"]) == (False, True)

        status, body = patch(routes, routine_id, {"enabled": True})

        assert status == 400 and body["message"] == routines.PASSED
        assert stored(routine_id)["enabled"] is False

    def test_a_one_time_routine_turned_away_by_busy_streams_is_listed_waiting(
        self, routes: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        routine_id = made_days_ago(LATER_ONCE)
        at(monkeypatch, LATER_ONCE_AT + timedelta(minutes=1))

        ticked(LATER_ONCE_AT, TurnStart(busy=True))

        view = listed(routes)
        assert (view["enabled"], view["waiting"], view["done"]) == (True, True, False)
        assert patch(routes, routine_id, {"enabled": False})[0] == 200
        assert listed(routes)["done"] is True

    @pytest.mark.parametrize(
        ("change", "on"),
        [({"schedule": {"kind": "once", "at": "2026-12-07 14:00"}}, True), ({"name": "X"}, False)],
        ids=["new-time", "new-name"],
    )
    def test_a_one_time_run_turns_it_off_only_while_its_schedule_is_the_one_that_ran(
        self, monkeypatch: pytest.MonkeyPatch, change: dict[str, Any], on: bool
    ) -> None:
        routine_id = made_days_ago(LATER_ONCE)
        at(monkeypatch, LATER_ONCE_AT)
        finish = agent_db.finish_once_routine

        def after_a_change(*args: Any, **kwargs: Any) -> Any:
            values = routines.checked(change, creating=False, stored=stored(routine_id))
            agent_db.update_routine(routine_id, USER, values)
            return finish(*args, **kwargs)

        monkeypatch.setattr(agent_db, "finish_once_routine", after_a_change)

        assert len(ticked(LATER_ONCE_AT)) == 1

        assert stored(routine_id)["enabled"] is on

    def test_a_new_time_turns_a_done_routine_back_on(self, routes: Any) -> None:
        routine_id = made(PASSED_ONCE)
        patch(routes, routine_id, {"enabled": False})

        status, body = patch(routes, routine_id, {"schedule": LATER_ONCE, "enabled": True})

        assert status == 200, body
        assert (body["data"]["done"], body["data"]["enabled"]) == (False, True)
        assert body["data"]["next_at"] == "2026-12-07T05:30:00+00:00"

    def test_a_bot_cannot_resume_a_one_time_routine_whose_time_passed(self) -> None:
        routine_id = made(PASSED_ONCE)
        agent_db.update_routine(routine_id, USER, {"enabled": False})

        reply = tool().routine_manage("resume", routine=routine_id)

        assert routines.PASSED in reply
        assert stored(routine_id)["enabled"] is False

    def test_a_routine_says_how_often_it_comes_due_on_a_day(self, routes: Any) -> None:
        made({"kind": "interval", "at": "09:15", "until": "15:30", "every_minutes": 5})
        bot_tests.call(
            routes,
            "post",
            "/bots/builtin/routines",
            {"name": "Alerts", "task": "Read the alert", "trigger": "webhook"},
        )

        listed = bot_tests.call(routes, "get", "/bots/builtin/routines")[1]["data"]

        assert sorted((routine["trigger"], routine["runs_per_day"]) for routine in listed) == [
            ("schedule", 76),
            ("webhook", None),
        ]

    @pytest.mark.parametrize("switch", ["true", 1, None])
    def test_a_switch_that_is_not_true_or_false_is_refused(self, routes: Any, switch: Any) -> None:
        routine_id = made()

        status, body = patch(routes, routine_id, {"enabled": switch})

        assert status == 400 and "true or false" in body["message"]
        assert stored(routine_id)["enabled"] is True


@pytest.mark.usefixtures("store")
class TestReportTo:
    def chat_of(self, *, surface: str = "chat", bot_id: int | None = None) -> int:
        created, failure = agent_db.create_conversation(
            USER, title="Somewhere", surface=surface, bot_id=bot_id
        )
        assert created is not None, failure
        return int(created["id"])

    def test_a_chart_chat_is_refused_and_says_why(self, routes: Any) -> None:
        routine_id = made()
        chart = self.chat_of(surface="chart")

        status, body = patch(routes, routine_id, {"options": {"report_to": chart}})

        assert status == 400 and "Trading page" in body["message"]
        assert stored(routine_id)["options"].get("report_to", "main") == "main"

    def test_another_bot_s_chat_is_refused_and_says_why(self, routes: Any) -> None:
        routine_id = made()
        bot = bot_tests.new_bot(name="mossbot")
        theirs = self.chat_of(bot_id=bot["id"])

        status, body = patch(routes, routine_id, {"options": {"report_to": theirs}})

        assert status == 400 and "another bot" in body["message"]

    def test_one_of_the_bot_s_own_chats_is_kept(self, routes: Any) -> None:
        routine_id = made()
        own = self.chat_of()

        status, body = patch(routes, routine_id, {"options": {"report_to": own}})

        assert status == 200, body
        assert stored(routine_id)["options"]["report_to"] == own


@pytest.mark.usefixtures("store")
class TestUndo:
    def test_undo_puts_back_what_the_page_changed_and_only_once(self, routes: Any) -> None:
        routine_id = made(ai_runs_per_day=5)
        before = stored(routine_id)

        status, body = patch(
            routes, routine_id, {"name": "Close check", "schedule": "0 15 * * MON-FRI"}
        )
        assert status == 200 and body["data"]["undo"] == ["name", "schedule"]

        status, body = undo(routes, routine_id)

        assert status == 200, body
        assert body["data"]["described"] == "Weekdays at 09:20 IST"
        assert lasting(stored(routine_id)) == lasting(before)
        status, body = undo(routes, routine_id)
        assert status == 409 and body["message"] == routine_undo.NOTHING

    def test_undo_of_a_task_puts_back_the_words_its_runs_search_with(self, routes: Any) -> None:
        routine_id = made()
        patch(routes, routine_id, {"task": "Read INFY news"})
        assert agent_db.routine_search_words(routine_id, USER) == "Read INFY news"

        assert undo(routes, routine_id)[0] == 200

        assert stored(routine_id)["task"] == "Check my positions"
        assert agent_db.routine_search_words(routine_id, USER) == ""

    def test_undo_of_a_switch_never_gives_a_used_up_repeat_its_runs_again(
        self, routes: Any
    ) -> None:
        routine_id = made({**WEEKDAYS_0920, "repeat": 3})
        agent_db.db_session.query(agent_db.AgRoutine).filter_by(id=routine_id).update(
            {"enabled": False, "runs_left": 0}
        )
        agent_db.db_session.commit()

        status, body = patch(routes, routine_id, {"enabled": True})
        assert status == 200 and body["data"]["runs_left"] == 3

        assert undo(routes, routine_id)[0] == 200

        assert (stored(routine_id)["enabled"], stored(routine_id)["runs_left"]) == (False, 0)

    def test_a_change_that_changes_nothing_keeps_what_undo_holds(self, routes: Any) -> None:
        routine_id = made()
        patch(routes, routine_id, {"enabled": False})
        changed_at = stored(routine_id)["updated_at"]

        status, body = patch(routes, routine_id, {"enabled": False})

        assert status == 200 and body["data"]["undo"] == ["enabled"]
        assert stored(routine_id)["updated_at"] == changed_at
        assert undo(routes, routine_id)[0] == 200
        assert stored(routine_id)["enabled"] is True

    def test_a_change_from_a_chat_leaves_nothing_to_undo(self, routes: Any) -> None:
        routine_id = made()
        patch(routes, routine_id, {"enabled": False})

        tool().routine_manage("change", routine=routine_id, name="Renamed")
        status, body = undo(routes, routine_id)

        assert status == 409 and body["message"] == routine_undo.NOTHING
        assert (stored(routine_id)["name"], stored(routine_id)["enabled"]) == ("Renamed", False)

    def test_a_change_that_lands_while_undo_checks_is_kept(
        self, routes: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        routine_id = made()
        patch(routes, routine_id, {"name": "Close check"})
        write = agent_db.undo_routine_change

        def after_a_competing_change(*args: Any, **kwargs: Any) -> Any:
            agent_db.update_routine(routine_id, USER, {"task": "Check my orders"})
            return write(*args, **kwargs)

        monkeypatch.setattr(agent_db, "undo_routine_change", after_a_competing_change)

        status, body = undo(routes, routine_id)

        assert status == 409 and body["message"] == agent_db.ROUTINE_CHANGED_SINCE
        kept = stored(routine_id)
        assert (kept["name"], kept["task"]) == ("Close check", "Check my orders")

    def test_undo_after_a_run_of_a_repeat_never_gives_the_run_back(self, routes: Any) -> None:
        routine_id = made({**WEEKDAYS_0920, "repeat": 3})
        status, body = patch(
            routes, routine_id, {"schedule": {**WEEKDAYS_0920, "at": "15:00", "repeat": 3}}
        )
        assert status == 200 and body["data"]["runs_left"] == 3
        agent_db.spend_routine_run(routine_id)

        assert undo(routes, routine_id)[0] == 200

        kept = stored(routine_id)
        assert (kept["schedule"]["at"], kept["runs_left"], kept["enabled"]) == ("09:20", 2, True)

    def test_undo_never_gives_a_repeat_more_runs_than_it_had_before_the_change(
        self, routes: Any
    ) -> None:
        routine_id = made({**WEEKDAYS_0920, "repeat": 3})
        agent_db.spend_routine_run(routine_id)
        agent_db.spend_routine_run(routine_id)
        patch(routes, routine_id, {"schedule": {**WEEKDAYS_0920, "repeat": 5}})

        assert undo(routes, routine_id)[0] == 200

        kept = stored(routine_id)
        assert (kept["schedule"]["repeat"], kept["runs_left"]) == (3, 1)

    def test_undo_is_refused_once_the_clock_used_up_the_repeat(self, routes: Any) -> None:
        routine_id = made({**WEEKDAYS_0920, "repeat": 2})
        patch(routes, routine_id, {"name": "Close check"})
        agent_db.spend_routine_run(routine_id)
        agent_db.spend_routine_run(routine_id)

        status, body = undo(routes, routine_id)

        assert status == 409 and body["message"] == routine_undo.FINISHED
        kept = stored(routine_id)
        assert (kept["name"], kept["enabled"], kept["runs_left"]) == ("Close check", False, 0)

    @pytest.mark.parametrize("settled", [True, False], ids=["ran", "running"])
    def test_undo_is_refused_after_a_one_time_routine_ran(self, routes: Any, settled: bool) -> None:
        routine_id = made(LATER_ONCE)
        patch(routes, routine_id, {"name": "Expiry plan"})
        claimed = agent_db.claim_routine_run(
            routine_id, USER, LATER_ONCE_AT, "starting", source="schedule"
        )
        assert claimed is not None
        if settled:
            agent_db.settle_routine_run(claimed, routine_id, "started", started_at=LATER_ONCE_AT)
            agent_db.finish_once_routine(routine_id, stored(routine_id)["schedule"])

        status, body = undo(routes, routine_id)

        assert status == 409 and body["message"] == routine_undo.FINISHED
        assert stored(routine_id)["name"] == "Expiry plan"

    def test_undo_after_the_limit_was_reached_today_keeps_the_day_counted(
        self, routes: Any
    ) -> None:
        routine_id = made(ai_runs_per_day=5)
        patch(routes, routine_id, {"ai_runs_per_day": 2})
        for minute in (1, 2):
            started = NOW - timedelta(minutes=minute)
            claimed = agent_db.claim_routine_run(
                routine_id, USER, started, "starting", source="schedule"
            )
            assert claimed is not None
            agent_db.settle_routine_run(claimed, routine_id, "started", started_at=started)
        assert agent_db.mark_routine_capped(routine_id, "2026-12-07")

        assert undo(routes, routine_id)[0] == 200

        assert stored(routine_id)["ai_runs_per_day"] == 5
        capped_on = (
            agent_db.db_session.query(agent_db.AgRoutine.capped_on)
            .filter_by(id=routine_id)
            .scalar()
        )
        assert capped_on == "2026-12-07"
        assert routine_limits.runs_today(routine_id, NOW) == 2

    def test_a_run_the_clock_counts_while_undo_checks_is_kept(
        self, routes: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        routine_id = made({**WEEKDAYS_0920, "repeat": 3})
        patch(routes, routine_id, {"name": "Close check"})
        write = agent_db.undo_routine_change

        def after_a_run(*args: Any, **kwargs: Any) -> Any:
            agent_db.spend_routine_run(routine_id)
            return write(*args, **kwargs)

        monkeypatch.setattr(agent_db, "undo_routine_change", after_a_run)

        status, body = undo(routes, routine_id)

        assert status == 409 and body["message"] == agent_db.ROUTINE_CHANGED_SINCE
        kept = stored(routine_id)
        assert (kept["name"], kept["runs_left"]) == ("Close check", 2)

    def test_undo_never_brings_back_a_time_that_has_passed(self, routes: Any) -> None:
        routine_id = made(PASSED_ONCE)
        patch(routes, routine_id, {"schedule": LATER_ONCE})

        status, body = undo(routes, routine_id)

        assert status == 409 and body["message"] == routine_undo.PASSED
        assert stored(routine_id)["schedule"]["at"] == "2026-12-07 11:00"

    def test_a_new_address_leaves_nothing_to_undo(self, routes: Any) -> None:
        status, body = bot_tests.call(
            routes,
            "post",
            "/bots/builtin/routines",
            {"name": "Alerts", "task": "Read the alert", "trigger": "webhook"},
        )
        assert status == 201, body
        routine_id = body["data"]["id"]
        patch(routes, routine_id, {"enabled": False})

        assert bot_tests.call(routes, "post", f"/routines/{routine_id}/address")[0] == 200

        assert stored(routine_id)["undo"] is None
        assert undo(routes, routine_id)[0] == 409

    def test_someone_else_s_routine_is_not_undone(self, routes: Any) -> None:
        routine_id = made(user=OTHER)
        agent_db.update_routine(routine_id, OTHER, {"name": "Theirs"}, undoable=True)

        status, _body = undo(routes, routine_id)

        assert status == 404
        assert stored(routine_id, OTHER)["name"] == "Theirs"


@pytest.mark.usefixtures("store")
class TestCalendar:
    def test_a_week_shows_each_time_ahead_and_skips_a_holiday(self, routes: Any) -> None:
        routine_id = made(TRADING_DAYS_0920)

        status, body = calendar(routes)

        assert status == 200, body
        assert [(day["routine_id"], day["date"], day["count"]) for day in body["data"]] == [
            (routine_id, "2026-12-09", 1),
            (routine_id, "2026-12-10", 1),
            (routine_id, "2026-12-11", 1),
        ]
        assert body["data"][0]["times"] == ["2026-12-09T03:50:00+00:00"]

    def test_paused_webhook_and_runs_past_a_repeat_are_left_out(self, routes: Any) -> None:
        paused = made()
        patch(routes, paused, {"enabled": False})
        bot_tests.call(
            routes,
            "post",
            "/bots/builtin/routines",
            {"name": "Alerts", "task": "Read the alert", "trigger": "webhook"},
        )
        twice = made({"kind": "daily", "at": "09:20", "repeat": 2})

        week = calendar(routes)[1]["data"]
        later = calendar(routes, "start=2026-12-10&days=7")[1]["data"]

        assert [(day["routine_id"], day["date"]) for day in week] == [
            (twice, "2026-12-08"),
            (twice, "2026-12-09"),
        ]
        assert later == []

    def test_a_routine_every_minute_is_one_band_with_its_count(self, routes: Any) -> None:
        made(EVERY_MARKET_MINUTE, ai_runs_per_day=1440)

        (today,) = calendar(routes, "start=2026-12-07&days=1")[1]["data"]

        assert today["count"] == 330
        assert len(today["times"]) == routine_calendar.TIMES_SHOWN
        assert today["times"][0] == "2026-12-07T04:31:00+00:00"
        assert today["last"] == "2026-12-07T10:00:00+00:00"
        assert (today["skipped"], today["skipped_from"]) == (0, None)

    def test_runs_past_the_daily_limit_are_given_as_skipped(self, routes: Any) -> None:
        made(EVERY_MARKET_MINUTE)

        (wednesday,) = calendar(routes, "start=2026-12-09&days=1")[1]["data"]

        assert (wednesday["count"], wednesday["skipped"]) == (24, 376 - 24)
        assert wednesday["last"] == "2026-12-09T04:08:00+00:00"
        assert wednesday["skipped_from"] == "2026-12-09T04:09:00+00:00"
        assert wednesday["skipped_until"] == "2026-12-09T10:00:00+00:00"

    def test_today_s_runs_after_the_limit_was_reached_are_all_skipped(self, routes: Any) -> None:
        routine_id = made(EVERY_MARKET_MINUTE, ai_runs_per_day=2)
        for minute in (1, 2):
            started = NOW - timedelta(minutes=minute)
            claimed = agent_db.claim_routine_run(
                routine_id, USER, started, "starting", source="schedule"
            )
            assert claimed is not None
            agent_db.settle_routine_run(claimed, routine_id, "started", started_at=started)

        today, tomorrow = calendar(routes, "start=2026-12-07&days=2")[1]["data"]

        assert (today["date"], today["count"], today["last"], today["skipped"]) == (
            "2026-12-07",
            0,
            None,
            330,
        )
        assert (tomorrow["date"], tomorrow["count"]) == ("2026-12-08", 2)

    def test_skipped_runs_do_not_count_down_a_repeat(self, routes: Any) -> None:
        made({**EVERY_MARKET_MINUTE, "repeat": 3}, ai_runs_per_day=2)

        days = calendar(routes)[1]["data"]

        assert [(day["date"], day["count"], day["skipped"] > 0) for day in days] == [
            ("2026-12-07", 2, True),
            ("2026-12-08", 1, False),
        ]

    @pytest.mark.parametrize(
        "query",
        [
            "start=2026-12-07&days=8",
            "start=2026-12-07&days=0",
            "start=2026-12-07&days=-1",
            "start=07-12-2026",
            "days=7",
            "start=2028-01-01",
            "start=2026-11-01",
        ],
    )
    def test_days_it_cannot_show_are_refused(self, routes: Any, query: str) -> None:
        status, body = calendar(routes, query)

        assert status == 400 and body["message"] == routine_calendar.WHEN

    def test_a_bot_that_is_not_yours_has_no_calendar(self, routes: Any) -> None:
        assert calendar(routes, bot="999")[0] == 404

    def test_every_bot_s_week_shows_on_one_calendar(self, routes: Any) -> None:
        bot = bot_tests.new_bot()
        builtin = made(TRADING_DAYS_0920)
        theirs = made(TRADING_DAYS_0920, bot_id=bot["id"])
        made(TRADING_DAYS_0920, user=OTHER)

        status, body = calendar(routes, bot="all")

        assert status == 200, body
        assert {day["routine_id"] for day in body["data"]} == {builtin, theirs}
        assert {day["routine_id"] for day in calendar(routes)[1]["data"]} == {builtin}


@pytest.mark.usefixtures("store")
class TestEveryBot:
    def test_every_bot_s_routines_are_listed_with_their_bot(self, routes: Any) -> None:
        bot = bot_tests.new_bot()
        builtin = made()
        theirs = made(bot_id=bot["id"])
        made(user=OTHER)

        status, body = bot_tests.call(routes, "get", "/bots/all/routines")

        assert status == 200, body
        assert [(view["id"], view["bot_id"]) for view in body["data"]] == [
            (builtin, None),
            (theirs, bot["id"]),
        ]
        assert all("next_runs" in view and "last_run" in view for view in body["data"])

    def test_a_routine_is_never_made_for_every_bot(self, routes: Any) -> None:
        status, _body = bot_tests.call(
            routes,
            "post",
            "/bots/all/routines",
            {"name": "x", "task": "y", "schedule": {"kind": "daily", "at": "09:20"}},
        )

        assert status == 404
        assert agent_db.list_user_routines(USER) == []


@pytest.fixture(params=[False, True], ids=["asks", "trades-alone"])
def trades(request: pytest.FixtureRequest) -> dict[str, Any]:
    return {"options": TRADES_ALONE} if request.param else {}


@pytest.mark.usefixtures("store")
class TestNoTimeAlreadyPassed:
    def test_undo_back_to_a_time_passed_today_runs_from_tomorrow(
        self, routes: Any, monkeypatch: pytest.MonkeyPatch, trades: dict[str, Any]
    ) -> None:
        routine_id = made_days_ago(**trades)
        at(monkeypatch, EARLY)
        assert patch(routes, routine_id, {"schedule": {**WEEKDAYS_0920, "at": "15:00"}})[0] == 200
        assert ticked(MORNING) == []
        at(monkeypatch, AFTERNOON)

        status, body = undo(routes, routine_id)

        assert status == 200 and body["data"]["schedule"]["at"] == "09:20"
        assert body["data"]["next_at"] == "2026-12-08T03:50:00+00:00"
        assert ticked(AFTERNOON) == []
        assert [day["date"] for day in calendar(routes, "start=2026-12-07&days=2")[1]["data"]] == [
            "2026-12-08"
        ]
        assert len(ticked(NEXT_MORNING)) == 1

    def test_resume_after_its_time_passed_today_runs_from_tomorrow(
        self, routes: Any, monkeypatch: pytest.MonkeyPatch, trades: dict[str, Any]
    ) -> None:
        routine_id = made_days_ago(**trades)
        at(monkeypatch, EARLY)
        assert patch(routes, routine_id, {"enabled": False})[0] == 200
        assert ticked(MORNING) == []
        at(monkeypatch, AFTERNOON)

        status, body = patch(routes, routine_id, {"enabled": True})

        assert status == 200 and body["data"]["next_at"] == "2026-12-08T03:50:00+00:00"
        assert ticked(AFTERNOON) == []
        assert len(ticked(NEXT_MORNING)) == 1

    def test_undo_of_a_pause_after_its_time_passed_runs_from_tomorrow(
        self, routes: Any, monkeypatch: pytest.MonkeyPatch, trades: dict[str, Any]
    ) -> None:
        routine_id = made_days_ago(**trades)
        at(monkeypatch, EARLY)
        assert patch(routes, routine_id, {"enabled": False})[0] == 200
        assert ticked(MORNING) == []
        at(monkeypatch, AFTERNOON)

        status, body = undo(routes, routine_id)

        assert status == 200 and body["data"]["enabled"] is True
        assert ticked(AFTERNOON) == []

    def test_an_edit_to_a_time_earlier_today_runs_from_tomorrow(
        self, routes: Any, monkeypatch: pytest.MonkeyPatch, trades: dict[str, Any]
    ) -> None:
        routine_id = made_days_ago({**WEEKDAYS_0920, "at": "15:00"}, **trades)
        at(monkeypatch, AFTERNOON)

        status, body = patch(routes, routine_id, {"schedule": WEEKDAYS_0920})

        assert status == 200 and body["data"]["next_at"] == "2026-12-08T03:50:00+00:00"
        assert ticked(AFTERNOON) == []
        assert ticked(NOW.replace(hour=9, minute=30)) == []
        assert len(ticked(NEXT_MORNING)) == 1

    def test_a_bot_resuming_it_after_its_time_passed_runs_from_tomorrow(
        self, monkeypatch: pytest.MonkeyPatch, trades: dict[str, Any]
    ) -> None:
        routine_id = made_days_ago(**trades)
        at(monkeypatch, EARLY)
        tool().routine_manage("pause", routine=routine_id)
        at(monkeypatch, AFTERNOON)

        if trades:
            with kinds_tests.approved("routine_resume", routine=routine_id):
                tool().routine_resume(routine=routine_id)
        else:
            tool().routine_manage("resume", routine=routine_id)

        assert stored(routine_id)["enabled"] is True
        assert ticked(AFTERNOON) == []

    def test_restoring_its_archived_bot_after_its_time_passed_runs_from_tomorrow(
        self, routes: Any, monkeypatch: pytest.MonkeyPatch, trades: dict[str, Any]
    ) -> None:
        bot_id = bot_tests.new_bot()["id"]
        routine_id = made_days_ago(bot_id=bot_id, **trades)
        assert archive(routes, bot_id, True) == 200
        assert ticked(MORNING) == []
        monkeypatch.setattr(agent_db, "utcnow", lambda: AFTERNOON)

        assert archive(routes, bot_id, False) == 200

        assert stored(routine_id)["enabled"] is True
        assert ticked(AFTERNOON) == []
        assert len(ticked(NEXT_MORNING)) == 1

    def test_a_time_missed_while_openalgo_was_stopped_still_runs_once_late(
        self, routes: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        routine_id = made_days_ago()
        at(monkeypatch, MORNING + timedelta(minutes=10))
        assert patch(routes, routine_id, {"name": "Close check"})[0] == 200

        asked = ticked(NOW)

        assert len(asked) == 1 and "started 40 minutes after its time" in asked[0]
        assert ticked(NOW + timedelta(minutes=1)) == []


@pytest.mark.usefixtures("store")
class TestNextRuns:
    def test_next_runs_leave_out_the_times_past_today_s_limit(self, routes: Any) -> None:
        routine_id = made(EVERY_MARKET_MINUTE, ai_runs_per_day=2)
        for minute in (1, 2):
            started = NOW - timedelta(minutes=minute)
            claimed = agent_db.claim_routine_run(
                routine_id, USER, started, "starting", source="schedule"
            )
            assert claimed is not None
            agent_db.settle_routine_run(claimed, routine_id, "started", started_at=started)

        view = listed(routes)

        assert view["next_at"] == "2026-12-08T03:45:00+00:00"
        assert view["next_runs"] == [
            "2026-12-08T03:45:00+00:00",
            "2026-12-08T03:46:00+00:00",
            "2026-12-09T03:45:00+00:00",
        ]

    def test_a_paused_repeat_that_made_all_its_runs_shows_the_runs_it_would_start_again(
        self, routes: Any
    ) -> None:
        routine_id = made({**WEEKDAYS_0920, "repeat": 2})
        agent_db.spend_routine_run(routine_id)
        agent_db.spend_routine_run(routine_id)

        view = listed(routes)

        assert (view["enabled"], view["runs_left"], view["next_at"]) == (False, 0, None)
        assert view["next_runs"] == ["2026-12-08T03:50:00+00:00", "2026-12-09T03:50:00+00:00"]

    def test_a_paused_repeat_shows_only_the_runs_it_has_left(self, routes: Any) -> None:
        routine_id = made({**WEEKDAYS_0920, "repeat": 3})
        agent_db.spend_routine_run(routine_id)
        agent_db.spend_routine_run(routine_id)
        patch(routes, routine_id, {"enabled": False})

        assert listed(routes)["next_runs"] == ["2026-12-08T03:50:00+00:00"]


class TestPage:
    @pytest.mark.parametrize(
        ("path", "values"),
        [
            ("/agent/automations", {}),
            ("/agent/automations/builtin", {"bot": "builtin"}),
            ("/agent/automations/7", {"bot": 7}),
        ],
    )
    def test_a_bot_s_automations_page_is_served(self, path: str, values: dict[str, Any]) -> None:
        app = Flask(__name__)
        app.register_blueprint(react_bp)

        assert app.url_map.bind("localhost").match(path) == (
            "react.react_agent_automations",
            values,
        )

    @pytest.mark.parametrize("bot", ["nobody", "-1", "7x"])
    def test_an_automations_page_of_no_bot_is_not_served(self, bot: str) -> None:
        app = Flask(__name__)
        app.register_blueprint(react_bp)

        with pytest.raises(NotFound):
            app.url_map.bind("localhost").match(f"/agent/automations/{bot}")
