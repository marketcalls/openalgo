"""Start fresh: a new session for the model in the same chat, with nothing deleted.

Every agent table lives in a scratch SQLite file and no test calls a provider.
The chats, the summary stub and the chat route come from
``test_agent_compaction``. What the model receives is read from a scripted model
answering real agno runs through the chat route.
"""

from __future__ import annotations

import json
import threading
import time
import types
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

import pytest
from test_agent_compaction import (
    API,
    SUMMARY,
    USER,
    ask,
    chat_with,
    conversation,
    exchange,
    model,  # noqa: F401
    prompt_of,
    routes,  # noqa: F401
    store,  # noqa: F401
    summaries_in,
)

import blueprints.agent as agent_routes
from database import agent_db, agent_engines_db
from services.agent import backup_model, compaction, live_turns
from services.agent import stream as agent_stream

pytest.importorskip("agno")

from agno.agent import Agent  # noqa: E402
from agno.db.base import SessionType  # noqa: E402
from agno.db.in_memory import InMemoryDb  # noqa: E402
from agno.models.base import Model  # noqa: E402
from agno.models.response import ModelResponse  # noqa: E402
from agno.run.base import RunStatus  # noqa: E402

STREAM_RUN = agent_stream.stream_run
ABOVE = "BEFORE THE DIVIDER: sell all my NIFTY"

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

        history = compaction.history_for(conversation_id)
        assert history.runs == 0 and history.summary is None and history.sections() == ()
        assert agent_db.agno_session_of(conversation_id) is None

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

    def test_not_while_the_bot_answers(self, routes):  # noqa: F811
        conversation_id, _rows = chat_with(2)
        turn = live_turns.begin(conversation_id, USER, keep_unwatched=True)

        status, body = self.post(routes, conversation_id)
        turn.mark_answered()
        live_turns._reset_for_tests()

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


@dataclass
class Heard(Model):
    """Answers every request, failing when ``fail`` is set; ``seen`` keeps what each request sent."""

    id: str = "heard"
    name: str = "Heard"
    provider: str = "Heard"
    fail: bool = False
    seen: list[str] = field(default_factory=list)

    def _reply(self, messages: Any) -> ModelResponse:
        said = "\n".join(message.get_content_string() for message in messages or [])
        self.seen.append(said)
        if GATE.question and GATE.question in said:
            GATE.entered.set()
            assert GATE.release.wait(10)
        if self.fail:
            raise RuntimeError("provider down")
        return ModelResponse(role="assistant", content="noted")

    def invoke(self, *args: Any, **kwargs: Any) -> Any:
        return self._reply(kwargs.get("messages"))

    async def ainvoke(self, *args: Any, **kwargs: Any) -> Any:
        return self._reply(kwargs.get("messages"))

    def invoke_stream(self, *args: Any, **kwargs: Any) -> Any:
        yield self._reply(kwargs.get("messages"))

    async def ainvoke_stream(self, *args: Any, **kwargs: Any) -> Any:
        yield self._reply(kwargs.get("messages"))

    def _parse_provider_response(self, response: Any, **kwargs: Any) -> Any:
        return response

    def _parse_provider_response_delta(self, response: Any) -> Any:
        return response


@dataclass
class Gate:
    """Holds :class:`Heard`'s answer to ``question`` until ``release`` is set."""

    question: str = ""
    entered: threading.Event = field(default_factory=threading.Event)
    release: threading.Event = field(default_factory=threading.Event)


GATE = Gate()


@pytest.fixture
def turns(routes, monkeypatch):  # noqa: F811
    """The chat route running real agno turns on :class:`Heard`, with one session store."""
    heard = Heard()
    monkeypatch.setattr(GATE, "question", "")
    monkeypatch.setattr(GATE, "entered", threading.Event())
    monkeypatch.setattr(GATE, "release", threading.Event())
    sessions = InMemoryDb()

    def build_agent(_context, **kwargs):
        routes.built.append(kwargs)
        return Agent(
            model=heard,
            db=sessions,
            session_id=kwargs.get("session_id"),
            add_history_to_context=True,
            num_history_runs=kwargs["num_history_runs"],
            telemetry=False,
        )

    monkeypatch.setattr(agent_routes.builder, "build_agent", build_agent)
    monkeypatch.setattr(agent_routes.builder, "session_db", lambda: sessions)
    monkeypatch.setattr(agent_routes.agent_stream, "stream_run", STREAM_RUN)
    return types.SimpleNamespace(routes=routes, heard=heard, sessions=sessions)


def last_run_ends_as(turns, conversation_id: int, status: RunStatus) -> None:
    """What Stop, or an order left waiting for approval, leaves in agno's store."""
    chat = agent_db.get_conversation(conversation_id, USER)
    session_id = chat.agno_session_id if chat is not None else None
    assert session_id
    session = turns.sessions.get_session(session_id=session_id, session_type=SessionType.AGENT)
    assert session is not None and session.runs
    run = session.runs[-1]
    run.status = status
    turns.sessions.upsert_run(run, session_id=session_id)
    stored = turns.sessions.get_session(session_id=session_id, session_type=SessionType.AGENT)
    assert stored is not None and [r.status for r in stored.runs][-1] == status


@pytest.mark.usefixtures("store")
class TestWhatTheModelReceives:
    @pytest.mark.parametrize("ended", [RunStatus.cancelled, RunStatus.paused, "provider error"])
    def test_nothing_above_a_fresh_start_after_a_turn_that_did_not_finish(self, turns, ended):
        conversation_id = conversation()
        ask(turns.routes, conversation_id, ABOVE)
        assert ABOVE in turns.heard.seen[-1]

        fresh(conversation_id)
        turns.heard.fail = ended == "provider error"
        ask(turns.routes, conversation_id, "first question after the fresh start")
        turns.heard.fail = False
        if isinstance(ended, RunStatus):
            last_run_ends_as(turns, conversation_id, ended)
        ask(turns.routes, conversation_id, "and the next one")

        assert ABOVE not in turns.heard.seen[-1]
        assert "and the next one" in turns.heard.seen[-1]

    def test_a_summary_s_window_never_reaches_a_turn_it_summarised(self, turns):
        conversation_id = conversation()
        for index in range(compaction.HISTORY_RUNS):
            ask(turns.routes, conversation_id, f"question {index}")
        assert compaction.fold(conversation_id, None, keep=4, by=compaction.BY_AUTO)
        kept = compaction.HISTORY_RUNS - 4

        ask(turns.routes, conversation_id, "stopped question")
        last_run_ends_as(turns, conversation_id, RunStatus.cancelled)
        ask(turns.routes, conversation_id, "and now?")

        received = turns.heard.seen[-1]
        assert f"question {kept - 1}" not in received
        assert all(f"question {index}" in received for index in range(kept, kept + 4))


STOPPED = "the question you stopped"


def stored(conversation_id: int) -> bool:
    """Whether the chat's turn has stored its answer, within 10 s."""
    deadline = time.monotonic() + 10
    while live_turns.running(conversation_id, USER) is not None:
        if time.monotonic() > deadline:
            return False
        time.sleep(0.05)
    return True


def held_for_approval_then_checked_back(conversation_id: int) -> None:
    """An order waits in the Inbox, and a check-back answered in the chat since."""
    agent_db.update_conversation(conversation_id, USER, agno_session_id="old-session")
    agent_db.add_message(conversation_id, "user", ABOVE)
    agent_db.add_message(
        conversation_id,
        "assistant",
        "waiting for your approval",
        notices=[{"type": "confirm", "tool": "place_order"}, {"type": "run", "run_id": "held"}],
    )
    agent_db.add_message(conversation_id, "user", "check back", origin="check_back")
    agent_db.add_message(
        conversation_id, "assistant", "checked back", notices=[{"type": "run", "run_id": "cb"}]
    )
    opened = agent_db.open_inbox_item(
        USER,
        None,
        conversation_id,
        agent_db.NewInboxItem(
            kind="approval",
            origin="chat",
            subject="Sell NIFTY",
            text="Sell 1 lot of NIFTY.",
            card={"source": "api", "session_id": "old-session", "run_id": "held"},
        ),
    )
    assert opened is not None


@pytest.mark.usefixtures("store")
class TestAHeldApproval:
    def test_a_fresh_start_waits_for_every_approval_open_in_the_chat(self):
        conversation_id = conversation()
        held_for_approval_then_checked_back(conversation_id)

        row, reason = compaction.start_fresh(conversation_id)

        assert row is None and reason == compaction.REFUSED_AWAITING_APPROVAL
        assert agent_db.agno_session_of(conversation_id) == "old-session"

    def test_one_resumed_after_a_fresh_start_never_binds_the_session_it_left(
        self,
        routes,  # noqa: F811
        monkeypatch,
    ):
        conversation_id = conversation()
        held_for_approval_then_checked_back(conversation_id)
        monkeypatch.setattr(agent_db, "has_open_approval", lambda _conversation_id: False)
        divider, reason = compaction.start_fresh(conversation_id)
        assert divider is not None, reason

        def stream_continue(_agent, **kwargs):
            start = {"type": "start", "run_id": "held", "session_id": kwargs["session_id"]}
            yield f"data: {json.dumps(start)}\n\n"
            yield 'data: {"type": "done", "reason": "stop"}\n\n'

        monkeypatch.setattr(agent_routes.agent_stream, "stream_continue", stream_continue)
        response = routes.client.post(
            f"{API}/chat/confirm",
            json={
                "run_id": "held",
                "session_id": "old-session",
                "conversation_id": conversation_id,
                "decisions": [{"id": "call-1", "approved": False, "tool": "place_order"}],
            },
        )

        assert response.status_code == 200, response.get_data(as_text=True)
        assert stored(conversation_id)
        assert agent_db.agno_session_of(conversation_id) is None


def start_fresh_while_built(turns, monkeypatch, conversation_id: int) -> list[tuple[int, Any]]:
    """Another tab presses Start fresh while the chat's next turn is being built."""
    built = agent_routes.builder.build_agent
    landed: list[tuple[int, Any]] = []

    def build_while_another_tab_starts_fresh(context, **kwargs):
        if not landed:
            other_tab = threading.Thread(
                target=lambda: landed.append(TestRoute().post(turns.routes, conversation_id))
            )
            other_tab.start()
            other_tab.join(10)
        return built(context, **kwargs)

    monkeypatch.setattr(agent_routes.builder, "build_agent", build_while_another_tab_starts_fresh)
    return landed


@pytest.mark.usefixtures("store")
class TestATurnReadingAsItLands:
    def test_the_fresh_start_waits_for_the_turn_that_reads_the_chat(self, turns, monkeypatch):
        conversation_id = conversation()
        ask(turns.routes, conversation_id, ABOVE)
        landed = start_fresh_while_built(turns, monkeypatch, conversation_id)

        ask(turns.routes, conversation_id, "racing question")

        assert landed[0][0] == 409 and landed[0][1]["message"] == agent_routes.STOP_BEFORE_FRESH
        assert not compaction.is_fresh_start(agent_db.latest_compaction(conversation_id))
        assert stored(conversation_id)
        assert not live_turns.starting(conversation_id)

    def test_undo_waits_for_the_turn_that_reads_the_chat(self, turns, monkeypatch):
        conversation_id = conversation()
        ask(turns.routes, conversation_id, ABOVE)
        old_session = agent_db.agno_session_of(conversation_id)
        status, body = TestRoute().post(turns.routes, conversation_id)
        assert status == 200, body
        divider = int(body["data"]["id"])
        built = agent_routes.builder.build_agent
        undone: list[tuple[int, Any]] = []

        def build_while_another_tab_undoes(context, **kwargs):
            if not undone:
                other_tab = threading.Thread(
                    target=lambda: undone.append(
                        TestUndoRoute().post(turns.routes, conversation_id, divider)
                    )
                )
                other_tab.start()
                other_tab.join(10)
            return built(context, **kwargs)

        monkeypatch.setattr(agent_routes.builder, "build_agent", build_while_another_tab_undoes)
        ask(turns.routes, conversation_id, "racing question")

        assert undone[0][0] == 409 and undone[0][1]["message"] == agent_routes.UNDO_FRESH_BUSY
        assert stored(conversation_id)
        assert agent_db.list_messages(conversation_id)[-1]["content"] == "noted"
        assert agent_db.agno_session_of(conversation_id) not in (None, old_session)
        assert ABOVE not in turns.heard.seen[-1]

    def test_a_turn_refused_after_it_began_reading_leaves_start_fresh_free(
        self, turns, monkeypatch
    ):
        conversation_id = conversation()
        ask(turns.routes, conversation_id, ABOVE)

        def cannot_build(_context, **_kwargs):
            raise agent_routes.builder.AgentBuildError("The model is not set up.")

        monkeypatch.setattr(agent_routes.builder, "build_agent", cannot_build)
        refused = turns.routes.client.post(
            f"{API}/chat/stream", json={"conversation_id": conversation_id, "message": "again"}
        )

        assert refused.status_code == 409, refused.get_data(as_text=True)
        assert not live_turns.starting(conversation_id)
        assert TestRoute().post(turns.routes, conversation_id)[0] == 200

    def test_a_turn_crossed_by_one_keeps_neither_its_answer_nor_its_session(
        self, turns, monkeypatch
    ):
        conversation_id = conversation()
        ask(turns.routes, conversation_id, ABOVE)
        old_session = agent_db.agno_session_of(conversation_id)
        monkeypatch.setattr(live_turns, "starting", lambda _conversation_id: False)
        landed = start_fresh_while_built(turns, monkeypatch, conversation_id)

        ask(turns.routes, conversation_id, "racing question")
        assert stored(conversation_id)
        ask(turns.routes, conversation_id, "the next question")

        assert landed[0][0] == 200, landed
        assert agent_db.agno_session_of(conversation_id) not in (None, old_session)
        assert ABOVE not in turns.heard.seen[-1]
        assert [row["content"] for row in agent_db.list_messages(conversation_id)][-3:] == [
            "racing question",
            "the next question",
            "noted",
        ]


@pytest.mark.usefixtures("store")
class TestAStoppedTurn:
    def test_a_fresh_start_waits_for_its_answer_so_nothing_of_it_is_read_after(self, turns):
        conversation_id = conversation()
        ask(turns.routes, conversation_id, ABOVE)
        GATE.question = STOPPED
        asked = threading.Thread(target=ask, args=(turns.routes, conversation_id, STOPPED))
        asked.start()
        assert GATE.entered.wait(10)
        running = live_turns.running(conversation_id, USER)
        assert running is not None
        running.mark_stopping()

        answered: list[tuple[int, Any]] = []
        started = threading.Thread(
            target=lambda: answered.append(TestRoute().post(turns.routes, conversation_id))
        )
        started.start()
        started.join(timeout=1.0)
        GATE.release.set()
        asked.join(10)
        started.join(10)

        assert answered and answered[0][0] == 200, answered
        divider = answered[0][1]["data"]
        assert agent_db.list_messages(conversation_id)[-1]["id"] == divider["id"]
        assert agent_db.agno_session_of(conversation_id) is None
        GATE.question = ""
        ask(turns.routes, conversation_id, "and after it?")
        assert ABOVE not in turns.heard.seen[-1] and STOPPED not in turns.heard.seen[-1]

    def test_it_says_so_when_the_stopped_answer_is_still_being_saved(
        self,
        routes,  # noqa: F811
        monkeypatch,
    ):
        conversation_id, _rows = chat_with(2)
        turn = live_turns.begin(conversation_id, USER, keep_unwatched=True)
        turn.mark_stopping()
        monkeypatch.setattr(agent_routes, "FRESH_SETTLE_WAIT_S", 0.2)

        status, body = TestRoute().post(routes, conversation_id)
        turn.mark_answered()

        assert status == 409 and body["message"] == agent_routes.STOPPED_STILL_SAVING
        assert not compaction.is_fresh_start(agent_db.latest_compaction(conversation_id))
        live_turns._reset_for_tests()


@pytest.mark.usefixtures("store")
class TestUndo:
    def test_it_removes_the_divider_and_gives_back_both_sessions(self):
        conversation_id = chat_with(0)[0]
        pinned = agent_engines_db.pin_conversation(conversation_id, "codex")
        assert pinned is not None
        assert agent_engines_db.store_session_id(conversation_id, pinned.generation, "thread-1")
        agent_db.update_conversation(conversation_id, USER, agno_session_id="agno-1")
        exchange(conversation_id, 0)

        row = fresh(conversation_id)
        assert agent_db.agno_session_of(conversation_id) is None

        assert compaction.undo_fresh_start(conversation_id, int(row["id"])) == ""
        engine = agent_engines_db.conversation_engine(conversation_id)
        assert engine is not None and engine.session_id == "thread-1"
        assert agent_db.agno_session_of(conversation_id) == "agno-1"
        assert agent_db.latest_compaction(conversation_id) is None

    def test_a_session_it_gives_back_stays_kept_while_a_sweep_replaces_it(self, monkeypatch):
        conversation_id = chat_with(0)[0]
        pinned = agent_engines_db.pin_conversation(conversation_id, "opencode")
        assert pinned is not None
        assert agent_engines_db.store_session_id(conversation_id, pinned.generation, "ses_left")
        exchange(conversation_id, 0)
        row = fresh(conversation_id)
        write = agent_db.undo_fresh_start
        kept_meanwhile: list[set[str]] = []

        def write_while_a_sweep_replaces_it(*args):
            compaction.replace_undoable_engine_session("ses_left", "ses_fork")
            kept_meanwhile.append(compaction.undoable_engine_sessions())
            return write(*args)

        monkeypatch.setattr(agent_db, "undo_fresh_start", write_while_a_sweep_replaces_it)

        assert compaction.undo_fresh_start(conversation_id, int(row["id"])) == ""
        assert "ses_left" in kept_meanwhile[0]
        assert conversation_id not in compaction._fresh_starts
        assert "ses_left" not in compaction.undoable_engine_sessions()

    def test_not_once_a_message_follows_it(self):
        conversation_id = chat_with(1)[0]
        row = fresh(conversation_id)
        exchange(conversation_id, 1)

        refused = compaction.undo_fresh_start(conversation_id, int(row["id"]))

        assert refused == compaction.REFUSED_UNDO_GONE
        assert compaction.is_fresh_start(agent_db.latest_compaction(conversation_id))

    def test_only_the_newest_fresh_start(self):
        conversation_id = chat_with(1)[0]
        first = fresh(conversation_id)
        exchange(conversation_id, 1)
        fresh(conversation_id)

        refused = compaction.undo_fresh_start(conversation_id, int(first["id"]))

        assert refused == compaction.REFUSED_UNDO_GONE


class TestUndoRoute:
    def post(self, routes, conversation_id: int, message_id: object):  # noqa: F811
        response = routes.client.post(
            f"{API}/conversations/{conversation_id}/fresh-start/undo",
            json={"message_id": message_id},
        )
        return response.status_code, response.get_json()

    def test_it_undoes_and_the_next_turn_replays_what_was_above(self, routes):  # noqa: F811
        conversation_id, _rows = chat_with(3)
        row = fresh(conversation_id)

        status, body = self.post(routes, conversation_id, int(row["id"]))
        ask(routes, conversation_id)

        assert status == 200 and body["data"] == {"message_id": int(row["id"])}
        (built,) = routes.built
        assert built["num_history_runs"] == compaction.HISTORY_RUNS

    def test_it_says_why_it_cannot(self, routes):  # noqa: F811
        conversation_id, _rows = chat_with(1)
        row = fresh(conversation_id)
        exchange(conversation_id, 1)

        status, body = self.post(routes, conversation_id, int(row["id"]))

        assert status == 409 and body["message"] == agent_routes.UNDO_FRESH_GONE

    def test_not_while_the_bot_answers(self, routes, monkeypatch):  # noqa: F811
        conversation_id, _rows = chat_with(1)
        row = fresh(conversation_id)
        monkeypatch.setattr(agent_routes.live_turns, "while_idle", busy)

        status, body = self.post(routes, conversation_id, int(row["id"]))

        assert status == 409 and body["message"] == agent_routes.UNDO_FRESH_BUSY
        assert compaction.is_fresh_start(agent_db.latest_compaction(conversation_id))

    def test_another_users_chat_is_not_found(self, routes):  # noqa: F811
        row, _error = agent_db.create_conversation("somebody-else")
        assert row is not None
        exchange(int(row["id"]), 0)
        divider = fresh(int(row["id"]))

        status, _body = self.post(routes, int(row["id"]), int(divider["id"]))

        assert status == 404
        assert compaction.is_fresh_start(agent_db.latest_compaction(int(row["id"])))
