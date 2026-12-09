"""Placeholder: filled in by its own case source."""

from __future__ import annotations

from typing import TYPE_CHECKING

from evals.common.context import SuiteContext
from evals.common.results import CaseResult

if TYPE_CHECKING:
    from evals.security.suite import World


def cases(ctx: SuiteContext, world: World) -> list[CaseResult]:
    return []
