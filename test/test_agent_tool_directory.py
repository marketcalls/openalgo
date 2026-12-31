"""The tool directory: an API chat lists its core tools whole and reaches the rest by name."""

from __future__ import annotations

import itertools
import json
import re
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import jsonschema
import pytest
from agent_engines_harness import scratch_agent_db

from services.agent import prompts, tool_directory
from services.agent.engines import bridge_tools
from services.agent.engines.bridge_tools import ToolOutcome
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
    run_context = SimpleNamespace(session_state=state, run_id="r", session_id="s")
    toolkits = builder.tool_factory(context)(run_context)
    return {name: f for toolkit in toolkits for name, f in toolkit.functions.items()}


def whole(monkeypatch: pytest.MonkeyPatch, surface: str = "chat", **kwargs: Any) -> dict[str, Any]:
    """What ``offered`` would give with nothing behind the directory."""
    with monkeypatch.context() as patch:
        patch.setattr(tool_directory, "behind_directory", list)
        return offered(surface, **kwargs)


def size(functions: dict[str, Any]) -> int:
    listed = [bridge_tools.prepare(function).to_dict() for function in functions.values()]
    return len(json.dumps(listed, separators=(",", ":"), ensure_ascii=False))


def call(
    functions: dict[str, Any], name: str, arguments: dict[str, Any] | None = None
) -> ToolOutcome:
    """``call_tool`` run the way agno runs a model's call, with its preparation and guard."""
    prepared = bridge_tools.prepare(functions[tool_directory.CALL_TOOL])
    return bridge_tools.run_function(prepared, {"name": name, "arguments": arguments or {}})


@pytest.mark.usefixtures("store")
class TestListing:
    def test_a_chat_lists_the_core_and_names_the_rest(self, monkeypatch):
        directed = offered()
        every = whole(monkeypatch)

        assert {"get_quote", "get_history", "render_ui", "read_sdk_guide"} <= set(directed)
        behind = set(every) - set(directed)
        assert {"get_depth", "get_option_chain"} <= behind
        index = directed[tool_directory.DESCRIBE_TOOL].description or ""
        assert all(f"- {name}: " in index for name in behind)
        assert size(directed) < size(every) * 0.75

    def test_a_question_to_the_trader_is_listed_whole_so_the_turn_ends_with_it(self):
        from services.agent.tools.ask import ASK_TOOL

        assert offered()[ASK_TOOL].stop_after_tool_call is True

    @pytest.mark.parametrize("surface", ["chat", "chart"])
    def test_every_tool_the_prompt_names_is_listed_whole(self, monkeypatch, surface):
        directed = offered(surface, trading=True)
        every = whole(monkeypatch, surface, trading=True)
        text = "\n".join(
            prompts.build_system_prompt(surface=surface, trading_enabled=t, analyzer_mode=a)
            for t, a in itertools.product((False, True), repeat=2)
        )

        named = {name for name in every if re.search(rf"\b{re.escape(name)}\b", text)}

        assert named, "the prompt names no tool"
        assert named - set(directed) == set()

    def test_every_tool_that_asks_the_trader_is_listed_whole(self, monkeypatch):
        directed = offered(trading=True)
        every = whole(monkeypatch, trading=True)

        asking = {name for name, f in every.items() if bridge_tools.asks_a_person(f)}

        assert "place_order" in asking
        assert asking <= set(directed)
        refused = call(directed, "place_order")
        assert refused.is_error and "no tool named place_order" in refused.text

    def test_the_chart_surface_lists_its_chart_tools_whole_behind_the_directory(self):
        chart = offered("chart")
        drawing = {"read_chart", "draw_levels", "draw_zone", "draw_trendline", "clear_drawings"}

        assert tool_directory.CALL_TOOL in chart
        assert drawing <= set(chart)

    def test_the_voice_surface_keeps_every_tool_listed(self, monkeypatch):
        assert set(offered("voice")) == set(whole(monkeypatch, "voice"))
        assert tool_directory.CALL_TOOL not in offered("voice")


@pytest.mark.usefixtures("store")
class TestSchemas:
    def test_call_tool_takes_any_arguments_a_tool_behind_it_needs(self):
        prepared = bridge_tools.prepare(offered()[tool_directory.CALL_TOOL])
        schema = prepared.to_dict()["parameters"]

        jsonschema.validate(
            {"name": "get_depth", "arguments": {"symbol": "SBIN", "exchange": "NSE", "depth": 5}},
            schema,
        )
        jsonschema.validate(
            {"name": "plot", "arguments": {"symbols": ["SBIN"], "on": True}}, schema
        )

    def test_describe_tools_is_held_to_its_limit(self):
        prepared = bridge_tools.prepare(offered()[tool_directory.DESCRIBE_TOOL])
        schema = prepared.to_dict()["parameters"]

        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate({"names": ["a"] * (tool_directory.MAX_DESCRIBED + 1)}, schema)


@pytest.mark.usefixtures("store")
class TestCalls:
    def test_call_tool_runs_a_tool_behind_it(self):
        from agno.tools.toolkit import Toolkit

        def depth_of(symbol: str) -> str:
            """The order book of one symbol.

            Args:
                symbol: The trading symbol.
            """
            return f"depth of {symbol}"

        sent = tool_directory.behind_directory([Toolkit(name="market", tools=[depth_of])])
        functions = {name: f for toolkit in sent for name, f in toolkit.functions.items()}

        assert "depth_of" not in functions
        assert call(functions, "depth_of", {"symbol": "SBIN"}) == ToolOutcome("depth of SBIN")

    def test_a_guess_before_the_schema_answers_the_schema_and_runs_nothing(self):
        outcome = call(offered(), "get_depth", {"symbl": "SBIN"})

        answer = json.loads(outcome.text)
        assert outcome.is_error
        assert answer["tool_details_loaded"] == "get_depth"
        assert "symbol" in json.dumps(answer["parameters"])
        assert answer["next_step"].startswith("Nothing ran. Call call_tool again now")

    def test_a_refused_argument_after_the_schema_is_a_failed_call_that_says_to_go_through_call_tool(
        self,
    ):
        functions = offered()
        call(functions, "get_depth", {"symbl": "SBIN"})

        outcome = call(functions, "get_depth", {"symbl": "SBIN"})

        assert outcome.is_error
        assert outcome.text.endswith("get_depth is reached only through call_tool.")

    def test_an_unknown_name_is_a_failed_call_that_lists_the_tools_there_are(self):
        outcome = call(offered(), "buy_everything")

        assert outcome.is_error
        assert "buy_everything" in outcome.text and "get_option_chain" in outcome.text

    def test_describe_tools_answers_the_schemas_asked_for(self):
        prepared = bridge_tools.prepare(offered()[tool_directory.DESCRIBE_TOOL])

        outcome = bridge_tools.run_function(prepared, {"names": ["get_depth", "nope"]})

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

    def test_the_stream_names_the_tool_call_tool_ran(self):
        from services.agent.frames import ToolEnd, ToolStart
        from services.agent.stream import (
            EVENT_TOOL_CALL_COMPLETED,
            EVENT_TOOL_CALL_STARTED,
            EventTranslator,
        )

        seen: list[str] = []

        def tool_frames(name: str, _result: Any) -> list[Any]:
            seen.append(name)
            return []

        translator = EventTranslator(1, tool_frames=tool_frames)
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

        start = next(frame for frame in started if isinstance(frame, ToolStart))
        end = next(frame for frame in ended if isinstance(frame, ToolEnd))
        assert (start.name, start.args) == ("get_depth", {"symbol": "SBIN"})
        assert end.name == "get_depth" and seen == ["get_depth"]
