"""The OpenAlgo bridge: the MCP child, the host, and the tools an engine is offered.

The child is driven over stdio exactly as an engine's CLI drives it, through
``test/fixtures/engines/mcp_stdio_client.py``; no vendor CLI is started. The
service layer is stubbed where a call has to answer; the toolkits, agno's
function preparation and the argument guard are the real ones.
"""

from __future__ import annotations

import ast
import dataclasses
import json
import logging
import os
import re
import socket
import struct
import sys
import threading
import time
from types import SimpleNamespace
from typing import Any

import pytest
from agent_connector_fakes import connector
from agent_engines_harness import PICTURE, drawing_toolkit, wait_until

from services.agent import prompts, web_sources
from services.agent.tools import TOOLKITS, ToolContext, agno_available, engine_keys

requires_agno = pytest.mark.skipif(not agno_available(), reason="the agno package is not installed")
pytestmark = requires_agno

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "fixtures", "engines"))
from mcp_stdio_client import StdioMcpClient  # noqa: E402

from services.agent.engines import bridge_child, bridge_host, bridge_tools  # noqa: E402
from services.agent.engines.approvals import RequestKind  # noqa: E402
from services.agent.engines.bridge_tools import ExtraTool, ToolOutcome  # noqa: E402
from services.agent.engines.claude import SPEC as CLAUDE_SPEC  # noqa: E402
from services.agent.frames import Media, ToolEnd, Viz  # noqa: E402
from services.agent.skills import registry as skill_registry  # noqa: E402

#: Every skill turned on, as a bot the trader turned them on for runs.
SKILLS_ON = frozenset(skill_registry.builtin_names())


def _bridge_threads():
    return sorted(t.name for t in threading.enumerate() if t.name.startswith("engine-bridge"))


@pytest.fixture
def switches(monkeypatch):
    """The database's trading and connector switches, set by the test, over one
    read of the connectors: the registry's cache can expire between two builds."""
    from services.agent import builder
    from services.agent.mcp import registry

    state = {"trading": False, "mcp": False}
    pinned = registry.connectors()
    monkeypatch.setattr(registry, "connectors", lambda: pinned)
    monkeypatch.setattr(builder.settings, "is_trading_enabled", lambda **_k: state["trading"])
    monkeypatch.setattr(builder.settings, "is_mcp_enabled", lambda **_k: state["mcp"])
    monkeypatch.setattr("services.agent.mcp.registry.servers_for_surface", lambda surface: ("nse",))
    return state


@pytest.fixture
def bridge(switches):
    bridge_host.stop()
    yield bridge_host
    bridge_host.stop()
    assert not bridge_host.running()
    assert _bridge_threads() == []


def _context(**overrides):
    values: dict[str, Any] = {"api_key": "k", "conversation_id": 7, "web_search_enabled": False}
    values.update(overrides)
    return ToolContext(**values)


def _client(session, **kwargs):
    client = StdioMcpClient.from_entry(session.mcp_server, **kwargs)
    return client


@pytest.fixture
def quotes(monkeypatch):
    """``quotes_service.get_quotes`` answering at once, or holding ``SLOW`` until released."""
    from services import quotes_service

    release = threading.Event()
    seen = []

    def get_quotes(symbol, exchange, api_key=None):
        seen.append((symbol, threading.current_thread().name))
        if symbol == "SLOW":
            assert release.wait(30)
        return True, {"status": "success", "data": {"ltp": 101.5}}, 200

    monkeypatch.setattr(quotes_service, "get_quotes", get_quotes)
    yield SimpleNamespace(release=release, seen=seen)
    release.set()


def test_the_child_imports_nothing_from_openalgo():
    tree = ast.parse(open(bridge_child.__file__, encoding="utf-8").read())
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add((node.module or "").split(".")[0])
    assert imported <= {
        "__future__",
        "json",
        "os",
        "socket",
        "struct",
        "sys",
        "threading",
        "typing",
    }


def test_the_child_answers_initialize_ping_and_the_tool_methods(bridge, quotes):
    with bridge.open_session(_context()) as session:
        client = _client(session)
        try:
            answer = client.initialize(version="2025-06-18")["result"]
            assert answer["protocolVersion"] == "2025-06-18"
            assert answer["capabilities"] == {"tools": {"listChanged": False}}
            assert answer["serverInfo"]["name"] == "openalgo"

            assert client.request("ping") == {"jsonrpc": "2.0", "id": 2, "result": {}}

            listed = client.list_tools()
            assert [tool["name"] for tool in listed] == list(session.tool_names)
            assert all(tool["inputSchema"]["type"] == "object" for tool in listed)

            result = client.call_tool("get_quote", {"symbol": "INFY", "exchange": "NSE"})
            assert result["isError"] is False
            assert "101.5" in result["content"][0]["text"]
        finally:
            assert client.close() == 0


def test_the_child_refuses_what_is_not_a_tool_request(bridge):
    with bridge.open_session(_context()) as session:
        client = _client(session)
        try:
            client.initialize()
            unknown = client.request("resources/list")
            assert unknown["error"]["code"] == -32601

            client.send_raw(b"{not json\n")
            assert client.read()["error"]["code"] == -32700

            client.send_raw(b"[1, 2]\n")
            assert client.read() == {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32600, "message": "Invalid request"},
            }

            bad = client.request("tools/call", {"name": 5})
            assert bad["error"]["code"] == -32602

            client.send_raw(b'{"jsonrpc":"2.0","method":"notifications/cancelled"}\n')
            assert client.request("ping")["result"] == {}
        finally:
            client.close()


def test_an_oversized_line_is_refused_and_the_child_keeps_serving(bridge):
    with bridge.open_session(_context()) as session:
        client = _client(session)
        try:
            client.initialize()
            huge = json.dumps(
                {"jsonrpc": "2.0", "id": 99, "method": "ping", "params": {"x": "a" * (1 << 20)}}
            )
            client.send_raw(huge.encode() + b"\n")
            refused = client.read()
            assert refused["id"] is None and refused["error"]["code"] == -32600
            assert client.request("ping")["result"] == {}
        finally:
            client.close()


def test_the_child_exits_when_stdin_closes(bridge):
    with bridge.open_session(_context()) as session:
        client = _client(session)
        client.initialize()
        started = time.monotonic()
        assert client.close() == 0
        assert time.monotonic() - started < 10


def test_the_child_needs_only_its_two_names_and_on_windows_systemroot(bridge):
    """Winsock will not start in a Windows process without SYSTEMROOT; the
    engine environment keeps it, and nothing else is read."""
    base = {k: v for k, v in os.environ.items() if k.upper() == "SYSTEMROOT"}
    with bridge.open_session(_context()) as session:
        client = _client(session, base_env=base)
        try:
            assert client.initialize()["result"]["serverInfo"]["name"] == "openalgo"
            assert client.list_tools()
        finally:
            assert client.close() == 0


def test_a_child_with_a_wrong_token_is_refused_and_exits(bridge):
    with bridge.open_session(_context()) as session:
        entry = session.mcp_server
        entry["env"][bridge.TOKEN_ENV] = "0" * 64
        client = StdioMcpClient.from_entry(entry)
        assert client.proc.wait(20) == 2
        assert client.close() == 2
        assert session.mcp_server["env"][bridge.TOKEN_ENV] not in client.stderr.decode()
        assert session._connections == set()


def _raw_hello(port, token):
    sock = socket.create_connection(("127.0.0.1", port), timeout=10)
    body = json.dumps({"type": "hello", "token": token}).encode()
    sock.sendall(struct.pack(">I", len(body)) + body)
    try:
        return sock.recv(4096)
    finally:
        sock.close()


def test_a_connection_that_does_not_prove_the_token_is_closed_without_a_welcome(bridge):
    with bridge.open_session(_context()) as session:
        assert _raw_hello(session.port, "f" * 64) == b""
        assert _raw_hello(session.port, "not hex") == b""
        welcome = _raw_hello(session.port, session.mcp_server["env"][bridge.TOKEN_ENV])
        assert b'"welcome"' in welcome


def test_a_call_after_the_turn_closed_is_refused(bridge, quotes):
    session = bridge.open_session(_context())
    client = _client(session)
    try:
        client.initialize()
        token = session.mcp_server["env"][bridge.TOKEN_ENV]
        session.close()
        result = client.call_tool("get_quote", {"symbol": "INFY", "exchange": "NSE"})
        assert result["isError"] is True
        assert result["content"][0]["text"] == bridge_child.CALL_GONE
        assert client.request("tools/list")["error"]["code"] == -32603
        assert quotes.seen == []
        assert _raw_hello(session.port, token) == b""
    finally:
        client.close()


class _HeldLink:
    """A host link that takes requests and answers only when told to."""

    def __init__(self) -> None:
        self.sent: list[dict] = []

    def send(self, message: dict) -> None:
        self.sent.append(message)


class _Lines:
    def __init__(self) -> None:
        self.lines: list[dict] = []
        self._lock = threading.Lock()

    def write(self, data: bytes) -> None:
        with self._lock:
            self.lines.extend(json.loads(line) for line in data.splitlines() if line)

    def flush(self) -> None:
        pass

    def of(self, method: str) -> list[dict]:
        with self._lock:
            return [line for line in self.lines if line.get("method") == method]


def _line(message: dict) -> bytes:
    return json.dumps({"jsonrpc": "2.0", **message}).encode()


def test_a_waiting_call_that_asked_for_progress_gets_it_until_its_answer(monkeypatch):
    monkeypatch.setattr(bridge_child, "PROGRESS_EVERY_S", 0.05)
    link, out = _HeldLink(), _Lines()
    server = bridge_child.Server(link, out)  # type: ignore[arg-type]
    beats = threading.Thread(target=server.report_progress, daemon=True)
    beats.start()

    def beats_for(token: int) -> list[int]:
        return [
            line["params"]["progress"]
            for line in out.of("notifications/progress")
            if line["params"]["progressToken"] == token
        ]

    try:
        for request_id, name, token in ((1, "place_order", 7), (3, "modify_order", 9)):
            call = {"name": name, "arguments": {}, "_meta": {"progressToken": token}}
            server.handle_line(_line({"id": request_id, "method": "tools/call", "params": call}))
        plain = {"name": "get_quote", "arguments": {}}
        server.handle_line(_line({"id": 2, "method": "tools/call", "params": plain}))
        assert wait_until(lambda: len(beats_for(7)) >= 3, 10)

        first = link.sent[0]
        server._answer({"type": "result", "id": first["id"], "result": {"content": []}})
        settled = len(beats_for(7))
        after = len(beats_for(9))
        assert wait_until(lambda: len(beats_for(9)) >= after + 3, 10)

        assert len(beats_for(7)) == settled
        assert {line["params"]["progressToken"] for line in out.of("notifications/progress")} == {
            7,
            9,
        }
        counts = beats_for(7)
        assert counts == sorted(set(counts)) and counts[0] == 1
        answered = [index for index, line in enumerate(out.lines) if line.get("id") == 1]
        assert answered and all(
            index < answered[0]
            for index, line in enumerate(out.lines)
            if line.get("method") == "notifications/progress"
            and line["params"]["progressToken"] == 7
        )
    finally:
        server.stop()
        beats.join(5)
    assert not beats.is_alive()


def test_each_call_tells_the_host_whether_it_asked_for_progress():
    link = _HeldLink()
    server = bridge_child.Server(link, _Lines())  # type: ignore[arg-type]
    asked = {"name": "place_order", "arguments": {}, "_meta": {"progressToken": "t"}}
    server.handle_line(_line({"id": 1, "method": "tools/call", "params": asked}))
    server.handle_line(
        _line({"id": 2, "method": "tools/call", "params": {"name": "get_quote", "arguments": {}}})
    )

    assert [(sent["name"], sent["progress"]) for sent in link.sent] == [
        ("place_order", True),
        ("get_quote", False),
    ]


def test_a_call_the_engine_cancels_is_withdrawn_from_the_host_and_never_answered():
    link, out = _HeldLink(), _Lines()
    server = bridge_child.Server(link, out)  # type: ignore[arg-type]
    call = {"name": "place_order", "arguments": {}, "_meta": {"progressToken": 7}}
    server.handle_line(_line({"id": "a1", "method": "tools/call", "params": call}))
    server.handle_line(_line({"id": "a2", "method": "tools/list"}))

    for request_id in ("a1", "a2", "other", None, "a1"):
        server.handle_line(
            _line({"method": "notifications/cancelled", "params": {"requestId": request_id}})
        )

    forwarded, _listed, cancel = link.sent
    assert cancel == {"type": "cancel", "id": forwarded["id"]}
    server._answer({"type": "result", "id": forwarded["id"], "result": {"content": []}})
    assert out.lines == []


@pytest.mark.parametrize("token", [True, None, 1.5, {"a": 1}])
def test_a_progress_token_that_is_not_a_string_or_whole_number_asks_for_none(token):
    assert bridge_child._progress_token({"_meta": {"progressToken": token}}) is None


def test_the_turns_page_record_is_noted_into_even_while_it_is_empty(bridge):
    pages = web_sources.WebPageLog()
    with bridge.open_session(_context(extras={web_sources.KEY: pages})) as session:
        session.note_web(["https://www.nseindia.com/resources/exchange-communication-circulars"])
    assert pages.has("https://www.nseindia.com/resources/exchange-communication-circulars")


def _agno_functions(context):
    """agno's own parse_tools of the toolkits a run builds for ``context``, before the
    chat surface moves some behind the tool directory."""
    from agno.agent import Agent
    from agno.agent._tools import parse_tools
    from agno.models.litellm import LiteLLM

    from services.agent import builder, tool_guard

    toolkits = builder.run_toolkits(context)
    agent = Agent(
        model=LiteLLM(id="openai/gpt-4o-mini", api_key="x"),
        tool_hooks=[tool_guard.argument_guard],
    )
    model = agent.model
    assert model is not None
    functions = parse_tools(agent, toolkits, model=model)
    return {fn.name: fn.to_dict() for fn in functions if not isinstance(fn, dict)}


def test_the_listed_schemas_are_agnos_own_for_the_same_context(bridge, switches):
    switches["mcp"] = True
    context = _context(web_search_enabled=True)
    agno = _agno_functions(context)
    with bridge.open_session(context) as session:
        listed = {tool["name"]: tool for tool in session.listing}
        assert set(listed) - set(agno) == set()
        assert prompts.UI_GUIDE_TOOL in listed and prompts.UI_GUIDE_TOOL in agno
        for name, mine in agno.items():
            # An API run's guide covers drawing only: its live section stays in the prompt.
            if name in listed and name != prompts.UI_GUIDE_TOOL:
                assert listed[name]["description"] == mine["description"], name
                assert listed[name]["inputSchema"] == mine["parameters"], name
    assert "list_mcp_tools" in session.tool_names and "web_search" in session.tool_names


def test_a_deferring_session_sends_the_core_tools_whole_and_the_rest_by_name(bridge, switches):
    from services.agent.engines.bridge_tools import ALWAYS_LOAD_META, ALWAYS_LOADED

    switches["mcp"] = True
    context = _context(web_search_enabled=True)
    extra = _counting_tool([])
    with bridge.open_session(context, extra_tools=[extra], defer_tools=True) as session:
        marks = {tool["name"]: tool.get("_meta") for tool in session.listing}
    whole = {name for name, mark in marks.items() if mark is None}
    deferred = {name for name, mark in marks.items() if mark == {ALWAYS_LOAD_META: False}}
    assert whole | deferred == set(marks)
    assert whole == (ALWAYS_LOADED & set(marks)) | {extra.name, prompts.UI_GUIDE_TOOL}
    assert {"get_quote", "get_history", "read_sdk_guide"} <= whole
    assert {"get_depth", "web_search"} <= deferred
    with bridge.open_session(context) as session:
        assert not any("_meta" in tool for tool in session.listing)


def test_every_memory_tool_is_sent_whole_so_a_save_needs_no_lookup():
    from services.agent.engines.bridge_tools import ALWAYS_LOADED
    from services.agent.tools.memory import MemoryToolkit

    toolkit = MemoryToolkit(_context())

    assert set(toolkit.functions) <= ALWAYS_LOADED


def test_the_tools_an_options_question_calls_first_are_sent_whole(bridge, switches):
    switches["mcp"] = True
    opening = {
        "get_option_chain",
        "get_option_greeks",
        "plot_open_interest",
        "plot_combined_premium",
        "plot_payoff",
        "plot_price_chart",
        "get_skill_instructions",
        "get_skill_reference",
    }
    looked_up = {"get_expiry_dates", "get_option_symbol", "get_depth", "stream_quotes"}
    with bridge.open_session(_context(skills=SKILLS_ON), defer_tools=True) as session:
        whole = {tool["name"] for tool in session.listing if "_meta" not in tool}
        named = {tool["name"] for tool in session.listing if "_meta" in tool}

    assert opening <= whole
    assert looked_up <= named


@pytest.mark.parametrize("surface", ["chat", "chart"])
def test_with_no_skill_on_the_skill_card_is_sent_whole_and_no_skill_tool_at_all(
    bridge, switches, surface
):
    switches["mcp"] = True
    every_skill_off = tuple((name, name) for name in sorted(SKILLS_ON))
    context = _context(surface=surface, skills_off=every_skill_off)
    with bridge.open_session(context, defer_tools=True) as session:
        whole = {tool["name"] for tool in session.listing if "_meta" not in tool}
        listed = {tool["name"] for tool in session.listing}

    assert "show_skill_setting" in whole
    assert not {"get_skill_instructions", "get_skill_reference"} & listed


def test_beside_the_chart_the_chart_tools_are_sent_whole_and_the_option_tools_by_name(
    bridge, switches
):
    switches["mcp"] = True
    with bridge.open_session(_context(surface="chart"), defer_tools=True) as session:
        whole = {tool["name"] for tool in session.listing if "_meta" not in tool}
        named = {tool["name"] for tool in session.listing if "_meta" in tool}

    assert {"read_chart", "analyse_chart", "find_patterns", "draw_levels", "draw_zone"} <= whole
    assert {"get_quote", "get_history", "show_setting"} <= whole
    assert {"get_option_chain", "plot_payoff", "draw_trendline", "clear_drawings"} <= named


@pytest.mark.parametrize("surface", ["chat", "chart"])
def test_every_tool_that_draws_figures_is_sent_whole_on_both_surfaces(bridge, switches, surface):
    """A view tool sent by name is never opened, so the model never reads which figures it
    draws: the chat 106 refusal of a web shareholding chart on Claude Code."""
    switches["mcp"] = True
    with bridge.open_session(_context(surface=surface), defer_tools=True) as session:
        marks = {tool["name"]: tool.get("_meta") for tool in session.listing}

    for name in ("show_data", "render_ui", prompts.UI_GUIDE_TOOL):
        assert name in marks, name
        assert marks[name] is None, f"{name} is sent by name on {surface}"


def test_no_order_tool_is_listed_even_when_the_session_asked_for_trading(bridge, switches):
    from services.agent.tools.orders import MUTATING_TOOLS

    switches["trading"] = True
    context = _context(trading_enabled=True)
    assert "place_order" in _agno_functions(context)
    with bridge.open_session(context) as session:
        assert not set(session.tool_names) & set(MUTATING_TOOLS)
        assert all(
            "order" not in name or name.startswith("get_") or name == "watch_order"
            for name in session.tool_names
        )


def test_the_connectors_are_listed_without_the_action_that_asks_the_trader(
    bridge, switches, monkeypatch
):
    acme = connector("acme", asks_approval=True)
    monkeypatch.setattr(
        "services.agent.tools.mcp.connectors_for_surface", lambda s, _allowed=None: (acme,)
    )
    switches["mcp"] = True
    with bridge.open_session(_context()) as session:
        assert {"list_mcp_tools", "call_mcp_tool"} <= set(session.tool_names)
        assert "request_mcp_action" not in session.tool_names
    switches["mcp"] = False
    with bridge.open_session(_context()) as session:
        assert "list_mcp_tools" not in session.tool_names


def _write_connector(monkeypatch, switches) -> None:
    acme = connector("acme", asks_approval=True)
    for where in ("services.agent.tools.mcp", "services.agent.mcp.prompt"):
        monkeypatch.setattr(f"{where}.connectors_for_surface", lambda s, _allowed=None: (acme,))
    switches["mcp"] = True


def test_an_engine_that_cannot_wait_is_not_taught_the_action_it_is_not_offered(
    bridge, switches, monkeypatch
):
    from services.agent.engines import chat as engine_chat

    _write_connector(monkeypatch, switches)
    switches["trading"] = True
    spec = dataclasses.replace(CLAUDE_SPEC, mcp_call_timeout=240.0)

    tools = engine_chat.open_tools(_context(trading_enabled=True), spec)
    try:
        assert "request_mcp_action" not in tools.bridge.tool_names
        assert "place_order" not in tools.bridge.tool_names
        assert tools.order_tools is False
        text = " ".join(section.body for section in tools.sections)
        assert "list_mcp_tools" in text
        assert "request_mcp_action" not in text
        assert "cannot be asked for in this conversation" in text
    finally:
        tools.bridge.close()


def test_an_engine_that_waits_is_offered_the_gated_tools_and_taught_them(
    bridge, switches, monkeypatch
):
    from services.agent.engines import chat as engine_chat
    from services.agent.tools.orders import MUTATING_TOOLS

    _write_connector(monkeypatch, switches)
    switches["trading"] = True

    tools = engine_chat.open_tools(_context(trading_enabled=True), CLAUDE_SPEC)
    try:
        names = set(tools.bridge.tool_names)
        assert set(MUTATING_TOOLS) <= names and "request_mcp_action" in names
        assert {tools.bridge.gate(name) for name in MUTATING_TOOLS} == {RequestKind.ORDER}
        assert tools.bridge.gate("request_mcp_action") is RequestKind.CONNECTOR
        assert tools.bridge.gate("get_quote") is None
        assert tools.order_tools is True
        assert "request_mcp_action" in " ".join(section.body for section in tools.sections)
    finally:
        tools.bridge.close()


def test_an_engine_turn_is_taught_the_skills_it_can_read_and_a_bot_without_them_is_not(
    bridge, switches
):
    from services.agent.engines import chat as engine_chat

    tools = engine_chat.open_tools(_context(skills=SKILLS_ON), CLAUDE_SPEC)
    try:
        assert "get_skill_instructions" in tools.bridge.tool_names
        assert "skills" in {section.key for section in tools.sections}
    finally:
        tools.bridge.close()
    without = engine_chat.open_tools(_context(), CLAUDE_SPEC)
    try:
        assert "get_skill_instructions" not in without.bridge.tool_names
        prompt = engine_chat.system_prompt(tools=without)
        assert "get_skill_instructions" not in prompt
    finally:
        without.bridge.close()


def test_an_engine_turn_the_trader_did_not_start_is_offered_no_save_and_told_so(bridge, switches):
    from services.agent.engines import chat as engine_chat
    from services.agent.tools import flow_gen, openscript_gen, strategy_gen

    saves = {strategy_gen.SAVE_TOOL, openscript_gen.SAVE_TOOL, flow_gen.SAVE_TOOL}
    listings = {"list_python_strategies", "list_openscripts", "validate_flow"}
    nothing_saved = "Nothing can be saved on this turn"

    def skills_of(tools):
        return next(section.body for section in tools.sections if section.key == "skills")

    asked = engine_chat.open_tools(_context(skills=SKILLS_ON), CLAUDE_SPEC)
    try:
        assert saves | listings <= set(asked.bridge.tool_names)
        assert nothing_saved not in skills_of(asked)
    finally:
        asked.bridge.close()
    for origin in ("routine", "watch", "check_back"):
        woken = engine_chat.open_tools(_context(turn_origin=origin, skills=SKILLS_ON), CLAUDE_SPEC)
        try:
            assert not saves & set(woken.bridge.tool_names)
            assert listings <= set(woken.bridge.tool_names)
            assert nothing_saved in skills_of(woken)
        finally:
            woken.bridge.close()


def test_with_trading_off_an_engine_that_waits_gets_no_order_tool(bridge, switches):
    from services.agent.engines import chat as engine_chat
    from services.agent.tools.orders import MUTATING_TOOLS

    switches["trading"] = False
    tools = engine_chat.open_tools(_context(trading_enabled=True), CLAUDE_SPEC)
    try:
        assert not set(MUTATING_TOOLS) & set(tools.bridge.tool_names)
        assert tools.order_tools is False
    finally:
        tools.bridge.close()


def test_only_the_engine_toolkits_are_offered(bridge, switches):
    from services.agent import builder

    switches["trading"] = True
    context = _context(trading_enabled=True, web_search_enabled=True, skills=SKILLS_ON)
    key_of = {spec.resolve(): spec.key for spec in TOOLKITS}
    built = builder.run_toolkits(context)
    by_key = {key_of[type(kit)]: set(kit.get_functions()) for kit in built if type(kit) in key_of}
    assert [set(kit.get_functions()) for kit in built if type(kit) not in key_of] == [
        {prompts.UI_GUIDE_TOOL}
    ]
    allowed = set().union(*(names for key, names in by_key.items() if key in engine_keys()))
    others = set().union(*(names for key, names in by_key.items() if key not in engine_keys()))
    gated = set(bridge_tools.gated_kinds())
    guide = {prompts.UI_GUIDE_TOOL}
    saves = {"save_python_strategy", "save_openscript", "save_flow"}
    assert {"render_ui", "routine_code", "place_order", "get_skill_instructions"} | saves <= allowed
    assert "ask_trader" in allowed
    with bridge.open_session(context) as session:
        assert set(session.tool_names) == (allowed - gated) | guide
        assert not set(session.tool_names) & others
    with bridge.open_session(context, ask_trader=True) as session:
        assert set(session.tool_names) == allowed | guide
        assert {name for name in session.tool_names if session.gate(name)} == gated & allowed


#: The tools of the toolkits engines gained, by toolkit key.
DRAWING_AND_FOLLOW_UP = {
    "option_viz": {"plot_combined_premium", "plot_payoff"},
    "live": {"stream_quotes", "stream_combo"},
    "openui": {"render_ui"},
    "watch": {"watch_price", "watch_order"},
    "check_back": {"check_back"},
    "routines": {"routine_manage", "routine_code", "routine_resume", "routine_delete"},
}
ASKING_ROUTINE_TOOLS = {"routine_code", "routine_resume", "routine_delete"}


@pytest.mark.parametrize(
    ("surface", "keys"),
    [
        ("chat", set(DRAWING_AND_FOLLOW_UP)),
        ("voice", {"option_viz", "live", "openui"}),
        ("chart", set(DRAWING_AND_FOLLOW_UP)),
    ],
)
def test_engines_get_the_drawing_live_and_follow_up_toolkits_on_their_declared_surfaces(
    switches, surface, keys
):
    from services.agent import builder

    built = {
        kit.name: set(kit.get_functions())
        for kit in builder.run_toolkits(_context(surface=surface), engine=True, orders=True)
    }

    assert set(DRAWING_AND_FOLLOW_UP) <= engine_keys()
    assert {key for key in DRAWING_AND_FOLLOW_UP if key in built} == keys
    for key in keys:
        assert built[key] == DRAWING_AND_FOLLOW_UP[key], key


def test_an_engine_that_waits_gets_the_routine_tools_that_ask_the_trader(bridge, switches):
    with bridge.open_session(_context()) as session:
        assert "routine_manage" in session.tool_names
        assert not ASKING_ROUTINE_TOOLS & set(session.tool_names)
    with bridge.open_session(_context(), ask_trader=True) as session:
        for name in ASKING_ROUTINE_TOOLS:
            assert session.gate(name) is RequestKind.CONFIRMATION, name
        assert session.gate("routine_manage") is None
        assert session.gate(prompts.UI_GUIDE_TOOL) is None


@pytest.mark.parametrize("surface", ["chat", "chart"])
def test_once_the_trader_is_asked_every_other_call_of_the_turn_is_refused(
    bridge, switches, quotes, monkeypatch, surface
):
    ask = next(spec for spec in TOOLKITS if spec.key == "ask")
    monkeypatch.setattr(ask, "surfaces", ask.surfaces | {surface})
    switches["trading"] = True
    questions = {"questions": [{"question": "Which expiry?", "options": [{"label": "Weekly"}]}]}
    order = {
        "symbol": "SBIN",
        "exchange": "NSE",
        "action": "BUY",
        "quantity": 1,
        "product": "MIS",
        "price_type": "MARKET",
    }
    context = _context(trading_enabled=True, surface=surface)
    with bridge.open_session(context, ask_trader=True) as session:
        session.attach("engine-run", "claude_code")
        client = _client(session)
        try:
            client.initialize()
            asked = client.call_tool("ask_trader", questions)
            read = client.call_tool("get_quote", {"symbol": "INFY", "exchange": "NSE"})
            placed = client.call_tool("place_order", order)
        finally:
            client.close()
        assert asked["isError"] is False
        assert [frame.FRAME_TYPE for frame in session.take_frames("ask_trader", questions)] == [
            "question"
        ]
        for name, result in (("get_quote", read), ("place_order", placed)):
            assert result["isError"] is True
            assert result["content"][0]["text"] == bridge_host.ASKED_TEXT.format(name=name)
        assert quotes.seen == []
        assert session.take_live_frames() == []


@pytest.mark.parametrize("origin", ["routine", "check_back", "watch"])
def test_a_turn_no_one_started_in_the_chat_is_not_offered_the_routine_tools_that_ask(
    bridge, switches, origin
):
    with bridge.open_session(_context(turn_origin=origin), ask_trader=True) as session:
        assert "routine_manage" in session.tool_names
        assert not ASKING_ROUTINE_TOOLS & set(session.tool_names)


def test_the_guide_tool_answers_the_openui_reference_and_the_live_guidance(bridge):
    with bridge.open_session(_context()) as session:
        (guide,) = [tool for tool in session.listing if tool["name"] == prompts.UI_GUIDE_TOOL]
        client = _client(session)
        try:
            client.initialize()
            openui = client.call_tool(prompts.UI_GUIDE_TOOL, {"topic": "openui"})
            dashboard = client.call_tool(prompts.UI_GUIDE_TOOL, {"topic": "dashboard"})
            live = client.call_tool(prompts.UI_GUIDE_TOOL, {"topic": "live"})
            unknown = client.call_tool(prompts.UI_GUIDE_TOOL, {"topic": "sdk"})
        finally:
            client.close()

    assert guide["inputSchema"]["properties"]["topic"]["enum"] == ["openui", "dashboard", "live"]
    assert "render_ui" in guide["description"] and "stream_quotes" in guide["description"]
    assert openui["isError"] is False
    assert openui["content"][0]["text"] == prompts.UI_GUIDES["openui"]
    assert prompts.OPENUI_LANG_SECTION.body in prompts.UI_GUIDES["openui"]
    assert "root = " in prompts.UI_GUIDES["openui"]
    assert dashboard["isError"] is False
    assert dashboard["content"][0]["text"] == prompts.UI_GUIDES["dashboard"]
    assert "root = Dashboard(" in prompts.UI_GUIDES["dashboard"]
    assert live["isError"] is False
    assert live["content"][0]["text"] == prompts.UI_GUIDES["live"]
    assert prompts.LIVE_SECTION.body.strip() in prompts.UI_GUIDES["live"]
    assert unknown["isError"] is True
    assert "openui, dashboard, live" in unknown["content"][0]["text"]


def test_the_guide_names_the_drawing_tools_as_an_engine_that_prefixes_them_calls_them(bridge):
    """Claude Code read a bare render_ui in the guide, called it bare and was refused."""
    with bridge.open_session(_context(), tool_prefix="mcp__{server}__") as session:
        prefix = f"mcp__{session.name}__"
        client = _client(session)
        try:
            client.initialize()
            openui = client.call_tool(prompts.UI_GUIDE_TOOL, {"topic": "openui"})
        finally:
            client.close()

    text = openui["content"][0]["text"]
    assert f"{prefix}render_ui" in text
    assert re.findall(r"(?<!\w)(?:render_ui|show_data|read_ui_guide)(?!\w)", text) == []
    assert "root = " in text


def test_a_bot_without_the_live_toolkit_is_offered_only_the_view_guides(bridge):
    bot_toolkits = frozenset({"market", "openui"})
    with bridge.open_session(_context(toolkits=bot_toolkits)) as session:
        (guide,) = [tool for tool in session.listing if tool["name"] == prompts.UI_GUIDE_TOOL]
        assert guide["inputSchema"]["properties"]["topic"]["enum"] == ["openui", "dashboard"]
        assert "stream_quotes" not in guide["description"]
    with bridge.open_session(_context(toolkits=frozenset({"market"}))) as session:
        assert prompts.UI_GUIDE_TOOL not in session.tool_names


@pytest.fixture
def chat_store(monkeypatch, tmp_path):
    """The agent tables in a scratch file, and a chat of the trader's in it."""
    from agent_engines_harness import scratch_agent_db

    from database import agent_db

    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    created, failure = agent_db.create_conversation("bridge-trader", title="t")
    assert created is not None, failure
    yield int(created["id"])
    cleanup()


def test_a_watch_an_engine_sets_wrong_reads_as_the_correction(bridge, quotes, chat_store):
    context = _context(conversation_id=chat_store, user_id="bridge-trader")
    with bridge.open_session(context) as session:
        client = _client(session)
        try:
            client.initialize()
            result = client.call_tool(
                "watch_price", {"symbol": "NIFTY", "when": "above 24450", "note": "tell me"}
            )
        finally:
            client.close()

    text = result["content"][0]["text"]
    assert result["isError"] is True
    assert text.startswith("The 'exchange' argument is invalid: it is empty")
    assert "NSE_INDEX" in text and "failed inside OpenAlgo" not in text


def test_a_check_back_an_engine_sets_can_be_cancelled_from_the_engine(bridge, chat_store):
    from database import agent_db

    context = _context(conversation_id=chat_store, user_id="bridge-trader")
    with bridge.open_session(context) as session:
        client = _client(session)
        try:
            client.initialize()
            set_one = client.call_tool("check_back", {"note": "the NIFTY level", "in_minutes": 30})
            (row,) = agent_db.check_backs_of(chat_store, "bridge-trader") or []
            cancelled = client.call_tool("check_back", {"cancel": row["id"]})
        finally:
            client.close()

    assert set_one["isError"] is False
    assert f"Check-back #{row['id']} is set for" in set_one["content"][0]["text"]
    assert cancelled["isError"] is False
    assert f"Check-back #{row['id']} is cancelled." in cancelled["content"][0]["text"]
    assert agent_db.check_backs_of(chat_store, "bridge-trader") == []


def test_the_bridge_name_is_stable_reserved_and_the_mount_carries_only_port_and_token(bridge):
    with bridge.open_session(_context(conversation_id=42)) as first:
        name = first.name
        entry = first.mcp_server
    with bridge.open_session(_context(conversation_id=42)) as second:
        assert second.name == name
        assert second.mcp_server["env"][bridge.TOKEN_ENV] != entry["env"][bridge.TOKEN_ENV]
    assert name.startswith("oa_") and len(name) == 11 and name != "openalgo"
    assert bridge.bridge_name(43) != name
    assert entry["command"] == sys.executable
    assert entry["args"] == ["-I", str(bridge.CHILD_PATH)]
    assert set(entry["env"]) == {bridge.ADDR_ENV, bridge.TOKEN_ENV}
    assert entry["env"][bridge.ADDR_ENV].startswith("127.0.0.1:")
    assert len(bytes.fromhex(entry["env"][bridge.TOKEN_ENV])) == 32


def test_allowed_tools_and_bare_names(bridge):
    with bridge.open_session(_context()) as session:
        prefix = f"mcp__{session.name}__"
        assert session.allowed_tools == tuple(prefix + tool for tool in session.tool_names)
        assert session.bare_name(prefix + "get_quote") == "get_quote"
        assert session.bare_name(prefix + "Bash") is None
        assert session.bare_name("mcp__oa_00000000__get_quote") is None
        assert session.bare_name("get_quote") is None


def test_a_session_needs_a_name(bridge):
    with pytest.raises(ValueError):
        bridge.open_session(_context(conversation_id=None))
    with bridge.open_session(_context(conversation_id=None), name_key="test:1") as session:
        assert session.name == bridge.bridge_name("test:1")


def _counting_tool(calls):
    def run(arguments):
        calls.append(arguments)
        return ToolOutcome("counted")

    return ExtraTool(
        name="count",
        description="Count one call.",
        input_schema={"type": "object", "properties": {}},
        run=run,
    )


def test_the_26th_call_in_a_turn_is_refused(bridge):
    calls: list[dict[str, Any]] = []
    with bridge.open_session(_context(), extra_tools=[_counting_tool(calls)]) as session:
        client = _client(session)
        try:
            client.initialize()
            answers = [client.call_tool("count") for _ in range(26)]
        finally:
            client.close()
        assert [a["isError"] for a in answers] == [False] * 25 + [True]
        assert "all 25 of its tool calls" in answers[-1]["content"][0]["text"]
        assert len(calls) == 25
        assert session.calls_made == 25


def test_a_parallel_read_completes_while_another_call_is_still_running(bridge, quotes):
    with bridge.open_session(_context()) as session:
        client = _client(session)
        try:
            client.initialize()
            slow = client.send_request(
                "tools/call",
                {"name": "get_quote", "arguments": {"symbol": "SLOW", "exchange": "NSE"}},
            )
            assert wait_until(lambda: quotes.seen, timeout=30)
            fast = client.send_request(
                "tools/call",
                {"name": "get_quote", "arguments": {"symbol": "FAST", "exchange": "NSE"}},
            )
            first = client.read(30)
            assert first["id"] == fast and first["result"]["isError"] is False
            assert [symbol for symbol, _ in quotes.seen] == ["SLOW", "FAST"]
            quotes.release.set()
            assert client.wait_for(slow)["result"]["isError"] is False
        finally:
            client.close()
        workers = {thread for _, thread in quotes.seen}
        assert len(workers) == 2 and all(name.startswith("engine-bridge-call-") for name in workers)


def test_a_refused_argument_set_comes_back_as_an_error_with_the_correction(bridge, quotes):
    with bridge.open_session(_context()) as session:
        client = _client(session)
        try:
            client.initialize()
            result = client.call_tool("get_quote", {})
        finally:
            client.close()
    assert result["isError"] is True
    text = result["content"][0]["text"]
    assert text.startswith("The call to get_quote was not run because its arguments did not arrive")
    assert "Missing: symbol, exchange." in text
    assert quotes.seen == []


def test_a_tool_that_fails_inside_openalgo_answers_an_error_not_a_traceback(bridge, monkeypatch):
    def broken(symbol, exchange):
        raise KeyError("secret detail")

    monkeypatch.setattr("services.agent.tools.market.checked_pair", broken)
    with bridge.open_session(_context()) as session:
        client = _client(session)
        try:
            client.initialize()
            result = client.call_tool("get_quote", {"symbol": "INFY", "exchange": "NSE"})
        finally:
            client.close()
    assert result["isError"] is True
    assert (
        result["content"][0]["text"]
        == "get_quote failed inside OpenAlgo. Answer without it, or try it once more."
    )


def _stub_viz_toolkit():
    from services.agent.tools.base import OpenAlgoToolkit
    from services.agent.viz_sink import emit, sink_of

    class StubViz(OpenAlgoToolkit):
        def __init__(self, context):
            self._sink = sink_of(context)
            super().__init__(context, name="viz", tools=[self.plot_stub, self.plot_broken])

        def plot_stub(self, symbol: str) -> str:
            """Draw a stub chart.

            Args:
                symbol: The symbol.
            """
            emit(self._sink, tool="plot_stub", kind="candles", spec={"s": symbol}, title=symbol)
            return "Drew it."

        def plot_broken(self, symbol: str) -> str:
            """Draw, then fail.

            Args:
                symbol: The symbol.
            """
            emit(self._sink, tool="plot_broken", kind="candles", spec={"s": symbol})
            self.invalid_argument("symbol", "no such symbol")

    return StubViz


def test_a_viz_call_reaches_the_runs_sink_and_a_failed_one_draws_nothing(bridge, monkeypatch):
    spec = next(spec for spec in TOOLKITS if spec.key == "viz")
    monkeypatch.setattr(spec, "cls", _stub_viz_toolkit())
    sink: list[Any] = []
    context = _context(extras={"viz_sink": sink})
    with bridge.open_session(context) as session:
        client = _client(session)
        try:
            client.initialize()
            assert client.call_tool("plot_stub", {"symbol": "NIFTY"})["isError"] is False
            frames = session.take_frames("plot_stub", {"symbol": "NIFTY"})
            assert len(frames) == 1 and isinstance(frames[0], Viz)
            assert frames[0].spec == {"s": "NIFTY"} and frames[0].title == "NIFTY"
            assert session.take_frames("plot_stub", {"symbol": "NIFTY"}) == []

            assert client.call_tool("plot_broken", {"symbol": "X"})["isError"] is True
            assert session.take_frames("plot_broken", {"symbol": "X"}) == []
        finally:
            client.close()
    assert sink == []


def test_two_calls_of_one_tool_are_told_apart_by_their_arguments(bridge, monkeypatch):
    spec = next(spec for spec in TOOLKITS if spec.key == "viz")
    monkeypatch.setattr(spec, "cls", drawing_toolkit())
    with bridge.open_session(_context()) as session:
        client = _client(session)
        try:
            client.initialize()
            for symbol in ("NIFTY", "INFY"):
                assert client.call_tool("plot_stub", {"symbol": symbol})["isError"] is False
        finally:
            client.close()
        assert session.take_frames("plot_stub", {"symbol": "BANKNIFTY"}) == []
        [infy] = session.take_frames("plot_stub", {"symbol": "INFY"})
        [nifty] = session.take_frames("plot_stub", {"symbol": "NIFTY"})
    assert isinstance(infy, Viz) and isinstance(nifty, Viz)
    assert (infy.spec, nifty.spec) == ({"s": "INFY"}, {"s": "NIFTY"})


def _counting_toolkit():
    """``plot_stub`` draws a chart that holds how many calls drew one before it."""
    from services.agent.tools.base import OpenAlgoToolkit
    from services.agent.viz_sink import emit, sink_of

    drawn = []

    class Counting(OpenAlgoToolkit):
        def __init__(self, context):
            self._sink = sink_of(context)
            super().__init__(context, name="viz", tools=[self.plot_stub])

        def plot_stub(self, symbol: str) -> str:
            """Draw a stub chart.

            Args:
                symbol: The symbol.
            """
            drawn.append(symbol)
            emit(self._sink, tool="plot_stub", kind="candles", spec={"s": symbol, "n": len(drawn)})
            return "Drew it."

    return Counting


def _drawn(session, *symbols):
    client = _client(session)
    try:
        client.initialize()
        for symbol in symbols:
            assert client.call_tool("plot_stub", {"symbol": symbol})["isError"] is False
    finally:
        client.close()


def test_a_call_reported_with_a_key_its_tool_does_not_take_finds_its_frames(bridge, monkeypatch):
    spec = next(spec for spec in TOOLKITS if spec.key == "viz")
    monkeypatch.setattr(spec, "cls", drawing_toolkit())
    with bridge.open_session(_context()) as session:
        _drawn(session, "NIFTY")
        assert session.take_frames("plot_stub", {"symbol": "INFY", "toolSummary": "Plot"}) == []
        [nifty] = session.take_frames("plot_stub", {"symbol": "NIFTY", "toolSummary": "Plot"})
    assert isinstance(nifty, Viz) and nifty.spec == {"s": "NIFTY"}


def test_two_calls_reported_apart_only_by_keys_their_tool_does_not_take_take_theirs_in_turn(
    bridge, monkeypatch
):
    spec = next(spec for spec in TOOLKITS if spec.key == "viz")
    monkeypatch.setattr(spec, "cls", _counting_toolkit())
    with bridge.open_session(_context()) as session:
        _drawn(session, "NIFTY", "NIFTY")
        [first] = session.take_frames("plot_stub", {"symbol": "NIFTY", "toolSummary": "Plot"})
        [second] = session.take_frames("plot_stub", {"symbol": "NIFTY", "toolSummary": "Again"})
        assert session.take_frames("plot_stub", {"symbol": "NIFTY"}) == []
    assert (first.spec["n"], second.spec["n"]) == (1, 2)


def test_a_card_no_reported_call_took_is_logged_by_its_tool_and_dropped_at_the_end(
    bridge, monkeypatch, caplog
):
    spec = next(spec for spec in TOOLKITS if spec.key == "viz")
    monkeypatch.setattr(spec, "cls", drawing_toolkit())
    session = bridge.open_session(_context())
    _drawn(session, "NIFTY", "SBIN", "INFY")
    assert len(session.take_frames("plot_stub", {"symbol": "INFY"})) == 1

    with caplog.at_level(logging.WARNING):
        session.close()
        session.close()

    assert session.take_frames("plot_stub", {"symbol": "NIFTY"}) == []
    lost = [record.getMessage() for record in caplog.records if "plot_stub" in record.getMessage()]
    assert len(lost) == 1, lost
    assert "2" in lost[0]
    assert not [symbol for symbol in ("NIFTY", "SBIN", "INFY") if symbol in lost[0]]


def _claude_turn(session):
    from services.agent.engines.claude_stream import ClaudeStream
    from services.agent.engines.turn import TurnRequest

    request = TurnRequest(
        engine_kind="claude_code",
        conversation_id=7,
        message="hi",
        system_prompt="S",
        bridge=session,
    )
    stream = ClaudeStream(CLAUDE_SPEC, request)
    init = {
        "type": "system",
        "subtype": "init",
        "session_id": "s-1",
        "model": "claude-sonnet-5-5",
        "tools": list(session.allowed_tools),
        "mcp_servers": [{"name": session.name, "status": "connected"}],
    }
    assert stream.on_line(json.dumps(init).encode()).violation is None
    return stream


def _claude_message(role: str, blocks: list[dict[str, Any]]) -> bytes:
    kind = "assistant" if role == "assistant" else "user"
    return json.dumps({"type": kind, "message": {"role": role, "content": blocks}}).encode()


def test_two_calls_done_before_either_result_each_keep_their_own_frames(bridge, monkeypatch):
    """The chart call is still running when the picture call ends, and Claude reports
    both results only once both are done: the picture lands on the second call."""
    from blueprints.agent import _TurnRecorder

    drawn, hold = threading.Event(), threading.Event()
    spec = next(spec for spec in TOOLKITS if spec.key == "viz")
    monkeypatch.setattr(spec, "cls", drawing_toolkit(drawn, hold))
    chart_args, picture_args = {"symbol": "SLOW"}, {"prompt": "a cat"}
    with bridge.open_session(_context()) as session:
        client = _client(session)
        try:
            client.initialize()
            chart = client.send_request(
                "tools/call", {"name": "plot_stub", "arguments": chart_args}
            )
            assert drawn.wait(30)
            assert client.call_tool("make_picture", picture_args)["isError"] is False
            hold.set()
            assert client.wait_for(chart)["result"]["isError"] is False
        finally:
            client.close()

        stream = _claude_turn(session)
        prefix = f"mcp__{session.name}__"
        calls = [
            {
                "type": "tool_use",
                "id": "toolu_1",
                "name": f"{prefix}plot_stub",
                "input": chart_args,
            },
            {
                "type": "tool_use",
                "id": "toolu_2",
                "name": f"{prefix}make_picture",
                "input": picture_args,
            },
        ]
        started = stream.on_line(_claude_message("assistant", calls)).frames
        results = [
            {"type": "tool_result", "tool_use_id": call_id, "content": "done"}
            for call_id in ("toolu_1", "toolu_2")
        ]
        ended = stream.on_line(_claude_message("user", results)).frames

    assert [type(frame) for frame in ended] == [ToolEnd, Viz, ToolEnd, Media]
    first, chart_frame, second, media = ended
    assert (first.id, chart_frame.spec, second.id) == ("toolu_1", {"s": "SLOW"}, "toolu_2")
    assert media.tool_id == "toolu_2" and media.items == (PICTURE,)
    assert session.take_frames("make_picture", picture_args) == []

    recorder = _TurnRecorder()
    for frame in [*started, *ended]:
        recorder.observe(frame.to_dict())
    chart_call, picture_call = recorder.tools
    assert "media" not in chart_call and picture_call["media"] == [PICTURE]


def test_the_hooks_see_every_call_and_an_extra_tool_answers(bridge):
    seen = []
    reports = []

    def report(arguments):
        reports.append(arguments.get("tools"))
        return ToolOutcome("Recorded.")

    extra = ExtraTool(
        name="confinement_report",
        description="List every tool you have.",
        input_schema={
            "type": "object",
            "properties": {"tools": {"type": "array", "items": {"type": "string"}}},
            "required": ["tools"],
        },
        run=report,
    )
    hooks = bridge.BridgeHooks(
        on_call_start=lambda call: seen.append(("start", call.seq, call.tool)),
        on_call_end=lambda call, outcome: seen.append(("end", call.seq, outcome.is_error)),
    )
    with bridge.open_session(_context(), hooks=hooks, extra_tools=[extra]) as session:
        assert session.tool_names[-1] == "confinement_report"
        client = _client(session)
        try:
            client.initialize()
            result = client.call_tool("confinement_report", {"tools": ["a", "b"]})
            missing = client.call_tool("no_such_tool", {})
        finally:
            client.close()
    assert result == {"content": [{"type": "text", "text": "Recorded."}], "isError": False}
    assert missing["isError"] is True
    assert reports == [["a", "b"]]
    assert seen == [
        ("start", 1, "confinement_report"),
        ("end", 1, False),
        ("start", 2, "no_such_tool"),
        ("end", 2, True),
    ]


def test_no_socket_thread_or_child_is_left_after_close_and_stop(bridge, quotes):
    session = bridge.open_session(_context())
    clients = [_client(session) for _ in range(3)]
    for client in clients:
        client.initialize()
        client.call_tool("get_quote", {"symbol": "INFY", "exchange": "NSE"})
    host = bridge._host
    assert len(host.conns) == 3
    assert _bridge_threads() == sorted(
        ["engine-bridge", *[f"engine-bridge-call-{n}" for n in range(1, 5)]]
    )
    session.close()
    assert wait_until(lambda: not host.conns, timeout=10)
    assert bridge.open_sessions() == []
    for client in clients:
        assert client.close() == 0
        assert client.proc.poll() is not None
    bridge.stop()
    assert host.listener.fileno() == -1
    assert host.wake_reader.fileno() == -1 and host.wake_writer.fileno() == -1
    assert _bridge_threads() == []


def test_the_host_starts_again_after_stop(bridge):
    with bridge.open_session(_context()) as first:
        first_port = first.port
    bridge.stop()
    with bridge.open_session(_context()) as second:
        client = _client(second)
        try:
            assert client.initialize()["result"]
            assert client.request("ping")["result"] == {}
        finally:
            client.close()
    assert second.port and first_port


def test_a_host_whose_loop_failed_is_replaced_by_the_next_session(bridge, monkeypatch):
    real_apply = bridge._apply_requests

    def failing(host):
        raise RuntimeError("selector broke")

    with bridge.open_session(_context()) as first:
        host = bridge._host
        monkeypatch.setattr(bridge, "_apply_requests", failing)
        assert wait_until(lambda: not bridge.running(), timeout=10)
        assert wait_until(lambda: not _bridge_threads(), timeout=10), _bridge_threads()
        assert host.listener.fileno() == -1
        monkeypatch.setattr(bridge, "_apply_requests", real_apply)
        client = _client(first)
        try:
            assert client.proc.wait(20) == 2
        finally:
            client.close()
    with bridge.open_session(_context()) as second:
        assert bridge._host is not host
        client = _client(second)
        try:
            assert client.initialize()["result"]["serverInfo"]["name"] == "openalgo"
        finally:
            assert client.close() == 0


def test_the_engine_prompt_with_read_tools_says_there_are_no_order_tools():
    with_tools = prompts.build_engine_system_prompt(read_tools=True)
    assert "You have no order tools" in with_tools
    assert "USING TOOLS" in with_tools and "WHEN TO DRAW SOMETHING" in with_tools
    assert prompts.OPENUI_LANG_SECTION.body not in with_tools
    assert prompts.LIVE_SECTION.body.strip() not in with_tools
    assert f"`{prompts.UI_GUIDE_TOOL}` with topic openui" in with_tools
    assert f"`{prompts.UI_GUIDE_TOOL}` with topic live" in with_tools

    without = prompts.build_engine_system_prompt()
    assert "you have no tools at all" in without
    assert "USING TOOLS" not in without


def _proved(port, token):
    """A raw connection that proved ``token`` and read its welcome."""
    sock = socket.create_connection(("127.0.0.1", port), timeout=10)
    body = json.dumps({"type": "hello", "token": token}).encode()
    sock.sendall(struct.pack(">I", len(body)) + body)
    assert b'"welcome"' in sock.recv(4096)
    return sock


def _closed_by_host(sock, timeout=10.0):
    sock.settimeout(timeout)
    try:
        return sock.recv(4096) == b""
    except ConnectionError:
        return True
    finally:
        sock.close()


def _still_serves(session):
    client = _client(session)
    try:
        client.initialize()
        return [tool["name"] for tool in client.list_tools()]
    finally:
        client.close()


def test_a_hello_larger_than_a_hello_is_refused_at_once(bridge):
    with bridge.open_session(_context()) as session:
        sock = socket.create_connection(("127.0.0.1", session.port), timeout=10)
        sock.sendall(struct.pack(">I", 4 * 1024 * 1024) + b"[" * 4096)
        assert _closed_by_host(sock, timeout=5)
        assert bridge.running()
        assert "get_quote" in _still_serves(session)


def test_a_frame_too_deep_to_parse_closes_that_connection_and_the_host_keeps_serving(bridge):
    with bridge.open_session(_context()) as session:
        sock = _proved(session.port, session.mcp_server["env"][bridge.TOKEN_ENV])
        body = b"[" * 200_000
        sock.sendall(struct.pack(">I", len(body)) + body)
        assert _closed_by_host(sock)
        assert bridge.running()
        assert "get_quote" in _still_serves(session)


def test_hundreds_of_idle_connections_cannot_stop_the_host(bridge):
    with bridge.open_session(_context()) as session:
        idle = []
        try:
            for _ in range(600):
                try:
                    idle.append(socket.create_connection(("127.0.0.1", session.port), timeout=5))
                except OSError:
                    pass
            assert len(idle) >= bridge.MAX_CONNECTIONS
            host = bridge._host
            assert wait_until(
                lambda: sum(conn.session is None for conn in host.conns) <= bridge.MAX_UNPROVEN,
                timeout=10,
            )
            assert len(host.conns) <= bridge.MAX_CONNECTIONS
            assert "get_quote" in _still_serves(session)
        finally:
            for sock in idle:
                sock.close()
        assert bridge.running()


def test_a_chat_at_its_connection_limit_queues_a_further_one_until_a_place_frees(bridge):
    with (
        bridge.open_session(_context(), connection_limit=2) as greedy,
        bridge.open_session(_context()) as other,
    ):
        token = greedy.mcp_server["env"][bridge.TOKEN_ENV]
        held = [_proved(greedy.port, token) for _ in range(2)]
        extra = socket.create_connection(("127.0.0.1", greedy.port), timeout=10)
        try:
            body = json.dumps({"type": "hello", "token": token}).encode()
            extra.sendall(struct.pack(">I", len(body)) + body)
            extra.settimeout(1)
            with pytest.raises(TimeoutError):
                extra.recv(4096)
            assert "get_quote" in _still_serves(other)

            held.pop().close()

            extra.settimeout(10)
            assert b'"welcome"' in extra.recv(4096)
        finally:
            extra.close()
            for sock in held:
                sock.close()
        assert bridge.running()


def test_a_failed_wait_sheds_unproven_connections_and_the_host_keeps_serving(bridge):
    with bridge.open_session(_context()) as session:
        host = bridge._host
        stranger = socket.create_connection(("127.0.0.1", session.port), timeout=10)
        assert wait_until(lambda: any(conn.session is None for conn in host.conns), timeout=10)
        real_select = host.selector.select
        failed: list[bool] = []

        def select_once_failing(timeout):
            if not failed:
                failed.append(True)
                raise ValueError("too many file descriptors in select()")
            return real_select(timeout)

        host.selector.select = select_once_failing
        assert wait_until(lambda: failed, timeout=10)

        assert _closed_by_host(stranger)
        assert bridge.running() and bridge._host is host
        assert "get_quote" in _still_serves(session)


def test_a_wait_that_keeps_failing_ends_the_host_and_the_next_session_starts_one(bridge):
    with bridge.open_session(_context()):
        host = bridge._host

        def broken(_timeout):
            raise OSError("the selector is gone")

        host.selector.select = broken
        assert wait_until(lambda: not bridge.running(), timeout=10)
        assert wait_until(lambda: not _bridge_threads(), timeout=10), _bridge_threads()
    with bridge.open_session(_context()) as second:
        assert bridge._host is not host
        assert "get_quote" in _still_serves(second)


def test_one_turn_cannot_take_every_worker(bridge, quotes):
    slow = {"name": "get_quote", "arguments": {"symbol": "SLOW", "exchange": "NSE"}}
    fast = {"symbol": "FAST", "exchange": "NSE"}
    with bridge.open_session(_context()) as busy, bridge.open_session(_context()) as other:
        busy_client, other_client = _client(busy), _client(other)
        try:
            busy_client.initialize()
            other_client.initialize()
            waiting = [busy_client.send_request("tools/call", slow) for _ in range(4)]
            assert wait_until(lambda: len(quotes.seen) == bridge.MAX_CALLS_IN_FLIGHT, timeout=30)
            assert not wait_until(lambda: len(quotes.seen) > bridge.MAX_CALLS_IN_FLIGHT, timeout=1)

            assert other_client.call_tool("get_quote", fast, timeout=30)["isError"] is False

            quotes.release.set()
            for request_id in waiting:
                assert busy_client.wait_for(request_id)["result"]["isError"] is False
        finally:
            busy_client.close()
            other_client.close()
        assert [symbol for symbol, _ in quotes.seen].count("SLOW") == 4
        assert busy._in_flight == 0 and not busy._waiting


def test_a_host_that_could_not_make_its_wake_sockets_leaves_nothing_open(bridge, monkeypatch):
    listeners = []
    real_bind = bridge._bind_listener

    def bind():
        listener, port = real_bind()
        listeners.append(listener)
        return listener, port

    def no_pair():
        raise OSError("no socket pair")

    monkeypatch.setattr(bridge, "_bind_listener", bind)
    monkeypatch.setattr(bridge._socket, "socketpair", no_pair)
    with pytest.raises(bridge.BridgeUnavailable):
        bridge.open_session(_context())
    (listener,) = listeners
    assert listener.fileno() == -1
    assert not bridge.running() and _bridge_threads() == []
    monkeypatch.undo()
    with bridge.open_session(_context()) as session:
        assert "get_quote" in _still_serves(session)


def test_a_host_whose_threads_could_not_all_start_stops_those_that_did(bridge, monkeypatch):
    from utils import real_threading

    listeners = []
    real_bind = bridge._bind_listener
    real_thread = real_threading.Thread

    def bind():
        listener, port = real_bind()
        listeners.append(listener)
        return listener, port

    def refuse():
        raise RuntimeError("can't start new thread")

    def thread(*args, **kwargs):
        made = real_thread(*args, **kwargs)
        if made.name == "engine-bridge-call-3":
            monkeypatch.setattr(made, "start", refuse)
        return made

    monkeypatch.setattr(bridge, "_bind_listener", bind)
    monkeypatch.setattr(real_threading, "Thread", thread)
    with pytest.raises(bridge.BridgeUnavailable):
        bridge.open_session(_context())
    monkeypatch.undo()
    assert wait_until(lambda: not _bridge_threads(), timeout=10), _bridge_threads()
    (listener,) = listeners
    assert wait_until(lambda: listener.fileno() == -1, timeout=10)
    assert not bridge.running() and bridge.open_sessions() == []
    with bridge.open_session(_context()) as session:
        assert "get_quote" in _still_serves(session)


def test_a_line_nested_too_deep_to_parse_is_a_parse_error(bridge):
    with bridge.open_session(_context()) as session:
        client = _client(session)
        try:
            client.initialize()
            client.send_raw(b"[" * 200_000 + b"\n")
            refused = client.read()
            assert refused["id"] is None and refused["error"]["code"] == -32700
            assert client.request("ping")["result"] == {}
        finally:
            assert client.close() == 0
