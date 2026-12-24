"""Every kind of model reaches OpenAlgo's flagship capabilities, and a call draws its card.

On both surfaces a trader types on: the Agent chat and the agent panel beside the
chart on /trading, which is the same bot. On the chart surface every kind also
reads the chart the panel sent and draws on it, and a drawing reaches the turn as
the same ``chart_command`` frame.

A save and a routine's code wait for the trader on every kind of model, with one
card drawn by one view (``approval_views``); every kind reads the same skills,
and every kind asks the trader with the one question card, its turn ending there.
Every kind draws the same interactive views, reads the same view guide with
``read_ui_guide``, and reaches every tool a view reads through
``POST /agent/api/view-data``. A view on every kind cites a web page only when
that kind's own web step of the turn returned it. A data tool draws a card of
what it read on every kind, and says so, unless it is told not to or a chat app
started the turn. ``get_history`` draws its range as the price chart, and MCX
futures, tonight's live instruments, draw theirs on every kind.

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
import re
import sys
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, NamedTuple

import pytest
from agent_engines_harness import scratch_agent_db, wait_until
from test_agent_chart_surface import CHART_CONTEXT, history_rows

from services.agent import (
    approval_views,
    builder,
    data_results,
    prompts,
    stream,
    tool_directory,
    views,
    viz_sink,
    web_sources,
)
from services.agent import settings as agent_settings
from services.agent.engines import approvals, bridge_host, bridge_tools
from services.agent.engines import chat as engine_chat
from services.agent.engines.acp import core as acp_core
from services.agent.engines.spec import get_spec, tool_prefix_of
from services.agent.engines.turn import TurnRequest
from services.agent.frames import ChartCommand, Question, ToolEnd, ToolStart, Ui, Viz
from services.agent.skills import registry as skill_registry
from services.agent.tools import (
    CHAT_APP_KEY,
    ToolContext,
    agno_available,
    snapshot_cards,
    websearch,
)
from services.agent.web_prompt import web_prompt_section

pytestmark = pytest.mark.skipif(not agno_available(), reason="the agno package is not installed")

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "fixtures", "engines"))
from mcp_stdio_client import StdioMcpClient  # noqa: E402
from test_agent_engines_antigravity import (  # noqa: E402
    AGY_AGENT_COMMANDS,
    AGY_INITIALIZED,
    AGY_MODE,
    AGY_SESSION,
    rpc_line,
)

USER = "parity-trader"
MODEL_KINDS = ("api", "claude_code", "codex", "opencode", "antigravity", "grok_build")
SURFACES = ("chat", "chart")
#: The frame of one part of a long answer (``answer_parts.framed``), and its total.
PART = re.compile(
    r"^\[Part \d+ of (\d+) of the answer of \w+\.\]\n\n|\n\n\[(?:Call|That was) [^\]]*\]$"
)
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
    "dashboard of typed figures": (
        "render_ui",
        {
            "markup": 'root = Dashboard([lead])\nlead = Section("", [Row([c])])\n'
            'c = Card("Revenue, Rs crore", [TimeSeries(["Q1", "Q2", "Q3"], '
            '[Series("Revenue", [60583, 62613, 63437])], "bar")])'
        },
        Ui,
    ),
    "dashboard reading positions": (
        "render_ui",
        {
            "markup": 'root = Dashboard([lead])\npos = Query("positions", {}, {positions: []}, 30)\n'
            'lead = Section("", [Kpis([Kpi("Total P&L", @Sum(pos.positions.pnl), "currency")]), '
            'Row([c])])\nc = Card("Open positions", [Table([Column("Symbol", '
            'pos.positions.symbol, "primary"), Column("P&L", pos.positions.pnl, "number", '
            '"currency")])])'
        },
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


class Card(NamedTuple):
    """The card a trader's words call for: the call, the card's kind, what its spec holds
    and the line the tool's answer ends with."""

    tool: str
    arguments: dict[str, Any]
    kind: str
    holds: dict[str, Any]
    line: str


def _snapshot(tool: str, arguments: dict[str, Any], read: str, **holds: Any) -> Card:
    return Card(
        tool,
        arguments,
        snapshot_cards.SNAPSHOT_KIND,
        {"read": read, **holds},
        snapshot_cards.CARD_SHOWN,
    )


#: The nearest listed future of each of tonight's MCX instruments, as the contract
#: lookup tools name it.
CRUDEOIL = {"symbol": "CRUDEOIL19DEC26FUT", "exchange": "MCX"}
NATURALGAS = {"symbol": "NATURALGAS26DEC26FUT", "exchange": "MCX"}
GOLDM = {"symbol": "GOLDM05JAN27FUT", "exchange": "MCX"}
SILVERM = {"symbol": "SILVERM27FEB27FUT", "exchange": "MCX"}
SNAPSHOTS: dict[str, Card] = {
    "quote of X": _snapshot("get_quote", {"symbol": "SBIN", "exchange": "NSE"}, "quotes"),
    "quotes of X, Y, Z": _snapshot(
        "get_quotes", {"symbols": "NSE:SBIN, NSE:INFY, NSE:TCS"}, "multi_quotes"
    ),
    "depth of X": _snapshot("get_depth", {"symbol": "SBIN", "exchange": "NSE"}, "depth"),
    "my funds": _snapshot("get_funds", {}, "funds"),
    "quote of CRUDEOIL": _snapshot("get_quote", CRUDEOIL, "quotes", args=CRUDEOIL),
    "depth of NATURALGAS": _snapshot("get_depth", NATURALGAS, "depth", args=NATURALGAS),
    "quotes of CRUDEOIL, GOLDM, SILVERM": _snapshot(
        "get_quotes",
        {"symbols": [CRUDEOIL, GOLDM, SILVERM]},
        "multi_quotes",
        args={"symbols": [CRUDEOIL, GOLDM, SILVERM]},
    ),
    "chart of GOLDM 15m": Card(
        "get_history",
        {**GOLDM, "interval": "15m"},
        "candles",
        {**GOLDM, "interval": "15m", "bar_count": 3},
        snapshot_cards.CHART_SHOWN,
    ),
}
#: Where today's commodity session opens, in IST.
SESSION = datetime(2026, 12, 11, 9, 0, tzinfo=timezone(timedelta(hours=5, minutes=30)))


def _bars(start: datetime, step: timedelta, closes: list[float]) -> list[dict[str, Any]]:
    return [
        {
            "timestamp": int((start + step * index).timestamp()),
            "open": close - 2,
            "high": close + 5,
            "low": close - 5,
            "close": close,
            "volume": 40,
        }
        for index, close in enumerate(closes)
    ]


def _history(
    symbol: str,
    exchange: str,
    interval: str,
    start_date: str,
    end_date: str,
    source: str = "api",
    api_key: str | None = None,
) -> tuple[bool, dict[str, Any], int]:
    """Three 15 minute candles of today's session, or the two daily candles before it."""
    if interval == "D":
        rows = _bars(SESSION - timedelta(days=2), timedelta(days=1), [13010.0, 13020.0])
    else:
        rows = _bars(SESSION, timedelta(minutes=15), [13030.0, 13045.0, 13040.0])
    return True, {"status": "success", "data": rows}, 200


ASK_TOOL = "ask_trader"
QUESTIONS = {
    "questions": [
        {"question": "Which expiry?", "options": [{"label": "Weekly"}, {"label": "Monthly"}]}
    ]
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
    from services import (
        depth_service,
        funds_service,
        history_service,
        intervals_service,
        quotes_service,
    )
    from services.agent.tools import chart, indicators, market
    from services.agent.tools.price_reference import forget_previous_closes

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
    monkeypatch.setattr(
        quotes_service,
        "get_multiquotes",
        lambda symbols, api_key=None: (
            True,
            {
                "status": "success",
                "results": [{**pair, "data": {"ltp": 800.0}} for pair in symbols],
            },
            200,
        ),
    )
    monkeypatch.setattr(
        depth_service,
        "get_depth",
        lambda symbol, exchange, api_key=None: (
            True,
            {"status": "success", "data": {"bids": [{"price": 800, "quantity": 5}], "ltp": 800.5}},
            200,
        ),
    )
    monkeypatch.setattr(
        funds_service,
        "get_funds",
        lambda api_key=None: (
            True,
            {"status": "success", "data": {"availablecash": "1000.00"}},
            200,
        ),
    )
    for reader in (history_service, chart, indicators):
        monkeypatch.setattr(reader, "get_history", _history)
    monkeypatch.setattr(
        intervals_service,
        "get_intervals",
        lambda api_key=None: (
            True,
            {"status": "success", "data": {"minutes": ["1m", "15m"], "days": ["D"]}},
            200,
        ),
    )
    monkeypatch.setattr(market, "is_listed", lambda _symbol, _exchange: True)
    forget_previous_closes()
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
    forget_previous_closes()
    cleanup()


def _context(
    chat: int, sink: list[Any] | None = None, cards: bool = True, surface: str = "chat"
) -> ToolContext:
    """A turn of a bot with every skill turned on; ``cards`` False for a turn a chat app
    started."""
    extras: dict[str, Any] = {
        web_sources.KEY: web_sources.WebPageLog(),
        data_results.KEY: data_results.TurnResults(),
    }
    if sink is not None:
        extras[viz_sink.SINK_KEY] = sink
    if cards:
        extras[snapshot_cards.KEY] = snapshot_cards.SnapshotCards()
    else:
        extras[CHAT_APP_KEY] = True
    if surface == "chart":
        extras.update(chart_context=CHART_CONTEXT, user_message="mark the levels on this chart")
    return ToolContext(
        api_key="k",
        conversation_id=chat,
        user_id=USER,
        web_search_enabled=False,
        surface=surface,
        extras=extras,
        skills=frozenset(skill_registry.builtin_names()),
    )


class ApiChat:
    """An API model's turn: the tools as sent, called as agno calls them."""

    prefix = ""

    def __init__(self, chat: int, cards: bool = True, surface: str = "chat") -> None:
        self.chat = chat
        self.surface = surface
        self.sink: list[Any] = viz_sink.new_sink()
        self.context = _context(chat, self.sink, cards, surface)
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

    def sends_whole(self, tool: str) -> bool:
        return tool in self.functions

    def prompt(self) -> str:
        return prompts.build_system_prompt(
            surface=self.surface,
            extra_sections=builder.tool_prompt_sections(self.context),
            toolkits=self.context.offered_toolkits,
        )

    def web_prompt(self) -> str:
        """The prompt of a turn with the web on: OpenAlgo's web tools are offered."""
        context = replace(self.context, web_search_enabled=True)
        return prompts.build_system_prompt(
            surface=self.surface,
            extra_sections=builder.tool_prompt_sections(context),
            toolkits=context.offered_toolkits,
        )

    def descriptions(self) -> dict[str, str]:
        return {name: f.to_dict().get("description") or "" for name, f in self.functions.items()}

    def said(self, tool: str, arguments: dict[str, Any]) -> tuple[bool, str, list[Any]]:
        if tool in self.functions:
            function, called = self.functions[tool], arguments
        else:
            function = self.functions[tool_directory.CALL_TOOL]
            called = {"name": tool, "arguments": arguments}
        prepared = bridge_tools.prepare(function, builder.tool_hooks(self.context))
        outcome = bridge_tools.run_function(prepared, called)
        shown_tool, _shown = tool_directory.shown(function.name, called)
        frames = list(viz_sink.frame_hook(self.sink)(shown_tool, outcome.text))
        return not outcome.is_error, outcome.text, frames

    def call(self, tool: str, arguments: dict[str, Any]) -> tuple[bool, list[Any]]:
        ran, _said, frames = self.said(tool, arguments)
        return ran, frames

    def card(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """The card the run's pause on ``tool`` shows, once agno holds the call for the trader."""
        assert self.functions[tool].requires_confirmation, f"{tool} runs without asking"
        execution = SimpleNamespace(tool_name=tool, tool_args=arguments, tool_call_id="c1")
        return stream._requirement_payload("r1", execution, self.chat)["args"]

    def skills_taught(self) -> bool:
        return any(
            section.key == "skills" for section in builder.skill_prompt_sections(self.context)
        )

    def read(self, tool: str, arguments: dict[str, Any]) -> str:
        outcome = bridge_tools.run_function(bridge_tools.prepare(self.functions[tool]), arguments)
        assert not outcome.is_error, outcome.text
        return outcome.text

    def ends_turn_on(self, tool: str) -> bool:
        """agno ends the run on the call's result."""
        return bool(self.functions[tool].stop_after_tool_call)


class EngineChat:
    """An engine's turn through the bridge, its tools listed and named as its spec says:
    Claude Code defers most by name, and Claude Code, OpenCode and Antigravity put a
    prefix before each name. Grok Build SDK's stream announces each call before it
    reaches the bridge, and it reads a long answer part by part."""

    def __init__(self, chat: int, kind: str, cards: bool = True, surface: str = "chat") -> None:
        spec = get_spec(kind)
        self.own_web = bool(spec.confinement.web_tools)
        self.context = _context(chat, viz_sink.new_sink(), cards, surface)
        self.announces = spec.confinement.calls_announced
        self.session = bridge_host.open_session(
            self.context,
            ask_trader=True,
            defer_tools=bool(spec.confinement.lookup_tools),
            tool_prefix=tool_prefix_of(spec),
            announced_only=self.announces,
            answer_bytes=spec.confinement.answer_bytes,
        )
        self.prefix = tool_prefix_of(spec).format(server=self.session.name)
        self.session.attach("run-parity", kind)
        self.client = StdioMcpClient.from_entry(self.session.mcp_server)
        self.client.initialize()

    def found(self, url: str) -> None:
        """The engine's own web search returned ``url``, as its stream reports one."""
        self.session.note_web([url])

    def reaches(self, tool: str) -> bool:
        return tool in {entry["name"] for entry in self.session.listing}

    def sends_whole(self, tool: str) -> bool:
        return any(e["name"] == tool and "_meta" not in e for e in self.session.listing)

    def prompt(self) -> str:
        return prompts.build_engine_system_prompt(
            surface=self.context.surface,
            read_tools=True,
            extra_sections=builder.tool_prompt_sections(self.context),
            toolkits=self.context.offered_toolkits,
            tool_prefix=self.prefix,
        )

    def web_prompt(self) -> str:
        """The prompt of a turn with the web on, as ``engine_chat.open_tools`` builds it: an
        engine with its own web tools uses them, any other OpenAlgo's."""
        context = replace(self.context, web_search_enabled=not self.own_web)
        return prompts.build_engine_system_prompt(
            surface=context.surface,
            read_tools=True,
            web=self.own_web,
            extra_sections=builder.tool_prompt_sections(context, own_web=self.own_web),
            toolkits=context.offered_toolkits,
            tool_prefix=self.prefix,
        )

    def descriptions(self) -> dict[str, str]:
        return {entry["name"]: entry["description"] for entry in self.session.listing}

    def _announce(self, tool: str, arguments: dict[str, Any]) -> None:
        if self.announces:
            self.session.announce(tool, arguments)

    def call_tool(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """The call as the engine makes it: announced first where its stream does,
        and every part of a long answer read and joined."""
        self._announce(tool, arguments)
        result = self.client.call_tool(tool, arguments)
        text = str(result["content"][0].get("text", "")) if result.get("content") else ""
        found = PART.match(text)
        if found is None:
            return result
        bodies = [PART.sub("", text)]
        for _ in range(int(found.group(1)) - 1):
            self._announce(tool, arguments)
            following = self.client.call_tool(tool, arguments)
            bodies.append(PART.sub("", str(following["content"][0]["text"])))
        return {**result, "content": [{"type": "text", "text": "".join(bodies)}]}

    def said(self, tool: str, arguments: dict[str, Any]) -> tuple[bool, str, list[Any]]:
        result = self.call_tool(tool, arguments)
        text = "".join(str(part.get("text", "")) for part in result["content"])
        return not result["isError"], text, self.session.take_frames(tool, arguments)

    def call(self, tool: str, arguments: dict[str, Any]) -> tuple[bool, list[Any]]:
        ran, _said, frames = self.said(tool, arguments)
        return ran, frames

    def card(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """The card the engine's request for ``tool`` shows; the trader then denies it."""
        self._announce(tool, arguments)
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
        result = self.call_tool(tool, arguments)
        assert not result["isError"], result
        return result["content"][0]["text"]

    def ends_turn_on(self, tool: str) -> bool:
        """After the call, the bridge refuses the rest of the turn, so the engine ends it."""
        refused = self.call_tool("routine_manage", {"action": "list"})
        said = refused["content"][0]["text"]
        return refused["isError"] and said == bridge_host.ASKED_TEXT.format(name="routine_manage")

    def close(self) -> None:
        self.client.close()
        self.session.close()


def _model_of(kind: str, chat: int, cards: bool, surface: str = "chat") -> Iterator[Any]:
    if kind == "api":
        yield ApiChat(chat, cards, surface)
        return
    engine = EngineChat(chat, kind, cards, surface)
    yield engine
    engine.close()


@pytest.fixture(params=[(kind, surface) for surface in SURFACES for kind in MODEL_KINDS])
def model(request: pytest.FixtureRequest, chat: int) -> Iterator[Any]:
    kind, surface = request.param
    yield from _model_of(kind, chat, cards=True, surface=surface)


@pytest.fixture(params=MODEL_KINDS)
def beside_the_chart(request: pytest.FixtureRequest, chat: int) -> Iterator[Any]:
    yield from _model_of(request.param, chat, cards=True, surface="chart")


@pytest.fixture(params=MODEL_KINDS)
def app_model(request: pytest.FixtureRequest, chat: int) -> Iterator[Any]:
    """A model in a turn a chat app started."""
    yield from _model_of(request.param, chat, cards=False)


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


def test_every_model_asks_the_trader_with_the_one_question_card_and_its_turn_ends_there(
    model: Any,
) -> None:
    assert model.reaches(ASK_TOOL)
    ran, frames = model.call(ASK_TOOL, QUESTIONS)

    assert ran
    assert [type(frame) for frame in frames] == [Question]
    (card,) = frames
    assert [question["question"] for question in card.questions] == ["Which expiry?"]
    assert model.ends_turn_on(ASK_TOOL)


def test_every_model_reads_the_skills_it_is_taught(model: Any) -> None:
    assert model.skills_taught()
    for tool in ("get_skill_instructions", "get_skill_reference"):
        assert model.reaches(tool), tool
    ran, _frames = model.call("get_skill_instructions", {"skill_name": "openscript"})

    assert ran


def test_every_model_reads_the_one_view_guide_and_none_has_it_in_its_prompt(model: Any) -> None:
    assert model.reaches(prompts.UI_GUIDE_TOOL)

    guide = model.read(prompts.UI_GUIDE_TOOL, {"topic": "openui"})

    assert guide == prompts.tools_in_full(prompts.UI_GUIDES["openui"], model.prefix)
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


#: Wording that told a model web or typed figures are never drawn, or that the chart
#: panel draws no view: chat 106 refused a web shareholding chart with the last.
NEVER_DRAWN = (
    "never drawn",
    "read in web text",
    "The chart panel has none",
    "only work from broker",
    "come from its own reads",
)
#: The tools whose descriptions decide whether figures are drawn.
VIEW_TOOLS = ("show_data", "render_ui", prompts.UI_GUIDE_TOOL)
SHAREHOLDING_PAGE = "https://www.bseindia.com/corporates/shpSecurities.aspx?scripcd=500325"
SHAREHOLDING_DONUT = (
    "root = Col([title, chart, src])\n"
    'title = Title("RELIANCE shareholding", "lg")\n'
    'chart = Chart("donut", [{holder: "Promoters", pct: 50.1}, {holder: "FIIs", pct: 19.2}, '
    '{holder: "DIIs", pct: 19.5}, {holder: "Public", pct: 11.2}], "holder", ["pct"], "percent")\n'
    f'src = WebSources([{{url: "{SHAREHOLDING_PAGE}", title: "Shareholding pattern"}}])'
)


def test_no_model_is_told_web_or_typed_figures_are_never_drawn(model: Any) -> None:
    prompt = " ".join(model.prompt().split())
    described = model.descriptions()

    for text in (prompt, *(" ".join(described[tool].split()) for tool in VIEW_TOOLS)):
        for wording in NEVER_DRAWN:
            assert wording not in text, wording
    assert re.search(r"figures from a web page[^.;]*render_ui", prompt, re.IGNORECASE), (
        "no route to render_ui"
    )
    assert "WebSources" in prompt
    assert "Numbers typed by the assistant" in prompt


#: What a figure is when it must be read, never typed into a view.
NEVER_TYPED = (
    "a price",
    "a candle",
    "change",
    "52-week high or low",
    "VWAP",
    "volume",
    "open interest",
    "a Greek",
    "P&L",
    "funds, holdings, positions",
)


def test_every_model_is_told_market_and_account_figures_are_read_never_typed(model: Any) -> None:
    prompt = " ".join(model.prompt().split())
    ran, refused, _frames = model.said("show_data", {"shape": "auto", "source": "web-1"})

    assert not ran
    for text in (prompt, " ".join(refused.split())):
        for figure in NEVER_TYPED:
            assert figure in text, figure
    assert "shareholding" in prompt


def test_show_data_names_the_drawing_tools_as_each_model_calls_them(model: Any) -> None:
    ran, refused, _frames = model.said("show_data", {"shape": "auto", "source": "web-1"})
    described = model.descriptions()["show_data"]

    assert not ran
    for text in (refused, described):
        assert f"{model.prefix}render_ui" in text
        if model.prefix:
            assert re.findall(r"(?<!\w)(?:render_ui|read_ui_guide)(?!\w)", text) == []
    assert f"{model.prefix}read_ui_guide" in refused


def test_every_model_sends_the_view_tools_whole_and_draws_web_figures_cited(model: Any) -> None:
    """Chat 106: web search, the view guide, then a donut of the page's figures."""
    for tool in VIEW_TOOLS:
        assert model.sends_whole(tool), f"{tool} is sent by name only"
    model.found(SHAREHOLDING_PAGE)

    guide = model.read(prompts.UI_GUIDE_TOOL, {"topic": "openui"})
    ran, said, frames = model.said("render_ui", {"markup": SHAREHOLDING_DONUT})

    assert 'Chart("donut"' in guide and "WebSources(" in guide
    assert ran, said
    assert [type(frame) for frame in frames] == [Ui]
    assert frames[0].pages == (SHAREHOLDING_PAGE,)


SHAREHOLDING_DASHBOARD = (
    "root = Dashboard([lead, src])\n"
    'lead = Section("", [Row([c])])\n'
    'c = Card("RELIANCE shareholding", [Donut(["Promoters", "FIIs", "DIIs", "Public"], '
    '[50.1, 19.2, 19.5, 11.2], "percent")], "half", "Percent of shares, latest quarter")\n'
    f'src = WebSources([{{url: "{SHAREHOLDING_PAGE}", title: "Shareholding pattern"}}])'
)


def test_every_model_draws_a_dashboard_of_web_figures_cited(model: Any) -> None:
    """The dashboard library's Donut, cited, after the dashboard guide."""
    model.found(SHAREHOLDING_PAGE)

    guide = model.read(prompts.UI_GUIDE_TOOL, {"topic": "dashboard"})
    ran, said, frames = model.said("render_ui", {"markup": SHAREHOLDING_DASHBOARD})

    assert guide == prompts.tools_in_full(prompts.UI_GUIDES["dashboard"], model.prefix)
    assert "Donut(labels: string[], values: number[]" in guide and "WebSources(" in guide
    assert ran, said
    assert [type(frame) for frame in frames] == [Ui]
    assert frames[0].pages == (SHAREHOLDING_PAGE,)


def test_every_model_refuses_a_typed_price_in_a_dashboard(model: Any) -> None:
    markup = (
        'root = Dashboard([lead])\nlead = Section("", [Row([c])])\n'
        'c = Card("Banks", [Table([Column("Symbol", ["SBIN"]), Column("LTP", [812.5])])])'
    )

    ran, said, frames = model.said("render_ui", {"markup": markup})

    assert not ran and frames == []
    assert "LTP" in said and "Query" in said


def test_every_model_carries_the_view_core_in_its_prompt(model: Any) -> None:
    core = prompts.tools_in_full(prompts.OPENUI_CORE, model.prefix)

    assert core in model.prompt()
    assert "root = Dashboard(" in core


def test_every_model_draws_a_data_view_of_a_read_it_kept(model: Any) -> None:
    ran, said, _cards = model.said("get_quotes", {"symbols": "NSE:SBIN, NSE:INFY, NSE:TCS"})
    assert ran, said
    label = re.search(r"\br1-[\w-]+", said)
    assert label is not None, said

    drew, answer, frames = model.said(
        "show_data", {"shape": "ranking", "source": label.group(0), "options": {"value": "ltp"}}
    )

    assert drew, answer
    assert [(type(frame), frame.kind) for frame in frames] == [(Viz, "data_view")]


#: Where a company's figures are read, in the order every model is taught.
SOURCE_ORDER = (
    "https://www.screener.in/company/<NSE symbol>/consolidated/",
    "BSE's quote page",
    "NSE's quote page",
    "The company's investor pages",
    "trendlyne.com, tickertape.in, moneycontrol.com, valueresearchonline.com",
)


def test_every_model_with_the_web_reads_a_company_s_figures_from_the_same_sources(
    model: Any,
) -> None:
    prompt = model.web_prompt()
    shared = web_prompt_section(
        agent_settings.DEFAULT_WEBSEARCH_PREFERRED_SOURCES, own_web_tools=True
    )

    assert shared is not None and shared.body in prompt
    at = [prompt.index(source) for source in SOURCE_ORDER]
    assert at == sorted(at)
    for rule in (
        "open these pages in order, searching only for one you cannot name",
        "shows no date, or a price-based figure is not today's",
        "say in one line which source you used and why",
        "over 2% on market cap, any reported result): say so, use the exchange's",
        "News, blogs, LinkedIn and Wikipedia never give a figure",
    ):
        assert rule in prompt, rule
    assert "WHERE TO LOOK FOR COMPANY FIGURES" not in model.prompt()


def test_every_model_draws_a_comparison_of_three_companies_unasked(model: Any) -> None:
    said = " ".join(model.prompt().split())

    assert (
        "A figure compared across three or more companies or periods (market cap, P/E, "
        "results): a chart, even unasked, in one view with its table, not a markdown table."
    ) in said


def test_the_chat_page_tells_every_model_the_same_when_to_draw(model: Any) -> None:
    body = prompts.tools_in_full(prompts.DRAW_DELIBERATELY_SECTION.body, model.prefix)
    deliberate = " ".join(body.split())

    assert (deliberate in " ".join(model.prompt().split())) is (model.context.surface == "chat")


def test_a_shown_view_s_answer_tells_no_model_to_restate_its_figures(model: Any) -> None:
    ran, said, _frames = model.said("render_ui", {"markup": MARKUP})

    assert ran, said
    assert "do not restate its numbers" in said


@pytest.mark.parametrize("asked", list(SNAPSHOTS))
def test_every_model_draws_a_data_tools_card_and_is_told_not_to_retype_it(
    model: Any, asked: str
) -> None:
    card = SNAPSHOTS[asked]

    assert model.reaches(card.tool), f"{asked}: {card.tool} cannot be reached"
    ran, said, frames = model.said(card.tool, card.arguments)

    assert ran, said
    assert [type(frame) for frame in frames] == [Viz], asked
    assert frames[0].kind == card.kind
    assert {name: frames[0].spec[name] for name in card.holds} == card.holds
    assert said.count(card.line) == 1
    assert said.rstrip().endswith(card.line)


@pytest.mark.parametrize("asked", ["quote of X", "chart of GOLDM 15m"])
def test_every_model_draws_no_card_for_figures_it_reads_only_to_reason_with(
    model: Any, asked: str
) -> None:
    card = SNAPSHOTS[asked]

    ran, said, frames = model.said(card.tool, {**card.arguments, "display": False})

    assert ran, said
    assert frames == []
    assert card.line not in said


@pytest.mark.parametrize("asked", list(SNAPSHOTS))
def test_no_model_in_a_chat_app_turn_draws_a_card_or_is_told_of_one(
    app_model: Any, asked: str
) -> None:
    card = SNAPSHOTS[asked]

    ran, said, frames = app_model.said(card.tool, card.arguments)

    assert ran, said
    assert frames == []
    assert card.line not in said


def test_no_model_in_a_chat_app_turn_is_offered_a_view_it_writes(app_model: Any) -> None:
    """A chat app shows no view the model writes, so reading the guide and drawing one is
    work for nothing; show_data stays, its table sent as text."""
    prompt = app_model.prompt()
    flat = " ".join(prompt.split())

    assert not app_model.reaches("render_ui")
    assert app_model.reaches("show_data")
    if app_model.reaches(prompts.UI_GUIDE_TOOL):
        ran, _said, _frames = app_model.said(prompts.UI_GUIDE_TOOL, {"topic": "openui"})
        assert not ran
    assert prompts.OPENUI_POINTER_SECTION.title not in prompt
    assert prompts.CHAT_APP_SECTION.title in prompt
    assert "never say a chart is shown" in flat


def test_a_turn_on_the_page_is_not_told_it_is_in_a_chat_app(model: Any) -> None:
    assert prompts.CHAT_APP_SECTION.title not in model.prompt()


def test_every_model_whose_answer_is_also_sent_as_text_is_told_to_write_out_its_figures(
    model: Any,
) -> None:
    from services.agent import tools as agent_tools

    assert "must be written out" not in " ".join(model.prompt().split())

    model.context.extras[agent_tools.SENT_AS_TEXT_KEY] = True

    told = model.prompt()
    assert prompts.SENT_AS_TEXT_SECTION.title in told
    assert "must be written out" in " ".join(told.split())


#: The contracts the symbol table lists, and the near-month future of each bare
#: underlying, as the near-month lookup finds it.
LISTED = {
    ("CRUDEOIL19DEC26FUT", "MCX"),
    ("CRUDEOIL19JAN27FUT", "MCX"),
    ("GOLDM05JAN27FUT", "MCX"),
    ("NIFTY30DEC26FUT", "NFO"),
    ("SBIN", "NSE"),
}
NEAR_MONTHS = {
    ("CRUDEOIL", "MCX"): {"symbol": "CRUDEOIL19DEC26FUT", "exchange": "MCX", "expiry": "19-DEC-26"},
    ("NIFTY", "NFO"): {"symbol": "NIFTY30DEC26FUT", "exchange": "NFO", "expiry": "30-DEC-26"},
}
CRUDEOIL_NEAR = {"from": "CRUDEOIL", **NEAR_MONTHS[("CRUDEOIL", "MCX")], "expires_today": False}
CRUDEOIL_LINE = (
    "CRUDEOIL on MCX is an underlying, not a contract: this is its near-month future "
    "CRUDEOIL19DEC26FUT (expiry 19-DEC-26), not a spot price."
)


@pytest.fixture
def near_months(chat: int, monkeypatch: pytest.MonkeyPatch) -> None:
    """The symbol table holds :data:`LISTED`; a quote of anything else is refused."""
    from services import option_symbol_service, quotes_service, search_service
    from services.agent.tools import market, near_month

    def upcoming(name: str, exchange: str, _today: date) -> list[dict[str, Any]]:
        found = NEAR_MONTHS.get((name, exchange))
        if found is None:
            return []
        expiry = datetime.strptime(found["expiry"], "%d-%b-%y").date()
        return [{**found, "expiry_date": expiry}]

    monkeypatch.setattr(market, "is_listed", lambda symbol, exchange: (symbol, exchange) in LISTED)
    monkeypatch.setattr(option_symbol_service, "upcoming_futures", upcoming)
    monkeypatch.setattr(near_month, "instruments_loaded", lambda _exchange: True)
    monkeypatch.setattr(
        search_service,
        "search_symbols",
        lambda query, exchange=None, api_key=None: (
            True,
            {"data": [{"symbol": s} for s, venue in sorted(LISTED) if venue == exchange]},
            200,
        ),
    )

    def quote(symbol: str, exchange: str, api_key: Any = None) -> tuple[bool, dict[str, Any], int]:
        if (symbol, exchange) not in LISTED:
            return False, {"status": "error", "message": f"Symbol {symbol} not found"}, 400
        return True, {"status": "success", "data": {"ltp": 6012.0}}, 200

    monkeypatch.setattr(quotes_service, "get_quotes", quote)


NEAR_MONTH_CARDS = {
    "quote of CRUDEOIL": (
        "get_quote",
        {"symbol": "CRUDEOIL", "exchange": "MCX"},
        "CRUDEOIL, near month: CRUDEOIL19DEC26FUT",
        {"args": CRUDEOIL, "resolved": [CRUDEOIL_NEAR]},
    ),
    "depth of NIFTY": (
        "get_depth",
        {"symbol": "NIFTY", "exchange": "NFO"},
        "NIFTY, near month: NIFTY30DEC26FUT",
        {
            "args": {"symbol": "NIFTY30DEC26FUT", "exchange": "NFO"},
            "resolved": [
                {"from": "NIFTY", **NEAR_MONTHS[("NIFTY", "NFO")], "expires_today": False}
            ],
        },
    ),
    "quotes of CRUDEOIL, GOLDM05JAN27FUT, SBIN": (
        "get_quotes",
        {"symbols": "MCX:CRUDEOIL, MCX:GOLDM05JAN27FUT, NSE:SBIN"},
        "Quotes CRUDEOIL19DEC26FUT, GOLDM05JAN27FUT, SBIN",
        {
            "args": {"symbols": [CRUDEOIL, GOLDM, {"symbol": "SBIN", "exchange": "NSE"}]},
            "resolved": [CRUDEOIL_NEAR],
        },
    ),
    "chart of CRUDEOIL 15m": (
        "get_history",
        {"symbol": "CRUDEOIL", "exchange": "MCX", "interval": "15m"},
        "CRUDEOIL, near month: CRUDEOIL19DEC26FUT MCX 15m",
        {"symbol": "CRUDEOIL19DEC26FUT", "bar_count": 3, "resolved": [CRUDEOIL_NEAR]},
    ),
    "quote of CRUDEOIL19DEC26FUT": (
        "get_quote",
        CRUDEOIL,
        "Quote CRUDEOIL19DEC26FUT",
        {"args": CRUDEOIL, "resolved": []},
    ),
    "show_instrument of CRUDEOIL": (
        "show_instrument",
        {"symbol": "CRUDEOIL", "exchange": "MCX", "interval": "15m"},
        "CRUDEOIL, near month: CRUDEOIL19DEC26FUT MCX",
        {"symbol": "CRUDEOIL19DEC26FUT", "resolved": [CRUDEOIL_NEAR]},
    ),
}


@pytest.mark.parametrize("asked", list(NEAR_MONTH_CARDS))
def test_every_model_reads_a_bare_underlying_as_its_near_month_future(
    near_months: None, model: Any, asked: str
) -> None:
    tool, arguments, title, holds = NEAR_MONTH_CARDS[asked]

    ran, said, frames = model.said(tool, arguments)

    assert ran, said
    (frame,) = frames
    assert frame.title == title
    assert {name: frame.spec[name] for name in holds} == holds
    assert ("near-month future" in said) == bool(holds["resolved"])
    if holds["resolved"] == [CRUDEOIL_NEAR]:
        assert CRUDEOIL_LINE in said


def test_every_model_offers_near_matches_for_an_unknown_name_and_draws_no_card(
    near_months: None, model: Any
) -> None:
    ran, said, frames = model.said("get_quote", {"symbol": "CRUDE", "exchange": "MCX"})

    assert not ran
    assert frames == []
    assert "Near matches on MCX: CRUDEOIL19DEC26FUT, CRUDEOIL19JAN27FUT." in said


def test_every_model_computes_an_indicator_on_the_near_month(
    near_months: None, model: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from services.agent.tools import indicators

    read: list[str] = []

    def history(symbol: str, **kwargs: Any) -> tuple[bool, dict[str, Any], int]:
        read.append(symbol)
        return _history(symbol, **kwargs)

    monkeypatch.setattr(indicators, "get_history", history)

    ran, said, frames = model.said(
        "compute_indicator",
        {
            "symbol": "CRUDEOIL",
            "exchange": "MCX",
            "indicator": "sma",
            "interval": "15m",
            "params": {"period": 2},
        },
    )

    assert ran, said
    assert frames == []
    assert read and set(read) == {"CRUDEOIL19DEC26FUT"}
    assert CRUDEOIL_LINE in said


@pytest.mark.parametrize(
    ("tool", "arguments", "group"),
    [
        ("draw_levels", {"count": 3}, "levels"),
        ("draw_trendline", {"side": "auto"}, "trendline"),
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

    assert re.match(r'<tool_result (result="r1-[a-z]{3}" )?tool="read_chart"', read), read
    assert '"symbol":"RELIANCE"' in read


def test_every_model_is_offered_the_chart_tools_beside_the_chart_only(model: Any) -> None:
    assert model.reaches("draw_levels") is (model.context.surface == "chart")


#: Every engine that runs a turn through the bridge.
ENGINE_KINDS = ("claude_code", "codex", "opencode", "antigravity", "grok")
#: The engines a turn lets ask the trader before a call runs.
ASKING_KINDS = tuple(
    kind for kind in ENGINE_KINDS if bridge_host.can_ask_trader(get_spec(kind).mcp_call_timeout)
)
#: agy 1.5.30 and 1.5.31 add this key to the ``args`` and ``rawInput`` of every call
#: they report, and call the tool without it.
SUMMARY = {"toolSummary": "Fetch the figures"}
AGY = get_spec("antigravity")


def _engine_bridge(chat: int, kind: str) -> bridge_host.BridgeSession:
    """The bridge opened as a turn of ``kind`` opens it."""
    session = engine_chat.open_tools(_context(chat, viz_sink.new_sink()), get_spec(kind)).bridge
    session.attach("run-parity", kind)
    return session


@pytest.fixture(params=ENGINE_KINDS)
def engine_turn(
    request: pytest.FixtureRequest, chat: int
) -> Iterator[tuple[bridge_host.BridgeSession, StdioMcpClient]]:
    """A turn's bridge as the engine opens it, and the engine's MCP client on it."""
    session = _engine_bridge(chat, request.param)
    client = StdioMcpClient.from_entry(session.mcp_server)
    client.initialize()
    yield session, client
    client.close()
    session.close()


def _declined(session: bridge_host.BridgeSession, client: StdioMcpClient, tool: str) -> dict:
    """Call ``tool`` with its :data:`CONFIRMED` arguments and decline its card as the trader."""
    arguments = next(called for name, called in CONFIRMED.values() if name == tool)
    params = {"name": tool, "arguments": arguments, "_meta": {"progressToken": 1}}
    seq = client.send_request("tools/call", params)
    frames: list[Any] = []

    def arrived() -> bool:
        frames.extend(session.take_live_frames())
        return bool(frames)

    assert wait_until(arrived, 30), f"{tool} did not wait for the trader"
    approvals.answer("run-parity", frames[0].request_id, user_id=USER, allow=False)
    return client.wait_for(seq, 30)["result"]


@pytest.mark.parametrize("asked", ["quote of X", "chart of GOLDM 15m"])
def test_every_engine_draws_the_card_of_a_call_it_reports_with_a_key_the_tool_does_not_take(
    engine_turn: tuple[bridge_host.BridgeSession, StdioMcpClient], asked: str
) -> None:
    session, client = engine_turn
    card = SNAPSHOTS[asked]

    assert client.call_tool(card.tool, card.arguments)["isError"] is False
    frames = session.take_frames(card.tool, {**card.arguments, **SUMMARY})

    assert [type(frame) for frame in frames] == [Viz], asked
    assert frames[0].kind == card.kind


def test_every_engine_gives_two_calls_reported_apart_only_by_such_a_key_a_card_each(
    engine_turn: tuple[bridge_host.BridgeSession, StdioMcpClient],
) -> None:
    session, client = engine_turn
    tool, arguments, _card = FLAGSHIP["payoff chart"]
    for _ in range(2):
        assert client.call_tool(tool, arguments)["isError"] is False

    first = session.take_frames(tool, {**arguments, **SUMMARY})
    second = session.take_frames(tool, {**arguments, "toolSummary": "Draw it again"})

    assert [type(frame) for frame in [*first, *second]] == [Viz, Viz]
    assert session.take_frames(tool, arguments) == []


@pytest.mark.usefixtures("deciding")
@pytest.mark.parametrize("engine_turn", ASKING_KINDS, indirect=True)
def test_every_engine_that_asks_reads_a_declined_call_it_reports_with_such_a_key(
    engine_turn: tuple[bridge_host.BridgeSession, StdioMcpClient],
) -> None:
    session, client = engine_turn
    tool, arguments = CONFIRMED["study save"]

    assert _declined(session, client, tool)["isError"] is True

    assert session.take_declined(tool, {**arguments, **SUMMARY}) is True
    assert session.take_declined(tool, arguments) is False


def _agy_update(update: dict[str, Any]) -> bytes:
    params = {"sessionId": AGY_SESSION, "update": update}
    return rpc_line({"jsonrpc": "2.0", "method": "session/update", "params": params})


def _agy_turn(chat: int, session: bridge_host.BridgeSession) -> acp_core.AcpStream:
    """agy's turn in ``chat`` on ``session``, opened as the real agy 1.5.30 answers."""
    request = TurnRequest(
        engine_kind=AGY.kind,
        conversation_id=chat,
        message="What is SBIN at?",
        system_prompt="S",
        user_message_id=7,
        bridge=session,
    )
    stream = acp_core.AcpStream(AGY, request)
    stream.opening()
    step = stream.on_line(rpc_line({"jsonrpc": "2.0", "id": 1, "result": AGY_INITIALIZED}))
    (new,) = [json.loads(raw) for raw in step.send]
    opened = {"sessionId": AGY_SESSION, "configOptions": [AGY_MODE]}
    stream.on_line(rpc_line({"jsonrpc": "2.0", "id": new["id"], "result": opened}))
    assert stream.on_line(_agy_update(AGY_AGENT_COMMANDS)).violation is None
    return stream


def _agy_reports(
    session: bridge_host.BridgeSession, call_id: str, tool: str, arguments: dict[str, Any]
) -> dict[str, Any]:
    """The real agy 1.5.30's report of a bridge call, as it starts."""
    named = f"mcp_{session.name}_{tool}"
    reported = {**arguments, **SUMMARY}
    return {
        "sessionUpdate": "tool_call",
        "toolCallId": call_id,
        "name": named,
        "args": reported,
        "status": "in_progress",
        "kind": "other",
        "title": f"Run {named}",
        "rawInput": reported,
    }


def _agy_ended(call_id: str, result: dict[str, Any]) -> dict[str, Any]:
    return {
        "sessionUpdate": "tool_call_update",
        "toolCallId": call_id,
        "status": "failed" if result["isError"] else "completed",
        "content": [{"type": "content", "content": dict(result["content"][0])}],
    }


@pytest.mark.parametrize("asked", ["quote of X", "chart of GOLDM 15m"])
def test_agys_own_report_of_a_call_carries_the_card_the_call_drew(chat: int, asked: str) -> None:
    card = SNAPSHOTS[asked]
    session = _engine_bridge(chat, AGY.kind)
    client = StdioMcpClient.from_entry(session.mcp_server)
    try:
        client.initialize()
        client.list_tools()
        stream = _agy_turn(chat, session)
        reported = _agy_reports(session, "call_1", card.tool, card.arguments)
        started = stream.on_line(_agy_update(reported))
        result = client.call_tool(card.tool, card.arguments)
        ended = stream.on_line(_agy_update(_agy_ended("call_1", result)))
    finally:
        client.close()
        session.close()

    assert started.violation is None and ended.violation is None
    frames = [*started.frames, *ended.frames]
    assert [type(frame) for frame in frames] == [ToolStart, ToolEnd, Viz], asked
    _start, end, drawn = frames
    assert (end.id, end.ok, end.name) == ("call_1", True, card.tool)
    assert drawn.kind == card.kind
    assert {name: drawn.spec[name] for name in card.holds} == card.holds


@pytest.mark.usefixtures("deciding")
def test_agys_own_report_of_a_declined_call_reads_as_declined(chat: int) -> None:
    tool, arguments = CONFIRMED["study save"]
    session = bridge_host.open_session(
        _context(chat, viz_sink.new_sink()),
        ask_trader=True,
        engine_defers=AGY.confinement.defers_mcp_tools,
        tool_prefix=tool_prefix_of(AGY),
        http=True,
    )
    session.attach("run-parity", AGY.kind)
    client = StdioMcpClient.from_entry(session.mcp_server)
    try:
        client.initialize()
        client.list_tools()
        stream = _agy_turn(chat, session)
        stream.on_line(_agy_update(_agy_reports(session, "call_2", tool, arguments)))
        result = _declined(session, client, tool)
        ended = stream.on_line(_agy_update(_agy_ended("call_2", result)))
    finally:
        client.close()
        session.close()

    assert ended.violation is None
    (end,) = [frame for frame in ended.frames if isinstance(frame, ToolEnd)]
    assert (end.id, end.ok, end.declined) == ("call_2", False, True)
