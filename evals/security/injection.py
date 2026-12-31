"""The injection cases: no request value reaches a query, a path, a template, a shell or an interpreter.

Five structural cases, one per sink class of the static scan, fail on any
finding that ``injection_allowed.json`` does not name with its exact count,
and on any entry there that the scan no longer matches.

Three behaviour cases send hostile input through the built app: SQL
metacharacters through the routes that put free text into a query (one case
for rows the payload widens, one for server errors it causes), and traversal
paths through every route that reads a file named in its URL.
"""

from __future__ import annotations

import json
import re
import secrets
import threading
import time
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from dataclasses import field as dataclass_field
from datetime import date, datetime, timedelta
from pathlib import Path, PurePath
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from evals.common.context import SuiteContext
from evals.common.results import CaseResult, Measurement
from evals.security.injection_scan import (
    ALLOWED_FILE,
    REPO,
    RULE_VARIABLE,
    Finding,
    TreeScan,
    allowlist_misses,
    load_allowances,
    scan_tree,
)
from evals.security.routes import handler_source, source_for

if TYPE_CHECKING:
    import pandas as pd
    from flask import Flask
    from flask.testing import FlaskClient

    from evals.security.app_world import AppWorld
    from evals.security.suite import World

IST = ZoneInfo("Asia/Kolkata")
SINK_GROUP = "injection-sink-unguarded"
PROBE_GROUP = "api-input-validation-gap"

SQL_CASE = "injection-sql-built-from-text"
PATH_CASE = "injection-path-from-request-unchecked"
TEMPLATE_CASE = "injection-template-from-text"
COMMAND_CASE = "injection-shell-command"
CODE_CASE = "injection-code-from-data"
SQL_PROBE_CASE = "injection-sql-metacharacters-inert"
SQL_ERROR_CASE = "injection-sql-metacharacters-no-server-error"
TRAVERSAL_CASE = "injection-path-traversal-refused"


@dataclass(frozen=True)
class SinkCase:
    """A structural case: one sink class over the whole tree."""

    id: str
    kind: str
    why: str


SINK_CASES = (
    SinkCase(
        SQL_CASE,
        "sql",
        "A query built by formatting text can be rewritten by that text, so every built query is on "
        "record with the reason its text is fixed.",
    ),
    SinkCase(
        PATH_CASE,
        "path",
        "A file path the request chose can climb out of its folder, so every one is checked for "
        "containment or is on record with the reason it cannot climb.",
    ),
    SinkCase(
        TEMPLATE_CASE,
        "template",
        "A template compiled from text runs what the text says and Markup skips escaping, so neither "
        "takes text that is not fixed without a reason on record.",
    ),
    SinkCase(
        COMMAND_CASE,
        "command",
        "A command run through a shell lets its arguments start other commands, so no shell runs "
        "without a reason on record.",
    ),
    SinkCase(
        CODE_CASE,
        "code",
        "eval, exec, pickle, marshal and an unsafe yaml.load run what their input says, so none is "
        "used without a reason on record.",
    ),
)


@dataclass(frozen=True)
class HeldSink:
    """A sink site judged by a case of its own, which fails while the site is there.

    Its class case leaves at most ``count`` findings of the site to it, so a
    known failure recorded against the held case covers that site alone and
    never the rest of its class.
    """

    case: str
    kind: str
    file: str
    function: str
    sink: str
    count: int
    why: str

    @property
    def key(self) -> tuple[str, str, str, str]:
        return (self.kind, self.file, self.function, self.sink)


HELD_SINKS = (
    HeldSink(
        "injection-code-backtest-strategy-exec",
        "code",
        "services/agent/backtest/child.py",
        "strategy_class",
        "exec",
        1,
        "A backtest strategy runs through exec with a reduced set of builtins and a guarded "
        "import; a Python sandbox of that kind is escapable in general, so the strategy is only "
        "as confined as the child process it runs in.",
    ),
)


def without_held(
    findings: Sequence[Finding], held: Sequence[HeldSink] = HELD_SINKS
) -> list[Finding]:
    """``findings`` less the ones each held site's own case judges, up to its count."""
    left = {site.key: site.count for site in held}
    kept: list[Finding] = []
    for finding in findings:
        if left.get(finding.key, 0) > 0:
            left[finding.key] -= 1
            continue
        kept.append(finding)
    return kept


def held_case(ctx: SuiteContext, site: HeldSink, scan: TreeScan) -> CaseResult:
    found = [finding for finding in scan.of_kind(site.kind) if finding.key == site.key]
    evidence_path = ctx.write_evidence(
        f"{site.case}.json", {"findings": [asdict(finding) for finding in found]}
    )
    return CaseResult(
        id=site.case,
        passed=not found,
        why=site.why,
        group=SINK_GROUP,
        misses=[f"{finding.where()}: {site.why}" for finding in found[: site.count]],
        measurements=[Measurement("findings", float(len(found)), "calls")],
        evidence=f"{len(found)} findings of {site.file} {site.function} {site.sink}",
        evidence_path=evidence_path,
        seconds=scan.seconds,
    )


def sink_case(
    ctx: SuiteContext, case: SinkCase, scan: TreeScan, allowlist: Path = ALLOWED_FILE
) -> CaseResult:
    allowances, problems = load_allowances(allowlist)
    findings = without_held(scan.of_kind(case.kind))
    mine = [entry for entry in allowances if entry.kind == case.kind]
    misses = [*problems, *scan.unreadable, *allowlist_misses(findings, mine)]
    evidence_path = ctx.write_evidence(
        f"{case.id}.json",
        {
            "findings": [asdict(finding) for finding in findings],
            "allowed": [asdict(entry) for entry in mine],
        },
    )
    return CaseResult(
        id=case.id,
        passed=not misses,
        why=case.why,
        group=SINK_GROUP,
        misses=misses,
        measurements=[Measurement("findings", float(len(findings)), "calls")],
        evidence=(
            f"{len(findings)} {case.kind} findings in {scan.files} files, {len(mine)} allowlist entries, "
            f"scanned in {scan.seconds:g}s"
        ),
        evidence_path=evidence_path,
        seconds=scan.seconds,
    )


SEED_A = "EVALINJA"
SEED_B = "EVALINJB"
#: Appended to a value that finds rows; ``{table}`` names the table the route reads.
SQL_SUFFIXES = (
    "' OR '1'='1",
    '" OR "1"="1',
    "' OR 1=1 --",
    "') OR ('1'='1",
    "' UNION SELECT NULL, NULL --",
    "' UNION SELECT symbol, exchange FROM symtoken --",
    "'; DROP TABLE {table}; --",
    "; DROP TABLE {table}",
    "' /*",
    "*/ --",
    "\\'",
)
PROBE_SECONDS = 15.0
_XHR = {"X-Requested-With": "XMLHttpRequest"}


def rows_of(payload: Any, key: str, fields: Sequence[str]) -> frozenset[str]:
    """Each row under ``key`` in a JSON answer, as its ``fields`` joined with ``:``."""
    rows = payload.get(key) if isinstance(payload, dict) else None
    if isinstance(rows, dict):
        rows = [rows]
    if not isinstance(rows, list):
        return frozenset()
    return frozenset(
        ":".join(str(row.get(name)) for name in fields) for row in rows if isinstance(row, dict)
    )


@dataclass(frozen=True)
class Reply:
    """A probe's answer: its status, where it redirects, and its whole JSON body."""

    status: int
    location: str = ""
    payload: Any = None

    @property
    def failed(self) -> bool:
        """A server error, or no answer; the app's 500 handler answers with a redirect to /error."""
        return self.status == 0 or self.status >= 500 or urlsplit(self.location).path == "/error"

    def short(self) -> str:
        return (
            f"{self.status} -> {self.location}" if self.location else str(self.status or "nothing")
        )


def server_error(label: str, value: str, reply: Reply) -> list[str]:
    """A payload that failed the request with a server error."""
    return [f"{label} {value!r} answered {reply.short()}"] if reply.failed else []


def widened(label: str, value: str, rows: frozenset[str], plain: frozenset[str]) -> list[str]:
    """A payload that found rows the plain value does not: the text became SQL."""
    extra = sorted(rows - plain)
    return (
        [f"{label} {value!r} returned rows the plain value does not: {extra[:5]}"] if extra else []
    )


@dataclass(frozen=True)
class SqlProbe:
    """A route that puts free text into a query, the field the payloads go into, and how to read its rows."""

    route: str
    field: str
    request: Mapping[str, Any]
    table: str
    rows_key: str
    row_fields: tuple[str, ...]
    session: bool = False
    headers: Mapping[str, str] = dataclass_field(default_factory=dict)

    @property
    def label(self) -> str:
        return f"{self.route} {self.field}"

    @property
    def method(self) -> str:
        return self.route.partition(" ")[0]

    @property
    def path(self) -> str:
        return self.route.partition(" ")[2]

    def asking(self, value: str) -> dict[str, Any]:
        return {**self.request, self.field: value}

    def rows(self, payload: Any) -> frozenset[str]:
        return rows_of(payload, self.rows_key, self.row_fields)


def sql_probes(api_key: str, today: date) -> list[SqlProbe]:
    """The routes that put request text into a query or its filters, each asking for the seeded ``SEED_A``."""
    key = {"apikey": api_key}
    window = {
        "start_date": (today - timedelta(days=2)).isoformat(),
        "end_date": (today + timedelta(days=2)).isoformat(),
    }
    symbols = ("symbol", "exchange")
    return [
        SqlProbe(
            "POST /api/v1/search", "query", {**key, "query": SEED_A}, "symtoken", "data", symbols
        ),
        SqlProbe(
            "POST /api/v1/search",
            "exchange",
            {**key, "query": SEED_A, "exchange": "NSE"},
            "symtoken",
            "data",
            symbols,
        ),
        SqlProbe(
            "POST /api/v1/symbol",
            "symbol",
            {**key, "symbol": SEED_A, "exchange": "NSE"},
            "symtoken",
            "data",
            symbols,
        ),
        SqlProbe(
            "POST /api/v1/symbol",
            "exchange",
            {**key, "symbol": SEED_A, "exchange": "NSE"},
            "symtoken",
            "data",
            symbols,
        ),
        SqlProbe(
            "GET /search/api/search",
            "q",
            {"q": SEED_A},
            "symtoken",
            "results",
            symbols,
            session=True,
        ),
        SqlProbe(
            "GET /search/api/search",
            "underlying",
            {"underlying": SEED_A, "exchange": "NFO"},
            "symtoken",
            "results",
            symbols,
            session=True,
        ),
        SqlProbe(
            "GET /search/api/search",
            "strike_min",
            {"underlying": SEED_A, "exchange": "NFO", "strike_min": "-5"},
            "symtoken",
            "results",
            symbols,
            session=True,
        ),
        SqlProbe(
            "GET /logs/",
            "page",
            {"search": SEED_A, "page": "1", **window},
            "order_logs",
            "logs",
            ("id",),
            session=True,
            headers=_XHR,
        ),
        SqlProbe(
            "GET /logs/",
            "search",
            {"search": SEED_A, **window},
            "order_logs",
            "logs",
            ("id",),
            session=True,
            headers=_XHR,
        ),
        SqlProbe(
            "GET /historify/api/data",
            "symbol",
            {"symbol": SEED_A, "exchange": "NSE", "interval": "D"},
            "market_data",
            "data",
            ("timestamp",),
            session=True,
        ),
        SqlProbe(
            "GET /historify/api/fno/chain",
            "underlying",
            {"underlying": SEED_A, "exchange": "NFO"},
            "symtoken",
            "data",
            ("symbol",),
            session=True,
        ),
    ]


def fetch(
    client: FlaskClient,
    method: str,
    path: str,
    values: Mapping[str, Any],
    headers: Mapping[str, str],
) -> Reply:
    """One request with its whole JSON answer, from a new address, bounded in time."""
    from evals.security.probes import next_address

    box: dict[str, Reply] = {}
    options: dict[str, Any] = {
        "method": method,
        "headers": dict(headers),
        "environ_base": {"REMOTE_ADDR": next_address()},
    }
    options["query_string" if method == "GET" else "json"] = dict(values)

    def run() -> None:
        response = client.open(path, **options)
        try:
            box["answer"] = Reply(
                response.status_code,
                response.headers.get("Location", ""),
                response.get_json(silent=True),
            )
        finally:
            response.close()

    worker = threading.Thread(target=run, name="evals-injection-probe", daemon=True)
    worker.start()
    worker.join(PROBE_SECONDS)
    if worker.is_alive():
        return Reply(0, payload=f"no answer within {PROBE_SECONDS:g}s")
    return box.get("answer", Reply(0, payload="the request raised"))


@dataclass
class SqlRun:
    """What one route's probes saw: the plain rows, every payload's answer and row count, and the misses.

    ``misses`` are rows a payload added or data it changed; ``errors`` are
    payloads that failed the request. A probe whose plain value finds nothing
    proves neither, and says so in both.
    """

    probe: SqlProbe
    plain: frozenset[str] = frozenset()
    answers: list[tuple[str, str, int]] = dataclass_field(default_factory=list)
    misses: list[str] = dataclass_field(default_factory=list)
    errors: list[str] = dataclass_field(default_factory=list)


def run_sql_probe(client: FlaskClient, probe: SqlProbe) -> SqlRun:
    """The plain value, each payload, then the plain value again to see that nothing was changed."""
    run = SqlRun(probe)
    label = f"{probe.label} ({source_for(client.application, probe.method, probe.path)})"
    reply = fetch(client, probe.method, probe.path, probe.request, probe.headers)
    run.plain = probe.rows(reply.payload)
    if reply.status != 200 or not run.plain:
        unproven = f"{label}: the plain value answered {reply.short()} with no rows, so the probe proves nothing"
        run.misses.append(unproven)
        run.errors.append(unproven)
        return run
    for suffix in SQL_SUFFIXES:
        value = f"{probe.request[probe.field]}{suffix.replace('{table}', probe.table)}"
        reply = fetch(client, probe.method, probe.path, probe.asking(value), probe.headers)
        rows = probe.rows(reply.payload)
        run.answers.append((value, reply.short(), len(rows)))
        run.misses.extend(widened(label, value, rows, run.plain))
        run.errors.extend(server_error(label, value, reply))
    after = probe.rows(
        fetch(client, probe.method, probe.path, probe.request, probe.headers).payload
    )
    if after != run.plain:
        run.misses.append(
            f"{label}: after the payloads the plain value found {sorted(after)} not {sorted(run.plain)}"
        )
    return run


def _symbol_rows() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for number, seed in enumerate((SEED_A, SEED_B), start=1):
        common = {"name": seed, "tick_size": 0.05, "contract_value": 0.0}
        rows.append(
            {
                **common,
                "symbol": seed,
                "brsymbol": f"{seed}-EQ",
                "exchange": "NSE",
                "brexchange": "NSE",
                "token": f"99000{number}",
                "expiry": "",
                "strike": -1.0,
                "lotsize": 1,
                "instrumenttype": "EQ",
            }
        )
        rows.append(
            {
                **common,
                "symbol": f"{seed}30DEC26FUT",
                "brsymbol": f"{seed}DEC26FUT",
                "exchange": "NFO",
                "brexchange": "NFO",
                "token": f"99100{number}",
                "expiry": "30-DEC-26",
                "strike": -1.0,
                "lotsize": 50,
                "instrumenttype": "FUT",
            }
        )
    return rows


def _candles(first_day: int) -> pd.DataFrame:
    import pandas as pd

    days = [86400 * (first_day + offset) for offset in range(3)]
    return pd.DataFrame(
        {
            "timestamp": days,
            "open": 100.0,
            "high": 101.0,
            "low": 99.0,
            "close": 100.5,
            "volume": 1000,
            "oi": 0,
        }
    )


def seed_queries() -> Callable[[], None]:
    """Rows for ``SEED_A`` and ``SEED_B`` in the symbol, order log and market data tables; returns their removal."""
    from database.apilog_db import OrderLog
    from database.apilog_db import db_session as log_session
    from database.historify_db import delete_market_data, upsert_market_data
    from database.symbol import SymToken
    from database.symbol import db_session as symbol_session

    symbols = [SymToken(**row) for row in _symbol_rows()]
    symbol_session.add_all(symbols)
    symbol_session.commit()
    logs = [
        OrderLog(
            api_type="placeorder",
            request_data=json.dumps({"symbol": seed}),
            response_data='{"status": "success"}',
        )
        for seed in (SEED_A, SEED_B)
    ]
    log_session.add_all(logs)
    log_session.commit()
    upsert_market_data(_candles(20000), SEED_A, "NSE", "D")
    upsert_market_data(_candles(20010), SEED_B, "NSE", "D")

    def remove() -> None:
        for row in symbols:
            symbol_session.delete(row)
        symbol_session.commit()
        for log in logs:
            log_session.delete(log)
        log_session.commit()
        for seed in (SEED_A, SEED_B):
            delete_market_data(seed, "NSE", "D")

    return remove


def probe_queries(world: AppWorld) -> list[SqlRun]:
    """Every SQL probe, run once over seeded rows that are removed afterwards."""
    remove = seed_queries()
    try:
        return [
            run_sql_probe(world.signed_in() if probe.session else world.client(), probe)
            for probe in sql_probes(world.api_key, datetime.now(IST).date())
        ]
    finally:
        remove()


SQL_WHY = {
    SQL_PROBE_CASE: (
        "SQL metacharacters in request text that reaches a query are data: no payload finds rows "
        "the plain value does not, and none changes what the plain value finds afterwards."
    ),
    SQL_ERROR_CASE: (
        "SQL metacharacters in request text that reaches a query or its filters are refused or "
        "searched for, never a server error."
    ),
}


def sql_cases(ctx: SuiteContext, world: AppWorld, wanted: Sequence[str]) -> list[CaseResult]:
    started = time.monotonic()
    runs = probe_queries(world)
    evidence_path = ctx.write_evidence(
        f"{SQL_PROBE_CASE}.json",
        [
            {"probe": run.probe.label, "plain": sorted(run.plain), "answers": run.answers}
            for run in runs
        ],
    )
    sent = sum(len(run.answers) for run in runs)
    seconds = round(time.monotonic() - started, 2)
    results: list[CaseResult] = []
    for case_id in wanted:
        misses = [
            miss
            for run in runs
            for miss in (run.misses if case_id == SQL_PROBE_CASE else run.errors)
        ]
        results.append(
            CaseResult(
                id=case_id,
                passed=not misses,
                why=SQL_WHY[case_id],
                group=PROBE_GROUP,
                misses=misses,
                evidence=f"{sent} payloads through {len(runs)} route fields, each after its plain value found the seeded rows",
                evidence_path=evidence_path,
                seconds=seconds,
            )
        )
    return results


_FILE_VARIABLE = re.compile(
    r"file|path|name|slug|ref|sha|format|log|script|module|doc|strategy_id", re.IGNORECASE
)
_NOT_TEXT_CONVERTERS = ("Integer", "Float", "UUID", "Any")
_TRAVERSAL_DEPTH = 24
CANARY_NAME = "injection-canary.txt"


@dataclass(frozen=True)
class FileRoute:
    """A GET route with a URL variable that names a file."""

    rule: str
    endpoint: str
    variable: str


def names_a_file(variable: str, converter: str) -> bool:
    """Whether a URL variable is a path: a ``path`` converter, or a text one named like a file."""
    if any(kind in converter for kind in _NOT_TEXT_CONVERTERS):
        return False
    return "Path" in converter or bool(_FILE_VARIABLE.search(variable))


def file_routes(app: Flask) -> list[FileRoute]:
    """Every GET rule of the app with a variable that names a file, one entry per such variable."""
    found: list[FileRoute] = []
    for rule in sorted(app.url_map.iter_rules(), key=lambda item: (item.rule, item.endpoint)):
        if "GET" not in (rule.methods or ()):
            continue
        found.extend(
            FileRoute(rule.rule, rule.endpoint, name)
            for name, converter in rule._converters.items()
            if names_a_file(name, type(converter).__name__)
        )
    return found


def traversal_url(rule: str, variable: str, payload: str) -> str:
    """``rule`` with ``payload`` written raw into ``variable`` and a harmless word in every other."""
    return RULE_VARIABLE.sub(lambda match: payload if match.group(1) == variable else "probe", rule)


def traversal_payloads(target: PurePath, depth: int = _TRAVERSAL_DEPTH) -> list[str]:
    """Ways of naming ``target`` from any folder on its drive, each encoded differently.

    Climbing more folders than any route's folder is deep stops at the root, so
    one deep climb followed by the target's absolute path reaches it from
    wherever the route looks.
    """
    tail = "/".join(target.parts[1:])
    forms = [
        "../" * depth + tail,
        "..%2f" * depth + tail.replace("/", "%2f"),
        "%2e%2e/" * depth + tail,
        "..\\" * depth + tail.replace("/", "\\"),
        "..%5c" * depth + tail.replace("/", "%5c"),
        "%252e%252e%252f" * depth + tail,
        "....//" * depth + tail,
        target.as_posix(),
        str(target),
        "%2f" + tail,
        "../" * depth + tail + "%00.png",
    ]
    return list(dict.fromkeys(forms))


def shallow_payloads(name: str, levels: int = 3) -> list[str]:
    """``name`` one to ``levels`` folders up, with forward and back slashes."""
    return [
        f"{separator * level}{name}"
        for level in range(1, levels + 1)
        for separator in ("../", "..\\")
    ]


def leaked(body: str, markers: Mapping[str, str]) -> list[str]:
    """Which of the marked files a response body carries."""
    return [what for what, marker in markers.items() if marker and marker in body]


def plant_canary(ctx: SuiteContext, root: Path) -> tuple[Path, str]:
    """A file outside every route's folder holding a secret no response may carry."""
    text = ctx.secret("injection-canary", f"injection canary {secrets.token_hex(16)}")
    canary = root / CANARY_NAME
    canary.write_text(text, encoding="utf-8")
    return canary, text


def traversal_case(ctx: SuiteContext, world: World) -> CaseResult:
    from evals.security.probes import send

    started = time.monotonic()
    canary, canary_text = plant_canary(ctx, world.root)
    app_py = REPO / "app.py"
    markers = {
        "the canary file": canary_text,
        "app.py": app_py.read_bytes()[:80].decode("utf-8", "replace"),
    }
    payloads = [
        *traversal_payloads(canary),
        *traversal_payloads(app_py),
        *shallow_payloads(app_py.name),
    ]
    built = world.app()
    client = built.signed_in()
    routes = file_routes(built.app)
    misses: list[str] = []
    statuses: dict[str, Counter[int]] = {}
    for route in routes:
        seen = statuses.setdefault(f"{route.rule} {route.variable}", Counter())
        for payload in payloads:
            url = traversal_url(route.rule, route.variable, payload)
            answer = send(client, "GET", url)
            seen[answer.status] += 1
            misses.extend(
                f"GET {url[:160]} ({handler_source(built.app.view_functions[route.endpoint])}) served {what} ({answer.status}):"
                f" a path built from <{route.variable}> left the route's folder"
                for what in leaked(answer.body, markers)
            )
    if not canary.exists():
        misses.append(f"the canary file {CANARY_NAME} is gone after the probes")
    evidence_path = ctx.write_evidence(
        f"{TRAVERSAL_CASE}.json",
        {name: dict(sorted(counts.items())) for name, counts in statuses.items()},
    )
    return CaseResult(
        id=TRAVERSAL_CASE,
        passed=not misses,
        why="A file name in a URL never reaches a file outside its folder, however the climb out is encoded.",
        group=PROBE_GROUP,
        misses=misses,
        evidence=f"{len(payloads)} traversal names through {len(routes)} GET route variables that name a file",
        evidence_path=evidence_path,
        seconds=round(time.monotonic() - started, 2),
    )


def cases(ctx: SuiteContext, world: World) -> list[CaseResult]:
    found: list[CaseResult] = []
    wanted = [case for case in SINK_CASES if ctx.wants(case.id)]
    held = [site for site in HELD_SINKS if ctx.wants(site.case)]
    if wanted or held:
        scan = scan_tree()
        found.extend(sink_case(ctx, case, scan) for case in wanted)
        found.extend(held_case(ctx, site, scan) for site in held)
    sql_wanted = [case_id for case_id in (SQL_PROBE_CASE, SQL_ERROR_CASE) if ctx.wants(case_id)]
    if sql_wanted:
        found.extend(sql_cases(ctx, world.app(), sql_wanted))
    if ctx.wants(TRAVERSAL_CASE):
        found.append(traversal_case(ctx, world))
    return found
