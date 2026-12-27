"""A message sent while the bot works steers, queues or restarts its turn on every kind of model.

The same routes the composer calls (``POST /queue`` with ``follow_up``, and the
chat's Stop), on both surfaces a trader types on: the Agent chat and the panel
beside the chart on /trading, which is the built-in bot's chat answered on the
chart surface. Each kind runs offline: an API model is a real agno agent on a
scripted model (``test_agent_follow_ups.Turn``), Claude Code and Codex are the
fakes in ``test/fixtures/engines``. Every kind is the default model, as the
panel always runs the default agent; the Agent chat names it, as its picker does.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import pytest

pytest.importorskip("agno")

import test_agent_engine_report_chats as report_chat_tests  # noqa: E402
import test_agent_follow_ups as api_tests  # noqa: E402
from agent_engines_harness import scratch_agent_db, set_knobs, signed_in, wait_until  # noqa: E402
from test_agent_engines_chat import parse  # noqa: E402
from test_agent_steering import answers_the_last_message, calls  # noqa: E402

import blueprints.agent as agent_routes  # noqa: E402
from database import agent_db  # noqa: E402
from services.agent import live_turns  # noqa: E402
from services.agent import steering as agent_steering  # noqa: E402

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away", "background_starts_not_spaced")

API = "/agent/api"
WAIT = 60
MODEL_KINDS = ("api", "claude_code", "codex")
SURFACES = ("chat", "chart")
FIRST = "What are my funds?"
STEERED = "Also show my positions"
RESTART = "Forget that, show NIFTY"
#: What each engine fake writes before it waits, mid-answer.
WORKING = {"claude_code": "Looking at NIFTY", "codex": "Working"}
#: The knob that keeps each fake mid-answer until a message is steered in.
STEER_MODE = {"claude_code": "steer", "codex": "steer"}
CLI = {"claude_code": "claude", "codex": "codex"}


@dataclass
class Running:
    """A turn started through ``/chat/stream`` and read up to the middle of its answer."""

    chat: int
    response: Any
    chunks: Iterator[Any]
    seen: str

    def frames(self) -> list[dict[str, Any]]:
        rest = "".join(
            chunk.decode() if isinstance(chunk, bytes) else chunk for chunk in self.chunks
        )
        self.response.close()
        return parse(self.seen + rest)


class Kind:
    """One kind of model, driven the way a trader drives it."""

    def __init__(self, name: str, request: pytest.FixtureRequest) -> None:
        self.name = name
        if name == "api":
            self.client, self.turn = request.getfixturevalue("api_turn")
            self.model_id = None
            self.user = api_tests.USER
        else:
            self.engines = request.getfixturevalue("engines")
            self.client = request.getfixturevalue("client")
            self.model_id = report_chat_tests.engine_model(self.client, name)["id"]
            assert agent_db.set_default_model(self.model_id) == (True, None)
            self.user = report_chat_tests.USER

    def chat(self, surface: str) -> int:
        response = self.client.post(
            f"{API}/conversations", json={"surface": surface, "title": "Desk"}
        )
        assert response.status_code == 201, response.get_data(as_text=True)
        return int(response.get_json()["data"]["id"])

    def start(self, surface: str, *, steers: bool) -> Running:
        """A turn that stays mid-answer: until a message is steered in, or until it is stopped."""
        if self.name == "api":
            self.turn.script(calls("get_funds"), answers_the_last_message)
            self.turn.script(answers_the_last_message)
        else:
            set_knobs(
                self.engines.home, CLI[self.name], turn=STEER_MODE[self.name] if steers else "hang"
            )
        chat = self.chat(surface)
        body = {"message": FIRST, "conversation_id": chat, "surface": surface}
        if self.model_id is not None and surface == "chat":
            body["model_id"] = self.model_id
        response = signed_in(self.client.application, self.user).post(
            f"{API}/chat/stream", json=body, buffered=False
        )
        assert response.status_code == 200, response.get_data(as_text=True)
        chunks = iter(response.response)
        seen = ""
        if self.name == "api":
            assert self.turn.tool_started.wait(WAIT)
        else:
            marker = WORKING[self.name] if steers else "Working"
            while marker not in seen:
                chunk = next(chunks)
                seen += chunk.decode() if isinstance(chunk, bytes) else chunk
            set_knobs(self.engines.home, CLI[self.name], turn="happy")
        return Running(chat, response, chunks, seen)

    def follow_up(self, chat: int, message: str, choice: str, surface: str) -> dict[str, Any]:
        response = self.client.post(
            f"{API}/conversations/{chat}/queue",
            json={"message": message, "follow_up": choice, "surface": surface},
        )
        assert response.status_code == 201, response.get_data(as_text=True)
        return response.get_json()

    def let_go(self) -> None:
        """The API model's tool call returns; an engine fake goes on by itself."""
        if self.name == "api":
            self.turn.release.set()

    def ended(self, chat: int) -> bool:
        return not live_turns.busy(chat, self.user) and agent_db.list_queued(chat) == []


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> Iterator[None]:
    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    yield
    cleanup()


api_turn = api_tests.api_turn
engines = report_chat_tests.engines
client = report_chat_tests.client


@pytest.fixture(params=MODEL_KINDS)
def kind(request: pytest.FixtureRequest) -> Iterator[Kind]:
    agent_steering._reset_for_tests()
    live_turns._reset_for_tests()
    yield Kind(request.param, request)
    agent_steering._reset_for_tests()
    live_turns._reset_for_tests()


def user_rows(chat: int) -> list[tuple[str, bool]]:
    return [
        (row["content"], bool(row["sent_mid_turn"]))
        for row in agent_db.list_messages(chat)
        if row["role"] == "user"
    ]


def last_turn_surface(chat: int) -> str | None:
    return agent_routes._run_options_of(agent_routes._turn_question_row(chat)).surface


@pytest.mark.parametrize("surface", SURFACES)
def test_a_message_sent_mid_turn_is_steered_into_the_running_answer(kind: Kind, surface: str):
    running = kind.start(surface, steers=True)

    body = kind.follow_up(running.chat, STEERED, "steer", surface)

    assert (body["action"], body["held"]) == ("steer", None)
    kind.let_go()
    frames = running.frames()
    assert [frame["content"] for frame in frames if frame["type"] == "steered"] == [STEERED]
    assert [frame["type"] for frame in frames].count("done") == 1
    steered_at = next(i for i, frame in enumerate(frames) if frame["type"] == "steered")
    after = "".join(
        frame.get("delta", "") for frame in frames[steered_at:] if frame["type"] == "token"
    )
    assert f"Answering: {STEERED}" in after
    assert wait_until(lambda: kind.ended(running.chat), WAIT)
    assert user_rows(running.chat) == [(FIRST, False), (STEERED, True)]


@pytest.mark.parametrize("surface", SURFACES)
def test_a_queued_message_waits_through_stop_and_runs_as_the_next_turn(kind: Kind, surface: str):
    running = kind.start(surface, steers=False)

    body = kind.follow_up(running.chat, STEERED, "queue", surface)

    assert body["action"] == "queue" and body["started"] is False
    assert [item["content"] for item in body["queue"]] == [STEERED]
    turn = live_turns.running(running.chat, kind.user)
    assert turn is not None and turn.run_id
    stop = kind.client.post(f"{API}/chat/{turn.run_id}/cancel")
    assert stop.status_code == 200, stop.get_data(as_text=True)
    kind.let_go()
    frames = running.frames()
    assert "steered" not in [frame["type"] for frame in frames]
    assert wait_until(lambda: kind.ended(running.chat), WAIT)
    assert wait_until(lambda: len(agent_db.list_messages(running.chat)) >= 4, WAIT)
    assert user_rows(running.chat) == [(FIRST, False), (STEERED, False)]
    assert last_turn_surface(running.chat) == surface


@pytest.mark.parametrize("surface", SURFACES)
def test_stop_and_send_stops_the_turn_and_sends_the_message_next(kind: Kind, surface: str):
    running = kind.start(surface, steers=False)

    body = kind.follow_up(running.chat, RESTART, "restart", surface)

    assert (body["action"], body["held"]) == ("queue", "restart")
    kind.let_go()
    frames = running.frames()
    assert frames[-1] == {"type": "done", "reason": "cancelled"}
    assert wait_until(lambda: kind.ended(running.chat), WAIT)
    assert wait_until(lambda: len(agent_db.list_messages(running.chat)) >= 4, WAIT)
    assert user_rows(running.chat) == [(FIRST, False), (RESTART, False)]
    assert last_turn_surface(running.chat) == surface


def start_routine_run(kind: Kind) -> int:
    """A routine's run, which the server started on its own, mid-answer in its chat and as
    ready to take a message in as a trader's turn would be."""
    if kind.name == "api":
        kind.turn.script(calls("get_funds"), answers_the_last_message)
        kind.turn.script(answers_the_last_message)
    else:
        set_knobs(kind.engines.home, CLI[kind.name], turn=STEER_MODE[kind.name])
    chat = kind.chat("chat")
    with kind.client.application.app_context():
        outcome = agent_routes.start_unattended_turn(
            kind.user, chat, FIRST, {"trading_enabled": True}, agent_db.ROUTINE_ORIGIN
        )
    assert outcome.started, outcome
    if kind.name == "api":
        assert kind.turn.tool_started.wait(WAIT)

    def taking_messages() -> bool:
        turn = live_turns.running(chat, kind.user)
        if turn is None or not turn.run_id:
            return False
        tape, _ended, _full = turn.frames_after(0)
        return kind.name == "api" or WORKING[kind.name] in "".join(tape)

    assert wait_until(taking_messages, WAIT)
    if kind.name != "api":
        set_knobs(kind.engines.home, CLI[kind.name], turn="happy")
    return chat


def test_a_message_sent_while_a_routine_s_run_works_waits_for_a_turn_of_its_own(kind: Kind):
    chat = start_routine_run(kind)

    body = kind.follow_up(chat, STEERED, "steer", "chat")

    assert (body["action"], body["held"], body["started"]) == ("queue", None, False)
    assert not agent_steering.accepts(chat)
    turn = live_turns.running(chat, kind.user)
    assert turn is not None and turn.background
    stop = kind.client.post(f"{API}/chat/{turn.run_id}/cancel")
    assert stop.status_code == 200, stop.get_data(as_text=True)
    kind.let_go()
    assert wait_until(lambda: kind.ended(chat), WAIT)

    def answered() -> bool:
        rows = agent_db.list_messages(chat)
        return rows[-1]["role"] == "assistant" and STEERED in [row["content"] for row in rows]

    assert wait_until(answered, WAIT)
    rows = agent_db.list_messages(chat)
    assert user_rows(chat) == [(FIRST, False), (STEERED, False)]
    assert [(row["content"], row["origin"]) for row in rows if row["role"] == "user"] == [
        (FIRST, agent_db.ROUTINE_ORIGIN),
        (STEERED, None),
    ]
