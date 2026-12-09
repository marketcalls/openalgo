"""Turns the browser run into the design suite's cases.

Pure: it reads the run's results, its violations and the selected cases and
returns case results. Every rule case is a gate: it passes when its rule is
broken nowhere. Its failure names each page, the component breaking the rule
there and that component's file, and quotes the rule from DESIGN.md, so a
reviewer can say what to change and where. The ``new-gaps`` case compares the
run with the gaps main already has (gaps.py).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from evals.common.results import CaseResult, Measurement
from evals.design.gaps import Gap, axe_flat, gap, gaps_in
from evals.design.standard import RuleText

LOCATIONS_IN_MISS = 3
LOCATIONS_IN_EVIDENCE = 20
NEW_GAPS_IN_MISS = 10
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


@dataclass(frozen=True)
class Run:
    """One browser run, as the scorer reads it."""

    results: Mapping[str, Any]
    flat: Sequence[Mapping[str, Any]]
    rules: Mapping[str, RuleText] = field(default_factory=dict)
    known_gaps: frozenset[Gap] | None = None
    full: bool = True
    shots_prefix: str = "shots"

    def violations(self) -> list[Mapping[str, Any]]:
        """The run's violations, the axe findings included."""
        return [*self.flat, *axe_flat(self.results)]


def _plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def _named(owners: Sequence[str], files: Sequence[str], at: int) -> str:
    file = files[at] if at < len(files) else ""
    return f"{owners[at]} ({file})" if file else owners[at]


def location(item: Mapping[str, Any]) -> str:
    """The component that broke the rule, and the page component it sits in, with their files."""
    owners = list(item.get("owners") or [])
    files = list(item.get("files") or [])
    if not owners:
        return f"element {item.get('sel', '?')}"
    where = _named(owners, files, 0)
    if len(owners) > 1:
        where += f" in {_named(owners, files, len(owners) - 1)}"
    return where


def _span(widths: set[int]) -> str:
    ordered = sorted(widths)
    if len(ordered) > 2:
        return f"{ordered[0]} to {ordered[-1]}px"
    return " and ".join(f"{width}px" for width in ordered)


@dataclass
class Place:
    """Every violation of one rule by one component on one page."""

    route: str
    where: str
    detail: str
    count: int = 0
    themes: set[str] = field(default_factory=set)
    states: set[str] = field(default_factory=set)
    widths: set[int] = field(default_factory=set)
    sample: Mapping[str, Any] = field(default_factory=dict)

    def line(self) -> str:
        seen = ", ".join([*sorted(self.themes), *sorted(self.states)])
        return (
            f"{self.route}: {self.where}, {_plural(self.count, 'time')} "
            f"({seen}, at {_span(self.widths)}): {self.detail}"
        )


def places(items: Sequence[Mapping[str, Any]]) -> list[Place]:
    """The violations grouped by page and component, the most frequent first."""
    grouped: dict[tuple[str, str], Place] = {}
    for item in items:
        where = location(item)
        place = grouped.setdefault(
            (str(item["route"]), where),
            Place(str(item["route"]), where, str(item["detail"]), sample=item),
        )
        place.count += 1
        place.themes.add(str(item["theme"]))
        place.states.add(str(item["state"]))
        place.widths.update(int(width) for width in item.get("widths", []))
    return sorted(grouped.values(), key=lambda place: (-place.count, place.route, place.where))


def _standard(case: Mapping[str, Any], rules: Mapping[str, RuleText]) -> str:
    text = rules.get(str(case.get("rule", "")))
    return text.quote() if text else str(case.get("why", ""))


def _shots_for(
    chosen: Sequence[Place], shots: Mapping[str, Sequence[str]], prefix: str
) -> list[str]:
    found: list[str] = []
    for place in chosen:
        sample = place.sample
        for name in shots.get(f"{sample['route']} {sample['theme']} {sample['state']}", []):
            path = f"{prefix}/{name}"
            if path not in found:
                found.append(path)
    return found[:ARTIFACTS]


def _issues(case: Mapping[str, Any]) -> list[int]:
    return [int(issue) for issue in case.get("issues", [])]


def _rule_case(case: Mapping[str, Any], run: Run) -> CaseResult:
    rule = str(case["rule"])
    key = case.get("scope") == "key"
    items = [
        item for item in run.violations() if item["rule"] == rule and (not key or item.get("key"))
    ]
    routes = {str(item["route"]) for item in items}
    found = places(items)
    misses = []
    if items:
        misses.append(
            f"{_plural(len(items), 'violation')} on {_plural(len(routes), 'page')}. "
            f"The rule, {_standard(case, run.rules)}."
        )
        misses += [f"Change {place.line()}" for place in found[:LOCATIONS_IN_MISS]]
    return CaseResult(
        id=str(case["id"]),
        passed=not items,
        why=str(case.get("why", "")),
        group=str(case.get("class", "")),
        misses=misses,
        measurements=[
            Measurement("violations", float(len(items)), "violations"),
            Measurement("pages", float(len(routes)), "pages"),
            Measurement("gaps", float(len(gaps_in(items))), "gaps"),
        ],
        evidence="\n".join(place.line() for place in found[:LOCATIONS_IN_EVIDENCE]),
        artifacts=_shots_for(found, run.results.get("shots", {}), run.shots_prefix),
        issues=_issues(case),
    )


def _new_gaps_case(case: Mapping[str, Any], run: Run) -> CaseResult:
    base = {
        "id": str(case["id"]),
        "why": str(case.get("why", "")),
        "group": str(case.get("class", "")),
        "issues": _issues(case),
    }
    if run.known_gaps is None:
        return CaseResult(
            passed=False,
            misses=["no gaps were recorded: run python -m evals.design.gaps on a full run"],
            **base,
        )
    items = run.violations()
    found = gaps_in(items)
    new = sorted(found - run.known_gaps)
    closed = sorted(run.known_gaps - found) if run.full else []
    first: dict[Gap, Mapping[str, Any]] = {}
    for item in items:
        first.setdefault(gap(item), item)
    lines = [
        f"{rule} is now broken on {route} by {location(first[(rule, route, owner)])}: "
        f"{first[(rule, route, owner)]['detail']}. The rule, "
        f"{_standard({'rule': rule}, run.rules) or rule}."
        for rule, route, owner in new
    ]
    evidence = [f"new: {line}" for line in lines] + [
        f"closed, so record the gaps again to keep it closed: {rule} on {route} by {owner}"
        for rule, route, owner in closed
    ]
    return CaseResult(
        passed=not new,
        misses=lines[:NEW_GAPS_IN_MISS]
        + ([f"and {len(lines) - NEW_GAPS_IN_MISS} more"] if len(lines) > NEW_GAPS_IN_MISS else []),
        measurements=[
            Measurement("new_gaps", float(len(new)), "gaps"),
            Measurement("open_gaps", float(len(found & run.known_gaps)), "gaps"),
            Measurement("closed_gaps", float(len(closed)), "gaps"),
        ],
        evidence="\n".join(evidence[:60]),
        **base,
    )


def _crash_case(case: Mapping[str, Any], run: Run) -> CaseResult:
    renders = run.results["renders"]
    crashed = list(renders["boundaries"])
    messages = [
        f"{error['route']}: {error['message']}"
        for error in renders["pageErrors"]
        if error["message"].startswith("error boundary")
    ]
    misses = (
        [
            "An error boundary replaced the page or a section of it while it rendered the "
            f"suite's fixtures: {'; '.join(messages[:LOCATIONS_IN_MISS]) or ', '.join(crashed)}"
        ]
        if crashed
        else []
    )
    return CaseResult(
        id=str(case["id"]),
        passed=not crashed,
        why=str(case.get("why", "")),
        group=str(case.get("class", "")),
        misses=misses,
        measurements=[Measurement("crashed_pages", float(len(crashed)), "pages")],
        evidence="\n".join(messages[:LOCATIONS_IN_EVIDENCE]),
        issues=_issues(case),
    )


def _coverage_case(case: Mapping[str, Any], run: Run) -> CaseResult:
    renders = run.results["renders"]
    unfinished = list(renders["unfinished"])
    redirects = [f"{item['route']} -> {item['to']}" for item in renders["redirected"]]
    unmocked = [
        f"{item['endpoint']} ({', '.join(item['routes'][:3])})" for item in renders["unmocked"]
    ]
    lines = [f"redirected: {line}" for line in redirects] + [
        f"unmocked: {line}" for line in unmocked
    ]
    misses = []
    if unfinished:
        misses.append(
            f"{_plural(len(unfinished), 'render')} did not finish, so their pages went "
            f"unmeasured: {', '.join(unfinished[:5])}"
        )
    if not renders.get("pinnedFonts", False):
        misses.append(
            "some pages were laid out in the system's fonts, not the pinned DejaVu faces, "
            "so their layout counts are not comparable with the baseline"
        )
    return CaseResult(
        id=str(case["id"]),
        passed=not misses,
        why=str(case.get("why", "")),
        group=str(case.get("class", "")),
        misses=misses,
        measurements=[
            Measurement("renders", float(renders["planned"]), "renders"),
            Measurement("measured", float(renders["measured"]), "renders"),
            Measurement("redirected_routes", float(len(redirects)), "routes"),
            Measurement("unmocked_endpoints", float(len(unmocked)), "endpoints"),
            Measurement("render_seconds_mean", renders["ms"]["mean"] / 1000.0, "s"),
        ],
        evidence="\n".join(lines[:40]),
        issues=_issues(case),
    )


def _visual_case(case: Mapping[str, Any], run: Run) -> CaseResult:
    measurements = []
    misses = []
    lines = []
    for check in run.results.get("visual", []):
        stem = str(check["baseline"]).removesuffix(".png")
        if check["status"] == "compared":
            ratio = float(check["ratio"])
            measurements.append(Measurement(f"{stem}.pixel_diff", ratio, "fraction"))
            lines.append(f"{stem}: {ratio:.4%} of 4px blocks differ from the approved baseline")
        elif check["status"] == "missing":
            misses.append(
                f"{stem} has no approved baseline in frontend/design-eval/baselines: "
                "approve one as the design-loop skill says"
            )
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
        issues=_issues(case),
    )


def _static_case(case: Mapping[str, Any], run: Run) -> CaseResult:
    static = run.results.get("static")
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
        issues=_issues(case),
    )


def score(run: Run, cases: Sequence[Mapping[str, Any]]) -> list[CaseResult]:
    """One case result per selected case."""
    scored = []
    for case in cases:
        kind = case["kind"]
        if kind == "gate" and "rule" in case:
            scored.append(_rule_case(case, run))
        elif kind == "gaps":
            scored.append(_new_gaps_case(case, run))
        elif kind == "crash":
            scored.append(_crash_case(case, run))
        elif kind == "coverage":
            scored.append(_coverage_case(case, run))
        elif kind == "visual":
            scored.append(_visual_case(case, run))
        elif kind == "static":
            scored.append(_static_case(case, run))
        else:
            raise ValueError(
                f"design case {case['id']} has a kind the scorer does not know: {kind}"
            )
    return scored
