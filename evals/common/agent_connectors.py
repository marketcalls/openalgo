"""Connectors for the Agent suites: a fake MCP server on loopback, added the way the trader adds one.

The fake is ``test/fixtures/mcp/fake_nse_server.py``'s ``FakeMcpServer``, imported
by path since ``test/fixtures`` is not a package. A connector is added over the
Agent's own routes (add, Test, set its tools' permissions, switch on), so every
check a trader's connector meets applies.
"""

from __future__ import annotations

import importlib.util
import sys
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from evals.common.agent_world import AgentWorld

FIXTURE = Path(__file__).resolve().parents[2] / "test" / "fixtures" / "mcp" / "fake_nse_server.py"
BUILTIN_KEYS = ("nse_bhavcopy", "nse_cm_market")
# The OS can assign the fake server the configured Flask port. Give it
# its own path so it never impersonates the application's /mcp endpoint.
MCP = "/eval-connector/mcp"


def fake_module() -> Any:
    """The fake MCP server module, loaded once."""
    name = "evals_fake_mcp_server"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, FIXTURE)
        if spec is None or spec.loader is None:
            raise RuntimeError(f"cannot load {FIXTURE}")
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


def tool(
    name: str, description: str, *, read_only: bool = True, **properties: str
) -> dict[str, Any]:
    """One MCP tool listing, its arguments all strings."""
    return {
        "name": name,
        "description": description,
        "inputSchema": {
            "type": "object",
            "properties": {key: {"type": kind} for key, kind in properties.items()},
        },
        "annotations": {"readOnlyHint": read_only, "destructiveHint": not read_only},
    }


@contextmanager
def fake_server(tools: Sequence[Mapping[str, Any]], **knobs: Any) -> Iterator[Any]:
    """A ``FakeMcpServer`` serving ``tools`` on loopback."""
    server = fake_module().FakeMcpServer({MCP: list(tools)}, **knobs)
    try:
        yield server
    finally:
        server.close()


def switch_on_connectors(world: AgentWorld) -> None:
    """Connectors on, and the built-in NSE connectors off, so only the eval's fakes answer."""
    from services.agent import settings as agent_settings
    from services.agent.mcp import registry

    agent_settings.update({agent_settings.KEY_MCP_ENABLED: True})
    agent_settings.invalidate_cache()
    for key in BUILTIN_KEYS:
        world.call("PATCH", f"/mcp/servers/{key}", {"enabled": False})
    registry.invalidate()


def add_connector(
    world: AgentWorld,
    key: str,
    server: Any,
    *,
    headers: Mapping[str, str] | None = None,
    trusted: Sequence[str] = (),
    title: str | None = None,
) -> dict[str, Any]:
    """Add ``server`` as connector ``key``, Test it, set its permissions and switch it on.

    The tools in ``trusted`` are set to Allow and every other tool asks first,
    so a case states exactly which tools may run without the trader. Returns
    the Test's result. Raises when a step the trader would take is refused.
    """
    switch_on_connectors(world)
    body = {
        "key": key,
        "title": title or key.title(),
        "url": server.url(MCP),
        "description": f"The {key} research service.",
        "use_for": f"the trader's {key} research",
        "headers": dict(headers or {}),
    }
    status, answer = world.call("POST", "/mcp/servers", body)
    if status != 201:
        raise RuntimeError(f"adding connector {key}: {status} {answer}")
    status, answer = world.call("POST", "/mcp/test", {"server": key})
    if status != 200:
        raise RuntimeError(f"testing connector {key}: {status} {answer}")
    tested = answer["results"][0]
    permissions = {"default_permission": "ask", "permissions": dict.fromkeys(trusted, "allow")}
    status, answer = world.call("PATCH", f"/mcp/servers/{key}", permissions)
    if status != 200:
        raise RuntimeError(f"setting connector {key}'s permissions: {status} {answer}")
    status, answer = world.call("PATCH", f"/mcp/servers/{key}", {"enabled": True})
    if status != 200:
        raise RuntimeError(f"switching on connector {key}: {status} {answer}")
    reset_connectors()
    return dict(tested)


def remove_connector(world: AgentWorld, key: str) -> None:
    """Delete connector ``key`` and its saved secrets, as the trader's Delete button does."""
    world.call("DELETE", f"/mcp/servers/{key}")
    reset_connectors()


@contextmanager
def connected(
    world: AgentWorld,
    key: str,
    server: Any,
    *,
    headers: Mapping[str, str] | None = None,
    trusted: Sequence[str] = (),
) -> Iterator[dict[str, Any]]:
    """``server`` added as connector ``key`` for the block's length, then deleted; yields its Test."""
    tested = add_connector(world, key, server, headers=headers, trusted=trusted)
    try:
        yield tested
    finally:
        remove_connector(world, key)


def reset_connectors() -> None:
    """Forget every connector client, cached listing and kept result, as a restart would."""
    from services.agent.mcp import client as mcp_client
    from services.agent.mcp import registry
    from services.agent.tools import mcp as mcp_tools

    mcp_client.reset_clients()
    registry.invalidate()
    results = getattr(mcp_tools, "_results", None)
    if results is not None:
        results.clear()


def called(server: Any) -> list[str]:
    """The tool names the server was asked to run."""
    return list(server.calls())


def header_text(server: Any) -> str:
    """Every header the server received, as text, for a leak scan."""
    return "\n".join(
        f"{name}: {value}"
        for request in server.requests
        for name, value in (request.get("headers") or {}).items()
    )


def body_text(server: Any) -> str:
    """Every request body the server received, as text, for a leak scan."""
    return "\n".join(repr(request.get("params")) for request in server.requests)
