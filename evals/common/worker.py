"""Run one suite in a process of its own: ``python -m evals.common.worker <spec.json>``.

The runner starts one worker per suite, so a suite's imports, databases and
module state never meet another's. The worker points every database, log and
vault into the suite's scratch folder before it imports the suite, calls the
suite's ``run(ctx)``, and writes its result as JSON with every registered
secret scrubbed out.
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
from evals.common.redact import scrub
from evals.common.results import SuiteResult
from evals.common.world import scratch_environment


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
    return SuiteContext(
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


def run_suite(spec: Mapping[str, Any]) -> tuple[SuiteResult, SuiteContext]:
    """The suite's result, or one carrying the error that stopped it."""
    ctx = _context(spec)
    for name in spec.get("credential_envs", []):
        ctx.credential(str(name))
    started = time.monotonic()
    if ctx.tier == "live" and not ctx.live:
        reason = f"set {LIVE_GATE}=1: every case is a real call on that account"
        return SuiteResult(ctx.suite, ctx.area, ctx.tier, skipped=reason), ctx
    scratch_environment(ctx.root)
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
