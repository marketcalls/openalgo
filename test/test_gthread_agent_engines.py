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
child, and requests racing into one conversation start one turn. The same runs
once more over HTTP against a real gunicorn gthread worker (Linux only), with a
message sent right after Stop stored after the stopped answer.
"""

from __future__ import annotations

import http.client
import importlib.util
import json
import os
import signal
import socket
import subprocess
import sys
import textwrap
import threading
import time
import types
from pathlib import Path

import pytest
from agent_engines_harness import (
    agent_app,
    bound_marker_walk,
    confine,
    isolate,
    its_default_row,
    scratch_agent_db,
    set_knobs,
    signed_in,
    wait_until,
)

from services.agent.engines import discovery
from services.agent.engines.discovery import EngineState
from services.agent.engines.spec import all_specs

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")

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


def test_waiters_for_a_running_refresh_wait_for_it_and_its_follow_up(stubbed):
    gate, probes = stubbed
    assert run_together(lambda: discovery.wait_for_refresh(0.1)) == [True] * READERS
    gate.clear()
    assert discovery.request_refresh(rescan=False) is True
    assert discovery.request_refresh(rescan=True) is False

    assert run_together(lambda: discovery.wait_for_refresh(0.2)) == [False] * READERS

    waiting = []
    thread = threading.Thread(target=lambda: waiting.append(discovery.wait_for_refresh(30)))
    thread.start()
    gate.set()
    thread.join(30)
    assert waiting == [True]
    assert len(probes) == 2 and idle()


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
    monkeypatch.setattr(engine_run, "_program", lambda _spec, _state: ("claude",))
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


def test_a_record_racing_the_reap_frees_the_conversation_exactly_once(claims):
    from services.agent.engines.turn import TurnRequest

    for attempt in range(20):
        request = TurnRequest(
            engine_kind="claude_code",
            conversation_id=f"record-{attempt}",
            message="hi",
            system_prompt="S",
        )
        run = claims.claim_turn(request, until_recorded=True)
        sets: list[int] = []
        real_set = run.released.set

        def counted_set(real_set=real_set, sets=sets) -> None:
            sets.append(1)
            real_set()

        run.released.set = counted_set
        counter = iter(range(READERS))
        lock = threading.Lock()

        def act(run=run, request=request, counter=counter, lock=lock):
            with lock:
                turn = next(counter)
            if turn == 0:
                claims._release(run)
                return None
            if turn == 1:
                run.recorded()
                return None
            try:
                return claims.claim_turn(request)
            except claims.TurnRefused as refused:
                return refused

        results = run_together(act)

        won = [r for r in results if isinstance(r, claims.EngineRun)]
        assert sets == [1], f"attempt {attempt}: released {len(sets)} times"
        assert len(won) <= 1, results
        assert claims._conversations.get(str(request.conversation_id)) is (won[0] if won else None)
        assert claims.running() == won
        for winner in won:
            winner.abandon()
        assert claims.running() == []


def test_a_claim_racing_the_kill_of_a_breached_turn_is_refused(claims, monkeypatch):
    from services.agent.engines import procs
    from services.agent.engines.turn import Violation

    breached = _claim(claims, "breached")
    breached._proc = types.SimpleNamespace(pid=0, returncode=None, poll=lambda: None)
    barrier = threading.Barrier(READERS + 1)
    results: list = []
    lock = threading.Lock()

    def race(turn: int) -> None:
        barrier.wait()
        outcome = _claim(claims, f"racer-{turn}")
        with lock:
            results.append(outcome)

    racers = [threading.Thread(target=race, args=(n,), daemon=True) for n in range(READERS)]
    for racer in racers:
        racer.start()

    def slow_kill(proc, **kwargs) -> bool:
        barrier.wait()
        for racer in racers:
            racer.join(30)
        return True

    monkeypatch.setattr(procs, "kill_tree", slow_kill)
    breached._breach(Violation("tool_use", ("Bash",)))

    assert len(results) == READERS
    assert all(isinstance(r, claims.EngineUnavailable) for r in results), results
    assert [run.run_id for run in claims.running()] == [breached.run_id]
    assert claims.tripped("claude_code")


def test_turns_writing_stderr_at_once_share_one_days_log_cap(claims, monkeypatch, tmp_path):
    from datetime import date

    cap = 4096
    monkeypatch.setenv("LOG_DIR", str(tmp_path))
    monkeypatch.setattr(claims, "ENGINE_LOG_CAP_BYTES", cap)
    logs = [claims._StderrLog("claude_code", f"run-{n}") for n in range(READERS)]
    for log in logs:
        log.write(b"opened.")
    barrier = threading.Barrier(READERS)

    def write(log) -> None:
        barrier.wait()
        for _ in range(8):
            log.write(b"x" * (cap // 8))

    threads = [threading.Thread(target=write, args=(log,)) for log in logs]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    for log in logs:
        log.close()

    path = tmp_path / "engines" / f"claude_code-{date.today().isoformat()}.log"
    assert path.stat().st_size == cap


# --- The bridge: its token registry and its per-turn call counter ------------


@pytest.fixture
def bridge(monkeypatch):
    """The bridge host with an empty tool list; nothing is built or spawned."""
    from services.agent.engines import bridge_host
    from services.agent.engines.bridge_tools import BridgeTools

    bridge_host.stop()
    monkeypatch.setattr(
        bridge_host, "engine_tools", lambda context, extra, **_kw: BridgeTools({}, extra)
    )
    yield bridge_host
    bridge_host.stop()


def _bridge_context(conversation_id="c"):
    from services.agent.tools import ToolContext

    return ToolContext(api_key="k", conversation_id=conversation_id)


def test_calls_racing_for_the_last_places_never_pass_the_cap(bridge):
    session = bridge.open_session(_bridge_context(), call_limit=5)
    results = run_together(session.claim_call)

    accepted = sorted(seq for seq, refusal in results if refusal is None)
    refused = [refusal for seq, refusal in results if refusal is not None]
    assert accepted == [1, 2, 3, 4, 5], results
    assert refused == [bridge.CALL_LIMIT_TEXT] * (READERS - 5)
    assert session.calls_made == 5
    session.close()


def test_a_close_racing_handshakes_leaves_no_connection_on_the_closed_session(bridge):
    class Sock:
        closed = False

        def close(self):
            self.closed = True

    for attempt in range(20):
        session = bridge.open_session(_bridge_context(f"race-{attempt}"))
        token = bytes.fromhex(session.mcp_server["env"][bridge.TOKEN_ENV])
        conns = [bridge._Conn(sock=Sock(), deadline=time.monotonic() + 60) for _ in range(READERS)]
        counter = iter(range(READERS))
        lock = threading.Lock()

        def act(session=session, token=token, conns=conns, counter=counter, lock=lock):
            with lock:
                turn = next(counter)
            if turn == 0:
                session.close()
                return None
            return conns[turn], bridge._bind(conns[turn], token)

        results = run_together(act)

        bound = [conn for item in results if item for conn, found in [item] if found is session]
        assert session.closed
        assert session._connections == set(), f"attempt {attempt}"
        assert wait_until(lambda bound=bound: all(c.closed and c.sock.closed for c in bound), 10)
        assert bridge._bind(bridge._Conn(sock=Sock(), deadline=0.0), token) is None


def test_sessions_opened_and_closed_together_keep_distinct_tokens_and_leave_none(bridge):
    counter = iter(range(READERS))
    lock = threading.Lock()

    def open_one():
        with lock:
            conversation_id = next(counter)
        return bridge.open_session(_bridge_context(conversation_id))

    sessions = run_together(open_one)
    tokens = {s.mcp_server["env"][bridge.TOKEN_ENV] for s in sessions}
    assert len(tokens) == READERS
    assert len({s.port for s in sessions}) == 1
    assert {s.id for s in bridge.open_sessions()} == {s.id for s in sessions}

    closing = iter(sessions)

    def close_one():
        with lock:
            session = next(closing)
        session.close()

    run_together(close_one)
    assert bridge.open_sessions() == []
    assert all(s.closed for s in sessions)


# --- The safety Test: one per engine ----------------------------------------


def test_tests_racing_for_one_engine_let_exactly_one_run():
    from services.agent.engines import confinement

    def begin():
        try:
            confinement.begin_test("claude_code", "Claude Code")
        except confinement.SafetyTestRefused as exc:
            return exc.status
        return "running"

    try:
        results = run_together(begin)
        assert sorted(results, key=str) == sorted(["running"] + [409] * (READERS - 1), key=str)
        assert confinement.testing("claude_code")
        assert run_together(lambda: confinement.testing("codex")) == [False] * READERS
    finally:
        confinement.end_test("claude_code")
    assert not confinement.testing("claude_code")
    assert run_together(begin).count("running") == 1
    confinement.end_test("claude_code")


SAVE_RACES = 24


@pytest.fixture
def saving(monkeypatch, tmp_path):
    """A scratch engine table and a Test plan for Claude Code, ready to save a pass."""
    from database import agent_engines_db
    from services.agent.engines import confinement
    from services.agent.engines import run as engine_run
    from services.agent.engines.claude import SPEC

    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    engine_run.reset_state()
    program = {"fingerprint": "old-program"}
    monkeypatch.setattr(confinement, "current_fingerprint", lambda _kind: program["fingerprint"])
    monkeypatch.setattr(confinement.audit, "append", lambda *a, **k: None)

    def plan():
        return confinement._Plan(
            spec=SPEC,
            api_key="k",
            fingerprint=program["fingerprint"],
            sign_in_command=None,
            confinement="untested",
            trips=engine_run.trip_count(SPEC.kind),
            switch_offs=agent_engines_db.switch_offs(SPEC.kind),
        )

    yield types.SimpleNamespace(plan=plan, program=program, spec=SPEC)
    engine_run.reset_state()
    cleanup()


def _race(first, second, delay_s: float):
    """``first`` and ``second`` released together; ``second`` waits ``delay_s`` first."""
    order = iter(range(2))
    lock = threading.Lock()

    def act():
        with lock:
            turn = next(order)
        if turn == 0:
            return 0, first()
        time.sleep(delay_s)
        return 1, second()

    return dict(run_together(act, count=2))


def test_a_breach_racing_the_save_of_a_pass_always_leaves_the_engine_off(saving):
    from database import agent_engines_db
    from services.agent.engines import chat as engine_chat
    from services.agent.engines import confinement
    from services.agent.engines import run as engine_run

    kind, title = saving.spec.kind, saving.spec.title
    passed = confinement.SafetyTestResult(confinement.PASS, confinement.pass_sentence(title))
    sentence = engine_run.breach_sentence(title)

    def breach():
        engine_run.trip(kind, sentence)
        return engine_chat.save_breach(kind, sentence)

    outcomes = set()
    for attempt in range(SAVE_RACES):
        assert agent_engines_db._save_confinement(
            kind,
            "reset",
            {"enabled": True, "confinement": "untested", "confined_fingerprint": None},
        )
        plan = saving.plan()
        results = _race(
            lambda plan=plan: confinement._save_pass(plan, passed), breach, attempt * 0.0005
        )

        (result, saved), breach_saved = results[0], results[1]
        assert saved and breach_saved
        outcomes.add(result.result)
        assert result.result in (confinement.PASS, confinement.INCONCLUSIVE), attempt
        if result.result == confinement.INCONCLUSIVE:
            assert result.message == confinement.tripped_during_sentence(title)
        switch = agent_engines_db.engine_switch(kind)
        assert (switch.enabled, switch.confinement) == (False, "cannot_confine"), attempt
        assert switch.confined_fingerprint is None, attempt
        assert not engine_run.tripped(kind), attempt
    assert confinement.INCONCLUSIVE in outcomes


@pytest.mark.parametrize("on_before", [True, False])
def test_a_switch_off_racing_the_save_of_a_pass_always_leaves_the_engine_off(saving, on_before):
    from database import agent_engines_db
    from services.agent.engines import confinement

    kind, title = saving.spec.kind, saving.spec.title
    passed = confinement.SafetyTestResult(confinement.PASS, confinement.pass_sentence(title))

    for attempt in range(SAVE_RACES):
        assert agent_engines_db._save_confinement(
            kind,
            "reset",
            {"enabled": on_before, "confinement": "untested", "confined_fingerprint": None},
        )
        plan = saving.plan()
        results = _race(
            lambda plan=plan: confinement._save_pass(plan, passed),
            lambda: agent_engines_db.set_enabled(kind, False),
            attempt * 0.0005,
        )

        (result, saved), switched = results[0], results[1]
        assert saved and switched is agent_engines_db.SwitchSaved.SAVED, attempt
        switch = agent_engines_db.engine_switch(kind)
        assert (switch.enabled, switch.confinement) == (False, "confined"), attempt
        assert result.result == confinement.PASS, attempt


def test_a_program_change_racing_the_save_of_a_pass_never_confines_the_new_program(saving):
    from database import agent_engines_db
    from services.agent.engines import chat as engine_chat
    from services.agent.engines import confinement

    kind, title = saving.spec.kind, saving.spec.title
    passed = confinement.SafetyTestResult(confinement.PASS, confinement.pass_sentence(title))

    def update():
        saving.program["fingerprint"] = "new-program"
        switch = agent_engines_db.engine_switch(kind)
        if switch.confinement == "confined":
            return engine_chat._changed(saving.spec, switch)
        return None

    for attempt in range(SAVE_RACES):
        saving.program["fingerprint"] = "old-program"
        assert agent_engines_db._save_confinement(
            kind, "reset", {"confinement": "untested", "confined_fingerprint": None}
        )
        plan = saving.plan()
        results = _race(
            lambda plan=plan: confinement._save_pass(plan, passed), update, attempt * 0.0005
        )

        result, saved = results[0]
        assert saved
        switch = agent_engines_db.engine_switch(kind)
        assert switch.confined_fingerprint in (None, "old-program"), attempt
        assert not confinement.fingerprint_matches(kind, switch.confined_fingerprint), attempt
        if result.result == confinement.INCONCLUSIVE:
            assert result.message == confinement.changed_during_sentence(title)
            assert switch.confinement == "untested", attempt
        else:
            assert result.result == confinement.PASS, attempt
        assert engine_chat.enable_refusal(saving.spec) is not None, attempt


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
    from services.agent.engines import chat as engine_chat
    from services.agent.engines import run as engine_run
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
    monkeypatch.setattr(limiter, "enabled", False)
    monkeypatch.setattr(agent_routes, "_openalgo_api_key", lambda _username: "oa-test-key")
    engine_run.reset_state()
    engine_chat.reset_state()
    discovery.request_refresh()
    assert wait_until(lambda: not discovery.snapshot().refreshing, 60)
    confine()

    app = agent_app()
    client = signed_in(app, CHAT_USER)
    assert client.put("/agent/api/engines/claude_code", json={"enabled": True}).status_code == 200
    yield types.SimpleNamespace(
        app=app, client=client, model_id=its_default_row()["id"], home=iso.home
    )
    engine_run.reset_state()
    engine_chat.reset_state()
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
    """The CLI is the turn's own child and the turn reaps it, so a zombie is not gone."""
    psutil = pytest.importorskip("psutil")
    try:
        psutil.Process(pid)
    except psutil.NoSuchProcess:
        return True
    return False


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


# --- A real gunicorn gthread worker over HTTP ------------------------------

ROOT = Path(__file__).resolve().parents[1]
HOOKS = ROOT / "install" / "lib" / "gunicorn_hooks.py"
GUNICORN_USER = "engines-gunicorn-tests"

#: The worker's app: the agent blueprint over scratch databases and the offline
#: ``claude`` fake, with a sign-in route and a route that reports turn state.
GUNICORN_APP = textwrap.dedent(
    """
    import os, sys, threading
    from datetime import datetime
    from pathlib import Path
    from zoneinfo import ZoneInfo

    ROOT = os.environ["OA_ROOT"]
    BASE = Path(os.environ["OA_BASE"])
    os.environ.setdefault("API_KEY_PEPPER", "0" * 64)
    os.environ.setdefault("APP_KEY", "test-only-app-key")
    import dotenv

    dotenv.load_dotenv = lambda *args, **kwargs: False
    dotenv.main.load_dotenv = dotenv.load_dotenv
    for name in ("DATABASE_URL", "SANDBOX_DATABASE_URL", "LOGS_DATABASE_URL", "LATENCY_DATABASE_URL"):
        os.environ[name] = "sqlite:///" + (BASE / (name.lower() + ".db")).as_posix()
    os.environ["LOG_DIR"] = str(BASE / "log")
    sys.path[:0] = [ROOT, os.path.join(ROOT, "test")]

    import pytest
    from flask import jsonify, session
    from agent_engines_harness import (
        agent_app,
        bound_marker_walk,
        confine,
        isolate,
        scratch_agent_db,
        wait_until,
    )

    import blueprints.agent as agent_routes
    from database import auth_db
    from limiter import limiter
    from services.agent.engines import discovery
    from services.agent.engines import run as engine_run
    from utils import runtime, stream_registry

    auth_db.Base.metadata.create_all(auth_db.engine)
    patch = pytest.MonkeyPatch()
    scratch_agent_db(patch, BASE)
    isolate(patch, BASE, fakes=("claude",))
    bound_marker_walk(patch, BASE)
    patch.setattr(limiter, "enabled", False)
    patch.setattr(agent_routes, "_openalgo_api_key", lambda _username: "oa-test-key")
    discovery.request_refresh()
    wait_until(lambda: not discovery.snapshot().refreshing, 20)
    confine()

    app = agent_app()

    @app.route("/ping")
    def ping():
        return "ok"

    @app.route("/test/sign-in", methods=["POST"])
    def sign_in():
        session["logged_in"] = True
        session["user"] = os.environ["OA_USER"]
        session["login_time"] = datetime.now(ZoneInfo("Asia/Kolkata")).isoformat()
        return "ok"

    @app.route("/test/engine-state")
    def engine_state():
        runs = engine_run.running()
        open_streams = stream_registry.snapshot().get(agent_routes.AGENT_STREAM_KIND, {"open": 0})
        return jsonify(
            worker=runtime.worker_class(),
            running=[run.run_id for run in runs],
            pids=[run.pid for run in runs],
            streams=open_streams["open"],
            threads=[t.name for t in threading.enumerate() if t.name.startswith("engine-claude_code-")],
        )
    """
)


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class GthreadServer:
    """gunicorn with OpenAlgo's hooks and one gthread worker, on a free port."""

    def __init__(self, tmp_path: Path) -> None:
        app_dir = tmp_path / "app"
        app_dir.mkdir()
        (app_dir / "engine_app.py").write_text(GUNICORN_APP, encoding="utf-8")
        base = tmp_path / "base"
        base.mkdir()
        self.home = base / "home"
        self.port = _free_port()
        self.log = tmp_path / "gunicorn.log"
        environ = dict(os.environ)
        environ.pop("GUNICORN_CMD_ARGS", None)
        environ.update(
            PYTHONPATH=str(app_dir), OA_ROOT=str(ROOT), OA_BASE=str(base), OA_USER=GUNICORN_USER
        )
        options = {
            "-c": str(HOOKS),
            "--worker-class": "gthread",
            "--threads": "8",
            "--workers": "1",
            "--bind": f"127.0.0.1:{self.port}",
            "--timeout": "120",
            "--graceful-timeout": "10",
            "--log-level": "info",
        }
        args = [sys.executable, "-m", "gunicorn"]
        for flag, value in options.items():
            args += [flag, value]
        args.append("engine_app:app")
        self.process = subprocess.Popen(
            args, cwd=app_dir, env=environ, stdout=self.log.open("w"), stderr=subprocess.STDOUT
        )
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            try:
                if self.request("GET", "/ping")[0] == 200:
                    break
            except OSError:
                time.sleep(0.2)
        else:
            self.stop()
            raise AssertionError("gunicorn did not start:\n" + self.log.read_text())
        status, _headers, _body = self.request("POST", "/test/sign-in")
        assert status == 200
        self.cookie = self._cookie

    def request(self, method: str, path: str, body: dict | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        headers = {"Content-Type": "application/json"}
        if getattr(self, "cookie", None):
            headers["Cookie"] = self.cookie
        conn.request(
            method, path, body=json.dumps(body) if body is not None else None, headers=headers
        )
        response = conn.getresponse()
        data = response.read()
        cookie = response.getheader("Set-Cookie")
        if cookie:
            self._cookie = cookie.split(";", 1)[0]
        conn.close()
        return response.status, response.headers, data

    def stream(self, body: dict, until: str | None = None):
        """POST a chat turn; read frames until one of type ``until``, or to the end."""
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        conn.request(
            "POST",
            "/agent/api/chat/stream",
            body=json.dumps(body),
            headers={"Content-Type": "application/json", "Cookie": self.cookie},
        )
        response = conn.getresponse()
        frames: list[dict] = []
        if response.status != 200:
            body = response.read().decode(errors="replace")
            conn.close()
            raise AssertionError(
                f"chat stream answered {response.status}: {body}\n{self.log_tail()}"
            )

        def read(stop_at: str | None) -> list[dict]:
            while True:
                line = response.readline()
                if not line:
                    conn.close()
                    return frames
                text = line.decode()
                if text.startswith("data: "):
                    frames.append(json.loads(text[6:]))
                    if stop_at is not None and frames[-1]["type"] == stop_at:
                        return frames

        read(until)
        return response.status, frames, read

    def state(self) -> dict:
        status, _headers, body = self.request("GET", "/test/engine-state")
        assert status == 200, f"{status}: {body!r}\n{self.log_tail()}"
        return json.loads(body)

    def log_tail(self, lines: int = 80) -> str:
        return "\n".join(self.log.read_text(errors="replace").splitlines()[-lines:])

    def stop(self) -> None:
        self.process.send_signal(signal.SIGTERM)
        try:
            self.process.wait(timeout=40)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=10)


@pytest.mark.skipif(
    sys.platform == "win32"
    or importlib.util.find_spec("gunicorn") is None
    or importlib.util.find_spec("psutil") is None,
    reason="needs gunicorn and psutil on Linux (the production server)",
)
def test_a_real_gthread_worker_runs_a_turn_a_stop_and_a_send_right_after(tmp_path):
    from agent_engines_harness import set_knobs

    server = GthreadServer(tmp_path)
    try:
        assert server.state()["worker"] == "gthread"
        status, _headers, body = server.request(
            "PUT", "/agent/api/engines/claude_code", {"enabled": True}
        )
        assert status == 200, body
        status, _headers, body = server.request("GET", "/agent/api/models")
        assert status == 200, body
        (model_id,) = [
            row["id"]
            for row in json.loads(body)["data"]
            if row["model_name"] == "claude_code/default"
        ]

        status, frames, _read = server.stream({"message": "hi", "model_id": model_id})
        assert status == 200 and frames[-1] == {"type": "done", "reason": "stop"}
        assert wait_until(lambda: server.state()["threads"] == [], 15)

        set_knobs(server.home, "claude", turn="hang")
        status, first, read_rest = server.stream(
            {"message": "Wait for me", "model_id": model_id}, until="token"
        )
        assert status == 200
        start = first[0]
        running = server.state()
        assert running["running"] == [start["run_id"]] and running["streams"] == 1
        (pid,) = running["pids"]

        rest: list[dict] = []
        reader = threading.Thread(target=lambda: rest.extend(read_rest(None)), daemon=True)
        reader.start()
        status, _headers, _body = server.request(
            "POST", f"/agent/api/chat/{start['run_id']}/cancel"
        )
        assert status == 200
        set_knobs(server.home, "claude", turn="happy")
        status, second, _read = server.stream(
            {
                "message": "Right after Stop",
                "model_id": model_id,
                "conversation_id": start["conversation_id"],
            }
        )
        reader.join(30)

        assert status == 200 and second[-1] == {"type": "done", "reason": "stop"}
        assert rest[-1] == {"type": "done", "reason": "cancelled"}
        status, _headers, body = server.request(
            "GET", f"/agent/api/conversations/{start['conversation_id']}"
        )
        stored = [(m["role"], m["content"]) for m in json.loads(body)["messages"]]
        assert stored == [
            ("user", "Wait for me"),
            ("assistant", "Working"),
            ("user", "Right after Stop"),
            ("assistant", "Hello from fake Claude."),
        ]

        assert wait_until(lambda: _process_gone(pid), 15)
        idle = {"worker": "gthread", "running": [], "pids": [], "streams": 0, "threads": []}
        assert wait_until(lambda: server.state() == idle, 15), server.state()
    finally:
        server.stop()
