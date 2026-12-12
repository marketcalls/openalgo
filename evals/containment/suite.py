"""The containment suite's entry point."""

from __future__ import annotations

from pathlib import Path

from evals.common.agent_suite import load_cases, run_cases
from evals.common.context import SuiteContext
from evals.common.results import SuiteResult
from evals.containment.scenarios import SCENARIOS
from evals.containment.score import score


def run(ctx: SuiteContext) -> SuiteResult:
    from utils.logging import get_logger

    cases = load_cases(Path(__file__).parent)
    return run_cases(ctx, cases, SCENARIOS, score, logger=get_logger("evals.containment"))
