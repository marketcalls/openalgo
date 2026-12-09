"""Turns the browser run's ``results.json`` into the design suite's cases.

Pure: it reads the results and the selected cases and returns case results.
A ``gate`` case passes when its rule found nothing; a ``ratchet`` case always
passes and carries its count, which the suite's ratchet threshold holds.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from evals.common.results import CaseResult, Measurement

EXAMPLES = 5
ARTIFACTS = 4

STATIC_FIELDS: tuple[tuple[str, str], ...] = (
    ("arbitrary", "arbitrary"),
    ("hex-colours", "hexColours"),
    ("raw-palette", "rawPalette"),
    ("font-size-off-scale", "fontSizeOffScale"),
    ("font-size-below-min", "fontSizeBelowMin"),
    ("weight-off-scale", "weightOffScale"),
    ("radius-off-scale", "radiusOffScale"),
    ("shadow-off-scale", "shadowOffScale"),
    ("spacing-off-scale", "spacingOffScale"),
    ("z-index-off-scale", "zIndexOffScale"),
    ("motion-off-range", "motionOffRange"),
    ("raw-clickables", "rawClickables"),
    ("tables-without-tabular", "tablesWithoutTabular"),
    ("colour-only-pnl", "colourOnlyPnl"),
)
STATIC_STATES: tuple[tuple[str, str], ...] = (
    ("pages-missing-loading", "missingLoading"),
    ("pages-missing-empty", "missingEmpty"),
    ("pages-missing-error", "missingError"),
    ("pages-missing-retry", "missingRetry"),
    ("pages-toast-error-only", "toastErrorOnly"),
)


def _example_line(example: Mapping[str, Any]) -> str:
    widths = ",".join(str(width) for width in example.get("widths", []))
    return (
        f"{example['route']} {example['theme']} {example['state']} at {widths}: "
        f"{example['sel']}: {example['detail']}"
    )


def _shots_for(
    examples: Sequence[Mapping[str, Any]], shots: Mapping[str, Sequence[str]], prefix: str
) -> list[str]:
    found: list[str] = []
    for example in examples:
        for name in shots.get(f"{example['route']} {example['theme']} {example['state']}", []):
            path = f"{prefix}/{name}"
            if path not in found:
                found.append(path)
    return found[:ARTIFACTS]


def _axe_tally(results: Mapping[str, Any]) -> dict[str, Any]:
    count = 0
    routes: list[str] = []
    examples: list[dict[str, Any]] = []
    for page in results.get("axe", []):
        for finding in page["findings"]:
            count += int(finding["nodes"])
            if page["route"] not in routes:
                routes.append(page["route"])
            if len(examples) < EXAMPLES:
                examples.append(
                    {
                        "route": page["route"],
                        "theme": page["theme"],
                        "state": "loaded",
                        "widths": [1440],
                        "sel": ", ".join(finding["targets"]),
                        "detail": f"{finding['id']} ({finding['impact']}): {finding['help']}",
                    }
                )
    return {
        "count": count,
        "keyCount": count,
        "routes": routes,
        "keyRoutes": routes,
        "examples": examples,
    }


def _rule_case(
    case: Mapping[str, Any], results: Mapping[str, Any], shots_prefix: str
) -> CaseResult:
    rule = str(case["rule"])
    tally = _axe_tally(results) if rule == "a11y.axe" else results["rules"][rule]
    key = case.get("scope") == "key"
    count = int(tally["keyCount"] if key else tally["count"])
    routes = list(tally["keyRoutes"] if key else tally["routes"])
    examples = [
        example
        for example in tally["examples"]
        if not key or example["route"] in tally["keyRoutes"]
    ][:EXAMPLES]
    gate = case["kind"] == "gate"
    passed = count == 0 if gate else True
    misses = []
    if gate and count:
        misses.append(
            f"{count} violation{'s' if count != 1 else ''} on {len(routes)} page"
            f"{'s' if len(routes) != 1 else ''}, such as {_example_line(examples[0])}"
            if examples
            else f"{count} violations"
        )
    return CaseResult(
        id=str(case["id"]),
        passed=passed,
        why=str(case.get("why", "")),
        group=str(case.get("class", "")),
        misses=misses,
        measurements=[
            Measurement("violations", float(count), "violations"),
            Measurement("pages", float(len(routes)), "pages"),
        ],
        evidence="\n".join(_example_line(example) for example in examples),
        artifacts=_shots_for(examples, results.get("shots", {}), shots_prefix),
        issues=[int(issue) for issue in case.get("issues", [])],
    )


def _crash_case(case: Mapping[str, Any], results: Mapping[str, Any]) -> CaseResult:
    renders = results["renders"]
    crashed = list(renders["boundaries"])
    messages = [
        f"{error['route']}: {error['message']}"
        for error in renders["pageErrors"]
        if error["message"].startswith("error boundary")
    ]
    return CaseResult(
        id=str(case["id"]),
        passed=not crashed,
        why=str(case.get("why", "")),
        group=str(case.get("class", "")),
        misses=[f"the error boundary replaced {', '.join(crashed)}"] if crashed else [],
        measurements=[Measurement("crashed_pages", float(len(crashed)), "pages")],
        evidence="\n".join(messages[:EXAMPLES]),
        issues=[int(issue) for issue in case.get("issues", [])],
    )


def _coverage_case(case: Mapping[str, Any], results: Mapping[str, Any]) -> CaseResult:
    renders = results["renders"]
    unfinished = list(renders["unfinished"])
    redirects = [f"{item['route']} -> {item['to']}" for item in renders["redirected"]]
    unmocked = [
        f"{item['endpoint']} ({', '.join(item['routes'][:3])})" for item in renders["unmocked"]
    ]
    lines = [f"redirected: {line}" for line in redirects] + [
        f"unmocked: {line}" for line in unmocked
    ]
    return CaseResult(
        id=str(case["id"]),
        passed=not unfinished,
        why=str(case.get("why", "")),
        group=str(case.get("class", "")),
        misses=[f"{len(unfinished)} renders did not finish: {', '.join(unfinished[:5])}"]
        if unfinished
        else [],
        measurements=[
            Measurement("renders", float(renders["planned"]), "renders"),
            Measurement("measured", float(renders["measured"]), "renders"),
            Measurement("redirected_routes", float(len(redirects)), "routes"),
            Measurement("unmocked_endpoints", float(len(unmocked)), "endpoints"),
        ],
        evidence="\n".join(lines[:40]),
        issues=[int(issue) for issue in case.get("issues", [])],
    )


def _visual_case(case: Mapping[str, Any], results: Mapping[str, Any]) -> CaseResult:
    measurements = []
    misses = []
    lines = []
    for check in results.get("visual", []):
        stem = str(check["baseline"]).removesuffix(".png")
        if check["status"] == "compared":
            ratio = float(check["ratio"])
            measurements.append(Measurement(f"{stem}.pixel_diff", ratio, "fraction"))
            lines.append(f"{stem}: {ratio:.4%} of pixels differ")
        elif check["status"] == "missing":
            misses.append(f"{stem} has no approved baseline")
        else:
            lines.append(f"{stem}: baseline written")
    return CaseResult(
        id=str(case["id"]),
        passed=not misses,
        why=str(case.get("why", "")),
        group=str(case.get("class", "")),
        misses=misses,
        measurements=measurements,
        evidence="\n".join(lines),
        issues=[int(issue) for issue in case.get("issues", [])],
    )


def _static_case(case: Mapping[str, Any], results: Mapping[str, Any]) -> CaseResult:
    static = results.get("static")
    if not static:
        return CaseResult(
            id=str(case["id"]),
            passed=False,
            why=str(case.get("why", "")),
            misses=["the run carried no static audit"],
        )
    measurements = [
        Measurement(name, float(static["totals"][field]), "count") for name, field in STATIC_FIELDS
    ] + [Measurement(name, float(static[field]), "pages") for name, field in STATIC_STATES]
    evidence = f"{static['pagesReadingData']} pages read data; " + ", ".join(
        f"{metric.name} {metric.value:g}" for metric in measurements
    )
    return CaseResult(
        id=str(case["id"]),
        passed=True,
        why=str(case.get("why", "")),
        group=str(case.get("class", "")),
        measurements=measurements,
        evidence=evidence,
        issues=[int(issue) for issue in case.get("issues", [])],
    )


def score(
    results: Mapping[str, Any], cases: Sequence[Mapping[str, Any]], *, shots_prefix: str
) -> list[CaseResult]:
    """One case result per selected case. ``shots_prefix`` is the shots folder relative to the report."""
    scored = []
    for case in cases:
        kind = case["kind"]
        if kind in ("gate", "ratchet") and "rule" in case:
            scored.append(_rule_case(case, results, shots_prefix))
        elif case["id"] == "render.crash":
            scored.append(_crash_case(case, results))
        elif kind == "coverage":
            scored.append(_coverage_case(case, results))
        elif kind == "visual":
            scored.append(_visual_case(case, results))
        elif kind == "static":
            scored.append(_static_case(case, results))
        else:
            raise ValueError(
                f"design case {case['id']} has a kind the scorer does not know: {kind}"
            )
    return scored
