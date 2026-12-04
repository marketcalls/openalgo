"""The engine snapshot under the gthread worker, where every request is a real thread.

Many requests reading a stale snapshot together start exactly one refresh;
"Check again" pressed during a refresh queues exactly one more; and a reader
never sees engines from two different refreshes mixed in one snapshot. The
probes are stubbed: what is under test is the bookkeeping around them.
"""

from __future__ import annotations

import threading
import time

import pytest
from agent_engines_harness import wait_until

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
