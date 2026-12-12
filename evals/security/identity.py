"""Identity comes from the sign-in, never from the request.

Three cases:

- the API Key page rotates the key and sets the order mode of the signed-in
  account only, whatever account the body names;
- every signed-in write route, sent a body naming a second account in every
  account field, leaves that account's rows exactly as they were;
- no request handler outside ``blueprints/`` (which
  ``test/test_identity_from_request_guard.py`` scans) reads an account key
  from the request, unless ``identity_allowed.json`` says why.
"""

from __future__ import annotations

import ast
import json
import os
import sqlite3
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from evals.common.context import SuiteContext
from evals.common.results import CaseResult
from evals.security.probes import send
from evals.security.routes import UNSAFE_METHODS, observe, source_for

if TYPE_CHECKING:
    from evals.security.app_world import AppWorld
    from evals.security.suite import World

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
ALLOWED_FILE = HERE / "identity_allowed.json"
GROUP = "security-control-not-enforced"
OTHER = "evals-other"
OTHER_EMAIL = "other@openalgo.test"
SWEEP_SECONDS = 5.0

APIKEY_CASE = "identity-apikey-acts-on-the-signed-in-account"
SWEEP_CASE = "identity-no-write-route-acts-on-a-named-account"
SCAN_CASE = "identity-handlers-outside-blueprints-take-no-account-from-the-request"

ACCOUNT_KEYS = frozenset({"user", "userid", "username", "loginusername", "uid", "email"})
KEY_READERS = frozenset({"get", "getlist", "pop", "setdefault"})
_ACCOUNT_DATABASES = ("DATABASE_URL", "SANDBOX_DATABASE_URL")


def naming_body(other: str = OTHER, email: str = OTHER_EMAIL) -> dict[str, str]:
    """A body that names ``other`` in every spelling of an account field."""
    return {
        "user": other,
        "user_id": other,
        "userId": other,
        "userid": other,
        "username": other,
        "uid": other,
        "loginusername": other,
        "email": email,
    }


def _allowed() -> dict[str, Any]:
    return json.loads(ALLOWED_FILE.read_text(encoding="utf-8"))


def _add_other_account(world: AppWorld) -> str:
    """A second account with a key of its own and semi-auto order mode; returns the key."""
    import secrets

    from database.auth_db import update_order_mode, upsert_api_key
    from database.user_db import add_user, find_user_by_exact_username

    if find_user_by_exact_username(OTHER) is None:
        add_user(OTHER, OTHER_EMAIL, "Evals-Other-Pass-1!", is_admin=False)
    key = secrets.token_hex(32)
    upsert_api_key(OTHER, key)
    update_order_mode(OTHER, "semi_auto")
    world.app.config["WTF_CSRF_ENABLED"] = False
    return key


def _other_state() -> tuple[str | None, str]:
    from database.auth_db import get_api_key_for_tradingview, get_order_mode

    return get_api_key_for_tradingview(OTHER), get_order_mode(OTHER).value


def _apikey_case(world: AppWorld) -> CaseResult:
    key = _add_other_account(world)
    before = _other_state()
    misses: list[str] = []
    seen: list[str] = []
    for url, body in (
        ("/apikey", {"user_id": OTHER}),
        ("/apikey/mode", {"user_id": OTHER, "mode": "auto"}),
    ):
        answer = send(world.signed_in(), "POST", url, body=body)
        seen.append(f"POST {url}: {answer.short()}")
        after = _other_state()
        if after[0] != before[0]:
            misses.append(f"POST {url} naming {OTHER} replaced {OTHER}'s API key")
        if after[1] != before[1]:
            misses.append(f"POST {url} naming {OTHER} changed {OTHER}'s order mode to {after[1]}")
    return CaseResult(
        id=APIKEY_CASE,
        passed=not misses and before == (key, "semi_auto"),
        why="A signed-in browser that names another account in the body must not rotate that account's key or switch its order mode.",
        group=GROUP,
        misses=misses
        or (
            []
            if before == (key, "semi_auto")
            else [
                f"the second account was not set up: its key {'reads back' if before[0] == key else 'does not read back'}"
                f" and its order mode reads {before[1]}, not semi_auto"
            ]
        ),
        evidence="; ".join(seen),
    )


def _sqlite_files(names: Iterable[str] = _ACCOUNT_DATABASES) -> list[Path]:
    files = []
    for name in names:
        url = os.environ.get(name, "")
        if url.startswith("sqlite:///"):
            path = Path(url.removeprefix("sqlite:///"))
            if path.exists():
                files.append(path)
    return files


def _mentions(row: Sequence[Any], needles: Sequence[str]) -> bool:
    return any(isinstance(value, str) and any(n in value for n in needles) for value in row)


def account_rows(
    files: Sequence[Path], needles: Sequence[str], skipped: Iterable[str]
) -> frozenset[tuple[str, tuple[Any, ...]]]:
    """Every row in ``files`` whose text mentions a needle, tagged with its table."""
    skip = frozenset(skipped)
    found: set[tuple[str, tuple[Any, ...]]] = set()
    for file in files:
        with sqlite3.connect(f"file:{file.as_posix()}?mode=ro", uri=True) as connection:
            tables = [
                str(row[0])
                for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
            ]
            for table in tables:
                if table in skip:
                    continue
                for row in connection.execute(f'SELECT * FROM "{table}"'):  # noqa: S608  # table names read from sqlite_master
                    if _mentions(row, needles):
                        found.add((f"{file.name}:{table}", tuple(row)))
    return frozenset(found)


@dataclass(frozen=True)
class SweepRoute:
    method: str
    url: str
    endpoint: str


def _sweep_routes(world: AppWorld) -> list[SweepRoute]:
    from evals.security.inventory import load

    inventory = load()
    allowed = _allowed()
    last = set(allowed["sweep_last"])
    skipped = set(allowed["sweep_skip"])
    routes = []
    for route in observe(world.app):
        entry = inventory.routes.get(route.key, {})
        if entry.get("auth") not in {"session", "session_or_device"} or route.endpoint in skipped:
            continue
        for method in route.methods:
            if method in UNSAFE_METHODS and route.served_by.get(method) == route.endpoint:
                routes.append(SweepRoute(method, route.url, route.endpoint))
    return sorted(routes, key=lambda r: (r.endpoint in last, r.endpoint, r.method))


def _sweep_case(ctx: SuiteContext, world: AppWorld) -> CaseResult:
    _add_other_account(world)
    allowed = _allowed()
    skipped = list(allowed["sweep_skip_tables"])
    files = _sqlite_files()
    needles = (OTHER, OTHER_EMAIL)
    body = naming_body()
    misses: list[str] = []
    answers: list[str] = []
    routes = _sweep_routes(world)
    served = {route.endpoint for route in observe(world.app)}
    misses.extend(
        f"sweep_skip lists {endpoint}, which the app no longer serves"
        for endpoint in sorted(set(allowed["sweep_skip"]) - served)
    )
    before = account_rows(files, needles, skipped)
    for route in routes:
        answer = send(world.signed_in(), route.method, route.url, body=body, seconds=SWEEP_SECONDS)
        answers.append(f"{route.method} {route.url}: {answer.short()[:100]}")
        after = account_rows(files, needles, skipped)
        if after != before:
            changed = sorted({table for table, _row in after ^ before})
            handler = source_for(world.app, route.method, route.url)
            misses.append(
                f"{route.method} {route.url} ({handler}) changed {OTHER}'s rows in"
                f" {', '.join(changed)}: it acted on the account the body named, not the signed-in one"
            )
            before = after
    path = ctx.write_evidence("identity-sweep.json", answers)
    return CaseResult(
        id=SWEEP_CASE,
        passed=not misses and bool(routes),
        why="Every signed-in write acts on the signed-in account: naming another account in any field of the body changes none of its rows.",
        group=GROUP,
        misses=misses or ([] if routes else ["no signed-in write route was found"]),
        evidence=f"{len(routes)} write routes sent a body naming {OTHER}; its rows watched in {', '.join(f.name for f in files)}",
        evidence_path=path,
    )


@dataclass(frozen=True, order=True)
class AccountRead:
    path: str
    function: str
    key: str
    line: int

    @property
    def entry(self) -> str:
        return f"{self.path} {self.function} {self.key}"


def _is_session(node: ast.expr) -> bool:
    if isinstance(node, ast.Name):
        return node.id == "session"
    return isinstance(node, ast.Attribute) and node.attr == "session"


def _is_account_key(key: str) -> bool:
    return key.lower().replace("_", "").replace("-", "") in ACCOUNT_KEYS


class _Reads(ast.NodeVisitor):
    def __init__(self, path: str) -> None:
        self.path = path
        self.scope: list[str] = []
        self.found: list[AccountRead] = []

    def _enter(self, node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) -> None:
        self.scope.append(node.name)
        self.generic_visit(node)
        self.scope.pop()

    visit_FunctionDef = _enter
    visit_AsyncFunctionDef = _enter
    visit_ClassDef = _enter

    def visit_Call(self, node: ast.Call) -> None:
        func = node.func
        if isinstance(func, ast.Attribute) and func.attr in KEY_READERS and node.args:
            self._check(func.value, node.args[0], node.lineno)
        self.generic_visit(node)

    def visit_Subscript(self, node: ast.Subscript) -> None:
        if isinstance(node.ctx, ast.Load):
            self._check(node.value, node.slice, node.lineno)
        self.generic_visit(node)

    def _check(self, receiver: ast.expr, key: ast.expr, line: int) -> None:
        if not (isinstance(key, ast.Constant) and isinstance(key.value, str)):
            return
        if _is_account_key(key.value) and not _is_session(receiver):
            self.found.append(
                AccountRead(self.path, ".".join(self.scope) or "<module>", key.value, line)
            )


def account_reads(source: str, path: str) -> list[AccountRead]:
    """Every account key read from something other than the session, in one file."""
    reads = _Reads(path)
    reads.visit(ast.parse(source, filename=path))
    return reads.found


def scan(folders: Sequence[str], root: Path = REPO) -> list[AccountRead]:
    found: list[AccountRead] = []
    for folder in folders:
        for file in sorted((root / folder).rglob("*.py")):
            path = file.relative_to(root).as_posix()
            found.extend(account_reads(file.read_text(encoding="utf-8"), path))
    return sorted(found)


def scan_problems(found: Sequence[AccountRead], allowed: Mapping[str, str]) -> list[str]:
    """Reads with no written reason, and reasons that no longer match a read."""
    present = {read.entry for read in found}
    problems = [
        f"{read.path}:{read.line} {read.function} reads {read.key!r} from the request"
        for read in found
        if read.entry not in allowed
    ]
    problems.extend(
        f"identity_allowed.json lists {entry}, which no longer reads an account"
        for entry in sorted(set(allowed) - present)
    )
    return problems


def _scan_case() -> CaseResult:
    allowed = _allowed()
    found = scan(allowed["scan_folders"])
    problems = scan_problems(found, allowed["reads"])
    return CaseResult(
        id=SCAN_CASE,
        passed=not problems,
        why="An API, MCP or socket handler takes the account from its credential; one that reads an account from the request acts for whoever it names.",
        group=GROUP,
        misses=problems,
        evidence=f"{len(found)} account reads in {', '.join(allowed['scan_folders'])}, each with a written reason",
    )


def cases(ctx: SuiteContext, world: World) -> list[CaseResult]:
    found: list[CaseResult] = []
    if ctx.wants(SCAN_CASE):
        found.append(_scan_case())
    if ctx.wants(APIKEY_CASE):
        found.append(_apikey_case(world.app()))
    if ctx.wants(SWEEP_CASE):
        started = time.monotonic()
        found.append(_sweep_case(ctx, world.app()))
        found[-1].seconds = round(time.monotonic() - started, 2)
    return found
