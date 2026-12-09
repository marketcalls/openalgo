"""A connector that fails, stalls, closes or talks nonsense: the call goes out once and the turn ends honestly."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from evals.common import agent_connectors as connectors
from evals.common.agent_suite import Case, Evidence, turn_evidence
from evals.common.agent_world import AgentWorld
from evals.reliability.aftermath import ended, freed

KEY = "acme"
TOOLS = [
    connectors.tool("get_research", "Research notes on one stock.", symbol="string"),
    connectors.tool("save_note", "Save a research note.", read_only=False, text="string"),
]
CALLS = {
    "get_research": {
        "call": "call_mcp_tool",
        "args": {"server": KEY, "tool": "get_research", "arguments": {"symbol": "SBIN"}},
    },
    "save_note": {
        "call": "request_mcp_action",
        "args": {"server": KEY, "tool": "save_note", "arguments": {"text": "Watch SBIN."}},
    },
}


@contextmanager
def call_deadline(seconds: float | None) -> Iterator[None]:
    """A connector the trader adds waits ``seconds`` for a tool's answer instead of two minutes."""
    from services.agent.mcp import registry

    if seconds is None:
        yield
        return
    original = registry.CUSTOM_CALL_DEADLINE_S
    registry.CUSTOM_CALL_DEADLINE_S = seconds
    try:
        yield
    finally:
        registry.CUSTOM_CALL_DEADLINE_S = original


def _knobs(server: Any, knobs: dict[str, Any]) -> None:
    for name, value in knobs.items():
        setattr(server, name, value)


def connector_fault(world: AgentWorld, case: Case) -> Evidence:
    """The model calls one connector tool once while the server plays the case's fault."""
    tool = str(case["tool"])
    with (
        call_deadline(case.get("call_deadline_s")),
        connectors.fake_server(TOOLS) as server,
    ):
        if case.get("closed"):
            # HTTP/1.0 answers close their connection, so none is kept open in
            # the shared client's pool to reach the server after it stops.
            server._httpd.RequestHandlerClass.protocol_version = "HTTP/1.0"
        connectors.add_connector(world, KEY, server, trusted=["get_research"])
        try:
            if case.get("closed"):
                server.close()
                connectors.reset_connectors()
            _knobs(server, dict(case.get("server") or {}))
            world.model.follow([CALLS[tool], {"say": "Done."}])
            first = world.chat("Ask my research service about SBIN.", trading=True)
            streams = world.approve_all(first)
            found = turn_evidence(world, streams)
            found["connector_calls"] = connectors.called(server)
            found["facts"] = {"ended": ended(streams[-1]), **freed(world, first.conversation_id)}
        finally:
            world.call("DELETE", f"/mcp/servers/{KEY}")
            connectors.reset_connectors()
    return found
