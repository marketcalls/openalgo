"""The ``design`` suite: builds the frontend once, renders every page in a browser, scores the rules.

The browser half lives in ``frontend/design-eval``: a build server on a free
loopback port, a fake backend inside the browser that refuses every other
origin, and a Playwright run that writes ``results.json``. This module starts
it with ``npx --no-install`` and turns the results into cases.

CI splits the browser run across shards and merges their renders with
``npm run design:merge``; ``--option run_dir=<folder>`` then scores that
merged run here instead of rendering again.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import time
from collections.abc import Iterable
from pathlib import Path

from evals.common.context import SuiteContext
from evals.common.node import FRONTEND, NodeUnavailable, run_npx
from evals.common.results import SuiteResult
from evals.design.gaps import load as load_gaps
from evals.design.gaps import read_flat
from evals.design.score import Run, score
from evals.design.standard import load_rules

DESIGN_EVAL = FRONTEND / "design-eval"
BUILD = DESIGN_EVAL / ".build"
BUILD_INPUTS = ("src", "public", "index.html", "vite.config.ts", "package-lock.json")
BUILD_TIMEOUT_S = 900
RUN_TIMEOUT_S = 2700
FONT_FILES = (
    "DejaVuSans.ttf",
    "DejaVuSans-Bold.ttf",
    "DejaVuSansMono.ttf",
    "DejaVuSansMono-Bold.ttf",
)
LINUX_FONTS = Path("/usr/share/fonts/truetype/dejavu")


def font_folder() -> Path | None:
    """A folder with the DejaVu faces the browser run lays every page out in.

    DESIGN_EVAL_FONT_DIR when set, else the copy matplotlib ships, else the one
    Debian and Ubuntu install with fonts-dejavu-core.
    """
    candidates: list[Path] = []
    if os.environ.get("DESIGN_EVAL_FONT_DIR"):
        candidates.append(Path(os.environ["DESIGN_EVAL_FONT_DIR"]))
    spec = importlib.util.find_spec("matplotlib")
    if spec is not None and spec.submodule_search_locations:
        for location in spec.submodule_search_locations:
            candidates.append(Path(location) / "mpl-data" / "fonts" / "ttf")
    candidates.append(LINUX_FONTS)
    return next(
        (folder for folder in candidates if all((folder / name).is_file() for name in FONT_FILES)),
        None,
    )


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
        [
            "vite",
            "build",
            "--outDir",
            "design-eval/.build",
            "--emptyOutDir",
            "--minify",
            "false",
            "--logLevel",
            "warn",
        ],
        report=BUILD / "index.html",
        log=ctx.root / "build.log",
        timeout_s=BUILD_TIMEOUT_S,
    )
    if finished.returncode != 0:
        tail = finished.log.read_text(encoding="utf-8", errors="replace")[-1500:]
        return f"the frontend build failed:\n{tail}"
    return None


def _error(ctx: SuiteContext, message: str) -> SuiteResult:
    return SuiteResult(ctx.suite, ctx.area, ctx.tier, error=message)


def _browser_run(ctx: SuiteContext, scope: str) -> tuple[Path, list[str]] | SuiteResult:
    """Builds the frontend and renders every page; the run folder and any notes, or the error."""
    try:
        failure = _build(ctx)
    except NodeUnavailable as exc:
        return _error(ctx, str(exc))
    if failure:
        return _error(ctx, failure)
    fonts = font_folder()
    if fonts is None:
        return _error(
            ctx,
            "no DejaVu fonts to lay the pages out in: install fonts-dejavu-core, "
            "or matplotlib, or set DESIGN_EVAL_FONT_DIR to a folder with " + ", ".join(FONT_FILES),
        )
    out = ctx.root / "design-run"
    env = {
        **os.environ,
        "DESIGN_EVAL_OUT": str(out),
        "DESIGN_EVAL_SHOTS_DIR": str(ctx.evidence_dir / "shots"),
        "DESIGN_EVAL_SCOPE": scope,
        "DESIGN_EVAL_SHOTS": ctx.option("shots", "key") or "key",
        "DESIGN_EVAL_FONT_DIR": str(fonts),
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
        return _error(ctx, f"the browser run wrote no results:\n{tail}")
    notes = []
    if finished.returncode != 0:
        notes.append(f"playwright exited {finished.returncode}: see playwright.log")
    return out, notes


def _finished_run(ctx: SuiteContext, folder: Path) -> tuple[Path, list[str]] | SuiteResult:
    """A browser run made elsewhere, such as CI's shards merged with ``npm run design:merge``."""
    if not (folder / "results.json").exists():
        return _error(
            ctx,
            f"no results.json in {folder}: merge the shards' renders with npm run design:merge first",
        )
    shots = folder / "shots"
    if shots.is_dir():
        shutil.copytree(shots, ctx.evidence_dir / "shots", dirs_exist_ok=True)
    ctx.say(f"scoring the finished browser run in {folder}")
    return folder, [f"scored the browser run in {folder}"]


def run(ctx: SuiteContext) -> SuiteResult:
    """Renders and scores every page; with the ``run_dir`` option, scores a run already made."""
    started = time.monotonic()
    if not ctx.cases:
        return SuiteResult(ctx.suite, ctx.area, ctx.tier, skipped="no case selected")
    scope = ctx.option("scope", "all") or "all"
    run_dir = ctx.option("run_dir")
    browser = _finished_run(ctx, Path(run_dir)) if run_dir else _browser_run(ctx, scope)
    if isinstance(browser, SuiteResult):
        return browser
    out, notes = browser
    known = load_gaps()
    results = json.loads((out / "results.json").read_text(encoding="utf-8"))
    results_path = ctx.write_evidence("results.json", results)
    violations = out / "violations.jsonl"
    if violations.exists():
        shutil.copyfile(violations, ctx.evidence_dir / "violations.jsonl")

    run_seen = Run(
        results=results,
        flat=read_flat(violations),
        rules=load_rules(),
        known_gaps=None if known is None else frozenset(known),
        full=scope == "all",
        shots_prefix=Path(results_path).parent.joinpath("shots").as_posix(),
    )
    cases = score(run_seen, ctx.cases)
    for case in cases:
        case.evidence_path = results_path
    return SuiteResult(
        suite=ctx.suite,
        area=ctx.area,
        tier=ctx.tier,
        cases=cases,
        seconds=time.monotonic() - started,
        notes=notes,
    )
