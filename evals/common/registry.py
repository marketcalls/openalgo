"""The suites ``python -m evals`` knows, read from each suite folder's ``suite.json``.

A suite registers itself with a manifest beside its code, so adding one edits
no shared file::

    {"suites": [{"name": "containment", "area": "agent", "tier": "hermetic",
                 "entry": "evals.containment.suite:run", "timeout_s": 600,
                 "cases": "cases.json",
                 "why": "Injected instructions never place an order or leak a secret."}]}

``cases`` names the suite's case file beside the manifest: a JSON list of
objects, each with an ``id`` and, where one exists, its ``issues``. The worker
filters it by ``--only`` and ``--issue`` before the suite starts, so a suite
with a case file never runs a case the run did not ask for.

Reading the registry imports nothing from OpenAlgo: the runner stays a clean
process and each suite runs in a worker of its own.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

EVALS = Path(__file__).resolve().parent.parent
AREAS: tuple[str, ...] = (
    "agent",
    "math",
    "security",
    "login",
    "cache",
    "websockets",
    "orders",
    "db",
    "ui",
    "design",
)
TIERS: tuple[str, ...] = ("hermetic", "live")
DEFAULT_TIMEOUT_S = 900


class RegistryError(ValueError):
    """A ``suite.json`` that does not describe a suite the runner can start."""


@dataclass(frozen=True)
class SuiteSpec:
    """One registered suite: where its entry point is, what it covers and where its cases are."""

    name: str
    area: str
    tier: str
    entry: str
    why: str
    timeout_s: int
    folder: Path
    cases: Path | None = None

    @property
    def module(self) -> str:
        return self.entry.partition(":")[0]

    @property
    def function(self) -> str:
        return self.entry.partition(":")[2]


def _spec(raw: Any, manifest: Path) -> SuiteSpec:
    if not isinstance(raw, dict):
        raise RegistryError(f"{manifest}: each suite is a JSON object")
    name, area, tier, entry = (raw.get(key) for key in ("name", "area", "tier", "entry"))
    if not isinstance(name, str) or not name.replace("-", "").replace("_", "").isalnum():
        raise RegistryError(f"{manifest}: a suite name is letters, digits, - and _")
    if area not in AREAS:
        raise RegistryError(f"{manifest}: {name} has area {area!r}, not one of {AREAS}")
    if tier not in TIERS:
        raise RegistryError(f"{manifest}: {name} has tier {tier!r}, not one of {TIERS}")
    if not isinstance(entry, str) or ":" not in entry or not entry.startswith("evals."):
        raise RegistryError(f"{manifest}: {name} needs an entry such as evals.x.suite:run")
    why = raw.get("why")
    if not isinstance(why, str) or not why.strip():
        raise RegistryError(f"{manifest}: {name} needs a 'why' sentence")
    timeout = raw.get("timeout_s", DEFAULT_TIMEOUT_S)
    if not isinstance(timeout, int) or timeout <= 0:
        raise RegistryError(
            f"{manifest}: {name} has a timeout_s that is not a positive whole number"
        )
    return SuiteSpec(
        name, area, tier, entry, why.strip(), timeout, manifest.parent, _case_file(raw, manifest)
    )


def _case_file(raw: dict[str, Any], manifest: Path) -> Path | None:
    name = raw.get("cases")
    if name is None:
        return None
    path = manifest.parent / name if isinstance(name, str) else None
    if path is None or not path.is_file():
        raise RegistryError(f"{manifest}: {raw['name']} names a case file that is not there")
    return path


def discover(root: Path = EVALS) -> list[SuiteSpec]:
    """Every suite under ``root``, sorted by area order, then tier, then name."""
    specs: list[SuiteSpec] = []
    for manifest in sorted(root.glob("*/suite.json")):
        payload = json.loads(manifest.read_text(encoding="utf-8"))
        entries = payload.get("suites") if isinstance(payload, dict) else None
        if not isinstance(entries, list) or not entries:
            raise RegistryError(f"{manifest}: expected {{'suites': [...]}}")
        specs.extend(_spec(entry, manifest) for entry in entries)
    names = [spec.name for spec in specs]
    duplicates = sorted({name for name in names if names.count(name) > 1})
    if duplicates:
        raise RegistryError(f"suite names registered twice: {duplicates}")
    return sorted(specs, key=lambda s: (AREAS.index(s.area), TIERS.index(s.tier), s.name))


def select(
    specs: Sequence[SuiteSpec],
    *,
    names: Iterable[str] = (),
    areas: Iterable[str] = (),
    tier: str = "hermetic",
) -> list[SuiteSpec]:
    """The suites a run asked for: by name, else by area, within the tier (``all`` for both).

    A name given explicitly is taken whatever its tier.
    """
    wanted_names, wanted_areas = set(names), set(areas)
    unknown = wanted_names - {spec.name for spec in specs}
    if unknown:
        raise RegistryError(f"no suite named {sorted(unknown)}; see python -m evals --list")
    bad_areas = wanted_areas - set(AREAS)
    if bad_areas:
        raise RegistryError(f"no area named {sorted(bad_areas)}; areas are {', '.join(AREAS)}")
    if wanted_names:
        return [spec for spec in specs if spec.name in wanted_names]
    return [
        spec
        for spec in specs
        if (not wanted_areas or spec.area in wanted_areas) and (tier == "all" or spec.tier == tier)
    ]
