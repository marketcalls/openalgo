"""No dead ends on any kind of model, the /trading Assistant panel included.

A model that calls a tool before it has the tool's schema gets the schema back
and a neutral step, never a red one; the options, depth, chart and skill tools
are sent whole to an engine, so an F&O question needs no lookup at all. An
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
import sys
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

from services.agent import (
    bots,
    builder,
    chat_bridge,
    prompts,
    switches,
    tool_directory,
    tool_guard,
    viz_sink,
)
from services.agent import stream as agent_stream
from services.agent.engines import bridge_host, discovery
from services.agent.engines import run as engine_run
from services.agent.engines.claude import SPEC as CLAUDE_SPEC
from services.agent.engines.claude_stream import ClaudeStream
from services.agent.engines.turn import TurnRequest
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
    return ToolContext(
        api_key="k",
        conversation_id=chat,
        user_id=USER,
        surface=surface,
        web_search_enabled=False,
        extras={viz_sink.SINK_KEY: fields.pop("sink", viz_sink.new_sink())},
        **fields,
    )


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

    def __init__(self, chat: int, surface: str = SURFACE_CHAT) -> None:
        self.chat = chat
        self.surface = surface
        self.sink = viz_sink.new_sink()
        self.context = _context(chat, surface, sink=self.sink)
        self.tools = tool_directory.as_sent(surface, builder.run_toolkits(self.context))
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
        from agno.agent import Agent

        agent = Agent(
            model=scripted([[self.step(tool, arguments)] for tool, arguments in calls]),
            tools=self.tools,
            tool_hooks=[tool_guard.argument_guard],
        )
        translator = agent_stream.EventTranslator(
            self.chat, tool_frames=viz_sink.frame_hook(self.sink)
        )
        frames = [
            frame.to_dict()
            for event in agent.run("q", stream=True, stream_events=True)
            for frame in translator.translate(event)
        ]
        return Turn.of(frames)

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

    def __init__(self, chat: int) -> None:
        self.chat = chat
        self.session = bridge_host.open_session(_context(chat), ask_trader=True, defer_tools=True)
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

    def __init__(self, chat: int, home: Path) -> None:
        self.chat = chat
        self.home = home
        self.session: bridge_host.BridgeSession | None = None

    def _open(self) -> bridge_host.BridgeSession:
        return bridge_host.open_session(
            _context(self.chat), ask_trader=True, defer_tools=False, engine_defers=True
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

    def test_claude_code_is_sent_every_fno_tool_whole(self, chat: int) -> None:
        claude = ClaudeChat(chat)
        try:
            for calls in QUESTIONS.values():
                for tool, _arguments in calls:
                    assert claude.held(tool), tool
        finally:
            claude.close()


class TestFirstCall:
    def test_a_guess_before_the_schema_is_grey_and_a_wrong_call_after_it_is_red(
        self, model: Any
    ) -> None:
        tool = "get_option_greeks"
        if model.held(tool):
            pytest.skip("this kind is sent the schema, so it has nothing to guess")
        right = {"symbol": "NIFTY28NOV2524500CE", "exchange": "NFO"}

        turn = model.turn([(tool, {}), (tool, right), (tool, {"sym": "NIFTY"})])

        assert turn.steps == [(GREY, tool), (GREEN, tool), (RED, tool)]

    @pytest.mark.parametrize("kind", ["api", "codex"])
    def test_an_empty_guess_runs_nothing_even_when_every_argument_is_optional(
        self, request: pytest.FixtureRequest, chat: int, kind: str
    ) -> None:
        made = _model(kind, chat, request)
        try:
            turn = made.turn([("plot_payoff", {})])
        finally:
            made.close()

        assert turn.steps == [(GREY, "plot_payoff")]
        assert turn.cards == []

    def test_the_schema_answer_teaches_the_call_and_runs_nothing(self, chat: int) -> None:
        engine = ClaudeChat(chat)
        try:
            result = engine.client.call_tool("get_option_greeks", {"name": "x"})
        finally:
            engine.close()
        answer = json.loads(result["content"][0]["text"])

        assert result["isError"] is True
        assert answer["tool_details_loaded"] == "get_option_greeks"
        assert "symbol" in answer["parameters"]["properties"]
        assert answer["next_step"].startswith("Nothing ran.")

    def test_a_tool_claude_looked_up_is_red_when_called_wrong(self, chat: int) -> None:
        engine = ClaudeChat(chat)
        try:
            engine.look_up("get_option_greeks")
            turn = engine.turn([("get_option_greeks", {})])
        finally:
            engine.close()

        assert turn.steps == [(RED, "get_option_greeks")]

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
            turn = engine.turn([("get_option_greeks", {"symbol": ["a", "b"], "exchange": "NFO"})])
        finally:
            engine.close()

        assert turn.steps == [(RED, "get_option_greeks")]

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
    tools = tool_directory.as_sent(context.surface, builder.run_toolkits(context))
    functions = {name: f for kit in tools for name, f in kit.functions.items()}
    card = None
    if switches.SETTING_TOOL in functions:
        switch = next(line.split("for show_setting is ")[1].rstrip(".") for line in told.lines)
        from services.agent.engines import bridge_tools

        outcome = bridge_tools.run_function(
            bridge_tools.prepare(functions[switches.SETTING_TOOL]), {"switch": switch}
        )
        assert not outcome.is_error, outcome.text
        frames = viz_sink.frame_hook(sink)(switches.SETTING_TOOL, outcome.text)
        card = next(frame.to_dict() for frame in frames)
    return Asked(prompt, set(functions), card)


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
            switch = next(
                line.split("for show_setting is ")[1].rstrip(".")
                for line in tools.switches.lines
                if "for show_setting is " in line
            )
            arguments = {"switch": switch}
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
        assert '"Let the agent place orders" in Agent settings, Trading is off' in asked.prompt
        assert "never turn a switch on yourself" in asked.prompt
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
        assert '"May place orders" in this bot\'s settings is off' in asked.prompt
        assert "Agent settings, Trading" not in asked.prompt
        assert asked.card is not None
        assert asked.card["spec"]["path"] == "/agent?bot=7&settings=details"
        assert bot.may_trade is False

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


class TestNeverHandBack:
    RULE = (
        "Never ask the trader to run a script, open a terminal, install something or do by "
        "hand what a tool does."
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

    def test_a_live_feed_is_a_card_never_a_script(self) -> None:
        assert "A live feed is this card, never a script." in prompts.LIVE_SECTION.body
        assert "never a script" in prompts.ENGINE_LIVE_SECTION.body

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
