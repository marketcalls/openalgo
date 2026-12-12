"""The background run queue under eventlet: a logical cap that starts no thread.

Production's default worker is eventlet, where the clock, every request and
every turn's drive are greenlets. The queue keeps its bookkeeping under one
real lock held for dict arithmetic only, so under eventlet it must hold its
caps when greenlets race it, start no OS thread of its own, and leave the hub
free. Each case runs in a subprocess, because ``eventlet.monkey_patch()``
cannot be undone.

Run with ``uv run --with eventlet==0.41.2 pytest test/test_agent_run_queue_eventlet.py``;
eventlet is installed by the production installer, not by pyproject.
"""

from __future__ import annotations

import subprocess
import sys
import textwrap

import pytest

pytest.importorskip(
    "eventlet",
    reason="eventlet is installed by the production installer, not by pyproject",
)

PREAMBLE = """
import eventlet
eventlet.monkey_patch()

from datetime import datetime, timedelta

import psutil

from services.agent import live_turns, run_queue
from services.agent.unattended import TurnStart

NOW = datetime(2026, 12, 7, 4, 30)
USER = "eventlet-tests"
turns = {}
most = [0]


def start_turn(user, chat, message, options, origin):
    turns[chat] = live_turns.begin(chat, user, keep_unwatched=True, background=True)
    most[0] = max(most[0], len([t for t in turns.values() if not t.finished]))
    return TurnStart(started=True)


def work(n, lane=run_queue.Lane.AI):
    return run_queue.Work(
        key=run_queue.key(run_queue.ROUTINE, n),
        due=NOW - timedelta(minutes=60 - n),
        lane=lane,
        owner=run_queue.Owner(USER),
        start=lambda slot: slot.starter(start_turn)(USER, n, f"run {n}", {}, "routine").started,
        skip=lambda when, reason: None,
        routine_id=n,
    )


def os_threads():
    return psutil.Process().num_threads()
"""


def run(body: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-c", PREAMBLE + textwrap.dedent(body)],
        capture_output=True,
        text=True,
        timeout=180,
    )


def passed(result: subprocess.CompletedProcess) -> bool:
    return result.returncode == 0 and "OK" in result.stdout


def test_twenty_due_runs_start_no_more_than_the_cap_and_no_thread():
    result = run(
        """
        before = os_threads()
        pending = {n: work(n) for n in range(20)}
        now = NOW
        started = []

        def finish_one():
            chat = next(chat for chat, turn in turns.items() if not turn.finished)
            turns[chat].finish()

        while len(started) < 20:
            for _offer in range(run_queue.MAX_AI_TURNS + 1):
                run_queue.offer(
                    lambda: [w for n, w in pending.items() if n not in turns], now
                )
                now += run_queue.START_SPACING
            started = list(turns)
            assert most[0] <= run_queue.MAX_AI_TURNS, most[0]
            eventlet.spawn(finish_one).wait()
        for turn in turns.values():
            if not turn.finished:
                turn.finish()

        assert started == list(range(20)), started
        assert most[0] == run_queue.MAX_AI_TURNS, most[0]
        assert run_queue.status()["running"]["ai"] == 0
        assert os_threads() == before, (before, os_threads())
        print("OK")
        """
    )
    assert passed(result), result.stdout + result.stderr


def test_greenlets_racing_for_slots_take_exactly_the_cap():
    result = run(
        """
        owner = run_queue.Owner(USER)
        won = []

        def claim():
            eventlet.sleep(0)
            slot = run_queue.claim(run_queue.Lane.AI, owner)
            eventlet.sleep(0)
            if slot is not None:
                won.append(slot)

        pool = eventlet.GreenPool(32)
        for _ in range(32):
            pool.spawn(claim)
        pool.waitall()

        assert len(won) == run_queue.MAX_AI_TURNS, len(won)
        for slot in won:
            slot.release()
        assert run_queue.status()["running"]["ai"] == 0
        code = [run_queue.claim(run_queue.Lane.CODE, owner) for _ in range(4)]
        assert sum(slot is not None for slot in code) == run_queue.MAX_CODE_RUNS
        print("OK")
        """
    )
    assert passed(result), result.stdout + result.stderr


def test_a_turn_ending_on_another_greenlet_frees_its_slot_and_rings_the_clock():
    result = run(
        """
        from services.agent import clock_bell

        run_queue.offer(lambda: [work(0)], NOW)
        run_queue.offer(lambda: [work(1)], NOW + run_queue.START_SPACING)
        run_queue.offer(lambda: [work(2)], NOW + 2 * run_queue.START_SPACING)
        assert run_queue.status()["queued"]["ai"] == 1
        clock_bell.wait(0)

        eventlet.spawn(turns[0].finish).wait()

        assert clock_bell._bell.is_set()
        assert run_queue.status()["running"]["ai"] == 1
        run_queue.offer(lambda: [work(2)], NOW + 3 * run_queue.START_SPACING)
        assert sorted(turns) == [0, 1, 2]
        print("OK")
        """
    )
    assert passed(result), result.stdout + result.stderr
