"""The ``design`` suite: builds the frontend once, renders every page in a browser, scores the rules.

The browser half lives in ``frontend/design-eval``: a build server on a free
loopback port, a fake backend inside the browser that refuses every other
origin, and a Playwright run that writes ``results.json``. This module starts
it with ``npx --no-install`` and turns the results into cases.
"""

from __future__ import annotations

import json
import os
import shutil
import time
from collections.abc import Iterable
from pathlib import Path

from evals.common.context import SuiteContext
from evals.common.node import FRONTEND, NodeUnavailable, run_npx
from evals.common.results import Measurement, SuiteResult
from evals.design.score import score

DESIGN_EVAL = FRONTEND / "design-eval"
BUILD = DESIGN_EVAL / ".build"
BUILD_INPUTS = ("src", "public", "index.html", "vite.config.ts", "package-lock.json")
BUILD_TIMEOUT_S = 900
RUN_TIMEOUT_S = 2700


def _newest(paths: Iterable[Path]) -> float:
    newest = 0.0
    for path in paths:
        if path.is_file():
            newest = max(newest, path.stat().st_mtime)
        elif path.is_dir():
            for item in path.rglob("*"):
                if item.is_file():
                    newest = max(newest, item.stat().st_mtime)
    return newest


def build_is_stale(frontend: Path = FRONTEND, build: Path = BUILD) -> bool:
    """Whether the suite's own build is missing or older than any source it was built from."""
    index = build / "index.html"
    if not index.exists():
        return True
    return _newest(frontend / name for name in BUILD_INPUTS) > index.stat().st_mtime


def _build(ctx: SuiteContext) -> str | None:
    if not build_is_stale():
        return None
    ctx.say("building the frontend into design-eval/.build")
    finished = run_npx(
        ["vite", "build", "--outDir", "design-eval/.build", "--emptyOutDir", "--logLevel", "warn"],
        report=BUILD / "index.html",
        log=ctx.root / "build.log",
        timeout_s=BUILD_TIMEOUT_S,
    )
    if finished.returncode != 0:
        tail = finished.log.read_text(encoding="utf-8", errors="replace")[-1500:]
        return f"the frontend build failed:\n{tail}"
    return None


def run(ctx: SuiteContext) -> SuiteResult:
    started = time.monotonic()
    if not ctx.cases:
        return SuiteResult(ctx.suite, ctx.area, ctx.tier, skipped="no case selected")
    try:
        failure = _build(ctx)
    except NodeUnavailable as exc:
        return SuiteResult(ctx.suite, ctx.area, ctx.tier, error=str(exc))
    if failure:
        return SuiteResult(ctx.suite, ctx.area, ctx.tier, error=failure)

    out = ctx.root / "design-run"
    shots = ctx.evidence_dir / "shots"
    env = {
        **os.environ,
        "DESIGN_EVAL_OUT": str(out),
        "DESIGN_EVAL_SHOTS_DIR": str(shots),
        "DESIGN_EVAL_SCOPE": ctx.option("scope", "all") or "all",
        "DESIGN_EVAL_SHOTS": ctx.option("shots", "key") or "key",
    }
    if ctx.option("workers"):
        env["DESIGN_EVAL_WORKERS"] = str(ctx.option("workers"))
    ctx.say("rendering every page in both themes at six widths")
    finished = run_npx(
        ["playwright", "test", "--config", "design-eval/playwright.config.ts"],
        report=out / "results.json",
        log=ctx.evidence_dir / "playwright.log",
        timeout_s=RUN_TIMEOUT_S,
        env=env,
    )
    if not finished.report.exists():
        tail = finished.log.read_text(encoding="utf-8", errors="replace")[-1500:]
        return SuiteResult(
            ctx.suite, ctx.area, ctx.tier, error=f"the browser run wrote no results:\n{tail}"
        )
    results = json.loads(finished.report.read_text(encoding="utf-8"))
    results_path = ctx.write_evidence("results.json", results)
    violations = out / "violations.jsonl"
    if violations.exists():
        shutil.copyfile(violations, ctx.evidence_dir / "violations.jsonl")

    shots_prefix = Path(results_path).parent.joinpath("shots").as_posix()
    cases = score(results, ctx.cases, shots_prefix=shots_prefix)
    for case in cases:
        case.evidence_path = results_path
    renders = results["renders"]
    notes = []
    if finished.returncode != 0:
        notes.append(f"playwright exited {finished.returncode}: see playwright.log")
    return SuiteResult(
        suite=ctx.suite,
        area=ctx.area,
        tier=ctx.tier,
        cases=cases,
        metrics=[
            Measurement("renders", float(renders["planned"]), "renders"),
            Measurement("render_seconds_mean", renders["ms"]["mean"] / 1000.0, "s"),
        ],
        seconds=time.monotonic() - started,
        notes=notes,
    )
