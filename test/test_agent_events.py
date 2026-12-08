"""The agent pages update on pushed events: each state change is published once."""

from __future__ import annotations

import threading
import time

import pytest

import extensions
from services.agent import chatgpt_oauth as oauth
from services.agent import events, live_turns
from services.agent.engines import device_login, discovery
from services.agent.engines.spec import get_spec


@pytest.fixture
def published(monkeypatch):
    sent: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        events, "publish", lambda event, data=None: sent.append((event, data or {}))
    )
    return sent


def wait_until(check, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.02)
    return check()


def test_publish_emits_on_the_app_connection(monkeypatch):
    emitted = []
    monkeypatch.setattr(extensions.socketio, "server", object())
    monkeypatch.setattr(extensions, "emit_from_any_thread", lambda *args: emitted.append(args))

    events.publish(events.SIGN_IN, {"provider": "codex"})

    assert emitted == [("agent_sign_in", {"provider": "codex"})]


def test_publish_sends_nothing_without_a_bound_server(monkeypatch):
    emitted = []
    monkeypatch.setattr(extensions.socketio, "server", None)
    monkeypatch.setattr(extensions, "emit_from_any_thread", lambda *args: emitted.append(args))

    events.publish(events.ENGINES)

    assert emitted == []


def test_publish_never_raises_into_its_caller(monkeypatch):
    def broken(*_args):
        raise RuntimeError("socket gone")

    monkeypatch.setattr(extensions.socketio, "server", object())
    monkeypatch.setattr(extensions, "emit_from_any_thread", broken)

    events.publish(events.ENGINES)


def test_a_turn_is_announced_when_it_starts_and_once_when_it_ends(published):
    live_turns._reset_for_tests()
    try:
        turn = live_turns.begin(41, "trader", keep_unwatched=True)
        turn.mark_answered()
        turn.finish()
    finally:
        live_turns._reset_for_tests()

    assert published == [
        ("agent_conversations", {"conversation_id": 41, "running": True}),
        ("agent_conversations", {"conversation_id": 41, "running": False}),
    ]


def test_a_turn_that_ends_without_an_answer_is_announced_as_ended(published):
    live_turns._reset_for_tests()
    try:
        live_turns.begin(42, "trader", keep_unwatched=True).finish()
    finally:
        live_turns._reset_for_tests()

    assert published[-1] == ("agent_conversations", {"conversation_id": 42, "running": False})


def test_an_engine_check_is_announced_once_it_and_any_queued_check_finish(published, monkeypatch):
    release = threading.Event()

    def probe_all(*_args):
        release.wait(5)
        return ()

    discovery.reset_state()
    monkeypatch.setattr(discovery, "_probe_all", probe_all)
    try:
        assert discovery.request_refresh() is True
        assert discovery.request_refresh() is False
        assert published == []
        release.set()
        assert wait_until(lambda: not discovery.engine_rows()["refreshing"])
        assert wait_until(lambda: len(published) == 1)
        time.sleep(0.1)
    finally:
        discovery.reset_state()

    assert published == [("agent_engines", {})]


def test_a_device_sign_in_is_announced_when_it_ends(published, monkeypatch):
    monkeypatch.setattr(device_login, "_refresh_discovery", lambda _op: None)
    op = device_login._Op(
        spec=get_spec("codex"), operation="sign_in", argv=(), force=False, cli_paths={}
    )

    assert device_login._end(op, "signed_in", "Codex is signed in.") is True
    assert device_login._end(op, "failed", "late") is False

    assert published == [("agent_sign_in", {"provider": "codex"})]


def test_a_chatgpt_sign_in_is_announced_when_it_finishes(published, monkeypatch):
    flow = oauth._Flow(flow_id="f", state="s" * 32, verifier="v" * 43)
    monkeypatch.setattr(oauth, "_flow", flow)
    monkeypatch.setattr(oauth, "_login", oauth.LoginStatus(state=oauth.LOGIN_PENDING))

    assert oauth._finish(flow, oauth.LOGIN_AUTHORISED, "") is True
    assert oauth._finish(flow, oauth.LOGIN_FAILED, "late") is False

    assert published == [("agent_sign_in", {"provider": "chatgpt"})]
