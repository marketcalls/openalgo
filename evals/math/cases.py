"""How a math case is written and judged: named checks against written-out expected values.

A case is a function that fills a :class:`Check`. Every numeric check records
a measurement with its expected value, and the case is judged by the same
tolerance the suite's thresholds file sets for that measurement, so the case
verdict and the tolerance outcome can never disagree. A measurement no
tolerance covers fails its case: every formula family carries a written
reason for how close is close enough.
"""

from __future__ import annotations

import fnmatch
import json
import math
import time
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from evals.common import thresholds
from evals.common.context import SuiteContext
from evals.common.results import CaseResult, Measurement, SuiteResult

DATA = Path(__file__).resolve().parent / "data"
REPO = Path(__file__).resolve().parents[2]

#: What a case body may raise and still come back as a failed case rather than
#: stopping the suite: the errors arithmetic, parsing and the code under test raise.
CASE_ERRORS: tuple[type[Exception], ...] = (
    ArithmeticError,
    AssertionError,
    AttributeError,
    ImportError,
    LookupError,
    OSError,
    RuntimeError,
    TypeError,
    ValueError,
)


def load(name: str) -> Any:
    """A data file of the math suites, ``evals/math/data/<name>.json``."""
    return json.loads((DATA / f"{name}.json").read_text(encoding="utf-8"))


class Tolerances:
    """The suite's tolerance entries, matched by measurement name as the thresholds file names them."""

    def __init__(self, entries: Sequence[Mapping[str, Any]]) -> None:
        self.entries = tuple(entries)

    @classmethod
    def of(cls, suite: str) -> Tolerances:
        return cls(thresholds.load(suite).tolerance)

    def allowed(self, full_name: str, expected: float) -> float | None:
        """The strictest allowance of the entries that match, since the run checks every one."""
        allowances = [
            float(entry.get("abs", 0.0)) + float(entry.get("rel", 0.0)) * abs(expected)
            for entry in self.entries
            if fnmatch.fnmatchcase(full_name, str(entry["measurement"]))
        ]
        return min(allowances) if allowances else None


@dataclass
class Check:
    """One case's measurements and the reasons it failed."""

    id: str
    tolerances: Tolerances
    measurements: list[Measurement] = field(default_factory=list)
    misses: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def near(self, name: str, value: float | None, expected: float, unit: str = "") -> bool:
        """``value`` within the tolerance the thresholds file sets for ``<case id>.<name>``."""
        if value is None or not math.isfinite(float(value)):
            self.misses.append(f"{name}: no finite value (expected {expected:.10g})")
            return False
        found = float(value)
        self.measurements.append(Measurement(name, found, unit, float(expected)))
        allowed = self.tolerances.allowed(f"{self.id}.{name}", float(expected))
        if allowed is None:
            self.misses.append(f"{name}: no tolerance in the thresholds file covers it")
            return False
        error = abs(found - float(expected))
        if error > allowed:
            self.misses.append(
                f"{name} {found:.10g}, expected {expected:.10g} (off by {error:.3g}, allowed {allowed:.3g})"
            )
            return False
        return True

    def count(self, name: str, value: int, unit: str) -> None:
        """A count a ratchet holds at or under its baseline; it has no expected value of its own."""
        self.measurements.append(Measurement(name, float(value), unit))

    def same(self, what: str, value: object, expected: object) -> bool:
        if value != expected:
            self.misses.append(f"{what} {value!r}, expected {expected!r}")
            return False
        return True

    def holds(self, what: str, condition: bool) -> bool:
        if not condition:
            self.misses.append(what)
        return condition

    def note(self, text: str) -> None:
        self.notes.append(text)


@dataclass(frozen=True)
class Spec:
    """A case: its id, why it exists, the bug class it guards and the issues behind it."""

    id: str
    why: str
    bug_class: str
    body: Callable[[Check], None]
    issues: tuple[int, ...] = ()


def run_case(spec: Spec, tolerances: Tolerances) -> CaseResult:
    check = Check(spec.id, tolerances)
    started = time.perf_counter()
    try:
        spec.body(check)
    except CASE_ERRORS as exc:
        check.misses.append(f"raised {type(exc).__name__}: {str(exc)[:300]}")
    return CaseResult(
        id=spec.id,
        passed=not check.misses,
        why=spec.why,
        group=spec.bug_class,
        misses=check.misses,
        measurements=check.measurements,
        evidence="; ".join(check.notes)[:1500],
        issues=list(spec.issues),
        seconds=round(time.perf_counter() - started, 4),
    )


def run_suite(ctx: SuiteContext, specs: Iterable[Spec]) -> SuiteResult:
    """Every wanted case of ``specs``, judged by the suite's own tolerances."""
    tolerances = Tolerances.of(ctx.suite)
    cases = [run_case(spec, tolerances) for spec in specs if ctx.wants(spec.id, spec.issues)]
    duplicates = sorted({case.id for case in cases if [c.id for c in cases].count(case.id) > 1})
    if duplicates:
        raise ValueError(f"case ids used twice: {duplicates}")
    return SuiteResult(ctx.suite, ctx.area, ctx.tier, cases=cases)


def contract(symbol: str, exchange: str, name: str, **fields: Any) -> dict[str, Any]:
    """A symbol master row; ``fields`` give lotsize, tick_size, expiry and the rest."""
    return {
        "symbol": symbol,
        "brsymbol": symbol,
        "name": name,
        "exchange": exchange,
        "brexchange": exchange,
        "token": symbol,
        **fields,
    }


def seed_symbols(*rows: Mapping[str, Any]) -> None:
    """Add each row to the scratch symbol master once."""
    from database.symbol import Base, SymToken, db_session, engine

    Base.metadata.create_all(engine)
    for row in rows:
        if SymToken.query.filter_by(symbol=row["symbol"], exchange=row["exchange"]).first() is None:
            db_session.add(SymToken(**row))
    db_session.commit()
    db_session.remove()


@contextmanager
def swapped(*targets: tuple[Any, str, Any]) -> Iterator[None]:
    """Set each ``(owner, attribute, value)`` for the block and put the originals back."""
    saved = [(owner, name, getattr(owner, name)) for owner, name, _ in targets]
    try:
        for owner, name, value in targets:
            setattr(owner, name, value)
        yield
    finally:
        for owner, name, original in reversed(saved):
            setattr(owner, name, original)
