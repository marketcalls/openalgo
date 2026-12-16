"""A chat deleted while its answer runs: the stopped answer reaches no chat.

No later chat is given a deleted chat's id, and nothing is written into a chat
once it is deleted. Every agent table lives in a scratch SQLite file and no test
calls a provider: the model's answer stops after its first words until the test
lets it go on.
"""

from __future__ import annotations

import json
import threading
import types
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
from agent_engines_harness import agent_app, signed_in, wait_until
from test_agent_compaction import (
    API,
    USER,
    ask,
    model,  # noqa: F401
    routes,  # noqa: F401
    store,  # noqa: F401
)

import blueprints.agent as agent_routes
from database import agent_db
from utils import stream_registry

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")

QUESTION = "Buy one lot of NIFTY?"


def frame(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload)}\n\n"


class HeldAnswer:
    """A model's answer that stops after its first words until ``go_on`` is set."""

    def __init__(self) -> None:
        self.said = threading.Event()
        self.go_on = threading.Event()

    def stream_run(
        self, _agent: Any, _message: Any, *, conversation_id: int | str, **_kwargs: Any
    ) -> Iterator[str]:
        yield frame(
            {
                "type": "start",
                "run_id": "run-held",
                "session_id": "agno-held",
                "conversation_id": conversation_id,
            }
        )
        yield frame({"type": "token", "delta": "Checking the margin"})
        self.said.set()
        self.go_on.wait(10)
        yield frame({"type": "token", "delta": " for one lot."})
        yield frame({"type": "done", "reason": "stop"})


@pytest.fixture
def held(routes, monkeypatch):  # noqa: F811
    answer = HeldAnswer()
    monkeypatch.setattr(agent_routes.agent_stream, "stream_run", answer.stream_run)
    yield types.SimpleNamespace(routes=routes, answer=answer)
    answer.go_on.set()


def opened(surface: str = "chat") -> int:
    row, error = agent_db.create_conversation(USER, surface=surface)
    assert row is not None, error
    return int(row["id"])


def open_streams() -> int:
    return stream_registry.snapshot().get(agent_routes.AGENT_STREAM_KIND, {"open": 0})["open"]


def stored() -> list[tuple[int, str, str]]:
    rows = agent_db.db_session.query(agent_db.AgMessage).order_by(agent_db.AgMessage.id).all()
    return [(int(row.conversation_id), str(row.role), str(row.content)) for row in rows]


@pytest.mark.parametrize("surface", ["chat", "chart"])
def test_the_stopped_answer_of_a_deleted_chat_is_stored_in_no_chat(held, surface):
    deleted = opened(surface)
    asking = threading.Thread(target=ask, args=(held.routes, deleted, QUESTION))
    asking.start()
    assert held.answer.said.wait(10)

    gone = signed_in(agent_app(), USER).delete(f"{API}/conversations/{deleted}")
    later = opened(surface)
    held.answer.go_on.set()
    asking.join(10)

    assert gone.status_code == 200
    assert wait_until(lambda: open_streams() == 0, 10)
    assert stored() == []
    assert agent_db.list_messages(later) == []


@pytest.mark.usefixtures("store")
class TestIds:
    def test_a_new_chat_is_never_given_the_id_of_a_deleted_one(self):
        opened()
        newest = opened()
        assert agent_db.delete_conversation(newest, USER) == (True, None)

        assert opened() == newest + 1

    def test_a_store_from_before_the_floor_reuses_no_id_once_started(self):
        chats = [opened() for _ in range(3)]
        agent_db.db_session.query(agent_db.AgConversationIdFloor).delete()
        agent_db.db_session.commit()

        agent_db.settle_conversation_id_floor()
        assert agent_db.delete_conversation(chats[-1], USER) == (True, None)

        assert [row["id"] for row in agent_db.list_conversations(USER)] == chats[1::-1]
        assert opened() == chats[-1] + 1

    def test_chats_opened_at_once_each_get_their_own_id(self):
        made: list[int] = []
        failed: list[str] = []

        def open_and_delete_some() -> None:
            try:
                for turn in range(20):
                    row, error = agent_db.create_conversation(USER)
                    if row is None:
                        failed.append(str(error))
                        continue
                    made.append(int(row["id"]))
                    if turn % 2:
                        agent_db.delete_conversation(int(row["id"]), USER)
            finally:
                agent_db.db_session.remove()

        workers = [threading.Thread(target=open_and_delete_some) for _ in range(6)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(60)

        assert failed == []
        assert sorted(made) == list(range(1, 121))


@pytest.mark.usefixtures("store")
def test_nothing_is_written_into_a_deleted_chat():
    chat = opened()
    assert agent_db.delete_conversation(chat, USER) == (True, None)
    now = agent_db.utcnow()

    message = agent_db.add_message(chat, "assistant", "Checking the margin")
    item = agent_db.open_inbox_item(
        USER,
        None,
        chat,
        agent_db.NewInboxItem(kind="question", origin="chat", subject="S", text="Which lot?"),
    )
    check_back = agent_db.add_check_back(
        USER, None, chat, "NIFTY at 24000", now + timedelta(hours=1)
    )
    watch = agent_db.add_watch(
        USER,
        None,
        chat,
        agent_db.NewWatch("NIFTY", "NSE_INDEX", "above", 25000.0, "x", now, None, {}),
    )

    gone = agent_db.CONVERSATION_GONE
    assert (message, item, check_back, watch) == ((None, gone), None, (None, gone), (None, gone))
    for table in (agent_db.AgMessage, agent_db.AgInbox, agent_db.AgCheckBack, agent_db.AgWatch):
        assert agent_db.db_session.query(table).count() == 0, table
