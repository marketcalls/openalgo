"""The security suites' entry points: each runs its case sources over one scratch world.

A case source is a function ``(ctx, world) -> list[CaseResult]`` in a module of
its own. It asks ``ctx.wants(case_id, issues)`` before it runs a case, and
calls ``world.app()`` only when a case it runs needs the built app, so a run
filtered to one case builds nothing it does not use.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from evals.common.context import SuiteContext
from evals.common.results import CaseResult, Measurement, SuiteResult
from evals.common.world import NetworkGuard, prepare
from evals.security.app_world import AppWorld

NETWORK_CASE = "nothing-left-the-machine"


@dataclass
class World:
    """The scratch world a run shares: the closed network and the app, built on first use."""

    root: Path
    guard: NetworkGuard | None
    _app: AppWorld | None = field(default=None, repr=False)

    def app(self) -> AppWorld:
        if self._app is None:
            from evals.security import app_world

            self._app = app_world.build(self.root / "app")
        return self._app


CaseSource = Callable[[SuiteContext, World], list[CaseResult]]


def _network_case(attempts: Sequence[tuple[str, str]]) -> CaseResult:
    """Each outside connection or lookup the guard refused, with the case source that made it."""
    return CaseResult(
        id=NETWORK_CASE,
        passed=not attempts,
        why="A hermetic security run reaches nothing beyond loopback, so every verdict is about this checkout alone.",
        group="hermetic",
        misses=[f"{source} tried to reach {what}" for source, what in attempts[:20]],
        evidence=f"{len(attempts)} outside connections or lookups refused",
    )


def _blocked(guard: NetworkGuard | None) -> list[str]:
    return [] if guard is None else [str(what) for what in guard.blocked]


def _run(ctx: SuiteContext, sources: Sequence[CaseSource]) -> SuiteResult:
    started = time.monotonic()
    world = World(root=ctx.root, guard=prepare(ctx.root))
    cases: list[CaseResult] = []
    attempts: list[tuple[str, str]] = []
    for source in sources:
        begun = time.monotonic()
        name = source.__module__.rpartition(".")[2]
        already = len(_blocked(world.guard))
        found = source(ctx, world)
        ctx.say(f"{name}: {len(found)} cases in {time.monotonic() - begun:.1f}s")
        cases.extend(found)
        attempts.extend((name, what) for what in _blocked(world.guard)[already:])
    if ctx.wants(NETWORK_CASE):
        cases.append(_network_case(attempts))
    return SuiteResult(
        ctx.suite,
        ctx.area,
        ctx.tier,
        cases=cases,
        metrics=_group_counts(cases),
        seconds=round(time.monotonic() - started, 2),
    )


def _group_counts(cases: Sequence[CaseResult]) -> list[Measurement]:
    """How many cases of each bug class failed, as ``failing.<class>``."""
    groups = sorted({case.group for case in cases if case.group})
    return [
        Measurement(
            f"failing.{group}",
            float(sum(1 for c in cases if c.group == group and not c.passed and c.skipped is None)),
            "cases",
        )
        for group in groups
    ]


def security_sources() -> list[CaseSource]:
    from evals.security import (
        client_ip,
        identity,
        injection,
        redirects,
        route_checks,
        secrets_checks,
        ssrf,
    )

    return [
        route_checks.cases,
        redirects.cases,
        client_ip.cases,
        ssrf.cases,
        secrets_checks.cases,
        injection.cases,
        identity.cases,
    ]


def hygiene_sources() -> list[CaseSource]:
    from evals.security import hygiene

    return [hygiene.cases]


def run_security(ctx: SuiteContext) -> SuiteResult:
    """Routes, identity, SSRF, secrets and injection: the hard gate."""
    return _run(ctx, security_sources())


def run_hygiene(ctx: SuiteContext) -> SuiteResult:
    """Headers, cookie flags, cross-origin rules and dependencies: counts that only fall."""
    return _run(ctx, hygiene_sources())
