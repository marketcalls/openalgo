"""Every kind of model reaches OpenAlgo's flagship capabilities, and a call draws its card.

On both surfaces a trader types on: the Agent chat and the agent panel beside the
chart on /trading, which is the same bot. On the chart surface every kind also
reads the chart the panel sent and draws on it, and a drawing reaches the turn as
the same ``chart_command`` frame.

A save and a routine's code wait for the trader on every kind of model, with one
card drawn by one view (``approval_views``); every kind reads the same skills.
Every kind draws the same interactive views, reads the same view guide with
``read_ui_guide``, and reaches every tool a view reads through
``POST /agent/api/view-data``. A view on every kind cites a web page only when
that kind's own web step of the turn returned it.

An API chat model reaches each tool listed or behind ``call_tool``; Claude Code
in its listing, most of it by name behind its own tool search; Codex in its
whole listing. The tools that fetch market data draw a stub card here, with
their real names and schemas: what is checked is that the path a call takes
carries the card back to the chat.
"""

from __future__ import annotations

import functools
import json
import os
import sys
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from agent_engines_harness import scratch_agent_db, wait_until
from test_agent_chart_surface import CHART_CONTEXT, history_rows

from services.agent import (
    approval_views,
    builder,
    prompts,
    stream,
    tool_directory,
    views,
    viz_sink,
    web_sources,
)
from services.agent.engines import approvals, bridge_host, bridge_tools
from services.agent.frames import ChartCommand, Ui, Viz
from services.agent.tools import ToolContext, agno_available, websearch

pytestmark = pytest.mark.skipif(not agno_available(), reason="the agno package is not installed")

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "fixtures", "engines"))
from mcp_stdio_client import StdioMcpClient  # noqa: E402

USER = "parity-trader"
MODEL_KINDS = ("api", "claude_code", "codex")
SURFACES = ("chat", "chart")
MARKUP = 'root = Col([title])\ntitle = Title("Funds", "lg")'

#: Each capability: the tool behind it, a call's arguments, and the card it draws.
FLAGSHIP: dict[str, tuple[str, dict[str, Any], type | None]] = {
    "payoff chart": ("plot_payoff", {"legs": ["NIFTY08SEP2623850CE"]}, Viz),
    "combined premium chart": (
        "plot_combined_premium",
        {"legs": ["NIFTY08SEP2623850CE", "NIFTY08SEP2623850PE"]},
        Viz,
    ),
    "live straddle": ("stream_combo", {"underlying": "NIFTY"}, Viz),
    "live quotes": ("stream_quotes", {"symbols": "NSE:SBIN", "mode": "Quote"}, Viz),
    "live depth": ("stream_quotes", {"symbols": "NSE:SBIN", "mode": "Depth"}, Viz),
    "OpenUI view": ("render_ui", {"markup": MARKUP}, Ui),
    "view reading positions": (
        "render_ui",
        {
            "markup": 'root = Col([t])\npos = Query("positions", {}, {})\n'
            't = Table(["Symbol"], @Each(pos.positions, "p", [p.symbol]))'
        },
        Ui,
    ),
    "view with a timeframe picker": (
        "render_ui",
        {
            "markup": 'root = Col([tfs, c])\n$tf = "15m"\n'
            'tfs = SegmentedControl($tf, [{value: "5m", label: "5 min"}, '
            '{value: "15m", label: "15 min"}])\n'
            'c = Candlestick("RELIANCE", "NSE", $tf)'
        },
        Ui,
    ),
    "view with live fields and an order ticket": (
        "render_ui",
        {
            "markup": 'root = Col([s, b])\nq = Query("live_ltp", {symbol: "SBIN", exchange: "NSE"}, {}, 1)\n'
            's = Title(@Format(q.ltp, "number", 2), "2xl")\n'
            'b = Button("Buy 1", @FillOrderTicket("SBIN", "NSE", "BUY", 1))'
        },
        Ui,
    ),
    "live straddle in a view": (
        "render_ui",
        {"markup": 'root = Col([LiveCombo("NIFTY", "straddle"), Payoff("positions")])'},
        Ui,
    ),
    "routines": ("routine_manage", {"action": "list"}, None),
    "watches": (
        "watch_price",
        {"symbol": "NIFTY", "exchange": "NSE_INDEX", "when": "above 24450", "note": "say"},
        None,
    ),
}
#: Each call that waits for the trader, and its arguments.
CONFIRMED: dict[str, tuple[str, dict[str, Any]]] = {
    "strategy save": (
        "save_python_strategy",
        {
            "filename": "ema",
            "source": 'import os\nKEY = os.getenv("OPENALGO_API_KEY")\n' + "# a line\n" * 1500,
        },
    ),
    "study save": (
        "save_openscript",
        {"filename": "ema", "source": "plot(close)\n", "replace": "yes"},
    ),
    "flow save": (
        "save_flow",
        {
            "name": "Funds",
            "workflow_json": json.dumps(
                {
                    "nodes": [
                        {"id": "n1", "type": "start", "position": {"x": 0, "y": 0}, "data": {}}
                    ],
                    "edges": [],
                }
            ),
        },
    ),
    "routine code": (
        "routine_code",
        {"code": "print('the close')\n", "name": "Close", "when": "weekdays at 15:35"},
    ),
}
#: The toolkit class and method of each tool that fetches market data.
STUBBED = {
    "plot_payoff": ("services.agent.tools.option_viz", "OptionVizToolkit"),
    "plot_combined_premium": ("services.agent.tools.option_viz", "OptionVizToolkit"),
    "stream_combo": ("services.agent.tools.live", "LiveToolkit"),
    "stream_quotes": ("services.agent.tools.live", "LiveToolkit"),
}


def _stub(method: Any) -> Any:
    @functools.wraps(method)
    def drawn(self: Any, *args: Any, **kwargs: Any) -> str:
        viz_sink.emit(self._sink, tool=method.__name__, kind="stub", spec={}, title=method.__name__)
        return "Drawn."

    return drawn


@pytest.fixture
def chat(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[int]:
    """A trader's chat in a scratch store, the market data tools stubbed, quotes answering."""
    import importlib

    from database import agent_db
    from services import quotes_service

    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    monkeypatch.setattr(builder.settings, "is_trading_enabled", lambda **_k: False)
    monkeypatch.setattr(builder.settings, "is_mcp_enabled", lambda **_k: False)
    monkeypatch.setattr(
        quotes_service,
        "get_quotes",
        lambda symbol, exchange, api_key=None: (
            True,
            {"status": "success", "data": {"ltp": 24400.0}},
            200,
        ),
    )
    for tool, (module, attr) in STUBBED.items():
        cls = getattr(importlib.import_module(module), attr)
        monkeypatch.setattr(cls, tool, _stub(getattr(cls, tool)))
    from services.agent.tools import chart as chart_module

    monkeypatch.setattr(
        chart_module,
        "get_history",
        lambda **_: (True, {"status": "success", "data": history_rows()}, 200),
    )
    monkeypatch.setattr(
        chart_module,
        "get_intervals",
        lambda **_: (True, {"data": {"days": ["D"], "minutes": [], "hours": []}}, 200),
    )
    created, failure = agent_db.create_conversation(USER, title="t")
    assert created is not None, failure
    bridge_host.stop()
    yield int(created["id"])
    bridge_host.stop()
    cleanup()


def _context(chat: int, sink: list[Any] | None = None, surface: str = "chat") -> ToolContext:
    extras: dict[str, Any] = {web_sources.KEY: web_sources.WebPageLog()}
    if sink is not None:
        extras[viz_sink.SINK_KEY] = sink
    if surface == "chart":
        extras.update(chart_context=CHART_CONTEXT, user_message="mark the levels on this chart")
    return ToolContext(
        api_key="k",
        conversation_id=chat,
        user_id=USER,
        web_search_enabled=False,
        surface=surface,
        extras=extras,
    )


class ApiChat:
    """An API model's turn: the tools as sent, called as agno calls them."""

    def __init__(self, chat: int, surface: str = "chat") -> None:
        self.chat = chat
        self.surface = surface
        self.sink: list[Any] = []
        self.context = _context(chat, self.sink, surface)
        sent = tool_directory.as_sent(surface, builder.run_toolkits(self.context))
        self.functions = {name: f for kit in sent for name, f in kit.functions.items()}

    def found(self, url: str) -> None:
        """This turn's web search returned ``url``, as the search toolkit remembers a result."""
        websearch.WebSearchToolkit(self.context)._remember_url(url)

    def reaches(self, tool: str) -> bool:
        if tool in self.functions:
            return True
        describe = bridge_tools.prepare(self.functions[tool_directory.DESCRIBE_TOOL])
        return not bridge_tools.run_function(describe, {"names": [tool]}).is_error

    def call(self, tool: str, arguments: dict[str, Any]) -> tuple[bool, list[Any]]:
        if tool in self.functions:
            function, called = self.functions[tool], arguments
        else:
            function = self.functions[tool_directory.CALL_TOOL]
            called = {"name": tool, "arguments": arguments}
        outcome = bridge_tools.run_function(bridge_tools.prepare(function), called)
        shown_tool, _shown = tool_directory.shown(function.name, called)
        frames = list(viz_sink.frame_hook(self.sink)(shown_tool, outcome.text))
        return not outcome.is_error, frames

    def card(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """The card the run's pause on ``tool`` shows, once agno holds the call for the trader."""
        assert self.functions[tool].requires_confirmation, f"{tool} runs without asking"
        execution = SimpleNamespace(tool_name=tool, tool_args=arguments, tool_call_id="c1")
        return stream._requirement_payload("r1", execution, self.chat)["args"]

    def skills_taught(self) -> bool:
        return any(
            section.key == "skills" for section in builder.skill_prompt_sections(self.surface)
        )

    def read(self, tool: str, arguments: dict[str, Any]) -> str:
        outcome = bridge_tools.run_function(bridge_tools.prepare(self.functions[tool]), arguments)
        assert not outcome.is_error, outcome.text
        return outcome.text


class EngineChat:
    """An engine's turn through the bridge; Claude Code defers by name, Codex does not."""

    def __init__(self, chat: int, kind: str, surface: str = "chat") -> None:
        self.context = _context(chat, [], surface)
        self.session = bridge_host.open_session(
            self.context, ask_trader=True, defer_tools=kind == "claude_code"
        )
        self.session.attach("run-parity", kind)
        self.client = StdioMcpClient.from_entry(self.session.mcp_server)
        self.client.initialize()

    def found(self, url: str) -> None:
        """The engine's own web search returned ``url``, as its stream reports one."""
        self.session.note_web([url])

    def reaches(self, tool: str) -> bool:
        return tool in {entry["name"] for entry in self.session.listing}

    def call(self, tool: str, arguments: dict[str, Any]) -> tuple[bool, list[Any]]:
        result = self.client.call_tool(tool, arguments)
        return not result["isError"], self.session.take_frames(tool, arguments)

    def card(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """The card the engine's request for ``tool`` shows; the trader then denies it."""
        seq = self.client.send_request("tools/call", {"name": tool, "arguments": arguments})
        frames: list[Any] = []

        def arrived() -> bool:
            frames.extend(self.session.take_live_frames())
            return bool(frames)

        assert wait_until(arrived, 30), f"{tool} did not wait for the trader"
        (frame,) = frames
        approvals.answer("run-parity", frame.request_id, user_id=USER, allow=False)
        assert self.client.wait_for(seq, 30)["result"]["isError"] is True
        assert frame.kind == "confirmation"
        return dict(frame.args)

    def skills_taught(self) -> bool:
        return any(
            section.key == "skills" for section in builder.tool_prompt_sections(self.context)
        )

    def read(self, tool: str, arguments: dict[str, Any]) -> str:
        result = self.client.call_tool(tool, arguments)
        assert not result["isError"], result
        return result["content"][0]["text"]

    def close(self) -> None:
        self.client.close()
        self.session.close()


def _turn(kind: str, chat: int, surface: str) -> Any:
    return ApiChat(chat, surface) if kind == "api" else EngineChat(chat, kind, surface)


@pytest.fixture(params=[(kind, surface) for surface in SURFACES for kind in MODEL_KINDS])
def model(request: pytest.FixtureRequest, chat: int) -> Iterator[Any]:
    kind, surface = request.param
    turn = _turn(kind, chat, surface)
    yield turn
    if isinstance(turn, EngineChat):
        turn.close()


@pytest.fixture(params=MODEL_KINDS)
def beside_the_chart(request: pytest.FixtureRequest, chat: int) -> Iterator[Any]:
    turn = _turn(request.param, chat, "chart")
    yield turn
    if isinstance(turn, EngineChat):
        turn.close()


@pytest.mark.parametrize("capability", list(FLAGSHIP))
def test_every_model_reaches_the_capability_and_its_call_draws_its_card(
    model: Any, capability: str
) -> None:
    tool, arguments, card = FLAGSHIP[capability]

    assert model.reaches(tool), f"{capability}: {tool} cannot be reached"
    ran, frames = model.call(tool, arguments)

    assert ran, f"{capability}: {tool} failed"
    if card is None:
        assert frames == []
    else:
        assert [type(frame) for frame in frames] == [card], capability
    if card is Ui:
        assert frames[0].delta == arguments["markup"]
        assert len(frames[0].view) == 12, "a view needs its id to keep its picked values"


@pytest.fixture
def deciding(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    approvals.reset_state()
    monkeypatch.setattr(approvals.audit, "record_decision", lambda *_a, **_k: 1)
    yield
    approvals.reset_state()


@pytest.mark.usefixtures("deciding")
@pytest.mark.parametrize("asked", list(CONFIRMED))
def test_every_model_waits_for_the_trader_with_the_one_card_of_the_call(
    model: Any, chat: int, asked: str
) -> None:
    tool, arguments = CONFIRMED[asked]

    assert model.reaches(tool), f"{asked}: {tool} cannot be reached"
    shown = model.card(tool, arguments)

    assert shown == approval_views.shown(tool, arguments, chat)[0], asked


def test_every_model_reads_the_skills_it_is_taught(model: Any) -> None:
    assert model.skills_taught()
    for tool in ("get_skill_instructions", "get_skill_reference"):
        assert model.reaches(tool), tool
    ran, _frames = model.call("get_skill_instructions", {"skill_name": "openscript"})

    assert ran


def test_every_model_reads_the_one_view_guide_and_none_has_it_in_its_prompt(model: Any) -> None:
    assert model.reaches(prompts.UI_GUIDE_TOOL)

    guide = model.read(prompts.UI_GUIDE_TOOL, {"topic": "openui"})

    assert guide == prompts.UI_GUIDES["openui"]
    assert "## Component Signatures" not in prompts.build_system_prompt(surface="chat")


def test_every_model_reaches_every_tool_a_view_reads(model: Any) -> None:
    for view in views.VIEWS.values():
        if view.tool is not None:
            assert model.reaches(view.tool), f"{view.name}: {view.tool}"


def _citing(url: str) -> dict[str, str]:
    return {
        "markup": 'root = Col([t, src])\nt = Table(["Rate", "Now"], [["Repo", "5.25%"]])\n'
        f'src = WebSources([{{url: "{url}", title: "Policy statement"}}])'
    }


def test_every_model_cites_only_a_page_its_own_web_step_returned_this_turn(model: Any) -> None:
    searched = "https://www.rbi.org.in/Scripts/AnnualPolicy.aspx"
    model.found(searched)

    ran, frames = model.call("render_ui", _citing(searched))
    refused, nothing = model.call("render_ui", _citing("https://example.com/never-searched"))
    scripted, none = model.call("render_ui", _citing("javascript:alert(1)"))

    assert ran and [type(frame) for frame in frames] == [Ui]
    assert not refused and nothing == []
    assert not scripted and none == []


@pytest.mark.parametrize(
    ("tool", "arguments", "group"),
    [
        ("draw_levels", {"count": 3}, "levels"),
        ("draw_zone", {"kind": "demand"}, "zone"),
        ("find_patterns", {}, "patterns"),
        ("clear_drawings", {}, None),
    ],
)
def test_every_model_draws_on_the_chart_beside_it_with_one_frame(
    beside_the_chart: Any, tool: str, arguments: dict[str, Any], group: str | None
) -> None:
    assert beside_the_chart.reaches(tool), tool

    ran, frames = beside_the_chart.call(tool, arguments)

    assert ran, tool
    assert [type(frame) for frame in frames] == [ChartCommand], tool
    (command,) = frames[0].commands
    assert command["group"] == group
    assert all(shape["id"].startswith("ai:") for shape in command.get("shapes", ()))


def test_every_model_reads_the_chart_it_was_sent_as_a_tool_result(beside_the_chart: Any) -> None:
    read = beside_the_chart.read("read_chart", {})

    assert read.startswith('<tool_result tool="read_chart"')
    assert '"symbol":"RELIANCE"' in read


def test_every_model_is_offered_the_chart_tools_beside_the_chart_only(model: Any) -> None:
    assert model.reaches("draw_levels") is (model.context.surface == "chart")
