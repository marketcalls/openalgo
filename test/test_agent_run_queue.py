"""The background run queue: every run the server starts on its own waits for a slot here.

The clock is ticked by hand with a fixed ``now``, so the spacing between
starts and the wait bound are stepped, never slept. A turn runs from the
moment its starter registers it in ``live_turns`` until the test finishes
it, as a model still answering would: what the queue holds is its own
bookkeeping, never a timing.
"""

from __future__ import annotations

import json
import logging
import random
import re
import types
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import test_agent_bots as bot_tests
import test_agent_check_backs as check_back_tests
from agent_engines_harness import agent_app, scratch_agent_db, signed_in

import blueprints.agent as agent_routes
from database import agent_db
from limiter import limiter
from services.agent import (
    check_backs,
    clock,
    live_turns,
    routine_calls,
    routine_code,
    routine_jobs,
    routines,
    run_queue,
)
from services.agent.engines import run as engine_run
from services.agent.engines.turn import TurnRequest
from services.agent.run_queue import Lane
from services.agent.unattended import TurnStart
from utils import runtime, stream_registry

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")

USER = bot_tests.USER
API = bot_tests.API
#: 10:00 IST on Monday 7 December 2026.
NOW = datetime(2026, 12, 7, 4, 30)
SPACING = run_queue.START_SPACING
AI_CAP = run_queue.MAX_AI_TURNS
LATER_TODAY = {"kind": "daily", "at": "15:00", "days": "1"}


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    monkeypatch.setattr(routines, "trading_day", lambda _day: True)
    monkeypatch.setattr(clock.engine_retest, "due_work", lambda *_a: [])
    live_turns._reset_for_tests()
    yield
    live_turns._reset_for_tests()
    cleanup()


def made(
    minute: int,
    *,
    kind: str = "ai",
    bot_id: int | None = None,
    schedule: dict | None = None,
    code: str | None = None,
    check: dict | None = None,
) -> int:
    """A routine due at 09:``minute`` IST on weekdays, whose task names the minute."""
    values = routines.checked(
        {
            "name": f"Desk {minute:02d}",
            "task": f"Task {minute:02d}",
            "kind": kind,
            "code": code,
            "check": check,
            "schedule": schedule or {"kind": "daily", "at": f"09:{minute:02d}", "days": "12345"},
        },
        creating=True,
        now_utc=NOW - timedelta(days=3),
    )
    routine, failure = agent_db.create_routine(USER, bot_id, values)
    assert routine is not None, failure
    agent_db.db_session.query(agent_db.AgRoutine).filter_by(id=routine["id"]).update(
        {"created_at": NOW - timedelta(days=3)}
    )
    agent_db.db_session.commit()
    return int(routine["id"])


def runs(routine_id: int) -> list[tuple[str, str | None]]:
    return [
        (run["status"], run["outcome"]) for run in agent_db.routine_runs(routine_id, USER) or []
    ]


def no_prices(*_args: Any) -> dict:
    return {}


class Turns:
    """Starts each turn as a background turn that answers until the test ends it."""

    def __init__(self) -> None:
        self.running: dict[int, live_turns.LiveTurn] = {}
        self.started: list[str] = []
        self.messages: list[str] = []
        self.most_at_once = 0

    def __call__(
        self, user: str, chat: int, message: str, _options: dict, _origin: str
    ) -> TurnStart:
        self.running[chat] = live_turns.begin(
            chat, user, keep_unwatched=True, waits_unwatched=True, background=True
        )
        found = re.search(r"(Task|Note) \d+", message)
        self.started.append(found.group(0) if found else message)
        self.messages.append(message)
        self.most_at_once = max(self.most_at_once, len(self.running))
        return TurnStart(started=True)

    def end_oldest(self) -> None:
        chat = next(iter(self.running))
        self.running.pop(chat).finish()

    def end_all(self) -> None:
        while self.running:
            self.end_oldest()


def tick(start_turn: Callable[..., TurnStart], now: datetime) -> datetime:
    """One clock tick at ``now``; the first moment the next start may come."""
    clock.tick(start_turn, now, read_prices=no_prices)
    return now + SPACING


def ticks(start_turn: Callable[..., TurnStart], now: datetime, count: int) -> datetime:
    for _ in range(count):
        now = tick(start_turn, now)
    return now


@pytest.mark.usefixtures("store")
class TestTheLine:
    def test_twenty_routines_due_at_once_start_no_more_than_the_cap_in_due_order(self) -> None:
        minutes = list(range(20))
        random.Random(7).shuffle(minutes)
        for minute in minutes:
            made(minute)
        turns = Turns()

        now = ticks(turns, NOW, 20)

        assert turns.started == ["Task 00", "Task 01"]
        assert run_queue.status()["running"]["ai"] == AI_CAP
        assert run_queue.status()["queued"]["ai"] == 20 - AI_CAP
        while len(turns.started) < 20:
            turns.end_oldest()
            now = ticks(turns, now, 2)
        turns.end_all()
        assert turns.started == [f"Task {minute:02d}" for minute in range(20)]
        assert turns.most_at_once == AI_CAP
        assert run_queue.status()["running"]["ai"] == 0
        assert run_queue.status()["queued"]["ai"] == 0

    def test_runs_due_in_the_same_minute_start_the_spacing_apart(self) -> None:
        made(5)
        made(5, schedule={"kind": "daily", "at": "09:05", "days": "12345"})
        turns = Turns()

        tick(turns, NOW)
        tick(turns, NOW + timedelta(seconds=1))

        assert len(turns.started) == 1
        assert run_queue.wait_seconds(NOW + timedelta(seconds=1), 15) == pytest.approx(
            (SPACING - timedelta(seconds=1)).total_seconds()
        )
        tick(turns, NOW + SPACING)
        assert len(turns.started) == 2
        turns.end_all()

    def test_a_run_that_waits_too_long_is_skipped_and_never_starts_late(self) -> None:
        made(1)
        made(2)
        late = made(3)
        turns = Turns()
        now = ticks(turns, NOW, 3)
        assert runs(late) == []

        tick(turns, NOW + run_queue.MAX_WAIT)
        turns.end_all()
        ticks(turns, NOW + run_queue.MAX_WAIT + SPACING, 2)

        assert turns.started == ["Task 01", "Task 02"]
        assert runs(late) == [("skipped", run_queue.WAITED_TOO_LONG)]
        assert now < NOW + run_queue.MAX_WAIT

    def test_a_time_passed_by_while_it_waited_is_skipped_and_the_next_one_waits(self) -> None:
        made(1)
        made(2)
        every_five = made(
            0,
            schedule={
                "kind": "interval",
                "at": "09:15",
                "until": "15:30",
                "every_minutes": 5,
                "days": "12345",
            },
        )
        turns = Turns()
        ticks(turns, NOW, 3)

        tick(turns, NOW + timedelta(minutes=5))
        assert runs(every_five) == [("skipped", run_queue.WAITED_TOO_LONG)]
        turns.end_oldest()
        tick(turns, NOW + timedelta(minutes=5, seconds=15))

        assert turns.started == ["Task 01", "Task 02", "Task 00"]
        assert [status for status, _ in runs(every_five)] == ["started", "skipped"]
        turns.end_all()

    def test_a_routine_whose_last_run_still_answers_is_skipped_as_before(self) -> None:
        every_five = made(
            0,
            schedule={
                "kind": "interval",
                "at": "09:15",
                "until": "15:30",
                "every_minutes": 5,
                "days": "12345",
            },
        )
        turns = Turns()
        tick(turns, NOW)

        tick(turns, NOW + timedelta(minutes=5))

        assert turns.started == ["Task 00"]
        assert [outcome for _, outcome in runs(every_five)] == [routines.BUSY, None]
        turns.end_all()

    def test_work_waiting_at_a_restart_runs_once_after_it(self) -> None:
        made(1)
        made(2)
        waiting = made(3)
        turns = Turns()
        ticks(turns, NOW, 3)

        live_turns._reset_for_tests()
        run_queue._reset_for_tests()
        assert agent_db.fail_interrupted_routine_runs(routines.INTERRUPTED) == 0
        after = Turns()
        ticks(after, NOW + timedelta(minutes=1), 4)

        assert after.started == ["Task 03"]
        assert [status for status, _ in runs(waiting)] == ["started"]
        after.end_all()

    def test_a_check_back_waits_its_turn_and_starts_when_a_slot_frees(self) -> None:
        made(1)
        made(2)
        chat = bot_tests.conversation(USER, None)
        check_back = check_back_tests.stored(chat, due=NOW, note="Note 99")
        turns = Turns()
        now = ticks(turns, NOW, 3)
        assert check_back_tests.status_of(check_back)[0] == "pending"

        turns.end_oldest()
        tick(turns, now)

        assert turns.started == ["Task 01", "Task 02", "Note 99"]
        assert check_back_tests.status_of(check_back)[0] == "started"
        turns.end_all()

    def test_a_check_back_that_waits_too_long_fails_with_the_reason(self) -> None:
        made(1)
        made(2)
        chat = bot_tests.conversation(USER, None)
        check_back = check_back_tests.stored(chat, due=NOW, note="Note 99")
        turns = Turns()
        ticks(turns, NOW, 3)

        tick(turns, NOW + run_queue.MAX_WAIT)

        assert check_back_tests.status_of(check_back) == ("failed", check_backs.WAITED_TOO_LONG)
        turns.end_all()

    def test_a_called_run_waits_in_the_same_line_and_is_skipped_when_it_waits_too_long(
        self,
    ) -> None:
        made(1)
        made(2)
        called = made(30, schedule=LATER_TODAY)
        run_id = agent_db.claim_routine_run(
            called, USER, NOW, "waiting", ai=True, source="webhook", opening="[Routine] Task 30"
        )
        assert run_id is not None
        turns = Turns()
        ticks(turns, NOW, 3)
        assert runs(called) == [("waiting", None)]

        tick(turns, NOW + run_queue.MAX_WAIT + timedelta(seconds=1))

        assert runs(called) == [("skipped", run_queue.WAITED_TOO_LONG)]
        turns.end_all()


@pytest.mark.usefixtures("store")
class TestRunNow:
    def test_run_now_takes_a_free_slot_ahead_of_the_line(self) -> None:
        made(1)
        now_one = made(40, schedule=LATER_TODAY)
        turns = Turns()
        tick(turns, NOW)

        outcome, error = routines.run_now(now_one, USER, turns)

        assert error is None and outcome is not None and outcome.started
        assert turns.started == ["Task 01", "Task 40"]
        turns.end_all()

    def test_run_now_with_every_slot_taken_is_busy_and_says_why(self) -> None:
        made(1)
        made(2)
        now_one = made(40, schedule=LATER_TODAY)
        turns = Turns()
        ticks(turns, NOW, 2)

        outcome, error = routines.run_now(now_one, USER, turns)

        assert error is None
        assert outcome == TurnStart(busy=True, reason=run_queue.full_sentence(Lane.AI))
        assert runs(now_one) == []
        turns.end_all()


@pytest.mark.usefixtures("store")
class TestEngineSlots:
    def test_one_background_turn_per_engine_and_the_rest_wait(self) -> None:
        claude_one = bot_tests.new_bot(name="Claude one")["id"]
        claude_two = bot_tests.new_bot(name="Claude two")["id"]
        codex = bot_tests.new_bot(name="Codex desk")["id"]
        engine_of = {claude_one: "claude_code", claude_two: "claude_code", codex: "codex"}
        run_queue.resolve_engines_with(lambda owner: engine_of.get(owner.bot_id))
        made(1, bot_id=claude_one)
        second_claude = made(2, bot_id=claude_two)
        made(3, bot_id=codex)
        turns = Turns()

        ticks(turns, NOW, 3)

        assert turns.started == ["Task 01", "Task 03"]
        assert run_queue.status()["running"]["engines"] == {"claude_code": 1, "codex": 1}
        assert run_queue.waiting_line(second_claude) == {
            "ahead": 0,
            "line": "Waiting for a free slot (0 ahead)",
        }
        turns.end_oldest()
        ticks(turns, NOW + timedelta(seconds=15), 2)
        assert turns.started == ["Task 01", "Task 03", "Task 02"]
        turns.end_all()

    def test_a_model_that_cannot_be_read_runs_as_an_api_model(self) -> None:
        def unreadable(_owner: run_queue.Owner) -> str | None:
            raise RuntimeError("no such model")

        run_queue.resolve_engines_with(unreadable)
        made(1)
        turns = Turns()

        tick(turns, NOW)

        assert turns.started == ["Task 01"]
        turns.end_all()


@pytest.fixture
def claims(monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    """Engine turn claims with the program lookup stubbed; nothing is spawned."""
    engine_run.reset_state()
    monkeypatch.setattr(engine_run, "_program", lambda _spec, _state: ("engine",))
    yield engine_run
    engine_run.reset_state()


def claimed(engine_kind: str, conversation_id: str, *, background: bool) -> Any:
    request = TurnRequest(
        engine_kind=engine_kind,
        conversation_id=conversation_id,
        message="hi",
        system_prompt="S",
        background=background,
    )
    try:
        return engine_run.claim_turn(request)
    except engine_run.TurnRefused as refused:
        return refused


class TestEngineProcesses:
    def test_background_engine_turns_never_take_a_trader_s_engine_slot(self, claims: Any) -> None:
        background = [
            claimed("claude_code", "routine-1", background=True),
            claimed("codex", "routine-2", background=True),
        ]
        trader = [
            claimed("claude_code", f"chat-{n}", background=False)
            for n in range(claims.MAX_ENGINE_PROCESSES)
        ]

        assert all(isinstance(run, claims.EngineRun) for run in background + trader), (
            background + trader
        )
        assert isinstance(
            claimed("claude_code", "chat-over", background=False), claims.EngineSlotsFull
        )
        for run in background + trader:
            run.abandon()
        assert claims.running() == []

    def test_one_background_turn_per_engine(self, claims: Any) -> None:
        first = claimed("claude_code", "routine-1", background=True)

        assert isinstance(first, claims.EngineRun)
        assert isinstance(
            claimed("claude_code", "routine-2", background=True), claims.EngineSlotsFull
        )
        second = claimed("codex", "routine-3", background=True)
        assert isinstance(second, claims.EngineRun)
        first.abandon()
        third = claimed("claude_code", "routine-4", background=True)
        assert isinstance(third, claims.EngineRun)
        for run in (second, third):
            run.abandon()
        assert claims.running() == []

    def test_background_engine_turns_in_all_stop_at_their_cap(
        self, claims: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(run_queue, "MAX_ENGINE_TURNS_PER_KIND", run_queue.MAX_ENGINE_TURNS)
        held = [
            claimed("claude_code", f"routine-{n}", background=True)
            for n in range(run_queue.MAX_ENGINE_TURNS)
        ]

        assert all(isinstance(run, claims.EngineRun) for run in held), held
        assert isinstance(claimed("codex", "routine-over", background=True), claims.EngineSlotsFull)
        for run in held:
            run.abandon()
        assert claims.running() == []


@pytest.fixture
def code_jobs(monkeypatch: pytest.MonkeyPatch, store: None) -> Iterator[list[tuple]]:
    """Code runs whose jobs wait in a list until the test runs them; each does nothing."""
    jobs: list[tuple] = []
    monkeypatch.setattr(routine_jobs, "submit", lambda work, *args: jobs.append((work, args)))
    monkeypatch.setattr(routine_jobs, "_work", lambda *_args: None)
    yield jobs
    while jobs:
        work, args = jobs.pop(0)
        work(*args)


class TestCodeSlots:
    def test_at_most_two_code_runs_at_once_and_the_rest_wait(self, code_jobs: list) -> None:
        for minute in (1, 2, 3):
            made(minute, kind="code", code="print('hi')\n")
        never = Turns()

        now = ticks(never, NOW, 3)

        assert len(code_jobs) == run_queue.MAX_CODE_RUNS
        assert run_queue.status()["running"]["code"] == run_queue.MAX_CODE_RUNS
        assert run_queue.status()["queued"]["code"] == 1
        work, args = code_jobs.pop(0)
        work(*args)
        tick(never, now)
        assert len(code_jobs) == run_queue.MAX_CODE_RUNS
        assert never.started == []

    def test_code_runs_and_turns_have_slots_of_their_own(self, code_jobs: list) -> None:
        made(1, kind="code", code="print('hi')\n")
        made(2, kind="code", code="print('hi')\n")
        made(3)
        made(4)
        turns = Turns()

        ticks(turns, NOW, 4)

        assert len(code_jobs) == run_queue.MAX_CODE_RUNS
        assert turns.started == ["Task 03", "Task 04"]
        turns.end_all()


def waiting_work(routine_id: int, due: datetime) -> run_queue.Work:
    """A routine's run that waits for a slot; the test frees none."""
    return run_queue.Work(
        run_queue.key(run_queue.ROUTINE, routine_id),
        due,
        Lane.AI,
        run_queue.Owner(USER),
        start=lambda _slot: True,
        skip=lambda *_args: None,
        routine_id=routine_id,
    )


def frame(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload)}\n\n"


def queued_lines(routes: types.SimpleNamespace) -> list[Any]:
    status, body = bot_tests.call(routes, "get", "/bots/builtin/routines")
    assert status == 200, body
    return [routine["queued"] for routine in body["data"]]


@pytest.mark.usefixtures("store")
class TestWhatTheTraderSees:
    def test_a_waiting_routine_s_card_says_how_many_wait_ahead(
        self, routes: types.SimpleNamespace
    ) -> None:
        made(1)
        made(2)
        third = made(3)
        fourth = made(4)
        turns = Turns()
        ticks(turns, NOW, 4)

        status, body = bot_tests.call(routes, "get", "/bots/builtin/routines")

        assert status == 200, body
        queued = {routine["id"]: routine["queued"] for routine in body["data"]}
        assert queued[third] == {"ahead": 0, "line": "Waiting for a free slot (0 ahead)"}
        assert queued[fourth] == {"ahead": 1, "line": "Waiting for a free slot (1 ahead)"}
        assert [
            line for routine_id, line in queued.items() if routine_id not in (third, fourth)
        ] == [
            None,
            None,
        ]
        turns.end_all()

    def test_the_page_is_told_each_time_a_routine_s_place_in_line_changes(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        routine_ids = [made(minute) for minute in (1, 2, 3, 4)]
        told: list[dict[int, int]] = []

        def places() -> dict[int, int]:
            lines = {routine_id: run_queue.waiting_line(routine_id) for routine_id in routine_ids}
            return {routine_id: line["ahead"] for routine_id, line in lines.items() if line}

        monkeypatch.setattr(
            run_queue,
            "events",
            types.SimpleNamespace(routines_changed=lambda: told.append(places())),
        )
        *_started, third, fourth = routine_ids
        turns = Turns()

        now = ticks(turns, NOW, 4)
        turns.end_oldest()
        now = tick(turns, now)
        turns.end_oldest()
        tick(turns, now)

        assert told == [{third: 0, fourth: 1}, {fourth: 0}, {}]
        turns.end_all()

    def test_a_run_waiting_only_for_the_spacing_has_no_place_in_line(self) -> None:
        made(1)
        second = made(2)
        turns = Turns()

        tick(turns, NOW)

        assert turns.started == ["Task 01"]
        assert run_queue.waiting_line(second) is None
        turns.end_all()

    def test_a_run_given_back_to_wait_takes_its_real_place_in_line(self) -> None:
        taken = [run_queue.claim(Lane.AI, run_queue.Owner(USER)) for _ in range(AI_CAP)]
        run_queue.offer(
            lambda: [waiting_work(1, NOW), waiting_work(2, NOW + timedelta(minutes=2))],
            NOW,
            {run_queue.ROUTINE},
        )

        with run_queue.handing_back(
            run_queue.key(run_queue.RUN, 9), NOW + timedelta(minutes=1), Lane.AI, 3, NOW, "found"
        ):
            pass

        assert {routine_id: run_queue.waiting_line(routine_id) for routine_id in (1, 3, 2)} == {
            routine_id: {"ahead": ahead, "line": f"Waiting for a free slot ({ahead} ahead)"}
            for routine_id, ahead in ((1, 0), (3, 1), (2, 2))
        }
        for slot in taken:
            assert slot is not None
            slot.release()

    def test_a_routine_whose_run_waits_for_your_approval_says_so_and_not_a_slot(
        self, routes: types.SimpleNamespace, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        made(1)
        turns = Turns()
        tick(turns, NOW)
        (turn,) = turns.running.values()
        told: list[Any] = []
        monkeypatch.setattr(
            live_turns.events, "routines_changed", lambda: told.append(queued_lines(routes))
        )

        turn.append(frame({"type": "engine_request", "request_id": "rq_1"}))
        turn.append(frame({"type": "engine_request_resolved", "request_id": "rq_1"}))

        assert told == [
            [{"ahead": None, "line": routines.APPROVAL_LINE}],
            [None],
        ]
        turns.end_all()

    def test_a_full_queue_is_logged_once_until_it_has_room(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        for minute in (1, 2, 3):
            made(minute)
        turns = Turns()

        with caplog.at_level(logging.INFO, logger=run_queue.__name__):
            now = ticks(turns, NOW, 6)
            turns.end_all()
            now = ticks(turns, now, 2)
            turns.end_all()
            made(4)
            made(5)
            made(6)
            ticks(turns, now, 6)

        full = [record for record in caplog.records if "at their limit" in record.getMessage()]
        assert len(full) == 2, [record.getMessage() for record in full]
        turns.end_all()

    def test_the_system_report_counts_background_runs_by_kind(self) -> None:
        from blueprints import admin

        made(1)
        made(2)
        made(3)
        turns = Turns()
        ticks(turns, NOW, 3)

        report = admin._runtime_info()["agent_background_runs"]

        assert report["running"] == {"ai": AI_CAP, "engines": {}, "code": 0}
        assert report["queued"] == {"ai": 1, "code": 0}
        assert report["caps"]["ai"] == AI_CAP
        turns.end_all()


routes = bot_tests.routes


def _as_gthread() -> None:
    cls = type("FakeWorker", (), {})
    cls.__module__ = "gunicorn.workers.gthread"
    worker = cls()
    worker.cfg = types.SimpleNamespace(
        worker_class_str="gthread", threads=64, workers=1, graceful_timeout=30
    )
    runtime.register_gunicorn_worker(worker)


@pytest.fixture
def gthread_chats(monkeypatch: pytest.MonkeyPatch, store: None) -> Iterator[Any]:
    """The chat route under a gthread worker, on a default API model whose answers
    wait for ``release``."""
    monkeypatch.setattr(runtime, "_registered", None)
    monkeypatch.setattr(runtime, "_worker_ref", None)
    monkeypatch.delenv("OPENALGO_EFFECTIVE_THREADS", raising=False)
    _as_gthread()
    monkeypatch.setattr(limiter, "enabled", False)
    monkeypatch.setattr(agent_routes, "_openalgo_api_key", lambda _username: "oa-test-key")
    monkeypatch.setattr(agent_routes.builder, "build_agent", lambda *_a, **_k: object())
    stream_registry._reset_for_tests()
    import threading

    release = threading.Event()

    def stream_run(*_args: Any, **_kwargs: Any) -> Iterator[str]:
        release.wait(30)
        yield bot_tests.DONE

    monkeypatch.setattr(agent_routes.agent_stream, "stream_run", stream_run)
    default = bot_tests.model_row("default-model")
    assert agent_db.record_model_test(default, True) == (True, None)
    assert agent_db.set_default_model(default) == (True, None)
    app = agent_app()
    with app.app_context():
        yield types.SimpleNamespace(client=signed_in(app, USER), release=release)
    release.set()
    assert check_back_tests.wait_until(lambda: not live_turns.running_ids(USER), 30)
    stream_registry._reset_for_tests()


def test_a_trader_s_chats_start_while_background_turns_fill_their_slots(
    gthread_chats: Any,
) -> None:
    assert stream_registry.enforced_limit(agent_routes.MAX_CONCURRENT_STREAMS) is not None
    for _ in range(AI_CAP):
        background = bot_tests.conversation(USER, None)
        started = agent_routes.start_unattended_turn(
            USER, background, "[Routine] Task 01", {}, routines.ORIGIN
        )
        assert started.started, started

    answers = [
        gthread_chats.client.post(
            f"{API}/chat/stream",
            json={"message": "Hello", "conversation_id": bot_tests.conversation(USER, None)},
            buffered=False,
        )
        for _ in range(agent_routes.MAX_CONCURRENT_STREAMS)
    ]

    assert [answer.status_code for answer in answers] == [200] * len(answers), [
        answer.get_data(as_text=True) for answer in answers if answer.status_code != 200
    ]
    gthread_chats.release.set()
    for answer in answers:
        answer.get_data()
        answer.close()
    open_now = stream_registry.snapshot()
    assert open_now.get(agent_routes.AGENT_BACKGROUND_KIND, {}).get("peak") == AI_CAP


def test_the_routines_page_is_unchanged_with_nothing_waiting(
    routes: types.SimpleNamespace,
) -> None:
    made(1)

    status, body = bot_tests.call(routes, "get", "/bots/builtin/routines")

    assert status == 200, body
    assert [routine["queued"] for routine in body["data"]] == [None]


def test_the_numbers_live_in_one_place() -> None:
    assert routine_jobs.RUNNING_AT_ONCE == run_queue.MAX_CODE_RUNS
    assert routine_calls.WAIT_LIMIT == run_queue.MAX_WAIT
    assert run_queue.MAX_ENGINE_TURNS <= run_queue.MAX_AI_TURNS
    assert min(check_backs.LATE_LIMIT, routines.LATE_LIMIT) > run_queue.MAX_WAIT


FOUND = "RSI 28 on SBIN"


@pytest.fixture
def checks(monkeypatch: pytest.MonkeyPatch, store: None) -> list[str]:
    """Each check's Python, run in the clock's thread, finding :data:`FOUND`; the ticks it ran at."""
    ran: list[str] = []

    def check(code: str, *, seconds: int, handed: dict[str, Any]) -> routine_code.Outcome:
        ran.append(handed["scheduled_for"])
        return routine_code.Outcome(0, f'{{"wake": true, "context": "{FOUND}"}}', "", 0.1)

    monkeypatch.setattr(routine_jobs, "submit", lambda work, *args: work(*args))
    monkeypatch.setattr(routine_jobs.routine_code, "run", check)
    return ran


def a_check(minute: int, schedule: dict | None = None) -> int:
    return made(minute, kind="check", code="print(1)\n", check={"type": "code"}, schedule=schedule)


class TestChecksWaitingForATurn:
    def test_a_check_that_found_something_runs_once_while_its_turn_waits(
        self, checks: list[str]
    ) -> None:
        made(1)
        made(2)
        check = a_check(3)
        turns = Turns()
        now = ticks(turns, NOW, 3)

        now = ticks(turns, now, 6)

        assert len(checks) == 1
        assert turns.started == ["Task 01", "Task 02"]
        assert run_queue.waiting_line(check) == {
            "ahead": 0,
            "line": "Waiting for a free slot (0 ahead)",
        }
        assert run_queue.status()["queued"] == {"ai": 1, "code": 0}
        turns.end_oldest()
        tick(turns, now)
        assert len(checks) == 1
        assert turns.started == ["Task 01", "Task 02", "Task 03"]
        assert FOUND in turns.messages[-1]
        assert runs(check) == [("started", None)]
        assert run_queue.waiting_line(check) is None
        turns.end_all()

    def test_a_check_that_finds_something_while_a_tick_reads_keeps_it_and_runs_once(
        self, checks: list[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        made(1)
        made(2)
        check = a_check(3)
        jobs: list[Callable[[], None]] = []
        monkeypatch.setattr(
            routine_jobs, "submit", lambda work, *args: jobs.append(lambda: work(*args))
        )
        turns = Turns()
        now = ticks(turns, NOW, 3)
        assert len(jobs) == 1
        assert checks == []

        def the_check_ends_after_the_routines_were_read(*_args: Any) -> list[run_queue.Work]:
            jobs.pop()()
            return []

        monkeypatch.setattr(
            clock.engine_retest, "due_work", the_check_ends_after_the_routines_were_read
        )
        now = tick(turns, now)
        monkeypatch.setattr(clock.engine_retest, "due_work", lambda *_a: [])
        monkeypatch.setattr(routine_jobs, "submit", lambda work, *args: work(*args))
        now = ticks(turns, now, 3)

        assert len(checks) == 1
        assert run_queue.waiting_line(check) == {
            "ahead": 0,
            "line": "Waiting for a free slot (0 ahead)",
        }
        turns.end_oldest()
        tick(turns, now)
        assert len(checks) == 1
        assert FOUND in turns.messages[-1]
        assert runs(check) == [("started", None)]
        turns.end_all()

    def test_a_tick_that_reads_as_a_check_gives_its_run_back_finds_what_it_found(
        self, checks: list[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        made(1)
        made(2)
        check = a_check(3)
        jobs: list[Callable[[], None]] = []
        monkeypatch.setattr(
            routine_jobs, "submit", lambda work, *args: jobs.append(lambda: work(*args))
        )
        turns = Turns()
        now = ticks(turns, NOW, 3)
        release = agent_db.release_routine_run

        def released_as_a_tick_reads(run_id: int) -> None:
            release(run_id)
            tick(turns, now)

        monkeypatch.setattr(agent_db, "release_routine_run", released_as_a_tick_reads)
        monkeypatch.setattr(routine_jobs, "submit", lambda work, *args: work(*args))
        jobs.pop()()
        monkeypatch.setattr(agent_db, "release_routine_run", release)
        now = ticks(turns, now + SPACING, 2)

        assert len(checks) == 1
        turns.end_oldest()
        tick(turns, now)
        assert len(checks) == 1
        assert FOUND in turns.messages[-1]
        assert runs(check) == [("started", None)]
        turns.end_all()

    def test_a_called_check_run_behind_its_routine_s_last_run_keeps_what_it_found(
        self, checks: list[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        check = a_check(30, LATER_TODAY)
        run_id = agent_db.claim_routine_run(
            check, USER, NOW, "waiting", ai=False, source="webhook", opening="[Routine] Task 30"
        )
        assert run_id is not None
        work_key = run_queue.key(run_queue.RUN, run_id)
        woken = routine_jobs.Woken(FOUND, agent_db.RunReport())
        with run_queue.handing_back(work_key, NOW, Lane.AI, check, NOW, woken):
            pass
        answering = [True]
        monkeypatch.setattr(routines, "last_run_answering", lambda *_args: answering[0])
        turns = Turns()

        now = ticks(turns, NOW, 3)

        assert runs(check) == [("waiting", None)]
        assert run_queue.carried(work_key, NOW) is woken
        assert run_queue.waiting_line(check) is None
        answering[0] = False
        tick(turns, now)
        assert checks == []
        assert turns.started == ["Task 30"]
        assert FOUND in turns.messages[-1]
        turns.end_all()

    def test_a_check_that_found_something_in_a_tick_tells_the_page_once(
        self, checks: list[str], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        made(1)
        made(2)
        check = a_check(3)
        turns = Turns()
        now = ticks(turns, NOW, 2)
        told: list[Any] = []
        monkeypatch.setattr(
            run_queue,
            "events",
            types.SimpleNamespace(
                routines_changed=lambda: told.append(run_queue.waiting_line(check))
            ),
        )

        tick(turns, now)

        assert len(checks) == 1
        assert told == [{"ahead": 0, "line": "Waiting for a free slot (0 ahead)"}]
        turns.end_all()

    def test_a_check_whose_turn_waits_too_long_is_skipped_and_ran_once(
        self, checks: list[str]
    ) -> None:
        made(1)
        made(2)
        check = a_check(3)
        turns = Turns()
        now = ticks(turns, NOW, 3)

        tick(turns, now + run_queue.MAX_WAIT)

        assert len(checks) == 1
        assert runs(check) == [("skipped", run_queue.WAITED_TOO_LONG)]
        assert run_queue.waiting_line(check) is None
        turns.end_all()

    def test_run_now_of_a_check_leaves_its_waiting_run_what_it_found(
        self, checks: list[str]
    ) -> None:
        made(1)
        made(2)
        check = a_check(3)
        turns = Turns()
        now = ticks(turns, NOW, 3)
        assert len(checks) == 1
        turns.end_oldest()

        outcome, error = routines.run_now(check, USER, turns)

        assert error is None
        assert outcome == TurnStart(started=True)
        assert len(checks) == 2
        assert run_queue.waiting_line(check) is not None
        turns.end_all()
        tick(turns, now)
        assert len(checks) == 2
        assert FOUND in turns.messages[-1]
        turns.end_all()

    def test_run_now_of_a_check_with_no_turn_free_is_skipped_and_says_why(
        self, checks: list[str]
    ) -> None:
        made(1)
        made(2)
        check = a_check(40, LATER_TODAY)
        turns = Turns()
        ticks(turns, NOW, 2)

        outcome, error = routines.run_now(check, USER, turns)

        assert error is None
        assert outcome == TurnStart(started=True)
        assert len(checks) == 1
        assert runs(check) == [("skipped", run_queue.full_sentence(Lane.AI))]
        assert run_queue.waiting_line(check) is None
        turns.end_all()


@pytest.mark.usefixtures("store")
class TestSlotsFollowTheirTurn:
    @staticmethod
    def started_in(chat: int, slot: run_queue.Slot) -> live_turns.LiveTurn:
        def start(user: str, chat: int, *_args: Any) -> TurnStart:
            live_turns.begin(chat, user, keep_unwatched=True, background=True)
            return TurnStart(started=True)

        slot.starter(start)(USER, chat, "Task", {}, "routine")
        slot.done_starting()
        turn = live_turns.following(chat, USER)
        assert turn is not None
        return turn

    def test_a_turn_s_slot_is_freed_when_it_ends_though_another_runs_in_its_chat(self) -> None:
        first_slot = run_queue.claim(Lane.AI, run_queue.Owner(USER))
        second_slot = run_queue.claim(Lane.AI, run_queue.Owner(USER))
        assert first_slot is not None
        assert second_slot is not None
        first = self.started_in(7, first_slot)
        first.mark_answered()
        second = self.started_in(7, second_slot)
        assert run_queue.status()["running"]["ai"] == 2

        first.finish()
        assert run_queue.status()["running"]["ai"] == 1
        second.finish()
        assert run_queue.status()["running"]["ai"] == 0

    def test_a_turn_that_resumes_one_in_its_chat_holds_its_slot_until_it_ends(self) -> None:
        slot = run_queue.claim(Lane.AI, run_queue.Owner(USER))
        assert slot is not None
        first = self.started_in(7, slot)
        first.mark_answered()
        resumed = live_turns.begin(7, USER, keep_unwatched=True, background=True)

        first.finish()
        assert run_queue.status()["running"]["ai"] == 1
        resumed.finish()
        assert run_queue.status()["running"]["ai"] == 0
