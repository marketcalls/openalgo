"""The tool directory: an API chat lists its core tools whole and reaches the rest by name."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from agent_engines_harness import scratch_agent_db

from services.agent import tool_directory
from services.agent.engines import bridge_tools
from services.agent.tools import ToolContext

pytest.importorskip("agno")


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    yield
    cleanup()


def offered(surface: str = "chat", *, trading: bool = False) -> dict[str, Any]:
    """Every function a run on ``surface`` is offered, by name, as agno lists them."""
    from services.agent import builder

    builder.settings.set_trading_enabled(trading)
    context = ToolContext(api_key="k", conversation_id=7, surface=surface, trading_enabled=trading)
    state = builder.build_session_state(context)

    class RunContext:
        session_state = state
        run_id = "r"
        session_id = "s"

    toolkits = builder.tool_factory(context)(RunContext())
    return {name: f for toolkit in toolkits for name, f in toolkit.functions.items()}


def size(functions: dict[str, Any]) -> int:
    listed = [bridge_tools.prepare(function).to_dict() for function in functions.values()]
    return len(json.dumps(listed, separators=(",", ":"), ensure_ascii=False))


def call(functions: dict[str, Any], name: str, arguments: dict[str, Any] | None = None) -> str:
    return functions[tool_directory.CALL_TOOL].entrypoint(name=name, arguments=arguments)


@pytest.mark.usefixtures("store")
class TestListing:
    def test_a_chat_lists_the_core_and_names_the_rest(self, monkeypatch):
        directed = offered()
        monkeypatch.setattr(tool_directory, "behind_directory", list)
        whole = offered()

        assert {"get_quote", "get_history", "render_ui", "read_sdk_guide"} <= set(directed)
        behind = set(whole) - set(directed)
        assert {"get_depth", "get_option_chain", "plot_price_chart"} <= behind
        index = directed[tool_directory.DESCRIBE_TOOL].description or ""
        assert all(f"- {name}: " in index for name in behind)
        assert size(directed) < size(whole) / 2

    def test_every_tool_that_asks_the_trader_is_listed_whole(self):
        directed = offered(trading=True)

        assert "place_order" in directed
        asking = [name for name, f in directed.items() if bridge_tools.asks_a_person(f)]
        assert "place_order" in asking
        assert "no tool named place_order" in call(directed, "place_order", {})

    def test_the_chart_surface_keeps_every_tool_listed(self):
        charted = offered("chart")

        assert tool_directory.CALL_TOOL not in charted
        assert "get_option_chain" in charted


@pytest.mark.usefixtures("store")
class TestCalls:
    def test_call_tool_runs_a_tool_behind_it(self):
        assert '"rsi"' in call(offered(), "list_indicators", {})

    def test_a_refused_argument_says_to_call_again_through_call_tool(self):
        answer = call(offered(), "describe_indicator", {"nme": 1})

        assert "Missing: name" in answer
        assert answer.endswith("describe_indicator is reached only through call_tool.")

    def test_an_unknown_name_lists_the_tools_there_are(self):
        answer = call(offered(), "buy_everything")

        assert "buy_everything" in answer and "get_option_chain" in answer

    def test_describe_tools_answers_the_schemas_asked_for(self):
        directed = offered()

        answer = json.loads(
            directed[tool_directory.DESCRIBE_TOOL].entrypoint(names=["get_depth", "nope"])
        )

        (described,) = answer["tools"]
        assert described["name"] == "get_depth" and "symbol" in json.dumps(described["parameters"])
        assert answer["unknown"] == ["nope"]


class TestShown:
    def test_call_tool_is_shown_as_the_tool_it_ran(self):
        shown = tool_directory.shown(
            tool_directory.CALL_TOOL, {"name": "get_depth", "arguments": {"symbol": "SBIN"}}
        )

        assert shown == ("get_depth", {"symbol": "SBIN"})

    def test_any_other_call_is_shown_as_it_is(self):
        assert tool_directory.shown("get_quote", {"symbol": "SBIN"}) == (
            "get_quote",
            {"symbol": "SBIN"},
        )
        assert tool_directory.shown(tool_directory.CALL_TOOL, {"arguments": {}}) == (
            tool_directory.CALL_TOOL,
            {"arguments": {}},
        )

    def test_the_stream_names_the_tool_call_tool_ran(self):
        from types import SimpleNamespace

        from services.agent.stream import (
            EVENT_TOOL_CALL_COMPLETED,
            EVENT_TOOL_CALL_STARTED,
            EventTranslator,
        )

        seen: list[str] = []
        translator = EventTranslator(1, tool_frames=lambda name, _result: seen.append(name) or [])
        execution = SimpleNamespace(
            tool_name=tool_directory.CALL_TOOL,
            tool_call_id="c1",
            tool_args={"name": "get_depth", "arguments": {"symbol": "SBIN"}},
            result="depth",
        )

        started = translator.translate(
            SimpleNamespace(event=EVENT_TOOL_CALL_STARTED, tool=execution)
        )
        ended = translator.translate(
            SimpleNamespace(event=EVENT_TOOL_CALL_COMPLETED, tool=execution)
        )

        start = next(frame for frame in started if frame.FRAME_TYPE == "tool_start")
        end = next(frame for frame in ended if frame.FRAME_TYPE == "tool_end")
        assert (start.name, start.args) == ("get_depth", {"symbol": "SBIN"})
        assert end.name == "get_depth" and seen == ["get_depth"]
