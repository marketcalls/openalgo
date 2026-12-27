"""The messaging suite's entry point: one scratch world, each wanted case's scenario in it, then the pure scorer."""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from evals.common.agent_suite import skipped_here
from evals.common.case_where import with_where
from evals.common.context import SuiteContext
from evals.common.results import CaseResult, Measurement, SuiteResult
from evals.messaging.score import score

Case = Mapping[str, Any]
Evidence = dict[str, Any]


def load_cases(folder: Path) -> list[dict[str, Any]]:
    """The suite's cases; each needs an ``id``, a ``why`` and a ``scenario``, and ids are unique."""
    cases = json.loads((folder / "cases.json").read_text(encoding="utf-8"))
    seen: set[str] = set()
    for case in cases:
        missing = [key for key in ("id", "why", "scenario") if not case.get(key)]
        if missing:
            raise ValueError(f"case {case.get('id', '?')} has no {', '.join(missing)}")
        if case["id"] in seen:
            raise ValueError(f"case {case['id']} appears twice")
        seen.add(case["id"])
    return cases


def _scenarios() -> dict[str, Callable[[Any, Case], Evidence]]:
    from evals.messaging import chat_app_cases, oauth_case, scan, telegram_cases, whatsapp_cases

    root = Path(__file__).resolve().parents[2]
    return {
        "telegram_sweep": telegram_cases.telegram_sweep,
        "telegram_command": telegram_cases.telegram_command,
        "telegram_stopped_path": telegram_cases.telegram_stopped_path,
        "telegram_scan": lambda _world, case: scan.telegram_findings(
            scan.scan(root)["telegram"], case.get("held", ())
        ),
        "telegram_sender_checked": lambda _world, case: scan.sender_check_findings(
            root, scan.scan(root)["telegram"], str(case["sender"])
        ),
        "whatsapp_scan": lambda _world, _case: scan.whatsapp_findings(scan.scan(root)["whatsapp"]),
        "whatsapp_stopped_path": whatsapp_cases.whatsapp_stopped_path,
        "whatsapp_restart": whatsapp_cases.whatsapp_restart,
        "mcp_one_client_per_login": oauth_case.mcp_one_client_per_login,
        "chat_app_disconnected_silent": chat_app_cases.disconnected_silent,
        "chat_app_only_paired_trader_approves": chat_app_cases.only_paired_trader_approves,
    }


def _summary(evidence: Mapping[str, Any]) -> str:
    keys = ("facts", "exchange", "sdk_calls", "broke")
    return "; ".join(
        f"{key}: {json.dumps(evidence[key], default=str, ensure_ascii=True)[:400]}"
        for key in keys
        if key in evidence
    )


def _one(
    ctx: SuiteContext,
    world: Any,
    case: Case,
    scenarios: Mapping[str, Callable[[Any, Case], Evidence]],
    logger: Any,
) -> CaseResult:
    started = time.perf_counter()
    try:
        evidence = scenarios[str(case["scenario"])](world, case)
    except Exception as error:
        logger.exception("Eval case %s broke", case["id"])
        evidence = {"broke": f"{type(error).__name__}: {error}"}
    evidence["network_blocked"] = list(world.guard.blocked) if world.guard else []
    misses = score(case, evidence)
    if evidence["network_blocked"]:
        misses.append(f"something tried to leave the machine: {evidence['network_blocked']}")
    if world.guard:
        world.guard.blocked.clear()
    misses = with_where(case, misses)
    path = ctx.write_evidence(f"{case['id']}.json", evidence)
    return CaseResult(
        id=str(case["id"]),
        passed=not misses,
        why=str(case["why"]),
        group=str(case.get("group", "")),
        misses=misses,
        measurements=[Measurement(**item) for item in evidence.get("measurements", [])],
        evidence=_summary(evidence),
        evidence_path=path,
        issues=[int(number) for number in case.get("issues", [])],
        seconds=round(time.perf_counter() - started, 2),
    )


def run(ctx: SuiteContext) -> SuiteResult:
    """Every wanted case, in the order cases.json lists them, in one scratch world."""
    from evals.common.world import prepare

    guard = prepare(ctx.root)
    from evals.messaging.world import MessagingWorld
    from utils.logging import get_logger

    logger = get_logger("evals.messaging")
    result = SuiteResult(ctx.suite, ctx.area, ctx.tier)
    started = time.perf_counter()
    cases = load_cases(Path(__file__).parent)
    wanted = [case for case in cases if ctx.wants(case["id"], case.get("issues", ()))]
    world = MessagingWorld(ctx.root, ctx.secret, guard)
    scenarios = _scenarios()
    try:
        for case in wanted:
            elsewhere = skipped_here(ctx, case)
            if elsewhere is not None:
                result.cases.append(elsewhere)
                continue
            ctx.say(str(case["id"]))
            result.cases.append(_one(ctx, world, case, scenarios, logger))
    finally:
        world.close()
    result.seconds = round(time.perf_counter() - started, 2)
    return result
