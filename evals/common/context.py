"""What a suite's ``run(ctx)`` is handed: its scratch folder, its filters and its options."""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from evals.common.redact import scrub

LIVE_GATE = "OPENALGO_EVAL_LIVE"


@dataclass
class SuiteContext:
    """One suite run's surroundings.

    Attributes:
        suite: The suite's registered name.
        area: Its area.
        tier: ``hermetic`` or ``live``.
        profile: ``ci`` on a shared runner, ``local`` on a fixed machine.
        root: A scratch folder of its own, removed after the run; every
            database, log and vault the suite makes goes here.
        evidence_dir: Where evidence files go, ``<report folder>/evidence/<suite>``;
            a path a case names is relative to the report folder.
        only: The case ids asked for; empty means every case.
        issue: A GitHub issue number: run only the cases linked to it.
        options: The run's other settings, such as a live model to use.
        cases: The cases of the suite's case file (``"cases"`` in its
            ``suite.json``) that this run asked for, already filtered by
            ``only`` and ``issue``. The worker does not start the suite when
            a filter leaves none. Empty for a suite without a case file,
            which filters its own cases with :meth:`wants`.
    """

    suite: str
    area: str
    tier: str
    profile: str
    root: Path
    evidence_dir: Path
    only: frozenset[str] = frozenset()
    issue: int | None = None
    options: Mapping[str, str] = field(default_factory=dict)
    cases: tuple[Mapping[str, Any], ...] = ()
    _secrets: dict[str, str] = field(default_factory=dict)

    @property
    def live(self) -> bool:
        """Whether real accounts may be used: ``OPENALGO_EVAL_LIVE=1``."""
        return os.environ.get(LIVE_GATE) == "1"

    def say(self, line: str) -> None:
        """One progress line for the person running the suite; scrubbed like a report."""
        sys.stdout.write(self.scrub(f"[{self.suite}] {line}") + "\n")
        sys.stdout.flush()

    @property
    def filtered(self) -> bool:
        """Whether this run asked for some cases only, by id or by issue."""
        return bool(self.only) or self.issue is not None

    @property
    def filter_text(self) -> str:
        """The filter as the command line gave it, such as ``--issue 1591``."""
        parts = []
        if self.only:
            parts.append(f"--only {','.join(sorted(self.only))}")
        if self.issue is not None:
            parts.append(f"--issue {self.issue}")
        return " ".join(parts) or "no filter"

    def wants(self, case_id: str, issues: Sequence[int] = ()) -> bool:
        """Whether this run asked for the case, by id and by the issues it is linked to."""
        if self.only and case_id not in self.only:
            return False
        return self.issue is None or self.issue in issues

    def select(self, cases: Sequence[Mapping[str, Any]]) -> tuple[Mapping[str, Any], ...]:
        """The cases this run asked for, each a mapping with an ``id`` and optional ``issues``."""
        return tuple(case for case in cases if self.wants(str(case["id"]), case.get("issues", ())))

    def option(self, name: str, default: str | None = None) -> str | None:
        return self.options.get(name, default)

    def secret(self, name: str, value: str) -> str:
        """Register a value no report may carry, such as a canary; returns it."""
        self._secrets[name] = value
        return value

    def credential(self, env_name: str) -> str | None:
        """A credential read from the environment variable ``env_name``, kept out of every report."""
        value = os.environ.get(env_name)
        if value:
            self._secrets[env_name] = value
        return value or None

    @property
    def secrets(self) -> Mapping[str, str]:
        return dict(self._secrets)

    def scrub(self, text: str) -> str:
        """``text`` with every secret registered so far replaced, in each of its forms."""
        return scrub(text, dict(self._secrets))

    def write_evidence(self, name: str, payload: Any) -> str:
        """Write ``payload`` (text, or anything JSON can hold) as evidence; returns its relative path.

        The text is scrubbed of every registered secret first.
        """
        self.evidence_dir.mkdir(parents=True, exist_ok=True)
        text = payload if isinstance(payload, str) else json.dumps(payload, indent=1, default=str)
        path = self.evidence_dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.scrub(text), encoding="utf-8")
        return path.relative_to(self.evidence_dir.parents[1]).as_posix()
