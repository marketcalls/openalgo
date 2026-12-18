"""Check a connector module against its own server, for the vendor's pull request.

    uv run python scripts/mcp_connector_check.py <slug>
    uv run python scripts/mcp_connector_check.py <slug> --record

It validates ``mcp_connectors/<slug>/`` (manifest, layout, logo, readme and
fixtures), connects to each server with OpenAlgo's own MCP client and the
module's limits, runs ``initialize`` and ``tools/list``, compares the tools with
the manifest and ``fixtures/tools_list.json``, calls each ``read`` tool once with
the arguments in ``fixtures/examples.json``, and prints a report to paste into
the pull request. ``--record`` writes ``fixtures/tools_list.json`` from the
servers' answers instead of comparing with it.

A server with header authentication needs the trader-side key. It is read from
``MCP_CHECK_HEADER_VALUE``, or asked for with hidden input; never pass it on the
command line, where it would land in the shell history. The key is sent only
in the module's header to the module's own host and never printed.

Exit status: 0 when every check passed, 1 when one failed, 2 when the check
could not start (an unknown slug, or no key for a server that needs one).

This script calls the vendor's real server, so only the vendor or a maintainer
runs it. The test suite drives it against offline fakes.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import statistics
import sys
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TextIO

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx  # noqa: E402

from services.agent.mcp import modules  # noqa: E402
from services.agent.mcp.client import (  # noqa: E402
    McpClient,
    McpError,
    McpToolError,
    PostFn,
    _Reply,
)
from services.agent.mcp.registry import McpServerSpec  # noqa: E402

HEADER_ENV = "MCP_CHECK_HEADER_VALUE"

#: The review targets in the guide, measured from India.
INITIALIZE_TARGET_MS = 2000
CALL_TARGET_MS = 5000

HIDDEN = "[hidden]"

EXIT_PASS = 0
EXIT_FAIL = 1
EXIT_USAGE = 2


@dataclass
class TimedPost:
    """A transport that times each request by JSON-RPC method.

    Wraps the client's transport and, for a server with header
    authentication, adds the header. Every attempt is recorded, retries
    included, so a slow first attempt is visible.

    Attributes:
        inner: The transport doing the sending.
        header: ``(name, value)`` to add, or None.
        timings: ``(method, elapsed_ms, ok)`` per attempt, in order.
    """

    inner: PostFn
    header: tuple[str, str] | None = None
    timings: list[tuple[str, int, bool]] = field(default_factory=list)

    def __call__(
        self,
        url: str,
        headers: Mapping[str, str],
        body: bytes,
        timeout: httpx.Timeout,
        *,
        budget_s: float | None = None,
    ) -> _Reply:
        try:
            method = str(json.loads(body.decode("utf-8")).get("method") or "")
        except ValueError:
            method = ""
        sent = dict(headers)
        if self.header is not None:
            sent[self.header[0]] = self.header[1]
        started = time.monotonic()
        ok = False
        try:
            reply = self.inner(url, sent, body, timeout, budget_s=budget_s)
            ok = reply.status < 400
            return reply
        finally:
            self.timings.append((method, int((time.monotonic() - started) * 1000), ok))

    def last(self, method: str) -> int | None:
        """The elapsed time of the last attempt of ``method``, or None."""
        for name, elapsed, _ok in reversed(self.timings):
            if name == method:
                return elapsed
        return None


def console() -> TextIO:
    """Standard output, writing a character the console cannot show as '?'."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    return sys.stdout


def default_post() -> PostFn:
    """The transport OpenAlgo's agent uses: the shared client."""
    from services.agent.mcp.client import _shared_post

    return _shared_post


def check_spec(server: modules.ModuleServer, **limits: Any) -> McpServerSpec:
    """An ``McpServerSpec`` that lists every tool the server offers.

    The allowlist is left open so the comparison sees what the server really
    lists; nothing here is exposed to a model.

    Args:
        server: The module server.
        **limits: Limits overriding the module's own.

    Returns:
        The spec.
    """
    kwargs = server.spec_kwargs()
    kwargs["allow_tools"] = frozenset()
    kwargs["deny_tools"] = frozenset()
    kwargs.update(limits)
    return McpServerSpec(**kwargs)


def redact(text: str, secret: str | None) -> str:
    """``text`` with every occurrence of ``secret`` replaced."""
    return text.replace(secret, HIDDEN) if secret else text


def redact_tools(tools: list[dict[str, Any]], secret: str | None) -> list[dict[str, Any]]:
    """Tools with ``secret`` removed from every string in them."""
    if not secret:
        return tools
    text = json.dumps(tools, ensure_ascii=False)
    return json.loads(text.replace(json.dumps(secret)[1:-1], HIDDEN))


def required_arguments(tool: Mapping[str, Any]) -> list[str]:
    """The required argument names in a listed tool's input schema."""
    schema = tool.get("inputSchema")
    required = schema.get("required") if isinstance(schema, Mapping) else None
    return [str(name) for name in required] if isinstance(required, list) else []


def _ms(value: int | None) -> str:
    return "-" if value is None else f"{value:,} ms"


@dataclass
class _Report:
    out: TextIO
    secret: str | None
    failed: bool = False
    initialize_ms: list[int] = field(default_factory=list)
    call_ms: list[int] = field(default_factory=list)

    def line(self, text: str = "") -> None:
        self.out.write(redact(text, self.secret) + "\n")

    def step(self, verdict: str, name: str, detail: str = "") -> None:
        if verdict == "FAIL":
            self.failed = True
        self.line(f"  {verdict:<5} {name:<32} {detail}".rstrip())


def _connect(
    server: modules.ModuleServer, post: PostFn, header_value: str | None, report: _Report
) -> tuple[McpClient, list[dict[str, Any]] | None]:
    header = (
        (server.auth.header_name, header_value or "")
        if server.auth.kind == modules.AUTH_HEADER
        else None
    )
    timed = TimedPost(inner=post, header=header)
    client = McpClient(check_spec(server), post=timed)
    try:
        tools = [dict(tool) for tool in client.list_tools(refresh=True)]
    except McpError as exc:
        report.step("FAIL", "initialize and tools/list", str(exc))
        return client, None
    initialize = timed.last("initialize")
    if initialize is not None:
        report.initialize_ms.append(initialize)
    report.step("PASS", "initialize", _ms(initialize))
    report.step("PASS", "tools/list", f"{_ms(timed.last('tools/list'))}, {len(tools)} tools")
    return client, tools


def _compare(
    server: modules.ModuleServer,
    listed: list[dict[str, Any]],
    recorded: list[dict[str, Any]] | None,
    report: _Report,
) -> bool:
    names = {str(tool.get("name")) for tool in listed}
    extra = sorted(names - server.manifest_tools)
    missing = sorted(server.manifest_tools - names)
    if extra:
        report.step(
            "FAIL", "manifest", f"the server lists {', '.join(extra)}, which the manifest does not"
        )
    if missing:
        report.step(
            "FAIL",
            "manifest",
            f"the manifest lists {', '.join(missing)}, which the server does not",
        )
    if not extra and not missing:
        hidden = f", {len(server.hidden_tools)} of them hidden" if server.hidden_tools else ""
        report.step(
            "PASS",
            "manifest",
            f"the server lists exactly the manifest's {len(names)} tools{hidden}",
        )
    if recorded is not None:
        _compare_fixture(names, recorded, report)
    return not extra and not missing


def _compare_fixture(names: set[str], recorded: list[dict[str, Any]], report: _Report) -> None:
    fixture = {str(tool.get("name")) for tool in recorded}
    if fixture != names:
        report.step(
            "FAIL",
            "fixture",
            "fixtures/tools_list.json differs from what the server lists; run again with --record",
        )
    else:
        report.step("PASS", "fixture", "matches fixtures/tools_list.json")


def _call_reads(
    server: modules.ModuleServer,
    module: modules.ConnectorModule,
    client: McpClient,
    listed: list[dict[str, Any]],
    report: _Report,
) -> None:
    by_name = {str(tool.get("name")): tool for tool in listed}
    for tool in server.tools:
        if tool.access != modules.ACCESS_READ:
            report.step("SKIP", tool.name, "write tool, not called")
            continue
        if tool.name not in by_name:
            continue
        example = module.examples.get(tool.name)
        if example is not None:
            arguments = json.loads(example)
        elif not required_arguments(by_name[tool.name]):
            arguments = {}
        else:
            report.step("SKIP", tool.name, "no example arguments in fixtures/examples.json")
            continue
        started = time.monotonic()
        try:
            result = client.call_tool(tool.name, arguments)
        except McpToolError as exc:
            elapsed = int((time.monotonic() - started) * 1000)
            said = f" The server said: {exc.text[:300]}" if exc.text else ""
            report.step("FAIL", tool.name, f"{_ms(elapsed)}. {exc}{said}")
            continue
        except McpError as exc:
            elapsed = int((time.monotonic() - started) * 1000)
            report.step("FAIL", tool.name, f"{_ms(elapsed)}. {exc}")
            continue
        report.call_ms.append(result.elapsed_ms)
        report.step("PASS", tool.name, f"{_ms(result.elapsed_ms)}, {len(result.text):,} characters")


def _speed(report: _Report) -> None:
    report.line()
    report.line("Speed")
    for label, values, target in (
        ("initialize", report.initialize_ms, INITIALIZE_TARGET_MS),
        ("tool call", report.call_ms, CALL_TARGET_MS),
    ):
        if not values:
            report.line(f"  {label}: not measured")
            continue
        median = int(statistics.median(values))
        verdict = "PASS" if median < target else "WARN"
        report.step(verdict, f"{label} median", f"{median:,} ms (target under {target:,} ms)")


def check_module(
    slug: str,
    *,
    root: Path | None = None,
    post: PostFn | None = None,
    header_value: str | None = None,
    record: bool = False,
    out: TextIO | None = None,
) -> bool:
    """Run every check on one module and print the report.

    Args:
        slug: The module folder name.
        root: The modules folder. Defaults to ``mcp_connectors/``.
        post: The transport. Defaults to the shared client OpenAlgo uses.
        header_value: The key for servers with header authentication.
        record: Write ``fixtures/tools_list.json`` instead of comparing.
        out: Where the report goes. Defaults to standard output.

    Returns:
        True when every check passed.
    """
    stream = out or sys.stdout
    report = _Report(out=stream, secret=header_value or None)
    folder = (root or modules.MODULES_DIR) / slug
    report.line(f"OpenAlgo connector check: {slug}")
    try:
        module = modules.validate_module(folder, require_fixture=not record)
    except modules.ModuleInvalid as exc:
        report.step("FAIL", "validation", str(exc))
        report.line()
        report.line("Result: FAIL")
        return False
    report.line(f"Module {module.module_version} by {module.vendor}")
    scope = (
        "manifest, layout, logo and README.md"
        if record
        else "manifest, layout, logo, README.md and fixtures"
    )
    report.step("PASS", "validation", scope)

    recorded = None if record else modules.read_tools_fixture(folder)
    transport = post or default_post()
    listings: dict[str, list[dict[str, Any]]] = {}
    for server in module.servers:
        report.line()
        report.line(f"Server {server.key} ({server.url})")
        client, listed = _connect(server, transport, header_value, report)
        if listed is None:
            continue
        expected = None if recorded is None else recorded.get(server.key, [])
        if _compare(server, listed, expected, report):
            listings[server.key] = listed
        _call_reads(server, module, client, listed, report)

    if record and len(listings) == len(module.servers):
        report.line()
        cleaned = {key: redact_tools(tools, header_value) for key, tools in listings.items()}
        if cleaned != listings:
            report.step("WARN", "record", "the key appeared in a tool description and was replaced")
        path = modules.write_tools_fixture(folder, cleaned)
        report.step("PASS", "record", f"wrote {path.relative_to(folder).as_posix()}")
        try:
            modules.validate_module(folder)
        except modules.ModuleInvalid as exc:
            report.step("FAIL", "validation", str(exc))
        else:
            report.step("PASS", "validation", "the module passes with the recorded fixture")

    _speed(report)
    report.line()
    report.line(f"Result: {'FAIL' if report.failed else 'PASS'}")
    return not report.failed


def _needs_header(folder: Path) -> bool:
    try:
        module = modules.validate_module(folder, require_fixture=False)
    except modules.ModuleInvalid:
        return False
    return any(server.auth.kind == modules.AUTH_HEADER for server in module.servers)


def main(
    argv: list[str] | None = None,
    *,
    root: Path | None = None,
    post: PostFn | None = None,
    out: TextIO | None = None,
    ask: Callable[[str], str] = getpass.getpass,
) -> int:
    """Parse the command line and run :func:`check_module`.

    Args:
        argv: Arguments without the program name. Defaults to ``sys.argv``.
        root: The modules folder, for tests.
        post: The transport, for tests.
        out: Where the report goes, for tests.
        ask: Reads the key with hidden input when the environment has none.

    Returns:
        The exit status.
    """
    parser = argparse.ArgumentParser(
        description="Check an MCP connector module against its own server."
    )
    parser.add_argument("slug", help="the module folder under mcp_connectors/")
    parser.add_argument(
        "--record",
        action="store_true",
        help="write fixtures/tools_list.json from the servers' answers",
    )
    args = parser.parse_args(argv)
    stream = out or console()
    base = root or modules.MODULES_DIR
    folder = base / args.slug
    if not folder.is_dir() or folder.name != args.slug or args.slug in ("", ".", ".."):
        stream.write(f"There is no module folder named {args.slug!r} under {base}.\n")
        return EXIT_USAGE

    header_value: str | None = os.environ.get(HEADER_ENV) or None
    if header_value is None and _needs_header(folder):
        if not sys.stdin.isatty() and ask is getpass.getpass:
            stream.write(f"This module's server needs a key. Set {HEADER_ENV} to run unattended.\n")
            return EXIT_USAGE
        header_value = ask("Key for the module's server (hidden): ").strip() or None
        if header_value is None:
            stream.write("No key was given, so the check cannot connect.\n")
            return EXIT_USAGE

    ok = check_module(
        args.slug,
        root=base,
        post=post,
        header_value=header_value,
        record=args.record,
        out=stream,
    )
    return EXIT_PASS if ok else EXIT_FAIL


if __name__ == "__main__":
    sys.exit(main())
