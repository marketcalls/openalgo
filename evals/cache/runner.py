"""The one entry point of every cache suite: run the selected cases, each named by its function.

A case in a suite's case file names the function that checks it::

    {"id": "auth-cache-stale-fill", "run": "evals.cache.stale_fill:probe",
     "why": "...", "issues": [851], "bug_class": "stale-cache-after-change", ...}

The function takes the suite context and the case and returns a
:class:`Verdict`. The runner times it, turns an exception into a miss, writes
the verdict's evidence payload, and builds the :class:`CaseResult`, so a case
module holds only what it checks.
"""

from __future__ import annotations

import importlib
import time
import traceback
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from evals.common.context import SuiteContext
from evals.common.results import CaseResult, Measurement, SuiteResult
from utils.logging import get_logger

logger = get_logger(__name__)


@dataclass
class Verdict:
    """What one case saw: a miss per broken promise, its measurements and its evidence.

    ``payload`` is written as ``<case id>.json`` evidence when it is not None.
    """

    misses: list[str] = field(default_factory=list)
    measurements: list[Measurement] = field(default_factory=list)
    evidence: str = ""
    payload: Any = None
    skipped: str | None = None

    @property
    def passed(self) -> bool:
        return not self.misses and self.skipped is None

    def miss(self, text: str) -> None:
        self.misses.append(text)

    def expect(self, holds: bool, text: str) -> bool:
        """Record ``text`` as a miss unless ``holds``; returns ``holds``."""
        if not holds:
            self.misses.append(text)
        return holds

    def measure(self, name: str, value: float, unit: str) -> None:
        self.measurements.append(Measurement(name, float(value), unit))


CaseCheck = Callable[[SuiteContext, Mapping[str, Any]], Verdict]


def _check(case: Mapping[str, Any]) -> CaseCheck:
    module_name, _, function_name = str(case["run"]).partition(":")
    if not module_name.startswith("evals.cache.") or not function_name:
        raise ValueError(f"{case['id']}: run names evals.cache.<module>:<function>")
    check: CaseCheck = getattr(importlib.import_module(module_name), function_name)
    return check


def _where(error: BaseException) -> str:
    frames = traceback.extract_tb(error.__traceback__)[-4:]
    return " < ".join(f"{Path(f.filename).name}:{f.lineno} {f.name}" for f in reversed(frames))


def run_case(ctx: SuiteContext, case: Mapping[str, Any]) -> CaseResult:
    """One case's result; an exception in its check is a miss, never a crash of the suite."""
    started = time.monotonic()
    try:
        verdict = _check(case)(ctx, case)
    except Exception as error:
        logger.exception("Cache case %s raised", case["id"])
        verdict = Verdict(misses=[f"raised {type(error).__name__}: {error} ({_where(error)})"])
    result = CaseResult(
        id=str(case["id"]),
        passed=verdict.passed,
        why=str(case.get("why", "")),
        group=str(case.get("bug_class") or case.get("group") or ""),
        misses=list(verdict.misses),
        measurements=list(verdict.measurements),
        evidence=verdict.evidence[:2000],
        issues=[int(number) for number in case.get("issues", [])],
        seconds=round(time.monotonic() - started, 3),
        skipped=verdict.skipped,
    )
    if verdict.payload is not None:
        result.evidence_path = ctx.write_evidence(f"{result.id}.json", verdict.payload)
    return result


def run(ctx: SuiteContext) -> SuiteResult:
    """Every case the run selected from the suite's case file, in file order."""
    from evals.common.world import prepare

    prepare(ctx.root)
    cases = []
    for case in ctx.cases:
        ctx.say(f"{case['id']}")
        cases.append(run_case(ctx, case))
    return SuiteResult(ctx.suite, ctx.area, ctx.tier, cases=cases)
