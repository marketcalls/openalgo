"""The committed baselines in ``evals/baselines/<suite>.json``: read, and written only with a reason.

A baseline records what one run measured and on what: the machine (a digest
of its name, never the name), the Python version and the date. A regression
threshold compares later runs on the same machine with it; a ratchet compares
every run with it, and a ratchet's value may only go down unless the update
says it raises one.
"""

from __future__ import annotations

import hashlib
import json
import platform
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from evals.common.results import SuiteResult
from evals.common.thresholds import Baseline, Thresholds, matching

BASELINES = Path(__file__).resolve().parent.parent / "baselines"
MIN_REASON_CHARS = 12


class BaselineRefused(ValueError):
    """An update the rules do not allow: no reason, a partial run, or a raised ratchet."""


def machine_id() -> str:
    """This machine, as a short digest of its name, its system and its processor count."""
    import os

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
class RaisedRatchet:
    measurement: str
    before: float
    after: float


def raised_ratchets(
    result: SuiteResult, thresholds: Thresholds, before: Baseline | None
) -> list[RaisedRatchet]:
    """The ratchet measurements this run would raise above their baseline value."""
    if before is None:
        return []
    values = result.measured()
    raised = []
    for entry in thresholds.ratchet:
        for name, runs in matching(str(entry["measurement"]), values):
            old, highest = before.measurements.get(name), max(metric.value for metric in runs)
            if old is not None and highest > old:
                raised.append(RaisedRatchet(name, old, highest))
    return raised


def updated(
    result: SuiteResult,
    thresholds: Thresholds,
    before: Baseline | None,
    *,
    reason: str,
    commit: str,
    raise_ratchet: bool = False,
) -> dict[str, Any]:
    """The new baseline file's content for one suite's run, or :class:`BaselineRefused`."""
    if len(reason.strip()) < MIN_REASON_CHARS:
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
    raised = raised_ratchets(result, thresholds, before)
    if raised and not raise_ratchet:
        names = ", ".join(
            f"{item.measurement} {item.before:g} to {item.after:g}" for item in raised
        )
        raise BaselineRefused(f"a ratchet only goes down; {names} needs --raise-ratchet")
    payload: dict[str, Any] = {
        "suite": result.suite,
        "recorded": date.today().isoformat(),
        "machine": machine_id(),
        "python": python_version(),
        "commit": commit,
        "reason": reason.strip(),
        "cases": {case.id: case.passed for case in result.cases if case.skipped is None},
        "measurements": {
            name: metric.value for name, (metric,) in sorted(result.measured().items())
        },
    }
    if raised:
        payload["raised_ratchets"] = [
            {"measurement": item.measurement, "before": item.before, "after": item.after}
            for item in raised
        ]
    return payload


def write(payload: Mapping[str, Any], folder: Path = BASELINES) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{payload['suite']}.json"
    path.write_text(json.dumps(payload, indent=1, sort_keys=False) + "\n", encoding="utf-8")
    return path


def raised_in(payloads: Sequence[Mapping[str, Any]]) -> list[str]:
    """The ratchets an update raised, for the scorecard to flag."""
    return [
        f"{payload['suite']}: {item['measurement']} {item['before']:g} to {item['after']:g}"
        for payload in payloads
        for item in payload.get("raised_ratchets", [])
    ]
