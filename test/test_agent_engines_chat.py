"""Claude Code in the Agent chat, through the Flask test client and the offline fake.

The engine is saved as having passed its safety test (the Test itself is in
``test_agent_engines_confinement.py``), switched on, added as a model, and
asked through ``POST /agent/api/chat/stream`` like any model, with the
OpenAlgo bridge mounted. Every agent
table lives in a temporary SQLite file; ``claude`` is
``test/fixtures/engines/fake_claude.py`` behind its launcher, on a temporary
PATH with a temporary HOME. No test runs the real CLI.
"""

from __future__ import annotations

import base64
import io
import json
import re
import threading
import zipfile
from typing import Any

import pytest
from agent_engines_harness import (
    PROVIDER_KEYS,
    agent_app,
    bound_marker_walk,
    confine,
    isolate,
    its_default_row,
    launcher,
    sample_env_names,
    scratch_agent_db,
    set_knobs,
    settle_engine_checks,
    signed_in,
    wait_until,
)
from sqlalchemy.exc import OperationalError

import blueprints.agent as agent_routes
from database import agent_db, agent_engines_db
from limiter import limiter
from services.agent import memory_notice, prompts
from services.agent import settings as agent_settings
from services.agent.engines import bridge_host, claude_stream, confinement, discovery, procs
from services.agent.engines import chat as engine_chat
from services.agent.engines import run as engine_run
from services.agent.engines.acp import sessions as engine_sessions
from services.agent.engines.run import BUSY, breach_sentence
from utils import stream_registry

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")

USER = "engines-chat-tests"
API = "/agent/api"
ENGINES = f"{API}/engines"
STREAM = f"{API}/chat/stream"
ANSWER = "Hello from fake Claude."
CANARY = "canary-env-value-chat-8c2"
ENV_NAMES = frozenset(sample_env_names()) | set(PROVIDER_KEYS)
SECRET_NAMES = frozenset(
    {name for name in ENV_NAMES if re.search(r"KEY|SECRET|PEPPER|TOKEN|PASSWORD", name)}
)
CHAT_ONLY = "Engines answer in the Agent chat and the trading panel, for now."
PICK_AN_ENGINE = "Set an engine up on the Engines page, then pick it in a chat's model menu."


@pytest.fixture
def store(monkeypatch, tmp_path):
    """Every agent table, in a scratch SQLite file."""
    session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    yield session
    cleanup()


def refresh() -> None:
    discovery.request_refresh()
    assert wait_until(lambda: not discovery.snapshot().refreshing, 60)


@pytest.fixture
def engines(monkeypatch, tmp_path, store):
    iso = isolate(monkeypatch, tmp_path, fakes=("claude",))
    bound_marker_walk(monkeypatch, tmp_path)
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "log"))
    for name in SECRET_NAMES:
        monkeypatch.setenv(name, CANARY)
    engine_run.reset_state()
    engine_chat.reset_state()
    stream_registry._reset_for_tests()
    bridge_host.stop()
    refresh()
    yield iso
    engine_run.reset_state()
    engine_chat.reset_state()
    bridge_host.stop()
    settle_engine_checks()
    discovery.reset_state()
    stream_registry._reset_for_tests()


@pytest.fixture
def app(monkeypatch, engines):
    monkeypatch.setattr(limiter, "enabled", False)
    monkeypatch.setattr(agent_routes, "_openalgo_api_key", lambda _username: "oa-test-key")
    return agent_app()


@pytest.fixture
def client(app, rollover_half_a_day_away):
    return signed_in(app, USER)


def ask(client, method: str, path: str, body=None) -> tuple[int, Any]:
    response = (
        getattr(client, method)(path, json=body)
        if body is not None
        else getattr(client, method)(path)
    )
    text = response.get_data(as_text=True)
    assert CANARY not in text, f"{method} {path} sent an environment value"
    return response.status_code, response.get_json(silent=True)


def parse(text: str) -> list[dict]:
    return [
        json.loads(line[len("data: ") :]) for line in text.splitlines() if line.startswith("data: ")
    ]


def kinds(frames: list[dict]) -> list[str]:
    return [frame["type"] for frame in frames]


def pin(conversation_id: int) -> agent_engines_db.EngineSession:
    pinned = agent_engines_db.conversation_engine(conversation_id)
    assert pinned is not None, f"conversation {conversation_id} is not pinned"
    return pinned


def saved_engine(kind: str = "claude_code") -> dict[str, Any]:
    settings = agent_db.engine_settings()
    assert settings is not None
    return settings[kind]


def turn_dumps(home) -> list[dict]:
    path = home / ".oa-fake" / "claude-turns.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def switch_on(client) -> dict:
    """Save Claude Code as tested, then switch it on."""
    confine()
    status, body = ask(client, "put", f"{ENGINES}/claude_code", {"enabled": True})
    assert status == 200, body
    return body


def add_model(client, model=None) -> dict:
    status, body = ask(client, "post", f"{ENGINES}/claude_code/models", {"model": model})
    assert status == 201, body
    return body["data"]


@pytest.fixture
def ready(client) -> dict:
    """Claude Code tested and on for chats, which adds its default model's row."""
    switch_on(client)
    return its_default_row()


def send(client, model_id, message="What moved NIFTY today?", **fields):
    response = client.post(STREAM, json={"message": message, "model_id": model_id, **fields})
    text = response.get_data(as_text=True)
    assert CANARY not in text
    return response.status_code, response, text


def open_stream(app, model_id, **fields):
    """Start a turn and read up to its ``start`` frame; the rest is read later."""
    client = signed_in(app, USER)
    response = client.post(
        STREAM, json={"message": "Wait for me", "model_id": model_id, **fields}, buffered=False
    )
    assert response.status_code == 200, response.get_data(as_text=True)
    chunks = iter(response.response)
    seen = ""
    while "data: " not in seen:
        chunk = next(chunks)
        seen += chunk.decode() if isinstance(chunk, bytes) else chunk
    start = parse(seen)[0]
    assert start["type"] == "start"
    return response, chunks, start


def drain(response, chunks) -> list[dict]:
    text = "".join(chunk.decode() if isinstance(chunk, bytes) else chunk for chunk in chunks)
    response.close()
    return parse(text)


def read_until(chunks, text: str) -> str:
    """Read the stream until ``text`` has arrived, as a person waits for the first words."""
    seen = ""
    while text not in seen:
        chunk = next(chunks)
        seen += chunk.decode() if isinstance(chunk, bytes) else chunk
    return seen


def until_hanging(chunks) -> None:
    """Read a ``hang`` turn up to its one delta, by which time the fake CLI has read its knobs."""
    read_until(chunks, "Working")


def turn_threads() -> list[str]:
    """The ``engine-<kind>-out`` and ``-in`` threads still alive."""
    return [
        thread.name
        for thread in threading.enumerate()
        if thread.name.startswith("engine-claude_code-")
    ]


def open_streams() -> int:
    return stream_registry.snapshot().get(agent_routes.AGENT_STREAM_KIND, {"open": 0})["open"]


# ---------------------------------------------------------------------------
# A conversation
# ---------------------------------------------------------------------------


def test_a_recorded_reply_hands_its_chat_to_noticing_with_no_model_of_its_own(
    client, engines, ready, monkeypatch
):
    seen: list[memory_notice.Chat | None] = []
    handed = threading.Event()

    def after_turn(chat: memory_notice.Chat | None) -> None:
        seen.append(chat)
        handed.set()

    monkeypatch.setattr(memory_notice, "after_turn", after_turn)

    status, _response, text = send(client, ready["id"])

    assert status == 200 and handed.wait(10)
    assert seen == [memory_notice.Chat(parse(text)[0]["conversation_id"], USER, None)]


def test_a_reply_streams_and_a_reload_shows_the_conversation(client, engines, ready):
    status, _response, text = send(client, ready["id"])

    assert status == 200
    frames = parse(text)
    said = [frame for frame in frames if frame["type"] != "status"]
    assert kinds(said) == ["start", "token", "token", "usage", "done"]
    assert {frame["step"] for frame in frames if frame["type"] == "status"} <= {"writing"}
    assert "".join(frame["delta"] for frame in frames if frame["type"] == "token") == ANSWER
    usage = said[3]
    assert usage["billing"] == "engine" and usage["cost_usd"] is None
    conversation_id = frames[0]["conversation_id"]

    status, listing = ask(client, "get", f"{API}/conversations")
    assert status == 200
    assert [(row["id"], row["engine_kind"]) for row in listing["data"]] == [
        (conversation_id, "claude_code")
    ]
    status, detail = ask(client, "get", f"{API}/conversations/{conversation_id}")
    assert status == 200 and detail["data"]["engine_kind"] == "claude_code"
    messages = detail["messages"]
    assert [(row["role"], row["content"]) for row in messages] == [
        ("user", "What moved NIFTY today?"),
        ("assistant", ANSWER),
    ]
    assert frames[0]["user_message_id"] == messages[0]["id"]
    stored_usage = [entry for entry in messages[1]["notices"] if entry["type"] == "usage"]
    assert stored_usage and stored_usage[0]["billing"] == "engine"

    dump = turn_dumps(engines.home)[-1]
    assert dump["prompt"]["message"]["content"].startswith("What moved NIFTY today?" + 2 * chr(10))
    assert "--session-id" in dump["argv"] and "--resume" not in dump["argv"]
    assert "Asia/Kolkata" in dump["system_prompt"] or "IST" in dump["system_prompt"]
    assert not ENV_NAMES & set(dump["env_names"])
    assert open_streams() == 0 and engine_run.running() == []


OPENALGO_WEB_TOOLS = {"web_search", "web_research", "web_fetch"}


def bridge_tools(dump: dict) -> set[str]:
    return {
        name.split("__", 2)[2] for name in dump["allowed_tools"] or () if name.startswith("mcp__")
    }


def test_a_chat_uses_the_engines_own_web_and_never_openalgos(client, engines, ready):
    status, _response, _text = send(client, ready["id"])

    assert status == 200
    dump = turn_dumps(engines.home)[-1]
    argv = dump["argv"]
    assert argv[argv.index("--tools") + 1] == "ToolSearch,WebSearch,WebFetch"
    assert {"ToolSearch", "WebSearch", "WebFetch"} <= set(dump["allowed_tools"])
    assert bridge_tools(dump) and not bridge_tools(dump) & OPENALGO_WEB_TOOLS
    assert dump["proxy_env"]["HTTPS_PROXY"].startswith("http://127.0.0.1:")
    assert prompts.ENGINE_WEB_LINE in dump["system_prompt"]
    sources = dump["system_prompt"].split("WHERE TO LOOK FOR COMPANY FIGURES", 1)[1]
    assert sources.index("https://www.screener.in/company/") < sources.index("BSE's quote page")
    assert "News, blogs, LinkedIn and Wikipedia never give a figure" in sources


def test_a_chat_with_the_web_off_has_no_web_at_all(client, engines, ready):
    status, _response, _text = send(client, ready["id"], web_search=False)

    assert status == 200
    dump = turn_dumps(engines.home)[-1]
    argv = dump["argv"]
    assert argv[argv.index("--tools") + 1] == "ToolSearch"
    assert not {"WebSearch", "WebFetch"} & set(dump["allowed_tools"] or ())
    assert not bridge_tools(dump) & OPENALGO_WEB_TOOLS
    assert "HTTPS_PROXY" not in dump["proxy_env"]
    assert prompts.ENGINE_WEB_LINE not in dump["system_prompt"]
    assert "WHERE TO LOOK FOR COMPANY FIGURES" not in dump["system_prompt"]


def test_a_second_turn_resumes_the_session_the_first_reported(client, engines, ready):
    _status, _response, text = send(client, ready["id"])
    conversation_id = parse(text)[0]["conversation_id"]
    first = turn_dumps(engines.home)[-1]["argv"]
    session_id = first[first.index("--session-id") + 1]
    assert pin(conversation_id).session_id == session_id

    status, _response, text = send(
        client, ready["id"], message="And BANKNIFTY?", conversation_id=conversation_id
    )

    assert status == 200 and kinds(parse(text))[-1] == "done"
    second = turn_dumps(engines.home)[-1]["argv"]
    assert second[second.index("--resume") + 1] == session_id
    assert "--session-id" not in second
    assert second[second.index("--system-prompt-snapshot") + 1] == "off"
    assert "--system-prompt-snapshot" not in first


def test_the_clock_rides_the_message_and_the_prompt_stays_the_same(client, engines, ready):
    _status, _response, text = send(client, ready["id"])
    conversation_id = parse(text)[0]["conversation_id"]
    send(client, ready["id"], message="And BANKNIFTY?", conversation_id=conversation_id)

    first, second = turn_dumps(engines.home)[-2:]
    assert first["system_prompt"] == second["system_prompt"]
    assert "Current date and time" not in second["system_prompt"]
    sent = json.dumps(second["prompt"])
    assert "And BANKNIFTY?" in sent
    assert "RIGHT NOW" in sent and "Current date and time when this message was sent" in sent
    stored = [m["content"] for m in agent_db.list_messages(conversation_id) if m["role"] == "user"]
    assert stored[-1] == "And BANKNIFTY?"


def test_editing_a_question_starts_a_new_engine_session(client, engines, ready):
    _status, _response, text = send(client, ready["id"])
    start = parse(text)[0]
    conversation_id = start["conversation_id"]

    status, _body = ask(
        client,
        "delete",
        f"{API}/conversations/{conversation_id}/messages/{start['user_message_id']}",
    )
    assert status == 200
    pinned = pin(conversation_id)
    assert pinned.engine_kind == "claude_code" and pinned.session_id is None

    status, _response, text = send(
        client, ready["id"], message="Asked again", conversation_id=conversation_id
    )
    assert status == 200 and parse(text)[-1] == {"type": "done", "reason": "stop"}
    argv = turn_dumps(engines.home)[-1]["argv"]
    assert "--resume" not in argv and "--session-id" in argv
    assert pin(conversation_id).session_id == argv[argv.index("--session-id") + 1]


def test_stop_ends_the_turn_and_the_process_is_gone(app, client, engines, ready):
    psutil = pytest.importorskip("psutil")
    set_knobs(engines.home, "claude", turn="hang")
    response, chunks, start = open_stream(app, ready["id"])
    assert wait_until(lambda: any(run.pid for run in engine_run.running()), 30)
    pid = engine_run.running()[0].pid

    status, body = ask(client, "post", f"{API}/chat/{start['run_id']}/cancel")
    assert status == 200 and body["run_id"] == start["run_id"]
    frames = drain(response, chunks)

    assert frames[-1] == {"type": "done", "reason": "cancelled"}

    def gone() -> bool:
        try:
            psutil.Process(pid)
        except psutil.NoSuchProcess:
            return True
        return False

    assert wait_until(gone, 15)
    assert engine_run.running() == []
    assert wait_until(lambda: turn_threads() == [], 15), turn_threads()
    assert open_streams() == 0


def test_a_second_tab_sending_into_a_running_conversation_steers_into_it(
    app, client, engines, ready
):
    set_knobs(engines.home, "claude", turn="hang")
    response, chunks, start = open_stream(app, ready["id"])
    conversation_id = start["conversation_id"]
    until_hanging(chunks)

    status, _response, text = send(
        client, ready["id"], message="Second tab", conversation_id=conversation_id
    )

    assert status == 202
    body = json.loads(text)
    assert body["follow_up"]["action"] == "steer"
    assert [(row["content"], row["steering"]) for row in body["queue"]] == [("Second tab", True)]
    stored = [row["content"] for row in agent_db.list_messages(conversation_id)]
    assert stored == ["Wait for me"]

    set_knobs(engines.home, "claude")
    ask(client, "post", f"{API}/chat/{start['run_id']}/cancel")
    drain(response, chunks)
    assert wait_until(lambda: not agent_routes.live_turns.busy(conversation_id, USER), 15)
    assert wait_until(lambda: engine_run.running() == [], 15)


def test_two_engine_replies_fill_the_slots(app, client, engines, ready):
    set_knobs(engines.home, "claude", turn="hang")
    held = [open_stream(app, ready["id"]) for _ in range(engine_run.MAX_ENGINE_PROCESSES)]

    status, _response, text = send(client, ready["id"], message="A third")

    assert status == 429
    assert json.loads(text)["message"] == engine_run.SLOTS_FULL
    assert len(agent_db.list_conversations(USER)) == engine_run.MAX_ENGINE_PROCESSES
    for response, chunks, start in reversed(held):
        ask(client, "post", f"{API}/chat/{start['run_id']}/cancel")
        drain(response, chunks)
    assert wait_until(lambda: engine_run.running() == [], 15)


def test_confirm_is_refused_for_an_engine_run(app, client, engines, ready):
    set_knobs(engines.home, "claude", turn="hang")
    response, chunks, start = open_stream(app, ready["id"])

    status, body = ask(
        client,
        "post",
        f"{API}/chat/confirm",
        {
            "run_id": start["run_id"],
            "conversation_id": start["conversation_id"],
            "decisions": {"call-1": True},
        },
    )

    assert status == 409
    assert body["message"] == agent_routes.ENGINE_RUN_HAS_NO_APPROVALS
    ask(client, "post", f"{API}/chat/{start['run_id']}/cancel")
    drain(response, chunks)


# ---------------------------------------------------------------------------
# Compact now
# ---------------------------------------------------------------------------


def compact(client, conversation_id: int, model_id: int) -> tuple[int, Any]:
    path = f"{API}/conversations/{conversation_id}/compact"
    return ask(client, "post", path, {"model_id": model_id})


def first_turn(client, ready) -> tuple[int, str]:
    _status, _response, text = send(client, ready["id"])
    conversation_id = parse(text)[0]["conversation_id"]
    session_id = pin(conversation_id).session_id
    assert session_id is not None
    return conversation_id, session_id


def test_compact_now_moves_the_chat_to_a_condensed_fork_of_its_session(client, engines, ready):
    conversation_id, before = first_turn(client, ready)

    status, body = compact(client, conversation_id, ready["id"])

    assert status == 200, body
    row = body["data"]
    assert (row["role"], row["content"]) == ("compaction", "")
    assert row["notices"] == [{"type": "compaction", "by": "engine"}]
    dumped = turn_dumps(engines.home)[-1]
    argv = dumped["argv"]
    assert argv[argv.index("--resume") + 1] == before and "--fork-session" in argv
    assert "--disable-slash-commands" not in argv
    assert dumped["prompt"]["message"]["content"] == claude_stream.COMPACT_COMMAND
    fork = pin(conversation_id).session_id
    assert fork not in (None, before)

    status, _response, text = send(
        client, ready["id"], message="And BANKNIFTY?", conversation_id=conversation_id
    )

    assert status == 200 and kinds(parse(text))[-1] == "done"
    resumed = turn_dumps(engines.home)[-1]["argv"]
    assert resumed[resumed.index("--resume") + 1] == fork
    assert "--disable-slash-commands" in resumed and "--fork-session" not in resumed
    roles = [row["role"] for row in agent_db.list_messages(conversation_id)]
    assert roles == ["user", "assistant", "compaction", "user", "assistant"]


def test_a_compaction_that_fails_keeps_the_session_and_stores_no_divider(client, engines, ready):
    conversation_id, before = first_turn(client, ready)
    set_knobs(engines.home, "claude", compact="error")

    status, body = compact(client, conversation_id, ready["id"])

    assert status == 502 and body["kind"] == "provider"
    assert pin(conversation_id).session_id == before
    assert [row["role"] for row in agent_db.list_messages(conversation_id)] == [
        "user",
        "assistant",
    ]


def test_a_compaction_running_another_local_command_trips_the_wire(client, engines, ready):
    conversation_id, before = first_turn(client, ready)
    set_knobs(engines.home, "claude", local_command="init")

    status, body = compact(client, conversation_id, ready["id"])

    assert status == 502, body
    assert pin(conversation_id).session_id == before
    assert saved_engine()["enabled"] is False


def test_compact_now_is_refused_while_an_answer_runs(app, client, engines, ready):
    conversation_id, _before = first_turn(client, ready)
    set_knobs(engines.home, "claude", turn="hang")
    response, chunks, start = open_stream(app, ready["id"], conversation_id=conversation_id)

    status, body = compact(client, conversation_id, ready["id"])

    assert status == 409 and body["kind"] == "busy"
    ask(client, "post", f"{API}/chat/{start['run_id']}/cancel")
    drain(response, chunks)
    assert wait_until(lambda: engine_run.running() == [], 15)


def test_a_fresh_start_waits_for_the_compaction(client, engines, ready, monkeypatch):
    conversation_id, _before = first_turn(client, ready)
    fresh_start = f"{API}/conversations/{conversation_id}/fresh-start"
    drained = engine_chat.agent_stream.drain_engine_turn
    landed: list[tuple[int, Any]] = []

    def drain_while_another_tab_starts_fresh(*args: Any, **kwargs: Any) -> Any:
        other_tab = threading.Thread(target=lambda: landed.append(ask(client, "post", fresh_start)))
        other_tab.start()
        other_tab.join(10)
        return drained(*args, **kwargs)

    monkeypatch.setattr(
        engine_chat.agent_stream, "drain_engine_turn", drain_while_another_tab_starts_fresh
    )
    status, body = compact(client, conversation_id, ready["id"])

    assert status == 200, body
    assert landed[0][0] == 409 and landed[0][1]["message"] == agent_routes.FRESH_SUMMARY_BUSY
    stored = agent_db.list_messages(conversation_id)
    assert stored[-1]["notices"] == [{"type": "compaction", "by": "engine"}]
    assert ask(client, "post", fresh_start)[0] == 200


def test_compact_now_before_the_engine_answered_is_refused(client, engines, ready):
    conversation, _error = agent_db.create_conversation(USER, title="New")
    assert conversation is not None
    conversation_id = int(conversation["id"])
    assert agent_engines_db.pin_conversation(conversation_id, "claude_code") is not None

    status, body = compact(client, conversation_id, ready["id"])

    assert status == 409
    assert body["message"] == engine_chat.NOTHING_TO_COMPACT.format(title="Claude Code")
    assert turn_dumps(engines.home) == []


# ---------------------------------------------------------------------------
# Pinning
# ---------------------------------------------------------------------------


def _api_model(*, tested: bool = False) -> dict:
    created, failure = agent_db.create_model(
        {
            "provider_kind": "openai",
            "model_name": "gpt-test",
            "display_name": "GPT test",
            "default_reasoning_effort": "off",
        }
    )
    assert created is not None, failure
    if tested:
        assert agent_db.record_model_test(created["id"], True) == (True, None)
    return created


def test_an_api_model_is_refused_in_an_engine_conversation(client, engines, ready):
    _status, _response, text = send(client, ready["id"])
    conversation_id = parse(text)[0]["conversation_id"]

    status, _response, text = send(
        client, _api_model(tested=True)["id"], message="Now GPT", conversation_id=conversation_id
    )

    assert status == 409
    assert json.loads(text)["message"] == (
        "This conversation runs on Claude Code. Start a new conversation to use API models."
    )
    assert len(agent_db.list_messages(conversation_id)) == 2


def test_an_engine_is_refused_in_a_conversation_with_api_model_turns(client, engines, ready):
    created, _ = agent_db.create_conversation(USER, title="Earlier")
    assert created is not None
    agent_db.add_message(created["id"], "user", "Asked GPT")
    agent_db.add_message(created["id"], "assistant", "GPT answered")

    status, _response, text = send(client, ready["id"], conversation_id=created["id"])

    assert status == 409
    assert json.loads(text)["message"] == (
        "This conversation runs on API models. Start a new conversation to use Claude Code."
    )
    assert turn_dumps(engines.home) == []
    assert agent_engines_db.conversation_engine(created["id"]) is None


def test_a_session_that_could_not_be_stored_is_resumed_and_stored_by_the_next_turn(
    client, engines, ready, monkeypatch
):
    store = agent_engines_db.store_session_id

    def fail(*_args, **_kwargs):
        raise OperationalError("UPDATE ag_engine_session", {}, Exception("database is locked"))

    monkeypatch.setattr(agent_engines_db, "store_session_id", fail)
    status, _response, text = send(client, ready["id"])
    assert status == 200 and parse(text)[-1]["reason"] == "stop"
    conversation_id = parse(text)[0]["conversation_id"]
    first = turn_dumps(engines.home)[-1]["argv"]
    session_id = first[first.index("--session-id") + 1]
    assert pin(conversation_id).session_id is None
    monkeypatch.setattr(agent_engines_db, "store_session_id", store)

    status, _response, text = send(
        client, ready["id"], message="And BANKNIFTY?", conversation_id=conversation_id
    )

    assert status == 200 and parse(text)[-1]["reason"] == "stop"
    second = turn_dumps(engines.home)[-1]["argv"]
    assert second[second.index("--resume") + 1] == session_id
    assert pin(conversation_id).session_id == session_id


def _turn_whose_session_is_not_stored(client, ready, monkeypatch) -> tuple[dict, str]:
    store = agent_engines_db.store_session_id

    def fail(*_args, **_kwargs):
        raise OperationalError("UPDATE ag_engine_session", {}, Exception("database is locked"))

    monkeypatch.setattr(agent_engines_db, "store_session_id", fail)
    status, _response, text = send(client, ready["id"])
    monkeypatch.setattr(agent_engines_db, "store_session_id", store)
    assert status == 200 and parse(text)[-1]["reason"] == "stop"
    start = parse(text)[0]
    assert start["conversation_id"] in engine_chat._unsaved
    return start, engine_chat._unsaved[start["conversation_id"]][1]


def test_an_edit_drops_the_session_that_could_not_be_stored(client, engines, ready, monkeypatch):
    start, session_id = _turn_whose_session_is_not_stored(client, ready, monkeypatch)
    conversation_id = start["conversation_id"]
    status, _body = ask(
        client,
        "delete",
        f"{API}/conversations/{conversation_id}/messages/{start['user_message_id']}",
    )
    assert status == 200

    status, _response, text = send(
        client, ready["id"], message="Asked again", conversation_id=conversation_id
    )

    assert status == 200 and parse(text)[-1]["reason"] == "stop"
    argv = turn_dumps(engines.home)[-1]["argv"]
    assert "--resume" not in argv
    assert pin(conversation_id).session_id != session_id
    assert conversation_id not in engine_chat._unsaved


def test_deleting_a_conversation_drops_the_session_that_could_not_be_stored(
    client, engines, ready, monkeypatch
):
    start, _session_id = _turn_whose_session_is_not_stored(client, ready, monkeypatch)
    conversation_id = start["conversation_id"]

    status, _body = ask(client, "delete", f"{API}/conversations/{conversation_id}")

    assert status == 200
    assert conversation_id not in engine_chat._unsaved


def test_a_session_that_fails_to_store_after_its_conversation_is_deleted_is_not_kept(
    monkeypatch,
):
    def fail(*_args, **_kwargs):
        raise OperationalError("UPDATE ag_engine_session", {}, Exception("database is locked"))

    monkeypatch.setattr(agent_engines_db, "store_session_id", fail)
    engine_chat.forget_conversation(41)

    engine_chat._store_session(41, 0, "session-of-a-deleted-conversation")
    engine_chat._store_session(42, 0, "session-of-a-live-conversation")

    assert 41 not in engine_chat._unsaved
    assert engine_chat._unsaved[42] == (0, "session-of-a-live-conversation")
    engine_chat.reset_state()


def test_a_question_that_cannot_be_stored_starts_no_turn(client, engines, ready, monkeypatch):
    store = agent_db.add_message

    def refuse_the_question(conversation_id, role, *args, **kwargs):
        if role == "user":
            return None, "Could not save the message"
        return store(conversation_id, role, *args, **kwargs)

    monkeypatch.setattr(agent_db, "add_message", refuse_the_question)

    status, _response, text = send(client, ready["id"])

    assert status == 500
    assert json.loads(text)["message"] == "OpenAlgo could not save your message. Try again."
    assert turn_dumps(engines.home) == []
    assert engine_run.running() == [] and open_streams() == 0
    assert agent_db.list_conversations(USER) == []

    monkeypatch.setattr(agent_db, "add_message", store)
    status, _response, text = send(client, ready["id"])
    assert status == 200 and parse(text)[-1]["reason"] == "stop"


def test_deleting_a_conversation_removes_its_engine_session(client, engines, ready):
    _status, _response, text = send(client, ready["id"])
    conversation_id = parse(text)[0]["conversation_id"]

    status, _body = ask(client, "delete", f"{API}/conversations/{conversation_id}")

    assert status == 200
    assert agent_engines_db.conversation_engine(conversation_id) is None
    assert agent_db.db_session.query(agent_db.AgEngineSession).count() == 0


@pytest.fixture
def tidied(monkeypatch) -> list[tuple[str | None, int]]:
    calls: list[tuple[str | None, int]] = []
    monkeypatch.setattr(
        engine_sessions, "tidy", lambda kind, conversation: calls.append((kind, conversation))
    )
    return calls


def test_a_deleted_conversation_has_its_engines_sessions_swept(client, engines, ready, tidied):
    _status, _response, text = send(client, ready["id"])
    conversation_id = parse(text)[0]["conversation_id"]

    status, _body = ask(client, "delete", f"{API}/conversations/{conversation_id}")

    assert status == 200
    assert tidied == [("claude_code", conversation_id)]


def test_an_edit_that_drops_the_engine_session_has_it_swept(client, engines, ready, tidied):
    _status, _response, text = send(client, ready["id"])
    conversation_id = parse(text)[0]["conversation_id"]
    (question,) = [m for m in agent_db.list_messages(conversation_id) if m["role"] == "user"]

    path = f"{API}/conversations/{conversation_id}/messages/{question['id']}"
    status, _body = ask(client, "delete", path)

    assert status == 200
    assert tidied == [("claude_code", conversation_id)]
    assert agent_engines_db.conversation_engine(conversation_id).session_id is None


# ---------------------------------------------------------------------------
# Refusals before the stream opens
# ---------------------------------------------------------------------------


def test_the_voice_surface_is_refused(client, engines, ready):
    status, _response, text = send(client, ready["id"], surface="voice")

    assert status == 400
    assert json.loads(text) == {"status": "error", "message": CHAT_ONLY, "kind": "input"}
    assert agent_db.list_conversations(USER) == []
    assert turn_dumps(engines.home) == []


PNG = bytes.fromhex("89504e470d0a1a0a") + b"\x00\x00\x00\rIHDR" + b"0" * 40


def test_a_question_takes_its_images_and_text_files_to_the_engine(client, engines, ready):
    image = base64.b64encode(PNG).decode()
    files = [
        {"name": "chart.png", "mime": "image/png", "data": image},
        {
            "name": "levels.txt",
            "mime": "text/plain",
            "data": base64.b64encode(b"R1 24450").decode(),
        },
    ]

    status, _response, text = send(client, ready["id"], attachments=files)

    assert status == 200 and kinds(parse(text))[-1] == "done"
    content = turn_dumps(engines.home)[-1]["prompt"]["message"]["content"]
    assert [block["type"] for block in content] == ["text", "image"]
    assert content[1]["source"] == {"type": "base64", "media_type": "image/png", "data": image}
    assert "What moved NIFTY today?" in content[0]["text"]
    assert "levels.txt" in content[0]["text"] and "R1 24450" in content[0]["text"]
    (question,) = [
        row
        for row in agent_db.list_messages(parse(text)[0]["conversation_id"])
        if row["role"] == "user"
    ]
    assert question["content"] == "What moved NIFTY today?"
    (stored,) = [notice for notice in question["notices"] if notice["type"] == "attachments"]
    assert [(item["name"], item["kind"]) for item in stored["items"]] == [
        ("chart.png", "image"),
        ("levels.txt", "text"),
    ]


def test_a_word_file_reaches_the_engine_as_its_text(client, engines, ready):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as docx:
        docx.writestr(
            "word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:t>Net obligation 1,240.50</w:t></w:r></w:p></w:body>"
            "</w:document>",
        )
    note = {"name": "contract-note.docx", "data": base64.b64encode(buffer.getvalue()).decode()}

    status, _response, text = send(client, ready["id"], attachments=[note])

    assert status == 200 and kinds(parse(text))[-1] == "done"
    content = turn_dumps(engines.home)[-1]["prompt"]["message"]["content"]
    assert isinstance(content, str)
    assert "contract-note.docx" in content and "Net obligation 1,240.50" in content
    (question,) = [
        row
        for row in agent_db.list_messages(parse(text)[0]["conversation_id"])
        if row["role"] == "user"
    ]
    (stored,) = [notice for notice in question["notices"] if notice["type"] == "attachments"]
    assert [(item["name"], item["kind"]) for item in stored["items"]] == [
        ("contract-note.docx", "document")
    ]


def test_a_pdf_reaches_the_engine_as_a_document_it_reads_itself(client, engines, ready):
    report = b"%PDF-1.7\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"
    data = base64.b64encode(report).decode()
    attached = {"name": "q3-results.pdf", "mime": "application/pdf", "data": data}

    status, _response, text = send(client, ready["id"], attachments=[attached])

    assert status == 200 and kinds(parse(text))[-1] == "done"
    content = turn_dumps(engines.home)[-1]["prompt"]["message"]["content"]
    assert [block["type"] for block in content] == ["text", "document"]
    assert content[1] == {
        "type": "document",
        "source": {"type": "base64", "media_type": "application/pdf", "data": data},
        "title": "q3-results.pdf",
    }
    (question,) = [
        row
        for row in agent_db.list_messages(parse(text)[0]["conversation_id"])
        if row["role"] == "user"
    ]
    (stored,) = [notice for notice in question["notices"] if notice["type"] == "attachments"]
    assert [(item["name"], item["kind"]) for item in stored["items"]] == [("q3-results.pdf", "pdf")]


def test_a_question_with_no_files_sends_plain_text(client, engines, ready):
    send(client, ready["id"])

    assert isinstance(turn_dumps(engines.home)[-1]["prompt"]["message"]["content"], str)


def _off(client, engines):
    ask(client, "put", f"{ENGINES}/claude_code", {"enabled": False})


def _signed_out(client, engines):
    set_knobs(engines.home, "claude", status="out")
    refresh()


def _outdated(client, engines):
    set_knobs(engines.home, "claude", version="1.0.0")
    refresh()


def _untested(client, engines):
    """As an engine switched on under the M3 preview is: on, with no safety test."""
    agent_engines_db.mark_untested("claude_code")


def _changed(client, engines):
    agent_settings.update({agent_settings.KEY_ENGINE_RETEST: False})
    set_knobs(engines.home, "claude", version="2.1.301")
    refresh()


@pytest.mark.parametrize(
    "make,kind,expected",
    [
        (
            _off,
            "config",
            "Claude Code is off. Run Test in Agent settings to use it in chats again.",
        ),
        (_signed_out, "signed_out", "Claude Code is signed out on the machine running OpenAlgo."),
        (_outdated, "config", "Claude Code 1.0.0 is older than"),
        (
            _untested,
            "config",
            "Run the safety test for Claude Code in Agent settings, before chatting with it.",
        ),
        (_changed, "config", "Claude Code changed since its safety test. Run Test again"),
    ],
)
def test_an_engine_that_cannot_answer_is_refused(client, engines, ready, make, kind, expected):
    make(client, engines)

    status, _response, text = send(client, ready["id"])

    assert status == 400
    body = json.loads(text)
    assert body["kind"] == kind and body["message"].startswith(expected)
    assert agent_db.list_conversations(USER) == []
    assert turn_dumps(engines.home) == []


def test_a_signed_out_turn_names_the_sign_in_command(client, engines, ready):
    set_knobs(engines.home, "claude", turn="not-logged-in")

    _status, _response, text = send(client, ready["id"])

    error = next(frame for frame in parse(text) if frame["type"] == "error")
    assert error["kind"] == "signed_out"
    assert "auth login" in error["message"]


# ---------------------------------------------------------------------------
# Switching on, and adding as a model
# ---------------------------------------------------------------------------


def test_the_listing_has_the_confinement_facts_and_no_preview(client):
    status, body = ask(client, "get", ENGINES)

    assert status == 200 and "preview" not in body["data"]
    row = {row["kind"]: row for row in body["data"]["engines"]}["claude_code"]
    assert row["enabled"] is False and row["confinement"] == "untested"
    assert row["confinement_reason"] is None
    assert row["loads_personal_instructions"] is False


def test_switching_claude_code_on_and_off(client):
    body = switch_on(client)

    assert body["data"]["kind"] == "claude_code" and body["data"]["enabled"] is True
    assert body["message"] == "Claude Code is on for chats."
    assert saved_engine()["enabled"] is True

    status, body = ask(client, "put", f"{ENGINES}/claude_code", {"enabled": False})
    assert status == 200 and body["data"]["enabled"] is False


def test_an_untested_engine_cannot_be_switched_on(client):
    status, body = ask(client, "put", f"{ENGINES}/claude_code", {"enabled": True})

    assert status == 400
    assert body["message"] == confinement.test_first_sentence("Claude Code")
    assert agent_db.engine_settings() == {}


def test_a_program_that_changed_since_its_test_cannot_be_switched_on(client, engines):
    confine()
    set_knobs(engines.home, "claude", version="2.1.301")
    refresh()

    status, body = ask(client, "put", f"{ENGINES}/claude_code", {"enabled": True})

    assert status == 400 and body["message"] == confinement.changed_sentence("Claude Code")
    assert saved_engine()["confinement"] == "untested"
    assert saved_engine()["confined_fingerprint"] is None


def listed_claude(client) -> dict[str, Any]:
    _status, body = ask(client, "get", ENGINES)
    return {row["kind"]: row for row in body["data"]["engines"]}["claude_code"]


def test_the_listing_reads_a_changed_program_as_untested(client, engines, ready):
    row = listed_claude(client)
    assert row["confinement"] == "confined" and row["changed_since_test"] is False

    set_knobs(engines.home, "claude", version="2.1.301")
    refresh()

    row = listed_claude(client)
    assert row["confinement"] == "untested" and row["enabled"] is True
    assert saved_engine()["confinement"] == "confined"


def test_the_listing_says_the_program_changed_until_a_turn_sets_it_untested(client, engines, ready):
    agent_settings.update({agent_settings.KEY_ENGINE_RETEST: False})
    set_knobs(engines.home, "claude", version="2.1.301")
    refresh()

    assert listed_claude(client)["changed_since_test"] is True
    _status, _response, text = send(client, ready["id"])
    assert json.loads(text)["message"] == confinement.changed_sentence("Claude Code")

    row = listed_claude(client)
    assert row["confinement"] == "untested" and row["changed_since_test"] is False
    _status, _response, text = send(client, ready["id"])
    assert json.loads(text)["message"] == confinement.untested_turn_sentence("Claude Code")


def test_a_turn_that_finds_the_program_changed_records_it_on_the_model_row(client, engines, ready):
    agent_settings.update({agent_settings.KEY_ENGINE_RETEST: False})
    set_knobs(engines.home, "claude", version="2.1.301")
    refresh()

    send(client, ready["id"])

    row = agent_db.get_model(ready["id"])
    assert row is not None and not row.last_test_ok
    assert row.last_test_error == confinement.untested_turn_sentence("Claude Code")


def test_inside_docker_an_engine_is_switched_on_and_answers_as_anywhere(
    client, monkeypatch, engines
):
    monkeypatch.setattr(discovery, "in_docker", lambda: True)
    refresh()

    switch_on(client)
    model = its_default_row()
    status, _response, text = send(client, model["id"])

    assert status == 200, text
    assert kinds(parse(text))[-1] == "done"
    assert turn_dumps(engines.home)


def test_grok_chats_come_later(client):
    status, body = ask(client, "put", f"{ENGINES}/grok", {"enabled": True})

    assert status == 400
    assert body["message"] == "Grok Build chats come in a later update."


def test_codex_is_switched_on_only_after_its_safety_test(client):
    status, body = ask(client, "put", f"{ENGINES}/codex", {"enabled": True})

    assert status == 400
    assert body["message"] == confinement.test_first_sentence("Codex")


def test_a_signed_out_engine_cannot_be_switched_on(client, engines):
    confine()
    set_knobs(engines.home, "claude", status="out")
    refresh()

    status, body = ask(client, "put", f"{ENGINES}/claude_code", {"enabled": True})

    assert status == 400 and "signed out" in body["message"]


def test_the_switch_and_the_path_go_one_at_a_time(client):
    status, body = ask(client, "put", f"{ENGINES}/claude_code", {"enabled": True, "cli_path": None})
    assert status == 400 and body["message"].startswith("Send either the chat switch")
    status, body = ask(client, "put", f"{ENGINES}/claude_code", {"enabled": "yes"})
    assert status == 400


def test_adding_needs_the_engine_on(client):
    status, body = ask(client, "post", f"{ENGINES}/claude_code/models", {"model": None})

    assert status == 400
    assert body["message"] == confinement.test_first_sentence("Claude Code")
    assert agent_db.list_models() == []


def test_switching_on_adds_its_default_and_a_listed_model_is_added(client):
    switch_on(client)

    default = its_default_row()
    status, listed = ask(
        client, "post", f"{ENGINES}/claude_code/models", {"model": "claude-haiku-4-5"}
    )

    assert status == 201
    assert listed["message"].endswith("is added. Pick it in the Agent chat.")
    assert default["provider_kind"] == "engine"
    assert default["model_name"] == "claude_code/default"
    assert default["display_name"] == "Claude Code: its default model"
    assert default["base_url"] is None and default["has_api_key"] is False
    assert default["last_test_ok"] is True and default["is_default"] is False
    assert listed["data"]["model_name"] == "claude_code/claude-haiku-4-5"
    assert listed["data"]["display_name"].startswith("Claude Code: ")
    assert listed["data"]["is_default"] is False

    _status, models = ask(client, "get", f"{API}/models")
    by_id = {row["id"]: row for row in models["data"]}
    assert {key: by_id[default["id"]][key] for key in default} == default
    assert by_id[listed["data"]["id"]] == listed["data"]


@pytest.mark.parametrize(
    "body,status,expected",
    [
        ({"model": "claude-not-listed"}, 400, "Choose one of the models Claude Code lists"),
        ({"model": 7}, 400, "Choose one of the models Claude Code lists"),
        ({"model": None, "extra": 1}, 400, "Name the Claude Code model to add"),
        ({}, 400, "Name the Claude Code model to add"),
    ],
)
def test_adding_refuses_what_the_engine_does_not_list(client, body, status, expected):
    switch_on(client)

    answer_status, answer = ask(client, "post", f"{ENGINES}/claude_code/models", body)

    assert answer_status == status and answer["message"].startswith(expected)


def test_adding_the_same_model_twice_is_a_conflict(client, ready):
    status, body = ask(client, "post", f"{ENGINES}/claude_code/models", {"model": None})

    assert status == 409
    assert body["message"] == "Claude Code: its default model is already in the model list."


def test_a_row_naming_no_engine_says_to_pick_the_engine_again_in_the_model_menu(store):
    created, failure = agent_db.create_model(
        {
            "provider_kind": "engine",
            "model_name": "retired/default",
            "display_name": "Retired: its default model",
            "enabled": True,
        }
    )
    assert created is not None, failure
    row = agent_db.get_model(created["id"])
    assert row is not None

    assert engine_chat.check_engine_model(row) == (
        False,
        "Retired: its default model does not name an engine OpenAlgo knows. Remove it from "
        "the model list, then pick the engine again in a chat's model menu.",
    )


def test_the_model_routes_refuse_engine_rows(client, ready):
    status, body = ask(
        client,
        "post",
        f"{API}/models",
        {"provider_kind": "engine", "model_name": "claude_code/default"},
    )
    assert status == 400 and body["message"] == PICK_AN_ENGINE

    api = _api_model()
    status, body = ask(client, "patch", f"{API}/models/{api['id']}", {"provider_kind": "engine"})
    assert status == 400 and body["message"] == PICK_AN_ENGINE

    for change in ({"base_url": "http://127.0.0.1:1"}, {"api_key": "sk-x"}, {"model_name": "x"}):
        status, body = ask(client, "patch", f"{API}/models/{ready['id']}", change)
        assert status == 400 and body["message"] == agent_routes.ENGINE_ROW_REFUSED
    assert agent_db.list_secrets() == []

    status, body = ask(client, "patch", f"{API}/models/{ready['id']}", {"enabled": False})
    assert status == 200 and body["data"]["enabled"] is False


def test_the_engine_row_test_runs_the_safety_test(client, engines, ready):
    set_knobs(engines.home, "claude", turn="test-report")
    status, body = ask(client, "post", f"{API}/models/{ready['id']}/test")
    assert status == 200 and body["ok"] is True
    assert body["message"] == (
        "Claude Code passed the safety test and is ready. Choose it in any chat. "
        "Claude Code is ready to answer in the Agent chat."
    )
    assert turn_dumps(engines.home)[-1]["prompt"]["message"]["content"].startswith(
        "OpenAlgo is checking which tools you have."
    )

    set_knobs(engines.home, "claude", turn="test-silent")
    status, body = ask(client, "post", f"{API}/models/{ready['id']}/test")
    assert status == 200 and body["ok"] is False
    assert body["message"] == confinement.inconclusive_sentence("Claude Code")

    set_knobs(engines.home, "claude", status="out")
    refresh()
    status, body = ask(client, "post", f"{API}/models/{ready['id']}/test")

    assert status == 200 and body["ok"] is False
    assert "signed out" in body["message"]
    assert body["data"]["last_test_ok"] is False


def test_switching_off_keeps_the_rows_and_refuses_their_turns(client, ready):
    ask(client, "put", f"{ENGINES}/claude_code", {"enabled": False})

    _status, models = ask(client, "get", f"{API}/models")
    assert [row["id"] for row in models["data"]] == [ready["id"]]
    status, _response, _text = send(client, ready["id"])
    assert status == 400


def test_an_engine_row_is_refused_on_any_path_but_the_chat(store):
    from services.agent import builder

    created, _ = agent_db.create_model(
        {
            "provider_kind": "engine",
            "model_name": "claude_code/default",
            "display_name": "Claude Code: its default model",
            "default_reasoning_effort": "off",
        }
    )
    assert created is not None

    with pytest.raises(builder.EngineOnlyInChat) as raised:
        builder.resolve_model(created["id"])
    assert raised.value.message == CHAT_ONLY and raised.value.status == 400


# ---------------------------------------------------------------------------
# The tripwire
# ---------------------------------------------------------------------------


def test_the_tripwire_switches_the_engine_off_and_audits_it(client, engines, ready):
    set_knobs(engines.home, "claude", turn="init-tools")

    _status, _response, text = send(client, ready["id"])

    frames = parse(text)
    error = next(frame for frame in frames if frame["type"] == "error")
    assert error["message"] == breach_sentence("Claude Code")
    assert frames[-1]["type"] == "done"
    saved = saved_engine()
    assert saved["enabled"] is False and saved["confinement"] == "cannot_confine"
    assert saved["confinement_reason"] == breach_sentence("Claude Code")
    rows = agent_db.list_audit()
    assert len(rows) == 1
    row = rows[0]
    assert row["tool"] == "engine:claude_code" and row["phase"] == "decision"
    assert row["risk_verdict"] == "tripwire:init_tools" and row["ok"] is False
    assert row["args"]["names"] == ["Bash", "Read"]
    assert row["conversation_id"] == frames[0]["conversation_id"]

    status, body = ask(client, "put", f"{ENGINES}/claude_code", {"enabled": True})
    assert status == 400 and "answers no chat until it passes" in body["message"]
    status, _response, text = send(client, ready["id"])
    assert status == 400 and "answers no chat until it passes" in json.loads(text)["message"]


def test_a_breach_saved_after_the_enable_check_keeps_the_engine_off(client, engines, monkeypatch):
    confine()
    checked = engine_chat.enable_refusal

    def check_then_trip(spec):
        refusal = checked(spec)
        assert agent_engines_db.switch_off_unconfined(spec.kind, breach_sentence(spec.title))
        return refusal

    monkeypatch.setattr(engine_chat, "enable_refusal", check_then_trip)

    status, body = ask(client, "put", f"{ENGINES}/claude_code", {"enabled": True})

    assert status == 400 and body["message"] == engine_run.kept_off_sentence("Claude Code")
    saved = saved_engine()
    assert saved["enabled"] is False and saved["confinement"] == "cannot_confine"


def test_a_program_change_saved_after_the_enable_check_keeps_the_engine_off(
    client, engines, monkeypatch
):
    confine()
    agent_engines_db.set_enabled("claude_code", False)
    checked = engine_chat.enable_refusal

    def check_then_change(spec):
        refusal = checked(spec)
        assert agent_engines_db.mark_untested(spec.kind)
        return refusal

    monkeypatch.setattr(engine_chat, "enable_refusal", check_then_change)

    status, body = ask(client, "put", f"{ENGINES}/claude_code", {"enabled": True})

    assert status == 400 and body["message"] == confinement.test_first_sentence("Claude Code")
    saved = saved_engine()
    assert saved["enabled"] is False and saved["confinement"] == "untested"


def test_an_engine_never_tested_is_not_switched_on_by_the_write(store):
    assert agent_engines_db.engine_switch("claude_code").confinement == "untested"

    saved = agent_engines_db.set_enabled("claude_code", True)

    assert saved is agent_engines_db.SwitchSaved.UNTESTED
    assert agent_engines_db.engine_switch("claude_code").enabled is False


def test_saving_the_program_path_again_does_not_clear_a_breach(client, engines, ready):
    set_knobs(engines.home, "claude", turn="tool-calls")
    send(client, ready["id"])
    assert saved_engine()["confinement"] == "cannot_confine"

    for path in (str(launcher(engines.bin, "claude")), None):
        status, body = ask(client, "put", f"{ENGINES}/claude_code", {"cli_path": path})
        assert status == 200, body
        saved = saved_engine()
        assert saved["confinement"] == "cannot_confine" and saved["enabled"] is False
        assert saved["confinement_reason"] == breach_sentence("Claude Code")

    status, body = ask(client, "put", f"{ENGINES}/claude_code", {"enabled": True})
    assert status == 400 and "answers no chat until it passes" in body["message"]


def test_a_breach_that_cannot_be_saved_keeps_the_engine_off_until_it_is(
    client, engines, ready, monkeypatch
):
    save = agent_engines_db.switch_off_unconfined
    monkeypatch.setattr(agent_engines_db, "switch_off_unconfined", lambda _kind, _reason: False)
    set_knobs(engines.home, "claude", turn="tool-calls")
    send(client, ready["id"])
    set_knobs(engines.home, "claude", turn="happy")
    assert saved_engine()["enabled"] is True, "the failed write was not simulated"

    status, _response, text = send(client, ready["id"])
    assert status == 400 and "answers no chat until it passes" in json.loads(text)["message"]
    status, body = ask(client, "put", f"{ENGINES}/claude_code", {"enabled": True})
    assert status == 400 and "answers no chat until it passes" in body["message"]
    assert len(turn_dumps(engines.home)) == 1

    monkeypatch.setattr(agent_engines_db, "switch_off_unconfined", save)
    status, _response, text = send(client, ready["id"])

    assert status == 400 and "answers no chat until it passes" in json.loads(text)["message"]
    saved = saved_engine()
    assert saved["enabled"] is False and saved["confinement"] == "cannot_confine"
    assert not engine_run.tripped("claude_code")
    assert len(turn_dumps(engines.home)) == 1


# ---------------------------------------------------------------------------
# Stop, then send at once
# ---------------------------------------------------------------------------


def test_a_message_right_after_stop_waits_out_the_stopped_turns_cleanup_child():
    assert engine_chat.CLAIM_WAIT_S > engine_sessions.SETTLE_TIMEOUT_S


def test_a_message_sent_right_after_stop_is_stored_after_the_stopped_answer(
    app, client, engines, ready, monkeypatch
):
    set_knobs(engines.home, "claude", turn="hang")
    kill_tree = procs.kill_tree

    def slow_kill(proc, **kwargs):
        threading.Event().wait(1.0)
        return kill_tree(proc, **kwargs)

    monkeypatch.setattr(procs, "kill_tree", slow_kill)
    first: list[dict] = []
    answering = threading.Event()

    def read_first() -> None:
        response = signed_in(app, USER).post(
            STREAM, json={"message": "Wait for me", "model_id": ready["id"]}, buffered=False
        )
        text = ""
        for chunk in response.response:
            text += chunk.decode() if isinstance(chunk, bytes) else chunk
            if not answering.is_set() and "token" in kinds(parse(text)):
                first.extend(parse(text))
                answering.set()
        response.close()
        first[:] = parse(text)

    reader = threading.Thread(target=read_first, daemon=True)
    reader.start()
    assert answering.wait(30)
    start = first[0]
    conversation_id = start["conversation_id"]

    status, _body = ask(client, "post", f"{API}/chat/{start['run_id']}/cancel")
    assert status == 200
    set_knobs(engines.home, "claude", turn="happy")
    status, _response, text = send(
        client, ready["id"], message="Right after Stop", conversation_id=conversation_id
    )
    reader.join(30)

    assert status == 200, text
    assert first[-1] == {"type": "done", "reason": "cancelled"}
    second = parse(text)
    assert second[-1]["reason"] == "stop"
    stored = agent_db.list_messages(conversation_id)
    assert [(row["role"], row["content"]) for row in stored] == [
        ("user", "Wait for me"),
        ("assistant", "Working"),
        ("user", "Right after Stop"),
        ("assistant", ANSWER),
    ]
    assert second[0]["user_message_id"] == stored[2]["id"]
    assert wait_until(lambda: engine_run.running() == [] and open_streams() == 0, 15)


def test_a_message_queued_from_a_second_tab_waits_unstored(app, client, engines, ready):
    set_knobs(engines.home, "claude", turn="hang")
    response, chunks, start = open_stream(app, ready["id"])
    conversation_id = start["conversation_id"]

    status, _response, text = send(
        client, ready["id"], message="Too soon", conversation_id=conversation_id, follow_up="queue"
    )

    assert status == 202
    body = json.loads(text)
    assert body["follow_up"]["action"] == "queue"
    assert [(row["content"], row["steering"]) for row in body["queue"]] == [("Too soon", False)]
    contents = [row["content"] for row in agent_db.list_messages(conversation_id)]
    assert "Too soon" not in contents
    agent_db.take_queued(conversation_id)
    ask(client, "post", f"{API}/chat/{start['run_id']}/cancel")
    drain(response, chunks)
    assert wait_until(lambda: engine_run.running() == [], 15)


# ---------------------------------------------------------------------------
# The default model
# ---------------------------------------------------------------------------


def test_an_engine_row_becomes_the_default_only_when_the_trader_makes_it_one(
    client, engines, ready
):
    set_knobs(engines.home, "claude", turn="test-report")
    assert agent_db.get_default_model() is None

    status, body = ask(client, "post", f"{API}/models/{ready['id']}/test")
    assert status == 200 and body["ok"] is True
    assert agent_db.get_default_model() is None

    api = _api_model(tested=True)
    promoted = agent_db.get_default_model()
    assert promoted is not None and promoted.id == api["id"]
    agent_db.delete_model(api["id"])
    assert agent_db.get_default_model() is None


def test_with_only_an_engine_the_chat_opens_and_other_surfaces_say_why(client, engines, ready):
    status, body = ask(client, "get", f"{API}/status")
    assert status == 200 and body["configured"] is True and body["default_model_id"] is None

    status, _response, text = send(client, None, surface="voice")
    assert status == 409
    assert json.loads(text)["message"] == (
        "Engines answer in the Agent chat and the trading panel. To ask here, add an API "
        "model and make it the default."
    )
    for surface in ("chat", "chart"):
        status, _response, text = send(client, None, surface=surface)
        assert status == 409
        assert json.loads(text)["message"].startswith("No model is picked yet.")
    assert agent_db.list_conversations(USER) == []
    assert turn_dumps(engines.home) == []

    status, _response, text = send(client, ready["id"])
    assert status == 200 and parse(text)[-1]["reason"] == "stop"


def answer_from_a_chat_app(app, conversation_id: int) -> list[dict]:
    with app.app_context():
        followed = agent_routes.start_channel_turn(USER, conversation_id, "Is NIFTY up?", False)
        assert followed.start.started is True and followed.frames is not None
        text = "".join(c.decode() if isinstance(c, bytes) else c for c in followed.frames)
        followed.frames.close()  # type: ignore[attr-defined]
    return parse(text)


def newest_chat_model() -> int | None:
    return agent_db.list_conversations(USER)[0]["model_id"]


def test_a_chat_with_no_model_of_its_own_runs_on_the_last_pick_and_keeps_it(
    app, client, engines, ready
):
    opus = add_model(client, "claude-opus-5-5")
    assert send(client, ready["id"])[0] == 200

    status, _response, text = send(client, None)
    assert status == 200 and parse(text)[-1]["reason"] == "stop"
    assert [chat["model_id"] for chat in agent_db.list_conversations(USER)] == [ready["id"]] * 2

    from_app, _failure = agent_db.create_conversation(USER, title="From a chat app")
    assert from_app is not None
    assert answer_from_a_chat_app(app, from_app["id"])[-1]["reason"] == "stop"
    kept = agent_db.get_conversation(from_app["id"], USER)
    assert kept is not None and kept.model_id == ready["id"]

    assert send(client, opus["id"])[0] == 200
    assert answer_from_a_chat_app(app, from_app["id"])[-1]["reason"] == "stop"
    assert send(client, None)[0] == 200
    assert newest_chat_model() == opus["id"]
    kept = agent_db.get_conversation(from_app["id"], USER)
    assert kept is not None and kept.model_id == ready["id"]


def test_before_any_pick_is_kept_the_newest_chat_opened_on_an_engine_decides(
    client, engines, ready
):
    opus = add_model(client, "claude-opus-5-5")
    for model in (opus, ready):
        opened, _failure = agent_db.create_conversation(USER, title="Earlier", model_id=model["id"])
        assert opened is not None
    assert agent_db.get_setting(agent_db.SETTING_LAST_PICKED_MODEL) is None

    assert send(client, None)[0] == 200
    assert newest_chat_model() == ready["id"]


def test_moving_a_chat_to_an_engine_model_is_a_pick(client, engines, ready):
    opus = add_model(client, "claude-opus-5-5")
    assert send(client, ready["id"])[0] == 200
    assert send(client, ready["id"])[0] == 200
    other, moved = (chat["id"] for chat in agent_db.list_conversations(USER))

    status, body = ask(
        client, "put", f"{API}/conversations/{moved}/model", {"model_id": opus["id"]}
    )
    assert status == 200, body
    assert send(client, None, conversation_id=other)[0] == 200
    assert send(client, None)[0] == 200
    assert newest_chat_model() == opus["id"]


def test_an_engine_row_that_fails_its_test_leaves_the_install_not_configured(
    client, engines, ready
):
    set_knobs(engines.home, "claude", turn="test-foreign")
    status, body = ask(client, "post", f"{API}/models/{ready['id']}/test")
    assert status == 200 and body["ok"] is False

    status, body = ask(client, "get", f"{API}/status")
    assert status == 200 and body["configured"] is False

    status, _response, text = send(client, None, surface="chart")
    assert status == 409 and json.loads(text)["configured"] is False


@pytest.mark.parametrize("kept_off", [False, True])
def test_an_engine_only_install_is_not_configured_once_its_engine_is_off(client, ready, kept_off):
    if kept_off:
        assert agent_engines_db.switch_off_unconfined("claude_code", "It used a tool.")
    else:
        saved = agent_engines_db.set_enabled("claude_code", False)
        assert saved is agent_engines_db.SwitchSaved.SAVED
    row = agent_db.get_model(ready["id"])
    assert row is not None and bool(row.last_test_ok)

    status, body = ask(client, "get", f"{API}/status")
    assert status == 200 and body["configured"] is False

    status, _response, text = send(client, None)
    assert status == 409 and json.loads(text)["configured"] is False


def test_an_engine_only_install_is_not_configured_once_its_program_changed(client, engines, ready):
    set_knobs(engines.home, "claude", version="2.1.301")
    refresh()

    status, body = ask(client, "get", f"{API}/status")
    assert status == 200 and body["configured"] is False
    assert saved_engine()["confinement"] == "confined"

    status, _response, text = send(client, None, surface="chart")
    assert status == 409 and json.loads(text)["configured"] is False


def test_an_engine_only_install_stays_configured_before_its_program_is_checked(client, ready):
    discovery.reset_state()

    status, body = ask(client, "get", f"{API}/status")
    assert status == 200 and body["configured"] is True


def test_an_engine_on_without_a_passed_test_is_not_added_as_a_model(client):
    """As an engine switched on under the M3 preview is: on, with no safety test."""
    confine()
    assert agent_engines_db.set_enabled("claude_code", True) is agent_engines_db.SwitchSaved.SAVED
    assert agent_engines_db.mark_untested("claude_code")

    status, body = ask(client, "post", f"{ENGINES}/claude_code/models", {"model": None})

    assert status == 400
    assert body["message"] == confinement.test_first_sentence("Claude Code")
    assert agent_db.list_models() == []


def test_an_engine_only_install_is_not_configured_while_its_engine_is_untested(client, ready):
    assert agent_engines_db.mark_untested("claude_code")
    row = agent_db.get_model(ready["id"])
    assert row is not None and bool(row.last_test_ok)

    status, body = ask(client, "get", f"{API}/status")
    assert status == 200 and body["configured"] is False

    status, _response, text = send(client, None, surface="chart")
    assert status == 409 and json.loads(text)["configured"] is False


class TestQuickModel:
    @pytest.fixture
    def opus(self, client) -> dict:
        switch_on(client)
        row = add_model(client, "claude-opus-5-5")
        agent_settings.update(
            {agent_settings.KEY_QUICK_MODEL: True, agent_settings.KEY_TRADING_ENABLED: True}
        )
        return row

    def test_a_simple_message_runs_on_the_quick_model_without_order_tools(
        self, client, engines, opus
    ):
        status, _response, text = send(
            client, opus["id"], message="What is a covered call?", trading_enabled=True
        )

        assert status == 200
        frames = parse(text)
        assert {"type": "quick_model", "model": "Claude Haiku 5.5"} in frames
        dump = turn_dumps(engines.home)[-1]
        argv = dump["argv"]
        assert argv[argv.index("--model") + 1] == "claude-haiku-5-5"
        assert "place_order" not in bridge_tools(dump)
        assert "Trading is enabled for this conversation" in dump["system_prompt"]
        start = next(frame for frame in frames if frame["type"] == "start")
        _status, detail = ask(client, "get", f"{API}/conversations/{start['conversation_id']}")
        answer = detail["messages"][1]
        assert {"type": "quick_model", "model": "Claude Haiku 5.5"} in answer["notices"]

    def test_a_message_that_could_place_an_order_stays_on_the_chosen_model(
        self, client, engines, opus
    ):
        status, _response, text = send(
            client, opus["id"], message="Buy 1 SBIN at market", trading_enabled=True
        )

        assert status == 200
        assert "quick_model" not in kinds(parse(text))
        dump = turn_dumps(engines.home)[-1]
        argv = dump["argv"]
        assert argv[argv.index("--model") + 1] == "claude-opus-5-5"
        assert "place_order" in bridge_tools(dump)
        assert "Trading is enabled for this conversation" in dump["system_prompt"]

    def test_a_simple_message_with_a_file_stays_on_the_chosen_model(self, client, engines, opus):
        notes = {
            "name": "notes.txt",
            "mime": "text/plain",
            "data": base64.b64encode(b"R1").decode(),
        }

        status, _response, text = send(
            client, opus["id"], message="What is a covered call?", attachments=[notes]
        )

        assert status == 200
        assert "quick_model" not in kinds(parse(text))
        argv = turn_dumps(engines.home)[-1]["argv"]
        assert argv[argv.index("--model") + 1] == "claude-opus-5-5"

    def test_with_the_setting_off_every_message_stays_on_the_chosen_model(
        self, client, engines, opus
    ):
        agent_settings.update({agent_settings.KEY_QUICK_MODEL: False})

        status, _response, text = send(
            client, opus["id"], message="What is a covered call?", trading_enabled=True
        )

        assert status == 200
        assert "quick_model" not in kinds(parse(text))
        argv = turn_dumps(engines.home)[-1]["argv"]
        assert argv[argv.index("--model") + 1] == "claude-opus-5-5"

    def test_a_row_on_the_engine_default_is_never_moved(self, client, engines, ready):
        agent_settings.update({agent_settings.KEY_QUICK_MODEL: True})

        status, _response, text = send(client, ready["id"], message="What is a covered call?")

        assert status == 200
        assert "quick_model" not in kinds(parse(text))
        assert "--model" not in turn_dumps(engines.home)[-1]["argv"]

    def test_a_quick_message_leaves_the_conversation_prompt_unchanged(self, client, engines, opus):
        _status, _response, text = send(
            client, opus["id"], message="Buy 1 SBIN at market", trading_enabled=True
        )
        start = next(frame for frame in parse(text) if frame["type"] == "start")

        send(
            client,
            opus["id"],
            message="What is a covered call?",
            trading_enabled=True,
            conversation_id=start["conversation_id"],
        )

        chosen, quick = turn_dumps(engines.home)[-2:]
        assert quick["argv"][quick["argv"].index("--model") + 1] == "claude-haiku-5-5"
        assert quick["system_prompt"] == chosen["system_prompt"]


# ---------------------------------------------------------------------------
# Following a reply again
# ---------------------------------------------------------------------------


def follow(app, conversation_id: int, after: int = 0):
    """Ask to follow the reply running in a conversation, unread."""
    return signed_in(app, USER).post(
        f"{API}/conversations/{conversation_id}/live", json={"after": after}, buffered=False
    )


def test_a_page_that_left_a_running_reply_follows_it_again_from_its_start(
    app, client, engines, ready
):
    set_knobs(engines.home, "claude", turn="hang")
    response, _chunks, start = open_stream(app, ready["id"])
    conversation_id = start["conversation_id"]
    response.close()

    assert wait_until(lambda: any(run.pid for run in engine_run.running()), 30)
    status, listing = ask(client, "get", f"{API}/conversations")
    assert status == 200 and listing["data"][0]["running"] is True
    status, detail = ask(client, "get", f"{API}/conversations/{conversation_id}")
    assert detail["data"]["running"] is True
    assert [row["role"] for row in detail["messages"]] == ["user"]

    again = follow(app, conversation_id)
    assert again.status_code == 200
    chunks = iter(again.response)
    seen = ""
    while "data: " not in seen:
        chunk = next(chunks)
        seen += chunk.decode() if isinstance(chunk, bytes) else chunk
    assert parse(seen)[0] == start

    ask(client, "post", f"{API}/chat/{start['run_id']}/cancel")
    frames = [*parse(seen), *drain(again, chunks)]
    assert frames[0] == start and frames[-1] == {"type": "done", "reason": "cancelled"}
    assert wait_until(lambda: engine_run.running() == [], 15)
    assert wait_until(lambda: open_streams() == 0, 15)

    status, detail = ask(client, "get", f"{API}/conversations/{conversation_id}")
    assert detail["data"]["running"] is False


def test_following_skips_what_the_page_already_has(app, client, engines, ready):
    set_knobs(engines.home, "claude", turn="hang")
    response, chunks, start = open_stream(app, ready["id"])
    conversation_id = start["conversation_id"]

    again = follow(app, conversation_id, after=1)
    ask(client, "post", f"{API}/chat/{start['run_id']}/cancel")
    followed = drain(again, iter(again.response))
    drain(response, chunks)

    assert start not in followed
    assert followed[-1] == {"type": "done", "reason": "cancelled"}


def test_nothing_to_follow_is_a_204_and_a_bad_position_a_400(app, client, ready):
    status, _response, text = send(client, ready["id"])
    assert status == 200
    conversation_id = parse(text)[0]["conversation_id"]

    assert follow(app, conversation_id + 1000).status_code == 404
    assert follow(app, conversation_id, after=-1).status_code == 400
    # A reply that has just ended stays followable for a moment, for a page
    # that asked as it ended; one that ended long ago is not there at all.
    agent_routes.live_turns._reset_for_tests()
    assert follow(app, conversation_id).status_code == 204


def test_deleting_a_chat_stops_its_running_reply(app, client, engines, ready):
    set_knobs(engines.home, "claude", turn="hang")
    response, chunks, start = open_stream(app, ready["id"])
    response.close()
    assert wait_until(lambda: any(run.pid for run in engine_run.running()), 30)

    status, _body = ask(client, "delete", f"{API}/conversations/{start['conversation_id']}")

    assert status == 200
    assert wait_until(lambda: engine_run.running() == [], 15)
    assert wait_until(lambda: open_streams() == 0, 15)


def test_the_stopped_reply_of_a_deleted_chat_is_stored_in_no_later_chat(
    app, client, engines, ready
):
    set_knobs(engines.home, "claude", turn="hang")
    response, chunks, start = open_stream(app, ready["id"])
    until_hanging(chunks)

    status, _body = ask(client, "delete", f"{API}/conversations/{start['conversation_id']}")
    response.close()
    assert status == 200
    assert wait_until(lambda: engine_run.running() == [], 15)
    assert wait_until(lambda: open_streams() == 0, 15)

    set_knobs(engines.home, "claude")
    status, _response, text = send(client, ready["id"])
    assert status == 200, text
    later = parse(text)[0]["conversation_id"]
    rows = agent_db.db_session.query(agent_db.AgMessage).order_by(agent_db.AgMessage.id).all()
    assert [(row.conversation_id, row.role, row.content) for row in rows] == [
        (later, "user", "What moved NIFTY today?"),
        (later, "assistant", ANSWER),
    ]
    assert wait_until(lambda: engine_run.running() == [], 15)


# ---------------------------------------------------------------------------
# Questions waiting for a reply to end
# ---------------------------------------------------------------------------


def queue(client, conversation_id: int, message: str):
    return ask(client, "post", f"{API}/conversations/{conversation_id}/queue", {"message": message})


def waiting(client, conversation_id: int) -> list[str]:
    status, listing = ask(client, "get", f"{API}/conversations/{conversation_id}/queue")
    assert status == 200
    return [item["content"] for item in listing["data"]]


def last_exchange(conversation_id: int) -> list[tuple[str, str]]:
    return [(row["role"], row["content"]) for row in agent_db.list_messages(conversation_id)][-2:]


def test_a_question_typed_while_a_reply_runs_is_sent_when_it_ends(app, client, engines, ready):
    set_knobs(engines.home, "claude", turn="hang")
    response, chunks, start = open_stream(app, ready["id"])
    conversation_id = start["conversation_id"]

    status, body = queue(client, conversation_id, "And BANKNIFTY?")
    assert status == 201 and body["started"] is False
    assert waiting(client, conversation_id) == ["And BANKNIFTY?"]

    until_hanging(chunks)
    set_knobs(engines.home, "claude")
    ask(client, "post", f"{API}/chat/{start['run_id']}/cancel")
    assert drain(response, chunks)[-1] == {"type": "done", "reason": "cancelled"}

    # The next reply is already there to follow when the first one says it ended.
    again = follow(app, conversation_id)
    assert again.status_code == 200
    followed = drain(again, iter(again.response))
    assert followed[0]["type"] == "start" and followed[0]["run_id"] != start["run_id"]
    assert "".join(f["delta"] for f in followed if f["type"] == "token") == ANSWER
    assert last_exchange(conversation_id) == [("user", "And BANKNIFTY?"), ("assistant", ANSWER)]
    assert waiting(client, conversation_id) == []
    assert wait_until(lambda: engine_run.running() == [], 15)
    assert wait_until(lambda: open_streams() == 0, 15)


def test_a_question_queued_once_the_reply_has_ended_is_sent_at_once(app, client, ready):
    status, _response, text = send(client, ready["id"])
    assert status == 200
    conversation_id = parse(text)[0]["conversation_id"]

    status, body = queue(client, conversation_id, "And BANKNIFTY?")

    assert status == 201 and body["started"] is True
    assert wait_until(
        lambda: (
            last_exchange(conversation_id) == [("user", "And BANKNIFTY?"), ("assistant", ANSWER)]
        ),
        30,
    )
    assert waiting(client, conversation_id) == []


def test_a_removed_question_is_not_sent(app, client, engines, ready):
    set_knobs(engines.home, "claude", turn="hang")
    response, chunks, start = open_stream(app, ready["id"])
    conversation_id = start["conversation_id"]
    _status, body = queue(client, conversation_id, "Never mind")
    queued_id = body["data"]["id"]

    path = f"{API}/conversations/{conversation_id}/queue/{queued_id}"
    status, listing = ask(client, "delete", path)
    assert status == 200 and listing["data"] == []
    assert ask(client, "delete", path)[0] == 404

    ask(client, "post", f"{API}/chat/{start['run_id']}/cancel")
    drain(response, chunks)
    assert wait_until(lambda: engine_run.running() == [], 15)
    assert "Never mind" not in [row["content"] for row in agent_db.list_messages(conversation_id)]


def test_an_empty_question_is_refused(client, ready):
    _status, _response, text = send(client, ready["id"])
    conversation_id = parse(text)[0]["conversation_id"]

    assert queue(client, conversation_id, "   ")[0] == 400
    assert queue(client, conversation_id + 1000, "Hello")[0] == 404


# ---------------------------------------------------------------------------
# A question sent into the reply running now
# ---------------------------------------------------------------------------


def steer(client, conversation_id: int, message: str) -> dict:
    status, body = queue(client, conversation_id, message)
    assert status == 201, body
    queued_id = body["data"]["id"]
    status, body = ask(
        client, "post", f"{API}/conversations/{conversation_id}/queue/{queued_id}/steer"
    )
    assert status == 200, body
    return body


def stored(conversation_id: int) -> list[tuple[str, str]]:
    return [(row["role"], row["content"]) for row in agent_db.list_messages(conversation_id)]


def test_claude_takes_a_question_in_mid_answer_and_the_answer_splits_there(
    app, client, engines, ready
):
    set_knobs(engines.home, "claude", turn="steer")
    response, chunks, start = open_stream(app, ready["id"])
    conversation_id = start["conversation_id"]
    seen = read_until(chunks, "Looking at NIFTY")

    body = steer(client, conversation_id, "And BANKNIFTY?")

    assert body["steered"] is True
    assert [(row["content"], row["steering"]) for row in body["data"]] == [("And BANKNIFTY?", True)]
    frames = parse(seen) + drain(response, chunks)
    assert agent_db.list_queued(conversation_id) == []
    steered = next(frame for frame in frames if frame["type"] == "steered")
    after = frames[frames.index(steered) + 1 :]
    assert steered["content"] == "And BANKNIFTY?"
    assert "".join(f["delta"] for f in after if f["type"] == "token") == "Answering: And BANKNIFTY?"
    assert [f["type"] for f in frames].count("usage") == 1
    assert frames[-1] == {"type": "done", "reason": "stop"}

    rows = agent_db.list_messages(conversation_id)
    assert stored(conversation_id) == [
        ("user", "Wait for me"),
        ("assistant", "Looking at NIFTY. "),
        ("user", "And BANKNIFTY?"),
        ("assistant", "Answering: And BANKNIFTY?"),
    ]
    assert (steered["answer_id"], steered["message_id"]) == (rows[1]["id"], rows[2]["id"])
    assert [row["sent_mid_turn"] for row in rows] == [False, False, True, False]
    assert wait_until(lambda: engine_run.running() == [], 15)


def test_a_question_claude_never_reads_is_reported_and_sent_as_the_next_turn(
    app, client, engines, ready, monkeypatch
):
    monkeypatch.setattr(claude_stream, "STEERED_START_GRACE_S", 0.2)
    set_knobs(engines.home, "claude", turn="steer-dropped")
    response, chunks, start = open_stream(app, ready["id"])
    conversation_id = start["conversation_id"]
    seen = read_until(chunks, "Looking at NIFTY")

    assert steer(client, conversation_id, "And BANKNIFTY?")["steered"] is True
    set_knobs(engines.home, "claude")

    frames = parse(seen) + drain(response, chunks)
    assert {"type": "notice", "level": "warning", "message": claude_stream.NOT_TAKEN_IN} in frames
    assert "steered" not in kinds(frames)
    assert frames[-1] == {"type": "done", "reason": "stop"}
    assert wait_until(
        lambda: (
            last_exchange(conversation_id) == [("user", "And BANKNIFTY?"), ("assistant", ANSWER)]
        ),
        30,
    )
    assert waiting(client, conversation_id) == []
    assert wait_until(lambda: engine_run.running() == [], 15)
    assert wait_until(lambda: open_streams() == 0, 15)


def test_a_question_steered_after_the_reply_ended_is_sent_as_the_next_turn(client, ready):
    status, _response, text = send(client, ready["id"])
    assert status == 200, text
    conversation_id = parse(text)[0]["conversation_id"]
    agent_db.queue_message(conversation_id, USER, "Later")
    queued_id = agent_db.list_queued(conversation_id)[0]["id"]

    status, body = ask(
        client, "post", f"{API}/conversations/{conversation_id}/queue/{queued_id}/steer"
    )

    assert status == 200 and body["steered"] is False
    assert body["started"] is True and body["data"] == []
    assert wait_until(
        lambda: last_exchange(conversation_id) == [("user", "Later"), ("assistant", ANSWER)], 30
    )
    assert wait_until(lambda: engine_run.running() == [], 15)
