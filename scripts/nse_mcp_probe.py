"""Opt-in live check of NSE's two MCP servers against the 26 pinned tools.

    uv run python scripts/nse_mcp_probe.py
    uv run python scripts/nse_mcp_probe.py --record

For each server of the ``mcp_connectors/nse/`` module it times ``initialize``,
``tools/list`` and one read call, and prints the tool names and the timings,
never the data. It goes through OpenAlgo's own MCP client with OpenAlgo's
ceilings (connect 10 s, read 20 s, 30 s per call) and no retry, so a slow
answer is measured rather than cut off at the module's tighter limits.
``--record`` also writes ``mcp_connectors/nse/fixtures/tools_list.json`` from
the answers.

Exit status: 0 when both servers answered and each listed exactly its pinned
tools, else 1. NSE's servers need no login; nothing here is secret.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
import time
from pathlib import Path
from types import ModuleType
from typing import Any, TextIO

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.agent.mcp import modules  # noqa: E402
from services.agent.mcp.client import McpClient, McpError, PostFn  # noqa: E402


def _sibling(name: str) -> ModuleType:
    loaded = sys.modules.get(name)
    if loaded is not None:
        return loaded
    path = Path(__file__).with_name(f"{name}.py")
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"{path} cannot be loaded", name=name, path=str(path))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


check = _sibling("mcp_connector_check")

PROBE_LIMITS = {
    "connect_timeout_s": modules.LIMIT_CEILINGS["connect_timeout_s"],
    "read_timeout_s": modules.LIMIT_CEILINGS["read_timeout_s"],
    "call_deadline_s": modules.LIMIT_CEILINGS["call_deadline_s"],
    "max_retries": 0,
}


def _pick_call(
    server: modules.ModuleServer, module: modules.ConnectorModule, listed: list[dict[str, Any]]
) -> tuple[str, dict[str, Any]] | None:
    by_name = {str(tool.get("name")): tool for tool in listed}
    for tool in server.tools:
        if tool.access == modules.ACCESS_READ and tool.name in module.examples:
            return tool.name, json.loads(module.examples[tool.name])
    for tool in server.tools:
        listed_tool = by_name.get(tool.name)
        if listed_tool is not None and not check.required_arguments(listed_tool):
            return tool.name, {}
    return None


def probe(
    *,
    root: Path | None = None,
    post: PostFn | None = None,
    record: bool = False,
    out: TextIO | None = None,
) -> bool:
    """Probe both NSE servers and print names and timings.

    Args:
        root: The modules folder. Defaults to ``mcp_connectors/``.
        post: The transport. Defaults to the shared client.
        record: Write the module's ``fixtures/tools_list.json``.
        out: Where the lines go. Defaults to standard output.

    Returns:
        True when both servers answered and listed exactly the pinned tools.
    """
    stream = out or sys.stdout
    folder = (root or modules.MODULES_DIR) / modules.NSE_SLUG
    module = modules.validate_module(folder, require_fixture=False)
    transport = post or check.default_post()
    ok = True
    listings: dict[str, list[dict[str, Any]]] = {}
    for server in module.servers:
        stream.write(f"{server.key} {server.url}\n")
        timed = check.TimedPost(inner=transport)
        client = McpClient(check.check_spec(server, **PROBE_LIMITS), post=timed)
        started = time.monotonic()
        try:
            listed = [dict(tool) for tool in client.list_tools(refresh=True)]
        except McpError as exc:
            elapsed = int((time.monotonic() - started) * 1000)
            stream.write(
                f"  initialize and tools/list FAIL after {elapsed:,} ms: {type(exc).__name__}\n"
            )
            ok = False
            continue
        stream.write(f"  initialize {timed.last('initialize') or 0:,} ms\n")
        stream.write(f"  tools/list {timed.last('tools/list') or 0:,} ms, {len(listed)} tools\n")
        names = [str(tool.get("name")) for tool in listed]
        for name in names:
            if name in server.tool_names:
                marker = "pinned"
            elif name in server.hidden_tools:
                marker = "hidden"
            else:
                marker = "NOT IN THE MANIFEST"
            stream.write(f"    {name}  {marker}\n")
        missing = sorted(server.manifest_tools - set(names))
        for name in missing:
            stream.write(f"    {name}  IN THE MANIFEST BUT NOT LISTED\n")
        if missing or set(names) - server.manifest_tools:
            ok = False
        listings[server.key] = listed

        picked = _pick_call(server, module, listed)
        if picked is None:
            stream.write("  read call: skipped, no pinned tool callable without arguments\n")
            continue
        name, arguments = picked
        started = time.monotonic()
        try:
            result = client.call_tool(name, arguments)
        except McpError as exc:
            elapsed = int((time.monotonic() - started) * 1000)
            stream.write(f"  read call {name} FAIL after {elapsed:,} ms: {type(exc).__name__}\n")
            ok = False
            continue
        stream.write(
            f"  read call {name} {result.elapsed_ms:,} ms, {len(result.text):,} characters\n"
        )

    if record and len(listings) == len(module.servers):
        path = modules.write_tools_fixture(folder, listings)
        stream.write(f"recorded {path.as_posix()}\n")
    stream.write(f"result: {'PASS' if ok else 'FAIL'}\n")
    return ok


def main(argv: list[str] | None = None) -> int:
    """Parse the command line and run :func:`probe`."""
    parser = argparse.ArgumentParser(
        description="Probe NSE's MCP servers against the pinned tools."
    )
    parser.add_argument(
        "--record",
        action="store_true",
        help="write mcp_connectors/nse/fixtures/tools_list.json from the answers",
    )
    args = parser.parse_args(argv)
    return 0 if probe(record=args.record, out=check.console()) else 1


if __name__ == "__main__":
    sys.exit(main())
