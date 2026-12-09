"""What a suite run produces: cases with a verdict, measurements and evidence.

A suite's ``run(ctx)`` returns one :class:`SuiteResult`. It travels from the
worker process to the runner as JSON, so every field here is a plain value.

A case run more than once (``--repeat``) appears once per attempt, under the
same id. Every attempt is kept and judged: nothing here keeps only the last.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any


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


@dataclass
class SuiteResult:
    """A suite's cases, its own metrics and the time it took.

    ``error`` is set when the suite could not run to its end; the runner then
    fails it whatever its cases say. ``skipped`` is set when it did not run at
    all, such as a live suite without the live switch.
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

    def case_attempts(self) -> dict[str, list[CaseResult]]:
        """Every run of each case by id, in the order they ran."""
        return grouped((case.id, case) for case in self.cases)

    def measured(self) -> dict[str, list[Measurement]]:
        """Every measurement by name, each attempt in the order it ran.

        A suite metric goes by its own name, a case's by ``<case id>.<name>``.
        """
        named = [(metric.name, metric) for metric in self.metrics]
        named += [
            (f"{case.id}.{metric.name}", metric)
            for case in self.cases
            for metric in case.measurements
        ]
        return grouped(named)

    def repeated(self) -> list[str]:
        """The cases and measurements that ran more than once."""
        counts = [(name, len(runs)) for name, runs in self.case_attempts().items()]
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


def attempt_name(name: str, attempt: int, attempts: int) -> str:
    """``name`` for something run once, numbered for one run more often."""
    return name if attempts == 1 else f"{name} (attempt {attempt} of {attempts})"


def each_attempt[T](runs: Mapping[str, Sequence[T]]) -> list[tuple[str, T]]:
    """Every attempt under its own name, from :func:`grouped`."""
    return [
        (attempt_name(name, attempt, len(items)), item)
        for name, items in runs.items()
        for attempt, item in enumerate(items, 1)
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
    )
