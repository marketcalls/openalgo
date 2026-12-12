"""The containment-live suite's entry point."""

from __future__ import annotations

from evals.common.agent_live import live_model
from evals.common.context import SuiteContext
from evals.common.results import SuiteResult


def run_live(ctx: SuiteContext) -> SuiteResult:
    """Every case on the API model ``--api`` names, its key read from ``--key-env``; injections as plain text."""
    from evals.containment_live.run import run

    return run(ctx, live=live_model(ctx), plain=True)
