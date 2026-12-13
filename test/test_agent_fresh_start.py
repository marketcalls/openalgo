"""Start fresh: a new session for the model in the same chat, with nothing deleted.

Every agent table lives in a scratch SQLite file and no test calls a model. The
chats, the summary stub and the chat route come from ``test_agent_compaction``.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from test_agent_compaction import (
    API,
    SUMMARY,
    USER,
    ask,
    chat_with,
    exchange,
    model,  # noqa: F401
    prompt_of,
    routes,  # noqa: F401
    store,  # noqa: F401
    summaries_in,
)

import blueprints.agent as agent_routes
from database import agent_db, agent_engines_db
from services.agent import backup_model, compaction

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")


def fresh(conversation_id: int) -> dict:
    row, reason = compaction.start_fresh(conversation_id)
    assert row is not None, reason
    return row


@pytest.mark.usefixtures("store")
class TestWhatTheModelReads:
    def test_nothing_from_above_a_fresh_start_is_replayed(self):
        conversation_id, _rows = chat_with(3)

        fresh(conversation_id)
        assert compaction.history_for(conversation_id).runs == 0

        exchange(conversation_id, 3)
        history = compaction.history_for(conversation_id)
        assert history.runs == 1 and history.summary is None and history.sections() == ()

    def test_a_summary_written_before_it_is_not_carried(self, model):  # noqa: F811
        conversation_id, _rows = chat_with(compaction.HISTORY_RUNS)
        assert compaction.fold(conversation_id, None, keep=4, by=compaction.BY_AUTO) is not None

        fresh(conversation_id)

        history = compaction.history_for(conversation_id)
        assert history.summary is None and history.sections() == ()

    def test_a_later_summary_reads_only_what_followed_it(self, model):  # noqa: F811
        conversation_id, _rows = chat_with(2)
        fresh(conversation_id)
        for index in range(2, 2 + compaction.HISTORY_RUNS):
            exchange(conversation_id, index)

        assert compaction.due(conversation_id) == compaction.KEEP_ON_WINDOW
        assert compaction.fold(conversation_id, None, keep=4, by=compaction.BY_AUTO)

        prompt = prompt_of(model)
        assert "question 0" not in prompt and "question 1" not in prompt
        assert "question 2" in prompt and "Previous summary" not in prompt

    def test_the_runs_toward_a_summary_count_from_it(self):
        conversation_id, _rows = chat_with(compaction.HISTORY_RUNS - 1)
        fresh(conversation_id)
        exchange(conversation_id, compaction.HISTORY_RUNS)

        assert compaction.due(conversation_id) is None

    def test_a_backup_model_reads_the_chat_from_it(self):
        conversation_id, _rows = chat_with(2)
        fresh(conversation_id)
        exchange(conversation_id, 2)

        section = backup_model.history_section(conversation_id, before=None)

        assert section is not None
        assert "question 2" in section.body and "question 0" not in section.body

    def test_what_a_backup_answered_before_it_is_not_carried_to_the_engine(self):
        conversation_id = chat_with(1)[0]
        agent_db.add_message(conversation_id, "user", "while the engine was down")
        agent_db.add_message(
            conversation_id,
            "assistant",
            "answered by the backup",
            notices=[{"type": backup_model.BackupModel.FRAME_TYPE, "model": "GPT"}],
        )
        assert backup_model.carryover(conversation_id, "Codex")

        fresh(conversation_id)

        assert backup_model.carryover(conversation_id, "Codex") == ""

    def test_nothing_is_deleted_and_the_divider_says_what_it_is(self):
        conversation_id, rows = chat_with(2)

        row = fresh(conversation_id)

        kept = agent_db.list_messages(conversation_id)
        assert [message["id"] for message in kept[:-1]] == [i for pair in rows for i in pair]
        assert row["role"] == "compaction" and row["content"] == ""
        assert row["notices"] == [{"type": "compaction", "by": "fresh"}]


@pytest.mark.usefixtures("store")
class TestWhenItCannot:
    def test_an_empty_chat_has_nothing_to_start_fresh_from(self):
        conversation_id, _rows = chat_with(0)

        assert compaction.start_fresh(conversation_id) == (None, compaction.REFUSED_EMPTY)

    def test_twice_in_a_row_is_once(self):
        conversation_id, _rows = chat_with(1)
        fresh(conversation_id)

        assert compaction.start_fresh(conversation_id) == (
            None,
            compaction.REFUSED_FRESH_ALREADY,
        )

    def test_an_order_waiting_for_approval_comes_first(self):
        conversation_id, _rows = chat_with(1)
        exchange(conversation_id, 1, confirm=True)

        assert compaction.start_fresh(conversation_id) == (
            None,
            compaction.REFUSED_AWAITING_APPROVAL,
        )

    def test_not_while_a_summary_is_written(self):
        conversation_id, _rows = chat_with(2)
        assert compaction._folds.claim(conversation_id) is not None
        try:
            assert compaction.start_fresh(conversation_id) == (None, compaction.REFUSED_BUSY)
        finally:
            compaction._folds.release(conversation_id)


@pytest.mark.usefixtures("store")
class TestEngines:
    def test_the_engine_starts_a_new_session_and_keeps_its_pin(self):
        conversation_id = chat_with(0)[0]
        pinned = agent_engines_db.pin_conversation(conversation_id, "codex")
        assert pinned is not None
        assert agent_engines_db.store_session_id(conversation_id, pinned.generation, "thread-1")
        exchange(conversation_id, 0)

        fresh(conversation_id)

        after = agent_engines_db.conversation_engine(conversation_id)
        assert after is not None
        assert after.engine_kind == "codex" and after.session_id is None
        assert after.generation == pinned.generation + 1

    def test_a_turn_that_ran_across_it_does_not_bring_its_session_back(self):
        conversation_id = chat_with(0)[0]
        pinned = agent_engines_db.pin_conversation(conversation_id, "claude_code")
        assert pinned is not None
        exchange(conversation_id, 0)

        fresh(conversation_id)

        assert not agent_engines_db.store_session_id(conversation_id, pinned.generation, "old")
        after = agent_engines_db.conversation_engine(conversation_id)
        assert after is not None and after.session_id is None


@contextmanager
def busy(_conversation_id: int, _user: str, timeout: float | None = None) -> Iterator[bool]:
    yield False


class TestRoute:
    def post(self, routes, conversation_id: int):  # noqa: F811
        response = routes.client.post(f"{API}/conversations/{conversation_id}/fresh-start")
        return response.status_code, response.get_json()

    def test_it_answers_the_divider_and_the_next_turn_reads_nothing_above_it(
        self,
        routes,  # noqa: F811
    ):
        conversation_id, _rows = chat_with(compaction.HISTORY_RUNS)
        assert compaction.fold(conversation_id, None, keep=4, by=compaction.BY_AUTO)

        status, body = self.post(routes, conversation_id)
        frames = ask(routes, conversation_id)

        assert status == 200, body
        assert body["data"]["role"] == "compaction"
        assert body["data"]["notices"] == [{"type": "compaction", "by": "fresh"}]
        assert [frame["type"] for frame in frames] == ["done"]
        (built,) = routes.built
        assert built["num_history_runs"] == 0 and summaries_in(built) == []
        assert SUMMARY not in str(built["extra_sections"])

    def test_the_trading_panels_chat_starts_fresh_the_same_way(self, routes):  # noqa: F811
        row, error = agent_db.create_conversation(USER, surface="chart")
        assert row is not None, error
        conversation_id = int(row["id"])
        for index in range(3):
            exchange(conversation_id, index)

        status, body = self.post(routes, conversation_id)
        response = routes.client.post(
            f"{API}/chat/stream",
            json={"conversation_id": conversation_id, "message": "and now?", "surface": "chart"},
        )

        assert status == 200, body
        assert response.status_code == 200, response.get_data(as_text=True)
        (built,) = routes.built
        assert built["num_history_runs"] == 0

    def test_not_while_the_bot_answers(self, routes, monkeypatch):  # noqa: F811
        conversation_id, _rows = chat_with(2)
        monkeypatch.setattr(agent_routes.live_turns, "while_idle", busy)

        status, body = self.post(routes, conversation_id)

        assert status == 409 and body["kind"] == "busy"
        assert body["message"] == "Stop the answer first, then start fresh."
        assert not compaction.is_fresh_start(agent_db.latest_compaction(conversation_id))

    @pytest.mark.parametrize(
        ("exchanges", "confirm", "message"),
        [
            (0, False, "There is nothing to start fresh from: this chat is still empty."),
            (1, True, "Answer the order waiting for your approval first, then start fresh."),
        ],
    )
    def test_it_says_why_it_cannot(self, routes, exchanges, confirm, message):  # noqa: F811
        conversation_id, _rows = chat_with(exchanges)
        if confirm:
            exchange(conversation_id, exchanges, confirm=True)

        status, body = self.post(routes, conversation_id)

        assert status == 409 and body["message"] == message

    def test_another_users_chat_is_not_found(self, routes):  # noqa: F811
        row, _error = agent_db.create_conversation("somebody-else")
        assert row is not None
        exchange(int(row["id"]), 0)

        status, _body = self.post(routes, int(row["id"]))

        assert status == 404
        assert agent_db.latest_compaction(int(row["id"])) is None
