"""The backup model: an API model answers an engine chat while its engine cannot.

The route tests drive Claude Code through the offline fake, as
``test_agent_engines_chat.py`` does, and stand a stub in for the backup's run,
so no model is called.
"""

from __future__ import annotations

import json
import types
from typing import Any

import pytest
import test_agent_engines_chat as engine_chat_tests
from agent_engines_harness import agent_app, set_knobs, signed_in
from test_agent_engines_chat import (
    API,
    USER,
    ask,
    kinds,
    parse,
    pin,
    refresh,
    send,
    turn_dumps,
)

import blueprints.agent as agent_routes
from database import agent_db
from limiter import limiter
from services.agent import backup_model, builder
from services.agent import settings as agent_settings
from services.agent.frames import Done, DoneReason, Error, ErrorKind, Start, Token, sse
from services.agent.switches import Switch

store = engine_chat_tests.store
engines = engine_chat_tests.engines
app = engine_chat_tests.app
client = engine_chat_tests.client
ready = engine_chat_tests.ready

BACKUP_ANSWER = "The backup says NIFTY closed higher."


def _engine_failure(kind: str = ErrorKind.LIMIT) -> list[str]:
    return [
        sse(Start(run_id="engine-run", session_id="s", conversation_id=1)),
        sse(Error(message="Claude Code has reached its plan's usage limit.", kind=kind)),
        sse(Done(reason=DoneReason.INCOMPLETE)),
    ]


def _instead(seen: list[Any]):
    def answer(reason: str, held: list[str]):
        seen.append((reason, held))
        yield "BACKUP"

    return answer


class TestTheHandOver:
    def test_a_limit_before_any_answer_is_answered_by_the_backup(self):
        seen: list[Any] = []

        out = list(agent_routes._engine_or_backup(_engine_failure(), _instead(seen)))

        assert out[0].startswith('data: {"type":"start"') and out[1:] == ["BACKUP"]
        reason, held = seen[0]
        assert reason == "Claude Code has reached its plan's usage limit."
        assert [agent_routes._wire_type(chunk) for chunk in held] == ["error", "done"]

    def test_a_sign_out_is_answered_too_but_no_other_failure(self):
        seen: list[Any] = []
        list(agent_routes._engine_or_backup(_engine_failure(ErrorKind.SIGNED_OUT), _instead(seen)))
        assert len(seen) == 1

        out = list(
            agent_routes._engine_or_backup(_engine_failure(ErrorKind.PROVIDER), _instead(seen))
        )
        assert len(seen) == 1 and "BACKUP" not in out

    def test_a_failure_after_the_engine_began_answering_stays_the_engine_s(self):
        chunks = _engine_failure()
        chunks.insert(1, sse(Token(delta="NIFTY")))
        seen: list[Any] = []

        out = list(agent_routes._engine_or_backup(chunks, _instead(seen)))

        assert seen == [] and out == chunks

    def test_the_backup_s_own_start_is_kept_back_and_names_the_run_to_stop(self):
        cancel = agent_routes._TurnCancel()
        backup = backup_model.Backup(row_id=7, label="GPT Test")

        def start():
            yield sse(Start(run_id="backup-run", session_id="b", conversation_id=1))
            yield sse(Token(delta="hi"))

        out = list(agent_routes._backup_chunks(backup, "Limit.", [], start, cancel))

        assert [json.loads(chunk[6:])["type"] for chunk in out] == ["backup_model", "token"]
        assert json.loads(out[0][6:]) == {
            "type": "backup_model",
            "model": "GPT Test",
            "reason": "Limit.",
        }
        assert cancel.backup_run_id == "backup-run"

    @pytest.mark.usefixtures("store", "rollover_half_a_day_away")
    def test_stop_on_the_engine_s_run_reaches_the_backup_answering_it(self, monkeypatch):
        monkeypatch.setattr(limiter, "enabled", False)
        cancelled: list[str | None] = []
        monkeypatch.setattr(agent_routes, "_cancel_api_run", cancelled.append)
        cancel = agent_routes._TurnCancel(types.SimpleNamespace(run_id="engine-run"))

        def start():
            yield sse(Start(run_id="backup-run", session_id="b", conversation_id=1))
            yield sse(Token(delta="hi"))
            yield sse(Token(delta="more"))

        answer = agent_routes._backup_chunks(
            backup_model.Backup(7, "GPT Test"), "Limit.", [], start, cancel
        )
        next(answer)
        next(answer)
        response = signed_in(agent_app(), USER).post(f"{API}/chat/engine-run/cancel")

        assert response.status_code == 200
        assert cancelled == ["backup-run"]
        list(answer)
        assert "engine-run" not in agent_routes._backup_runs

    def test_a_backup_that_cannot_start_leaves_the_engine_s_failure(self):
        held = _engine_failure()[1:]

        def start():
            raise builder.AgentBuildError("no vision")

        out = list(
            agent_routes._backup_chunks(
                backup_model.Backup(7, "GPT Test"), "x", held, start, agent_routes._TurnCancel()
            )
        )

        assert out == held


def _stored(role: str, content: str, notices: list | None = None, ident: int = 0) -> dict:
    return {"id": ident, "role": role, "content": content, "notices": notices or []}


BACKUP_NOTICE = {"type": "backup_model", "model": "GPT Test", "reason": "Limit."}


class TestTheHistory:
    def test_the_backup_reads_the_chat_without_the_message_it_answers(self, monkeypatch):
        chat = [
            _stored("user", "Quote RELIANCE", ident=1),
            _stored("assistant", "RELIANCE is at 2,950.", ident=2),
            _stored("tool", "ignored", ident=3),
            _stored("user", "And TCS?", ident=4),
        ]
        monkeypatch.setattr(backup_model.agent_db, "list_messages", lambda _cid: chat)

        section = backup_model.history_section(9, before=4)

        assert section is not None and section.pinned
        assert "Trader: Quote RELIANCE\n\nAnswer: RELIANCE is at 2,950." in section.body
        assert "And TCS?" not in section.body and "ignored" not in section.body

    def test_the_history_keeps_the_newest_messages_within_its_budget(self, monkeypatch):
        chat = [_stored("user", f"message {n} " + "x" * 3000, ident=n) for n in range(20)]
        monkeypatch.setattr(backup_model.agent_db, "list_messages", lambda _cid: chat)

        section = backup_model.history_section(9, before=None)

        assert section is not None
        assert "message 19 " in section.body and "message 0 " not in section.body
        assert len(section.body) < backup_model.MAX_HISTORY_CHARS + 1000

    def test_the_engine_is_handed_what_the_backup_answered_since_its_own_answer(self, monkeypatch):
        chat = [
            _stored("user", "Old question"),
            _stored("assistant", "The engine's answer"),
            _stored("user", "Quote SBIN"),
            _stored("assistant", "SBIN is at 812.", [BACKUP_NOTICE]),
        ]
        monkeypatch.setattr(backup_model.agent_db, "list_messages", lambda _cid: chat)

        handed = backup_model.carryover(9, "Claude Code")

        assert handed.startswith("While Claude Code could not answer")
        assert "Trader: Quote SBIN\n\nAnswer: SBIN is at 812." in handed
        assert "Old question" not in handed and "The engine's answer" not in handed

    def test_a_report_written_after_a_backup_answer_does_not_hide_it(self, monkeypatch):
        report = {"type": backup_model.agent_db.REPORT_NOTICE, "routine": "Breakouts"}
        chat = [
            _stored("user", "Old question"),
            _stored("assistant", "The engine's answer"),
            _stored("user", "Quote SBIN"),
            _stored("assistant", "SBIN is at 812.", [BACKUP_NOTICE]),
            _stored("assistant", "NIFTY broke out.", [report]),
        ]
        monkeypatch.setattr(backup_model.agent_db, "list_messages", lambda _cid: chat)

        handed = backup_model.carryover(9, "Claude Code")

        assert "Trader: Quote SBIN\n\nAnswer: SBIN is at 812." in handed
        assert "NIFTY broke out." not in handed
        assert "The engine's answer" not in handed

    def test_nothing_is_handed_over_when_the_engine_answered_last(self, monkeypatch):
        chat = [_stored("user", "Q"), _stored("assistant", "The engine's answer")]
        monkeypatch.setattr(backup_model.agent_db, "list_messages", lambda _cid: chat)

        assert backup_model.carryover(9, "Claude Code") == ""


@pytest.fixture
def backup(client, monkeypatch) -> dict[str, Any]:
    """A local model chosen as the backup, and a stub in place of its run."""
    created, failure = agent_db.create_model(
        {
            "provider_kind": "ollama",
            "model_name": "llama-test",
            "display_name": "GPT Test",
            "base_url": "http://127.0.0.1:11434",
        }
    )
    assert failure is None and created is not None, failure
    agent_settings.update({"backup_model_id": created["id"]})
    seen: dict[str, Any] = {}

    def build_agent(context: Any, **kwargs: Any) -> object:
        seen["context"] = context
        seen["build"] = kwargs
        return object()

    def stream_run(_agent: Any, message: Any, **kwargs: Any):
        seen["message"] = message
        seen["run"] = kwargs
        yield sse(Start(run_id="backup-run", session_id="b", conversation_id=1))
        yield sse(Token(delta=BACKUP_ANSWER))
        yield sse(Done(reason=DoneReason.STOP))

    monkeypatch.setattr(agent_routes.builder, "build_agent", build_agent)
    monkeypatch.setattr(agent_routes.agent_stream, "stream_run", stream_run)
    monkeypatch.setattr(agent_routes, "_model_id_of", lambda _agent: "gpt-test")
    return {"id": created["id"], "seen": seen}


class TestTheRoute:
    def test_a_limited_engine_s_message_is_answered_by_the_backup(
        self, client, engines, ready, backup
    ):
        set_knobs(engines.home, "claude", turn="usage-limit")

        status, _response, text = send(client, ready["id"])

        assert status == 200
        frames = parse(text)
        assert [kind for kind in kinds(frames) if kind != "status"] == [
            "start",
            "backup_model",
            "token",
            "done",
        ]
        assert frames[1]["model"] == "GPT Test"
        assert frames[1]["reason"].startswith("Claude Code has reached its plan's usage limit")
        seen = backup["seen"]
        assert seen["build"]["model_id"] == backup["id"]
        assert seen["context"].trading_enabled is False
        assert seen["build"]["session_id"].startswith("backup-")
        conversation_id = frames[0]["conversation_id"]
        answer = agent_db.list_messages(conversation_id)[-1]
        assert answer["role"] == "assistant" and answer["content"] == BACKUP_ANSWER
        assert any(entry["type"] == "backup_model" for entry in answer["notices"])

    def test_without_a_backup_the_limit_is_the_engine_s_error(self, client, engines, ready):
        set_knobs(engines.home, "claude", turn="usage-limit")

        _status, _response, text = send(client, ready["id"])

        error = next(frame for frame in parse(text) if frame["type"] == "error")
        assert error["kind"] == "limit"

    def test_a_signed_out_engine_s_message_is_answered_before_the_engine_runs(
        self, client, engines, ready, backup
    ):
        set_knobs(engines.home, "claude", status="out")
        refresh()

        status, _response, text = send(client, ready["id"])

        assert status == 200
        frames = parse(text)
        assert [kind for kind in kinds(frames) if kind != "status"] == [
            "start",
            "backup_model",
            "token",
            "done",
        ]
        assert frames[1]["reason"].startswith("Claude Code is signed out")
        assert turn_dumps(engines.home) == []

    def test_the_engine_is_told_what_the_backup_answered_when_it_returns(
        self, client, engines, ready, backup
    ):
        set_knobs(engines.home, "claude", turn="usage-limit")
        _status, _response, text = send(client, ready["id"], message="Quote SBIN")
        conversation_id = parse(text)[0]["conversation_id"]
        set_knobs(engines.home, "claude", turn="happy")

        send(client, ready["id"], message="And TCS?", conversation_id=conversation_id)

        sent = turn_dumps(engines.home)[-1]["prompt"]["message"]["content"]
        assert sent.startswith("While Claude Code could not answer")
        assert f"Trader: Quote SBIN\n\nAnswer: {BACKUP_ANSWER}" in sent
        assert "And TCS?" in sent
        stored = [
            m["content"] for m in agent_db.list_messages(conversation_id) if m["role"] == "user"
        ]
        assert stored[-1] == "And TCS?"

    @pytest.mark.parametrize("engine", ["answers", "signed_out"])
    def test_a_chat_app_turn_stores_the_apps_switch_for_a_resume(
        self, app, client, engines, ready, request, engine
    ):
        _status, _response, text = send(client, ready["id"], message="Quote SBIN")
        conversation_id = parse(text)[0]["conversation_id"]
        seen: dict[str, Any] = {}
        if engine == "signed_out":
            seen = request.getfixturevalue("backup")["seen"]
            set_knobs(engines.home, "claude", status="out")
            refresh()

        with app.app_context():
            followed = agent_routes.start_channel_turn(USER, conversation_id, "Buy 1 SBIN", False)
            assert followed.frames is not None
            list(followed.frames)

        assert len(turn_dumps(engines.home)) == (1 if engine == "signed_out" else 2)
        assert ("run" in seen) is (engine == "signed_out")
        stored = agent_routes._run_options_of(agent_routes._turn_question_row(conversation_id))
        assert stored.switches_off == {Switch.CHAT_APP_TRADING.value}

    def test_a_chat_the_backup_opened_stays_the_engine_s(self, client, engines, ready, backup):
        set_knobs(engines.home, "claude", status="out")
        refresh()
        _status, _response, text = send(client, ready["id"], message="Quote SBIN")
        conversation_id = parse(text)[0]["conversation_id"]
        assert pin(conversation_id).engine_kind == "claude_code"
        set_knobs(engines.home, "claude", status="in")
        refresh()

        status, _response, text = send(
            client, ready["id"], message="And TCS?", conversation_id=conversation_id
        )

        assert status == 200 and "backup_model" not in kinds(parse(text))
        sent = turn_dumps(engines.home)[-1]["prompt"]["message"]["content"]
        assert sent.startswith("While Claude Code could not answer")

    def test_the_backup_does_not_answer_in_a_chat_that_runs_on_api_models(
        self, client, engines, ready, backup
    ):
        created, _ = agent_db.create_conversation(USER, title="Earlier")
        assert created is not None
        agent_db.add_message(created["id"], "user", "Asked GPT")
        agent_db.add_message(created["id"], "assistant", "GPT answered")
        set_knobs(engines.home, "claude", status="out")
        refresh()

        status, _response, text = send(client, ready["id"], conversation_id=created["id"])

        assert status == 409
        assert json.loads(text)["message"].startswith("This conversation runs on API models")
        assert "run" not in backup["seen"]
        assert len(agent_db.list_messages(created["id"])) == 2


class TestTheChoice:
    def test_only_a_switched_on_api_model_can_be_the_backup(self, client, ready, backup):
        status, body = ask(client, "put", f"{API}/settings", {"backup_model_id": ready["id"]})
        assert status == 400 and body["message"].startswith("An engine cannot be the backup")

        status, body = ask(client, "put", f"{API}/settings", {"backup_model_id": 9999})
        assert status == 400 and "not in your models" in body["message"]

        status, body = ask(client, "put", f"{API}/settings", {"backup_model_id": 0})
        assert status == 200 and body["data"]["backup_model_id"] == 0
        assert agent_settings.get_backup_model_id(fresh=True) is None

        status, body = ask(client, "put", f"{API}/settings", {"backup_model_id": backup["id"]})
        assert status == 200 and body["data"]["backup_model_id"] == backup["id"]

    def test_a_backup_that_is_no_longer_a_model_is_off(self, client, backup):
        assert backup_model.chosen() == backup_model.Backup(backup["id"], "GPT Test")

        agent_db.delete_model(backup["id"])

        assert backup_model.chosen() is None
