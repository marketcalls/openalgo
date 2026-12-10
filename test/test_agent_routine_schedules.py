"""Routine schedules by the minute, in words or cron, and the daily limit on AI runs."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import test_agent_bots as bot_tests
import test_agent_routines as routine_tests
from agent_engines_harness import scratch_agent_db

from database import agent_db
from services.agent import live_turns, routine_cron, routine_limits, routines
from services.agent import routine_schedule as schedules

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")

USER = bot_tests.USER
routes = bot_tests.routes
NOW = routine_tests.NOW
HOLIDAY = routine_tests.HOLIDAY
Starter = routine_tests.Starter
open_every_day = routine_tests.open_every_day
tool = routine_tests.tool
MARKET_MINUTES = "every minute from 9:15 to 15:30 on trading days"
EVERY_MINUTE = {"kind": "interval", "at": "00:00", "until": "23:59", "every_minutes": 1}


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    monkeypatch.setattr(routines, "trading_day", lambda day: day != HOLIDAY)
    monkeypatch.setattr(routines, "utcnow", lambda: NOW)
    yield
    cleanup()


def made(schedule: Any = None, **values: Any) -> int:
    checked = routines.checked(
        {
            "name": "Tape",
            "task": "Read the tape",
            "schedule": EVERY_MINUTE if schedule is None else schedule,
            **values,
        },
        creating=True,
        now_utc=NOW - timedelta(hours=1),
    )
    routine, failure = agent_db.create_routine(USER, None, checked)
    assert routine is not None, failure
    agent_db.db_session.query(agent_db.AgRoutine).filter_by(id=routine["id"]).update(
        {"created_at": NOW - timedelta(hours=1)}
    )
    agent_db.db_session.commit()
    return int(routine["id"])


def run_rows(routine_id: int) -> list[dict[str, Any]]:
    return agent_db.routine_runs(routine_id, USER) or []


def inbox() -> list[dict[str, Any]]:
    listing = agent_db.inbox_of(USER)
    assert listing is not None
    return listing.rows


def minute(n: int) -> datetime:
    return NOW + timedelta(minutes=n, seconds=5)


def ist(text: str) -> datetime:
    """``YYYY-MM-DD HH:MM`` in IST as naive UTC."""
    return datetime.strptime(text, "%Y-%m-%d %H:%M") - timedelta(hours=5, minutes=30)


class TestCron:
    def test_names_ranges_steps_and_both_sundays_are_read(self) -> None:
        rule = routine_cron.parse("*/15 9-15 * * mon-fri")

        assert rule.text == "*/15 9-15 * * MON-FRI"
        assert rule.minutes == {0, 15, 30, 45} and rule.hours == set(range(9, 16))
        assert rule.weekdays == {1, 2, 3, 4, 5}
        assert routine_cron.parse("0 9 * * 0").weekdays == routine_cron.parse("0 9 * * 7").weekdays
        assert routine_cron.parse("0 9 * JAN,dec *").months == {1, 12}

    def test_a_restricted_day_and_weekday_run_on_either_as_in_a_crontab(self) -> None:
        either = routine_cron.parse("0 9 1 * MON")
        only_the_first = routine_cron.parse("0 9 1 * *")

        assert either.runs_on(date(2026, 12, 1)) and either.runs_on(date(2026, 12, 7))
        assert only_the_first.runs_on(date(2026, 12, 1))
        assert not only_the_first.runs_on(date(2026, 12, 7))

    @pytest.mark.parametrize(
        ("line", "says"),
        [
            ("0 8 * *", "five fields"),
            ("0 8 * * * *", "five fields"),
            ("60 8 * * *", "minute of a cron line is 0 to 59"),
            ("0 8 W * *", "not a day of the month"),
            ("0 8 L-2 * *", "not a day of the month"),
            ("0 8 * * L", "not a weekday"),
            ("0 8 * * MOX", "MOX is not a weekday"),
            ("*/0 8 * * *", "at least 1"),
            ("0 8 * * FRI-MON", "low to high"),
        ],
    )
    def test_a_line_that_cannot_be_one_says_why(self, line: str, says: str) -> None:
        with pytest.raises(schedules.ScheduleRefusal, match=says):
            schedules.parsed(line, NOW)

    def test_a_leap_day_is_kept_and_its_next_time_found_years_ahead(self) -> None:
        leap_day = routines.schedule_of("0 9 29 2 *", NOW)

        assert schedules.upcoming(leap_day, NOW, open_every_day, count=2) == [
            ist("2028-02-29 09:00"),
            ist("2032-02-29 09:00"),
        ]

    def test_l_is_the_last_day_of_each_month_however_long(self) -> None:
        last_day = routines.schedule_of("0 9 L * *", NOW)
        february = routines.schedule_of("0 9 L FEB *", NOW)

        assert schedules.upcoming(last_day, NOW, open_every_day, count=3) == [
            ist("2026-12-31 09:00"),
            ist("2027-01-31 09:00"),
            ist("2027-02-28 09:00"),
        ]
        assert schedules.upcoming(february, NOW, open_every_day, count=2) == [
            ist("2027-02-28 09:00"),
            ist("2028-02-29 09:00"),
        ]
        assert routine_cron.parse("0 9 1,l * *").text == "0 9 1,L * *"

    @pytest.mark.parametrize(
        "line", ["0 9 31 2 *", "0 9 30 2 *", "0 9 31 4,6,9,11 *", "0 9 30 2 */2"]
    )
    def test_a_date_no_month_has_is_refused(self, line: str) -> None:
        with pytest.raises(routines.RoutineRefusal, match="never comes due"):
            routines.schedule_of(line, NOW)

    @pytest.mark.parametrize("line", ["0 9 31 2 MON", "0 9 31 */2 *", "0 9 30 2 MON,FRI"])
    def test_a_rule_another_field_lets_run_is_kept(self, line: str) -> None:
        assert schedules.upcoming(routines.schedule_of(line, NOW), NOW, open_every_day)

    @pytest.mark.parametrize(
        ("line", "words"),
        [
            ("0 9 * * *", "Every day at 09:00 IST"),
            ("0 9 1-31 * MON", "Every day at 09:00 IST"),
            ("0 9 * * */2", "Tue, Thu, Sat, Sun at 09:00 IST"),
            ("30 */6 * * *", "Every day at 00:30, 06:30, 12:30 and 18:30 IST"),
            (
                "5-50/15 9-15 * * MON-FRI",
                "Every 15 minutes from 09:05 to 15:50 IST, weekdays",
            ),
            ("0 9 1,15 * *", "Monthly on day 1 and 15 at 09:00 IST"),
            ("0 9 L * *", "Monthly on the last day at 09:00 IST"),
            ("0 9 1,L * *", "Monthly on day 1 and the last day at 09:00 IST"),
            ("30 15 15 3 *", "Yearly on 15 Mar at 15:30 IST"),
            ("0 9 L FEB *", "Yearly on the last day of Feb at 09:00 IST"),
            ("0 9 30,L 2 *", "Yearly on the last day of Feb at 09:00 IST"),
            ("0 9 29,30 2 *", "Yearly on 29 Feb at 09:00 IST"),
            ("0 9 1 1,7 *", "Cron 0 9 1 1,7 *, in IST"),
            ("0 9 L * MON", "Cron 0 9 L * MON, in IST"),
            ("0 9 */2 * *", "Cron 0 9 */2 * *, in IST"),
            ("0 9 * */2 *", "Cron 0 9 * */2 *, in IST"),
            ("0 9 1 * */2", "Cron 0 9 1 * */2, in IST"),
            ("0 9 1 * MON", "Cron 0 9 1 * MON, in IST"),
            ("0 */2 * * *", "Cron 0 */2 * * *, in IST"),
            ("*/15 */2 * * *", "Cron */15 */2 * * *, in IST"),
            ("*/25 9-10 * * *", "Cron */25 9-10 * * *, in IST"),
        ],
    )
    def test_a_line_is_said_plainly_only_when_its_fields_allow_it(
        self, line: str, words: str
    ) -> None:
        assert schedules.describe(schedules.parsed(line, NOW)) == words

    @pytest.mark.parametrize(
        ("line", "words"),
        [
            (
                "0 15 L * *",
                "Monthly on the last day at 15:00 IST, skipped when the market is closed that day",
            ),
            (
                "30 15 15 3 *",
                "Yearly on 15 Mar at 15:30 IST, skipped when the market is closed that day",
            ),
            ("0 9 * * MON-FRI", "Weekdays at 09:00 IST, on trading days"),
        ],
    )
    def test_a_date_on_trading_days_says_it_is_skipped_when_the_market_is_closed(
        self, line: str, words: str
    ) -> None:
        schedule = schedules.parsed({"text": line, "trading_days": True}, NOW)

        assert schedules.describe(schedule) == words


class TestWords:
    @pytest.mark.parametrize(
        ("text", "words", "first"),
        [
            ("every 15m", "Every 15 minutes, all day, every day", "2026-12-07 10:15"),
            ("every 2h", "Every 2 hours, all day, every day", "2026-12-07 12:00"),
            (
                MARKET_MINUTES,
                "Every minute from 09:15 to 15:30 IST, on trading days",
                "2026-12-07 10:01",
            ),
            ("0 8 * * MON-FRI", "Weekdays at 08:00 IST", "2026-12-08 08:00"),
            ("weekdays at 9:15", "Weekdays at 09:15 IST", "2026-12-08 09:15"),
            ("every monday 9am", "Mon at 09:00 IST", "2026-12-14 09:00"),
            ("daily at 7am", "Every day at 07:00 IST", "2026-12-08 07:00"),
            ("monday, wednesday at 9am", "Mon, Wed at 09:00 IST", "2026-12-09 09:00"),
            ("in 30m", "Once, at 10:30 IST on Mon 7 Dec 2026", "2026-12-07 10:30"),
            ("2026-12-15 09:15", "Once, at 09:15 IST on Tue 15 Dec 2026", "2026-12-15 09:15"),
            ("2026-12-15T03:45Z", "Once, at 09:15 IST on Tue 15 Dec 2026", "2026-12-15 09:15"),
            ("tomorrow at 9:15", "Once, at 09:15 IST on Tue 8 Dec 2026", "2026-12-08 09:15"),
            (
                "*/15 9-15 * * MON-FRI",
                "Every 15 minutes from 09:00 to 15:45 IST, weekdays",
                "2026-12-07 10:15",
            ),
            ("0 9,17 * * 1-5", "Weekdays at 09:00 and 17:00 IST", "2026-12-07 17:00"),
            ("30 8 1 * *", "Monthly on day 1 at 08:30 IST", "2027-01-01 08:30"),
            (
                "every 5 minutes from 9:15am to 3:30pm mon-fri, 3 times",
                "Every 5 minutes from 09:15 to 15:30 IST, weekdays, stops after 3 runs",
                "2026-12-07 10:05",
            ),
        ],
    )
    def test_a_phrase_or_cron_line_is_stored_said_and_timed(
        self, text: str, words: str, first: str
    ) -> None:
        schedule = schedules.parsed(text, NOW)

        assert schedules.describe(schedule) == words
        assert schedules.upcoming(schedule, NOW, open_every_day) == [ist(first)]
        assert schedules.checked(schedule.to_dict()) == schedule

    @pytest.mark.parametrize("text", ["banana", "9:15", "every day", "every 2 days", ""])
    def test_words_it_cannot_read_are_refused_with_what_it_reads(self, text: str) -> None:
        with pytest.raises(schedules.ScheduleRefusal, match="every 15m.*0 8 \\* \\* MON-FRI"):
            schedules.parsed(text, NOW)

    def test_a_typed_schedule_takes_the_page_s_switches(self) -> None:
        schedule = schedules.parsed(
            {"text": "weekdays at 9:15", "trading_days": True, "repeat": 4}, NOW
        )

        assert (schedule.kind, schedule.trading_days, schedule.repeat) == ("daily", True, 4)

    @pytest.mark.parametrize(
        ("raw", "says"),
        [
            ({"text": "every 15m", "kind": "interval"}, "not both"),
            ({"text": "every 15m", "trading_days": "yes"}, "true or false"),
            ({"text": "every 15m", "repeat": "4"}, "how many runs"),
            ("in 30m, 3 times", "runs once"),
            ("every 15m " + "x" * schedules.TEXT_CHARS, "at most"),
            (15, "not a schedule"),
        ],
    )
    def test_a_typed_schedule_that_cannot_be_one_says_why(self, raw: Any, says: str) -> None:
        with pytest.raises(schedules.ScheduleRefusal, match=says):
            schedules.parsed(raw, NOW)

    def test_the_busiest_day_counts_a_day_s_times(self) -> None:
        def runs_a_day(text: str) -> int:
            return schedules.busiest_day(schedules.parsed(text, NOW))

        assert runs_a_day(MARKET_MINUTES) == 376
        assert runs_a_day("every 15m") == 96
        assert runs_a_day("0 8 * * MON-FRI") == 1
        assert runs_a_day("0 9,17 * * 1-5") == 2
        assert runs_a_day("30 8 1 * *") == 1
        assert runs_a_day("in 30m") == 1


@pytest.mark.usefixtures("store")
class TestEveryMinute:
    def test_a_routine_every_minute_runs_each_minute(self) -> None:
        routine = made()
        starter = Starter()

        started = [routines.run_due(starter, minute(n)) for n in range(4)]

        assert started == [1, 1, 1, 1]
        assert [run["scheduled_for"][11:16] for run in run_rows(routine)] == [
            "04:33",
            "04:32",
            "04:31",
            "04:30",
        ]

    def test_minutes_behind_a_run_still_answering_share_one_skipped_row(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        routine = made()
        routines.run_due(Starter(), minute(0))
        monkeypatch.setattr(live_turns, "busy", lambda *_args: True)
        starter = Starter()

        for n in range(1, 4):
            routines.run_due(starter, minute(n))

        assert starter.asked == []
        skipped, started = run_rows(routine)
        assert (skipped["status"], skipped["outcome"], skipped["times"]) == (
            "skipped",
            routines.BUSY,
            3,
        )
        assert skipped["first_for"][11:16] == "04:31" and skipped["scheduled_for"][11:16] == "04:33"
        assert started["status"] == "started" and started["times"] == 1

    def test_a_run_still_starting_holds_the_next_minute_back(self) -> None:
        routine = made()
        assert agent_db.claim_routine_run(routine, USER, NOW, "starting") is not None
        starter = Starter()

        routines.run_due(starter, minute(1))

        assert starter.asked == []
        assert run_rows(routine)[0]["outcome"] == routines.BUSY

    def test_run_now_waits_for_the_run_still_answering(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        routine = made()
        routines.run_due(Starter(), minute(0))
        monkeypatch.setattr(live_turns, "busy", lambda *_args: True)

        assert routines.run_now(routine, USER, Starter()) == (None, routines.STILL_RUNNING)

    def test_a_routine_that_came_due_many_times_while_stopped_runs_once_late(self) -> None:
        routine = made()
        starter = Starter()

        routines.run_due(starter, minute(90))

        assert len(starter.asked) == 1
        assert [run["status"] for run in run_rows(routine)] == ["started"]

    def test_a_repeat_stops_after_its_runs_and_resuming_starts_them_again(self) -> None:
        routine = made("every minute, 2 times")
        starter = Starter()

        for n in range(4):
            routines.run_due(starter, minute(n))

        assert len(starter.asked) == 2
        stored = agent_db.get_routine(routine, USER)
        assert stored is not None
        assert (stored["enabled"], stored["runs_left"]) == (False, 0)
        assert routines.next_times(stored, NOW) == []
        resumed, _error = agent_db.update_routine(routine, USER, {"enabled": True})
        assert resumed is not None and resumed["runs_left"] == 2
        assert len(routines.next_times(resumed, NOW, 3)) == 2

    def test_saving_the_same_schedule_keeps_the_runs_left(self) -> None:
        routine = made("every minute, 3 times")
        routines.run_due(Starter(), minute(0))
        same = routines.checked({"schedule": "every minute, 3 times"}, creating=False)
        other = routines.checked({"schedule": "every 2 minutes, 3 times"}, creating=False)

        kept, _error = agent_db.update_routine(routine, USER, same)
        assert kept is not None and kept["runs_left"] == 2
        changed, _error = agent_db.update_routine(routine, USER, other)
        assert changed is not None and changed["runs_left"] == 3


@pytest.mark.usefixtures("store")
class TestDailyLimit:
    def test_runs_past_the_limit_are_skipped_and_the_trader_is_told_once_a_day(self) -> None:
        routine = made(ai_runs_per_day=2)
        starter = Starter()

        for n in range(5):
            routines.run_due(starter, minute(n))

        assert len(starter.asked) == 2
        newest = run_rows(routine)[0]
        assert (newest["status"], newest["outcome"], newest["times"]) == (
            "skipped",
            routine_limits.reason(2),
            3,
        )
        (line,) = inbox()
        assert (line["kind"], line["subject"]) == ("failed", "Tape")
        assert line["text"] == routine_limits.notice(2)

    def test_the_limit_opens_again_the_next_ist_day(self) -> None:
        routine = made(ai_runs_per_day=1)
        for n in range(2):
            routines.run_due(Starter(), minute(n))
        agent_db.db_session.query(agent_db.AgRoutineRun).update({"created_at": NOW})
        agent_db.db_session.commit()
        tomorrow = NOW + timedelta(days=1)
        starter = Starter()

        routines.run_due(starter, tomorrow)
        routines.run_due(starter, tomorrow + timedelta(minutes=1))

        assert len(starter.asked) == 1
        assert [line["kind"] for line in inbox()] == ["failed", "failed"]
        assert run_rows(routine)[0]["outcome"] == routine_limits.reason(1)

    def test_run_now_is_neither_held_back_nor_counted(self) -> None:
        routine = made(ai_runs_per_day=1)
        routines.run_due(Starter(), minute(0))

        outcome, error = routines.run_now(routine, USER, Starter())

        assert error is None and outcome is not None and outcome.started
        assert routine_limits.runs_today(routine, NOW) == 1

    def test_runs_that_cannot_be_counted_wait_without_a_record(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        routine = made()
        monkeypatch.setattr(agent_db, "ai_runs_since", lambda *_args: None)
        starter = Starter()

        assert routines.run_due(starter, minute(0)) == 0
        assert starter.asked == [] and run_rows(routine) == []

    @pytest.mark.parametrize("limit", [0, 1441, "24", True, 2.5])
    def test_a_limit_that_cannot_be_one_is_refused(self, limit: Any) -> None:
        with pytest.raises(routines.RoutineRefusal, match="1 to 1440"):
            made(ai_runs_per_day=limit)

    def test_a_new_routine_starts_with_the_default_limit(self) -> None:
        stored = agent_db.get_routine(made(), USER)

        assert stored is not None
        assert (stored["kind"], stored["ai_runs_per_day"]) == ("ai", routine_limits.DEFAULT)


@pytest.mark.usefixtures("store")
class TestTool:
    def test_a_bot_makes_a_routine_from_words_and_says_its_next_times(self) -> None:
        reply = tool().routine_manage(
            "create", name="Tape", task="Read the tape", when=MARKET_MINUTES
        )

        assert "Every minute from 09:15 to 15:30 IST, on trading days" in reply
        assert "Next: 10:01 IST on Mon 7 Dec, 10:02 IST on Mon 7 Dec, 10:03 IST on Mon 7 Dec." in (
            reply
        )
        assert "up to 376 times a day and starts at most 24 AI runs a day" in reply

    def test_a_bot_makes_a_routine_from_a_cron_line(self) -> None:
        reply = tool().routine_manage(
            "create", name="Brief", task="Brief me", when="0 8 * * MON-FRI", ai_runs_per_day=3
        )

        assert "Weekdays at 08:00 IST" in reply and "Next: 08:00 IST on Tue 8 Dec" in reply
        (routine,) = agent_db.list_routines(USER, None) or []
        assert routine["ai_runs_per_day"] == 3

    @pytest.mark.parametrize(
        ("values", "says"),
        [
            ({"when": "banana"}, "not a schedule OpenAlgo reads"),
            ({"when": "every 15m", "schedule": routine_tests.WEEKDAYS_0920}, "once"),
            ({"when": "every 15m", "ai_runs_per_day": 5000}, "1 to 1440"),
        ],
    )
    def test_a_schedule_or_limit_that_cannot_be_one_makes_nothing(
        self, values: dict[str, Any], says: str
    ) -> None:
        reply = tool().routine_manage("create", name="x", task="y", **values)

        assert says in reply
        assert agent_db.list_routines(USER, None) == []

    def test_a_bot_changes_a_routine_s_schedule_in_words(self) -> None:
        tool().routine_manage("create", name="x", task="y", when="every 15m")
        (routine,) = agent_db.list_routines(USER, None) or []

        reply = tool().routine_manage("change", routine=routine["id"], when="weekdays at 9:15")

        assert "Now #" in reply and "Weekdays at 09:15 IST" in reply and "Next:" in reply


@pytest.mark.usefixtures("store")
class TestRoutes:
    def test_a_schedule_is_previewed_before_it_is_saved(self, routes: Any) -> None:
        status, body = bot_tests.call(
            routes, "post", "/routines/preview", {"schedule": MARKET_MINUTES}
        )

        assert status == 200, body
        found = body["data"]
        assert found["described"] == "Every minute from 09:15 to 15:30 IST, on trading days"
        assert found["schedule"]["kind"] == "interval"
        assert found["schedule"]["every_minutes"] == 1
        assert found["next"] == [
            "2026-12-07T04:31:00+00:00",
            "2026-12-07T04:32:00+00:00",
            "2026-12-07T04:33:00+00:00",
        ]
        assert found["runs_per_day"] == 376

    @pytest.mark.parametrize(
        ("body", "says"),
        [
            ({"schedule": "banana"}, "not a schedule OpenAlgo reads"),
            ({"schedule": "0 8 * * MOX"}, "MOX is not a weekday"),
            ({"schedule": {"kind": "once", "at": "2026-12-01 09:15"}}, "has passed"),
            ({"schedule": "0 9 30 2 *"}, "never comes due"),
            ({}, "needs a schedule"),
            (["every 15m"], "JSON object"),
        ],
    )
    def test_a_preview_that_cannot_be_one_says_why(self, routes: Any, body: Any, says: str) -> None:
        status, answer = bot_tests.call(routes, "post", "/routines/preview", body)

        assert status == 400 and says in answer["message"]

    def test_a_routine_is_made_from_a_cron_line_with_its_own_limit(self, routes: Any) -> None:
        status, body = bot_tests.call(
            routes,
            "post",
            "/bots/builtin/routines",
            {
                "name": "Brief",
                "task": "Brief me",
                "schedule": "0 8 * * MON-FRI",
                "ai_runs_per_day": 5,
            },
        )

        assert status == 201, body
        routine = body["data"]
        assert routine["described"] == "Weekdays at 08:00 IST"
        assert routine["schedule"]["cron"] == "0 8 * * MON-FRI"
        assert (routine["ai_runs_per_day"], routine["ai_runs_today"]) == (5, 0)
        assert routine["next_at"] == "2026-12-08T02:30:00+00:00"

        status, body = bot_tests.call(
            routes, "patch", f"/routines/{routine['id']}", {"ai_runs_per_day": "5"}
        )
        assert status == 400 and "1 to 1440" in body["message"]
