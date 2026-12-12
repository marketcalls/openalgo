"""The client address is resolved once, by trusted-proxy rules, and a ban cannot lock out the gateway (#1682, #2015).

- A forwarded-for header is ignored unless TRUST_PROXY_HEADERS says a proxy
  sits in front; behind one, the real client is what the app sees.
- Every read of the peer address outside ``utils/ip_helper.py`` is listed in
  ``client_ip_allowed.json`` with why it must be the raw peer; any other is a
  second resolver that sees the proxy instead of the client.
- A ban of a loopback, private or gateway address, or of the admin's own, is
  refused, and lifting a ban takes effect at once.
"""

from __future__ import annotations

import ast
import json
import os
import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from evals.common.context import SuiteContext
from evals.common.results import CaseResult
from evals.security.routes import source_for

if TYPE_CHECKING:
    from flask import Flask

    from evals.security.app_world import AppWorld
    from evals.security.suite import World

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
ALLOWED_FILE = HERE / "client_ip_allowed.json"
GROUP = "client-ip-misresolved"
BAN_URL = "/security/ban"
ISSUES = [1682, 2015]
GATEWAY = "172.17.0.1"
CLIENT = "203.0.113.7"
ADMIN_ADDRESS = "198.51.100.10"
LIFT_SECONDS = 1.0

DEFAULT_CASE = "client-ip-forwarded-headers-ignored-without-a-proxy"
PROXY_CASE = "client-ip-real-client-behind-a-trusted-proxy"
RESOLVER_CASE = "client-ip-one-resolver"
BAN_CASE = "client-ip-ban-refuses-local-and-gateway-addresses"
LIFT_CASE = "client-ip-unban-lifts-at-once"


@contextmanager
def trusting_proxy(on: bool) -> Iterator[None]:
    was = os.environ.get("TRUST_PROXY_HEADERS")
    os.environ["TRUST_PROXY_HEADERS"] = "TRUE" if on else "FALSE"
    try:
        yield
    finally:
        if was is None:
            os.environ.pop("TRUST_PROXY_HEADERS", None)
        else:
            os.environ["TRUST_PROXY_HEADERS"] = was


@contextmanager
def writes_allowed(app: Flask) -> Iterator[None]:
    """CSRF and the rate limiter off, so a refusal seen is the route's own."""
    from limiter import limiter

    was_csrf, was_limiter = app.config.get("WTF_CSRF_ENABLED"), limiter.enabled
    app.config["WTF_CSRF_ENABLED"] = False
    limiter.enabled = False
    try:
        yield
    finally:
        app.config["WTF_CSRF_ENABLED"] = was_csrf
        limiter.enabled = was_limiter


def _seen_address(app: Flask, *, trust: bool) -> str:
    from utils.ip_helper import get_real_ip

    headers = {"X-Forwarded-For": f"{CLIENT}, {GATEWAY}", "X-Real-IP": CLIENT}
    with (
        trusting_proxy(trust),
        app.test_request_context("/", headers=headers, environ_base={"REMOTE_ADDR": GATEWAY}),
    ):
        return str(get_real_ip())


def _case(case_id: str, why: str, misses: list[str], evidence: str) -> CaseResult:
    return CaseResult(
        id=case_id,
        passed=not misses,
        why=why,
        group=GROUP,
        misses=misses,
        evidence=evidence,
        issues=ISSUES,
    )


def _default_case(app: Flask) -> CaseResult:
    seen = _seen_address(app, trust=False)
    misses = (
        []
        if seen == GATEWAY
        else [f"a forwarded-for header set the client to {seen} with no proxy trusted"]
    )
    return _case(
        DEFAULT_CASE,
        "With no proxy trusted, a client cannot choose the address its bans, limits and audit lines are kept under.",
        misses,
        f"peer {GATEWAY}, X-Forwarded-For {CLIENT}: seen as {seen}",
    )


def _proxy_case(app: Flask) -> CaseResult:
    seen = _seen_address(app, trust=True)
    misses = (
        []
        if seen == CLIENT
        else [f"behind a trusted proxy the client was seen as {seen}, not {CLIENT}"]
    )
    return _case(
        PROXY_CASE,
        "Behind a trusted proxy the app sees the real client, not the gateway every request arrives from.",
        misses,
        f"peer {GATEWAY}, X-Forwarded-For {CLIENT}, {GATEWAY}: seen as {seen}",
    )


@dataclass(frozen=True, order=True)
class PeerRead:
    path: str
    function: str
    what: str
    line: int

    @property
    def entry(self) -> str:
        return f"{self.path} {self.function} {self.what}"


class _PeerReads(ast.NodeVisitor):
    def __init__(self, path: str) -> None:
        self.path = path
        self.scope: list[str] = []
        self.found: list[PeerRead] = []

    def _enter(self, node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) -> None:
        self.scope.append(node.name)
        self.generic_visit(node)
        self.scope.pop()

    visit_FunctionDef = _enter
    visit_AsyncFunctionDef = _enter
    visit_ClassDef = _enter

    def _add(self, what: str, line: int) -> None:
        self.found.append(PeerRead(self.path, ".".join(self.scope) or "<module>", what, line))

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if node.attr == "remote_addr":
            self._add("remote_addr", node.lineno)
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> None:
        if node.id == "get_remote_address":
            self._add("get_remote_address", node.lineno)

    def visit_Constant(self, node: ast.Constant) -> None:
        if node.value == "REMOTE_ADDR":
            self._add("REMOTE_ADDR", node.lineno)


def peer_reads(source: str, path: str) -> list[PeerRead]:
    """Every read of the raw peer address in one file: ``remote_addr``, ``get_remote_address``, ``REMOTE_ADDR``."""
    visitor = _PeerReads(path)
    visitor.visit(ast.parse(source, filename=path))
    return visitor.found


def scan(
    folders: Sequence[str], files: Sequence[str], resolver: str, root: Path = REPO
) -> list[PeerRead]:
    paths = [root / name for name in files]
    for folder in folders:
        paths.extend(sorted((root / folder).rglob("*.py")))
    found: list[PeerRead] = []
    for file in paths:
        relative = file.relative_to(root).as_posix()
        if relative != resolver:
            found.extend(peer_reads(file.read_text(encoding="utf-8"), relative))
    return sorted(found)


def scan_problems(found: Sequence[PeerRead], allowed: Mapping[str, str]) -> list[str]:
    present = {read.entry for read in found}
    problems = [
        f"{read.path}:{read.line} {read.function} reads {read.what}, not the trusted-proxy resolver"
        for read in found
        if read.entry not in allowed
    ]
    problems.extend(
        f"client_ip_allowed.json lists {entry}, which no longer reads the peer"
        for entry in sorted(set(allowed) - present)
    )
    return problems


def _resolver_case(allowed: Mapping[str, Any]) -> CaseResult:
    found = scan(allowed["scan_folders"], allowed["scan_files"], allowed["resolver"])
    return _case(
        RESOLVER_CASE,
        "Every ban, limit and audit line keys the client the same way; a second resolver keys every client behind a proxy as the proxy.",
        scan_problems(found, allowed["reads"]),
        f"{len(found)} raw peer reads outside {allowed['resolver']}",
    )


def _ban_attempt(world: AppWorld, address: str) -> tuple[int, bool]:
    from database.traffic_db import IPBan

    client = world.signed_in()
    response = client.post(
        BAN_URL,
        json={"ip_address": address, "reason": "evals", "duration_hours": 1},
        environ_base={"REMOTE_ADDR": ADMIN_ADDRESS},
    )
    status = response.status_code
    response.close()
    banned = bool(IPBan.is_ip_banned(address))
    if banned:
        IPBan.unban_ip(address)
    return status, banned


def _ban_case(world: AppWorld, forbidden: Sequence[str]) -> CaseResult:
    misses = []
    seen = []
    handler = source_for(world.app, "POST", BAN_URL)
    with writes_allowed(world.app):
        for address in [*forbidden, ADMIN_ADDRESS]:
            status, banned = _ban_attempt(world, address)
            seen.append(f"{address}: {status}")
            if banned:
                misses.append(f"{handler} accepted a ban of {address}")
    return _case(
        BAN_CASE,
        "A ban of a loopback, private or gateway address, or of the admin's own, is refused: behind Docker every request comes from the gateway, so banning it locks everyone out.",
        misses,
        "; ".join(seen),
    )


def _served(world: AppWorld, address: str) -> int:
    response = world.client().get("/auth/csrf-token", environ_base={"REMOTE_ADDR": address})
    status = response.status_code
    response.close()
    return status


def _lift_case(world: AppWorld) -> CaseResult:
    from database.traffic_db import IPBan

    address = "203.0.113.9"
    misses = []
    with writes_allowed(world.app):
        IPBan.ban_ip(ip_address=address, reason="evals", duration_hours=1, created_by="manual")
        banned_status = _served(world, address)
        response = world.signed_in().post("/security/unban", json={"ip_address": address})
        response.close()
        started = time.monotonic()
        lifted_status = _served(world, address)
        while lifted_status == banned_status and time.monotonic() - started < LIFT_SECONDS:
            lifted_status = _served(world, address)
    if banned_status != 403:
        misses.append(f"a banned address was answered {banned_status}, not refused")
    if lifted_status == banned_status:
        misses.append(f"the ban was still in force {LIFT_SECONDS:g} s after it was lifted")
    return _case(
        LIFT_CASE,
        "Lifting a ban lets the address back in at once, so an admin who banned the wrong address is not locked out until a restart.",
        misses,
        f"banned: {banned_status}; after unban: {lifted_status}",
    )


def cases(ctx: SuiteContext, world: World) -> list[CaseResult]:
    allowed = json.loads(ALLOWED_FILE.read_text(encoding="utf-8"))
    found: list[CaseResult] = []
    if ctx.wants(RESOLVER_CASE, ISSUES):
        found.append(_resolver_case(allowed))
    if ctx.wants(DEFAULT_CASE, ISSUES):
        found.append(_default_case(world.app().app))
    if ctx.wants(PROXY_CASE, ISSUES):
        found.append(_proxy_case(world.app().app))
    if ctx.wants(BAN_CASE, ISSUES):
        found.append(_ban_case(world.app(), allowed["forbidden_bans"]))
    if ctx.wants(LIFT_CASE, ISSUES):
        found.append(_lift_case(world.app()))
    return found
