"""The background run queue with real threads racing it, as under gthread and the dev server.

The clock's tick, Run now, a check that wakes its bot and a turn ending on
its drive thread all reach the queue's bookkeeping at once there. Every
claim is checked and taken under one lock, so threads released together at
a barrier take exactly the free slots, never one more, and a release racing
new claims neither loses nor doubles a slot. Background engine claims are
held to one per engine and two in all the same way, while the trader's keep
their own. Nothing is spawned: starts are stand-ins.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from typing import Any

import pytest

from services.agent import live_turns, run_queue
from services.agent.engines import run as engine_run
from services.agent.engines.turn import TurnRequest
from services.agent.run_queue import Lane, Owner
from services.agent.unattended import TurnStart

RACERS = 16
NOW = datetime(2026, 12, 7, 4, 30)
OWNER = Owner("gthread-tests")
JOIN_S = 30


def run_together(target: Callable[[int], Any], count: int = RACERS) -> list[Any]:
    barrier = threading.Barrier(count)
    results: list[Any] = []
    lock = threading.Lock()

    def worker(n: int) -> None:
        barrier.wait()
        value = target(n)
        with lock:
            results.append(value)

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(JOIN_S)
    assert not any(thread.is_alive() for thread in threads), "a racer never finished"
    return results


@pytest.fixture(autouse=True)
def fresh() -> Iterator[None]:
    live_turns._reset_for_tests()
    run_queue._reset_for_tests()
    yield
    live_turns._reset_for_tests()
    run_queue._reset_for_tests()


@pytest.mark.parametrize(
    ("lane", "cap"), [(Lane.AI, run_queue.MAX_AI_TURNS), (Lane.CODE, run_queue.MAX_CODE_RUNS)]
)
def test_threads_claiming_at_once_take_exactly_the_free_slots(lane: Lane, cap: int) -> None:
    won = [slot for slot in run_together(lambda _n: run_queue.claim(lane, OWNER)) if slot]

    assert len(won) == cap
    assert run_queue.status()["running"][str(lane)] == cap
    for slot in won:
        slot.release()
    assert run_queue.status()["running"][str(lane)] == 0


def test_one_background_turn_per_engine_when_claims_race() -> None:
    run_queue.resolve_engines_with(lambda _owner: "claude_code")

    won = [slot for slot in run_together(lambda _n: run_queue.claim(Lane.AI, OWNER)) if slot]

    assert len(won) == run_queue.MAX_ENGINE_TURNS_PER_KIND
    assert run_queue.status()["running"]["engines"] == {
        "claude_code": run_queue.MAX_ENGINE_TURNS_PER_KIND
    }
    for slot in won:
        slot.release()


def test_releases_racing_claims_never_lose_or_double_a_slot() -> None:
    held = [run_queue.claim(Lane.AI, OWNER) for _ in range(run_queue.MAX_AI_TURNS)]
    assert all(held)

    def release_or_claim(n: int) -> Any:
        if n < len(held):
            slot = held[n]
            assert slot is not None
            slot.release()
            slot.release()
            return None
        return run_queue.claim(Lane.AI, OWNER)

    won = [slot for slot in run_together(release_or_claim) if slot]

    assert len(won) <= run_queue.MAX_AI_TURNS
    assert run_queue.status()["running"]["ai"] == len(won)
    for slot in won:
        slot.release()
    fresh = [run_queue.claim(Lane.AI, OWNER) for _ in range(run_queue.MAX_AI_TURNS)]
    assert all(fresh)


class _Starts:
    """Stand-in starts: each due run may be claimed once, as its row's compare-and-set does."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.claimed: list[int] = []
        self.most = 0
        self.turns: dict[int, live_turns.LiveTurn] = {}

    def turn(self, user: str, chat: int, *_args: Any) -> TurnStart:
        self.turns[chat] = live_turns.begin(chat, user, keep_unwatched=True, background=True)
        return TurnStart(started=True)

    def work(self, n: int) -> run_queue.Work:
        def start(slot: run_queue.Slot) -> bool:
            with self.lock:
                if n in self.claimed:
                    return False
                self.claimed.append(n)
            outcome = slot.starter(self.turn)(OWNER.user_id, n, f"run {n}", {}, "routine")
            with self.lock:
                self.most = max(self.most, run_queue.status()["running"]["ai"])
            return outcome.started

        return run_queue.Work(
            key=run_queue.key(run_queue.ROUTINE, n),
            due=NOW - timedelta(minutes=60 - n),
            lane=Lane.AI,
            owner=OWNER,
            start=start,
            skip=lambda _when, _reason: None,
            routine_id=n,
        )


def test_ticks_racing_run_now_never_pass_the_cap_or_start_a_run_twice() -> None:
    starts = _Starts()
    due = [starts.work(n) for n in range(8)]

    def tick_or_run_now(n: int) -> Any:
        if n % 2:
            return run_queue.offer(lambda: due, NOW + run_queue.START_SPACING * n)
        slot = run_queue.claim(Lane.AI, OWNER)
        if slot is None:
            return None
        try:
            return due[n % len(due)].start(slot)
        finally:
            slot.done_starting()

    run_together(tick_or_run_now)

    assert starts.most <= run_queue.MAX_AI_TURNS
    assert len(starts.claimed) == len(set(starts.claimed))
    assert run_queue.status()["running"]["ai"] == len(starts.turns) <= run_queue.MAX_AI_TURNS
    for turn in starts.turns.values():
        turn.finish()
    assert run_queue.status()["running"]["ai"] == 0


def test_turns_ending_together_free_every_slot() -> None:
    starts = _Starts()
    for n in range(run_queue.MAX_AI_TURNS):
        due = [starts.work(n)]
        assert run_queue.offer(due.copy, NOW + run_queue.START_SPACING * n) == 1
    ending = list(starts.turns.values())

    run_together(lambda n: ending[n].finish(), count=len(ending))

    assert run_queue.status()["running"]["ai"] == 0


@pytest.fixture
def claims(monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    """Engine turn claims with the program lookup stubbed; nothing is spawned."""
    engine_run.reset_state()
    monkeypatch.setattr(engine_run, "_program", lambda _spec, _state: ("engine",))
    yield engine_run
    engine_run.reset_state()


def _claim(kind: str, conversation_id: str, *, background: bool) -> Any:
    request = TurnRequest(
        engine_kind=kind,
        conversation_id=conversation_id,
        message="hi",
        system_prompt="S",
        background=background,
    )
    try:
        return engine_run.claim_turn(request)
    except engine_run.TurnRefused as refused:
        return refused


def test_background_and_trader_engine_claims_racing_take_their_own_slots(claims: Any) -> None:
    def claim(n: int) -> Any:
        background = n % 2 == 0
        kind = "claude_code" if n % 4 < 2 else "codex"
        return background, _claim(kind, f"conversation-{n}", background=background)

    results = run_together(claim)

    won = [(background, run) for background, run in results if isinstance(run, claims.EngineRun)]
    lost = [run for _background, run in results if isinstance(run, claims.EngineSlotsFull)]
    background_kinds = sorted(run.spec.kind for background, run in won if background)
    assert background_kinds == ["claude_code", "codex"], won
    assert sum(not background for background, _run in won) == claims.MAX_ENGINE_PROCESSES
    assert len(lost) == RACERS - len(won)
    for _background, run in won:
        run.abandon()
    assert claims.running() == []
