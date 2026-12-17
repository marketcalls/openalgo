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
from datetime import datetime, timedelta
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
from services.agent import mcp_app_store, media_store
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


TABLES_NAMING_A_CHAT = sorted(
    table.name for table in agent_db.Base.metadata.sorted_tables if "conversation_id" in table.c
)
SAMPLE_VALUES: dict[type, Any] = {
    str: "x",
    int: 1,
    float: 1.0,
    bool: False,
    datetime: datetime(2026, 12, 1, 9, 15),
    dict: {},
    list: [],
}


def left_behind(table_name: str, conversation_id: int) -> None:
    """A row a deleted chat still names in ``table_name``, as a 2.0.4.2 store can hold."""
    table = agent_db.Base.metadata.tables[table_name]
    values: dict[str, Any] = {"conversation_id": conversation_id}
    for column in table.c:
        if column.name in values or column.primary_key or column.nullable:
            continue
        if column.default is None and column.server_default is None:
            values[column.name] = SAMPLE_VALUES[column.type.python_type]
    with agent_db.engine.begin() as connection:
        connection.execute(table.insert().values(values))


def from_before_the_floor() -> None:
    agent_db.db_session.query(agent_db.AgConversationIdFloor).delete()
    agent_db.db_session.commit()


@pytest.fixture
def chat_folders(monkeypatch, tmp_path):
    folders = types.SimpleNamespace(media=tmp_path / "agent_media", apps=tmp_path / "agent_apps")
    monkeypatch.setattr(media_store, "MEDIA_ROOT", folders.media)
    monkeypatch.setattr(mcp_app_store, "APPS_ROOT", folders.apps)
    return folders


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


def test_an_api_turn_whose_chat_is_deleted_before_its_question_is_stored_stops(held, monkeypatch):
    chat = opened()

    def built_as_the_chat_is_deleted(_context: Any, **_kwargs: Any) -> object:
        assert agent_db.delete_conversation(chat, USER) == (True, None)
        return object()

    monkeypatch.setattr(agent_routes.builder, "build_agent", built_as_the_chat_is_deleted)

    response = held.routes.client.post(
        f"{API}/chat/stream", json={"conversation_id": chat, "message": QUESTION}
    )

    assert response.status_code == 404, response.get_data(as_text=True)
    assert response.get_json()["message"] == agent_db.CONVERSATION_GONE
    assert not held.answer.said.is_set()
    assert stored() == []
    assert open_streams() == 0


@pytest.mark.usefixtures("store", "chat_folders")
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

    @pytest.mark.parametrize("table", TABLES_NAMING_A_CHAT)
    def test_a_store_from_before_the_floor_numbers_past_a_deleted_chat_a_table_names(self, table):
        chats = [opened() for _ in range(3)]
        assert agent_db.delete_conversation(chats[-1], USER) == (True, None)
        left_behind(table, chats[-1])
        from_before_the_floor()

        agent_db.settle_conversation_id_floor()

        assert opened() == chats[-1] + 1

    @pytest.mark.parametrize("root", ["media", "apps"])
    def test_a_store_from_before_the_floor_numbers_past_a_chat_folder_left_behind(
        self, chat_folders, root
    ):
        chats = [opened() for _ in range(2)]
        folder = getattr(chat_folders, root)
        (folder / str(chats[-1] + 3)).mkdir(parents=True)
        (folder / "notes").mkdir()
        from_before_the_floor()

        agent_db.settle_conversation_id_floor()

        assert opened() == chats[-1] + 4

    def test_a_folder_number_past_what_the_page_can_count_is_not_a_chat(self, chat_folders):
        chats = [opened() for _ in range(2)]
        (chat_folders.media / ("9" * 16)).mkdir(parents=True)
        from_before_the_floor()

        agent_db.settle_conversation_id_floor()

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
    queued = agent_db.queue_message(chat, USER, "Then sell it")
    agent_db.restore_queued(
        {"conversation_id": chat, "user_id": USER, "content": "And hedge it", "queued_at": now}
    )

    gone = agent_db.CONVERSATION_GONE
    assert (message, item, check_back, watch, queued) == (
        (None, gone),
        None,
        (None, gone),
        (None, gone),
        (None, gone),
    )
    for table in (
        agent_db.AgMessage,
        agent_db.AgInbox,
        agent_db.AgCheckBack,
        agent_db.AgWatch,
        agent_db.AgQueuedMessage,
    ):
        assert agent_db.db_session.query(table).count() == 0, table


def refused_writes(chat: int) -> dict[str, Any]:
    now = agent_db.utcnow()
    return {
        "message": lambda: agent_db.add_message(chat, "assistant", "Checking the margin"),
        "inbox": lambda: agent_db.open_inbox_item(
            USER,
            None,
            chat,
            agent_db.NewInboxItem(kind="question", origin="chat", subject="S", text="Which lot?"),
        ),
        "check_back": lambda: agent_db.add_check_back(
            USER, None, chat, "NIFTY at 24000", now + timedelta(hours=1)
        ),
        "watch": lambda: agent_db.add_watch(
            USER,
            None,
            chat,
            agent_db.NewWatch("NIFTY", "NSE_INDEX", "above", 25000.0, "x", now, None, {}),
        ),
        "queue": lambda: agent_db.queue_message(chat, USER, "Then sell it"),
    }


@pytest.mark.usefixtures("store")
@pytest.mark.parametrize("write", ["message", "inbox", "check_back", "watch", "queue"])
def test_a_write_refused_for_a_deleted_chat_keeps_the_callers_other_rows(write):
    kept = opened()
    chat = opened()
    assert agent_db.delete_conversation(chat, USER) == (True, None)
    agent_db.db_session.add(agent_db.AgMessage(conversation_id=kept, role="user", content="Kept"))

    refused_writes(chat)[write]()
    agent_db.db_session.commit()

    assert [row["content"] for row in agent_db.list_messages(kept)] == ["Kept"]


@pytest.mark.usefixtures("store")
@pytest.mark.parametrize("write", ["message", "inbox", "check_back", "watch", "queue"])
def test_a_write_whose_chat_is_deleted_right_after_its_commit_still_reports_it(
    write, monkeypatch, caplog
):
    chat = opened()
    commit = agent_db.db_session.commit
    deleted: list[bool] = []

    def commit_then_delete() -> None:
        commit()
        if not deleted:
            deleted.append(True)
            deleting = threading.Thread(target=delete_elsewhere, args=(chat,))
            deleting.start()
            deleting.join(10)

    monkeypatch.setattr(agent_db.db_session, "commit", commit_then_delete)

    result = refused_writes(chat)[write]()

    assert deleted == [True]
    assert result is not None
    assert not isinstance(result, tuple) or result[1] is None, result
    assert [record for record in caplog.records if record.levelname == "ERROR"] == []


def delete_elsewhere(chat: int) -> None:
    try:
        assert agent_db.delete_conversation(chat, USER) == (True, None)
    finally:
        agent_db.db_session.remove()
