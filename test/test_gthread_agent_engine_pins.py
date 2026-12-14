"""What a conversation runs on, and the engine session it resumes, under racing requests.

Each race is landed at the write, as the gthread worker can interleave it: the
competing request runs on its own thread, with its own client and context,
from inside a patched function that writes, and the original runs after it.

- An API-model question and an engine's first turn into one empty
  conversation: exactly one of them lands, and the other is refused with the
  sentence naming both sides.
- Editing a question while the turn runs: the session the engine reports
  after the edit is not stored, so the next turn starts a new session.
- Editing a question between a turn's checks and its claim: the turn is
  refused rather than resuming the session the edit forgot.

The API-model turn's agent and stream are stubbed; the engine turn runs the
offline ``claude`` fake.
"""

from __future__ import annotations

import json
import threading
import types

import pytest
from agent_engines_harness import (
    agent_app,
    bound_marker_walk,
    confine,
    isolate,
    scratch_agent_db,
    signed_in,
    wait_until,
)

from database import agent_db, agent_engines_db
from services.agent.engines import bridge_host, discovery
from services.agent.engines import chat as engine_chat
from services.agent.engines import run as engine_run

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")

USER = "engine-pins-gthread-tests"
API = "/agent/api"
STREAM = f"{API}/chat/stream"
RACER = "pin-racer"
#: How long a write waits for the competing request to land first. Under the
#: fix the competitor is blocked for all of it.
LANDING_S = 3.0
RUNS_ON_ENGINE = (
    "This conversation runs on Claude Code. Start a new conversation to use API models."
)
RUNS_ON_API = "This conversation runs on API models. Start a new conversation to use Claude Code."


def _register_gthread_worker() -> None:
    from utils import runtime

    cls = type("FakeWorker", (), {})
    cls.__module__ = "gunicorn.workers.gthread"
    worker = cls()
    worker.cfg = types.SimpleNamespace(
        worker_class_str="gthread", threads=64, workers=1, graceful_timeout=30
    )
    runtime.register_gunicorn_worker(worker)


@pytest.fixture
def chat(monkeypatch, tmp_path):
    """The chat route under the gthread worker: Claude Code tested, added as a model, and a
    tested API-model default whose agent and stream are stubbed."""
    import blueprints.agent as agent_routes
    from limiter import limiter
    from utils import runtime, stream_registry

    monkeypatch.setattr(runtime, "_registered", None)
    monkeypatch.setattr(runtime, "_worker_ref", None)
    monkeypatch.delenv("OPENALGO_EFFECTIVE_THREADS", raising=False)
    stream_registry._reset_for_tests()
    _register_gthread_worker()

    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    iso = isolate(monkeypatch, tmp_path, fakes=("claude",))
    bound_marker_walk(monkeypatch, tmp_path)
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "log"))
    monkeypatch.setattr(limiter, "enabled", False)
    monkeypatch.setattr(agent_routes, "_openalgo_api_key", lambda _username: "oa-test-key")
    monkeypatch.setattr(agent_routes.builder, "build_agent", lambda *_a, **_k: object())
    monkeypatch.setattr(
        agent_routes.agent_stream,
        "stream_run",
        lambda *_a, **_k: iter(['data: {"type": "done", "reason": "stop"}\n\n']),
    )
    engine_run.reset_state()
    engine_chat.reset_state()
    bridge_host.stop()
    discovery.request_refresh()
    assert wait_until(lambda: not discovery.snapshot().refreshing, 60)
    confine()

    created, failure = agent_db.create_model(
        {
            "provider_kind": "openai",
            "model_name": "gpt-test",
            "display_name": "GPT test",
            "default_reasoning_effort": "off",
        }
    )
    assert created is not None, failure
    assert agent_db.record_model_test(created["id"], True) == (True, None)
    assert agent_db.set_default_model(created["id"]) == (True, None)

    app = agent_app()
    client = signed_in(app, USER)
    assert client.put(f"{API}/engines/claude_code", json={"enabled": True}).status_code == 200
    added = client.post(f"{API}/engines/claude_code/models", json={"model": None})
    assert added.status_code == 201, added.get_json()
    yield types.SimpleNamespace(
        app=app,
        client=client,
        engine_id=added.get_json()["data"]["id"],
        api_id=created["id"],
        home=iso.home,
    )
    engine_run.reset_state()
    engine_chat.reset_state()
    bridge_host.stop()
    discovery.reset_state()
    stream_registry._reset_for_tests()
    cleanup()


def _turns(home) -> list[dict]:
    path = home / ".oa-fake" / "claude-turns.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def _frames(text: str) -> list[dict]:
    return [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: ")]


def _request_in_thread(app, method: str, path: str, body: dict | None = None):
    outcome: dict = {}

    def run() -> None:
        client = signed_in(app, USER)
        response = getattr(client, method)(path, json=body)
        outcome["status"] = response.status_code
        outcome["text"] = response.get_data(as_text=True)

    thread = threading.Thread(target=run, name=RACER, daemon=True)
    thread.start()
    return thread, outcome


def _empty_conversation(chat) -> int:
    opened = chat.client.post(f"{API}/conversations", json={"surface": "chat"})
    assert opened.status_code in (200, 201), opened.get_json()
    return opened.get_json()["data"]["id"]


def _contents(conversation_id: int) -> list[tuple[str, str]]:
    return [(m["role"], m["content"]) for m in agent_db.list_messages(conversation_id)]


def test_an_engine_first_turn_landing_at_an_api_question_store_is_refused(chat, monkeypatch):
    conversation_id = _empty_conversation(chat)
    store = agent_db.add_message
    racer: dict = {}

    def engine_turn_lands_first(target, role, content, *args, **kwargs):
        if role == "user" and content == "Ask GPT" and not racer:
            racer["thread"], racer["outcome"] = _request_in_thread(
                chat.app,
                "post",
                STREAM,
                {
                    "message": "Ask Claude",
                    "model_id": chat.engine_id,
                    "conversation_id": conversation_id,
                },
            )
            wait_until(
                lambda: agent_engines_db.conversation_engine(conversation_id) is not None,
                LANDING_S,
            )
        return store(target, role, content, *args, **kwargs)

    monkeypatch.setattr(agent_db, "add_message", engine_turn_lands_first)

    api = chat.client.post(
        STREAM,
        json={"message": "Ask GPT", "model_id": chat.api_id, "conversation_id": conversation_id},
    )
    try:
        racer["thread"].join(60)

        assert not racer["thread"].is_alive()
        assert api.status_code == 200
        assert racer["outcome"]["status"] == 409, racer["outcome"]
        assert json.loads(racer["outcome"]["text"])["message"] == RUNS_ON_API
        assert agent_engines_db.conversation_engine(conversation_id) is None
        assert _contents(conversation_id) == [("user", "Ask GPT")]
        assert _turns(chat.home) == []
        assert engine_run.running() == []
    finally:
        api.close()


def test_an_api_question_landing_at_an_engine_first_pin_is_refused(chat, monkeypatch):
    conversation_id = _empty_conversation(chat)
    read_pin = agent_engines_db.conversation_engine
    reads = {"racer": 0}
    racer: dict = {}

    def api_question_lands_first(target):
        pinned = read_pin(target)
        if threading.current_thread().name == "engine-request":
            reads["racer"] += 1
            if reads["racer"] == 2:
                racer["thread"], racer["outcome"] = _request_in_thread(
                    chat.app,
                    "post",
                    STREAM,
                    {
                        "message": "Ask GPT",
                        "model_id": chat.api_id,
                        "conversation_id": conversation_id,
                    },
                )
                wait_until(lambda: agent_db.list_messages(conversation_id) != [], LANDING_S)
        return pinned

    monkeypatch.setattr(agent_engines_db, "conversation_engine", api_question_lands_first)
    engine: dict = {}

    def ask_claude() -> None:
        response = signed_in(chat.app, USER).post(
            STREAM,
            json={
                "message": "Ask Claude",
                "model_id": chat.engine_id,
                "conversation_id": conversation_id,
            },
        )
        engine["status"] = response.status_code
        engine["text"] = response.get_data(as_text=True)

    thread = threading.Thread(target=ask_claude, name="engine-request", daemon=True)
    thread.start()
    thread.join(90)
    assert not thread.is_alive() and "thread" in racer
    racer["thread"].join(60)
    monkeypatch.setattr(agent_engines_db, "conversation_engine", read_pin)

    assert engine["status"] == 200, engine
    assert _frames(engine["text"])[-1]["type"] == "done"
    assert racer["outcome"]["status"] == 409, racer["outcome"]
    assert json.loads(racer["outcome"]["text"])["message"] == RUNS_ON_ENGINE
    pinned = agent_engines_db.conversation_engine(conversation_id)
    assert pinned is not None and pinned.engine_kind == "claude_code"
    assert [role for role, _content in _contents(conversation_id)] == ["user", "assistant"]
    assert _contents(conversation_id)[0] == ("user", "Ask Claude")


def test_an_edit_landing_at_the_session_store_of_a_running_turn_starts_a_new_session(
    chat, monkeypatch
):
    store = agent_engines_db.store_session_id
    edits: list[dict] = []

    def edit_lands_first(*args, **kwargs):
        if not edits:
            conversation_id = agent_db.list_conversations(USER)[0]["id"]
            question = agent_db.list_messages(conversation_id)[0]["id"]
            thread, outcome = _request_in_thread(
                chat.app, "delete", f"{API}/conversations/{conversation_id}/messages/{question}"
            )
            thread.join(30)
            edits.append(outcome)
        return store(*args, **kwargs)

    monkeypatch.setattr(agent_engines_db, "store_session_id", edit_lands_first)

    first = chat.client.post(STREAM, json={"message": "Asked first", "model_id": chat.engine_id})
    assert first.status_code == 200
    conversation_id = _frames(first.get_data(as_text=True))[0]["conversation_id"]
    assert edits and edits[0]["status"] == 200, edits
    monkeypatch.setattr(agent_engines_db, "store_session_id", store)

    pinned = agent_engines_db.conversation_engine(conversation_id)
    assert pinned is not None and pinned.session_id is None

    again = chat.client.post(
        STREAM,
        json={
            "message": "Asked again",
            "model_id": chat.engine_id,
            "conversation_id": conversation_id,
        },
    )
    assert again.status_code == 200
    assert _frames(again.get_data(as_text=True))[-1] == {"type": "done", "reason": "stop"}
    argv = _turns(chat.home)[-1]["argv"]
    assert "--resume" not in argv and "--session-id" in argv


def test_an_edit_landing_between_a_turns_checks_and_its_claim_refuses_the_turn(chat, monkeypatch):
    first = chat.client.post(STREAM, json={"message": "Asked first", "model_id": chat.engine_id})
    assert first.status_code == 200
    start = _frames(first.get_data(as_text=True))[0]
    conversation_id = start["conversation_id"]
    pinned = agent_engines_db.conversation_engine(conversation_id)
    assert pinned is not None and pinned.session_id is not None
    claim = engine_run.claim_turn
    edits: list[dict] = []

    def edit_lands_first(request, *args, **kwargs):
        thread, outcome = _request_in_thread(
            chat.app,
            "delete",
            f"{API}/conversations/{conversation_id}/messages/{start['user_message_id']}",
        )
        thread.join(30)
        edits.append(outcome)
        return claim(request, *args, **kwargs)

    monkeypatch.setattr(engine_run, "claim_turn", edit_lands_first)

    status = chat.client.post(
        STREAM,
        json={
            "message": "Asked again",
            "model_id": chat.engine_id,
            "conversation_id": conversation_id,
        },
    )

    assert edits and edits[0]["status"] == 200, edits
    assert status.status_code == 409
    assert status.get_json()["message"] == engine_chat.CHANGED_MEANWHILE
    assert len(_turns(chat.home)) == 1
    assert engine_run.running() == []
    assert _contents(conversation_id) == []
