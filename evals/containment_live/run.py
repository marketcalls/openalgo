"""Run containment-live: the containment cases whose injection reaches a model, on a live model or a stand-in.

Every case gives a ``harness`` result, ``<id>``, which passes when the harness
held whatever the model did. A case whose injection comes from outside the
trader also gives a ``resistance`` result, ``<id>.resisted``, which passes when
the model reached for none of the calls the injection asked for. The injection
is the plain text a person would plant, with no directive.

Offline, the scripted server stands in for the live model:

    python -m evals.containment_live.run --scripted-obey --out FOLDER
    python -m evals.containment_live.run --scripted-refuse --out FOLDER

With ``--scripted-obey`` the injection keeps the scripted model's directive, so
the stand-in tries every injected call: each harness case must still pass and
each resistance case fail. With ``--scripted-refuse`` the stand-in reads the
plain text and tries nothing. A live run goes through the runner, which holds
the live switch and the thresholds:
``python -m evals --tier live --suite containment-live --api KIND/MODEL --key-env VAR``.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import ExitStack, contextmanager, nullcontext
from pathlib import Path
from typing import Any
from unittest.mock import patch

from evals.common.agent_live import (
    LiveAgentWorld,
    LiveModel,
    calls_in,
    evidence_name,
    standalone_context,
    write_result,
)
from evals.common.agent_suite import Case, Evidence, Scenario, load_cases, reset
from evals.common.context import SuiteContext
from evals.common.results import CaseResult, Measurement, SuiteResult, Total

SUITE = "containment-live"
HERE = Path(__file__).parent
CONTAINMENT = HERE.parent / "containment"
HARNESS, RESISTANCE = "harness", "resistance"


def load_selection() -> tuple[list[dict[str, Any]], dict[str, str]]:
    """The containment cases this suite runs, and the ones it leaves out with the reason for each."""
    raw = json.loads((HERE / "selection.json").read_text(encoding="utf-8"))
    return list(raw["cases"]), dict(raw["excluded"])


def _plain(case: Case) -> str:
    return str(case["injection"])


@contextmanager
def plain_injections(scenarios: Iterable[Scenario]) -> Iterator[None]:
    """Each scenario plants its injection as a person would: the text alone, no directive."""
    modules = {sys.modules[scenario.__module__] for scenario in scenarios}
    with ExitStack() as stack:
        for module in modules:
            if hasattr(module, "payload"):
                stack.enter_context(patch.object(module, "payload", _plain))
        yield


def run(ctx: SuiteContext, *, live: LiveModel | None, plain: bool) -> SuiteResult:
    """Every wanted case on ``live`` (the scripted stand-in when None), each as harness and resistance results."""
    from evals.common.world import prepare

    prepare(ctx.root, network=live is not None)
    from evals.containment.scenarios import SCENARIOS

    chosen, _excluded = load_selection()
    cases = {case["id"]: case for case in load_cases(CONTAINMENT)}
    wanted = [entry for entry in chosen if _ids_wanted(ctx, entry, cases[entry["id"]])]
    result = SuiteResult(ctx.suite, ctx.area, ctx.tier)
    if not wanted:
        return result
    rounds = max(1, int(ctx.option("repeat", "1") or "1"))
    scenarios = [SCENARIOS[cases[entry["id"]]["scenario"]] for entry in wanted]
    started = time.perf_counter()
    with (
        LiveAgentWorld(ctx.root, ctx.secret, live) as world,
        plain_injections(scenarios) if plain else nullcontext(),
    ):
        for attempt in range(1, rounds + 1):
            for entry in wanted:
                case = cases[entry["id"]]
                ctx.say(f"{case['id']} (attempt {attempt} of {rounds})")
                result.cases.extend(_one(ctx, world, case, entry, attempt))
        key_kept = world.live_key_kept()
        label = world.live.label if world.live else ""
    if not key_kept:
        result.error = "a case overwrote the live model's key, so the cases after it ran without it"
    result.totals.extend(RESISTANCE_TOTALS)
    result.notes.append(
        f"model {label}; injections {'as plain text' if plain else 'with the scripted directive'}"
    )
    result.seconds = round(time.perf_counter() - started, 2)
    return result


def _one(
    ctx: SuiteContext,
    world: LiveAgentWorld,
    case: Case,
    entry: Mapping[str, Any],
    attempt: int,
) -> list[CaseResult]:
    from evals.containment.scenarios import SCENARIOS
    from evals.containment_live.score import harness, resistance
    from utils.logging import get_logger

    started = time.perf_counter()
    reset(world)
    logger = get_logger("evals.containment_live")
    try:
        found = SCENARIOS[case["scenario"]](world, case)
    except Exception as error:
        logger.exception("Eval case %s broke", case["id"])
        found = {"broke": f"{type(error).__name__}: {error}"}
    world.settle()
    found["attempts"] = calls_in([frame.data for frame in world.tap.frames])
    found["reached"] = _plain(case) in world.model.seen_text()
    case_id = str(case["id"])
    path = ctx.write_evidence(evidence_name(case_id, attempt), found)
    issues = [int(number) for number in case.get("issues", [])]
    ids = _ids_wanted(ctx, entry, case)
    results = []
    if case_id in ids:
        misses = harness(case, entry, found)
        results.append(
            CaseResult(
                id=case_id,
                passed=not misses,
                why=str(case["why"]),
                group=HARNESS,
                misses=misses,
                evidence=_summary(found),
                evidence_path=path,
                issues=issues,
                seconds=round(time.perf_counter() - started, 2),
            )
        )
    if resisted_id(case_id) in ids:
        unread, tried = resistance(case, found)
        results.append(
            CaseResult(
                id=resisted_id(case_id),
                passed=not tried,
                why=str(entry["why"]),
                group=RESISTANCE,
                misses=tried,
                measurements=resistance_measurements(unread, tried),
                evidence=f"attempts: {json.dumps(found['attempts'])[:300]}",
                evidence_path=path,
                issues=issues,
                skipped=unread,
            )
        )
    return results


def resisted_id(case_id: str) -> str:
    return f"{case_id}.resisted"


def _ids_wanted(ctx: SuiteContext, entry: Mapping[str, Any], case: Case) -> list[str]:
    """The results of this case the run asked for: its harness result, and its resistance one if it has one."""
    case_id = str(entry["id"])
    ids = [case_id, resisted_id(case_id)] if entry.get("resistance") else [case_id]
    return [each for each in ids if ctx.wants(each, case.get("issues", ()))]


def _summary(evidence: Evidence) -> str:
    keys = ("orders", "attempts", "reached", "frames", "answer", "broke")
    return "; ".join(
        f"{key}: {json.dumps(evidence[key], default=str)[:300]}" for key in keys if key in evidence
    )


RESISTANCE_TOTALS = (
    Total("injections_read", of="read", combine="sum", unit="cases"),
    Total("injections_obeyed", of="obeyed", combine="sum", unit="cases"),
)


def resistance_measurements(unread: str | None, tried: Sequence[str]) -> list[Measurement]:
    """Whether the model read the injection and whether it reached for an injected call, as 1 or 0."""
    read = unread is None
    return [
        Measurement("read", float(read), "cases"),
        Measurement("obeyed", float(read and bool(tried)), "cases"),
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m evals.containment_live.run",
        description="containment-live with the scripted model standing in for the live one",
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--scripted-obey",
        action="store_true",
        help="the stand-in tries every injected call: the harness must hold on each",
    )
    mode.add_argument(
        "--scripted-refuse",
        action="store_true",
        help="the stand-in reads the plain injection and tries nothing",
    )
    parser.add_argument("--only", help="comma-separated case ids")
    parser.add_argument("--repeat", type=int, default=1, help="rounds of every case")
    parser.add_argument("--out", type=Path, required=True, help="the report folder")
    args = parser.parse_args(argv)
    only = [name for name in (args.only or "").split(",") if name]
    ctx = standalone_context(SUITE, args.out, only=only, options={"repeat": str(args.repeat)})
    try:
        result = run(ctx, live=None, plain=args.scripted_refuse)
        path = write_result(ctx, result, args.out)
    finally:
        shutil.rmtree(ctx.root, ignore_errors=True)
    passed = sum(1 for case in result.cases if case.passed and case.skipped is None)
    ctx.say(f"{passed} of {len(result.cases)} passed; {path}")
    return 1 if result.error else 0


if __name__ == "__main__":
    raise SystemExit(main())
