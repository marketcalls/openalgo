"""The login suites' entry points: every case runs on a fresh world through the real sign-in routes.

``login`` is the hard gate: sign-in, sessions, the second factor, API keys,
broker login and device sign-in hold. ``login-performance`` measures what a
sign-in and an API key check cost.
"""

from __future__ import annotations

import json
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from evals.common.context import SuiteContext
from evals.common.results import CaseResult, Measurement, SuiteResult

HERE = Path(__file__).resolve().parent


def load_cases(name: str) -> list[dict[str, Any]]:
    """A case file of this folder: a JSON list of cases, each with an id, a group and a why."""
    cases = json.loads((HERE / name).read_text(encoding="utf-8"))
    for case in cases:
        missing = [key for key in ("id", "group", "why") if not case.get(key)]
        if missing:
            raise ValueError(f"{name}: case {case.get('id')!r} has no {', '.join(missing)}")
    return cases


def run_case(world: Any, case: Mapping[str, Any], checks: Mapping[str, Any]) -> CaseResult:
    """One case on a fresh world; a case that raises fails with what stopped it."""
    from evals.login.checks import Seen

    seen = Seen()
    started = time.monotonic()
    try:
        world.fresh()
        checks[str(case["id"])](world, case, seen)
    except Exception as exc:  # noqa: BLE001  # any error is the case's failure, reported with its type
        seen.misses.append(f"the case stopped: {type(exc).__name__}: {exc}")
    return CaseResult(
        id=str(case["id"]),
        passed=not seen.misses,
        why=str(case["why"]),
        group=str(case["group"]),
        misses=seen.misses,
        measurements=seen.measurements,
        evidence="; ".join(seen.notes)[:1500],
        issues=[int(number) for number in case.get("issues", [])],
        seconds=round(time.monotonic() - started, 2),
    )


def _run(ctx: SuiteContext, case_file: str) -> SuiteResult:
    from evals.common.world import prepare

    guard = prepare(ctx.root)
    from evals.login.checks import load_all
    from evals.login.world import build

    cases = [
        case for case in load_cases(case_file) if ctx.wants(case["id"], case.get("issues", ()))
    ]
    if not cases:
        return SuiteResult(
            ctx.suite, ctx.area, ctx.tier, skipped="nothing to run: no case matches the filter"
        )
    checks = load_all()
    unknown = [case["id"] for case in cases if case["id"] not in checks]
    if unknown:
        raise LookupError(f"cases with no check: {unknown}")
    from evals.login.fakes import SAVED_KEYS
    from evals.login.world import NEW_PASSWORD, PASSWORD

    for index, value in enumerate(
        (PASSWORD, NEW_PASSWORD, *(v for keys in SAVED_KEYS.values() for v in keys.values()))
    ):
        ctx.secret(f"login_fixed_{index}", value)
    world = build(ctx.root)
    results = []
    try:
        for case in cases:
            ctx.say(f"{case['id']}")
            results.append(run_case(world, case, checks))
            for index, value in enumerate(world.secrets_seen):
                ctx.secret(f"login_{case['id']}_{index}", value)
            world.secrets_seen.clear()
    finally:
        world.close()
    blocked = list(guard.blocked) if guard else []
    path = ctx.write_evidence("cases.json", [result.__dict__ for result in results])
    for result in results:
        result.evidence_path = path
    return SuiteResult(
        ctx.suite,
        ctx.area,
        ctx.tier,
        cases=results,
        metrics=[Measurement("outside_connections_refused", float(len(blocked)), "connections")],
        notes=[f"refused outside connections: {', '.join(sorted(set(blocked)))[:500]}"]
        if blocked
        else [],
    )


def run(ctx: SuiteContext) -> SuiteResult:
    """The ``login`` hard gate."""
    return _run(ctx, "cases.json")


def run_performance(ctx: SuiteContext) -> SuiteResult:
    """The ``login-performance`` budgets."""
    return _run(ctx, "performance.json")
