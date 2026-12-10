"""Every kind of model reaches OpenAlgo's flagship capabilities, and a call draws its card.

An API chat model reaches each tool listed or behind ``call_tool``; Claude Code
in its listing, most of it by name behind its own tool search; Codex in its
whole listing. The tools that fetch market data draw a stub card here, with
their real names and schemas: what is checked is that the path a call takes
carries the card back to the chat.
"""

from __future__ import annotations

import functools
import os
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from agent_engines_harness import scratch_agent_db

from services.agent import builder, prompts, tool_directory, viz_sink
from services.agent.engines import bridge_host, bridge_tools
from services.agent.frames import Ui, Viz
from services.agent.tools import ToolContext, agno_available

pytestmark = pytest.mark.skipif(not agno_available(), reason="the agno package is not installed")

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "fixtures", "engines"))
from mcp_stdio_client import StdioMcpClient  # noqa: E402

USER = "parity-trader"
MODEL_KINDS = ("api", "claude_code", "codex")
MARKUP = 'root = Card([title])\ntitle = TextContent("Funds", "large-heavy")'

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
    "routines": ("routine_manage", {"action": "list"}, None),
    "watches": (
        "watch_price",
        {"symbol": "NIFTY", "exchange": "NSE_INDEX", "when": "above 24450", "note": "say"},
        None,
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
    created, failure = agent_db.create_conversation(USER, title="t")
    assert created is not None, failure
    bridge_host.stop()
    yield int(created["id"])
    bridge_host.stop()
    cleanup()


def _context(chat: int, sink: list[Any] | None = None) -> ToolContext:
    extras = {} if sink is None else {viz_sink.SINK_KEY: sink}
    return ToolContext(
        api_key="k", conversation_id=chat, user_id=USER, web_search_enabled=False, extras=extras
    )


class ApiChat:
    """An API model's chat turn: the tools as sent, called as agno calls them."""

    def __init__(self, chat: int) -> None:
        self.sink: list[Any] = []
        sent = tool_directory.as_sent("chat", builder.run_toolkits(_context(chat, self.sink)))
        self.functions = {name: f for kit in sent for name, f in kit.functions.items()}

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


class EngineChat:
    """An engine's chat turn through the bridge; Claude Code defers by name, Codex does not."""

    def __init__(self, chat: int, kind: str) -> None:
        self.session = bridge_host.open_session(
            _context(chat, []), ask_trader=True, defer_tools=kind == "claude_code"
        )
        self.client = StdioMcpClient.from_entry(self.session.mcp_server)
        self.client.initialize()

    def reaches(self, tool: str) -> bool:
        return tool in {entry["name"] for entry in self.session.listing}

    def call(self, tool: str, arguments: dict[str, Any]) -> tuple[bool, list[Any]]:
        result = self.client.call_tool(tool, arguments)
        return not result["isError"], self.session.take_frames(tool, arguments)

    def close(self) -> None:
        self.client.close()
        self.session.close()


@pytest.fixture(params=MODEL_KINDS)
def model(request: pytest.FixtureRequest, chat: int) -> Iterator[Any]:
    if request.param == "api":
        yield ApiChat(chat)
        return
    engine = EngineChat(chat, request.param)
    yield engine
    engine.close()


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


def test_an_engine_reads_the_openui_guide_and_an_api_model_has_it_in_its_prompt(
    chat: int,
) -> None:
    for kind in ("claude_code", "codex"):
        engine = EngineChat(chat, kind)
        try:
            assert engine.reaches(prompts.UI_GUIDE_TOOL)
            result = engine.client.call_tool(prompts.UI_GUIDE_TOOL, {"topic": "openui"})
        finally:
            engine.close()
        assert result["content"][0]["text"] == prompts.UI_GUIDES["openui"]
    assert prompts.OPENUI_LANG_SECTION.body in prompts.build_system_prompt(surface="chat")
