"""Run a Node test tool in ``frontend/`` and read its JSON report into cases.

For the ``ui`` and ``design`` areas: Playwright (``frontend/e2e``, with
``@axe-core/playwright``) and Vitest are already installed there, so a suite
runs them with ``npx --no-install`` and reads their own JSON reporters. A test
reports a measurement through a Playwright annotation of type ``measurement``
or a Vitest ``meta.measurements`` list, each ``{"name", "value", "unit"}``;
Playwright attachments with a path become the case's artifacts.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from evals.common.results import CaseResult, Measurement

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
PASSING_PLAYWRIGHT = ("expected", "flaky")


class NodeUnavailable(RuntimeError):
    """``npx`` or the tool is not installed, so the suite cannot run here."""


@dataclass(frozen=True)
class NodeRun:
    returncode: int
    log: Path
    report: Path


def run_npx(
    tool_args: Sequence[str],
    *,
    report: Path,
    log: Path,
    timeout_s: float,
    env: Mapping[str, str] | None = None,
    cwd: Path = FRONTEND,
) -> NodeRun:
    """``npx --no-install <tool_args>`` in ``cwd``, its output in ``log``; nothing is downloaded.

    ``report`` is where the tool was told to write its JSON. Raises
    :class:`NodeUnavailable` when ``npx`` is missing.
    """
    npx = shutil.which("npx")
    if npx is None:
        raise NodeUnavailable("npx is not on PATH; install Node and run npm ci in frontend/")
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("w", encoding="utf-8") as out:
        finished = subprocess.run(  # noqa: S603 (a fixed program with the suite's own arguments)
            [npx, "--no-install", *tool_args],
            cwd=cwd,
            stdout=out,
            stderr=subprocess.STDOUT,
            env=None if env is None else dict(env),
            timeout=timeout_s,
            check=False,
        )
    return NodeRun(finished.returncode, log, report)


def _measurement(raw: Any) -> Measurement | None:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return None
    if not isinstance(raw, dict) or not isinstance(raw.get("value"), int | float):
        return None
    expected = raw.get("expected")
    return Measurement(
        str(raw.get("name", "")),
        float(raw["value"]),
        str(raw.get("unit", "")),
        None if not isinstance(expected, int | float) else float(expected),
    )


def _playwright_specs(
    suite: Mapping[str, Any], trail: str
) -> Iterator[tuple[str, Mapping[str, Any]]]:
    title = " > ".join(part for part in (trail, str(suite.get("title", ""))) if part)
    for spec in suite.get("specs", []):
        yield f"{title} > {spec.get('title', '')}", spec
    for child in suite.get("suites", []):
        yield from _playwright_specs(child, title)


def _playwright_case(name: str, test: Mapping[str, Any]) -> CaseResult:
    results = test.get("results") or [{}]
    last = results[-1]
    status = str(test.get("status", "unexpected"))
    project = test.get("projectName")
    misses = [str(error.get("message", ""))[:400] for error in last.get("errors", []) if error]
    annotations = test.get("annotations", [])
    measurements = [
        found
        for note in annotations
        if note.get("type") == "measurement"
        for found in [_measurement(note.get("description"))]
        if found is not None
    ]
    return CaseResult(
        id=f"{name} [{project}]" if project else name,
        passed=status in PASSING_PLAYWRIGHT,
        misses=misses if status not in PASSING_PLAYWRIGHT else [],
        measurements=measurements,
        artifacts=[str(a["path"]) for a in last.get("attachments", []) if a.get("path")],
        seconds=float(last.get("duration", 0)) / 1000.0,
        skipped="skipped" if status == "skipped" else None,
    )


def playwright_cases(report: Mapping[str, Any]) -> list[CaseResult]:
    """Cases from Playwright's ``--reporter=json`` output, one per test and project."""
    return [
        _playwright_case(name, test)
        for top in report.get("suites", [])
        for name, spec in _playwright_specs(top, "")
        for test in spec.get("tests", [])
    ]


def vitest_cases(report: Mapping[str, Any]) -> list[CaseResult]:
    """Cases from Vitest's ``--reporter=json`` output, one per test."""
    cases = []
    for file in report.get("testResults", []):
        for test in file.get("assertionResults", []):
            status = str(test.get("status", "failed"))
            meta = test.get("meta") or {}
            measurements = [m for raw in meta.get("measurements", []) if (m := _measurement(raw))]
            cases.append(
                CaseResult(
                    id=str(test.get("fullName") or test.get("title")),
                    passed=status == "passed",
                    misses=[str(msg)[:400] for msg in test.get("failureMessages", [])],
                    measurements=measurements,
                    seconds=float(test.get("duration") or 0) / 1000.0,
                    skipped=status if status in ("skipped", "pending", "todo") else None,
                )
            )
    return cases


def read_report(path: Path) -> Mapping[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))
