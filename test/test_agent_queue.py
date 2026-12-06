"""Questions typed while a chat answers: how they are kept, taken and put back.

Every agent table lives in a scratch SQLite file. The routes and the sending of
a waiting question through a real engine turn are in
``test/test_agent_engines_chat.py``.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from agent_engines_harness import scratch_agent_db

import blueprints.agent as agent_routes
from database import agent_db
from services.agent import live_turns

USER = "queue-tests"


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
    monkeypatch.setattr(
        agent_routes, "_drain_queue", lambda chat, user: sent.append((chat, user)) or True
    )
    turn = live_turns.LiveTurn(7, USER, keep_unwatched=True)

    turn.append('data: {"type": "confirm", "run_id": "run-1", "requirements": []}\n\n')
    agent_routes._send_next_queued(turn)
    assert sent == []

    agent_routes._send_next_queued(live_turns.LiveTurn(7, USER, keep_unwatched=True))
    assert sent == [(7, USER)]
