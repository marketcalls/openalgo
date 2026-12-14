"""A chat holding only routine reports takes any model, and each turn there reads them.

A routine writes its report into the bot's chat outside any turn there, so the
report decides nothing about what the chat runs on: with engines only and no
default model, the bot's chat answers on the last pick and pins to it. A Code
routine's run chat, which holds only the run's opener, is the same. Every
kind of model reads the newest reports as information from the run, never as
words it said: an API model, an engine's first turn, and an engine's resumed
turn after a report written since. A chat with a real turn still refuses a
model of another kind, with the sentence that names why.

Every agent table lives in a temporary SQLite file; ``claude`` and ``codex`` are
the offline fakes in ``test/fixtures/engines``.
"""

from __future__ import annotations

import json
import threading
from collections import OrderedDict
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
import test_agent_routines as routine_tests
from agent_engines_harness import (
    agent_app,
    bound_marker_walk,
    confine,
    isolate,
    scratch_agent_db,
    signed_in,
    wait_until,
)
from test_agent_engines_chat import ENGINES, USER, ask, parse, pin, send, turn_dumps

import blueprints.agent as agent_routes
from database import agent_db, agent_engines_db
from limiter import limiter
from services.agent import live_turns, report_delivery, reports, routine_jobs, routines
from services.agent.engines import bridge_host, codex_stream, discovery
from services.agent.engines import chat as engine_chat
from services.agent.engines import run as engine_run
from services.agent.unattended import TurnStart
from utils import stream_registry

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away", "background_starts_not_spaced")

ENGINE_KINDS = ("claude_code", "codex")
REPORT = "NHPC closed above 85 on twice the usual volume."
LATER = "NHPC opened below 84; the breakout failed."
QUESTION = "Should I add to NHPC?"
TITLES = {"claude_code": "Claude Code", "codex": "Codex"}
RUNS_ON_API = "This conversation runs on API models. Start a new conversation to use Claude Code."


@pytest.fixture
def engines(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> Iterator[Any]:
    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    iso = isolate(monkeypatch, tmp_path, fakes=("claude", "codex"))
    bound_marker_walk(monkeypatch, tmp_path)
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "log"))
    monkeypatch.setattr(routines, "trading_day", lambda _day: True)
    monkeypatch.setattr(report_delivery, "deliver", lambda *_a, **_k: True)
    monkeypatch.setattr(codex_stream, "_given", OrderedDict())
    engine_run.reset_state()
    engine_chat.reset_state()
    stream_registry._reset_for_tests()
    bridge_host.stop()
    discovery.request_refresh()
    assert wait_until(lambda: not discovery.snapshot().refreshing, 60)
    yield iso
    engine_run.reset_state()
    engine_chat.reset_state()
    bridge_host.stop()
    discovery.reset_state()
    stream_registry._reset_for_tests()
    cleanup()


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, engines: Any) -> Any:
    monkeypatch.setattr(limiter, "enabled", False)
    monkeypatch.setattr(agent_routes, "_openalgo_api_key", lambda _username: "oa-test-key")
    return signed_in(agent_app(), USER)


def engine_model(client: Any, kind: str) -> dict[str, Any]:
    """``kind`` tested, on for chats and added as a model; never the default."""
    confine(kind)
    status, body = ask(client, "put", f"{ENGINES}/{kind}", {"enabled": True})
    assert status == 200, body
    status, body = ask(client, "post", f"{ENGINES}/{kind}/models", {"model": None})
    assert status == 201, body
    assert agent_db.get_default_model() is None
    return body["data"]


def last_pick(row: dict[str, Any]) -> None:
    agent_db.set_setting(agent_db.SETTING_LAST_PICKED_MODEL, str(row["id"]))


def report(text: str, at: str = "09:20") -> int:
    """A routine of the built-in bot due at ``at`` runs and reports ``text``; the chat it
    went to."""
    routine_id = routine_tests.made(
        user=USER, schedule={"kind": "daily", "at": at, "days": "12345"}
    )
    routines.run_due(routine_tests.Starter(), routine_tests.NOW)
    (run,) = agent_db.routine_runs(routine_id, USER, limit=1) or []
    reports.turn_ended(run["conversation_id"], USER, text)
    chat = agent_db.special_chat(USER, None, "main", "OpenAlgo")
    assert chat is not None
    assert [row["content"] for row in agent_db.list_messages(chat)][-1] == text
    return chat


def code_run_chat(printed: str) -> int:
    """A Code routine of the built-in bot runs and prints ``printed``; its run's chat."""
    source = f"print({printed!r})\n"
    values = routines.checked(
        {
            "name": "Desk",
            "task": "Print the close",
            "kind": "code",
            "code": source,
            "confirm_code": source,
            "schedule": routine_tests.WEEKDAYS_0920,
        },
        creating=True,
        now_utc=routine_tests.NOW - timedelta(days=3),
    )
    routine, failure = agent_db.create_routine(USER, None, values)
    assert routine is not None, failure
    agent_db.db_session.query(agent_db.AgRoutine).filter_by(id=routine["id"]).update(
        {"created_at": routine_tests.NOW - timedelta(days=3)}
    )
    agent_db.db_session.commit()
    routines.run_due(routine_tests.Starter(), routine_tests.NOW)
    (run,) = agent_db.routine_runs(int(routine["id"]), USER, limit=1) or []
    chat = run["conversation_id"]
    (opener,) = agent_db.list_messages(chat)
    assert (opener["role"], opener["origin"]) == ("user", agent_db.CODE_RUN_ORIGIN)
    assert printed in opener["content"]
    return int(chat)


def told_reports(chat: int) -> str:
    """The run information an API model's prompt carries for ``chat``."""
    section = reports.section(chat, USER)
    assert section is not None
    return section.body


def engine_prompt(home: Any, kind: str) -> tuple[str, str]:
    """The newest turn's system prompt and message, as the fake CLI received them."""
    if kind == "claude_code":
        dump = turn_dumps(home)[-1]
        return dump["system_prompt"], json.dumps(dump["prompt"])
    messages = rpc(home)
    (started,) = [m for m in messages if m.get("method") in ("thread/start", "thread/resume")][-1:]
    (turn,) = [m for m in messages if m.get("method") == "turn/start"][-1:]
    injected = [m for m in messages if m.get("method") == "thread/inject_items"]
    given = (
        injected[-1]["params"]["items"][0]["content"][0]["text"]
        if started["method"] == "thread/resume" and injected
        else started["params"].get("developerInstructions", "")
    )
    return given, json.dumps(turn["params"]["input"])


def rpc(home: Any) -> list[dict[str, Any]]:
    path = home / ".oa-fake" / "codex-rpc.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def resumed(home: Any, kind: str) -> bool:
    if kind == "claude_code":
        return "--resume" in turn_dumps(home)[-1]["argv"]
    starts = [m for m in rpc(home) if m.get("method") in ("thread/start", "thread/resume")]
    return starts[-1]["method"] == "thread/resume"


@pytest.mark.parametrize("kind", ENGINE_KINDS)
def test_a_chat_holding_only_a_report_answers_on_the_last_pick_and_pins_to_it(
    client: Any, engines: Any, kind: str
) -> None:
    row = engine_model(client, kind)
    last_pick(row)
    chat = report(REPORT)

    status, _response, text = send(client, None, message=QUESTION, conversation_id=chat)

    assert status == 200, text
    assert parse(text)[-1]["reason"] == "stop"
    assert pin(chat).engine_kind == kind
    kept = agent_db.get_conversation(chat, USER)
    assert kept is not None and kept.model_id == row["id"]


@pytest.mark.parametrize("kind", ENGINE_KINDS)
def test_the_reports_reach_the_first_engine_turn_as_information_from_the_run(
    client: Any, engines: Any, kind: str
) -> None:
    row = engine_model(client, kind)
    chat = report(REPORT)

    status, _response, text = send(client, row["id"], message=QUESTION, conversation_id=chat)

    assert status == 200, text
    system, message = engine_prompt(engines.home, kind)
    assert told_reports(chat) in system
    assert REPORT not in message
    assert QUESTION in message
    kept = agent_db.get_conversation(chat, USER)
    assert kept is not None and kept.model_id == row["id"]


@pytest.mark.parametrize("kind", ENGINE_KINDS)
def test_a_refused_first_turn_leaves_a_report_only_chat_on_no_model(
    client: Any, engines: Any, kind: str
) -> None:
    row = engine_model(client, kind)
    chat = report(REPORT)
    assert agent_engines_db.switch_off_unconfined(kind, "It failed its safety Test.")

    status, _response, text = send(client, row["id"], message=QUESTION, conversation_id=chat)

    assert status == 400, text
    assert json.loads(text)["kind"] == "config"
    kept = agent_db.get_conversation(chat, USER)
    assert kept is not None and kept.model_id is None
    assert agent_engines_db.conversation_engine(chat) is None
    assert turn_dumps(engines.home) == []


def test_an_api_model_a_report_only_chats_first_turn_names_becomes_its_own(
    client: Any, engines: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    api_answers(monkeypatch)
    api = api_model()
    chat = report(REPORT)

    status, _response, text = send(client, api, message=QUESTION, conversation_id=chat)

    assert status == 200, text
    kept = agent_db.get_conversation(chat, USER)
    assert kept is not None and kept.model_id == api


def test_an_api_first_turn_that_cannot_start_leaves_a_report_only_chat_on_no_model(
    client: Any, engines: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    def build_agent(_context: Any, **_kwargs: Any) -> object:
        raise agent_routes.builder.AgentBuildError("GPT test has no key.")

    monkeypatch.setattr(agent_routes.builder, "build_agent", build_agent)
    api = api_model()
    chat = report(REPORT)

    status, _response, text = send(client, api, message=QUESTION, conversation_id=chat)

    assert status == 409, text
    assert json.loads(text)["message"] == "GPT test has no key."
    kept = agent_db.get_conversation(chat, USER)
    assert kept is not None and kept.model_id is None


@pytest.mark.parametrize("kind", ENGINE_KINDS)
def test_a_report_written_after_an_engine_turn_reaches_the_next_one(
    client: Any, engines: Any, kind: str
) -> None:
    row = engine_model(client, kind)
    last_pick(row)
    chat = report(REPORT)
    assert send(client, None, message=QUESTION, conversation_id=chat)[0] == 200

    report(LATER, at="09:25")
    status, _response, text = send(client, None, message="And now?", conversation_id=chat)

    assert status == 200, text
    assert resumed(engines.home, kind)
    system, message = engine_prompt(engines.home, kind)
    assert told_reports(chat) in system
    assert LATER in system and REPORT in system
    assert LATER not in message


@pytest.mark.parametrize("kind", ENGINE_KINDS)
def test_a_reply_in_a_code_routines_run_chat_answers_on_the_last_pick(
    client: Any, engines: Any, kind: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(routine_jobs, "submit", lambda work, *args: work(*args))
    row = engine_model(client, kind)
    last_pick(row)
    chat = code_run_chat("NIFTY closed above 24000")

    status, _response, text = send(client, None, message="Why there?", conversation_id=chat)

    assert status == 200, text
    assert parse(text)[-1]["reason"] == "stop"
    assert pin(chat).engine_kind == kind


def test_an_ai_routines_run_chat_answered_on_api_models_still_refuses_an_engine(
    client: Any, engines: Any
) -> None:
    row = engine_model(client, "claude_code")
    last_pick(row)
    created, failure = agent_db.create_conversation(USER, title="Desk run", kind="run")
    assert created is not None, failure
    chat = int(created["id"])
    agent_db.add_message(
        chat, "user", "[Routine] Desk. Check my positions.", origin=routines.ORIGIN
    )
    agent_db.add_message(chat, "assistant", "All flat.")

    status, _response, text = send(client, None, message="And now?", conversation_id=chat)

    assert status == 409
    assert json.loads(text)["message"] == (
        "This conversation runs on API models. Start a new conversation to use Claude Code."
    )


def test_an_engine_turn_sent_while_an_ai_runs_answer_streams_is_refused(
    client: Any, engines: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    row = engine_model(client, "claude_code")
    api = api_model()
    assert agent_db.set_default_model(api) == (True, None)
    streaming, release = threading.Event(), threading.Event()

    def stream_run(*_a: Any, **_k: Any) -> Iterator[str]:
        yield 'data: {"type": "token", "delta": "Checking."}\n\n'
        streaming.set()
        release.wait(30)
        yield 'data: {"type": "done", "reason": "stop"}\n\n'

    monkeypatch.setattr(agent_routes.builder, "build_agent", lambda *_a, **_k: object())
    monkeypatch.setattr(agent_routes.agent_stream, "stream_run", stream_run)
    created, failure = agent_db.create_conversation(USER, title="Desk run", kind="run")
    assert created is not None, failure
    chat = int(created["id"])
    try:
        with client.application.app_context():
            started = agent_routes.start_unattended_turn(
                USER, chat, "[Routine] Desk. Check my positions.", {}, routines.ORIGIN
            )
        assert started == TurnStart(started=True)
        assert streaming.wait(30) and live_turns.busy(chat, USER)

        status, _response, text = send(client, row["id"], message=QUESTION, conversation_id=chat)
    finally:
        release.set()

    assert status == 409
    assert json.loads(text)["message"] == RUNS_ON_API
    assert wait_until(lambda: not live_turns.busy(chat, USER), 30)
    assert agent_engines_db.conversation_engine(chat) is None
    assert turn_dumps(engines.home) == []
    assert [m["role"] for m in agent_db.list_messages(chat)] == ["user", "assistant"]


def test_an_engine_turn_is_refused_while_an_api_answer_runs_in_the_chat(
    client: Any, engines: Any
) -> None:
    row = engine_model(client, "claude_code")
    chat = report(REPORT)
    running = live_turns.begin(chat, USER, keep_unwatched=True)
    try:
        status, _response, text = send(client, row["id"], message=QUESTION, conversation_id=chat)
    finally:
        running.mark_answered()
        running.finish()

    body = json.loads(text)
    assert status == 409
    assert (body["message"], body["kind"]) == (engine_run.BUSY, engine_chat.ERROR_KIND_BUSY)
    assert agent_engines_db.conversation_engine(chat) is None
    assert turn_dumps(engines.home) == []


def test_a_message_sent_while_the_engine_answer_is_stored_waits_for_it(
    client: Any, engines: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    row = engine_model(client, "claude_code")
    chat = report(REPORT)
    app = client.application
    storing, release, claimed = threading.Event(), threading.Event(), threading.Event()
    persist, claim = agent_routes._persist_turn, engine_run.claim_turn

    def held_persist(*args: Any) -> None:
        if not release.is_set():
            storing.set()
            release.wait(30)
        persist(*args)

    def noted_claim(request: Any, *args: Any, **kwargs: Any) -> Any:
        if "And now?" in request.message:
            claimed.set()
        return claim(request, *args, **kwargs)

    monkeypatch.setattr(agent_routes, "_persist_turn", held_persist)
    monkeypatch.setattr(engine_run, "claim_turn", noted_claim)
    replies: dict[str, tuple[int, Any, str]] = {}

    def ask_in(name: str, message: str) -> threading.Thread:
        def run() -> None:
            replies[name] = send(
                signed_in(app, USER), row["id"], message=message, conversation_id=chat
            )

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        return thread

    first = ask_in("first", QUESTION)
    try:
        assert storing.wait(60)
        assert live_turns.busy(chat, USER) and engine_run.holds(chat)
        second = ask_in("second", "And now?")
        claimed.wait(10)
    finally:
        release.set()
    first.join(60)
    second.join(60)

    assert claimed.is_set()
    assert replies["first"][0] == 200 and replies["second"][0] == 200, replies["second"][2]
    stored = agent_db.list_messages(chat)
    assert [m["role"] for m in stored] == ["assistant", "user", "assistant", "user", "assistant"]
    assert [m["content"] for m in stored if m["role"] == "user"] == [QUESTION, "And now?"]


def api_answers(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """API-model turns build and answer with no provider; what each was built with."""
    built: list[dict[str, Any]] = []

    def build_agent(_context: Any, **kwargs: Any) -> object:
        built.append(kwargs)
        return object()

    monkeypatch.setattr(agent_routes.builder, "build_agent", build_agent)
    monkeypatch.setattr(
        agent_routes.agent_stream,
        "stream_run",
        lambda *_a, **_k: iter(['data: {"type": "done", "reason": "stop"}\n\n']),
    )
    return built


def test_an_api_model_answers_a_report_only_chat_and_reads_the_reports(
    client: Any, engines: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine_model(client, "claude_code")
    built = api_answers(monkeypatch)
    api = api_model()
    assert agent_db.set_default_model(api) == (True, None)
    chat = report(REPORT)

    status, _response, text = send(client, None, message=QUESTION, conversation_id=chat)

    assert status == 200, text
    (kwargs,) = built
    (section,) = [s for s in kwargs["extra_sections"] if s.key == reports.SECTION_KEY]
    assert section.body == told_reports(chat)
    assert [m["content"] for m in agent_db.list_messages(chat)][:2] == [REPORT, QUESTION]


def start_fresh(client: Any, chat: int) -> None:
    response = client.post(f"/agent/api/conversations/{chat}/fresh-start")
    assert response.status_code == 200, response.get_data(as_text=True)


@pytest.mark.parametrize("kind", ENGINE_KINDS)
def test_an_engine_reads_no_report_written_above_a_fresh_start(
    client: Any, engines: Any, kind: str
) -> None:
    row = engine_model(client, kind)
    last_pick(row)
    chat = report(REPORT)
    assert send(client, None, message=QUESTION, conversation_id=chat)[0] == 200
    start_fresh(client, chat)

    assert send(client, None, message="Anything new?", conversation_id=chat)[0] == 200
    system, _message = engine_prompt(engines.home, kind)
    assert REPORT not in system
    assert reports.section(chat, USER) is None

    report(LATER, at="09:25")
    assert send(client, None, message="And now?", conversation_id=chat)[0] == 200
    system, _message = engine_prompt(engines.home, kind)
    assert LATER in system and REPORT not in system


def start_fresh_while_prepared(
    client: Any, monkeypatch: pytest.MonkeyPatch, chat: int
) -> list[tuple[int, Any]]:
    """Another tab presses Start fresh while the chat's next engine turn is being prepared."""
    opened = engine_chat.open_tools
    landed: list[tuple[int, Any]] = []

    def open_while_another_tab_starts_fresh(*args: Any, **kwargs: Any) -> Any:
        if not landed:

            def press() -> None:
                response = client.post(f"/agent/api/conversations/{chat}/fresh-start")
                landed.append((response.status_code, response.get_json()))

            other_tab = threading.Thread(target=press)
            other_tab.start()
            other_tab.join(10)
        return opened(*args, **kwargs)

    monkeypatch.setattr(engine_chat, "open_tools", open_while_another_tab_starts_fresh)
    return landed


@pytest.mark.parametrize("kind", ENGINE_KINDS)
def test_a_fresh_start_waits_for_the_engine_turn_that_reads_the_chat(
    client: Any, engines: Any, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    row = engine_model(client, kind)
    last_pick(row)
    chat = report(REPORT)
    assert send(client, None, message=QUESTION, conversation_id=chat)[0] == 200
    landed = start_fresh_while_prepared(client, monkeypatch, chat)

    assert send(client, None, message="And now?", conversation_id=chat)[0] == 200

    assert landed[0][0] == 409 and landed[0][1]["message"] == agent_routes.STOP_BEFORE_FRESH
    assert resumed(engines.home, kind)
    assert not live_turns.starting(chat)


@pytest.mark.parametrize("kind", ENGINE_KINDS)
def test_an_engine_turn_crossed_by_a_fresh_start_keeps_neither_answer_nor_session(
    client: Any, engines: Any, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    row = engine_model(client, kind)
    last_pick(row)
    chat = report(REPORT)
    assert send(client, None, message=QUESTION, conversation_id=chat)[0] == 200
    monkeypatch.setattr(live_turns, "starting", lambda _conversation_id: False)
    landed = start_fresh_while_prepared(client, monkeypatch, chat)

    status, response, _text = send(client, None, message="And now?", conversation_id=chat)

    assert landed[0][0] == 200, landed[0]
    assert (status, response.get_json()["message"]) == (409, engine_chat.CHANGED_MEANWHILE)
    assert agent_db.list_messages(chat)[-1]["role"] == "compaction"

    assert send(client, None, message="Anything new?", conversation_id=chat)[0] == 200
    assert not resumed(engines.home, kind)
    system, _message = engine_prompt(engines.home, kind)
    assert REPORT not in system


def test_an_api_model_reads_no_report_written_above_a_fresh_start(
    client: Any, engines: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine_model(client, "claude_code")
    built = api_answers(monkeypatch)
    assert agent_db.set_default_model(api_model()) == (True, None)
    chat = report(REPORT)
    assert send(client, None, message=QUESTION, conversation_id=chat)[0] == 200
    start_fresh(client, chat)
    report(LATER, at="09:25")

    assert send(client, None, message="And now?", conversation_id=chat)[0] == 200
    (section,) = [s for s in built[-1]["extra_sections"] if s.key == reports.SECTION_KEY]
    assert LATER in section.body and REPORT not in section.body


def api_model() -> int:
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
    return int(created["id"])


def api_turns(chat: int) -> None:
    agent_db.add_message(chat, "user", "Asked GPT")
    agent_db.add_message(chat, "assistant", "GPT answered")


def test_a_chats_detail_says_whether_a_model_was_asked_there(client: Any, engines: Any) -> None:
    chat = report(REPORT)
    url = f"/agent/api/conversations/{chat}"

    status, body = ask(client, "get", url)
    assert status == 200, body
    assert body["data"]["has_turns"] is False

    api_turns(chat)
    status, body = ask(client, "get", url)
    assert status == 200, body
    assert body["data"]["has_turns"] is True


@pytest.mark.parametrize("named", [True, False], ids=["picked", "last-pick"])
def test_a_chat_with_api_model_turns_refuses_an_engine_and_says_why(
    client: Any, engines: Any, named: bool
) -> None:
    row = engine_model(client, "claude_code")
    last_pick(row)
    chat = report(REPORT)
    api_turns(chat)

    status, _response, text = send(
        client, row["id"] if named else None, message=QUESTION, conversation_id=chat
    )

    assert status == 409
    assert json.loads(text)["message"] == (
        "This conversation runs on API models. Start a new conversation to use Claude Code."
    )
    assert turn_dumps(engines.home) == []


def test_a_chat_on_an_engine_refuses_an_api_model_and_says_why(client: Any, engines: Any) -> None:
    row = engine_model(client, "claude_code")
    chat = report(REPORT)
    assert send(client, row["id"], message=QUESTION, conversation_id=chat)[0] == 200
    report(LATER, at="09:25")

    status, _response, text = send(client, api_model(), message="Now GPT", conversation_id=chat)

    assert status == 409
    assert json.loads(text)["message"] == (
        "This conversation runs on Claude Code. Start a new conversation to use API models."
    )


def test_a_chat_on_one_engine_names_it_when_the_last_pick_is_another(
    client: Any, engines: Any
) -> None:
    claude = engine_model(client, "claude_code")
    codex = engine_model(client, "codex")
    chat = report(REPORT)
    assert send(client, claude["id"], message=QUESTION, conversation_id=chat)[0] == 200
    assert agent_db.set_conversation_model(chat, USER, None)[0] is not None
    last_pick(codex)

    status, _response, text = send(client, None, message="And now?", conversation_id=chat)

    assert status == 409
    assert json.loads(text)["message"] == (
        "This conversation runs on Claude Code. Start a new conversation to use Codex."
    )
