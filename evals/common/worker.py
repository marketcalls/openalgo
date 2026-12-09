"""Run one suite in a process of its own: ``python -m evals.common.worker <spec.json>``.

The runner starts one worker per suite, so a suite's imports, databases and
module state never meet another's. The worker points every database, log,
vault and port into the suite's scratch world, and closes the network to all
but loopback unless the suite is a live tier, before it imports the suite,
hands it the cases the run asked for, calls the suite's ``run(ctx)``, and
writes its result as JSON with every registered secret scrubbed out. Its logs,
``errors.jsonl`` and any uncaught exception are scrubbed the same way, from
before the suite is imported, including a secret the suite registers mid-run.

Case filtering is the worker's, not each suite's: a suite with a case file is
not started when ``--only`` or ``--issue`` leaves none of its cases, and a
result that carries a case the run did not ask for is an error.
"""

from __future__ import annotations

import importlib
import json
import sys
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from types import TracebackType
from typing import Any

from evals.common.context import LIVE_GATE, SuiteContext
from evals.common.redact import scrub, scrub_logs
from evals.common.results import SuiteResult
from evals.common.world import close_network, scratch_environment


def _where(trace: TracebackType | None) -> str:
    frames = []
    while trace is not None:
        code = trace.tb_frame.f_code
        frames.append(f"{Path(code.co_filename).name}:{trace.tb_lineno} {code.co_name}")
        trace = trace.tb_next
    return " < ".join(reversed(frames[-6:]))


def _entry(spec: Mapping[str, Any]) -> Callable[[SuiteContext], SuiteResult]:
    module_name, _, function_name = str(spec["entry"]).partition(":")
    run: Callable[[SuiteContext], SuiteResult] = getattr(
        importlib.import_module(module_name), function_name
    )
    return run


def _context(spec: Mapping[str, Any]) -> SuiteContext:
    ctx = SuiteContext(
        suite=str(spec["suite"]),
        area=str(spec["area"]),
        tier=str(spec["tier"]),
        profile=str(spec["profile"]),
        root=Path(spec["root"]),
        evidence_dir=Path(spec["evidence_dir"]),
        only=frozenset(spec.get("only", [])),
        issue=spec.get("issue"),
        options=dict(spec.get("options", {})),
    )
    if spec.get("cases"):
        ctx.cases = ctx.select(read_cases(Path(spec["cases"])))
    return ctx


def read_cases(path: Path) -> list[dict[str, Any]]:
    """A suite's case file: a JSON list of objects, each with a string ``id`` and optional ``issues``."""
    cases = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(cases, list) or not all(
        isinstance(case, dict) and isinstance(case.get("id"), str) for case in cases
    ):
        raise ValueError(f"{path}: a case file is a JSON list of objects, each with a string id")
    return cases


def _unasked(result: SuiteResult, ctx: SuiteContext) -> list[str]:
    """The cases the suite ran that this run's ``--only`` and ``--issue`` left out."""
    return [
        case.id
        for case in result.cases
        if case.skipped is None and not ctx.wants(case.id, case.issues)
    ]


def _metrics_across_repetitions(result: SuiteResult) -> list[str]:
    """Suite metrics in a run that repeated its cases, so made over every repetition at once."""
    if any(len(runs) > 1 for runs in result.case_repetitions().values()):
        return sorted({metric.name for metric in result.metrics})
    return []


def run_suite(spec: Mapping[str, Any]) -> tuple[SuiteResult, SuiteContext]:
    """The suite's result, or one carrying the error that stopped it."""
    ctx = _context(spec)
    for name in spec.get("credential_envs", []):
        ctx.credential(str(name))
    started = time.monotonic()
    if ctx.tier == "live" and not ctx.live:
        reason = f"set {LIVE_GATE}=1: every case is a real call on that account"
        return SuiteResult(ctx.suite, ctx.area, ctx.tier, skipped=reason), ctx
    if spec.get("cases") and ctx.filtered and not ctx.cases:
        reason = f"nothing to run: none of its cases matches {ctx.filter_text}"
        return SuiteResult(ctx.suite, ctx.area, ctx.tier, skipped=reason), ctx
    scratch_environment(ctx.root)
    if ctx.tier != "live":
        close_network()
    scrub_logs(ctx.scrub)
    from utils.logging import get_logger

    logger = get_logger("evals.worker")
    try:
        result = _entry(spec)(ctx)
    except Exception as exc:
        logger.exception("The %s suite stopped before its end", ctx.suite)
        result = SuiteResult(
            ctx.suite,
            ctx.area,
            ctx.tier,
            error=f"{type(exc).__name__}: {exc} ({_where(exc.__traceback__)})",
        )
    unasked = _unasked(result, ctx)
    if unasked:
        result.error = (
            f"ran {', '.join(unasked)}, which {ctx.filter_text} left out; "
            "run only ctx.cases, or the cases ctx.wants"
        )
    across = _metrics_across_repetitions(result)
    if across:
        result.error = (
            f"reported {', '.join(across)} over every repetition at once; a figure made "
            "from the cases is a Total in SuiteResult.totals, judged for each repetition"
        )
    result.seconds = round(time.monotonic() - started, 2)
    if ctx.only:
        result.notes.append(f"only: {', '.join(sorted(ctx.only))}")
    if ctx.issue is not None:
        result.notes.append(f"only: the cases of issue {ctx.issue}")
    return result, ctx


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    spec = json.loads(Path(args[0]).read_text(encoding="utf-8"))
    result, ctx = run_suite(spec)
    text = scrub(json.dumps(result.to_dict(), indent=1), ctx.secrets)
    Path(spec["out"]).write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
