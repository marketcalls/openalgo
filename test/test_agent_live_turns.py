"""A turn drained by the server and followed by pages: who keeps it going, what they see."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Iterator

import pytest

from services.agent import live_turns

USER = "trader"


@pytest.fixture(autouse=True)
def _clean():
    live_turns._reset_for_tests()
    yield
    live_turns._reset_for_tests()


def data(frame: dict) -> str:
    return f"data: {json.dumps(frame)}\n\n"


START = {"type": "start", "run_id": "run-1", "session_id": "s-1", "conversation_id": 7}
TOKEN = {"type": "token", "delta": "Hello"}
REQUEST = {"type": "engine_request", "run_id": "run-1", "request_id": "req-1", "kind": "order"}
RESOLVED = {
    "type": "engine_request_resolved",
    "run_id": "run-1",
    "request_id": "req-1",
    "decision": "allow",
    "source": "user",
}
DONE = {"type": "done", "reason": "stop"}


class Script:
    """A turn's SSE text, said one frame at a time as the test releases it."""

    def __init__(self, *frames: dict) -> None:
        self.frames = list(frames)
        self.go = threading.Semaphore(0)
        self.closed = threading.Event()
        self.ended = threading.Event()

    def chunks(self) -> Iterator[str]:
        try:
            for frame in self.frames:
                while not self.go.acquire(timeout=0.01):
                    yield ": heartbeat\n\n"
                yield data(frame)
        except GeneratorExit:
            self.closed.set()
            raise
        finally:
            self.ended.set()

    def say(self, count: int = 1) -> None:
        for _ in range(count):
            self.go.release()


def read(follower, count: int, seconds: float = 5.0) -> list[dict]:
    """The next ``count`` frames a follower gives, heartbeats skipped."""
    frames: list[dict] = []
    deadline = time.monotonic() + seconds
    while len(frames) < count and time.monotonic() < deadline:
        chunk = next(follower)
        if chunk.startswith("data: "):
            frames.append(json.loads(chunk[6:]))
    return frames


def wait_for(predicate, seconds: float = 5.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


def followed() -> live_turns.LiveTurn:
    turn = live_turns.following(7, USER)
    assert turn is not None
    return turn


def start(script: Script, *, keep_unwatched: bool = True, cancels: list | None = None):
    return live_turns.start(
        7,
        USER,
        script.chunks(),
        keep_unwatched=keep_unwatched,
        cancel=(lambda run_id: cancels.append(run_id)) if cancels is not None else None,
    )


def test_a_page_that_comes_back_sees_the_whole_answer_then_the_live_one():
    script = Script(START, TOKEN, DONE)
    first = start(script)
    script.say(2)
    assert read(first, 2) == [START, TOKEN]
    first.close()

    again = followed().follow()
    assert read(again, 2) == [START, TOKEN]
    script.say()
    assert read(again, 1) == [DONE]
    assert wait_for(lambda: live_turns.running(7, USER) is None)
    assert list(again) == []


def test_a_follower_starts_after_what_it_already_has():
    script = Script(START, TOKEN, DONE)
    first = start(script)
    script.say(3)
    assert wait_for(lambda: live_turns.running(7, USER) is None)

    assert read(followed().follow(after=2), 1) == [DONE]
    first.close()


def test_a_chat_turn_goes_on_with_nobody_following():
    script = Script(START, TOKEN, DONE)
    cancels: list = []
    start(script, cancels=cancels).close()

    script.say(3)

    assert wait_for(script.ended.is_set)
    assert not script.closed.is_set()
    assert cancels == []
    assert followed().finished


def test_another_surfaces_turn_stops_once_its_page_leaves():
    script = Script(START, TOKEN, DONE)
    cancels: list = []
    page = start(script, keep_unwatched=False, cancels=cancels)
    script.say()
    assert read(page, 1) == [START]

    page.close()

    assert cancels == ["run-1"]
    script.say()
    assert wait_for(script.closed.is_set)


def test_another_surfaces_turn_started_for_an_answer_elsewhere_goes_on_unfollowed():
    script = Script(START, TOKEN, DONE)
    cancels: list = []
    page = start(script, keep_unwatched=False, cancels=cancels)
    turn = followed()

    live_turns.go_on_unfollowed(7, USER)
    page.close()
    script.say(3)

    assert wait_for(script.ended.is_set)
    assert not script.closed.is_set()
    assert cancels == []
    assert turn.abandoned is False


def test_the_asking_page_counts_before_the_first_frame():
    script = Script(START, DONE)
    cancels: list = []
    page = start(script, keep_unwatched=False, cancels=cancels)
    script.say()

    assert read(page, 1) == [START]
    assert cancels == []
    page.close()


def test_a_chat_turn_waiting_on_the_trader_stops_when_its_last_page_leaves():
    script = Script(START, REQUEST, RESOLVED, DONE)
    cancels: list = []
    page = start(script, cancels=cancels)
    script.say(2)
    assert read(page, 2) == [START, REQUEST]

    page.close()

    assert cancels == ["run-1"]


def test_a_request_that_opens_with_nobody_watching_stops_the_turn():
    script = Script(START, REQUEST, DONE)
    cancels: list = []
    start(script, cancels=cancels).close()

    script.say(2)

    assert wait_for(lambda: cancels == ["run-1"])


def test_a_request_a_routine_answered_before_it_was_sent_lets_the_turn_go_on_unwatched():
    by_routine = {**RESOLVED, "source": "routine"}
    script = Script(START, {**REQUEST, "answered_by": "routine"}, by_routine, TOKEN, DONE)
    cancels: list = []
    start(script, cancels=cancels).close()

    script.say(5)

    assert wait_for(lambda: followed().finished)
    assert not script.closed.is_set()
    assert cancels == []


def test_an_answered_request_lets_the_turn_go_on_unwatched():
    script = Script(START, REQUEST, RESOLVED, TOKEN, DONE)
    cancels: list = []
    page = start(script, cancels=cancels)
    script.say(3)
    assert read(page, 3) == [START, REQUEST, RESOLVED]

    page.close()
    script.say(2)

    assert wait_for(script.ended.is_set)
    assert cancels == []


def test_a_turn_asked_to_stop_does_not_hold_back_the_next_question():
    script = Script(START, DONE)
    page = start(script)
    script.say()
    assert read(page, 1) == [START]
    assert live_turns.busy(7, USER)

    live_turns.mark_stopping("run-1")

    assert not live_turns.busy(7, USER)
    assert live_turns.running(7, USER) is not None
    assert live_turns.running_ids(USER) == {7}
    script.say()
    page.close()


def test_stop_cancels_a_running_turn():
    script = Script(START, DONE)
    cancels: list = []
    page = start(script, cancels=cancels)
    script.say()
    assert read(page, 1) == [START]

    live_turns.stop(7, USER)

    assert cancels == ["run-1"]
    page.close()


def test_only_the_owner_follows_and_a_finished_turn_is_kept_for_a_moment(monkeypatch):
    script = Script(START, DONE)
    start(script).close()
    script.say(2)
    assert wait_for(lambda: live_turns.running(7, USER) is None)

    assert live_turns.following(7, "someone-else") is None
    assert live_turns.following(7, USER) is not None
    assert live_turns.running_ids(USER) == set()

    monkeypatch.setattr(live_turns, "FINISHED_KEPT_SECONDS", 0.0)
    time.sleep(0.01)
    assert live_turns.following(7, USER) is None


def test_a_tape_past_its_cap_tells_the_page_to_wait_for_the_stored_answer(monkeypatch):
    monkeypatch.setattr(live_turns, "MAX_TAPE_BYTES", 100)
    script = Script(START, {"type": "token", "delta": "x" * 200}, DONE)
    first = start(script)
    script.say(3)
    assert wait_for(lambda: live_turns.running(7, USER) is None)
    first.close()

    frames = read(followed().follow(), 2)

    assert frames == [
        {"type": "error", "message": live_turns.TAPE_FULL_MESSAGE, "kind": "internal"},
        {"type": "done", "reason": "incomplete"},
    ]


def test_a_follower_closed_before_it_was_read_still_leaves():
    script = Script(START, DONE)
    cancels: list = []
    page = start(script, keep_unwatched=False, cancels=cancels)

    page.close()

    assert cancels == [None]
    assert wait_for(script.closed.is_set)


def test_a_stored_answer_is_not_running_though_its_drive_has_not_ended():
    script = Script(START, DONE)
    page = start(script)
    script.say()
    assert read(page, 1) == [START]
    turn = followed()

    turn.mark_answered()

    assert live_turns.running(7, USER) is None
    assert live_turns.following(7, USER) is turn
    assert live_turns.running_ids(USER) == set()
    script.say()
    page.close()


def test_what_follows_a_turn_starts_before_its_followers_are_told_it_ended():
    script = Script(START, DONE)
    seen: list[tuple[bool, bool]] = []

    def then(turn: live_turns.LiveTurn) -> None:
        seen.append((turn.finished, live_turns.busy(7, USER)))

    turn = live_turns.begin(7, USER, keep_unwatched=True)
    page = turn.drive(script.chunks(), then=then)
    script.say(2)

    assert read(page, 2) == [START, DONE]
    assert wait_for(lambda: turn.finished)
    # Nothing stored the answer, and the next turn may still start.
    assert seen == [(False, False)]
    page.close()


def test_a_read_while_the_answer_runs_says_so():
    script = Script(START, DONE)
    page = start(script)
    script.say()
    assert read(page, 1) == [START]

    assert live_turns.read_settled(7, USER, lambda: ["question"]) == (["question"], True)
    script.say()
    page.close()


def test_an_answer_stored_during_the_read_is_read_again():
    script = Script(START, DONE)
    page = start(script)
    script.say()
    assert read(page, 1) == [START]
    turn = followed()
    stored: list[str] = ["question"]

    def read_messages() -> list[str]:
        seen = list(stored)
        if not turn.answered:
            turn.mark_answered()
            stored.append("answer")
        return seen

    assert live_turns.read_settled(7, USER, read_messages) == (["question", "answer"], False)
    script.say()
    page.close()


def test_a_read_with_nothing_running_reads_once():
    reads: list[int] = []

    def read_messages() -> list[str]:
        reads.append(1)
        return ["question", "answer"]

    assert live_turns.read_settled(7, USER, read_messages) == (["question", "answer"], False)
    assert reads == [1]
