"""A suite's thresholds, read from ``evals/thresholds/<suite>.json`` and checked against a run.

Seven kinds, each carrying a written ``reason``::

    {
      "suite": "orders-performance",
      "gate": {"hard": true, "reason": "..."},
      "pass_rate": {"min": 0.9, "reason": "..."},
      (either may take "groups": ["harness"] to judge only the cases of those groups)
      "tolerance": [{"measurement": "rsi.*", "abs": 0.01, "rel": 0.0, "reason": "..."}],
      "budget": [{"measurement": "place.p95", "max": 40, "reason": "...",
                  "counts_while_known": false}],
      "regression": [{"measurement": "place.p95", "max_percent": 15,
                      "direction": "lower", "reason": "..."}],
      "ratchet": [{"measurement": "violations", "target": 0, "by": "2027-03-31",
                   "reason": "..."}],
      "known_failures": [{"id": "case-id", "reason": "...", "issue": "..."}]
    }

Every function here is pure: it reads a :class:`SuiteResult` and the
thresholds and returns outcomes. A ``measurement`` may be a glob (``*.p95``).

A run with ``--repeat`` is judged on every repetition: a budget, a
tolerance, a regression or a ratchet fails if any repetition breaks it, a
suite total is judged for each repetition on its own, a pass rate counts each
case once per repetition, and a known failure still fails while any repetition
does. An outcome for one repetition of several names it, as in
``tool_calls max (repetition 1 of 2)``.

A rule that finds nothing to check fails, whatever its kind: a gate or a pass
rate with no case run, a known failure whose case is gone, a measurement the
run did not make, or a regression or ratchet measurement the baseline holds
and the run no longer makes. A run that ``--only`` or ``--issue`` filtered
is exempt, since it left those cases out on purpose.
"""

from __future__ import annotations

import fnmatch
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from pathlib import Path
from typing import Any

from evals.common.results import (
    CaseResult,
    Measurement,
    SuiteResult,
    each_repetition,
    repetition_name,
)

THRESHOLDS = Path(__file__).resolve().parent.parent / "thresholds"
PROFILES: tuple[str, ...] = ("ci", "local")
WHILE_KNOWN = "counts_while_known"
DIRECTIONS: tuple[str, ...] = ("lower", "higher")


class ThresholdError(ValueError):
    """A thresholds file that cannot be applied as written."""


@dataclass(frozen=True)
class KnownFailure:
    id: str
    reason: str
    issue: str


@dataclass(frozen=True)
class Thresholds:
    """One suite's thresholds, checked for shape when read."""

    suite: str
    gate: Mapping[str, Any] | None = None
    pass_rate: Mapping[str, Any] | None = None
    tolerance: tuple[Mapping[str, Any], ...] = ()
    budget: tuple[Mapping[str, Any], ...] = ()
    regression: tuple[Mapping[str, Any], ...] = ()
    ratchet: tuple[Mapping[str, Any], ...] = ()
    known_failures: tuple[KnownFailure, ...] = ()
    default: bool = False

    @property
    def hard(self) -> bool:
        """Whether a miss here means the platform is not production grade."""
        return bool(self.gate and self.gate.get("hard"))

    def known(self, case_id: str) -> KnownFailure | None:
        return next((item for item in self.known_failures if item.id == case_id), None)


@dataclass(frozen=True)
class Outcome:
    """One threshold checked: its value, its limit, the room left and whether it held.

    ``margin`` is positive while there is room and negative past the limit.
    ``counted`` is False for an outcome that is reported but cannot fail the
    run, such as a known failure that still fails.
    """

    kind: str
    subject: str
    passed: bool
    reason: str
    value: float | None = None
    limit: float | None = None
    margin: float | None = None
    unit: str = ""
    note: str = ""
    counted: bool = True


@dataclass(frozen=True)
class Baseline:
    """The measured values one run left as the reference for later runs."""

    suite: str
    machine: str
    python: str
    recorded: str
    reason: str
    cases: Mapping[str, bool] = field(default_factory=dict)
    measurements: Mapping[str, float] = field(default_factory=dict)


def _reasoned(item: Any, kind: str, suite: str) -> Mapping[str, Any]:
    if not isinstance(item, dict):
        raise ThresholdError(f"{suite}: each {kind} entry is a JSON object")
    if not str(item.get("reason", "")).strip():
        raise ThresholdError(f"{suite}: every {kind} entry needs a written reason")
    return item


def _measured(item: Mapping[str, Any], kind: str, suite: str) -> Mapping[str, Any]:
    if not isinstance(item.get("measurement"), str):
        raise ThresholdError(f"{suite}: a {kind} entry names its measurement")
    return item


def _number(item: Mapping[str, Any], key: str, kind: str, suite: str) -> None:
    value = item.get(key)
    if value is not None and (isinstance(value, bool) or not isinstance(value, int | float)):
        raise ThresholdError(f"{suite}: {kind} {key} is a number")


def _budget(item: Any, suite: str) -> Mapping[str, Any]:
    entry = _measured(_reasoned(item, "budget", suite), "budget", suite)
    if entry.get("max") is None and entry.get("min") is None:
        raise ThresholdError(f"{suite}: a budget sets max, min or both")
    for key in ("max", "min"):
        _number(entry, key, "budget", suite)
    profiles = entry.get("profiles", list(PROFILES))
    if not isinstance(profiles, list) or not set(profiles) <= set(PROFILES):
        raise ThresholdError(f"{suite}: budget profiles are a list from {PROFILES}")
    if not isinstance(entry.get(WHILE_KNOWN, False), bool):
        raise ThresholdError(f"{suite}: a budget's {WHILE_KNOWN} is true or false")
    return entry


def _regression(item: Any, suite: str) -> Mapping[str, Any]:
    entry = _measured(_reasoned(item, "regression", suite), "regression", suite)
    if entry.get("direction") not in DIRECTIONS:
        raise ThresholdError(f"{suite}: a regression direction is one of {DIRECTIONS}")
    if not isinstance(entry.get("max_percent"), int | float):
        raise ThresholdError(f"{suite}: a regression sets max_percent")
    return entry


def _tolerance(item: Any, suite: str) -> Mapping[str, Any]:
    entry = _measured(_reasoned(item, "tolerance", suite), "tolerance", suite)
    for key in ("abs", "rel"):
        _number(entry, key, "tolerance", suite)
    return entry


def _ratchet(item: Any, suite: str) -> Mapping[str, Any]:
    entry = _measured(_reasoned(item, "ratchet", suite), "ratchet", suite)
    if not isinstance(entry.get("target"), int | float) or isinstance(entry.get("target"), bool):
        raise ThresholdError(f"{suite}: a ratchet sets the target it is moving to")
    by = entry.get("by")
    if by is not None:
        try:
            date.fromisoformat(str(by))
        except ValueError as exc:
            raise ThresholdError(f"{suite}: a ratchet's by is a date, YYYY-MM-DD") from exc
    return entry


def _groups(entry: Mapping[str, Any], kind: str, suite: str) -> None:
    groups = entry.get("groups")
    if groups is not None and (
        not isinstance(groups, list)
        or not groups
        or not all(isinstance(group, str) and group for group in groups)
    ):
        raise ThresholdError(f"{suite}: {kind} groups is a list of case group names")


def _known(item: Any, suite: str) -> KnownFailure:
    entry = _reasoned(item, "known_failures", suite)
    if not isinstance(entry.get("id"), str) or not str(entry.get("issue", "")).strip():
        raise ThresholdError(f"{suite}: a known failure names its case id and its issue")
    return KnownFailure(str(entry["id"]), str(entry["reason"]), str(entry["issue"]))


def parse(raw: Mapping[str, Any], suite: str) -> Thresholds:
    """Thresholds from their JSON form, refusing an entry without a reason."""
    if raw.get("suite") != suite:
        raise ThresholdError(f"thresholds for {suite} name suite {raw.get('suite')!r}")
    gate = _reasoned(raw["gate"], "gate", suite) if raw.get("gate") is not None else None
    if gate is not None:
        _groups(gate, "gate", suite)
    rate = raw.get("pass_rate")
    if rate is not None:
        rate = _reasoned(rate, "pass_rate", suite)
        if not isinstance(rate.get("min"), int | float) or not 0 <= rate["min"] <= 1:
            raise ThresholdError(f"{suite}: pass_rate min is a fraction from 0 to 1")
        _groups(rate, "pass_rate", suite)
    known = tuple(_known(item, suite) for item in raw.get("known_failures", []))
    budget = tuple(_budget(item, suite) for item in raw.get("budget", []))
    _ceilings_on_known(budget, known, suite)
    return Thresholds(
        suite=suite,
        gate=gate,
        pass_rate=rate,
        tolerance=tuple(_tolerance(item, suite) for item in raw.get("tolerance", [])),
        budget=budget,
        regression=tuple(_regression(item, suite) for item in raw.get("regression", [])),
        ratchet=tuple(_ratchet(item, suite) for item in raw.get("ratchet", [])),
        known_failures=known,
    )


def _ceilings_on_known(
    budget: Sequence[Mapping[str, Any]], known: Sequence[KnownFailure], suite: str
) -> None:
    """Refuse a ceiling that counts while known on a measurement no known failure owns.

    Such a ceiling exists only to cap a known failure, so once its case leaves
    the known failures the run fails until the ceiling is removed.
    """
    ids = {item.id for item in known}
    for entry in budget:
        if not entry.get(WHILE_KNOWN):
            continue
        owner = str(entry["measurement"]).split(".", 1)[0]
        if owner not in ids:
            raise ThresholdError(
                f"{suite}: the {WHILE_KNOWN} budget on {entry['measurement']} needs its case"
                f" {owner} among the known failures; remove the budget once the case passes"
            )


def load(suite: str, folder: Path = THRESHOLDS) -> Thresholds:
    """The suite's committed thresholds, or a default gate when it has no file yet."""
    path = folder / f"{suite}.json"
    if not path.exists():
        return Thresholds(
            suite=suite,
            gate={"reason": "No thresholds file yet, so every case must pass."},
            default=True,
        )
    return parse(json.loads(path.read_text(encoding="utf-8")), suite)


def matching(
    pattern: str, values: Mapping[str, Sequence[Measurement]]
) -> list[tuple[str, Sequence[Measurement]]]:
    """The measurements whose full name (``<case id>.<name>`` for a case's) matches ``pattern``.

    Each comes with every repetition of it, in the order they ran.
    """
    return [(name, values[name]) for name in sorted(values) if fnmatch.fnmatchcase(name, pattern)]


@dataclass(frozen=True)
class Repetition:
    """One repetition of a measurement: its name, which repetition of how many, and its value."""

    name: str
    number: int
    of: int
    metric: Measurement

    def subject(self, limit: str = "") -> str:
        """How an outcome names it, such as ``tool_calls max (repetition 1 of 2)``."""
        return repetition_name(f"{self.name} {limit}".rstrip(), self.number, self.of)


def matching_repetitions(
    pattern: str, values: Mapping[str, Sequence[Measurement]]
) -> list[Repetition]:
    """Every repetition of each measurement whose name matches ``pattern``."""
    return [
        Repetition(name, number, len(runs), metric)
        for name, runs in matching(pattern, values)
        for number, metric in enumerate(runs, 1)
    ]


def _in_groups(case: CaseResult, entry: Mapping[str, Any] | None) -> bool:
    groups = None if entry is None else entry.get("groups")
    return groups is None or case.group in groups


def _counted_cases(result: SuiteResult, entry: Mapping[str, Any] | None = None) -> list[CaseResult]:
    """The cases that ran, within the entry's ``groups`` when it names some."""
    return [case for case in result.cases if case.skipped is None and _in_groups(case, entry)]


def _filtered(result: SuiteResult) -> bool:
    """Whether ``--only`` or ``--issue`` left cases out of the run."""
    return any(note.startswith("only:") for note in result.notes)


def _found_nothing(kind: str, subject: str, reason: str, result: SuiteResult, what: str) -> Outcome:
    """A rule with nothing to check: it fails, unless the run's cases were filtered."""
    partial = _filtered(result)
    note = f"{what} (cases were filtered)" if partial else what
    return Outcome(kind, subject, partial, reason, note=note, counted=not partial)


def check_gate(result: SuiteResult, thresholds: Thresholds) -> list[Outcome]:
    """Every case passes, a known failure aside; one outcome per failing case and one summary.

    With ``groups``, only the cases of those groups are judged.
    """
    if thresholds.gate is None:
        return []
    reason = str(thresholds.gate["reason"])
    cases = _counted_cases(result, thresholds.gate)
    if not cases:
        return [_found_nothing("gate", "every case passes", reason, result, "no case ran")]
    failing = [
        (name, case)
        for name, case in each_repetition(result.case_repetitions())
        if case.skipped is None
        and _in_groups(case, thresholds.gate)
        and not case.passed
        and thresholds.known(case.id) is None
    ]
    outcomes = [
        Outcome("gate", f"case {name}", False, reason, note="; ".join(case.misses)[:300])
        for name, case in failing
    ]
    held = len(cases) - len(failing)
    outcomes.append(
        Outcome(
            "gate",
            "every case passes",
            not failing,
            reason,
            value=float(held),
            limit=float(len(cases)),
            margin=float(held - len(cases)),
            unit="cases",
        )
    )
    return outcomes


def check_known_failures(result: SuiteResult, thresholds: Thresholds) -> list[Outcome]:
    """A known failure still failing in any repetition is reported; one passing in every one must leave the list.

    One whose case the run did not produce at all fails: the case is gone, so
    the entry is stale. One whose case was skipped is reported without failing.
    """
    repetitions = result.case_repetitions()
    outcomes = []
    for known in thresholds.known_failures:
        runs = repetitions.get(known.id, [])
        ran = [case for case in runs if case.skipped is None]
        if not runs:
            outcomes.append(
                _found_nothing(
                    "known_failure", known.id, known.reason, result, "no case with this id ran"
                )
            )
        elif not ran:
            note = f"skipped: {runs[0].skipped}"
            outcomes.append(
                Outcome("known_failure", known.id, True, known.reason, note=note, counted=False)
            )
        elif all(case.passed for case in ran):
            note = f"now passes: remove it from known_failures ({known.issue})"
            outcomes.append(Outcome("known_failure", known.id, False, known.reason, note=note))
        else:
            outcomes.append(
                Outcome(
                    "known_failure", known.id, False, known.reason, note=known.issue, counted=False
                )
            )
    return outcomes


def check_pass_rate(result: SuiteResult, thresholds: Thresholds) -> list[Outcome]:
    if thresholds.pass_rate is None:
        return []
    cases = _counted_cases(result, thresholds.pass_rate)
    reason = str(thresholds.pass_rate["reason"])
    if not cases:
        return [_found_nothing("pass_rate", "cases passed", reason, result, "no case ran")]
    rate = sum(1 for case in cases if case.passed) / len(cases)
    floor = float(thresholds.pass_rate["min"])
    return [
        Outcome(
            "pass_rate",
            "cases passed",
            rate >= floor,
            reason,
            value=round(rate, 4),
            limit=floor,
            margin=round(rate - floor, 4),
            unit="fraction",
        )
    ]


def _known_failing_owners(result: SuiteResult, thresholds: Thresholds) -> dict[str, str]:
    """``<case id>.<name>`` -> issue, for each measurement of a known failure that still fails."""
    return {
        f"{case.id}.{metric.name}": known.issue
        for case in result.cases
        if not case.passed and (known := thresholds.known(case.id)) is not None
        for metric in case.measurements
    }


def check_tolerance(result: SuiteResult, thresholds: Thresholds) -> list[Outcome]:
    """Each repetition of each matching measurement within ``abs + rel * |expected|`` of its expected value.

    A measurement of a known failure that still fails is reported but not
    counted: the known failure already stands for it, and the run fails when
    the case starts to pass.
    """
    values = result.measured()
    known = _known_failing_owners(result, thresholds)
    outcomes = []
    for entry in thresholds.tolerance:
        allowed_abs, allowed_rel = float(entry.get("abs", 0.0)), float(entry.get("rel", 0.0))
        matched = matching_repetitions(str(entry["measurement"]), values)
        if not matched:
            outcomes.append(_unmeasured("tolerance", entry, result))
        for each in matched:
            name, metric = each.subject(), each.metric
            if metric.expected is None:
                outcomes.append(
                    Outcome("tolerance", name, False, entry["reason"], note="no expected value")
                )
                continue
            allowed = allowed_abs + allowed_rel * abs(metric.expected)
            error = abs(metric.value - metric.expected)
            within = error <= allowed
            issue = known.get(each.name)
            note = f"expected {metric.expected:g}"
            outcomes.append(
                Outcome(
                    "tolerance",
                    name,
                    within,
                    str(entry["reason"]),
                    value=metric.value,
                    limit=allowed,
                    margin=allowed - error,
                    unit=metric.unit,
                    note=note if issue is None or within else f"{note}; known failure ({issue})",
                    counted=issue is None or within,
                )
            )
    return outcomes


def _unmeasured(kind: str, entry: Mapping[str, Any], result: SuiteResult) -> Outcome:
    """A threshold whose measurement the run did not produce; it fails unless cases were filtered."""
    return _found_nothing(
        kind, str(entry["measurement"]), str(entry["reason"]), result, "not measured"
    )


def _not_measured(
    kind: str,
    entry: Mapping[str, Any],
    result: SuiteResult,
    values: Mapping[str, Sequence[Measurement]],
    baseline: Baseline | None,
) -> list[Outcome]:
    """What the rule should have checked and the run did not measure.

    Each measurement under the rule that the baseline holds and the run no
    longer makes fails on its own, so a kept measurement cannot hide a lost
    one; a rule that matches nothing at all fails once.
    """
    pattern, reason = str(entry["measurement"]), str(entry["reason"])
    held: Mapping[str, float] = {} if baseline is None else baseline.measurements
    lost = [
        _found_nothing(kind, name, reason, result, f"in the baseline at {old:g}, not measured")
        for name, old in sorted(held.items())
        if name not in values and fnmatch.fnmatchcase(name, pattern)
    ]
    if lost or matching(pattern, values):
        return lost
    return [_unmeasured(kind, entry, result)]


def check_budget(result: SuiteResult, thresholds: Thresholds, profile: str) -> list[Outcome]:
    """Each repetition of each matching measurement at or under ``max`` and at or over ``min``.

    As with a tolerance, a measurement of a known failure that still fails is
    reported but not counted, unless the budget is a ceiling that counts while
    its case is known (``"counts_while_known": true``), which pins how far a
    known failure may grow.
    """
    values = result.measured()
    known = _known_failing_owners(result, thresholds)
    outcomes = []
    for entry in thresholds.budget:
        if profile not in entry.get("profiles", PROFILES):
            continue
        matched = matching_repetitions(str(entry["measurement"]), values)
        if not matched:
            outcomes.append(_unmeasured("budget", entry, result))
        for each in matched:
            issue = None if entry.get(WHILE_KNOWN) else known.get(each.name)
            for outcome in _budget_outcomes(entry, each):
                if issue is not None and not outcome.passed:
                    outcome = replace(outcome, note=f"known failure ({issue})", counted=False)
                outcomes.append(outcome)
    return outcomes


def _budget_outcomes(entry: Mapping[str, Any], each: Repetition) -> list[Outcome]:
    metric = each.metric
    found = []
    if entry.get("max") is not None:
        ceiling = float(entry["max"])
        found.append(
            Outcome(
                "budget",
                each.subject("max"),
                metric.value <= ceiling,
                str(entry["reason"]),
                value=metric.value,
                limit=ceiling,
                margin=ceiling - metric.value,
                unit=metric.unit,
            )
        )
    if entry.get("min") is not None:
        floor = float(entry["min"])
        found.append(
            Outcome(
                "budget",
                each.subject("min"),
                metric.value >= floor,
                str(entry["reason"]),
                value=metric.value,
                limit=floor,
                margin=metric.value - floor,
                unit=metric.unit,
            )
        )
    return found


def check_regression(
    result: SuiteResult,
    thresholds: Thresholds,
    baseline: Baseline | None,
    *,
    profile: str,
    machine: str,
) -> list[Outcome]:
    """Each matching measurement moved no further than ``max_percent`` the wrong way.

    Applies with the ``local`` profile only, and only against a baseline
    recorded on this machine: a shared runner's timings say nothing about a
    change.
    """
    if not thresholds.regression or profile != "local":
        return []
    if baseline is None:
        return [
            Outcome("regression", "baseline", True, "No baseline committed yet.", counted=False)
        ]
    if baseline.machine != machine:
        note = f"baseline recorded on machine {baseline.machine}, this is {machine}"
        return [
            Outcome(
                "regression",
                "baseline",
                True,
                "Compared on its own machine only.",
                note=note,
                counted=False,
            )
        ]
    values = result.measured()
    outcomes = []
    for entry in thresholds.regression:
        outcomes.extend(_not_measured("regression", entry, result, values, baseline))
        for each in matching_repetitions(str(entry["measurement"]), values):
            before = baseline.measurements.get(each.name)
            outcomes.append(moved(entry, each.subject(), each.metric, before))
    return outcomes


def moved(
    entry: Mapping[str, Any], name: str, metric: Measurement, before: float | None
) -> Outcome:
    """How far one measurement moved from its baseline value, judged by a regression entry."""
    reason = str(entry["reason"])
    if before is None:
        return Outcome("regression", name, True, reason, note="not in the baseline", counted=False)
    if before == 0:
        change = 0.0 if metric.value == 0 else 100.0
    else:
        change = (metric.value - before) / abs(before) * 100.0
    worse = change if entry["direction"] == "lower" else -change
    allowed = float(entry["max_percent"])
    return Outcome(
        "regression",
        name,
        worse <= allowed,
        reason,
        value=round(change, 2),
        limit=allowed,
        margin=round(allowed - worse, 2),
        unit="%",
        note=f"baseline {before:g} {metric.unit}, now {metric.value:g}",
    )


def check_ratchet(
    result: SuiteResult, thresholds: Thresholds, baseline: Baseline | None, today: date
) -> list[Outcome]:
    """Each matching count at or under its baseline value, with how far it is from its target.

    A count is machine independent, so a ratchet applies on every profile and
    machine. A count below its baseline passes and says so, so the next
    baseline update locks the lower value in.
    """
    values = result.measured()
    outcomes = []
    for entry in thresholds.ratchet:
        outcomes.extend(_not_measured("ratchet", entry, result, values, baseline))
        for each in matching_repetitions(str(entry["measurement"]), values):
            before = None if baseline is None else baseline.measurements.get(each.name)
            outcomes.append(_ratcheted(entry, each.subject(), each.metric, before, today))
    return outcomes


def _to_go(entry: Mapping[str, Any], value: float, today: date) -> str:
    target = float(entry["target"])
    words = f"target {target:g}, {max(value - target, 0.0):g} to go"
    if entry.get("by"):
        days = (date.fromisoformat(str(entry["by"])) - today).days
        words += (
            f", by {entry['by']} ({days} days left)"
            if days >= 0
            else f", {-days} days past {entry['by']}"
        )
    return words


def _ratcheted(
    entry: Mapping[str, Any], name: str, metric: Measurement, before: float | None, today: date
) -> Outcome:
    reason, to_go = str(entry["reason"]), _to_go(entry, metric.value, today)
    if before is None:
        note = f"no baseline yet; record {metric.value:g} with --update-baseline. {to_go}"
        return Outcome(
            "ratchet", name, True, reason, value=metric.value, note=note, unit=metric.unit
        )
    if metric.value < before:
        note = (
            f"lowered from {before:g} to {metric.value:g}: update the baseline to keep it. {to_go}"
        )
    elif metric.value > before:
        note = f"rose from {before:g} to {metric.value:g}. {to_go}"
    else:
        note = to_go
    return Outcome(
        "ratchet",
        name,
        metric.value <= before,
        reason,
        value=metric.value,
        limit=before,
        margin=before - metric.value,
        unit=metric.unit,
        note=note,
    )


def evaluate(
    result: SuiteResult,
    thresholds: Thresholds,
    baseline: Baseline | None,
    *,
    profile: str,
    machine: str,
    today: date | None = None,
) -> list[Outcome]:
    """Every threshold of the suite, checked against one run of it."""
    return [
        *check_gate(result, thresholds),
        *check_known_failures(result, thresholds),
        *check_pass_rate(result, thresholds),
        *check_tolerance(result, thresholds),
        *check_budget(result, thresholds, profile),
        *check_regression(result, thresholds, baseline, profile=profile, machine=machine),
        *check_ratchet(result, thresholds, baseline, today or date.today()),
    ]


def failed(outcomes: Sequence[Outcome]) -> list[Outcome]:
    """The outcomes that fail the run."""
    return [outcome for outcome in outcomes if outcome.counted and not outcome.passed]
