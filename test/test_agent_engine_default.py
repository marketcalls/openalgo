"""An engine model as the default: when it may be set, and what every reader of the
default does with it.

Claude Code is driven through the offline fake, as ``test_agent_engines_chat.py``
does. A reader that needs an API model is checked to never build a LiteLLM model
for an engine row.
"""

from __future__ import annotations

import json

import pytest
import test_agent_engines_chat as engine_chat_tests
from agent_engines_harness import confine, set_knobs, wait_until
from test_agent_engines_chat import (
    API,
    USER,
    add_model,
    answer_from_a_chat_app,
    ask,
    parse,
    pin,
    refresh,
    send,
    turn_dumps,
)

import blueprints.agent as agent_routes
from database import agent_db, agent_engines_db
from services.agent import builder, compaction, live_turns, memory_notice, routines
from services.agent import settings as agent_settings
from services.agent.engines import chat as engine_chat
from services.agent.engines import confinement
from services.agent.engines.spec import get_spec
from services.agent.unattended import TurnStart

store = engine_chat_tests.store
engines = engine_chat_tests.engines
app = engine_chat_tests.app
client = engine_chat_tests.client
ready = engine_chat_tests.ready

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")

ANSWER = engine_chat_tests.ANSWER


@pytest.fixture(autouse=True)
def no_live_turns():
    live_turns._reset_for_tests()
    yield
    live_turns._reset_for_tests()


def api_model(name: str = "gpt-test") -> dict:
    created, failure = agent_db.create_model(
        {
            "provider_kind": "openai",
            "model_name": name,
            "display_name": name,
            "default_reasoning_effort": "off",
        }
    )
    assert created is not None, failure
    assert agent_db.record_model_test(created["id"], True) == (True, None)
    return created


def make_default(client, model_id: int) -> tuple[int, dict]:
    return ask(client, "post", f"{API}/models/{model_id}/default")


def defaults() -> dict[int, bool]:
    return {row["id"]: row["is_default"] for row in agent_db.list_models()}


def listed(model_id: int) -> dict:
    return next(row for row in agent_db.list_models() if row["id"] == model_id)


def default_id() -> int | None:
    row = agent_db.get_default_model()
    return None if row is None else int(row.id)


def argv_model(dump: dict) -> str | None:
    argv = dump["argv"]
    return argv[argv.index("--model") + 1] if "--model" in argv else None


# ---------------------------------------------------------------------------
# Setting it
# ---------------------------------------------------------------------------


def test_an_engine_row_is_made_the_default_only_while_on_and_its_check_passes(
    client, engines, ready
):
    status, _body = ask(client, "patch", f"{API}/models/{ready['id']}", {"enabled": False})
    assert status == 200
    status, body = make_default(client, ready["id"])
    assert status == 409 and body["message"] == "Enable the model before making it the default"

    status, _body = ask(client, "patch", f"{API}/models/{ready['id']}", {"enabled": True})
    assert status == 200
    agent_engines_db.mark_untested("claude_code")
    status, body = make_default(client, ready["id"])
    assert status == 409
    assert body["message"] == confinement.untested_turn_sentence("Claude Code")
    assert default_id() is None
    assert listed(ready["id"])["last_test_ok"] is False

    confine()
    status, body = make_default(client, ready["id"])
    assert status == 200 and body["data"]["is_default"] is True
    assert default_id() == ready["id"]

    status, body = ask(client, "get", f"{API}/status")
    assert status == 200 and body["configured"] is True
    assert body["default_model_id"] == ready["id"] and body["default_is_engine"] is True


def test_an_engine_whose_program_changed_since_its_test_is_not_made_the_default(
    client, engines, ready
):
    set_knobs(engines.home, "claude", version="2.1.301")
    refresh()

    status, body = make_default(client, ready["id"])

    assert status == 409 and body["message"] == confinement.changed_sentence("Claude Code")
    assert default_id() is None


def test_one_default_moves_between_an_engine_and_an_api_model(client, engines, ready):
    api = api_model()
    assert defaults() == {ready["id"]: False, api["id"]: True}

    for promoted, other in ((ready, api), (api, ready), (ready, api)):
        status, _body = make_default(client, promoted["id"])
        assert status == 200
        assert defaults() == {promoted["id"]: True, other["id"]: False}

    later = api_model("gpt-later")
    assert agent_db.record_model_test(api["id"], True) == (True, None)
    assert defaults() == {ready["id"]: True, api["id"]: False, later["id"]: False}


def test_an_engine_default_whose_check_fails_stays_the_default_and_its_turns_say_why(
    client, engines, ready
):
    opus = add_model(client, "claude-opus-5-5")
    assert send(client, opus["id"])[0] == 200
    assert make_default(client, ready["id"])[0] == 200
    turns = len(turn_dumps(engines.home))
    set_knobs(engines.home, "claude", version="2.1.301")
    refresh()

    status, _response, text = send(client, None)

    assert status == 400
    assert json.loads(text)["message"] == confinement.changed_sentence("Claude Code")
    assert len(turn_dumps(engines.home)) == turns
    assert default_id() == ready["id"]
    assert listed(ready["id"])["last_test_ok"] is False

    confine()
    engine_chat.record_engine_rows(get_spec("claude_code"))
    status, _response, text = send(client, None)
    assert status == 200 and parse(text)[-1]["reason"] == "stop"
    assert argv_model(turn_dumps(engines.home)[-1]) is None


# ---------------------------------------------------------------------------
# Turns that name no model
# ---------------------------------------------------------------------------


def test_a_new_chat_with_no_model_runs_on_the_engine_default_and_not_the_last_pick(
    client, engines, ready
):
    opus = add_model(client, "claude-opus-5-5")
    assert send(client, opus["id"])[0] == 200
    assert argv_model(turn_dumps(engines.home)[-1]) == "claude-opus-5-5"
    assert make_default(client, ready["id"])[0] == 200

    status, _response, text = send(client, None)

    assert status == 200 and parse(text)[-1]["reason"] == "stop"
    assert argv_model(turn_dumps(engines.home)[-1]) is None
    conversation_id = parse(text)[0]["conversation_id"]
    assert pin(conversation_id).engine_kind == "claude_code"
    opened = agent_db.get_conversation(conversation_id, USER)
    assert opened is not None and opened.model_id is None


def test_a_routine_turn_with_no_model_runs_on_the_engine_default(app, client, engines, ready):
    assert make_default(client, ready["id"])[0] == 200
    opened, failure = agent_db.create_conversation(USER, title="[Routine] Morning scan")
    assert opened is not None, failure

    with app.app_context():
        outcome = agent_routes.start_unattended_turn(
            USER, opened["id"], "[Routine] Morning scan", {}, routines.ORIGIN
        )
        assert outcome == TurnStart(started=True)
        turn = live_turns.following(opened["id"], USER)
        assert turn is not None
        assert wait_until(lambda: turn.finished, 90), "the routine's turn never ended"

    assert pin(opened["id"]).engine_kind == "claude_code"
    *_asked, answer = agent_db.list_messages(opened["id"])
    assert answer["role"] == "assistant" and ANSWER in answer["content"]


def test_a_chat_app_turn_with_no_model_runs_on_the_engine_default(app, client, engines, ready):
    assert make_default(client, ready["id"])[0] == 200
    from_app, failure = agent_db.create_conversation(USER, title="From a chat app")
    assert from_app is not None, failure

    assert answer_from_a_chat_app(app, from_app["id"])[-1]["reason"] == "stop"

    assert pin(from_app["id"]).engine_kind == "claude_code"
    kept = agent_db.get_conversation(from_app["id"], USER)
    assert kept is not None and kept.model_id is None


CHART = {"symbol": "RELIANCE", "exchange": "NSE", "interval": "D", "last_price": 2950.5}


def test_the_trading_panel_answers_on_the_default_engine_as_the_builtin_bots_chat(
    client, engines, ready
):
    assert make_default(client, ready["id"])[0] == 200

    status, _response, text = send(
        client, None, message="Draw the levels", surface="chart", chart_context=CHART
    )

    assert status == 200, text
    frames = parse(text)
    assert frames[0]["type"] == "start" and frames[-1]["type"] == "done"
    conversation_id = frames[0]["conversation_id"]
    status, listing = ask(client, "get", f"{API}/conversations?bot_id=builtin&opened_on=trading")
    assert status == 200
    (row,) = listing["data"]
    assert (row["id"], row["surface"], row["bot_id"], row["opened_on"]) == (
        conversation_id,
        "chat",
        None,
        "trading",
    )
    assert pin(conversation_id).engine_kind == "claude_code"

    dump = turn_dumps(engines.home)[-1]
    sent = dump["prompt"]["message"]["content"]
    assert '<tool_result tool="chart_context">' in sent and "symbol: RELIANCE" in sent
    assert "THIS SURFACE: THE CHART PANEL" in dump["system_prompt"]
    offered = engine_chat_tests.bridge_tools(dump)
    assert {"read_chart", "draw_levels", "draw_zone", "clear_drawings"} <= offered


def test_a_trading_chat_continued_on_the_agent_page_has_no_chart(client, engines, ready):
    assert make_default(client, ready["id"])[0] == 200
    _status, _response, text = send(client, None, surface="chart", chart_context=CHART)
    conversation_id = parse(text)[0]["conversation_id"]

    status, _response, text = send(client, None, conversation_id=conversation_id)

    assert status == 200, text
    dump = turn_dumps(engines.home)[-1]
    assert "THIS SURFACE: THE CHAT PAGE" in dump["system_prompt"]
    assert "This chat was opened beside the chart on the trading page" in dump["system_prompt"]
    assert "draw_levels" not in engine_chat_tests.bridge_tools(dump)


def test_the_voice_surface_says_engines_answer_in_the_typed_chats(client, engines, ready):
    assert make_default(client, ready["id"])[0] == 200

    status, _response, text = send(client, None, surface="voice")

    assert status == 400
    assert json.loads(text) == {
        "status": "error",
        "message": builder.ENGINE_CHAT_ONLY,
        "kind": "input",
    }
    assert agent_db.list_conversations(USER) == []
    assert turn_dumps(engines.home) == []


# ---------------------------------------------------------------------------
# Readers that need an API model
# ---------------------------------------------------------------------------


@pytest.fixture
def builds(monkeypatch) -> list:
    """Every LiteLLM model or agno agent built; each build is refused after it is noted."""
    built: list = []

    def build_model(resolved, **_kwargs):
        built.append(("model", resolved.id))
        raise AssertionError("no LiteLLM model may be built here")

    def build_agent(_context, *, model_id, **_kwargs):
        built.append(("agent", model_id))
        raise builder.ModelNotConfigured("The build was reached.")

    monkeypatch.setattr(builder, "build_model", build_model)
    monkeypatch.setattr(builder, "build_agent", build_agent)
    return built


def test_readers_that_need_an_api_model_build_none_for_an_engine_default(
    monkeypatch, client, engines, ready, builds
):
    monkeypatch.setattr(agent_settings, "is_quick_model_enabled", lambda: True)
    assert make_default(client, ready["id"])[0] == 200

    with pytest.raises(builder.EngineOnlyInChat):
        builder.resolve_model(None)
    assert memory_notice._model(None, 1_000) is None
    assert memory_notice._model(ready["id"], 1_000) is None
    with pytest.raises(builder.EngineOnlyInChat):
        compaction._summary_model(None, "The earlier turns.")
    assert agent_routes._api_quick(None, "Is NIFTY up?", 0, None) is None
    assert builds == []


def test_a_turn_that_names_an_api_model_runs_on_it_while_an_engine_is_the_default(
    client, engines, ready, builds
):
    api = api_model()
    assert make_default(client, ready["id"])[0] == 200

    status, _response, text = send(client, api["id"])

    assert status == 409 and json.loads(text)["message"] == "The build was reached."
    assert builds == [("agent", api["id"])]


def test_an_api_run_resumes_while_an_engine_is_the_default(client, engines, ready, builds):
    api = api_model()
    assert make_default(client, ready["id"])[0] == 200
    opened, failure = agent_db.create_conversation(USER, title="Earlier", model_id=api["id"])
    assert opened is not None, failure
    agent_db.add_message(opened["id"], "user", "Buy one SBIN")

    status, body = ask(
        client,
        "post",
        f"{API}/chat/confirm",
        {
            "run_id": "run-1",
            "session_id": "session-1",
            "conversation_id": opened["id"],
            "decisions": {"call-1": True},
            "model_id": api["id"],
        },
    )

    assert status == 409 and body["message"] == "The build was reached."
    assert builds == [("agent", api["id"])]


def test_compacting_an_api_chat_by_hand_asks_for_one_of_its_models(client, engines, ready):
    assert make_default(client, ready["id"])[0] == 200
    opened, failure = agent_db.create_conversation(USER, title="Earlier")
    assert opened is not None, failure
    agent_db.add_message(opened["id"], "user", "Asked GPT")
    agent_db.add_message(opened["id"], "assistant", "GPT answered")

    status, body = ask(client, "post", f"{API}/conversations/{opened['id']}/compact", {})

    assert status == 409 and body["kind"] == "input"
    assert body["message"] == "This chat runs on API models. Pick one of them, then compact."
