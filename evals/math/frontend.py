"""The ``math-frontend`` suite: the browser's own Black-76, payoff, formatting and live P&L arithmetic.

The ``frontend/src/evals/math/*.eval.ts`` files run under Vitest and only
measure, reading the same tables in ``data/`` the server cases read. This
runner judges each measurement with ``evals/thresholds/math-frontend.json``,
so the browser and the server are held to one reference by one rule.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass

from evals.common.context import SuiteContext
from evals.common.node import FRONTEND, NodeUnavailable, read_report, run_npx, vitest_cases
from evals.common.results import CaseResult, SuiteResult
from evals.common.world import prepare
from evals.math.cases import Check, Tolerances, load

BLACK76 = "option-pricing-input-wrong"
FORMULA = "formula"
UNITS = "unit-scale-confusion"
PNL = "pnl-engine-divergent"
NUMERIC = "numeric-edge-unguarded"
VITEST_TIMEOUT_S = 600
NODE_OPTIONS = "--no-experimental-webstorage"
NOT_INSTALLED = "the frontend dependencies are not installed; run npm ci in frontend/"


@dataclass(frozen=True)
class FrontendCase:
    id: str
    why: str
    bug_class: str
    issues: tuple[int, ...] = ()


def expected_cases() -> list[FrontendCase]:
    found = [
        FrontendCase(
            "frontend-norm-cdf",
            "The option chain's normal CDF (Hart) agrees with the 60-digit reference to double precision.",
            FORMULA,
        ),
        FrontendCase(
            "frontend-strategy-norm-cdf",
            "The Strategy Builder's normal CDF (Abramowitz-Stegun 7.1.26) is within its published error of 7.5e-8.",
            FORMULA,
        ),
        FrontendCase(
            "frontend-put-call-parity",
            "A call and a put on one forward imply one volatility in the browser.",
            BLACK76,
        ),
        FrontendCase(
            "frontend-iv-round-trip",
            "The browser's IV solver returns the volatility a reference price was made with.",
            BLACK76,
        ),
        FrontendCase(
            "frontend-templates-match-table",
            "Every single-expiry Strategy Builder template has the legs the reference table prices.",
            FORMULA,
        ),
        FrontendCase(
            "frontend-expiry-close-dated",
            "The Strategy Builder's days to expiry run to the 15:30 settlement cut-off for index and stock series in every window of the trading close, and read 0 after it.",
            NUMERIC,
            (2695,),
        ),
        FrontendCase(
            "frontend-indian-format",
            "Prices, percentages, strikes and compact OI read as Indian numbering writes them, at every grouping boundary.",
            FORMULA,
        ),
        FrontendCase(
            "frontend-tick-snap-paise",
            "The chart terminal snaps a price to the nearest multiple of a tick of a paisa or more.",
            UNITS,
        ),
        FrontendCase(
            "frontend-tick-snap-below-paise",
            "The chart terminal snaps a price to a currency tick below a paisa without falling back to 0.05.",
            UNITS,
        ),
        FrontendCase(
            "frontend-live-pnl-broker",
            "A live broker's partly closed position keeps its realized P&L when the positions page marks it live.",
            PNL,
            (1631, 2266),
        ),
        FrontendCase(
            "frontend-live-pnl-sandbox",
            "A sandbox position marked live is realized plus open P&L.",
            PNL,
            (1631, 2266),
        ),
    ]
    found += [
        FrontendCase(
            f"frontend-black76-{vector['id']}",
            f"Browser IV and Greeks for the {vector['family']} vector {vector['id']} match the reference.",
            BLACK76,
        )
        for vector in load("black76")["vectors"]
    ]
    found += [
        FrontendCase(
            f"frontend-template-{template['id']}",
            f"The {template['id']} payoff: breakevens, maximum profit and loss, and probability of profit.",
            FORMULA,
        )
        for template in load("strategy_templates")["templates"]
    ]
    return found


def _first_lines(messages: list[str]) -> list[str]:
    return [message.strip().splitlines()[0][:300] for message in messages if message.strip()]


def judge(case: FrontendCase, found: CaseResult | None, tolerances: Tolerances) -> CaseResult:
    """The vitest result's own failures plus every measurement held to its tolerance."""
    check = Check(case.id, tolerances)
    if found is None:
        check.misses.append("not in the vitest report")
    else:
        check.misses.extend(_first_lines(found.misses))
        for metric in found.measurements:
            if metric.expected is None:
                check.measurements.append(metric)
            else:
                check.near(metric.name, metric.value, metric.expected, metric.unit)
    return CaseResult(
        id=case.id,
        passed=found is not None and found.passed and not check.misses,
        why=case.why,
        group=case.bug_class,
        misses=check.misses,
        measurements=check.measurements,
        issues=list(case.issues),
        seconds=0.0 if found is None else found.seconds,
    )


def _vitest(ctx: SuiteContext) -> Mapping[str, CaseResult]:
    report = ctx.evidence_dir / "vitest.json"
    env = dict(os.environ)
    env["NODE_OPTIONS"] = f"{env.get('NODE_OPTIONS', '')} {NODE_OPTIONS}".strip()
    run_npx(
        [
            "vitest",
            "run",
            "--config",
            "vitest.evals.config.ts",
            "--reporter=json",
            f"--outputFile={report}",
        ],
        report=report,
        log=ctx.evidence_dir / "vitest.log",
        timeout_s=VITEST_TIMEOUT_S,
        env=env,
    )
    if not report.exists():
        return {}
    return {case.id: case for case in vitest_cases(read_report(report))}


def run(ctx: SuiteContext) -> SuiteResult:
    prepare(ctx.root)
    wanted = [case for case in expected_cases() if ctx.wants(case.id, case.issues)]
    if not wanted:
        return SuiteResult(ctx.suite, ctx.area, ctx.tier, cases=[])
    if not any((FRONTEND / "node_modules" / ".bin").glob("vitest*")):
        return SuiteResult(ctx.suite, ctx.area, ctx.tier, skipped=NOT_INSTALLED)
    try:
        found = _vitest(ctx)
    except NodeUnavailable as exc:
        return SuiteResult(ctx.suite, ctx.area, ctx.tier, skipped=str(exc))
    tolerances = Tolerances.of(ctx.suite)
    return SuiteResult(
        ctx.suite,
        ctx.area,
        ctx.tier,
        cases=[judge(case, found.get(case.id), tolerances) for case in wanted],
    )
