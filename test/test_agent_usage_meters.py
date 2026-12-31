"""Usage meters: who started each ledger row, the IST week, the Usage page's figures and the
report a routine or a chat command sends.

Every agent table lives in a scratch SQLite file. No test calls a model: each
turn's stream is written by hand and ends with the usage frame it books.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import test_agent_bots as bot_tests
from agent_engines_harness import agent_app, scratch_agent_db, signed_in
from sqlalchemy import inspect

import blueprints.agent as agent_routes
from blueprints.agent_usage import agent_usage_bp
from database import agent_db
from limiter import limiter
from services.agent import (
    bots,
    compaction,
    live_turns,
    telegram_chat,
    usage_ledger,
    usage_report,
    whatsapp_chat,
)
from services.agent.engines import confinement
from services.agent.unattended import TurnStart
from utils import stream_registry

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")

USER = "usage-meter-tests"
IST = usage_ledger.MONTH_ZONE
#: Wednesday 16 December 2026, 15:00 IST.
WEDNESDAY = datetime(2026, 12, 16, 15, 0, tzinfo=IST)


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    yield
    cleanup()


def rows() -> list[agent_db.AgUsage]:
    agent_db.db_session.expire_all()
    return agent_db.db_session.query(agent_db.AgUsage).order_by(agent_db.AgUsage.id).all()


def frame(**fields: Any) -> dict[str, Any]:
    usage = {"type": "usage", "input_tokens": 1000, "output_tokens": 200, "billing": "metered"}
    usage.update(fields)
    return usage


def sse(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload)}\n\n"


def chat(bot_id: int | None = None, **values: Any) -> int:
    row, failure = agent_db.create_conversation(USER, title="Levels", bot_id=bot_id, **values)
    assert row is not None, failure
    return int(row["id"])


def booked(
    at: datetime,
    *,
    source: str | None,
    conversation_id: int | None = None,
    kind: str = usage_ledger.TURN,
    run_id: str | None = None,
    recorded: bool = True,
    **fields: Any,
) -> None:
    assert usage_ledger.book(
        frame(**fields),
        kind=kind,
        conversation_id=conversation_id,
        source=source,
        run_id=run_id,
    )
    newest = rows()[-1]
    newest.ts = at.astimezone(UTC).replace(tzinfo=None)
    if not recorded:
        newest.source = None
    agent_db.db_session.commit()


def wait_until(check: Callable[[], bool], seconds: float = 10) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.02)
    return check()


class TestTheStampOnTheLedger:
    @pytest.mark.parametrize("source", ["you", "routine", "chat_app", "bot"])
    def test_each_source_is_stored_on_its_row(self, store, source):
        assert usage_ledger.book(
            frame(), kind=usage_ledger.TURN, conversation_id=chat(), source=source
        )

        assert [row.source for row in rows()] == [source]

    def test_the_bot_of_the_chat_is_stored_beside_the_source(self, store):
        desk, failure = agent_db.create_bot(USER, {"name": "Options desk"})
        assert desk is not None, failure

        usage_ledger.book(
            frame(), kind=usage_ledger.TURN, conversation_id=chat(desk["id"]), source="bot"
        )

        [row] = rows()
        assert (row.source, row.bot_id, row.user_id) == ("bot", desk["id"], USER)

    def test_a_source_the_ledger_does_not_know_is_kept_as_not_recorded(self, store):
        assert usage_ledger.book(
            frame(), kind=usage_ledger.TURN, conversation_id=None, source="martian"
        )

        assert [row.source for row in rows()] == [None]

    def test_a_summary_counts_as_the_source_of_the_chats_latest_turn(self, store):
        conversation = chat()
        usage_ledger.book(
            frame(), kind=usage_ledger.TURN, conversation_id=conversation, source="you"
        )
        usage_ledger.book(
            frame(), kind=usage_ledger.TURN, conversation_id=conversation, source="routine"
        )

        usage_ledger.book(
            frame(),
            kind=usage_ledger.COMPACTION,
            conversation_id=conversation,
            source=usage_ledger.FOLLOW,
        )
        usage_ledger.book(
            frame(),
            kind=usage_ledger.MEMORY,
            conversation_id=conversation,
            source=usage_ledger.FOLLOW,
        )

        assert [row.source for row in rows()] == ["you", "routine", "routine", "routine"]

    def test_the_resumed_part_of_a_run_counts_as_the_source_that_started_it(self, store):
        conversation = chat()
        usage_ledger.book(
            frame(),
            kind=usage_ledger.TURN,
            conversation_id=conversation,
            source="chat_app",
            run_id="run-1",
        )
        usage_ledger.book(
            frame(), kind=usage_ledger.TURN, conversation_id=conversation, source="you"
        )

        usage_ledger.book(
            frame(),
            kind=usage_ledger.TURN,
            conversation_id=conversation,
            source=usage_ledger.FOLLOW,
            run_id="run-1",
        )

        assert [row.source for row in rows()] == ["chat_app", "you", "chat_app"]

    def test_a_summary_of_a_chat_with_no_turn_yet_is_not_recorded(self, store):
        usage_ledger.book(
            frame(),
            kind=usage_ledger.COMPACTION,
            conversation_id=chat(),
            source=usage_ledger.FOLLOW,
        )

        assert [row.source for row in rows()] == [None]

    def test_a_row_with_no_source_is_not_recorded_rather_than_followed(self, store):
        conversation = chat()
        usage_ledger.book(
            frame(), kind=usage_ledger.TURN, conversation_id=conversation, source="you", run_id="r"
        )

        usage_ledger.book(
            frame(), kind=usage_ledger.TURN, conversation_id=conversation, source=None, run_id="r"
        )

        assert [row.source for row in rows()] == ["you", None]

    def test_a_summary_asked_for_by_hand_is_yours(self, store, monkeypatch):
        conversation = chat()
        usage_ledger.book(
            frame(), kind=usage_ledger.TURN, conversation_id=conversation, source="routine"
        )
        monkeypatch.setattr(usage_ledger.catalog, "estimate_cost", lambda *_a, **_k: 0.001)

        compaction._ask(SummaryModel(), "summarise", conversation, by=compaction.BY_HAND)
        compaction._ask(SummaryModel(), "summarise", conversation, by=compaction.BY_AUTO)

        assert [row.source for row in rows()] == ["routine", "you", "routine"]

    def test_an_engine_safety_test_is_yours(self, store):
        confinement._book([{"type": "usage", **frame(billing="engine")}], "engine-run-1")

        [row] = rows()
        assert (row.kind, row.source, row.billing) == ("safety_test", "you", "engine")


class TestSourceOfATurn:
    def test_a_turn_the_trader_typed_is_yours(self):
        assert usage_ledger.source_of(None, chat_app=False) == "you"

    def test_a_turn_sent_from_a_chat_app_is_the_chat_apps(self):
        assert usage_ledger.source_of(None, chat_app=True) == "chat_app"

    @pytest.mark.parametrize("origin", ["routine", "code_run", "check_back", "watch"])
    def test_a_turn_the_server_started_is_a_routines(self, origin):
        assert usage_ledger.source_of(origin, chat_app=False) == "routine"
        assert usage_ledger.source_of(origin, chat_app=True) == "routine"

    def test_every_message_origin_has_a_source(self):
        assert set(agent_db.MESSAGE_ORIGINS) == set(usage_ledger.ORIGIN_SOURCES)

    def test_an_origin_with_no_source_is_not_recorded(self, store):
        conversation = chat()
        usage_ledger.book(
            frame(), kind=usage_ledger.TURN, conversation_id=conversation, source="routine"
        )

        usage_ledger.book(
            frame(),
            kind=usage_ledger.TURN,
            conversation_id=conversation,
            source=agent_routes._usage_source("teleport", {}),
        )

        assert [row.source for row in rows()] == ["routine", None]


class SummaryModel:
    id = "gpt-4o-mini"

    def response_stream(self, messages):
        from agno.models.response import ModelResponse, ModelResponseEvent

        yield ModelResponse(content="The trader asked about NIFTY.")
        yield ModelResponse(
            event=ModelResponseEvent.model_request_completed.value,
            input_tokens=400,
            output_tokens=20,
            cache_read_tokens=0,
            reasoning_tokens=None,
        )


@pytest.fixture
def turns(store, monkeypatch) -> Iterator[Any]:
    """The chat route on a default API model whose every answer reports its usage."""
    monkeypatch.setattr(limiter, "enabled", False)
    monkeypatch.setattr(agent_routes, "_openalgo_api_key", lambda _username: "oa-test-key")
    monkeypatch.setattr(agent_routes.builder, "build_agent", lambda *_a, **_k: object())
    release = threading.Event()
    release.set()

    def stream_run(*_args: Any, **_kwargs: Any) -> Iterator[str]:
        release.wait(10)
        yield sse({"type": "token", "delta": "NIFTY is up."})
        yield sse(frame(input_tokens=900, output_tokens=60, cost_usd=0.002))
        yield sse({"type": "done", "reason": "stop"})

    monkeypatch.setattr(agent_routes.agent_stream, "stream_run", stream_run)
    stream_registry._reset_for_tests()
    live_turns._reset_for_tests()
    created, failure = agent_db.create_model(
        {
            "provider_kind": "ollama",
            "model_name": "llama3.1",
            "display_name": "Llama 3.1",
            "base_url": "http://127.0.0.1:11434",
        }
    )
    assert created is not None, failure
    assert agent_db.record_model_test(created["id"], True) == (True, None)
    assert agent_db.set_default_model(created["id"]) == (True, None)
    app = agent_app()
    with app.app_context():
        yield signed_in(app, USER)
    live_turns._reset_for_tests()
    stream_registry._reset_for_tests()


def sources_booked() -> list[str | None]:
    return [row.source for row in rows()]


class TestTheStampOnEachTurn:
    def test_a_message_typed_on_the_agent_page_is_yours(self, turns):
        response = turns.post("/agent/api/chat/stream", json={"message": "How is NIFTY?"})

        assert response.status_code == 200
        response.get_data()
        assert wait_until(lambda: sources_booked() == ["you"])

    def test_a_message_typed_in_the_trading_panel_is_yours(self, turns):
        response = turns.post(
            "/agent/api/chat/stream", json={"message": "How is NIFTY?", "surface": "chart"}
        )

        assert response.status_code == 200
        response.get_data()
        assert wait_until(lambda: sources_booked() == ["you"])
        [row] = rows()
        assert row.conversation_id is not None
        panel = agent_db.get_conversation(row.conversation_id, USER)
        assert panel is not None and panel.opened_on == agent_db.OPENED_ON_TRADING

    @pytest.mark.parametrize("origin", ["routine", "check_back", "watch"])
    def test_a_turn_a_routine_or_a_check_started_is_the_routines(self, turns, origin):
        conversation = chat()

        started = agent_routes.start_unattended_turn(
            USER, conversation, "[Routine] Check NIFTY", {}, origin
        )

        assert started == TurnStart(started=True)
        assert wait_until(lambda: sources_booked() == ["routine"])

    def test_a_message_sent_from_a_chat_app_is_the_chat_apps(self, turns):
        conversation = chat()

        followed = agent_routes.start_channel_turn(USER, conversation, "Is NIFTY up?", False)

        assert followed.start == TurnStart(started=True)
        assert followed.frames is not None
        list(followed.frames)
        followed.frames.close()  # type: ignore[attr-defined]
        assert wait_until(lambda: sources_booked() == ["chat_app"])

    @pytest.mark.parametrize(
        ("kind", "external_id", "chat_id"),
        [("slack", "U0TRADER", "D0TRADER"), ("discord", "111111111111111111", "222")],
    )
    def test_a_message_sent_from_slack_or_discord_is_the_chat_apps(
        self, turns, monkeypatch, kind, external_id, chat_id
    ):
        from database.agent_db import ChannelAccount
        from services.agent import channels, chat_bridge

        app = agent_app()
        monkeypatch.setattr(
            chat_bridge,
            "_connection",
            chat_bridge._Connection(
                app, agent_routes.start_channel_turn, agent_routes.start_channel_resume
            ),
        )
        account = ChannelAccount(kind, external_id, chat_id, "@trader")
        paired = channels.pair(account, channels.new_code(USER, kind).text)
        assert paired.user_id == USER
        said: list[str] = []
        messenger = type(
            "Said",
            (),
            {
                "say": lambda _self, text: said.append(text),
                "working": lambda _self: None,
                "ask": lambda _self, *_a, **_k: None,
                "show": lambda _self, _media: True,
            },
        )()

        with app.app_context():
            chat_bridge.answer(account, "Is NIFTY up?", messenger)

        assert said == ["NIFTY is up."]
        assert wait_until(lambda: sources_booked() == ["chat_app"])

    def test_an_approved_call_resumes_under_the_source_that_started_the_run(
        self, turns, monkeypatch
    ):
        conversation = chat()
        usage_ledger.book(
            frame(),
            kind=usage_ledger.TURN,
            conversation_id=conversation,
            source="chat_app",
            run_id="paused",
        )
        usage_ledger.book(
            frame(), kind=usage_ledger.TURN, conversation_id=conversation, source="you"
        )
        asked, failure = agent_db.add_message(conversation, "user", "Buy one lot of NIFTY")
        assert asked is not None, failure
        answered, failure = agent_db.add_message(
            conversation,
            "assistant",
            "Shall I buy it?",
            notices=[
                {"type": "confirm", "tool": "place_order"},
                {"type": "run", "run_id": "paused"},
            ],
        )
        assert answered is not None, failure
        bot_tests.paused_on(conversation, user=USER)
        monkeypatch.setattr(
            agent_routes.agent_stream,
            "stream_continue",
            lambda *_a, **_k: iter(
                [
                    sse({"type": "start", "run_id": "paused", "session_id": "session-1"}),
                    sse(frame(input_tokens=300, output_tokens=40, cost_usd=0.001)),
                    sse({"type": "done", "reason": "stop"}),
                ]
            ),
        )

        response = turns.post(
            "/agent/api/chat/confirm",
            json={
                "conversation_id": conversation,
                "run_id": "paused",
                "session_id": "session-1",
                "decisions": {"call-1": True},
            },
        )

        assert response.status_code == 200, response.get_data(as_text=True)
        response.get_data()
        assert wait_until(lambda: sources_booked() == ["chat_app", "you", "chat_app"])


class TestBeforeTheMigration:
    """An app started on a database the upgrade has not reached yet, as after a plain
    ``git pull`` and restart."""

    @pytest.fixture
    def old_store(self, store) -> None:
        with agent_db.engine.begin() as connection:
            connection.exec_driver_sql("DROP INDEX ix_ag_usage_conversation")
            connection.exec_driver_sql("DROP INDEX ix_ag_usage_run")
            connection.exec_driver_sql("ALTER TABLE ag_usage DROP COLUMN source")
            connection.exec_driver_sql(
                "INSERT INTO ag_usage (ts, kind, billing, input_tokens, output_tokens,"
                " cached_tokens, reasoning_tokens) VALUES"
                " ('2026-12-01 10:00:00', 'safety_test', 'engine', 100, 10, 0, 0)"
            )

    def test_usage_is_booked_and_counted_once_the_app_has_started(self, old_store):
        agent_db.init_db()

        assert usage_ledger.book(
            frame(cost_usd=0.25), kind=usage_ledger.TURN, conversation_id=chat(), source="you"
        )
        month = usage_ledger.this_month()
        assert month is not None and month.spent_usd == pytest.approx(0.25)
        assert [row.source for row in rows()] == ["you", "you"]

    def test_starting_twice_changes_nothing(self, old_store):
        agent_db.init_db()
        agent_db.init_db()

        indexes = {index["name"] for index in inspect(agent_db.engine).get_indexes("ag_usage")}
        assert {"ix_ag_usage_conversation", "ix_ag_usage_run"} <= indexes
        assert [row.source for row in rows()] == ["you"]

    def test_the_column_the_app_adds_is_the_one_the_model_declares(self, old_store):
        agent_db.init_db()

        [added] = [
            column
            for column in inspect(agent_db.engine).get_columns("ag_usage")
            if column["name"] == "source"
        ]
        declared = agent_db.AgUsage.__table__.c.source
        assert str(added["type"]) == str(declared.type)
        assert added["nullable"] is declared.nullable


class TestTheWeek:
    def test_a_week_starts_on_monday_at_midnight_ist(self):
        assert usage_report.week_start(WEDNESDAY) == datetime(2026, 12, 14, tzinfo=IST)

    def test_monday_just_after_midnight_ist_is_already_the_new_week(self):
        # 18:40 UTC on Sunday is 00:10 IST on Monday.
        moment = datetime(2026, 12, 13, 18, 40, tzinfo=UTC)

        assert usage_report.week_start(moment) == datetime(2026, 12, 14, tzinfo=IST)

    def test_sunday_just_before_midnight_ist_is_still_the_old_week(self):
        moment = datetime(2026, 12, 20, 23, 59, tzinfo=IST)

        assert usage_report.week_start(moment) == datetime(2026, 12, 14, tzinfo=IST)

    def test_weeks_ago_steps_back_a_whole_week_across_a_month_and_a_year(self):
        assert usage_report.week_start(WEDNESDAY, 1) == datetime(2026, 12, 7, tzinfo=IST)
        assert usage_report.week_start(WEDNESDAY, 3) == datetime(2026, 11, 23, tzinfo=IST)
        moment = datetime(2027, 1, 2, 9, 0, tzinfo=IST)
        assert usage_report.week_start(moment) == datetime(2026, 12, 28, tzinfo=IST)

    def test_the_ledger_window_is_the_week_in_naive_utc(self):
        start = usage_report.week_start(WEDNESDAY)

        assert usage_report.ledger_window(start) == (
            datetime(2026, 12, 13, 18, 30),
            datetime(2026, 12, 20, 18, 30),
        )

    @pytest.mark.parametrize(
        "asked",
        [
            pytest.param("9" * 5000, id="5000 nines"),
            pytest.param("0" * 5000 + "1", id="5001 digits"),
            pytest.param("٣", id="arabic three"),
        ],
    )
    def test_a_long_or_foreign_number_is_no_week(self, asked):
        assert usage_report.weeks_ago_of(asked) is None

    @pytest.mark.parametrize("weeks_ago", [-1, usage_report.MAX_WEEKS_AGO + 1])
    def test_a_week_out_of_range_is_refused(self, weeks_ago):
        with pytest.raises(ValueError, match="weeks"):
            usage_report.week_start(WEDNESDAY, weeks_ago)


@pytest.fixture
def week_of_usage(store) -> dict[str, int]:
    """A week of rows from every source, two bots, a plan and an engine, and a row either side."""
    desk, failure = agent_db.create_bot(USER, {"name": "Options desk"})
    assert desk is not None, failure
    scout, failure = agent_db.create_bot(USER, {"name": "Scout"})
    assert scout is not None, failure
    builtin_chat = chat()
    desk_chat = chat(desk["id"])
    scout_chat = chat(scout["id"])
    monday = datetime(2026, 12, 14, tzinfo=IST)

    booked(monday - timedelta(minutes=1), source="you", conversation_id=builtin_chat)
    booked(
        monday + timedelta(minutes=10),
        source="you",
        conversation_id=builtin_chat,
        run_id="r1",
        cost_usd=0.01,
    )
    booked(
        monday + timedelta(minutes=20),
        source="you",
        conversation_id=builtin_chat,
        run_id="r1",
        cost_usd=0.02,
    )
    booked(
        monday + timedelta(days=1, hours=9),
        source="routine",
        conversation_id=desk_chat,
        billing="subscription",
        input_tokens=5000,
        output_tokens=500,
    )
    booked(
        monday + timedelta(days=1, hours=10),
        source="chat_app",
        conversation_id=desk_chat,
        cost_usd=0.5,
    )
    booked(
        monday + timedelta(days=2),
        source="bot",
        conversation_id=scout_chat,
        billing="engine",
        input_tokens=3000,
        output_tokens=300,
    )
    booked(
        monday + timedelta(days=2, hours=1),
        source="you",
        kind=usage_ledger.SAFETY_TEST,
        billing="engine",
        input_tokens=100,
        output_tokens=10,
    )
    booked(
        monday + timedelta(days=6, hours=23, minutes=59),
        source="you",
        recorded=False,
        conversation_id=builtin_chat,
        kind=usage_ledger.COMPACTION,
    )
    booked(monday + timedelta(days=7), source="you", conversation_id=builtin_chat)
    return {"desk": int(desk["id"]), "scout": int(scout["id"])}


class TestTheWeeksFigures:
    def read(self) -> usage_report.Week:
        week = usage_report.read_week(USER, 0, now=WEDNESDAY)
        assert week is not None
        return week

    def test_only_rows_inside_the_ist_week_count(self, week_of_usage):
        week = self.read()

        assert (week.start, week.end) == (date(2026, 12, 14), date(2026, 12, 20))
        assert week.total.tokens == 1200 * 4 + 5500 + 3300 + 110

    def test_each_day_is_split_by_source(self, week_of_usage):
        week = self.read()

        assert [day.day for day in week.days] == [
            date(2026, 12, 14) + timedelta(days=n) for n in range(7)
        ]
        monday, tuesday, wednesday, *_rest, sunday = week.days
        assert monday.by_source == {"you": 2400}
        assert tuesday.by_source == {"routine": 5500, "chat_app": 1200}
        assert wednesday.by_source == {"bot": 3300, "you": 110}
        assert sunday.by_source == {"unknown": 1200}

    def test_plan_and_engine_tokens_are_on_your_plan_with_no_cost(self, week_of_usage):
        week = self.read()

        assert week.total.billed_tokens == 1200 * 4
        assert week.total.plan_tokens == 5500 + 3300 + 110
        assert week.total.cost_usd == pytest.approx(0.53)
        assert week.total.unpriced == 1
        tuesday = week.days[1]
        assert (tuesday.billed_tokens, tuesday.plan_tokens) == (1200, 5500)
        assert tuesday.cost_usd == pytest.approx(0.5)

    def test_the_sources_come_in_a_fixed_order_and_not_recorded_only_when_there(
        self, week_of_usage
    ):
        week = self.read()

        assert [line.source for line in week.sources] == [
            "you",
            "routine",
            "chat_app",
            "bot",
            "unknown",
        ]
        you = week.sources[0]
        assert (you.figures.tokens, you.figures.runs) == (2400 + 110, 2)
        assert you.figures.cost_usd == pytest.approx(0.03)

    def test_each_bot_has_its_tokens_cost_and_runs_largest_first(self, week_of_usage):
        week = self.read()

        lines = {line.key: line for line in week.bots}
        assert [line.key for line in week.bots] == [
            f"bot:{week_of_usage['desk']}",
            "builtin",
            f"bot:{week_of_usage['scout']}",
            "engine_tests",
        ]
        desk = lines[f"bot:{week_of_usage['desk']}"]
        assert (desk.name, desk.figures.tokens, desk.figures.runs) == ("Options desk", 6700, 2)
        assert desk.figures.cost_usd == pytest.approx(0.5)
        builtin = lines["builtin"]
        assert (builtin.name, builtin.figures.tokens, builtin.figures.runs) == (
            bots.builtin_name(),
            3600,
            1,
        )
        assert lines[f"bot:{week_of_usage['scout']}"].name == "Scout"
        tests = lines["engine_tests"]
        assert (tests.name, tests.figures.plan_tokens, tests.figures.runs) == (
            "Engine safety Tests",
            110,
            1,
        )

    def test_a_bot_that_is_gone_is_named_as_gone(self, store):
        booked(WEDNESDAY, source="you", conversation_id=chat())
        [row] = rows()
        row.bot_id = 999
        agent_db.db_session.commit()

        [line] = self.read().bots

        assert (line.key, line.name) == ("bot:999", usage_report.GONE_BOT)

    def test_the_months_total_is_kept_beside_the_week(self, week_of_usage):
        week = self.read()

        assert week.month.month == "2026-12"
        assert week.month.spent_usd == pytest.approx(0.53)

    def test_an_empty_week_reads_as_nothing_used(self, store):
        week = self.read()

        assert week.total == usage_report.Figures()
        assert [line.source for line in week.sources] == ["you", "routine", "chat_app", "bot"]
        assert week.bots == ()

    def test_an_unreadable_ledger_reads_as_none(self, store, monkeypatch):
        def broken(*_args: Any) -> None:
            raise RuntimeError("disk gone")

        monkeypatch.setattr(agent_db.db_session, "query", broken)

        assert usage_report.read_week(USER, 0, now=WEDNESDAY) is None


class TestTheReport:
    def test_the_report_names_the_week_its_sources_and_its_bots(self, week_of_usage):
        week = usage_report.read_week(USER, 0, now=WEDNESDAY)
        assert week is not None

        assert usage_report.report_text(week) == (
            "Agent usage, 14 to 20 Dec 2026 (IST)\n"
            "\n"
            "Total: 13,710 tokens in 5 runs. API spend: $0.5300.\n"
            "On your plan: 8,910 tokens, with no per-token cost.\n"
            "One answer used a model with no published price, so its cost is not counted.\n"
            "\n"
            "By source\n"
            "You: 2,510 tokens, $0.0300, 110 on your plan\n"
            "Routines: 5,500 tokens, on your plan\n"
            "Chat apps: 1,200 tokens, $0.5000\n"
            "Bots: 3,300 tokens, on your plan\n"
            "Not recorded: 1,200 tokens, price unknown\n"
            "\n"
            "By bot\n"
            "Options desk: 6,700 tokens, $0.5000, 5,500 on your plan, 2 runs\n"
            f"{bots.builtin_name()}: 3,600 tokens, $0.0300, 1 run\n"
            "Scout: 3,300 tokens, on your plan, 1 run\n"
            "Engine safety Tests: 110 tokens, on your plan, 1 run\n"
            "\n"
            "December so far: $0.5300 API spend."
        )

    def test_an_empty_week_says_nothing_was_used(self, store):
        week = usage_report.read_week(USER, 1, now=WEDNESDAY)
        assert week is not None

        assert usage_report.report_text(week) == (
            "Agent usage, 7 to 13 Dec 2026 (IST)\n"
            "\n"
            "No agent usage.\n"
            "\n"
            "December so far: $0.00 API spend."
        )

    def test_telegram_answers_usage_with_the_report(self, week_of_usage, monkeypatch):
        monkeypatch.setattr(usage_report, "clock", lambda: WEDNESDAY)
        monkeypatch.setattr(telegram_chat, "_link", lambda *_args: {"user_id": USER})

        said = telegram_chat.usage_reply("5550001", "5550001")

        assert said.startswith("Agent usage, 14 to 20 Dec 2026 (IST)")

    def test_telegram_says_so_when_the_account_is_not_paired(self, store, monkeypatch):
        monkeypatch.setattr(telegram_chat, "_link", lambda *_args: None)

        assert telegram_chat.usage_reply("5550001", "5550001") == telegram_chat.NOT_PAIRED

    def test_whatsapp_answers_usage_with_the_report(self, week_of_usage, monkeypatch):
        monkeypatch.setattr(usage_report, "clock", lambda: WEDNESDAY)

        said = whatsapp_chat.command_reply({"user_id": USER}, "/usage")

        assert whatsapp_chat.is_command("/usage")
        assert said.startswith("Agent usage, 14 to 20 Dec 2026 (IST)")

    def test_a_chat_command_says_so_when_the_ledger_cannot_be_read(self, store, monkeypatch):
        monkeypatch.setattr(usage_report, "read_week", lambda *_a, **_k: None)

        assert usage_report.report_for(USER) == usage_report.UNREADABLE


@pytest.fixture
def page(store, monkeypatch) -> Any:
    monkeypatch.setattr(limiter, "enabled", False)
    monkeypatch.setattr(usage_report, "clock", lambda: WEDNESDAY)
    app = agent_app()
    app.register_blueprint(agent_usage_bp)
    return signed_in(app, USER)


class TestTheRoute:
    def test_the_week_is_served_with_its_days_sources_bots_and_month(self, page, week_of_usage):
        response = page.get("/agent/api/usage/week?weeks_ago=0")

        assert response.status_code == 200
        data = response.get_json()["data"]
        assert (data["start"], data["end"], data["weeks_ago"]) == (
            "2026-12-14",
            "2026-12-20",
            0,
        )
        assert data["label"] == "14 to 20 Dec 2026"
        assert [day["date"] for day in data["days"]][:2] == ["2026-12-14", "2026-12-15"]
        assert data["days"][1]["by_source"] == {"routine": 5500, "chat_app": 1200}
        assert [line["source"] for line in data["sources"]][-1] == "unknown"
        assert data["sources"][0]["label"] == "You"
        assert data["bots"][0]["name"] == "Options desk"
        assert data["total"]["plan_tokens"] == 8910
        assert data["month"]["month"] == "2026-12"

    def test_with_no_week_named_it_is_this_week(self, page, week_of_usage):
        response = page.get("/agent/api/usage/week")

        assert response.get_json()["data"]["start"] == "2026-12-14"

    def test_last_week_is_one_week_ago(self, page, store):
        response = page.get("/agent/api/usage/week?weeks_ago=1")

        assert response.get_json()["data"]["start"] == "2026-12-07"

    @pytest.mark.parametrize(
        "asked",
        ["-1", "53", "one", "1.5", "", "true", pytest.param("9" * 5000, id="5000 nines")],
    )
    def test_a_week_that_is_not_a_whole_number_in_range_is_refused(self, page, asked):
        response = page.get(f"/agent/api/usage/week?weeks_ago={asked}")

        assert response.status_code == 400
        assert response.get_json()["message"] == usage_report.WEEKS_REFUSED

    def test_an_unreadable_ledger_answers_with_the_cause(self, page, monkeypatch):
        monkeypatch.setattr(usage_report, "read_week", lambda *_a, **_k: None)

        response = page.get("/agent/api/usage/week")

        assert response.status_code == 500
        assert response.get_json()["message"] == usage_report.UNREADABLE

    def test_a_visitor_who_is_not_signed_in_is_sent_to_sign_in(self, store):
        app = agent_app()
        app.register_blueprint(agent_usage_bp)

        response = app.test_client().get("/agent/api/usage/week")

        assert response.status_code in (302, 401)


class TestTheTool:
    def toolkit(self, surface: str = "chat") -> Any:
        from services.agent.tools import ToolContext
        from services.agent.tools.usage import UsageToolkit

        return UsageToolkit(
            ToolContext(api_key="k", conversation_id=None, user_id=USER, surface=surface)
        )

    def test_a_bot_reads_this_weeks_report_to_send_on(self, week_of_usage, monkeypatch):
        monkeypatch.setattr(usage_report, "clock", lambda: WEDNESDAY)

        said = self.toolkit().usage_report()

        assert "Agent usage, 14 to 20 Dec 2026 (IST)" in said
        assert "Options desk: 6,700 tokens, $0.5000, 5,500 on your plan, 2 runs" in said

    def test_the_trading_panel_reads_last_weeks_report(self, store, monkeypatch):
        monkeypatch.setattr(usage_report, "clock", lambda: WEDNESDAY)

        said = self.toolkit("chart").usage_report(weeks_ago=1)

        assert "Agent usage, 7 to 13 Dec 2026 (IST)" in said

    @pytest.mark.parametrize("asked", [-1, 53, "last", True, 1.5])
    def test_a_week_out_of_range_is_refused_with_the_range(self, store, asked):
        said = self.toolkit().usage_report(weeks_ago=asked)

        assert usage_report.WEEKS_REFUSED in said
        assert "Agent usage" not in said

    def test_every_bot_and_the_trading_panel_are_offered_it(self):
        from services.agent.tools import SURFACE_CHART, SURFACE_CHAT, registered_specs

        [spec] = [spec for spec in registered_specs() if spec.key == "usage"]

        assert {SURFACE_CHAT, SURFACE_CHART} <= spec.surfaces
        assert spec.engines is True
        assert "usage" in bots.ALWAYS_OFFERED
