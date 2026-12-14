"""Every kind of model backtests the same way: one card, a report from the run's own numbers, no red step.

The trader asks for "a supertrend long only strategy on SBIN for 5 years,
daily, 10 lakh capital, 95 percent". An API model (scripted, through agno and
the tools as an API chat sends them), Claude Code and Codex (the fake engines,
calling the real bridge) each send a strategy that fails first, read the
error, send it fixed, and report from the result. The bars are the fixed ones
in ``test/fixtures/backtest``.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from agent_engines_harness import (
    bound_marker_walk,
    isolate,
    scratch_agent_db,
    set_knobs,
    wait_until,
)
from backtest_fixtures import example, fake_history

from services import history_service
from services.agent import bots, builder, tool_directory, viz_sink
from services.agent.backtest import card, store
from services.agent.frames import Viz
from services.agent.tools import SURFACE_CHART, ToolContext, agno_available

pytestmark = pytest.mark.skipif(not agno_available(), reason="the agno package is not installed")

USER = "backtest-models-trader"
MESSAGE = "backtest a supertrend long only strategy on SBIN for 5 years, daily, 10 lakh capital, 95 percent"
FIXED = example("supertrend_long")
BROKEN = FIXED.replace("self.period, self.multiplier", "length=self.period, factor=self.multiplier")
REPORTED = [
    "metrics.net_profit",
    "metrics.total_return_pct",
    "metrics.cagr_pct",
    "metrics.max_drawdown_pct",
    "metrics.trades",
    "metrics.win_rate_pct",
    "benchmark_return_pct",
]
NUMBER = re.compile(r"-?\d+(?:\.\d+)?")


def arguments(code: str) -> dict[str, Any]:
    return {
        "strategy_code": code,
        "start_date": "2021-01-01",
        "end_date": "2025-12-31",
        "capital": 1000000,
    }


def report(result: dict[str, Any]) -> str:
    """What the scripted API model writes from a result, the same paths the fake engines read."""
    said = []
    for path in REPORTED:
        value: Any = result
        for key in path.split("."):
            value = value.get(key) if isinstance(value, dict) else None
        said.append(f"{path} {value}")
    return "From the result: " + "; ".join(said) + "."


def numbers_in(text: str) -> set[float]:
    return {float(found) for found in NUMBER.findall(text)}


@pytest.fixture
def chat(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[int]:
    from database import agent_db

    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    monkeypatch.setattr(builder.settings, "is_trading_enabled", lambda **_k: False)
    monkeypatch.setattr(builder.settings, "is_mcp_enabled", lambda **_k: False)
    monkeypatch.setattr(history_service, "get_history", fake_history())
    monkeypatch.setattr(store, "ROOT", tmp_path / "agent_backtests")
    bots.set_skills(None, USER, ["backtesting"])
    created, failure = agent_db.create_conversation(USER, title="t")
    assert created is not None, failure
    yield int(created["id"])
    cleanup()


def context(chat: int, sink: list[Any]) -> ToolContext:
    """The built-in bot's run, with the backtesting skill the chat fixture turned on."""
    asked = ToolContext(
        api_key="k",
        conversation_id=chat,
        user_id=USER,
        web_search_enabled=False,
        extras={viz_sink.SINK_KEY: sink},
    )
    return bots.scoped(asked, bots.builtin())


@dataclass
class Turn:
    """What a trader saw of one turn: each step's result and whether it went red, the cards, the answer."""

    steps: list[tuple[str, bool]]
    cards: list[dict[str, Any]]
    answer: str


def tool_results(messages: list[Any]) -> list[dict[str, Any]]:
    return [
        json.loads(str(item.content).split("\n<generated_code", 1)[0])
        for item in messages
        if getattr(item, "role", "") == "tool"
    ]


def scripted_model() -> Any:
    """An API model that sends the broken strategy, then the fixed one, then reports the last result."""
    from agno.models.base import Model
    from agno.models.response import ModelResponse

    @dataclass
    class Scripted(Model):
        id: str = "scripted"
        name: str = "Scripted"
        provider: str = "Scripted"

        def reply(self, messages: list[Any]) -> Any:
            seen = tool_results(messages)
            if len(seen) < 2:
                code = BROKEN if not seen else FIXED
                call = {
                    "id": f"call_{len(seen) + 1}",
                    "type": "function",
                    "function": {"name": "run_backtest", "arguments": json.dumps(arguments(code))},
                }
                return ModelResponse(role="assistant", tool_calls=[call])
            return ModelResponse(role="assistant", content=report(seen[-1]))

        def invoke(self, *args: Any, messages: list[Any], **kwargs: Any) -> Any:
            return self.reply(messages)

        async def ainvoke(self, *args: Any, messages: list[Any], **kwargs: Any) -> Any:
            return self.reply(messages)

        def invoke_stream(self, *args: Any, messages: list[Any], **kwargs: Any) -> Any:
            yield self.reply(messages)

        async def ainvoke_stream(self, *args: Any, messages: list[Any], **kwargs: Any) -> Any:
            yield self.reply(messages)

        def _parse_provider_response(self, response: Any, **kwargs: Any) -> Any:
            return response

        def _parse_provider_response_delta(self, response: Any) -> Any:
            return response

    return Scripted()


def api_turn(chat: int) -> Turn:
    from agno.agent import Agent

    sink: list[Any] = []
    tools = tool_directory.as_sent("chat", builder.run_toolkits(context(chat, sink)))
    agent = Agent(model=scripted_model(), tools=tools)
    steps: list[tuple[str, bool]] = []
    answer = ""
    for event in agent.run(MESSAGE, stream=True, stream_events=True):
        name = type(event).__name__
        tool = getattr(event, "tool", None)
        content = getattr(event, "content", None)
        if name == "ToolCallCompletedEvent" and tool is not None:
            steps.append((str(tool.result), not tool.tool_call_error))
        elif name == "RunContentEvent" and isinstance(content, str):
            answer += content
    frames = viz_sink.drain(sink)
    return Turn(
        steps,
        [frame.spec for frame in frames if isinstance(frame, Viz) and frame.kind == card.KIND],
        answer,
    )


@pytest.fixture
def engines(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Any]:
    from services.agent.engines import discovery
    from services.agent.engines import run as engine_run
    from utils import stream_registry

    (tmp_path / "engines").mkdir()
    iso = isolate(monkeypatch, tmp_path / "engines", fakes=("claude", "codex"))
    bound_marker_walk(monkeypatch, tmp_path)
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "log"))
    engine_run.reset_state()
    stream_registry._reset_for_tests()
    discovery.request_refresh()
    assert wait_until(lambda: not discovery.snapshot().refreshing, 60)
    for kind in ("claude_code", "codex"):
        state = discovery.current_state(kind)
        assert state is not None and state.installed is True, state
    yield iso
    engine_run.reset_state()
    discovery.reset_state()
    stream_registry._reset_for_tests()


def engine_turn(chat: int, iso: Any, kind: str) -> Turn:
    from services.agent import stream as agent_stream
    from services.agent.engines import bridge_host
    from services.agent.engines import run as engine_run
    from services.agent.engines.turn import TurnRequest

    script = [{"tool": "run_backtest", "args": arguments(code)} for code in (BROKEN, FIXED)]
    set_knobs(
        iso.home,
        "claude" if kind == "claude_code" else "codex",
        turn="bridge-script",
        script=script,
        report=REPORTED,
    )
    bridge_host.stop()
    session = bridge_host.open_session(context(chat, []), defer_tools=kind == "claude_code")
    try:
        turn = TurnRequest(
            engine_kind=kind,
            conversation_id=chat,
            message=MESSAGE,
            system_prompt="SYSTEM PROMPT FIXTURE",
            user_message_id=7,
            bridge=session,
        )
        run = engine_run.claim_turn(turn)
        frames = [
            json.loads(line[len("data: ") :])
            for chunk in agent_stream.stream_engine_turn(run)
            for line in chunk.splitlines()
            if line.startswith("data: ")
        ]
    finally:
        session.close()
        bridge_host.stop()
    steps = [
        (json.dumps(frame["result"]), frame["ok"])
        for frame in frames
        if frame["type"] == "tool_end"
    ]
    cards = [
        frame["spec"] for frame in frames if frame["type"] == "viz" and frame["kind"] == card.KIND
    ]
    answer = "".join(frame["delta"] for frame in frames if frame["type"] == "token")
    return Turn(steps, cards, answer)


@pytest.mark.parametrize("kind", ["api", "claude_code", "codex"])
def test_every_model_fixes_its_first_error_draws_one_card_and_reports_only_the_results_numbers(
    request: pytest.FixtureRequest, chat: int, kind: str
) -> None:
    if kind == "api":
        turn = api_turn(chat)
    else:
        turn = engine_turn(chat, request.getfixturevalue("engines"), kind)

    assert [ok for _result, ok in turn.steps] == [True, True], "a step went red"
    failed, ran = (result for result, _ok in turn.steps)
    assert "TypeError" in failed and "length" in failed and "3 failed tries" in failed
    (shown,) = turn.cards
    assert shown["strategy"] == "SupertrendLong" and shown["symbol"] == "SBIN"
    assert shown["position_size"] == "95% of equity per trade"
    assert shown["capital"] == 1000000
    assert turn.answer.startswith("From the result: metrics.net_profit ")
    assert "None" not in turn.answer
    assert numbers_in(turn.answer) <= numbers_in(ran), turn.answer
    assert numbers_in(turn.answer) <= numbers_in(
        json.dumps(shown["metrics"]) + str(shown["benchmark_return_pct"])
    )
    kept = store.runs(USER)
    assert len(kept) == 2


@pytest.mark.parametrize("kind", ["api", "claude_code", "codex"])
def test_the_trading_panel_offers_backtesting_only_with_the_built_in_bots_switch(
    chat: int, kind: str
) -> None:
    from services.agent.engines import bridge_tools

    def offered() -> set[str]:
        asked = ToolContext(
            api_key="k",
            conversation_id=chat,
            user_id=USER,
            web_search_enabled=False,
            surface=SURFACE_CHART,
        )
        scoped = bots.scoped(asked, bots.builtin())
        if kind == "api":
            sent = tool_directory.as_sent(SURFACE_CHART, builder.run_toolkits(scoped))
            return {name for kit in sent for name in kit.functions}
        tools = bridge_tools.engine_tools(scoped, (), approvals=True)
        return {entry["name"] for entry in tools.listing(defer=kind == "claude_code")}

    assert {"run_backtest", "indicator_help"} <= offered()
    bots.set_skills(None, USER, [])
    assert not {"run_backtest", "indicator_help"} & offered()
