"""The tool directory: core tools listed whole, the rest reached by name."""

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


def tools(*, directory: bool, trading: bool = False) -> bridge_tools.BridgeTools:
    from services.agent import builder

    builder.settings.set_trading_enabled(trading)
    context = ToolContext(
        api_key="k", conversation_id=7, trading_enabled=trading, web_search_enabled=False
    )
    return bridge_tools.engine_tools(context, approvals=True, directory=directory)


def size(listing: list[dict]) -> int:
    return len(json.dumps(listing, separators=(",", ":"), ensure_ascii=False))


@pytest.mark.usefixtures("store")
class TestListing:
    def test_the_core_is_listed_whole_and_the_rest_by_name(self):
        whole = tools(directory=False)
        directed = tools(directory=True)

        names = [entry["name"] for entry in directed.listing()]
        assert {"get_quote", "get_history", "compute_indicator", "read_sdk_guide"} <= set(names)
        assert names[-2:] == [tool_directory.DESCRIBE_TOOL, tool_directory.CALL_TOOL]
        behind = set(whole.names) - set(names)
        assert {"get_depth", "get_option_chain", "plot_price_chart"} <= behind
        index = directed.listing()[-2]["description"]
        assert all(f"- {name}: " in index for name in behind)
        assert size(directed.listing()) < size(whole.listing()) / 2

    def test_every_tool_that_asks_the_trader_is_listed_whole(self):
        directed = tools(directory=True, trading=True)

        listed = {entry["name"] for entry in directed.listing()}
        gated = {name for name in directed.names if directed.gate(name) is not None}
        assert "place_order" in gated and gated <= listed
        assert directed.gate(tool_directory.CALL_TOOL) is None

    def test_without_the_directory_nothing_changes(self):
        whole = tools(directory=False)

        assert tool_directory.CALL_TOOL not in whole.names
        assert "get_option_chain" in whole.names


@pytest.mark.usefixtures("store")
class TestCalls:
    def test_call_tool_runs_a_tool_behind_it(self):
        outcome = tools(directory=True).run(
            tool_directory.CALL_TOOL, {"name": "list_indicators", "arguments": {}}
        )

        assert outcome.is_error is False and '"rsi"' in outcome.text

    def test_a_refused_argument_says_to_call_again_through_call_tool(self):
        outcome = tools(directory=True).run(
            tool_directory.CALL_TOOL, {"name": "describe_indicator", "arguments": {"nme": 1}}
        )

        assert outcome.is_error is True
        assert "Missing: name" in outcome.text
        assert outcome.text.endswith("describe_indicator is reached only through call_tool.")

    def test_an_unknown_name_lists_the_tools_there_are(self):
        outcome = tools(directory=True).run(tool_directory.CALL_TOOL, {"name": "buy_everything"})

        assert outcome.is_error is True
        assert "buy_everything" in outcome.text and "get_option_chain" in outcome.text

    def test_a_listed_tool_is_not_behind_call_tool(self):
        outcome = tools(directory=True, trading=True).run(
            tool_directory.CALL_TOOL, {"name": "place_order", "arguments": {}}
        )

        assert outcome.is_error is True and "no tool named place_order" in outcome.text

    def test_describe_tools_answers_the_schemas_asked_for(self):
        outcome = tools(directory=True).run(
            tool_directory.DESCRIBE_TOOL, {"names": ["get_depth", "nope"]}
        )

        answer = json.loads(outcome.text)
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


class TestApiChat:
    @staticmethod
    def offered(surface: str) -> dict[str, Any]:
        from services.agent import builder

        context = ToolContext(api_key="k", conversation_id=7, surface=surface)
        state = builder.build_session_state(context)

        class RunContext:
            session_state = state
            run_id = "r"
            session_id = "s"

        toolkits = builder.tool_factory(context)(RunContext())
        return {name: f for toolkit in toolkits for name, f in toolkit.functions.items()}

    @pytest.mark.usefixtures("store")
    def test_a_chat_lists_the_core_and_reaches_the_rest_through_the_directory(self):
        offered = self.offered("chat")

        assert {"get_quote", "render_ui", tool_directory.CALL_TOOL} <= set(offered)
        assert "get_option_chain" not in offered
        index = offered[tool_directory.DESCRIBE_TOOL].description or ""
        assert "- get_option_chain: " in index
        ran = offered[tool_directory.CALL_TOOL].entrypoint(name="list_indicators", arguments={})
        assert '"rsi"' in ran

    @pytest.mark.usefixtures("store")
    def test_the_chart_surface_keeps_every_tool_listed(self):
        offered = self.offered("chart")

        assert tool_directory.CALL_TOOL not in offered
        assert "get_option_chain" in offered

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
