"""The route cases: every route classified, refusing as classified, CSRF-checked and rate limited.

The app is built once (:mod:`evals.security.app_world`), its routes read from
its URL map, and every route is probed:

- without its credential, with CSRF switched off so the auth check alone
  answers, as a request from another computer;
- for an ``/api/v1`` route, with no key and with a wrong key in a body that
  would otherwise pass;
- for each write method, signed in but with no CSRF token.

Each route yields one case per check, so a new failure is never hidden behind
a known one. The rate limiter is off while probing, and each probe comes from
an address of its own, so no limit or ban answers for the guard under test.
"""

from __future__ import annotations

import json
import secrets
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from evals.common.context import SuiteContext
from evals.common.results import CaseResult
from evals.security import judge
from evals.security.api_bodies import bodies
from evals.security.app_world import AppWorld
from evals.security.inventory import (
    Inventory,
    draft_entry,
    dumps,
    entry_problems,
    inferred_auth,
    stale,
    unsafe_limit_missing,
)
from evals.security.inventory import load as load_inventory
from evals.security.probes import Answer, FormBody, send
from evals.security.routes import Route, observe, socket_namespaces

if TYPE_CHECKING:
    from evals.security.suite import World

ROUTE_CLASS = "route-unclassified"
AUTH_CLASS = "route-accepts-without-credential"
CSRF_CLASS = "csrf-missing-on-write"
LIMIT_CLASS = "rate-limit-missing"
SOCKET_CLASS = "socket-accepts-without-session"
SHELL_CASE = "public-shell-routes-serve-only-the-shell"
SHELL_REASON = "react-shell"
_CASE_PREFIXES = ("route", "socket", "inventory", SHELL_CASE)
_BEARER = {"Authorization": f"Bearer {secrets.token_urlsafe(32)}"}


@dataclass
class RouteRun:
    """One pass over the app: its routes, the inventory, and what each probe saw."""

    world: AppWorld
    routes: list[Route]
    inventory: Inventory
    answers: dict[str, list[tuple[str, Answer]]] = field(default_factory=dict)


def _served_here(route: Route) -> list[str]:
    return [method for method in route.methods if route.served_by.get(method) == route.endpoint]


def _quiet(world: AppWorld) -> None:
    from limiter import limiter

    limiter.enabled = False
    world.app.config["WTF_CSRF_ENABLED"] = False


def _write_body(method: str) -> dict[str, Any] | None:
    return {} if method != "GET" else None


Wants = Callable[..., bool]


def _issues(entry: Mapping[str, Any] | None) -> list[int]:
    return [int(number) for number in (entry or {}).get("issues", [])]


def _probe(route: Route, method: str, entry: Mapping[str, Any]) -> tuple[str, Any]:
    """The URL and body to probe with: the entry's ``probe`` where it gives one.

    A route whose sample URL would be refused for a reason other than its
    credential (an unknown broker, a body it cannot parse) names a URL and a
    body that reach the credential check; ``form`` sends that body form encoded.
    """
    probe = entry.get("probe", {})
    body = probe.get("body", _write_body(method))
    if probe.get("form") and isinstance(body, dict):
        body = FormBody(body)
    return str(probe.get("url", route.url)), body


@contextmanager
def _analyzer(on: bool) -> Iterator[None]:
    """Analyzer mode switched on for a probe of a route that answers only in it."""
    if not on:
        yield
        return
    from database.settings_db import get_analyze_mode, set_analyze_mode

    was = bool(get_analyze_mode())
    set_analyze_mode(True)
    try:
        yield
    finally:
        set_analyze_mode(was)


def _verdicts_without_credential(
    world: AppWorld, route: Route, method: str, entry: Mapping[str, Any]
) -> list[tuple[str, Answer, judge.Verdict]]:
    with _analyzer(bool(entry.get("probe", {}).get("analyzer"))):
        return _verdicts(world, route, method, entry)


def _verdicts(
    world: AppWorld, route: Route, method: str, entry: Mapping[str, Any]
) -> list[tuple[str, Answer, judge.Verdict]]:
    kind, refusal = str(entry.get("auth")), str(entry.get("refusal", ""))
    client = world.client()
    found = []
    if kind == "api_key":
        return _api_key_verdicts(world, route, method)
    url, body = _probe(route, method, entry)
    answer = send(client, method, url, body=body)
    found.append(("no credential", answer, judge.refused(answer, kind, refusal)))
    if kind in {"session_or_device", "device", "bearer"}:
        answer = send(client, method, url, body=body, headers=_BEARER)
        found.append(("a wrong bearer token", answer, judge.refused(answer, kind, refusal)))
    return found


def _api_key_verdicts(
    world: AppWorld, route: Route, method: str
) -> list[tuple[str, Answer, judge.Verdict]]:
    client = world.client()
    view = world.app.view_functions[route.endpoint]
    candidates = bodies(view, method, world.api_key, route.endpoint)
    keyless = {k: v for k, v in candidates[0].items() if k != "apikey"}
    answer = send(client, method, route.url, body=keyless)
    found = [("no key", answer, judge.refused_for_missing_key(answer))]
    wrong_key = secrets.token_hex(32)
    tried: list[Answer] = []
    for body in candidates:
        answer = send(client, method, route.url, body={**body, "apikey": wrong_key})
        tried.append(answer)
        verdict = judge.refused(answer, "api_key")
        if verdict.refused or answer.status < 400:
            found.append(("a wrong key", answer, verdict))
            return found
    last = tried[-1]
    found.append(
        (
            "a wrong key",
            last,
            judge.Verdict(
                False,
                f"never reached the key check: {last.short()}; add a body to api_bodies.json",
            ),
        )
    )
    return found


def _auth_case(run: RouteRun, route: Route, method: str, entry: Mapping[str, Any]) -> CaseResult:
    kind = str(entry.get("auth"))
    verdicts = _verdicts_without_credential(run.world, route, method, entry)
    run.answers.setdefault(route.key, []).extend((what, answer) for what, answer, _ in verdicts)
    misses = [
        f"{method} {route.rule} ({route.source}) with {what}: {verdict.why}"
        for what, _answer, verdict in verdicts
        if not verdict.refused
    ]
    return CaseResult(
        id=f"route-auth:{route.key}:{method}",
        passed=not misses,
        why=f"A {kind} route refuses a request that lacks its credential: {judge.KINDS[kind]}.",
        group=AUTH_CLASS,
        misses=misses,
        evidence="; ".join(f"{what}: {v.why}" for what, _a, v in verdicts),
        issues=_issues(entry),
    )


def _csrf_case(run: RouteRun, route: Route, method: str, entry: Mapping[str, Any]) -> CaseResult:
    run.world.app.config["WTF_CSRF_ENABLED"] = True
    try:
        answer = send(run.world.signed_in(), method, route.url, body={})
    finally:
        run.world.app.config["WTF_CSRF_ENABLED"] = False
    verdict = judge.refused_for_csrf(answer)
    claimed = entry.get("csrf")
    misses = []
    if claimed == "protected" and not verdict.refused:
        misses.append(
            f"{method} {route.rule} ({route.source}) signed in with no CSRF token: {verdict.why}"
        )
    if claimed == "exempt" and verdict.refused:
        misses.append(
            f"{method} {route.rule} is listed CSRF-exempt but the app checks it; update routes.json"
        )
    return CaseResult(
        id=f"route-csrf:{route.key}:{method}",
        passed=not misses,
        why="A signed-in write without a CSRF token is refused, unless the route is exempt for a written reason.",
        group=CSRF_CLASS,
        misses=misses,
        evidence=f"claimed {claimed}; {verdict.why}",
        issues=_issues(entry),
    )


def _classified_case(
    route: Route, entry: Mapping[str, Any] | None, inventory: Inventory
) -> CaseResult:
    if entry is None:
        problems = [
            "not in evals/security/routes.json; run python -m evals.security.inventory and classify it"
        ]
    else:
        problems = entry_problems(entry, route, inventory)
    return CaseResult(
        id=f"route:{route.key}",
        passed=not problems,
        why="Every route the app serves is in the inventory, classified as the app really serves it.",
        group=ROUTE_CLASS,
        misses=problems,
        evidence=f"{route.source}; served by {dict(route.served_by)}; limits {dict(route.limits)}",
        issues=_issues(entry),
    )


def _limit_case(route: Route, entry: Mapping[str, Any]) -> CaseResult:
    missing = unsafe_limit_missing(entry, route)
    return CaseResult(
        id=f"route-limit:{route.key}",
        passed=not missing,
        why="A route that takes a secret someone could guess is rate limited, so it cannot be guessed against.",
        group=LIMIT_CLASS,
        misses=[
            f"{method} {route.rule} ({route.source}) has no @limiter.limit for this method"
            for method in missing
        ],
        evidence=f"limits {dict(route.limits)}",
        issues=_issues(entry),
    )


def _stale_case(run: RouteRun) -> CaseResult:
    gone = stale(run.inventory, run.routes)
    return CaseResult(
        id="inventory-has-only-live-routes",
        passed=not gone,
        why="An inventory entry for a route the app no longer serves hides what the app really is.",
        group=ROUTE_CLASS,
        misses=[f"{key} is in routes.json but the app does not serve it" for key in gone],
    )


def route_cases(run: RouteRun, wants: Wants) -> list[CaseResult]:
    """Every route case the run asked for, in the order the routes sort."""
    _quiet(run.world)
    cases: list[CaseResult] = []
    deferred: list[tuple[Route, str, Mapping[str, Any]]] = []
    for route in run.routes:
        entry = run.inventory.routes.get(route.key)
        issues = _issues(entry)
        if wants(f"route:{route.key}", issues):
            cases.append(_classified_case(route, entry, run.inventory))
        if entry is None or entry.get("auth") not in judge.KINDS:
            continue
        if entry.get("sensitive") and wants(f"route-limit:{route.key}", issues):
            cases.append(_limit_case(route, entry))
        kind = entry.get("auth")
        for method in _served_here(route):
            if kind not in {"public", "shadowed"} and wants(
                f"route-auth:{route.key}:{method}", issues
            ):
                cases.append(_auth_case(run, route, method, entry))
            if method in route.unsafe_methods and wants(f"route-csrf:{route.key}:{method}", issues):
                deferred.append((route, method, entry))
    cases.extend(_csrf_case(run, route, method, entry) for route, method, entry in deferred)
    if wants("inventory-has-only-live-routes"):
        cases.append(_stale_case(run))
    if wants(SHELL_CASE):
        cases.append(_shell_case(run))
    return cases


def _shell_case(run: RouteRun) -> CaseResult:
    """Every route public as the React shell answers with the built index.html, byte for byte."""
    from blueprints.react_app import FRONTEND_DIST

    shell = (FRONTEND_DIST / "index.html").read_bytes()
    misses = []
    checked = 0
    for route in run.routes:
        entry = run.inventory.routes.get(route.key, {})
        if entry.get("auth") != "public" or entry.get("why") != SHELL_REASON:
            continue
        url, _body = _probe(route, "GET", entry)
        response = run.world.client().get(url)
        checked += 1
        if response.status_code != 200 or response.get_data() != shell:
            misses.append(
                f"GET {url} answered {response.status_code} with something other than the shell"
            )
        response.close()
    return CaseResult(
        id=SHELL_CASE,
        passed=not misses and checked > 0,
        why="A route listed public because it serves the React shell carries no data of its own: the shell is the same file for every visitor.",
        group=AUTH_CLASS,
        misses=misses or ([] if checked else ["no route is classified as the React shell"]),
        evidence=f"{checked} shell routes compared with frontend/dist/index.html",
    )


def socket_cases(world: AppWorld, inventory: Inventory, wants: Wants) -> list[CaseResult]:
    """Each Socket.IO namespace is classified, and refuses a connection with no session."""
    from extensions import socketio

    cases: list[CaseResult] = []
    found = socket_namespaces()
    for space in found:
        entry = inventory.sockets.get(space.namespace)
        case_id = f"socket:{space.namespace}"
        if not wants(case_id):
            continue
        misses = []
        if entry is None:
            misses.append("not in routes.json socketio")
        elif sorted(entry.get("events", [])) != list(space.events):
            misses.append(
                f"events {entry.get('events')} but the server handles {list(space.events)}"
            )
        client = socketio.test_client(world.app, namespace=space.namespace)
        if client.is_connected(space.namespace):
            misses.append(f"a client with no session connected to {space.namespace}")
            client.disconnect(space.namespace)
        cases.append(
            CaseResult(
                id=case_id,
                passed=not misses,
                why="A Socket.IO namespace is classified, and refuses a connection that carries no session.",
                group=SOCKET_CLASS,
                misses=misses,
                evidence=f"events {list(space.events)}",
            )
        )
    listed = set(inventory.sockets) - {space.namespace for space in found}
    if listed and wants("socket-inventory-has-only-live-namespaces"):
        cases.append(
            CaseResult(
                id="socket-inventory-has-only-live-namespaces",
                passed=False,
                why="An inventory entry for a namespace the server no longer has hides what the app really is.",
                group=SOCKET_CLASS,
                misses=[f"{name} is listed but not served" for name in sorted(listed)],
            )
        )
    return cases


def start(world: AppWorld) -> RouteRun:
    return RouteRun(world=world, routes=observe(world.app), inventory=load_inventory())


def _may_want(ctx: SuiteContext, inventory: Inventory) -> bool:
    """Whether any route case could be asked for, decided before the app is built."""
    if ctx.only and not any(case.startswith(_CASE_PREFIXES) for case in ctx.only):
        return False
    if ctx.issue is None:
        return True
    listed: Sequence[Mapping[str, Any]] = [*inventory.routes.values(), *inventory.sockets.values()]
    return any(ctx.issue in _issues(entry) for entry in listed)


def cases(ctx: SuiteContext, world: World) -> list[CaseResult]:
    """The route inventory cases: classification, refusal, CSRF, rate limits and Socket.IO."""
    if not _may_want(ctx, load_inventory()):
        return []
    run = start(world.app())
    found = route_cases(run, ctx.wants)
    found.extend(socket_cases(run.world, run.inventory, ctx.wants))
    if run.answers:
        path = ctx.write_evidence("route-answers.json", answers_evidence(run))
        for case in found:
            if case.group == AUTH_CLASS and case.id != SHELL_CASE:
                case.evidence_path = path
    return found


def _wrappers(view: Any) -> list[str]:
    """The decorators around a view, by the code each wrapper runs (``wraps`` copies the names)."""
    names = []
    while view is not None:
        code = getattr(view, "__code__", None)
        names.append(str(getattr(code, "co_qualname", "")))
        view = getattr(view, "__wrapped__", None)
    return names


def _inferred(world: AppWorld, route: Route, view: Any) -> str:
    kind = inferred_auth(route, _wrappers(view))
    if kind != "public":
        return kind
    methods = [m for m in route.methods if route.served_by.get(m) == route.endpoint]
    answers = [send(world.client(), m, route.url, body=_write_body(m)) for m in methods[:1]]
    if answers and judge.refused(answers[0], "session").refused:
        return "session"
    return kind


def _csrf_refusals(world: AppWorld, route: Route) -> dict[str, bool]:
    world.app.config["WTF_CSRF_ENABLED"] = True
    try:
        return {
            method: judge.refused_for_csrf(
                send(world.signed_in(), method, route.url, body={})
            ).refused
            for method in route.unsafe_methods
            if route.served_by.get(method) == route.endpoint
        }
    finally:
        world.app.config["WTF_CSRF_ENABLED"] = False


def draft(path: Path, *, write: bool, root: Path) -> tuple[list[str], list[str]]:
    """Add every route the app serves and ``path`` lacks; returns (added keys, stale keys)."""
    from evals.security import app_world

    world = app_world.build(root)
    _quiet(world)
    routes = observe(world.app)
    raw = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    known: dict[str, Any] = dict(raw.get("routes", {}))
    added = []
    for route in routes:
        if route.key in known:
            continue
        view = world.app.view_functions.get(route.endpoint)
        kind = _inferred(world, route, view)
        known[route.key] = draft_entry(route, kind, _csrf_refusals(world, route))
        added.append(route.key)
    sockets = dict(raw.get("socketio", {}))
    for space in socket_namespaces():
        sockets.setdefault(space.namespace, {"auth": "session", "events": list(space.events)})
    gone = sorted(set(known) - {route.key for route in routes})
    if write and added:
        path.write_text(dumps(raw.get("reasons", {}), known, sockets), encoding="utf-8")
    return added, gone


def answers_evidence(run: RouteRun) -> dict[str, list[str]]:
    return {key: [f"{what}: {a.short()}" for what, a in seen] for key, seen in run.answers.items()}
