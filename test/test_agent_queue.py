"""Questions typed while a chat answers: how they are kept, taken, put back and sent.

Every agent table lives in a scratch SQLite file. No test calls a model: an API
chat's agent and stream are stubbed. The same through a fake engine is in
``test/test_agent_engines_chat.py``.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from agent_engines_harness import agent_app, scratch_agent_db, signed_in

import blueprints.agent as agent_routes
from database import agent_db
from limiter import limiter
from services.agent import live_turns
from utils import stream_registry

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")

USER = "queue-tests"
API = "/agent/api"
DONE = 'data: {"type": "done", "reason": "stop"}\n\n'


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    yield
    cleanup()


def conversation() -> int:
    row, failure = agent_db.create_conversation(USER, surface="chat", title="Waiting")
    assert row is not None, failure
    return int(row["id"])


def waiting(conversation_id: int) -> list[str]:
    return [item["content"] for item in agent_db.list_queued(conversation_id)]


def test_questions_wait_oldest_first_and_are_taken_one_at_a_time(store):
    chat = conversation()
    agent_db.queue_message(chat, USER, "First", {"web_search": False})
    agent_db.queue_message(chat, USER, "Second")

    taken = agent_db.take_queued(chat)

    assert taken is not None
    assert taken["content"] == "First" and taken["options"] == {"web_search": False}
    assert waiting(chat) == ["Second"]


def test_a_question_that_could_not_start_goes_back_in_its_place(store):
    chat = conversation()
    agent_db.queue_message(chat, USER, "First")
    agent_db.queue_message(chat, USER, "Second")
    taken = agent_db.take_queued(chat)
    assert taken is not None

    agent_db.restore_queued(taken)

    assert waiting(chat) == ["First", "Second"]


def test_a_chat_holds_at_most_ten_waiting_questions(store):
    chat = conversation()
    for index in range(agent_db.MAX_QUEUED_PER_CONVERSATION):
        item, failure = agent_db.queue_message(chat, USER, f"Question {index}")
        assert item is not None, failure

    item, failure = agent_db.queue_message(chat, USER, "One too many")

    assert item is None and failure == agent_db.QUEUE_FULL


def test_a_question_is_removed_only_from_its_own_chat(store):
    chat, other = conversation(), conversation()
    item, _failure = agent_db.queue_message(chat, USER, "Mine")
    assert item is not None

    assert agent_db.delete_queued(other, item["id"]) is False
    assert agent_db.delete_queued(chat, item["id"]) is True
    assert agent_db.delete_queued(chat, item["id"]) is False
    assert agent_db.take_queued(chat) is None


def test_deleting_a_chat_deletes_its_waiting_questions(store):
    chat = conversation()
    agent_db.queue_message(chat, USER, "Left behind")

    removed, failure = agent_db.delete_conversation(chat, USER)

    assert removed, failure
    assert agent_db.list_queued(chat) == []


def test_a_run_paused_for_approval_sends_nothing(monkeypatch):
    sent: list[tuple[int, str]] = []

    def drain(chat: int, user: str) -> bool:
        sent.append((chat, user))
        return True

    monkeypatch.setattr(agent_routes, "_drain_queue", drain)
    turn = live_turns.LiveTurn(7, USER, keep_unwatched=True)

    turn.append('data: {"type": "confirm", "run_id": "run-1", "requirements": []}\n\n')
    agent_routes._send_next_queued(turn)
    assert sent == []

    agent_routes._send_next_queued(live_turns.LiveTurn(7, USER, keep_unwatched=True))
    assert sent == [(7, USER)]


def wait_until(check: Callable[[], bool], seconds: float = 10) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.02)
    return check()


def questions(conversation_id: int) -> list[str]:
    return [
        row["content"] for row in agent_db.list_messages(conversation_id) if row["role"] == "user"
    ]


@pytest.fixture
def api_chat(monkeypatch: pytest.MonkeyPatch, store: None) -> Iterator[Any]:
    """A signed-in client on a default API model whose first answer waits for ``release``."""
    monkeypatch.setattr(limiter, "enabled", False)
    monkeypatch.setattr(agent_routes, "_openalgo_api_key", lambda _username: "oa-test-key")
    monkeypatch.setattr(agent_routes.builder, "build_agent", lambda *_a, **_k: object())
    stream_registry._reset_for_tests()
    live_turns._reset_for_tests()
    release = threading.Event()
    answers: list[int] = []

    def stream_run(*_args: Any, **_kwargs: Any) -> Iterator[str]:
        answers.append(len(answers))
        if len(answers) == 1:
            release.wait(10)
        yield DONE

    monkeypatch.setattr(agent_routes.agent_stream, "stream_run", stream_run)
    created, failure = agent_db.create_model(
        {"provider_kind": "openai", "model_name": "gpt-test", "display_name": "gpt-test"}
    )
    assert created is not None, failure
    assert agent_db.record_model_test(created["id"], True) == (True, None)
    assert agent_db.set_default_model(created["id"]) == (True, None)
    yield signed_in(agent_app(), USER), release
    release.set()
    live_turns._reset_for_tests()
    stream_registry._reset_for_tests()


def test_an_api_chat_sends_its_waiting_question_when_the_answer_ends(api_chat):
    client, release = api_chat
    chat = conversation()
    response = client.post(
        f"{API}/chat/stream", json={"message": "NIFTY?", "conversation_id": chat}, buffered=False
    )
    assert response.status_code == 200

    queued = client.post(
        f"{API}/conversations/{chat}/queue", json={"message": "And BANKNIFTY?", "web_search": False}
    )
    assert queued.status_code == 201 and queued.get_json()["started"] is False

    release.set()
    response.get_data()
    response.close()

    assert wait_until(lambda: questions(chat) == ["NIFTY?", "And BANKNIFTY?"])
    assert wait_until(lambda: not live_turns.busy(chat, USER))
    assert agent_db.list_queued(chat) == []
    assert wait_until(
        lambda: (
            stream_registry.snapshot().get(agent_routes.AGENT_STREAM_KIND, {"open": 0})["open"] == 0
        )
    )
