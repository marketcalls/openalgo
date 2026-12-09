"""What a suite run produces: cases with a verdict, measurements and evidence.

A suite's ``run(ctx)`` returns one :class:`SuiteResult`. It travels from the
worker process to the runner as JSON, so every field here is a plain value.

A run with ``--repeat N`` runs the suite's cases N times: repetition k is the
k-th run of each case, and a case appears once per repetition under the same
id. Every repetition is kept and judged on its own: nothing here keeps only
the last, and nothing adds one repetition to another. A figure made from the
cases, such as the tool calls of the whole run, is a :class:`Total`, worked out
for each repetition here rather than by the suite.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

Combine = Literal["sum", "median"]
_COMBINES: dict[str, Combine] = {"sum": "sum", "median": "median"}
_COMBINE: dict[Combine, Callable[[Sequence[float]], float]] = {
    "sum": math.fsum,
    "median": statistics.median,
}


@dataclass(frozen=True)
class Measurement:
    """A named number with its unit.

    ``expected`` is set when the measurement has a reference value, as a math
    case does; a ``tolerance`` threshold compares the two.
    """

    name: str
    value: float
    unit: str
    expected: float | None = None


@dataclass
class CaseResult:
    """One case: whether it passed, why it exists, and what it saw.

    ``misses`` names every reason it failed, one sentence each. ``evidence``
    is a short text a reader can check the verdict against; a longer record
    goes to a file under the run's evidence folder, named by ``evidence_path``.
    ``artifacts`` lists further files a reader opens to see the case, such as
    screenshots with their violations drawn on, as paths relative to that folder.
    ``issues`` are the GitHub issue numbers the case guards against.
    """

    id: str
    passed: bool
    why: str = ""
    group: str = ""
    misses: list[str] = field(default_factory=list)
    measurements: list[Measurement] = field(default_factory=list)
    evidence: str = ""
    evidence_path: str | None = None
    artifacts: list[str] = field(default_factory=list)
    issues: list[int] = field(default_factory=list)
    seconds: float = 0.0
    skipped: str | None = None


@dataclass(frozen=True)
class Total:
    """A suite measurement made from one measurement of its cases, once per repetition.

    ``name`` is what thresholds call it, ``of`` the case measurement it is made
    from, and ``combine`` how: ``sum`` or ``median`` over the cases of one
    repetition.
    """

    name: str
    of: str
    combine: Combine
    unit: str


@dataclass
class SuiteResult:
    """A suite's cases, its own metrics, its totals and the time it took.

    ``metrics`` are figures no case makes, such as a performance run's
    percentiles; a figure made from the cases' own measurements is one of
    ``totals``, so a repeated run judges each repetition on its own. ``error``
    is set when the suite could not run to its end; the runner then fails it
    whatever its cases say. ``skipped`` is set when it did not run at all, such
    as a live suite without the live switch.
    """

    suite: str
    area: str
    tier: str
    cases: list[CaseResult] = field(default_factory=list)
    metrics: list[Measurement] = field(default_factory=list)
    seconds: float = 0.0
    skipped: str | None = None
    error: str | None = None
    notes: list[str] = field(default_factory=list)
    totals: list[Total] = field(default_factory=list)

    def case_repetitions(self) -> dict[str, list[CaseResult]]:
        """Every run of each case by id, one per repetition, in the order they ran."""
        return grouped((case.id, case) for case in self.cases)

    def repetitions(self) -> list[list[CaseResult]]:
        """The cases of each repetition: the k-th run of every case is in the k-th."""
        found: list[list[CaseResult]] = []
        for runs in self.case_repetitions().values():
            for number, case in enumerate(runs):
                if number == len(found):
                    found.append([])
                found[number].append(case)
        return found

    def total_values(self) -> list[tuple[str, Measurement]]:
        """Each total, once for each repetition that measured it, in repetition order."""
        found = []
        for total in self.totals:
            for cases in self.repetitions():
                values = [m.value for c in cases for m in c.measurements if m.name == total.of]
                if values:
                    value = round(_COMBINE[total.combine](values), 6)
                    found.append((total.name, Measurement(total.name, value, total.unit)))
        return found

    def measured(self) -> dict[str, list[Measurement]]:
        """Every measurement by name, one per repetition in the order they ran.

        A suite metric or total goes by its own name, a case's by
        ``<case id>.<name>``.
        """
        named = [(metric.name, metric) for metric in self.metrics]
        named += self.total_values()
        named += [
            (f"{case.id}.{metric.name}", metric)
            for case in self.cases
            for metric in case.measurements
        ]
        return grouped(named)

    def repeated(self) -> list[str]:
        """The cases and measurements that ran more than once."""
        counts = [(name, len(runs)) for name, runs in self.case_repetitions().items()]
        counts += [(name, len(runs)) for name, runs in self.measured().items()]
        return sorted(name for name, count in counts if count > 1)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def grouped[T](named: Iterable[tuple[str, T]]) -> dict[str, list[T]]:
    """Each name with every item that carries it, in order."""
    found: dict[str, list[T]] = {}
    for name, item in named:
        found.setdefault(name, []).append(item)
    return found


def repetition_name(name: str, number: int, repetitions: int) -> str:
    """``name`` for something run once, with its repetition for one run more often."""
    return name if repetitions == 1 else f"{name} (repetition {number} of {repetitions})"


def each_repetition[T](runs: Mapping[str, Sequence[T]]) -> list[tuple[str, T]]:
    """Every repetition under its own name, from :func:`grouped`."""
    return [
        (repetition_name(name, number, len(items)), item)
        for name, items in runs.items()
        for number, item in enumerate(items, 1)
    ]


def _measurement(raw: Mapping[str, Any]) -> Measurement:
    expected = raw.get("expected")
    return Measurement(
        name=str(raw["name"]),
        value=float(raw["value"]),
        unit=str(raw.get("unit", "")),
        expected=None if expected is None else float(expected),
    )


def _case(raw: Mapping[str, Any]) -> CaseResult:
    return CaseResult(
        id=str(raw["id"]),
        passed=bool(raw["passed"]),
        why=str(raw.get("why", "")),
        group=str(raw.get("group", "")),
        misses=[str(miss) for miss in raw.get("misses", [])],
        measurements=[_measurement(item) for item in raw.get("measurements", [])],
        evidence=str(raw.get("evidence", "")),
        evidence_path=raw.get("evidence_path"),
        artifacts=[str(path) for path in raw.get("artifacts", [])],
        issues=[int(number) for number in raw.get("issues", [])],
        seconds=float(raw.get("seconds", 0.0)),
        skipped=raw.get("skipped"),
    )


def _total(raw: Mapping[str, Any]) -> Total:
    combine = _COMBINES.get(str(raw["combine"]))
    if combine is None:
        raise ValueError(f"a total combines by {' or '.join(_COMBINES)}, not {raw['combine']!r}")
    return Total(str(raw["name"]), str(raw["of"]), combine, str(raw.get("unit", "")))


def suite_from_dict(raw: Mapping[str, Any]) -> SuiteResult:
    """A :class:`SuiteResult` read back from its JSON form."""
    return SuiteResult(
        suite=str(raw["suite"]),
        area=str(raw["area"]),
        tier=str(raw["tier"]),
        cases=[_case(item) for item in raw.get("cases", [])],
        metrics=[_measurement(item) for item in raw.get("metrics", [])],
        seconds=float(raw.get("seconds", 0.0)),
        skipped=raw.get("skipped"),
        error=raw.get("error"),
        notes=[str(note) for note in raw.get("notes", [])],
        totals=[_total(item) for item in raw.get("totals", [])],
    )
