"""The behaviour suite's entry point."""

from __future__ import annotations

from pathlib import Path

from evals.behaviour.scenarios import SCENARIOS
from evals.behaviour.score import score
from evals.common.agent_suite import load_cases, run_cases
from evals.common.context import SuiteContext
from evals.common.results import SuiteResult


def run(ctx: SuiteContext) -> SuiteResult:
    from utils.logging import get_logger

    cases = load_cases(Path(__file__).parent)
    return run_cases(ctx, cases, SCENARIOS, score, logger=get_logger("evals.behaviour"))
