"""Messages sent into an API model's running turn, through a real agno run.

A scripted model stands in for the provider: it answers each model request
from a script and keeps the messages it was sent, so a test reads exactly what
the model saw and when. No network, no key.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

import pytest

pytest.importorskip("agno")

from agno.agent import Agent  # noqa: E402
from agno.db.in_memory import InMemoryDb  # noqa: E402
from agno.models.base import Model  # noqa: E402
from agno.models.response import ModelResponse  # noqa: E402
from agno.tools import tool  # noqa: E402

from services.agent import steering as agent_steering  # noqa: E402
from services.agent import stream as agent_stream  # noqa: E402
from services.agent.frames import Question  # noqa: E402

CHAT = 7
WAIT = 10


@pytest.fixture(autouse=True)
def clean_registry() -> Iterator[None]:
    agent_steering._reset_for_tests()
    yield
    agent_steering._reset_for_tests()


Reply = Callable[[list[tuple[str, str]]], ModelResponse]


@dataclass
class Scripted(Model):
    """Answers request ``n`` with ``script[n](messages)``; ``seen`` keeps what each request sent."""

    id: str = "scripted"
    name: str = "Scripted"
    provider: str = "Scripted"
    script: list[Reply] = field(default_factory=list)
    seen: list[list[tuple[str, str]]] = field(default_factory=list)

    def _reply(self, messages: Any) -> ModelResponse:
        sent = [(message.role, message.get_content_string()) for message in messages or []]
        self.seen.append(sent)
        return self.script[len(self.seen) - 1](sent)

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


def calls(*names: str) -> Reply:
    batch = [
        {"id": f"call_{index}", "type": "function", "function": {"name": name, "arguments": "{}"}}
        for index, name in enumerate(names)
    ]
    return lambda _sent: ModelResponse(role="assistant", tool_calls=batch)


def says(text: str) -> Reply:
    return lambda _sent: ModelResponse(role="assistant", content=text)


def answers_the_last_message(_sent: list[tuple[str, str]]) -> ModelResponse:
    asked = [content for role, content in _sent if role == "user"]
    words = asked[-1].split("\n\nRIGHT NOW\n", 1)[0]
    return ModelResponse(role="assistant", content=f"Answering: {words}")


def steered_turn(model: Scripted, tools: list[Any]) -> tuple[Agent, agent_steering.Steering]:
    agent = Agent(
        model=model,
        tools=tools,
        db=InMemoryDb(),
        add_history_to_context=True,
        telemetry=False,
    )
    return agent, agent_steering.open_turn(CHAT)


def frames_of(chunks: Iterator[str]) -> list[dict[str, Any]]:
    return [json.loads(chunk[len("data: ") :]) for chunk in chunks if chunk.startswith("data: ")]


def run(agent: Agent, steering: agent_steering.Steering, message: str) -> list[dict[str, Any]]:
    return frames_of(
        agent_stream.stream_run(
            agent, message, conversation_id=CHAT, session_id="s-1", user_id="u", steering=steering
        )
    )


def in_background(work: Callable[[], list[dict[str, Any]]]) -> Callable[[], list[dict[str, Any]]]:
    out: list[list[dict[str, Any]]] = []
    thread = threading.Thread(target=lambda: out.append(work()), daemon=True)
    thread.start()

    def result() -> list[dict[str, Any]]:
        thread.join(WAIT)
        assert out, "the turn did not end"
        return out[0]

    return result


def kinds(frames: list[dict[str, Any]]) -> list[str]:
    return [frame["type"] for frame in frames]


def test_a_message_sent_during_a_tool_batch_is_taken_in_after_the_whole_batch():
    started, release = threading.Event(), threading.Event()

    @tool
    def get_funds() -> str:
        """The trader's funds."""
        started.set()
        release.wait(WAIT)
        return "100"

    @tool
    def get_positions() -> str:
        """The trader's positions."""
        return "NIFTY 50 lots"

    model = Scripted(script=[calls("get_funds", "get_positions"), answers_the_last_message])
    agent, steering = steered_turn(model, [get_funds, get_positions])
    frames = in_background(lambda: run(agent, steering, "Check my funds"))

    assert started.wait(WAIT)
    assert agent_steering.steer(CHAT, "Also show my positions")
    release.set()
    seen = frames()

    assert [role for role, _content in model.seen[1][-4:]] == ["assistant", "tool", "tool", "user"]
    assert model.seen[1][-1] == ("user", "Also show my positions")
    tool_ends = [index for index, frame in enumerate(seen) if frame["type"] == "tool_end"]
    steered = kinds(seen).index("steered")
    assert len(tool_ends) == 2 and steered > max(tool_ends)
    assert seen[steered]["content"] == "Also show my positions"
    reply = "".join(frame["delta"] for frame in seen[steered:] if frame["type"] == "token")
    assert reply == "Answering: Also show my positions"
    assert kinds(seen).count("start") == 1 and seen[-1] == {"type": "done", "reason": "stop"}
    assert not agent_steering.steer(CHAT, "Too late")


def test_messages_sent_while_the_answer_is_written_carry_the_turn_on():
    def writes_while_two_more_arrive(_sent: list[tuple[str, str]]) -> ModelResponse:
        assert agent_steering.steer(CHAT, "And the holdings")
        assert agent_steering.steer(CHAT, "Sorted by value")
        return ModelResponse(role="assistant", content="Funds are 100.")

    model = Scripted(script=[writes_while_two_more_arrive, answers_the_last_message])
    agent, steering = steered_turn(model, [])

    seen = run(agent, steering, "Check my funds")

    assert [frame["content"] for frame in seen if frame["type"] == "steered"] == [
        "And the holdings",
        "Sorted by value",
    ]
    assert ("user", "Check my funds") in model.seen[1]
    assert ("assistant", "Funds are 100.") in model.seen[1]
    assert model.seen[1][-1] == ("user", "And the holdings\n\nSorted by value")
    steered = kinds(seen).index("steered")
    before = "".join(frame["delta"] for frame in seen[:steered] if frame["type"] == "token")
    after = "".join(frame["delta"] for frame in seen[steered:] if frame["type"] == "token")
    assert before == "Funds are 100."
    assert after == "Answering: And the holdings\n\nSorted by value"
    assert kinds(seen).count("start") == 1
    assert kinds(seen).count("done") == 1 and seen[-1]["reason"] == "stop"


def test_an_order_the_carried_on_run_asks_for_is_approved_on_that_run():
    placed: list[str] = []

    @tool(requires_confirmation=True)
    def place_order() -> str:
        """Place the trader's order."""
        placed.append("NIFTY")
        return "Order placed"

    def writes_while_an_order_is_asked_for(_sent: list[tuple[str, str]]) -> ModelResponse:
        assert agent_steering.steer(CHAT, "Buy one lot of NIFTY")
        return ModelResponse(role="assistant", content="Funds are 100.")

    model = Scripted(
        script=[writes_while_an_order_is_asked_for, calls("place_order"), says("Bought one lot.")]
    )
    agent, steering = steered_turn(model, [place_order])

    seen = run(agent, steering, "Check my funds")

    confirm = seen[-1]
    assert confirm["type"] == "confirm"
    assert confirm["run_id"] != seen[0]["run_id"]
    resumed = frames_of(
        agent_stream.stream_continue(
            agent,
            run_id=confirm["run_id"],
            session_id="s-1",
            conversation_id=CHAT,
            decisions={item["tool_call_id"]: True for item in confirm["requirements"]},
            user_id="u",
        )
    )
    assert placed == ["NIFTY"]
    assert "".join(frame.get("delta", "") for frame in resumed if frame["type"] == "token") == (
        "Bought one lot."
    )
    assert resumed[-1] == {"type": "done", "reason": "stop"}


def test_a_stop_sent_as_the_turn_carries_on_ends_the_run_it_carries_on_into(
    monkeypatch: pytest.MonkeyPatch,
):
    def writes_while_another_arrives(_sent: list[tuple[str, str]]) -> ModelResponse:
        assert agent_steering.steer(CHAT, "And the holdings")
        return ModelResponse(role="assistant", content="Funds are 100.")

    model = Scripted(script=[writes_while_another_arrives, answers_the_last_message])
    agent, steering = steered_turn(model, [])
    carry_on = agent_stream.EventTranslator.follow_on_frames

    def stopped_as_it_carries_on(self: agent_stream.EventTranslator, texts: list[str]) -> list[Any]:
        frames = carry_on(self, texts)
        agent_stream.request_cancel(agent, self.run_id)
        return frames

    monkeypatch.setattr(agent_stream.EventTranslator, "follow_on_frames", stopped_as_it_carries_on)

    seen = run(agent, steering, "Check my funds")

    assert [frame["content"] for frame in seen if frame["type"] == "steered"] == [
        "And the holdings"
    ]
    assert seen[-1] == {"type": "done", "reason": "cancelled"}
    assert kinds(seen).count("done") == 1
    assert len(model.seen) == 1


def test_a_stop_reaches_the_run_the_turn_carried_on_into():
    steering = agent_steering.Steering(CHAT)
    agent_steering.name_turn(steering, "first-run")
    steering.running("follow-on-run")

    assert agent_steering.run_to_cancel("first-run") == "follow-on-run"
    assert steering.cancelled and not steering.put("After the stop")


@dataclass
class Event:
    event: str
    run_id: str = "run-1"
    session_id: str = "s-1"
    tool: Any = None
    metrics: Any = None
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0


def test_a_turn_that_asked_the_trader_takes_nothing_more_in():
    asked = Question(id="q", questions=({"question": "Which expiry?", "options": []},))
    steering = agent_steering.open_turn(CHAT)
    translator = agent_stream.EventTranslator(
        CHAT, tool_frames=lambda _name, _result: [asked], steering=steering
    )
    done = type("Tool", (), {"tool_name": "ask_trader", "tool_call_id": "c1", "result": "ok"})()

    translator.translate(Event("RunStarted"))
    assert agent_steering.steer(CHAT, "Weekly, and what about BANKNIFTY?")
    translator.translate(Event("ToolCallCompleted", tool=done))
    closing = translator.translate(Event("RunCompleted"))

    assert translator.take_follow_on() == []
    assert kinds([frame.to_dict() for frame in closing])[-1] == "done"
    assert not agent_steering.steer(CHAT, "Another")


def test_a_paused_run_takes_nothing_more_in():
    steering = agent_steering.open_turn(CHAT)
    translator = agent_stream.EventTranslator(CHAT, steering=steering)

    translator.translate(Event("RunStarted"))
    translator.translate(Event("RunPaused"))

    assert not agent_steering.steer(CHAT, "While it waits for approval")


@dataclass
class Metrics:
    input_tokens: int
    output_tokens: int
    total_tokens: int
    cache_read_tokens: int = 0
    reasoning_tokens: int = 0
    time_to_first_token: Any = None


def test_the_turns_usage_counts_every_run_it_took():
    steering = agent_steering.open_turn(CHAT)
    translator = agent_stream.EventTranslator(CHAT, model="gpt-test", steering=steering)
    translator.translate(Event("RunStarted"))
    assert agent_steering.steer(CHAT, "And the holdings")

    first = translator.translate(Event("RunCompleted", metrics=Metrics(100, 10, 110)))
    assert translator.take_follow_on() == ["And the holdings"]
    assert "done" not in kinds([frame.to_dict() for frame in first])
    last = translator.translate(Event("RunCompleted", run_id="run-2", metrics=Metrics(50, 5, 55)))

    usage = [frame.to_dict() for frame in last if frame.to_dict()["type"] == "usage"][-1]
    assert (usage["input_tokens"], usage["output_tokens"], usage["total_tokens"]) == (150, 15, 165)
    assert kinds([frame.to_dict() for frame in last])[-1] == "done"
