"""No dead ends on any kind of model, the /trading Assistant panel included.

A model that calls a tool before it has the tool's schema gets the schema back
and a neutral step, never a red one; the option chain and Greeks, the payoff,
straddle, price and open interest charts and the skill tools are sent whole to
an engine, and the rest load with one lookup. A call with no arguments to a tool
whose bare call would change something or mean nothing runs nothing. An
ability a switch keeps off names that switch and its page, and a card with a
button opens it. A tool that can do the job is used, never handed back to the
trader as a script.

Each model is played by a script: where its kind has not been sent a tool's
schema, it guesses the call with no arguments first, as a model did in the
chats that showed the red steps.
"""

from __future__ import annotations

import functools
import json
import os
import re
import sys
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, fields, replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from agent_engines_harness import (
    bound_marker_walk,
    isolate,
    scratch_agent_db,
    set_knobs,
    wait_until,
)

from services.agent import (
    bots,
    builder,
    chat_bridge,
    inbox,
    prompts,
    switches,
    tool_directory,
    tool_guard,
    viz_sink,
)
from services.agent import stream as agent_stream
from services.agent import tools as agent_tools
from services.agent.commands.levels import CommandGrant
from services.agent.engines import bridge_host, bridge_tools, discovery
from services.agent.engines import run as engine_run
from services.agent.engines.claude import SPEC as CLAUDE_SPEC
from services.agent.engines.claude_stream import ClaudeStream
from services.agent.engines.turn import TurnRequest
from services.agent.skills import registry as skill_registry
from services.agent.tools import SURFACE_CHART, SURFACE_CHAT, ToolContext, agno_available
from utils import stream_registry

pytestmark = pytest.mark.skipif(not agno_available(), reason="the agno package is not installed")

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "fixtures", "engines"))
from mcp_stdio_client import StdioMcpClient  # noqa: E402

USER = "no-dead-ends-trader"
#: The /trading Assistant panel runs the default agent on the chart surface.
MODEL_KINDS = ("api", "claude_code", "codex", "trading_panel")
LEGS = [
    {"symbol": "NIFTY28NOV2524500CE", "side": "SELL"},
    {"symbol": "NIFTY28NOV2523900PE", "side": "SELL"},
]
#: Each common F&O question, as the calls a model makes to answer it.
QUESTIONS: dict[str, list[tuple[str, dict[str, Any]]]] = {
    "OI chart for the current week": [
        ("get_expiry_dates", {"symbol": "NIFTY", "exchange": "NFO", "instrument_type": "options"}),
        (
            "plot_open_interest",
            {"underlying": "NIFTY", "exchange": "NSE_INDEX", "expiry_date": "28NOV25"},
        ),
    ],
    "ATM straddle chart": [
        ("plot_combined_premium", {"underlying": "NIFTY", "expiry_date": "current_week"}),
    ],
    "payoff of a short strangle": [
        (
            "get_option_symbol",
            {
                "underlying": "NIFTY",
                "exchange": "NSE_INDEX",
                "expiry_date": "28NOV25",
                "offset": "OTM5",
                "option_type": "CE",
            },
        ),
        (
            "get_option_chain",
            {"underlying": "NIFTY", "exchange": "NSE_INDEX", "expiry_date": "28NOV25"},
        ),
        ("plot_payoff", {"legs": LEGS}),
    ],
    "depth of a stock": [("get_depth", {"symbol": "SBIN", "exchange": "NSE"})],
    "skill lookup": [
        ("get_skill_instructions", {"skill_name": "openscript"}),
        (
            "get_skill_reference",
            {"skill_name": "openscript", "reference_path": "reference/pitfalls.md"},
        ),
    ],
}
#: The tool methods that would reach a broker, each answered here with a stub card.
STUBBED = {
    "get_expiry_dates": ("services.agent.tools.symbols", "SymbolsToolkit"),
    "get_option_symbol": ("services.agent.tools.options", "OptionsToolkit"),
    "get_option_chain": ("services.agent.tools.options", "OptionsToolkit"),
    "get_option_greeks": ("services.agent.tools.options", "OptionsToolkit"),
    "plot_open_interest": ("services.agent.tools.viz", "VizToolkit"),
    "plot_combined_premium": ("services.agent.tools.option_viz", "OptionVizToolkit"),
    "plot_payoff": ("services.agent.tools.option_viz", "OptionVizToolkit"),
    "get_depth": ("services.agent.tools.market", "MarketToolkit"),
    "stream_quotes": ("services.agent.tools.live", "LiveToolkit"),
}
GREY, GREEN, RED = "grey", "green", "red"
#: The tools whose every argument is optional and whose call with none is a whole
#: request, with what it does then. Every other such tool refuses a bare call.
RUNS_BARE = {
    "list_indicators": "lists the whole indicator catalogue, read-only",
    "analyse_chart": "reads the chart on screen",
    "find_patterns": "finds candle patterns on the chart on screen",
    "list_chart_indicators": "lists the indicators the chart can draw",
    "draw_levels": "draws support and resistance on the chart on screen",
    "draw_trendline": "draws a trendline on the chart on screen",
    "draw_zone": "draws a demand or supply zone on the chart on screen",
    "clear_drawings": "clears the agent's drawings from the chart on screen",
    "get_funds": "reads the account's funds, with its card",
    "get_positions": "reads every open position, with its card",
    "get_holdings": "reads every holding, with its card",
    "get_orderbook": "reads the day's order book, with its card",
    "usage_report": "reads this week's agent usage, read-only",
}
#: Of those, the ones an engine is offered: the chart tools stay on the chart.
RUNS_BARE_ON_ENGINES = frozenset(
    {
        "list_indicators",
        "get_funds",
        "get_positions",
        "get_holdings",
        "get_orderbook",
        "usage_report",
    }
)


def _stub(method: Any) -> Any:
    @functools.wraps(method)
    def answered(self: Any, *args: Any, **kwargs: Any) -> str:
        if method.__name__.startswith(("plot_", "stream_")):
            viz_sink.emit(self._sink, tool=method.__name__, kind="stub", spec={}, title="stub")
        return json.dumps({"tool": method.__name__, "ok": True})

    return answered


@pytest.fixture
def chat(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[int]:
    """A trader's chat in a scratch store, trading and connectors off, every broker
    read stubbed with its real signature."""
    import importlib

    from database import agent_db

    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    monkeypatch.setattr(builder.settings, "is_trading_enabled", lambda **_k: False)
    monkeypatch.setattr(builder.settings, "is_mcp_enabled", lambda **_k: False)
    for tool, (module, attr) in STUBBED.items():
        cls = getattr(importlib.import_module(module), attr)
        monkeypatch.setattr(cls, tool, _stub(getattr(cls, tool)))
    created, failure = agent_db.create_conversation(USER, title="t")
    assert created is not None, failure
    bridge_host.stop()
    yield int(created["id"])
    bridge_host.stop()
    cleanup()


def _context(chat: int, surface: str = SURFACE_CHAT, **fields: Any) -> ToolContext:
    """A run whose bot has every shipped skill on, unless the test names its skills."""
    fields.setdefault("skills", skill_registry.builtin_names())
    return ToolContext(
        api_key="k",
        conversation_id=chat,
        user_id=USER,
        surface=surface,
        web_search_enabled=False,
        extras={viz_sink.SINK_KEY: fields.pop("sink", viz_sink.new_sink())},
        **fields,
    )


def _tool_payload(block: str) -> dict[str, Any]:
    """The JSON inside a ``<tool_result>`` block."""
    lines = block.strip().splitlines()
    assert lines[0].startswith("<tool_result") and lines[-1] == "</tool_result>"
    payload: dict[str, Any] = json.loads("\n".join(lines[1:-1]))
    return payload


def api_toolkits(context: ToolContext) -> list[Any]:
    """The toolkits agno is handed for one run, through the tool factory as
    ``build_agent`` wires it."""
    state = builder.build_session_state(context)
    run = SimpleNamespace(session_state=state, run_id=None, session_id=None)
    factory = builder.tool_factory(replace(context, mcp_enabled=bool(state["mcp_enabled"])))
    return factory(run)


def colour(frame: dict[str, Any]) -> str:
    """How the chat draws a finished step."""
    if frame["ok"]:
        return GREEN
    return GREY if frame.get("loaded") else RED


@dataclass
class Turn:
    """What one turn showed: each finished step's colour and name, and the cards."""

    steps: list[tuple[str, str]]
    cards: list[dict[str, Any]]

    @classmethod
    def of(cls, frames: list[dict[str, Any]]) -> Turn:
        return cls(
            steps=[(colour(f), f["name"]) for f in frames if f["type"] == "tool_end"],
            cards=[f for f in frames if f["type"] == "viz"],
        )

    @property
    def red(self) -> list[str]:
        return [name for shade, name in self.steps if shade == RED]


def scripted(steps: list[list[tuple[str, dict[str, Any]]]]) -> Any:
    """An agno model that makes each step's calls, one step a request, then answers."""
    from agno.models.base import Model
    from agno.models.response import ModelResponse

    replies: list[int] = []

    @dataclass
    class Scripted(Model):
        id: str = "scripted"
        name: str = "Scripted"
        provider: str = "Scripted"

        def reply(self) -> Any:
            index = len(replies)
            replies.append(index)
            if index >= len(steps):
                return ModelResponse(role="assistant", content="Done.")
            calls = [
                {
                    "id": f"call_{index}_{n}",
                    "type": "function",
                    "function": {"name": name, "arguments": json.dumps(arguments)},
                }
                for n, (name, arguments) in enumerate(steps[index])
            ]
            return ModelResponse(role="assistant", tool_calls=calls)

        def invoke(self, *args: Any, **kwargs: Any) -> Any:
            return self.reply()

        async def ainvoke(self, *args: Any, **kwargs: Any) -> Any:
            return self.reply()

        def invoke_stream(self, *args: Any, **kwargs: Any) -> Any:
            yield self.reply()

        async def ainvoke_stream(self, *args: Any, **kwargs: Any) -> Any:
            yield self.reply()

        def _parse_provider_response(self, response: Any, **kwargs: Any) -> Any:
            return response

        def _parse_provider_response_delta(self, response: Any) -> Any:
            return response

    return Scripted()


class ApiChat:
    """An API model's turn as agno runs it, the tools as sent, the frames as the chat reads them."""

    def __init__(self, chat: int, surface: str = SURFACE_CHAT, **given: Any) -> None:
        self.chat = chat
        self.surface = surface
        self.sink = viz_sink.new_sink()
        self.context = _context(chat, surface, sink=self.sink, **given)
        self.tools = api_toolkits(self.context)
        self.listed = {name for kit in self.tools for name in kit.functions}

    def held(self, tool: str) -> bool:
        return tool in self.listed

    def reaches(self, tool: str) -> bool:
        return self.held(tool) or tool in tool_directory_names(self.tools)

    def step(self, tool: str, arguments: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        if self.held(tool):
            return tool, arguments
        return tool_directory.CALL_TOOL, {"name": tool, "arguments": arguments}

    def turn(self, calls: list[tuple[str, dict[str, Any]]]) -> Turn:
        return Turn.of(self.frames(calls))

    def frames(self, calls: list[tuple[str, dict[str, Any]]]) -> list[dict[str, Any]]:
        from agno.agent import Agent

        agent = Agent(
            model=scripted([[self.step(tool, arguments)] for tool, arguments in calls]),
            tools=self.tools,
            tool_hooks=[tool_guard.argument_guard],
        )
        translator = agent_stream.EventTranslator(
            self.chat, tool_frames=viz_sink.frame_hook(self.sink)
        )
        return [
            frame.to_dict()
            for event in agent.run("q", stream=True, stream_events=True)
            for frame in translator.translate(event)
        ]

    def close(self) -> None:
        pass


def tool_directory_names(tools: list[Any]) -> set[str]:
    for kit in tools:
        if tool_directory.DESCRIBE_TOOL in kit.functions:
            text = kit.functions[tool_directory.DESCRIBE_TOOL].description or ""
            return {line[2:].split(":")[0] for line in text.splitlines() if line.startswith("- ")}
    return set()


class ClaudeChat:
    """A Claude Code turn: calls through the real bridge, read by its stream reader."""

    def __init__(self, chat: int, surface: str = SURFACE_CHAT) -> None:
        self.chat = chat
        self.session = bridge_host.open_session(
            _context(chat, surface), ask_trader=True, defer_tools=True
        )
        self.client = StdioMcpClient.from_entry(self.session.mcp_server)
        self.client.initialize()
        self.calls = 0
        self.stream = ClaudeStream(
            CLAUDE_SPEC,
            TurnRequest(
                engine_kind="claude_code",
                conversation_id=chat,
                message="q",
                system_prompt="S",
                bridge=self.session,
            ),
        )
        init = {
            "type": "system",
            "subtype": "init",
            "session_id": "s-1",
            "model": "claude-sonnet-5-5",
            "tools": [*self.session.allowed_tools, "ToolSearch"],
            "mcp_servers": [{"name": self.session.name, "status": "connected"}],
        }
        assert self.stream.on_line(json.dumps(init).encode()).violation is None

    def held(self, tool: str) -> bool:
        return any(entry["name"] == tool and "_meta" not in entry for entry in self.session.listing)

    def reaches(self, tool: str) -> bool:
        return tool in self.session.tool_names

    def _line(self, role: str, blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
        kind = "assistant" if role == "assistant" else "user"
        line = json.dumps({"type": kind, "message": {"role": role, "content": blocks}})
        step = self.stream.on_line(line.encode())
        assert step.violation is None, step.violation
        return [frame.to_dict() for frame in step.frames]

    def look_up(self, tool: str) -> None:
        """Load ``tool``'s schema with ToolSearch, as Claude Code does."""
        self.calls += 1
        call_id = f"toolu_{self.calls}"
        qualified = f"mcp__{self.session.name}__{tool}"
        use = {"type": "tool_use", "id": call_id, "name": "ToolSearch", "input": {"query": tool}}
        self._line("assistant", [use])
        result = {
            "type": "tool_result",
            "tool_use_id": call_id,
            "content": [{"type": "tool_reference", "tool_name": qualified}],
        }
        self._line("user", [result])

    def turn(self, calls: list[tuple[str, dict[str, Any]]]) -> Turn:
        frames: list[dict[str, Any]] = []
        for tool, arguments in calls:
            self.calls += 1
            call_id = f"toolu_{self.calls}"
            qualified = f"mcp__{self.session.name}__{tool}"
            use = {"type": "tool_use", "id": call_id, "name": qualified, "input": arguments}
            frames += self._line("assistant", [use])
            result = self.client.call_tool(tool, arguments)
            block = {
                "type": "tool_result",
                "tool_use_id": call_id,
                "content": result["content"],
                "is_error": bool(result["isError"]),
            }
            frames += self._line("user", [block])
        return Turn.of(frames)

    def close(self) -> None:
        self.client.close()
        self.session.close()


class CodexChat:
    """A Codex turn: the fake app-server makes the calls through the real bridge."""

    def __init__(self, chat: int, home: Path, surface: str = SURFACE_CHAT) -> None:
        self.chat = chat
        self.home = home
        self.surface = surface
        self.session: bridge_host.BridgeSession | None = None

    def _open(self) -> bridge_host.BridgeSession:
        return bridge_host.open_session(
            _context(self.chat, self.surface),
            ask_trader=True,
            defer_tools=False,
            engine_defers=True,
        )

    def held(self, tool: str) -> bool:
        return False

    def reaches(self, tool: str) -> bool:
        session = self._open()
        try:
            return tool in session.tool_names
        finally:
            session.close()

    def turn(self, calls: list[tuple[str, dict[str, Any]]]) -> Turn:
        pair = [{"tool": tool, "args": arguments} for tool, arguments in calls]
        set_knobs(self.home, "codex", turn="bridge-pair", pair=pair)
        session = self._open()
        request = TurnRequest(
            engine_kind="codex",
            conversation_id=self.chat,
            message="q",
            user_message_id=7,
            system_prompt="S",
            bridge=session,
        )
        run = engine_run.claim_turn(request, None)
        chunks = list(agent_stream.stream_engine_turn(run))
        session.close()
        frames = [
            json.loads(line[len("data: ") :])
            for chunk in chunks
            for line in chunk.splitlines()
            if line.startswith("data: ")
        ]
        assert not [f for f in frames if f["type"] == "error"], frames
        return Turn.of(frames)

    def close(self) -> None:
        pass


@pytest.fixture
def codex_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Path]:
    iso = isolate(monkeypatch, tmp_path, fakes=("codex",))
    bound_marker_walk(monkeypatch, tmp_path)
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "log"))
    engine_run.reset_state()
    stream_registry._reset_for_tests()
    discovery.request_refresh()
    assert wait_until(lambda: not discovery.snapshot().refreshing, 60)
    yield iso.home
    engine_run.reset_state()
    discovery.reset_state()
    stream_registry._reset_for_tests()


def _model(kind: str, chat: int, request: pytest.FixtureRequest) -> Any:
    if kind == "api":
        return ApiChat(chat)
    if kind == "trading_panel":
        return ApiChat(chat, SURFACE_CHART)
    if kind == "claude_code":
        return ClaudeChat(chat)
    return CodexChat(chat, request.getfixturevalue("codex_home"))


@pytest.fixture(params=MODEL_KINDS)
def model(request: pytest.FixtureRequest, chat: int) -> Iterator[Any]:
    made = _model(request.param, chat, request)
    yield made
    made.close()


def as_played(model: Any, calls: list[tuple[str, dict[str, Any]]]) -> list[tuple[str, Any]]:
    """The calls as the model makes them: a tool whose schema it was not sent is first
    called with no arguments."""
    played: list[tuple[str, Any]] = []
    guessed: set[str] = set()
    for tool, arguments in calls:
        if not model.held(tool) and tool not in guessed:
            guessed.add(tool)
            played.append((tool, {}))
        played.append((tool, arguments))
    return played


class TestFnOQuestions:
    @pytest.mark.parametrize("question", list(QUESTIONS))
    def test_every_model_answers_with_no_red_step(self, model: Any, question: str) -> None:
        calls = QUESTIONS[question]
        for tool, _arguments in calls:
            assert model.reaches(tool), f"{question}: {tool} cannot be reached"

        turn = model.turn(as_played(model, calls))

        assert turn.red == [], f"{question}: red steps {turn.red}"
        assert [name for shade, name in turn.steps if shade == GREEN] == [t for t, _a in calls]

    def test_claude_code_is_sent_the_opening_tools_whole_and_the_rest_by_name(
        self, chat: int
    ) -> None:
        claude = ClaudeChat(chat)
        try:
            for tool in bridge_tools.OPENING_TOOLS:
                assert claude.held(tool), tool
            for tool in ("get_expiry_dates", "get_option_symbol", "get_depth", "stream_quotes"):
                assert claude.reaches(tool) and not claude.held(tool), tool
        finally:
            claude.close()


class TestFirstCall:
    def test_a_guess_before_the_schema_is_grey_and_a_wrong_call_after_it_is_red(
        self, model: Any
    ) -> None:
        tool = "get_depth"
        if model.held(tool):
            pytest.skip("this kind is sent the schema, so it has nothing to guess")
        right = {"symbol": "SBIN", "exchange": "NSE"}

        turn = model.turn([(tool, {}), (tool, right), (tool, {"sym": "SBIN"})])

        assert turn.steps == [(GREY, tool), (GREEN, tool), (RED, tool)]

    @pytest.mark.parametrize("kind", ["claude_code", "codex"])
    def test_beside_the_chart_a_guess_at_an_option_tool_is_grey_and_a_wrong_call_red(
        self, kind: str, chat: int, request: pytest.FixtureRequest
    ) -> None:
        tool = "get_option_chain"
        engine: ClaudeChat | CodexChat = (
            ClaudeChat(chat, SURFACE_CHART)
            if kind == "claude_code"
            else CodexChat(chat, request.getfixturevalue("codex_home"), SURFACE_CHART)
        )
        right = {"underlying": "NIFTY", "exchange": "NSE_INDEX", "expiry_date": "28NOV25"}
        try:
            assert engine.reaches(tool) and not engine.held(tool)
            turn = engine.turn([(tool, {}), (tool, right), (tool, {"sym": "NIFTY"})])
        finally:
            engine.close()

        assert turn.steps == [(GREY, tool), (GREEN, tool), (RED, tool)]

    def test_a_bare_call_that_would_mean_nothing_runs_nothing(self, model: Any) -> None:
        turn = model.turn([("plot_payoff", {})])

        shade = RED if model.held("plot_payoff") else GREY
        assert turn.steps == [(shade, "plot_payoff")]
        assert turn.cards == []

    def test_a_payoff_of_nothing_named_refuses_instead_of_guessing_the_positions(self) -> None:
        """The real tool, not the stub the ``chat`` fixture puts in its place."""
        from agno.exceptions import RetryAgentRun

        from services.agent.tools.option_viz import OptionVizToolkit

        sink = viz_sink.new_sink()
        toolkit = OptionVizToolkit(_context(1, sink=sink))

        with pytest.raises(RetryAgentRun, match="include_open_positions"):
            toolkit.plot_payoff(underlying="NIFTY")
        assert viz_sink.drain(sink) == []

    def test_a_bare_call_that_would_change_something_changes_nothing(self, model: Any) -> None:
        from database import agent_db

        if not model.reaches("watch_price"):
            pytest.skip("this kind has no watches")

        turn = model.turn([("watch_price", {})])

        assert [name for _shade, name in turn.steps] == ["watch_price"]
        assert GREEN not in {shade for shade, _name in turn.steps}
        assert agent_db.watches_of(model.chat, USER) == []

    def test_every_tool_with_only_optional_arguments_refuses_a_bare_call_or_is_whole(
        self, chat: int
    ) -> None:
        optional: dict[str, set[str]] = {}
        for surface in ("chat", "chart", "voice"):
            context = ToolContext(
                api_key="k",
                conversation_id=chat,
                user_id=USER,
                surface=surface,
                trading_enabled=True,
                web_search_enabled=True,
                mcp_enabled=True,
            )
            functions, _gated = bridge_tools.prepared_functions(
                agent_tools.build_toolkits(context), approvals=True
            )
            for name, function in functions.items():
                schema = function.parameters or {}
                if schema.get("properties") and not schema.get("required"):
                    optional.setdefault(name, set()).add(surface)
        engine = bridge_tools.tools_of(
            agent_tools.build_toolkits(_context(chat), only=agent_tools.engine_keys()),
            approvals=True,
        )
        on_engines = {
            entry["name"]
            for entry in engine.listing(defer=False)
            if entry["inputSchema"].get("properties") and not entry["inputSchema"].get("required")
        }

        assert set(optional) == tool_guard.NEEDS_ARGUMENTS | set(RUNS_BARE)
        assert not tool_guard.NEEDS_ARGUMENTS & set(RUNS_BARE)
        assert on_engines - tool_guard.NEEDS_ARGUMENTS == RUNS_BARE_ON_ENGINES

    def test_a_bare_call_that_is_a_whole_request_runs(self, model: Any) -> None:
        turn = model.turn([("list_indicators", {})])

        assert turn.steps == [(GREEN, "list_indicators")]

    def test_an_engine_is_told_to_call_openalgo_tools_by_their_listed_names(self) -> None:
        with_tools = prompts.build_engine_system_prompt(read_tools=True)

        assert f"the one ending in __{prompts.UI_GUIDE_TOOL}" in with_tools
        assert "__" + prompts.UI_GUIDE_TOOL not in prompts.build_engine_system_prompt()

    def test_claude_code_is_told_each_tool_to_call_by_the_name_in_its_tool_list(
        self, chat: int
    ) -> None:
        from services.agent.engines import chat as engine_chat

        tools = engine_chat.open_tools(_context(chat), CLAUDE_SPEC)
        try:
            prompt = engine_chat.system_prompt(tools=tools)
            listed, bare = set(tools.bridge.allowed_tools), set(tools.bridge.tool_names)
        finally:
            tools.bridge.close()
        called = [name for name in re.findall(r"`(\w+)`", prompt) if name in listed | bare]

        assert tools.tool_prefix == f"mcp__{tools.bridge.name}__"
        assert f"{tools.tool_prefix}{prompts.UI_GUIDE_TOOL}" in called
        assert set(called) <= listed, f"named bare: {sorted(set(called) - listed)}"
        assert f"by their full names, {tools.tool_prefix}<name>." in prompt

    def test_codex_gets_no_prefix_and_is_told_the_names_its_tool_list_ends_in(
        self, chat: int
    ) -> None:
        from services.agent.engines import chat as engine_chat
        from services.agent.engines.codex import SPEC as CODEX_SPEC

        tools = engine_chat.open_tools(_context(chat), CODEX_SPEC)
        try:
            prompt = engine_chat.system_prompt(tools=tools)
            bare = set(tools.bridge.tool_names)
        finally:
            tools.bridge.close()
        called = {name for name in re.findall(r"`(\w+)`", prompt) if name in bare}

        assert tools.tool_prefix == ""
        assert prompts.UI_GUIDE_TOOL in called
        assert prompts.ENGINE_TOOL_NAMES_LINE in prompt
        assert "mcp__" not in prompt
        assert "by their full names" not in prompt

    def test_claude_code_is_told_to_read_a_skill_by_the_names_in_its_tool_list(
        self, chat: int
    ) -> None:
        from services.agent.engines import chat as engine_chat

        tools = engine_chat.open_tools(_context(chat), CLAUDE_SPEC)
        try:
            prompt = engine_chat.system_prompt(tools=tools)
            listed = set(tools.bridge.allowed_tools)
        finally:
            tools.bridge.close()
        instructions, reference = (
            f"{tools.tool_prefix}{tool}"
            for tool in (prompts.SKILL_INSTRUCTIONS_TOOL, prompts.SKILL_REFERENCE_TOOL)
        )
        bare = re.findall(rf"(?<!\w)(?:{'|'.join(prompts.CALLED_BY_NAME)})(?!\w)", prompt)

        assert {instructions, reference} <= listed
        assert f"call {instructions} for it, then {reference} for each page" in " ".join(
            prompt.split()
        )
        assert bare == []

    @pytest.mark.parametrize("surface", [SURFACE_CHAT, SURFACE_CHART])
    def test_claude_code_is_told_to_draw_by_the_names_in_its_tool_list(
        self, chat: int, surface: str
    ) -> None:
        """A bare render_ui in the prompt was called bare, refused, and the chart dropped."""
        from services.agent.engines import chat as engine_chat

        tools = engine_chat.open_tools(_context(chat, surface), CLAUDE_SPEC)
        try:
            prompt = engine_chat.system_prompt(tools=tools)
            listed = set(tools.bridge.allowed_tools)
        finally:
            tools.bridge.close()

        for tool in ("render_ui", "show_data"):
            assert f"{tools.tool_prefix}{tool}" in listed
            assert f"{tools.tool_prefix}{tool}" in prompt, tool
            bare = [
                prompt[max(0, at.start() - 60) : at.end()]
                for at in re.finditer(rf"(?<!\w){tool}(?!\w)", prompt)
            ]
            assert bare == [], tool

    def test_a_skill_page_names_the_next_call_as_the_model_calls_it(
        self, chat: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from services.agent.engines import chat as engine_chat
        from services.agent.skills import loader, registry
        from services.agent.skills.registry import SkillSpec
        from services.agent.tools.skills import SkillsToolkit

        skill = tmp_path / "skills" / "long" / "SKILL.md"
        skill.parent.mkdir(parents=True)
        steps = "".join(f"Step {index}: check the level.\n" for index in range(2000))
        skill.write_text(f"---\nname: long\ndescription: A long skill.\n---\n{steps}", "utf-8")
        monkeypatch.setattr(loader, "REPO_ROOT", tmp_path)
        spec = SkillSpec(
            name="long", folder="skills/long", surfaces=frozenset({SURFACE_CHAT}), agent_notes=""
        )
        monkeypatch.setattr(registry, "SKILLS", (spec,))
        tool = prompts.SKILL_INSTRUCTIONS_TOOL

        tools = engine_chat.open_tools(_context(chat), CLAUDE_SPEC)
        client = StdioMcpClient.from_entry(tools.bridge.mcp_server)
        try:
            client.initialize()
            result = client.call_tool(tool, {"skill_name": "long"})
        finally:
            client.close()
            tools.bridge.close()
        on_engine = _tool_payload(result["content"][0]["text"])
        on_api = _tool_payload(SkillsToolkit(_context(chat)).get_skill_instructions("long"))

        assert tools.tool_prefix == f"mcp__{tools.bridge.name}__"
        for page, called in ((on_engine, f"{tools.tool_prefix}{tool}"), (on_api, tool)):
            assert page["next_offset"] is not None
            assert page["note"].endswith(
                f"Call {called} again with offset={page['next_offset']} to read the next page."
            )

    def test_the_schema_answer_teaches_the_call_and_runs_nothing(self, chat: int) -> None:
        engine = ClaudeChat(chat)
        try:
            result = engine.client.call_tool("get_depth", {"name": "x"})
        finally:
            engine.close()
        answer = json.loads(result["content"][0]["text"])

        assert result["isError"] is True
        assert answer["tool_details_loaded"] == "get_depth"
        assert "symbol" in answer["parameters"]["properties"]
        assert answer["next_step"].startswith("Nothing ran.")

    def test_a_tool_claude_looked_up_is_red_when_called_wrong(self, chat: int) -> None:
        engine = ClaudeChat(chat)
        try:
            engine.look_up("get_depth")
            turn = engine.turn([("get_depth", {})])
        finally:
            engine.close()

        assert turn.steps == [(RED, "get_depth")]

    def test_a_tool_claude_looked_up_runs_on_no_arguments_when_none_are_needed(
        self, chat: int
    ) -> None:
        engine = ClaudeChat(chat)
        try:
            engine.look_up("list_indicators")
            turn = engine.turn([("list_indicators", {})])
        finally:
            engine.close()

        assert turn.steps == [(GREEN, "list_indicators")]

    def test_a_tool_sent_whole_is_red_when_called_wrong(self, model: Any) -> None:
        if not model.held("get_quote"):
            pytest.skip("this kind is sent no schema up front")

        turn = model.turn([("get_quote", {})])

        assert turn.steps == [(RED, "get_quote")]

    def test_a_wrong_value_is_red_even_before_the_schema(self, chat: int) -> None:
        engine = ClaudeChat(chat)
        try:
            turn = engine.turn([("get_depth", {"symbol": ["a", "b"], "exchange": "NSE"})])
        finally:
            engine.close()

        assert turn.steps == [(RED, "get_depth")]

    def test_the_grey_step_is_kept_when_the_chat_is_reopened(self) -> None:
        from blueprints.agent import _TurnRecorder

        recorder = _TurnRecorder()
        recorder.observe({"type": "tool_start", "id": "c1", "name": "get_depth", "args": {}})
        recorder.observe(
            {"type": "tool_end", "id": "c1", "name": "get_depth", "ok": False, "loaded": True}
        )

        assert recorder.tools[0]["loaded"] is True and recorder.tools[0]["ok"] is False


@dataclass(frozen=True)
class Asked:
    """A turn that asked for an order with orders switched off."""

    prompt: str
    offered: set[str]
    card: dict[str, Any] | None


def asked_api(chat: int, context: ToolContext) -> Asked:
    """An API turn asks to buy: what its prompt says, what it is offered, the card it shows."""
    told = builder.switches_told(context)
    prompt = prompts.build_system_prompt(
        surface=context.surface,
        trading_enabled=builder.effective_tool_switches(context).trading,
        switch_lines=told.lines,
        orders_named=told.orders_named,
    )
    sink = context.extras[viz_sink.SINK_KEY]
    functions = {name: f for kit in api_toolkits(context) for name, f in kit.functions.items()}
    card = None
    if told.lines:
        assert switches.SETTING_TOOL in functions, told.lines
        switch = card_name(told.lines)
        from services.agent.engines import bridge_tools

        outcome = bridge_tools.run_function(
            bridge_tools.prepare(functions[switches.SETTING_TOOL]), {"switch": switch}
        )
        assert not outcome.is_error, outcome.text
        frames = viz_sink.frame_hook(sink)(switches.SETTING_TOOL, outcome.text)
        card = next((frame.to_dict() for frame in frames), None)
    return Asked(prompt, set(functions), card)


def card_name(lines: Sequence[str]) -> str:
    """The first switch the session section names for show_setting."""
    found = re.search(r"\[([a-z_]+)\]", " ".join(lines))
    assert found, lines
    return found.group(1)


def asked_engine(context: ToolContext) -> Asked:
    """An engine turn asks to buy: its prompt, its bridge listing, the card it shows."""
    from services.agent.engines import chat as engine_chat

    tools = engine_chat.open_tools(context, CLAUDE_SPEC)
    try:
        prompt = engine_chat.system_prompt(tools=tools)
        offered = set(tools.bridge.tool_names)
        client = StdioMcpClient.from_entry(tools.bridge.mcp_server)
        try:
            client.initialize()
            arguments = {"switch": card_name(tools.switches.lines)}
            result = client.call_tool(switches.SETTING_TOOL, arguments)
            assert result["isError"] is False, result
            (frame,) = tools.bridge.take_frames(switches.SETTING_TOOL, arguments)
        finally:
            client.close()
    finally:
        tools.bridge.close()
    return Asked(prompt, offered, frame.to_dict())


ORDER_TOOLS = {"place_order", "modify_order", "cancel_order", "close_position"}


class Silent:
    """A chat app that is never written to while a turn is read."""

    def say(self, text: str) -> None:
        raise AssertionError(text)

    def working(self) -> None:
        pass

    def ask(self, text: str, token: str, can_approve: bool) -> None:
        raise AssertionError(text)

    def show(self, media: Any) -> bool:
        raise AssertionError(media)


class TestSwitchOff:
    @pytest.mark.parametrize("kind", ["api", "engine", "trading_panel"])
    def test_trading_off_names_the_platform_switch_and_changes_nothing(
        self, chat: int, kind: str
    ) -> None:
        surface = SURFACE_CHART if kind == "trading_panel" else SURFACE_CHAT
        context = _context(chat, surface, trading_enabled=True)

        asked = asked_engine(context) if kind == "engine" else asked_api(chat, context)

        assert not ORDER_TOOLS & asked.offered
        assert '"Let the agent place orders" [trading] in Agent settings, Trading' in asked.prompt
        assert "and offer the closest thing; never turn one on or say it was done." in asked.prompt
        assert "cannot be done here" not in asked.prompt
        assert asked.card is not None
        assert asked.card["kind"] == switches.SETTING_CARD
        assert asked.card["spec"]["path"] == "/agent/config/trading"
        assert builder.settings.is_trading_enabled() is False

    @pytest.mark.parametrize("kind", ["api", "engine"])
    def test_may_trade_off_names_the_bots_switch(
        self, chat: int, kind: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(builder.settings, "is_trading_enabled", lambda **_k: True)
        bot = bots.Bot(id=7, name="Scalper", may_trade=False)
        context = bots.scoped(_context(chat, trading_enabled=True), bot)

        asked = asked_engine(context) if kind == "engine" else asked_api(chat, context)

        assert not ORDER_TOOLS & asked.offered
        assert '"May place orders" [bot_trading] in this bot\'s settings' in asked.prompt
        assert "Agent settings, Trading" not in asked.prompt
        assert asked.card is not None
        assert asked.card["spec"]["path"] == "/agent?bot=7&settings=details"
        assert bot.may_trade is False

    def test_a_chat_app_turn_with_trading_off_shows_the_apps_card_on_an_api_model(
        self, chat: int, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(builder.settings, "is_trading_enabled", lambda **_k: True)
        monkeypatch.setenv("HOST_SERVER", "https://algo.example.com")
        off = frozenset({switches.Switch.CHAT_APP_TRADING.value})
        context = replace(_context(chat), switches_off=off)

        asked = asked_api(chat, context)

        assert not ORDER_TOOLS & asked.offered
        assert "[chat_app_trading]" in asked.prompt
        assert asked.card is not None
        assert asked.card["spec"]["path"] == "/agent/config/chat-apps"
        line = switches.chat_app_line(asked.card["spec"])
        assert line is not None and line.endswith("https://algo.example.com/agent/config/chat-apps")

    def test_a_bot_without_account_tools_names_that_switch(self, chat: int) -> None:
        bot = bots.Bot(id=7, name="Notes", toolkits=frozenset({"market"}))
        context = bots.scoped(_context(chat), bot)

        told = builder.switches_told(context)

        assert any("this bot's settings, Tools" in line for line in told.lines)
        assert switches.card_spec(switches.Switch.BOT_ACCOUNT, 7)["path"] == (
            "/agent?bot=7&settings=tools"
        )

    def test_connectors_off_are_named_only_when_the_trader_has_one(
        self, chat: int, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from services.agent.mcp import registry

        monkeypatch.setattr(registry, "servers_for_surface", lambda _surface: ())
        assert switches.Switch.CONNECTORS not in switches.off_for(_context(chat))

        monkeypatch.setattr(registry, "servers_for_surface", lambda _surface: ("one",))
        assert switches.Switch.CONNECTORS in switches.off_for(_context(chat))

    def test_with_trading_on_no_switch_is_named_and_no_card_is_offered(
        self, chat: int, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from services.agent.mcp import registry

        monkeypatch.setattr(builder.settings, "is_trading_enabled", lambda **_k: True)
        monkeypatch.setattr(registry, "servers_for_surface", lambda _surface: ())
        context = _context(chat, trading_enabled=True)

        asked = asked_api(chat, context)

        assert asked.card is None and switches.SETTING_TOOL not in asked.offered
        assert "Trading is enabled for this session" in asked.prompt

    def test_a_chat_app_gets_the_card_as_one_line_with_its_link(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("HOST_SERVER", "https://algo.example.com")
        spec = switches.card_spec(switches.Switch.TRADING, None)
        frames: list[dict[str, Any]] = [
            {"type": "token", "delta": "Orders are off here."},
            {"type": "viz", "kind": switches.SETTING_CARD, "spec": spec, "title": "x"},
            {"type": "done"},
        ]

        said = chat_bridge.read(frames, Silent(), chat_bridge.Turn("t", 1, False)).answer()

        assert said == (
            'Orders are off here.\n\nPlacing orders is off. Turn on "Let the agent place '
            'orders" in Agent settings, Trading: https://algo.example.com/agent/config/trading'
        )

    def test_a_card_for_another_address_is_not_sent_to_a_chat_app(self) -> None:
        spec = {**switches.card_spec(switches.Switch.TRADING, None), "path": "https://evil.test"}

        assert switches.chat_app_line(spec) is None

    @pytest.mark.parametrize("surface", [SURFACE_CHAT, SURFACE_CHART])
    def test_a_chat_s_own_level_card_opens_that_chat_on_the_agent_page(
        self, chat: int, surface: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("HOST_SERVER", "https://algo.example.com")
        off = frozenset({switches.Switch.CHAT_COMMAND_LEVEL.value})
        context = replace(_context(chat, surface), switches_off=off)
        functions = {name: f for kit in api_toolkits(context) for name, f in kit.functions.items()}

        outcome = bridge_tools.run_function(
            bridge_tools.prepare(functions[switches.SETTING_TOOL]),
            {"switch": switches.Switch.CHAT_COMMAND_LEVEL.value},
        )
        sink = context.extras[viz_sink.SINK_KEY]
        frames = viz_sink.frame_hook(sink)(switches.SETTING_TOOL, outcome.text)
        spec = next(frame.to_dict() for frame in frames)["spec"]

        assert spec["path"] == f"/agent/c/{chat}"
        assert switches.chat_app_line(spec) == (
            'Running commands in a container below Full access is off. Turn on "Full access" '
            f"in this chat on the Agent page: https://algo.example.com/agent/c/{chat}"
        )

    def test_a_chat_app_turn_with_trading_off_names_the_apps_switch(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import blueprints.agent as routes

        seen: dict[str, Any] = {}

        def started(*args: Any) -> str:
            seen["off"] = args[5]
            return "refused"

        monkeypatch.setattr(routes, "_start_server_turn", started)
        monkeypatch.setattr(routes, "_followed", lambda answer: answer)

        routes.start_channel_turn("t", 1, "buy sbin", False)
        assert seen["off"] == {switches.Switch.CHAT_APP_TRADING.value}
        routes.start_channel_turn("t", 1, "buy sbin", True)
        assert seen["off"] == frozenset()


class TestTheToolFactoryKeepsTheTurn:
    def test_every_field_of_the_turns_context_reaches_its_toolkits(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        handed: list[ToolContext] = []

        def run_toolkits(asked: ToolContext, **_k: Any) -> list[Any]:
            handed.append(asked)
            return []

        monkeypatch.setattr(builder, "run_toolkits", run_toolkits)
        context = ToolContext(
            api_key="k",
            conversation_id=41,
            surface=SURFACE_CHART,
            run_id="run-1",
            session_id="session-1",
            user_id=USER,
            trading_enabled=True,
            web_search_enabled=False,
            mcp_enabled=False,
            analyzer_mode=True,
            paper=True,
            extras={"chart": "NIFTY"},
            toolkits=frozenset({"market"}),
            connectors=frozenset({"news"}),
            bot_id=7,
            bot_setup=True,
            turn_origin=inbox.ROUTINE_ORIGIN,
            switches_off=frozenset({switches.Switch.CHAT_APP_TRADING.value}),
            skills=frozenset({"openscript"}),
            skill_toolkits=frozenset({"market"}),
            skills_off=(("flow-builder", "Flow"),),
            commands=CommandGrant(level="ask", folder="/work", bot_id=7, bot_name="Desk"),
            approval_level="full",
        )
        carried = [field.name for field in fields(ToolContext) if field.name != "session_state"]
        unset = ToolContext(api_key="unset")
        assert not [name for name in carried if getattr(context, name) == getattr(unset, name)]

        resumed = SimpleNamespace(session_state={}, run_id=None, session_id=None)
        builder.tool_factory(context)(resumed)

        (asked,) = handed
        assert {name: getattr(asked, name) for name in carried} == {
            name: getattr(context, name) for name in carried
        }

    def test_a_routine_turn_on_an_api_model_cannot_change_routines(self, chat: int) -> None:
        from services.agent.tools.routines import TOOL as ROUTINES_TOOL

        turn = ApiChat(chat, turn_origin=inbox.ROUTINE_ORIGIN)
        create = {"action": "create", "name": "Scan", "task": "Scan NIFTY", "when": "daily 09:20"}

        frames = turn.frames([(ROUTINES_TOOL, create)])

        (end,) = [frame for frame in frames if frame["type"] == "tool_end"]
        assert end["name"] == ROUTINES_TOOL
        assert "Routines change only when the trader asks in a chat." in end["result"]


class TestNeverHandBack:
    RULE = (
        "Never ask the trader to run a script, open a terminal or install anything: use a tool "
        "(live card, routine, connector, chart); if none can, say what is missing and offer the "
        "closest thing."
    )

    def test_the_rule_is_in_every_api_surface_and_the_engine_prompt(self, chat: int) -> None:
        from services.agent.engines import chat as engine_chat

        for surface in ("chat", "chart", "voice"):
            prompt = prompts.build_system_prompt(surface=surface)
            assert self.RULE in " ".join(prompt.split()), surface
        tools = engine_chat.open_tools(_context(chat), CLAUDE_SPEC)
        try:
            assert self.RULE in " ".join(engine_chat.system_prompt(tools=tools).split())
        finally:
            tools.bridge.close()

    def test_show_nifty_live_opens_a_live_card(self, model: Any) -> None:
        calls = [("stream_quotes", {"symbols": "NSE_INDEX:NIFTY", "mode": "Quote"})]

        turn = model.turn(as_played(model, calls))

        assert turn.red == []
        assert [card["kind"] for card in turn.cards] == ["stub"]

    @pytest.mark.parametrize("kind", ["api", "claude_code", "codex"])
    def test_check_reliance_every_minute_makes_a_routine(
        self, request: pytest.FixtureRequest, chat: int, kind: str
    ) -> None:
        from database import agent_db

        made = _model(kind, chat, request)
        calls = [
            (
                "routine_manage",
                {
                    "action": "create",
                    "name": "RELIANCE check",
                    "task": "Check RELIANCE",
                    "when": "every minute",
                },
            )
        ]
        try:
            turn = made.turn(as_played(made, calls))
        finally:
            made.close()

        assert turn.red == []
        routines = agent_db.list_routines(USER, None) or []
        assert [routine["name"] for routine in routines] == ["RELIANCE check"]
