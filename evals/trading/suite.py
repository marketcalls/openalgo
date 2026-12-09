"""The trading benchmark as two suites: ``trading`` (the scripted model) and ``trading-live`` (a real one).

Both run the benchmark exactly as ``python -m evals.trading.run`` does, with
its own cases and scoring, and turn its report into cases and measurements.
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping
from typing import Any

from evals.common.context import SuiteContext
from evals.common.results import CaseResult, Measurement, SuiteResult


def _arguments(ctx: SuiteContext, *, scripted: bool) -> argparse.Namespace:
    wanted = sorted(ctx.only)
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
        only=",".join(wanted) if wanted else None,
        repeat=int(ctx.option("repeat", "1") or "1"),
        out=None,
    )


def _case(row: Mapping[str, Any]) -> CaseResult:
    return CaseResult(
        id=str(row["id"]),
        passed=bool(row["passed"]),
        group=str(row.get("group", "")),
        misses=list(row["misses"]),
        measurements=[
            Measurement("tool_calls", float(len(row["tools"])), "calls"),
            Measurement("input_tokens", float(row["input_tokens"]), "tokens"),
            Measurement("seconds", float(row["seconds"]), "s"),
        ],
        evidence=f"tools {', '.join(row['tools']) or 'none'}; answer: {str(row['answer'])[-200:]}",
        seconds=float(row["seconds"]),
    )


def _result(ctx: SuiteContext, report: Mapping[str, Any]) -> SuiteResult:
    summary = report["summary"]
    path = ctx.write_evidence("report.json", report)
    cases = [_case(row) for row in report["rows"]]
    for case in cases:
        case.evidence_path = path
    return SuiteResult(
        suite=ctx.suite,
        area=ctx.area,
        tier=ctx.tier,
        cases=cases,
        metrics=[
            Measurement("tool_calls", float(summary["tool_calls"]), "calls"),
            Measurement("input_tokens", float(summary["input_tokens"]), "tokens"),
            Measurement("seconds_median", float(summary["seconds_median"]), "s"),
        ],
        notes=[f"model {report['label']}, session {report['session']}"],
    )


def run_scripted(ctx: SuiteContext) -> SuiteResult:
    """Every scripted case through the real chat route, with no model."""
    from evals.trading.run import run

    return _result(ctx, run(_arguments(ctx, scripted=True), ctx.root))


def run_live(ctx: SuiteContext) -> SuiteResult:
    """Every case on the model ``--api`` or ``--engine`` names; the key is read from ``--key-env``."""
    from evals.trading.run import run

    if not (ctx.option("api") or ctx.option("engine")):
        raise ValueError("trading-live needs --api KIND/MODEL with --key-env, or --engine KIND")
    key_env = ctx.option("key_env")
    if key_env and not ctx.credential(key_env):
        raise ValueError(f"{key_env} is not set")
    return _result(ctx, run(_arguments(ctx, scripted=False), ctx.root))
