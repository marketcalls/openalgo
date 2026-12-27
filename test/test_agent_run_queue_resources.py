"""What background runs start and leave behind, counted while the queue's caps hold.

Each kind of run the clock starts goes through the queue for real: an API
model's turn, an engine's turn on the offline Claude Code fake, and a code
routine's Python. While they run, the threads and child processes are counted
against the caps; once they end, the threads they started and every child
process are gone. Only threads by the names the agent's own code gives them
are counted, since other tests and APScheduler start threads too.
"""

from __future__ import annotations

import threading
import types
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import psutil
import pytest
import test_agent_bots as bot_tests
import test_agent_engines_chat as engine_chat_tests
from agent_engines_harness import agent_app, scratch_agent_db, set_knobs, wait_until

import blueprints.agent as agent_routes
from database import agent_db
from limiter import limiter
from services.agent import clock, live_turns, routines, run_queue
from utils import stream_registry

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")

#: 10:00 IST on Monday 7 December 2026.
NOW = datetime(2026, 12, 7, 4, 30)
SPACING = run_queue.START_SPACING
OWNED = ("agent-turn-", "agent-run", "engine-claude_code-", "openalgo-routine-")
SLOW_RUNNER_S = 90
WAIT_NOT_UNDER_TEST = timedelta(days=1)


def owned_threads(prefix: str = "") -> list[str]:
    return sorted(
        thread.name
        for thread in threading.enumerate()
        if thread.name.startswith(OWNED) and thread.name.startswith(prefix)
    )


def child_pids() -> set[int]:
    found = set()
    for child in psutil.Process().children(recursive=True):
        try:
            if child.status() != psutil.STATUS_ZOMBIE:
                found.add(child.pid)
        except psutil.Error:
            continue
    return found


def made(user: str, minute: int, *, kind: str = "ai", code: str | None = None) -> int:
    values = routines.checked(
        {
            "name": f"Desk {minute:02d}",
            "task": f"Task {minute:02d}",
            "kind": kind,
            "code": code,
            "schedule": {"kind": "daily", "at": f"09:{minute:02d}", "days": "12345"},
        },
        creating=True,
        now_utc=NOW - timedelta(days=3),
    )
    routine, failure = agent_db.create_routine(user, None, values)
    assert routine is not None, failure
    agent_db.db_session.query(agent_db.AgRoutine).filter_by(id=routine["id"]).update(
        {"created_at": NOW - timedelta(days=3)}
    )
    agent_db.db_session.commit()
    return int(routine["id"])


def runs_of(routine_id: int, user: str) -> list[dict[str, Any]]:
    return agent_db.routine_runs(routine_id, user) or []


def ticks(start_turn: Any, now: datetime, count: int) -> datetime:
    for _ in range(count):
        clock.tick(start_turn, now, read_prices=lambda *_args: {})
        now += SPACING
    return now


class _Event:
    def __init__(self, event: str, **fields: Any) -> None:
        self.event = event
        self.run_id = "run-1"
        self.session_id = "session-1"
        for name, value in fields.items():
            setattr(self, name, value)

    def __getattr__(self, _name: str) -> None:
        return None


class GatedAgent:
    """An API model whose answer waits for ``gate`` halfway, as a long tool call does."""

    def __init__(self, gate: threading.Event) -> None:
        self.gate = gate
        self.db = None
        self.model = types.SimpleNamespace(id="gpt-test")

    def run(self, _message: Any, **_kwargs: Any) -> Iterator[_Event]:
        yield _Event("RunStarted")
        yield _Event("RunContent", content="working")
        self.gate.wait(SLOW_RUNNER_S)
        yield _Event("RunContent", content=" done")
        yield _Event("RunCompleted")

    def cancel_run(self, _run_id: str) -> None:
        return None


@pytest.fixture
def api_turns(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[threading.Event]:
    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    monkeypatch.setattr(routines, "trading_day", lambda _day: True)
    monkeypatch.setattr(clock.engine_retest, "due_work", lambda *_a: [])
    monkeypatch.setattr(run_queue, "MAX_WAIT", WAIT_NOT_UNDER_TEST)
    monkeypatch.setattr(limiter, "enabled", False)
    monkeypatch.setattr(agent_routes, "_openalgo_api_key", lambda _username: "oa-test-key")
    gate = threading.Event()
    monkeypatch.setattr(agent_routes.builder, "build_agent", lambda *_a, **_k: GatedAgent(gate))
    stream_registry._reset_for_tests()
    live_turns._reset_for_tests()
    default = bot_tests.model_row("default-model")
    assert agent_db.record_model_test(default, True) == (True, None)
    assert agent_db.set_default_model(default) == (True, None)
    app = agent_app()
    with app.app_context():
        yield gate
    gate.set()
    assert wait_until(lambda: not owned_threads(), SLOW_RUNNER_S)
    live_turns._reset_for_tests()
    stream_registry._reset_for_tests()
    cleanup()


def test_api_turns_run_two_at_once_and_leave_no_thread(api_turns: threading.Event) -> None:
    user = bot_tests.USER
    routine_ids = [made(user, minute) for minute in range(1, 6)]
    before = child_pids()

    now = ticks(agent_routes.start_unattended_turn, NOW, 5)
    assert wait_until(lambda: len(owned_threads("agent-run")) == run_queue.MAX_AI_TURNS)

    during = owned_threads()
    assert len(owned_threads("agent-turn-")) == run_queue.MAX_AI_TURNS, during
    assert len(owned_threads("agent-run")) == run_queue.MAX_AI_TURNS, during
    assert run_queue.status()["queued"]["ai"] == 3
    assert child_pids() - before == set()
    api_turns.set()

    def all_ran() -> bool:
        nonlocal now
        now = ticks(agent_routes.start_unattended_turn, now, 1)
        statuses = [[run["status"] for run in runs_of(r, user)] for r in routine_ids]
        each_once = all(len(found) == 1 and found[0] in ("started", "ran") for found in statuses)
        return each_once and not live_turns.running_ids(user)

    assert wait_until(all_ran, SLOW_RUNNER_S)
    assert wait_until(lambda: not owned_threads(), SLOW_RUNNER_S), owned_threads()
    assert run_queue.status()["running"] == {"ai": 0, "engines": {}, "code": 0}


store = engine_chat_tests.store
engines = engine_chat_tests.engines
app = engine_chat_tests.app
client = engine_chat_tests.client
ready = engine_chat_tests.ready


def test_one_engine_turn_per_engine_runs_and_leaves_no_thread_or_process(
    monkeypatch: pytest.MonkeyPatch, app: Any, client: Any, engines: Any, ready: dict
) -> None:
    user = engine_chat_tests.USER
    monkeypatch.setattr(routines, "trading_day", lambda _day: True)
    monkeypatch.setattr(clock.engine_retest, "due_work", lambda *_a: [])
    monkeypatch.setattr(run_queue, "MAX_WAIT", WAIT_NOT_UNDER_TEST)
    live_turns._reset_for_tests()
    assert client.post(f"{engine_chat_tests.API}/models/{ready['id']}/default").status_code == 200
    set_knobs(engines.home, "claude", turn="hang")
    run_queue.resolve_engines_with(agent_routes.background_engine)
    first, second = made(user, 1), made(user, 2)
    before = child_pids()

    with app.app_context():
        now = ticks(agent_routes.start_unattended_turn, NOW, 3)
        assert wait_until(lambda: len(owned_threads("engine-claude_code-out")) == 1, SLOW_RUNNER_S)

        assert run_queue.status()["running"]["engines"] == {"claude_code": 1}
        assert run_queue.status()["queued"]["ai"] == 1
        assert runs_of(second, user) == []
        assert wait_until(lambda: len(owned_threads("engine-claude_code-in")) == 1, SLOW_RUNNER_S)
        assert len(owned_threads("agent-turn-")) == 1
        assert child_pids() - before

        for routine_id in (first, second):
            if routine_id == second:
                now = ticks(agent_routes.start_unattended_turn, now, 1)
            (run,) = runs_of(routine_id, user)
            turn = live_turns.following(run["conversation_id"], user)
            assert turn is not None, run
            turn.abandon()
            assert wait_until(lambda turn=turn: turn.finished, SLOW_RUNNER_S), "a turn never ended"

    assert wait_until(lambda: not owned_threads(), SLOW_RUNNER_S), owned_threads()
    assert wait_until(lambda: not child_pids() - before, SLOW_RUNNER_S), child_pids() - before
    assert run_queue.status()["running"] == {"ai": 0, "engines": {}, "code": 0}
    live_turns._reset_for_tests()


@pytest.fixture
def code_store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    monkeypatch.setattr(routines, "trading_day", lambda _day: True)
    monkeypatch.setattr(clock.engine_retest, "due_work", lambda *_a: [])
    monkeypatch.setattr(run_queue, "MAX_WAIT", WAIT_NOT_UNDER_TEST)
    yield
    cleanup()


def test_code_runs_run_two_at_once_and_leave_no_thread_or_process(
    code_store: None, tmp_path: Path
) -> None:
    user = bot_tests.USER
    flag = (tmp_path / "go").as_posix()
    code = (
        "import os\nimport time\n"
        f"while not os.path.exists({flag!r}):\n    time.sleep(0.05)\n"
        "print('done')\n"
    )
    routine_ids = [made(user, minute, kind="code", code=code) for minute in (1, 2, 3)]
    before = child_pids()

    def never(*_args: Any) -> Any:
        raise AssertionError("a code run started a turn")

    now = ticks(never, NOW, 3)
    assert wait_until(lambda: len(owned_threads("openalgo-routine-output")) == 4, SLOW_RUNNER_S)

    assert run_queue.status()["running"]["code"] == run_queue.MAX_CODE_RUNS
    assert run_queue.status()["queued"]["code"] == 1
    assert runs_of(routine_ids[2], user) == []
    assert child_pids() - before
    Path(flag).write_text("go", encoding="utf-8")

    def all_ran() -> bool:
        nonlocal now
        now = ticks(never, now, 1)
        return all(
            [run["status"] for run in runs_of(routine_id, user)] == ["ran"]
            for routine_id in routine_ids
        )

    assert wait_until(all_ran, SLOW_RUNNER_S), [runs_of(r, user) for r in routine_ids]
    assert wait_until(lambda: not owned_threads("openalgo-routine-o"), SLOW_RUNNER_S)
    assert wait_until(lambda: not child_pids() - before, SLOW_RUNNER_S), child_pids() - before
    assert wait_until(lambda: run_queue.status()["running"]["code"] == 0)
