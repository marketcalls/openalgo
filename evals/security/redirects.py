"""No answer sends the browser to an address the request chose (an open redirect, #1852).

- A failed CSRF check and the admin rate limit answer with a redirect; it must
  stay on this site whatever ``Referer`` the request carries.
- Every GET route, signed in and signed out, sent a foreign ``Referer`` and the
  usual return-address parameters, never redirects there.
- Every ``redirect()`` in the tree whose target is computed is listed in
  ``redirects_allowed.json`` with why its target cannot come from the request.
"""

from __future__ import annotations

import ast
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from evals.common.context import SuiteContext
from evals.common.results import CaseResult
from evals.security.probes import Answer, send
from evals.security.routes import error_handler_source, observe

if TYPE_CHECKING:
    from flask.testing import FlaskClient

    from evals.security.app_world import AppWorld
    from evals.security.suite import World

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
ALLOWED_FILE = HERE / "redirects_allowed.json"
GROUP = "security-control-not-enforced"
ISSUES = [1852]
FOREIGN_HOST = "evil.example"
FOREIGN = f"https://{FOREIGN_HOST}/phish"
RETURN_PARAMETERS = (
    "next",
    "redirect",
    "redirect_uri",
    "redirect_url",
    "return_to",
    "returnUrl",
    "url",
    "continue",
    "callback",
    "target",
)
SWEEP_SECONDS = 5.0

CSRF_CASE = "redirects-csrf-failure-stays-on-site"
LIMIT_CASE = "redirects-admin-rate-limit-stays-on-site"
SWEEP_CASE = "redirects-no-route-follows-a-foreign-address"
SCAN_CASE = "redirects-every-computed-target-is-listed"


def leaves_site(answer: Answer, host: str = FOREIGN_HOST) -> bool:
    """Whether ``answer`` redirects to ``host``, the address the request named."""
    if not answer.location:
        return False
    target = answer.location.strip()
    if target.startswith("//"):
        target = "https:" + target
    return (urlsplit(target).hostname or "").lower().rstrip(".") == host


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


def _csrf_case(world: AppWorld) -> CaseResult:
    world.app.config["WTF_CSRF_ENABLED"] = True
    try:
        client = world.signed_in()
        response = client.post("/chartink/new", data={"name": "x"}, headers={"Referer": FOREIGN})
        answer = Answer(status=response.status_code, location=response.headers.get("Location", ""))
        response.close()
    finally:
        world.app.config["WTF_CSRF_ENABLED"] = False
    from flask_wtf.csrf import CSRFError

    handler = error_handler_source(world.app, None, CSRFError)
    misses = (
        [f"{handler} sent a form POST failing CSRF to {answer.location}, the Referer it carried"]
        if leaves_site(answer)
        else []
    )
    if not misses and answer.status == 200:
        misses.append("the form POST was not refused by the CSRF check")
    return _case(
        CSRF_CASE,
        "A form whose CSRF token failed is answered on this site, never at the Referer the request carried.",
        misses,
        f"POST /chartink/new with Referer {FOREIGN}: {answer.status} {answer.location}",
    )


def _exhaust_limit(client: FlaskClient, method: str, url: str, tries: int) -> Answer:
    answer = Answer(status=0)
    for _ in range(tries):
        response = client.open(
            url,
            method=method,
            headers={"Referer": FOREIGN},
            environ_base={"REMOTE_ADDR": "198.19.255.1"},
        )
        answer = Answer(status=response.status_code, location=response.headers.get("Location", ""))
        response.close()
        if answer.status == 429 or 300 <= answer.status < 400:
            break
    return answer


def _limit_case(world: AppWorld, admin: Mapping[str, Any]) -> CaseResult:
    from limiter import limiter

    was = limiter.enabled
    limiter.enabled = True
    try:
        answer = _exhaust_limit(
            world.signed_in(), str(admin["method"]), str(admin["url"]), int(admin["tries"])
        )
    finally:
        limiter.enabled = was
    handler = error_handler_source(world.app, str(admin["blueprint"]), 429)
    misses = (
        [
            f"{handler} sent an admin request over its rate limit to {answer.location}, the Referer it carried"
        ]
        if leaves_site(answer)
        else []
    )
    if not misses and not (answer.status == 429 or 300 <= answer.status < 400):
        misses.append(f"{admin['url']} was never rate limited in {admin['tries']} requests")
    return _case(
        LIMIT_CASE,
        "An admin page over its rate limit is answered on this site, never at the Referer the request carried.",
        misses,
        f"{admin['method']} {admin['url']} past its limit with Referer {FOREIGN}: {answer.status} {answer.location}",
    )


def _foreign_query() -> dict[str, str]:
    return dict.fromkeys(RETURN_PARAMETERS, FOREIGN)


def _sweep_case(ctx: SuiteContext, world: AppWorld) -> CaseResult:
    misses: list[str] = []
    seen = 0
    query = _foreign_query()
    try:
        for route in observe(world.app):
            if route.served_by.get("GET") != route.endpoint:
                continue
            for who, client in (("signed out", world.client()), ("signed in", world.signed_in())):
                answer = send(
                    client,
                    "GET",
                    route.url,
                    body=query,
                    headers={"Referer": FOREIGN},
                    seconds=SWEEP_SECONDS,
                )
                seen += 1
                if leaves_site(answer):
                    misses.append(
                        f"GET {route.url} ({route.source}, {who}) redirected to {answer.location}"
                    )
    finally:
        world.restore_owner()
    path = ctx.write_evidence("redirect-sweep.json", misses)
    return CaseResult(
        id=SWEEP_CASE,
        passed=not misses and seen > 0,
        why="No page sends the browser to an address a link or a Referer chose, so a link to this site cannot bounce a trader to a lookalike.",
        group=GROUP,
        misses=misses,
        evidence=f"{seen} GET requests with {len(RETURN_PARAMETERS)} return parameters and a Referer naming {FOREIGN_HOST}",
        evidence_path=path,
        issues=ISSUES,
    )


@dataclass(frozen=True, order=True)
class ComputedRedirect:
    path: str
    function: str
    target: str
    line: int

    @property
    def entry(self) -> str:
        return f"{self.path} {self.function} {self.target}"


class _Redirects(ast.NodeVisitor):
    def __init__(self, path: str) -> None:
        self.path = path
        self.scope: list[str] = []
        self.found: list[ComputedRedirect] = []

    def _enter(self, node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) -> None:
        self.scope.append(node.name)
        self.generic_visit(node)
        self.scope.pop()

    visit_FunctionDef = _enter
    visit_AsyncFunctionDef = _enter
    visit_ClassDef = _enter

    def visit_Call(self, node: ast.Call) -> None:
        name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
        if name == "redirect" and node.args and not _fixed_target(node.args[0]):
            target = ast.unparse(node.args[0])
            self.found.append(
                ComputedRedirect(self.path, ".".join(self.scope) or "<module>", target, node.lineno)
            )
        self.generic_visit(node)


def _fixed_target(node: ast.expr) -> bool:
    if isinstance(node, ast.Constant):
        return True
    return isinstance(node, ast.Call) and getattr(node.func, "id", None) == "url_for"


def computed_redirects(source: str, path: str) -> list[ComputedRedirect]:
    """Every ``redirect(x)`` in one file whose ``x`` is neither a literal nor ``url_for(...)``."""
    visitor = _Redirects(path)
    visitor.visit(ast.parse(source, filename=path))
    return visitor.found


def scan(folders: Sequence[str], files: Sequence[str], root: Path = REPO) -> list[ComputedRedirect]:
    paths = [root / name for name in files]
    for folder in folders:
        paths.extend(sorted((root / folder).rglob("*.py")))
    found: list[ComputedRedirect] = []
    for file in paths:
        found.extend(
            computed_redirects(file.read_text(encoding="utf-8"), file.relative_to(root).as_posix())
        )
    return sorted(found)


def scan_problems(found: Sequence[ComputedRedirect], allowed: Mapping[str, str]) -> list[str]:
    present = {item.entry for item in found}
    problems = [
        f"{item.path}:{item.line} {item.function} redirects to {item.target}"
        for item in found
        if item.entry not in allowed
    ]
    problems.extend(
        f"redirects_allowed.json lists {entry}, which no longer redirects there"
        for entry in sorted(set(allowed) - present)
    )
    return problems


def _scan_case(allowed: Mapping[str, Any]) -> CaseResult:
    found = scan(allowed["scan_folders"], allowed["scan_files"])
    return _case(
        SCAN_CASE,
        "A redirect whose target is computed names why that target cannot come from the request; one built from the Referer can.",
        scan_problems(found, allowed["targets"]),
        f"{len(found)} computed redirect targets in {', '.join([*allowed['scan_folders'], *allowed['scan_files']])}",
    )


def cases(ctx: SuiteContext, world: World) -> list[CaseResult]:
    allowed = json.loads(ALLOWED_FILE.read_text(encoding="utf-8"))
    found: list[CaseResult] = []
    if ctx.wants(SCAN_CASE, ISSUES):
        found.append(_scan_case(allowed))
    if ctx.wants(CSRF_CASE, ISSUES):
        found.append(_csrf_case(world.app()))
    if ctx.wants(LIMIT_CASE, ISSUES):
        found.append(_limit_case(world.app(), allowed["admin_limit"]))
    if ctx.wants(SWEEP_CASE, ISSUES):
        found.append(_sweep_case(ctx, world.app()))
    return found
