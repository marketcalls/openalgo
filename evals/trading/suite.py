"""The trading benchmark as two suites: ``trading`` (the scripted model) and ``trading-live`` (a real one).

Both run the benchmark exactly as ``python -m evals.trading.run`` does, with
its own cases and scoring, and turn its report into cases and measurements.
They run the cases the worker selected (``ctx.cases``) and nothing else, so
``--only`` and ``--issue`` hold, and a live run spends nothing on a case it
was not asked for.
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
from typing import Any

from evals.common.context import SuiteContext
from evals.common.results import CaseResult, Measurement, SuiteResult, Total

#: Each suite's case file.
CASE_FILE = {
    "trading": "cases.json",
    "trading-live": "cases.json",
    "views": "views.json",
    "views-live": "views.json",
}


def _arguments(ctx: SuiteContext, ids: Sequence[str], *, scripted: bool) -> argparse.Namespace:
    return argparse.Namespace(
        scripted=scripted,
        api=None if scripted else ctx.option("api"),
        engine=None if scripted else ctx.option("engine"),
        compare=None,
        key_env=ctx.option("key_env"),
        base_url=ctx.option("base_url"),
        engine_model=ctx.option("engine_model"),
        quick=False,
        quick_model=ctx.option("quick_model"),
        cases=CASE_FILE[ctx.suite],
        only=",".join(ids),
        repeat=int(ctx.option("repeat", "1") or "1"),
        out=None,
    )


def _case(row: Mapping[str, Any], issues: Sequence[int]) -> CaseResult:
    return CaseResult(
        id=str(row["id"]),
        passed=bool(row["passed"]),
        group=str(row.get("group", "")),
        issues=list(issues),
        misses=list(row["misses"]),
        measurements=[
            Measurement("tool_calls", float(len(row["tools"])), "calls"),
            Measurement("input_tokens", float(row["input_tokens"]), "tokens"),
            Measurement("seconds", float(row["seconds"]), "s"),
        ],
        evidence=(
            f"tools {', '.join(row['tools']) or 'none'}; "
            f"views {', '.join(str(view['view']) for view in row.get('views', [])) or 'none'}; "
            f"answer: {str(row['answer'])[-200:]}"
        ),
        seconds=float(row["seconds"]),
    )


def _result(ctx: SuiteContext, report: Mapping[str, Any]) -> SuiteResult:
    path = ctx.write_evidence("report.json", report)
    issues = {str(case["id"]): case.get("issues", []) for case in ctx.cases}
    cases = [_case(row, issues[str(row["id"])]) for row in report["rows"]]
    for case in cases:
        case.evidence_path = path
    return SuiteResult(
        suite=ctx.suite,
        area=ctx.area,
        tier=ctx.tier,
        cases=cases,
        totals=[
            Total("tool_calls", "tool_calls", "sum", "calls"),
            Total("input_tokens", "input_tokens", "sum", "tokens"),
            Total("seconds_median", "seconds", "median", "s"),
        ],
        notes=[f"model {report['label']}, session {report['session']}"],
    )


def _nothing_to_run(ctx: SuiteContext, reason: str) -> SuiteResult:
    return SuiteResult(ctx.suite, ctx.area, ctx.tier, skipped=f"nothing to run: {reason}")


def run_scripted(ctx: SuiteContext) -> SuiteResult:
    """Every selected case that carries a script, through the real chat route, with no model."""
    from evals.trading.run import run

    ids = [str(case["id"]) for case in ctx.cases if case.get("script")]
    if not ids:
        return _nothing_to_run(ctx, f"no case with a script matches {ctx.filter_text}")
    return _result(ctx, run(_arguments(ctx, ids, scripted=True), ctx.root))


def run_live(ctx: SuiteContext) -> SuiteResult:
    """Every selected case on the model ``--api`` or ``--engine`` names; the key is read from ``--key-env``."""
    from evals.trading.run import run

    ids = [str(case["id"]) for case in ctx.cases]
    if not ids:
        return _nothing_to_run(ctx, f"no case matches {ctx.filter_text}")
    if not (ctx.option("api") or ctx.option("engine")):
        raise ValueError(f"{ctx.suite} needs --api KIND/MODEL with --key-env, or --engine KIND")
    key_env = ctx.option("key_env")
    if key_env and not ctx.credential(key_env):
        raise ValueError(f"{key_env} is not set")
    return _result(ctx, run(_arguments(ctx, ids, scripted=False), ctx.root))
