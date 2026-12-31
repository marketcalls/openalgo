"""The login suite's checks, one function per case id, and what a check records.

A check drives the world through the routes a trader's browser, a device or a
broker uses, and writes down what it saw: a miss for each expectation that did
not hold, the measurements it made, and short notes a reader checks the
verdict against. The expected values come from the case's JSON, never from
the code under test.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from evals.common.results import Measurement


@dataclass
class Seen:
    """What one check saw."""

    misses: list[str] = field(default_factory=list)
    measurements: list[Measurement] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def expect(self, holds: bool, miss: str) -> bool:
        """Record ``miss`` unless ``holds``; returns ``holds``."""
        if not holds:
            self.misses.append(miss)
        return holds

    def note(self, text: str) -> None:
        self.notes.append(text)

    def measure(self, name: str, value: float, unit: str, expected: float | None = None) -> float:
        self.measurements.append(Measurement(name, round(float(value), 4), unit, expected))
        return value


Check = Callable[[Any, Mapping[str, Any], Seen], None]
CHECKS: dict[str, Check] = {}


def check(case_id: str) -> Callable[[Check], Check]:
    """Register the function that runs the case ``case_id``."""

    def register(function: Check) -> Check:
        if case_id in CHECKS:
            raise ValueError(f"two checks for {case_id}")
        CHECKS[case_id] = function
        return function

    return register


def load_all() -> dict[str, Check]:
    """Every check, by case id."""
    from evals.login.checks import (  # noqa: F401  # imported for their @check registrations
        api_keys,
        broker_login,
        broker_session,
        brute_force,
        credentials,
        devices,
        host,
        password,
        performance,
        sessions,
        totp,
    )

    return CHECKS
