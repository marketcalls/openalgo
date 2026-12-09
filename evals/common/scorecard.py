"""The scorecard of a run: every suite with its thresholds checked, as JSON and as markdown.

Pure: it is built from suite results and threshold outcomes, and reads
nothing else. :func:`compare` sets two scorecards side by side.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any

from evals.common.issues import bug_classes, link
from evals.common.registry import AREAS
from evals.common.results import SuiteResult, each_repetition, grouped, suite_from_dict
from evals.common.thresholds import Outcome, Thresholds, failed


@dataclass(frozen=True)
class SuiteScore:
    """One suite's run and what its thresholds made of it."""

    result: SuiteResult
    outcomes: tuple[Outcome, ...]
    hard: bool
    why: str = ""

    @property
    def verdict(self) -> str:
        if self.result.skipped:
            return "skipped"
        if self.result.error or failed(self.outcomes):
            return "fail"
        return "pass"

    @property
    def known_failures(self) -> list[Outcome]:
        return [o for o in self.outcomes if o.kind == "known_failure" and not o.counted]

    def to_dict(self) -> dict[str, Any]:
        cases = [c for c in self.result.cases if c.skipped is None]
        return {
            "suite": self.result.suite,
            "area": self.result.area,
            "tier": self.result.tier,
            "why": self.why,
            "hard": self.hard,
            "verdict": self.verdict,
            "seconds": round(self.result.seconds, 2),
            "cases": {
                "total": len(cases),
                "passed": sum(1 for c in cases if c.passed),
                "skipped": len(self.result.cases) - len(cases),
            },
            "outcomes": [asdict(outcome) for outcome in self.outcomes],
            "result": self.result.to_dict(),
        }


@dataclass(frozen=True)
class RunInfo:
    started: str
    seconds: float
    profile: str
    machine: str
    python: str
    commit: str
    raised_ratchets: Sequence[str] = field(default_factory=tuple)
    complete: bool = True


def score_suite(
    result: SuiteResult, thresholds: Thresholds, outcomes: Sequence[Outcome], why: str = ""
) -> SuiteScore:
    return SuiteScore(result=result, outcomes=tuple(outcomes), hard=thresholds.hard, why=why)


def production_grade(scores: Sequence[SuiteScore]) -> tuple[bool, list[str]]:
    """Met when every suite passes, and every hard gate ran with no known failure left."""
    gaps = [f"{s.result.suite} failed" for s in scores if s.verdict == "fail"]
    gaps += [
        f"{s.result.suite} carries {len(s.known_failures)} known failure(s)"
        for s in scores
        if s.hard and s.known_failures
    ]
    gaps += [f"{s.result.suite} was skipped" for s in scores if s.hard and s.verdict == "skipped"]
    return not gaps, gaps


def issues_covered(scores: Sequence[SuiteScore]) -> dict[str, dict[str, int]]:
    """Per area: the distinct issues its cases guard, and how many of those passed."""
    covered: dict[str, dict[int, bool]] = {}
    for score in scores:
        area = covered.setdefault(score.result.area, {})
        for case in score.result.cases:
            if case.skipped is None:
                for number in case.issues:
                    area[number] = area.get(number, True) and case.passed
    return {
        area: {"issues": len(found), "passing": sum(found.values())}
        for area, found in covered.items()
        if found
    }


def build(
    scores: Sequence[SuiteScore],
    info: RunInfo,
    *,
    strict: bool = False,
    catalog: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """The scorecard's JSON form; ``strict`` fails the run on a known failure too.

    Production grade is judged on a complete run only: every hermetic suite,
    every case.
    """
    met, gaps = production_grade(scores)
    grade: bool | None = met if info.complete else None
    if not info.complete:
        gaps = ["not judged: a run of some suites or cases only"]
    failing = any(s.verdict == "fail" for s in scores)
    if strict:
        failing = failing or any(s.known_failures for s in scores)
    linked = {n for s in scores for c in s.result.cases for n in c.issues}
    return {
        **asdict(info),
        "raised_ratchets": list(info.raised_ratchets),
        "verdict": "fail" if failing else "pass",
        "production_grade": grade,
        "production_gaps": gaps,
        "issues_covered": issues_covered(scores),
        "bug_classes": None if catalog is None else bug_classes(catalog, linked),
        "suites": [score.to_dict() for score in scores],
    }


def _cell(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:.4g}"
    return str(value).replace("|", "/").replace("\n", " ")


def _outcome_rows(outcomes: Sequence[Mapping[str, Any]]) -> list[str]:
    rows = [
        "| kind | subject | value | limit | margin | result | reason | note |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for o in outcomes:
        result = "pass" if o["passed"] else ("known" if not o["counted"] else "FAIL")
        unit = f" {o['unit']}" if o.get("unit") and o.get("value") is not None else ""
        rows.append(
            f"| {o['kind']} | {_cell(o['subject'])} | {_cell(o['value'])}{unit} | {_cell(o['limit'])} "
            f"| {_cell(o['margin'])} | {result} | {_cell(o['reason'])} | {_cell(o['note'])} |"
        )
    return rows


def _case_lines(suite: Mapping[str, Any]) -> list[str]:
    lines: list[str] = []
    known = {o["subject"] for o in suite["outcomes"] if o["kind"] == "known_failure"}
    for case in suite["result"]["cases"]:
        if case["passed"] or case.get("skipped"):
            continue
        label = "known failure" if case["id"] in known else "FAIL"
        lines.append(f"- **{case['id']}** ({label}): {_cell('; '.join(case['misses']))}")
        if case.get("issues"):
            lines.append(f"  - issues: {', '.join(link(n) for n in case['issues'])}")
        if case.get("why"):
            lines.append(f"  - why it exists: {_cell(case['why'])}")
        if case.get("evidence"):
            lines.append(f"  - evidence: {_cell(case['evidence'][:400])}")
        for path in [case.get("evidence_path"), *case.get("artifacts", [])]:
            if path:
                lines.append(f"  - [{path}]({path})")
    return lines


def _suite_section(suite: Mapping[str, Any]) -> list[str]:
    cases = suite["cases"]
    hard = " (hard gate)" if suite["hard"] else ""
    lines = [
        f"### {suite['suite']}{hard}: {suite['verdict'].upper()}",
        "",
        f"{suite['why']} Tier {suite['tier']}, {cases['passed']}/{cases['total']} cases passed, "
        f"{suite['seconds']} s.",
        "",
    ]
    result = suite["result"]
    if result.get("skipped"):
        return [*lines, f"Skipped: {result['skipped']}", ""]
    if result.get("error"):
        lines += [f"Could not run to its end: {_cell(result['error'][:600])}", ""]
    lines += _outcome_rows(suite["outcomes"])
    failing = _case_lines(suite)
    if failing:
        lines += ["", "Cases that did not pass:", "", *failing]
    return [*lines, ""]


def markdown(card: Mapping[str, Any]) -> str:
    """The scorecard for a reader: the verdict, a summary row per suite, then each area."""
    grade = {True: "met", False: "not met", None: "not judged"}[card["production_grade"]]
    lines = [
        "# Evals scorecard",
        "",
        f"Run {card['started']}, {card['seconds']} s, profile {card['profile']}, commit {card['commit']}, "
        f"machine {card['machine']}, Python {card['python']}.",
        "",
        f"**Result: {card['verdict'].upper()}.** Production grade: {grade}.",
    ]
    lines += [f"- {gap}" for gap in card["production_gaps"]]
    if card.get("raised_ratchets"):
        lines += ["", "> [!CAUTION]", "> This update raised a ratchet:"]
        lines += [f"> - {item}" for item in card["raised_ratchets"]]
    lines += [
        "",
        "| area | suite | tier | result | cases | known failures | seconds |",
        "|---|---|---|---|---|---|---|",
    ]
    suites = sorted(card["suites"], key=lambda s: (not s["hard"], AREAS.index(s["area"])))
    for s in suites:
        known = sum(1 for o in s["outcomes"] if o["kind"] == "known_failure" and not o["counted"])
        lines.append(
            f"| {s['area']} | {s['suite']} | {s['tier']} | {s['verdict']} "
            f"| {s['cases']['passed']}/{s['cases']['total']} | {known} | {s['seconds']} |"
        )
    lines += _issue_lines(card)
    for area in AREAS:
        in_area = [s for s in suites if s["area"] == area]
        if in_area:
            lines += ["", f"## {area}", ""]
            for suite in in_area:
                lines += _suite_section(suite)
    return "\n".join(lines).rstrip() + "\n"


def _issue_lines(card: Mapping[str, Any]) -> list[str]:
    lines: list[str] = []
    covered = card.get("issues_covered") or {}
    if covered:
        lines += ["", "Issues covered by cases in this run:", ""]
        lines += [
            f"- {area}: {row['issues']} issues, {row['passing']} passing"
            for area, row in sorted(covered.items(), key=lambda item: AREAS.index(item[0]))
        ]
    classes = card.get("bug_classes")
    if classes:
        lines += [
            "",
            "| bug class | issues | with a guard | with an eval | with neither |",
            "|---|---|---|---|---|",
        ]
        lines += [
            f"| {_cell(row['bug_class'])} | {row['issues']} | {row['guarded']} "
            f"| {row['evaluated']} | {row['neither']} |"
            for row in classes
        ]
    return lines


def _measurements(suite: Mapping[str, Any]) -> dict[str, tuple[float, str]]:
    result = suite_from_dict(suite["result"])
    return {name: (m.value, m.unit) for name, m in each_repetition(result.measured())}


def _movement(before: float, after: float) -> str:
    if before == 0:
        return "-" if after == 0 else "new"
    return f"{(after - before) / abs(before) * 100:+.1f}%"


def compare(first: Mapping[str, Any], second: Mapping[str, Any]) -> str:
    """Two scorecards side by side: each suite's result, the cases that moved and the measurements."""
    a, b = (
        {s["suite"]: s for s in first["suites"]},
        {s["suite"]: s for s in second["suites"]},
    )
    lines = [
        "# Evals comparison",
        "",
        f"A: {first['started']} ({first['commit']}). B: {second['started']} ({second['commit']}).",
        "",
        "| suite | A | B | cases A | cases B |",
        "|---|---|---|---|---|",
    ]
    for name in sorted(set(a) | set(b)):
        left, right = a.get(name), b.get(name)
        lines.append(
            f"| {name} | {left['verdict'] if left else '-'} | {right['verdict'] if right else '-'} "
            f"| {_cases(left)} | {_cases(right)} |"
        )
    for name in sorted(set(a) & set(b)):
        lines += _moved_cases(name, a[name], b[name]) + _moved_measurements(name, a[name], b[name])
    return "\n".join(lines).rstrip() + "\n"


def _cases(suite: Mapping[str, Any] | None) -> str:
    return "-" if suite is None else f"{suite['cases']['passed']}/{suite['cases']['total']}"


def _moved_cases(name: str, left: Mapping[str, Any], right: Mapping[str, Any]) -> list[str]:
    before, after = (
        dict(each_repetition(grouped((c["id"], c["passed"]) for c in side["result"]["cases"])))
        for side in (left, right)
    )
    moved = [
        f"- {case}: {'pass' if before.get(case) else 'fail' if case in before else 'new'} "
        f"to {'pass' if after.get(case) else 'fail' if case in after else 'gone'}"
        for case in sorted(set(before) | set(after))
        if before.get(case) != after.get(case)
    ]
    return ["", f"## {name}: cases that moved", "", *moved] if moved else []


def _moved_measurements(name: str, left: Mapping[str, Any], right: Mapping[str, Any]) -> list[str]:
    before, after = _measurements(left), _measurements(right)
    if not before and not after:
        return []
    lines = [
        "",
        f"## {name}: measurements",
        "",
        "| measurement | A | B | change |",
        "|---|---|---|---|",
    ]
    for key in sorted(set(before) | set(after)):
        old, new = before.get(key), after.get(key)
        change = "new" if old is None else "gone" if new is None else _movement(old[0], new[0])
        lines.append(f"| {key} | {_shown(old)} | {_shown(new)} | {change} |")
    return lines


def _shown(measured: tuple[float, str] | None) -> str:
    return "-" if measured is None else f"{measured[0]:.4g} {measured[1]}".rstrip()
