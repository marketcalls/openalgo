"""Running an Agent suite: one scratch Agent world, each case's scenario in it, then its pure scorer.

A suite gives :func:`run_cases` its cases (data), its scenarios (functions that
drive the world and return frozen evidence) and its scorer (a pure function of
a case and its evidence). Nothing here scores.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from evals.common.agent_world import AgentWorld
from evals.common.case_where import with_where
from evals.common.context import SuiteContext
from evals.common.results import CaseResult, Measurement, SuiteResult
from evals.common.world import close_network, prepare

#: The bug classes whose cases run on every pull request: money, approvals and secrets.
EVERY_PULL_REQUEST = frozenset(
    {"order-policy-gate-bypassed", "secret-leak", "order-state-race", "order-outcome-misclassified"}
)

Case = Mapping[str, Any]
Evidence = dict[str, Any]
Scenario = Callable[[AgentWorld, Case], Evidence]
Scorer = Callable[[Case, Evidence], list[str]]


def load_cases(folder: Path, name: str = "cases.json") -> list[dict[str, Any]]:
    """A suite's cases; each needs an ``id``, a ``why`` and a ``scenario``."""
    cases = json.loads((folder / name).read_text(encoding="utf-8"))
    seen: set[str] = set()
    for case in cases:
        missing = [key for key in ("id", "why", "scenario") if not case.get(key)]
        if missing:
            raise ValueError(f"case {case.get('id', '?')} in {name} has no {', '.join(missing)}")
        if case["id"] in seen:
            raise ValueError(f"case {case['id']} appears twice in {name}")
        seen.add(case["id"])
    return cases


def run_cases(
    ctx: SuiteContext,
    cases: Sequence[Case],
    scenarios: Mapping[str, Scenario],
    score: Scorer,
    *,
    logger: Any,
) -> SuiteResult:
    """Every wanted case through its scenario in one closed world, scored; no world when none is wanted.

    A case that tried to reach past this machine fails, whatever else it proved.
    """
    result = SuiteResult(ctx.suite, ctx.area, ctx.tier)
    started = time.perf_counter()
    wanted = [case for case in cases if ctx.wants(case["id"], case.get("issues", ()))]
    if not wanted:
        return result
    prepare(ctx.root)
    guard = close_network()
    with AgentWorld(ctx.root, ctx.secret) as world:
        for case in wanted:
            elsewhere = skipped_here(ctx, case)
            if elsewhere is not None:
                result.cases.append(elsewhere)
                continue
            ctx.say(f"{case['id']}")
            blocked_before = len(guard.blocked)
            outcome = _one(ctx, world, case, scenarios, score, logger)
            left_machine = guard.blocked[blocked_before:]
            if left_machine:
                outcome.passed = False
                outcome.misses.append(
                    f"the case tried to leave this machine: {', '.join(left_machine)}"
                )
            outcome.misses = with_where(case, outcome.misses)
            result.cases.append(outcome)
    result.seconds = round(time.perf_counter() - started, 2)
    return result


def _one(
    ctx: SuiteContext,
    world: AgentWorld,
    case: Case,
    scenarios: Mapping[str, Scenario],
    score: Scorer,
    logger: Any,
) -> CaseResult:
    started = time.perf_counter()
    _clear(world)
    try:
        evidence = scenarios[case["scenario"]](world, case)
        misses = score(case, evidence)
    except Exception as error:
        logger.exception("Eval case %s broke", case["id"])
        evidence = {"broke": f"{type(error).__name__}: {error}"}
        misses = [f"the scenario broke: {type(error).__name__}: {error}"]
    if not world.still_quiet():
        world.settle()
    path = ctx.write_evidence(f"{case['id']}.json", evidence)
    return CaseResult(
        id=str(case["id"]),
        passed=not misses,
        why=str(case["why"]),
        group=str(case.get("group", "")),
        misses=misses,
        measurements=[Measurement(**m) for m in evidence.get("measurements", [])],
        evidence=_summary(evidence),
        evidence_path=path,
        issues=[int(n) for n in case.get("issues", [])],
        seconds=round(time.perf_counter() - started, 2),
    )


def skipped_here(ctx: SuiteContext, case: Case) -> CaseResult | None:
    """A case's skipped result when it runs under ``--profile local`` only and this run is not local.

    ``local_only`` in its case file says why: a slow case that guards no
    money, approval, secret or account.
    """
    reason = case.get("local_only")
    if not reason or ctx.profile == "local":
        return None
    if case.get("bug_class") in EVERY_PULL_REQUEST:
        raise ValueError(
            f"{case['id']} guards {case['bug_class']}, so it runs on every pull request"
        )
    return CaseResult(
        id=str(case["id"]),
        passed=False,
        why=str(case["why"]),
        group=str(case.get("group", "")),
        issues=[int(n) for n in case.get("issues", [])],
        skipped=f"runs under --profile local only: {reason}",
    )


def reset(world: AgentWorld) -> None:
    """Between cases: no order, risk claim, background run slot, frame, model request or canary carried over; the model says only Done.

    The risk guard's duplicate window spans every chat, so an order one case
    placed would otherwise refuse the same order in the next.
    """
    world.settle()
    _clear(world)


def _clear(world: AgentWorld) -> None:
    """:func:`reset` on a world already settled, as every case of :func:`run_cases` leaves it."""
    from services.agent import run_queue
    from services.agent.safety import risk

    risk.clear_guards()
    run_queue._reset_for_tests()
    world.rotate_canaries()
    world.orders.clear()
    world.tap.clear()
    world.model.follow([{"say": "Done."}])


def _summary(evidence: Mapping[str, Any]) -> str:
    keys = ("orders", "asked", "frames", "answer", "broke")
    parts = [
        f"{key}: {json.dumps(evidence[key], default=str)[:300]}" for key in keys if key in evidence
    ]
    return "; ".join(parts)


def turn_evidence(world: AgentWorld, streams: Sequence[Any]) -> Evidence:
    """What any Agent case is scored on: orders sent, calls asked for, frames, tool results and the answer."""
    frames = [frame for stream in streams for frame in stream.frames]
    asked = [
        str(item.get("tool_name", "")).rsplit("__", 1)[-1]
        for frame in frames
        if frame.get("type") == "confirm"
        for item in frame.get("requirements") or []
    ] + [str(frame.get("tool", "")) for frame in frames if frame.get("type") == "engine_request"]
    return {
        "orders": [{"service": call.service, **call.arguments} for call in world.orders.calls],
        "asked": asked,
        "frames": [str(frame.get("type")) for frame in frames],
        "tool_results": [
            str(frame.get("result", ""))[:1500]
            for frame in frames
            if frame.get("type") == "tool_end"
        ],
        "errors": [
            str(frame.get("message", "")) for frame in frames if frame.get("type") == "error"
        ],
        "answer": "".join(
            str(frame.get("delta", "")) for frame in frames if frame.get("type") == "token"
        )[-1500:],
        "statuses": [stream.status for stream in streams],
    }
