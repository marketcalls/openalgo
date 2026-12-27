"""Agent streams inside the gthread thread budget, and a single-flight ChatGPT sign-in.

Under the gthread worker every agent turn holds a pool thread for as long as it
streams, which with tool calls and a reasoning model can be minutes. So the
chat and confirm streams are counted in ``utils.stream_registry``, capped, and
given a longest turn, the last two only under gthread. The slot is returned
however the stream ends, including a client that leaves before the first byte.

The ChatGPT subscription sign-in used to claim its slot only after the device
code request came back, so a double click requested two codes and started two
poll threads; the older one could later overwrite the newer login's state.
"""

from __future__ import annotations

import inspect
import threading
import time
import types

import pytest
from flask import Flask

import blueprints.agent as agent_bp
from services.agent import chatgpt_oauth as oauth
from services.agent import stream as agent_stream
from utils import runtime, stream_registry


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setattr(runtime, "_registered", None)
    monkeypatch.setattr(runtime, "_worker_ref", None)
    monkeypatch.delenv("OPENALGO_EFFECTIVE_THREADS", raising=False)
    stream_registry._reset_for_tests()
    yield
    stream_registry._reset_for_tests()


def _as_gthread(threads: int = 64) -> None:
    cls = type("FakeWorker", (), {})
    cls.__module__ = "gunicorn.workers.gthread"
    worker = cls()
    worker.cfg = types.SimpleNamespace(
        worker_class_str="gthread", threads=threads, workers=1, graceful_timeout=30
    )
    runtime.register_gunicorn_worker(worker)


def _open_count() -> int:
    return stream_registry.snapshot().get(agent_bp.AGENT_STREAM_KIND, {"open": 0})["open"]


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setattr(agent_bp, "_persist_turn", lambda *args: None)
    flask_app = Flask(__name__)
    return flask_app


def _streaming_body(chunks, surface="chat"):
    def body(ticket):
        return agent_bp._stream_response(
            chunks,
            agent_bp._TurnRecorder(),
            1,
            "trader",
            ticket,
            surface=surface,
            source="you",
            cancel=lambda _run_id: None,
        )

    return body


def _turn_until(released: threading.Event):
    """A turn that says one thing and then stays quiet until ``released``."""
    yield 'data: {"type": "token", "delta": "Hello"}\n\n'
    while not released.is_set():
        yield ": heartbeat\n\n"
        time.sleep(0.01)


def _wait_for(predicate, seconds: float = 5.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


# --- messaging-11: counting, releasing, capping ----------------------------------


@pytest.mark.parametrize("surface", ["chat", "chart"])
def test_a_typed_turn_holds_its_slot_until_it_is_stored_though_its_page_left(app, surface):
    released = threading.Event()
    with app.test_request_context("/agent/api/chat/stream", method="POST"):
        response = agent_bp._with_stream_slot(
            _streaming_body(_turn_until(released), surface=surface)
        )
        assert response.is_streamed
        response.close()  # the page left before the first byte
    assert _open_count() == 1

    released.set()
    assert _wait_for(lambda: _open_count() == 0)


def test_a_voice_turn_whose_page_left_frees_the_slot(app):
    released = threading.Event()
    with app.test_request_context("/agent/api/chat/stream", method="POST"):
        response = agent_bp._with_stream_slot(
            _streaming_body(_turn_until(released), surface="voice")
        )
        assert _open_count() == 1
        response.close()  # the generator never started

    assert _wait_for(lambda: _open_count() == 0)
    released.set()


def test_an_error_answer_or_a_raise_gives_the_slot_back(app):
    with app.test_request_context("/agent/api/chat/stream", method="POST"):
        body, status = agent_bp._with_stream_slot(lambda ticket: agent_bp._error("bad", 400))
        assert status == 400
        assert _open_count() == 0

        def explode(ticket):
            raise RuntimeError("build failed")

        with pytest.raises(RuntimeError):
            agent_bp._with_stream_slot(explode)
        assert _open_count() == 0


def test_under_gthread_a_stream_over_the_cap_is_refused_before_any_work(app, monkeypatch):
    _as_gthread()
    held = [
        stream_registry.admit(agent_bp.AGENT_STREAM_KIND)
        for _ in range(agent_bp.MAX_CONCURRENT_STREAMS)
    ]

    def must_not_run(**_gate):
        raise AssertionError("a refused turn reached the preconditions")

    monkeypatch.setattr(agent_bp, "_chat_preconditions", must_not_run)
    for view in (agent_bp.chat_stream, agent_bp.chat_confirm):
        with app.test_request_context("/agent/api/chat/stream", method="POST", json={}):
            body, status = inspect.unwrap(view)()
        assert status == 429
        assert body.get_json()["message"] == agent_bp.STREAMS_BUSY_MESSAGE
        assert "Wait for one to finish" in agent_bp.STREAMS_BUSY_MESSAGE

    for ticket in held:
        ticket.release()
    assert _open_count() == 0


def test_off_gthread_streams_are_counted_but_never_refused(app, monkeypatch):
    held = [stream_registry.admit(agent_bp.AGENT_STREAM_KIND) for _ in range(20)]
    calls = []
    monkeypatch.setattr(
        agent_bp,
        "_chat_preconditions",
        lambda **_gate: calls.append(1) or (None, None, agent_bp._error("Not authenticated", 401)),
    )
    with app.test_request_context("/agent/api/chat/stream", method="POST", json={}):
        _body, status = inspect.unwrap(agent_bp.chat_stream)()
    assert status == 401 and calls == [1]
    assert _open_count() == 20
    for ticket in held:
        ticket.release()


# --- messaging-11: the longest turn ------------------------------------------------


class _IdleAgent:
    """An agno stand-in whose run emits events nobody translates, forever."""

    def __init__(self):
        self.cancelled = []

    def cancel_run(self, run_id):
        self.cancelled.append(run_id)


def _idle_events():
    for _ in range(10_000):
        time.sleep(0.02)
        yield types.SimpleNamespace(event="NotAnAgnoEvent", run_id="run-1", session_id="s")


def test_under_gthread_a_turn_past_its_limit_ends_cleanly(monkeypatch):
    _as_gthread()
    monkeypatch.setattr(agent_stream, "MAX_TURN_SECONDS", 0.3)
    agent = _IdleAgent()
    translator = agent_stream.EventTranslator(1)
    started = time.monotonic()
    chunks = list(agent_stream._pump_agent(agent, _idle_events, translator, label="test"))
    took = time.monotonic() - started

    frames = "".join(chunks)
    assert agent_stream.TURN_TOO_LONG_MESSAGE in frames
    assert '"type":"done","reason":"incomplete"' in frames
    assert took < agent_stream.JOIN_TIMEOUT_SECONDS
    assert agent.cancelled == ["run-1"], "the run was not cancelled"


def test_a_turn_ends_when_the_server_begins_shutting_down():
    agent = _IdleAgent()
    translator = agent_stream.EventTranslator(1)
    timer = threading.Timer(0.3, stream_registry.request_drain)
    timer.start()
    chunks = list(agent_stream._pump_agent(agent, _idle_events, translator, label="test"))
    timer.join()
    assert agent_stream.SERVER_STOPPING_MESSAGE in "".join(chunks)


def test_off_gthread_a_turn_has_no_limit():
    assert agent_stream._ending_message(None) is None
    assert agent_stream._ending_message(time.monotonic() + 60) is None
    assert agent_stream._ending_message(time.monotonic() - 1) == agent_stream.TURN_TOO_LONG_MESSAGE


# --- messaging-12: single-flight ChatGPT sign-in -----------------------------------


class _MemoryStore:
    """The sign-in's database seam, in memory."""

    def __init__(self):
        self.settings = {}

    def load(self):
        return None

    def save(self, text):
        return True

    def delete(self):
        return False

    def legacy_present(self):
        return False

    def delete_legacy(self):
        return False

    def get_setting(self, key):
        return self.settings.get(key)

    def set_setting(self, key, value):
        self.settings[key] = value
        return True

    def delete_setting(self, key):
        return self.settings.pop(key, None) is not None

    def release(self):
        return None


@pytest.fixture
def login_env(monkeypatch):
    """Isolate the module's one sign-in from the database and any earlier test."""
    monkeypatch.setattr(oauth, "_store", _MemoryStore())
    oauth._reset_for_tests()
    yield
    oauth.cancel_login()
    oauth._reset_for_tests()


def _sign_in_threads():
    return [t for t in threading.enumerate() if t.name == "chatgpt-sign-in" and t.is_alive()]


def test_concurrent_starts_open_one_listener(login_env, monkeypatch):
    """PORTED DEFECT: a double click opened two sign-ins and two listeners."""
    binds = []
    real_bind = oauth._bind_listener

    def slow_bind():
        binds.append(threading.get_ident())
        time.sleep(0.1)
        return real_bind()

    monkeypatch.setattr(oauth, "_bind_listener", slow_bind)

    callers = 6
    barrier = threading.Barrier(callers)
    snapshots = []

    def start():
        barrier.wait()
        snapshots.append(oauth.start_login())

    threads = [threading.Thread(target=start) for _ in range(callers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)

    assert len(binds) == 1, f"{len(binds)} listeners were opened"
    assert len(_sign_in_threads()) == 1
    assert all(s.state == oauth.LOGIN_PENDING for s in snapshots)
    flow_ids = {s.flow_id for s in snapshots if s.flow_id}
    assert flow_ids == {oauth.login_status().flow_id}
    assert oauth._claim is None


def test_a_replaced_flow_cannot_overwrite_the_newer_sign_in(login_env):
    first = oauth.start_login()
    stale = oauth._flow
    second = oauth.start_login(force=True)
    assert second.flow_id != first.flow_id

    assert oauth._finish(stale, oauth.LOGIN_EXPIRED, "old") is False
    assert oauth.login_status().state == oauth.LOGIN_PENDING
    assert oauth.login_status().flow_id == second.flow_id
    assert oauth._finish(oauth._flow, oauth.LOGIN_FAILED, "new") is True
    assert oauth.login_status().state == oauth.LOGIN_FAILED


def test_a_listener_that_cannot_open_releases_the_claim(login_env, monkeypatch):
    def refuse():
        raise oauth.ChatGptOAuthError("OpenAlgo could not open a local port. Try again.")

    monkeypatch.setattr(oauth, "_bind_listener", refuse)
    with pytest.raises(oauth.ChatGptOAuthError):
        oauth.start_login()
    assert oauth._claim is None
    assert oauth.login_status().state == oauth.LOGIN_FAILED
