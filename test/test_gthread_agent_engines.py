"""The engine snapshot under the gthread worker, where every request is a real thread.

Many requests reading a stale snapshot together start exactly one refresh;
"Check again" pressed during a refresh queues exactly one more; and a reader
never sees engines from two different refreshes mixed in one snapshot. The
probes are stubbed: what is under test is the bookkeeping around them.

Engine turn claims are claim-under-lock too: many requests for one
conversation start one turn, many conversations take exactly the engine slots,
and a release racing new claims neither loses nor doubles a slot. Nothing is
spawned there; the program lookup is stubbed.

Through the chat route, with the worker registered as gthread and the offline
``claude`` fake: a turn and a Stop leave no stream slot, no turn thread and no
child, and requests racing into one conversation start one turn.
"""

from __future__ import annotations

import json
import threading
import time
import types

import pytest
from agent_engines_harness import (
    agent_app,
    bound_marker_walk,
    isolate,
    scratch_agent_db,
    set_knobs,
    signed_in,
    wait_until,
)

from services.agent.engines import discovery
from services.agent.engines.discovery import EngineState
from services.agent.engines.spec import all_specs

READERS = 16


@pytest.fixture
def stubbed(monkeypatch):
    """Discovery with ``_probe_all`` replaced; each call is one generation."""
    discovery.reset_state()
    monkeypatch.setattr(discovery, "SNAPSHOT_TTL_S", 3600.0)
    gate = threading.Event()
    gate.set()
    probes: list[tuple[dict, bool, bool]] = []
    lock = threading.Lock()

    def probe_all(cli_paths, rescan, forced):
        with lock:
            probes.append((dict(cli_paths), rescan, forced))
            generation = len(probes)
        assert gate.wait(30)
        states = []
        for spec in all_specs():
            states.append(EngineState(spec.kind, installed=True, version=f"{generation}.0.0"))
            time.sleep(0.001)
        return tuple(states)

    monkeypatch.setattr(discovery, "_probe_all", probe_all)
    yield gate, probes
    gate.set()
    wait_until(idle, timeout=30)
    discovery.reset_state()


def idle() -> bool:
    return not discovery._in_flight


def run_together(target, count=READERS):
    barrier = threading.Barrier(count)
    results = []
    lock = threading.Lock()

    def worker():
        barrier.wait()
        value = target()
        with lock:
            results.append(value)

    threads = [threading.Thread(target=worker) for _ in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    return results


def test_simultaneous_stale_reads_start_one_refresh(stubbed):
    gate, probes = stubbed
    gate.clear()

    snapshots = run_together(discovery.snapshot)

    assert wait_until(lambda: len(probes) == 1)
    time.sleep(0.2)
    assert len(probes) == 1
    assert all(snap.refreshing for snap in snapshots)
    assert all(snap.states == () for snap in snapshots)
    gate.set()
    assert wait_until(idle)
    assert len(probes) == 1
    assert {state.version for state in discovery.snapshot().states} == {"1.0.0"}


def test_check_again_during_a_refresh_queues_exactly_one_more(stubbed):
    gate, probes = stubbed
    gate.clear()
    assert discovery.request_refresh(rescan=False) is True
    assert wait_until(lambda: len(probes) == 1)

    started = run_together(lambda: discovery.request_refresh(rescan=True))

    assert started == [False] * READERS
    gate.set()
    assert wait_until(lambda: len(probes) == 2)
    assert wait_until(idle)
    time.sleep(0.2)
    assert [(rescan, forced) for _, rescan, forced in probes] == [(False, True), (True, True)]
    assert {state.version for state in discovery.snapshot().states} == {"2.0.0"}


def test_a_reader_never_sees_two_refreshes_mixed(stubbed):
    _, probes = stubbed
    stop = threading.Event()
    problems: list[str] = []
    seen: list[int] = []

    def reader():
        last = 0
        while not stop.is_set():
            states = discovery.snapshot().states
            versions = {state.version for state in states}
            if states and (len(versions) != 1 or len(states) != len(all_specs())):
                problems.append(f"mixed snapshot {versions}")
            if states:
                version = next(iter(versions))
                assert version is not None
                generation = int(version.split(".")[0])
                if generation < last:
                    problems.append(f"went back from {last} to {generation}")
                last = generation
                seen.append(generation)
            time.sleep(0.001)

    readers = [threading.Thread(target=reader) for _ in range(8)]
    for thread in readers:
        thread.start()
    try:
        for _ in range(20):
            discovery.request_refresh(rescan=False)
            assert wait_until(idle)
    finally:
        stop.set()
        for thread in readers:
            thread.join(30)

    assert problems == []
    assert len(probes) >= 20
    assert seen
    final = {state.version for state in discovery.snapshot().states}
    assert final == {f"{len(probes)}.0.0"}


def test_ttl_invalidate_and_saved_paths_each_start_a_refresh(stubbed, monkeypatch):
    _, probes = stubbed

    discovery.snapshot()
    assert wait_until(lambda: len(probes) == 1 and idle())
    discovery.snapshot()
    time.sleep(0.1)
    assert len(probes) == 1

    discovery.invalidate()
    discovery.snapshot()
    assert wait_until(lambda: len(probes) == 2 and idle())

    discovery.snapshot({"codex": "/opt/codex/bin/codex"})
    assert wait_until(lambda: len(probes) == 3 and idle())
    assert probes[-1][0] == {"codex": "/opt/codex/bin/codex"}

    monkeypatch.setattr(discovery, "SNAPSHOT_TTL_S", 0.0)
    discovery.snapshot({"codex": "/opt/codex/bin/codex"})
    assert wait_until(lambda: len(probes) == 4 and idle())
    assert [forced for *_, forced in probes] == [False] * 4


def test_a_refresh_that_fails_does_not_wedge_the_next(monkeypatch):
    discovery.reset_state()
    calls = []

    def broken(cli_paths, rescan, forced):
        calls.append(1)
        raise RuntimeError("probe blew up")

    monkeypatch.setattr(discovery, "_probe_all", broken)
    try:
        assert discovery.request_refresh() is True
        assert wait_until(idle)
        assert discovery.snapshot().states == ()
        assert wait_until(lambda: len(calls) == 2 and idle())
    finally:
        assert wait_until(idle)
        discovery.reset_state()


@pytest.fixture
def claims(monkeypatch):
    """Engine turn claims with the program lookup stubbed; nothing is spawned."""
    from services.agent.engines import run as engine_run

    engine_run.reset_state()
    monkeypatch.setattr(engine_run, "_program", lambda spec: ("claude",))
    yield engine_run
    engine_run.reset_state()


def _claim(engine_run, conversation_id):
    from services.agent.engines.turn import TurnRequest

    request = TurnRequest(
        engine_kind="claude_code",
        conversation_id=conversation_id,
        message="hi",
        system_prompt="S",
    )
    try:
        return engine_run.claim_turn(request)
    except engine_run.TurnRefused as refused:
        return refused


def test_one_conversation_claimed_by_many_requests_at_once_runs_one_turn(claims):
    results = run_together(lambda: _claim(claims, 42))

    won = [r for r in results if isinstance(r, claims.EngineRun)]
    lost = [r for r in results if isinstance(r, claims.ConversationBusy)]
    assert len(won) == 1 and len(lost) == READERS - 1, results
    assert [run.run_id for run in claims.running()] == [won[0].run_id]


def test_many_conversations_at_once_take_exactly_the_engine_slots(claims):
    counter = iter(range(READERS))
    lock = threading.Lock()

    def claim_next():
        with lock:
            conversation_id = next(counter)
        return _claim(claims, conversation_id)

    results = run_together(claim_next)

    won = [r for r in results if isinstance(r, claims.EngineRun)]
    lost = [r for r in results if isinstance(r, claims.EngineSlotsFull)]
    assert len(won) == claims.MAX_ENGINE_PROCESSES, results
    assert len(lost) == READERS - claims.MAX_ENGINE_PROCESSES, results
    assert {run.run_id for run in claims.running()} == {run.run_id for run in won}


def test_releases_racing_new_claims_never_lose_or_double_a_slot(claims):
    held = [_claim(claims, conversation_id) for conversation_id in ("a", "b")]
    assert all(isinstance(run, claims.EngineRun) for run in held)
    counter = iter(range(READERS))
    lock = threading.Lock()

    def release_or_claim():
        with lock:
            turn = next(counter)
        if turn < len(held):
            held[turn].abandon()
            return None
        return _claim(claims, f"new-{turn}")

    results = run_together(release_or_claim)

    won = [r for r in results if isinstance(r, claims.EngineRun)]
    assert all(run.released.is_set() for run in held)
    assert len(won) <= claims.MAX_ENGINE_PROCESSES, results
    assert {run.run_id for run in claims.running()} == {run.run_id for run in won}
    for run in won:
        run.abandon()
    fresh = [_claim(claims, f"after-{n}") for n in range(claims.MAX_ENGINE_PROCESSES)]
    assert all(isinstance(run, claims.EngineRun) for run in fresh), fresh
    for run in fresh:
        run.abandon()
    assert claims.running() == []


# --- Engine turns through the chat route, under the gthread worker -----------

CHAT_USER = "engines-gthread-tests"
STREAM = "/agent/api/chat/stream"
#: Every racer holds a stream slot, so no more than the gthread cap.
ROUTE_RACERS = 6


def _register_gthread_worker() -> None:
    from utils import runtime

    cls = type("FakeWorker", (), {})
    cls.__module__ = "gunicorn.workers.gthread"
    worker = cls()
    worker.cfg = types.SimpleNamespace(
        worker_class_str="gthread", threads=64, workers=1, graceful_timeout=30
    )
    runtime.register_gunicorn_worker(worker)


@pytest.fixture
def chat(monkeypatch, tmp_path):
    """The chat route as a gthread worker runs it, with Claude Code on and added as a model."""
    import blueprints.agent as agent_routes
    from limiter import limiter
    from services.agent.engines import run as engine_run
    from services.agent.engines.preview import PREVIEW_ENV
    from utils import runtime, stream_registry

    monkeypatch.setattr(runtime, "_registered", None)
    monkeypatch.setattr(runtime, "_worker_ref", None)
    monkeypatch.delenv("OPENALGO_EFFECTIVE_THREADS", raising=False)
    stream_registry._reset_for_tests()
    _register_gthread_worker()
    assert stream_registry.enforced_limit(agent_routes.MAX_CONCURRENT_STREAMS) is not None
    assert agent_routes.MAX_CONCURRENT_STREAMS >= ROUTE_RACERS

    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    iso = isolate(monkeypatch, tmp_path, fakes=("claude",))
    bound_marker_walk(monkeypatch, tmp_path)
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "log"))
    monkeypatch.setenv(PREVIEW_ENV, "1")
    monkeypatch.setattr(limiter, "enabled", False)
    monkeypatch.setattr(agent_routes, "_openalgo_api_key", lambda _username: "oa-test-key")
    engine_run.reset_state()
    discovery.request_refresh()
    assert wait_until(lambda: not discovery.snapshot().refreshing, 60)

    app = agent_app()
    client = signed_in(app, CHAT_USER)
    assert client.put("/agent/api/engines/claude_code", json={"enabled": True}).status_code == 200
    added = client.post("/agent/api/engines/claude_code/models", json={"model": None})
    assert added.status_code == 201, added.get_json()
    yield types.SimpleNamespace(
        app=app, client=client, model_id=added.get_json()["data"]["id"], home=iso.home
    )
    engine_run.reset_state()
    discovery.reset_state()
    stream_registry._reset_for_tests()
    cleanup()


def _open_streams() -> int:
    import blueprints.agent as agent_routes
    from utils import stream_registry

    return stream_registry.snapshot().get(agent_routes.AGENT_STREAM_KIND, {"open": 0})["open"]


def _turn_threads() -> list[str]:
    return [t.name for t in threading.enumerate() if t.name.startswith("engine-claude_code-")]


def _frames(text: str) -> list[dict]:
    return [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ")]


def _post_in_thread(chat, body: dict) -> tuple[threading.Thread, dict]:
    outcome: dict = {}

    def post() -> None:
        response = signed_in(chat.app, CHAT_USER).post(STREAM, json=body)
        outcome["status"] = response.status_code
        outcome["text"] = response.get_data(as_text=True)

    thread = threading.Thread(target=post, name="gthread-request", daemon=True)
    thread.start()
    return thread, outcome


def _process_gone(pid: int) -> bool:
    psutil = pytest.importorskip("psutil")
    try:
        return psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return True


def test_a_turn_and_a_cancel_leave_no_slot_thread_or_child(chat):
    from services.agent.engines import run as engine_run

    answered = chat.client.post(STREAM, json={"message": "hi", "model_id": chat.model_id})
    assert answered.status_code == 200
    assert _frames(answered.get_data(as_text=True))[-1]["type"] == "done"
    assert _open_streams() == 0 and engine_run.running() == []
    assert wait_until(lambda: _turn_threads() == [], 15), _turn_threads()

    set_knobs(chat.home, "claude", turn="hang")
    thread, outcome = _post_in_thread(chat, {"message": "wait", "model_id": chat.model_id})
    assert wait_until(lambda: any(run.pid for run in engine_run.running()), 30)
    run = engine_run.running()[0]
    pid = run.pid
    assert _open_streams() == 1

    cancelled = chat.client.post(f"/agent/api/chat/{run.run_id}/cancel")
    assert cancelled.status_code == 200
    thread.join(30)

    assert not thread.is_alive()
    assert outcome["status"] == 200
    assert _frames(outcome["text"])[-1] == {"type": "done", "reason": "cancelled"}
    assert wait_until(lambda: _process_gone(pid), 15)
    assert engine_run.running() == []
    assert _open_streams() == 0
    assert wait_until(lambda: _turn_threads() == [], 15), _turn_threads()


def test_requests_racing_into_one_conversation_start_one_turn(chat):
    from database import agent_db
    from services.agent.engines import run as engine_run

    opened = chat.client.post("/agent/api/conversations", json={"surface": "chat"})
    conversation_id = opened.get_json()["data"]["id"]
    set_knobs(chat.home, "claude", turn="hang")
    barrier = threading.Barrier(ROUTE_RACERS)
    outcomes: list[dict] = []
    lock = threading.Lock()

    def race() -> None:
        client = signed_in(chat.app, CHAT_USER)
        barrier.wait()
        response = client.post(
            STREAM,
            json={"message": "race", "model_id": chat.model_id, "conversation_id": conversation_id},
        )
        outcome = {"status": response.status_code, "text": response.get_data(as_text=True)}
        with lock:
            outcomes.append(outcome)

    threads = [threading.Thread(target=race, daemon=True) for _ in range(ROUTE_RACERS)]
    for thread in threads:
        thread.start()
    assert wait_until(lambda: len(outcomes) == ROUTE_RACERS - 1, 60), outcomes
    assert [o["status"] for o in outcomes] == [409] * (ROUTE_RACERS - 1)
    runs = engine_run.running()
    assert len(runs) == 1

    engine_run.cancel_run(runs[0].run_id)
    for thread in threads:
        thread.join(30)

    assert sorted(o["status"] for o in outcomes) == [200] + [409] * (ROUTE_RACERS - 1)
    users = [m for m in agent_db.list_messages(conversation_id) if m["role"] == "user"]
    assert [m["content"] for m in users] == ["race"]
    assert _open_streams() == 0 and engine_run.running() == []
