"""The committed baselines in ``evals/baselines/<suite>.json``: read, and written only with a reason.

A baseline records what one run measured and on what: the machine (a digest
of its name, never the name), the Python version and the date. A regression
threshold compares later runs on the same machine with it; a ratchet compares
every run with it, and a ratchet's value may only go down unless the update
says it raises one.

An update never loosens a bound in silence. Every check runs before any file
is written, and the update is refused when the run fails a threshold scored
against the baseline it would write, when a ratchet rises without
``--raise-ratchet``, or when it would let go of a ratchet or regression
measurement of the old baseline that ``--drop-baseline`` does not name. A
regression timing belongs to the machine that recorded it, so an update on
another machine lets go of it too. What an update does loosen is listed under
``loosened`` in the new file and flagged on the scorecard.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import platform
from collections.abc import Collection, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path
from typing import Any, Literal

from evals.common.results import SuiteResult
from evals.common.thresholds import Baseline, Thresholds, evaluate, failed, matching, moved

BASELINES = Path(__file__).resolve().parent.parent / "baselines"
MIN_REASON_CHARS = 12


class BaselineRefused(ValueError):
    """An update the rules do not allow: no reason, a partial or failing run, or a loosened bound."""


def machine_id() -> str:
    """This machine, as a short digest of its name, its system and its processor count."""
    raw = f"{platform.node()}|{platform.system()}|{platform.machine()}|{os.cpu_count()}"
    return f"{platform.system().lower()}-{hashlib.sha256(raw.encode()).hexdigest()[:10]}"


def python_version() -> str:
    return platform.python_version()


def load(suite: str, folder: Path = BASELINES) -> Baseline | None:
    """The suite's committed baseline, or None when it has none yet."""
    path = folder / f"{suite}.json"
    if not path.exists():
        return None
    raw = json.loads(path.read_text(encoding="utf-8"))
    return Baseline(
        suite=str(raw["suite"]),
        machine=str(raw.get("machine", "")),
        python=str(raw.get("python", "")),
        recorded=str(raw.get("recorded", "")),
        reason=str(raw.get("reason", "")),
        cases={str(key): bool(value) for key, value in raw.get("cases", {}).items()},
        measurements={str(key): float(value) for key, value in raw.get("measurements", {}).items()},
    )


@dataclass(frozen=True)
class Loosened:
    """A bound an update loosened.

    A ratchet it raised, a measurement it let go of, or a regression it took
    past its limit.
    """

    kind: Literal["raised", "dropped", "regressed"]
    measurement: str
    before: float
    after: float | None
    how: str

    def describe(self, suite: str) -> str:
        if self.after is None:
            return f"{suite}: {self.measurement} {self.before:g} {self.how}"
        return f"{suite}: {self.measurement} {self.before:g} to {self.after:g}, {self.how}"


def _raised(result: SuiteResult, thresholds: Thresholds, before: Baseline | None) -> list[Loosened]:
    if before is None:
        return []
    values = result.measured()
    raised = []
    for entry in thresholds.ratchet:
        for name, runs in matching(str(entry["measurement"]), values):
            old, highest = before.measurements.get(name), max(metric.value for metric in runs)
            if old is not None and highest > old:
                raised.append(Loosened("raised", name, old, highest, "raised with --raise-ratchet"))
    return raised


def _let_go(
    result: SuiteResult, thresholds: Thresholds, before: Baseline | None, machine: str
) -> dict[str, tuple[float, str]]:
    """The ratchet and regression measurements of ``before`` a baseline of this run would not keep."""
    if before is None:
        return {}
    values = result.measured()
    bounds = [("ratchet", entry) for entry in thresholds.ratchet]
    bounds += [("regression", entry) for entry in thresholds.regression]
    lost: dict[str, tuple[float, str]] = {}
    for kind, entry in bounds:
        for name, old in before.measurements.items():
            if not fnmatch.fnmatchcase(name, str(entry["measurement"])):
                continue
            if name not in values:
                lost.setdefault(name, (old, "no longer measured"))
            elif kind == "regression" and before.machine != machine:
                lost.setdefault(name, (old, f"a timing from machine {before.machine}"))
    return dict(sorted(lost.items()))


def _regressed(
    result: SuiteResult, thresholds: Thresholds, before: Baseline | None, machine: str
) -> list[Loosened]:
    if before is None or before.machine != machine:
        return []
    values = result.measured()
    found = []
    for entry in thresholds.regression:
        limit = f"past its {float(entry['max_percent']):g}% regression limit"
        for name, (metric,) in matching(str(entry["measurement"]), values):
            old = before.measurements.get(name)
            if old is not None and not moved(entry, name, metric, old).passed:
                found.append(Loosened("regressed", name, old, metric.value, limit))
    return found


@dataclass(frozen=True)
class Update:
    """What ``--update-baseline`` was given: why, the commit, the profile, and what it may loosen."""

    reason: str
    commit: str
    profile: str
    raise_ratchet: bool = False
    drop: Collection[str] = ()


def updated(
    result: SuiteResult, thresholds: Thresholds, before: Baseline | None, update: Update
) -> dict[str, Any]:
    """The new baseline file's content for one suite's run, or :class:`BaselineRefused`."""
    if len(update.reason.strip()) < MIN_REASON_CHARS:
        raise BaselineRefused("a baseline moves only with a written reason (--reason)")
    if result.error or result.skipped:
        raise BaselineRefused(f"{result.suite} did not run to its end, so it sets no baseline")
    if any(note.startswith("only:") for note in result.notes):
        raise BaselineRefused(f"{result.suite} ran some of its cases only (--only)")
    if repeated := result.repeated():
        raise BaselineRefused(
            f"{result.suite} ran {', '.join(repeated[:3])} more than once (--repeat); "
            "a baseline records one run of each case"
        )
    machine = machine_id()
    after = Baseline(
        suite=result.suite,
        machine=machine,
        python=python_version(),
        recorded=date.today().isoformat(),
        reason=update.reason.strip(),
        cases={case.id: case.passed for case in result.cases if case.skipped is None},
        measurements={name: metric.value for name, (metric,) in sorted(result.measured().items())},
    )
    outcomes = evaluate(result, thresholds, after, profile=update.profile, machine=machine)
    if failures := failed(outcomes):
        names = ", ".join(f"{outcome.kind} {outcome.subject}" for outcome in failures[:3])
        raise BaselineRefused(
            f"{result.suite} fails {len(failures)} threshold(s), {names}, so it sets no baseline"
        )
    lost = _let_go(result, thresholds, before, machine)
    if kept := [
        f"{name} at {old:g}, {why}" for name, (old, why) in lost.items() if name not in update.drop
    ]:
        raise BaselineRefused(
            f"{result.suite} would let go of {'; '.join(kept)}: a ratchet or regression "
            "measurement goes only when --drop-baseline names it"
        )
    raised = _raised(result, thresholds, before)
    if raised and not update.raise_ratchet:
        names = ", ".join(
            f"{item.measurement} {item.before:g} to {item.after:g}" for item in raised
        )
        raise BaselineRefused(f"a ratchet only goes down; {names} needs --raise-ratchet")
    dropped = [
        Loosened("dropped", name, old, None, f"dropped with --drop-baseline ({why})")
        for name, (old, why) in lost.items()
    ]
    payload: dict[str, Any] = {
        "suite": after.suite,
        "recorded": after.recorded,
        "machine": after.machine,
        "python": after.python,
        "commit": update.commit,
        "reason": after.reason,
        "cases": dict(after.cases),
        "measurements": dict(after.measurements),
    }
    if loosened := [*raised, *dropped, *_regressed(result, thresholds, before, machine)]:
        payload["loosened"] = [asdict(item) for item in loosened]
    return payload


def write(payload: Mapping[str, Any], folder: Path = BASELINES) -> Path:
    """Replace the suite's baseline in one step, so a write that fails leaves the old file whole."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{payload['suite']}.json"
    temporary = path.with_name(f".{path.name}.tmp")
    try:
        temporary.write_text(json.dumps(payload, indent=1) + "\n", encoding="utf-8")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return path


def loosened_in(payloads: Sequence[Mapping[str, Any]]) -> list[str]:
    """Each bound an update loosened, for the scorecard to flag."""
    return [
        Loosened(**item).describe(payload["suite"])
        for payload in payloads
        for item in payload.get("loosened", [])
    ]


def unused_drops(payloads: Sequence[Mapping[str, Any]], drop: Collection[str]) -> list[str]:
    """The names ``--drop-baseline`` gave that no suite's update let go of."""
    let_go = {
        item["measurement"]
        for payload in payloads
        for item in payload.get("loosened", [])
        if item["kind"] == "dropped"
    }
    return sorted(set(drop) - let_go)
