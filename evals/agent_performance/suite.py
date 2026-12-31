"""The Agent performance suite's entry point: warm up, time repeated runs of quote turns, then a memory run.

Under ``--profile ci`` it times two runs and the memory run has 25 turns; on
the reference machine (``--profile local``) three runs and 50 turns, so the
baseline's p95 and memory growth come from the larger sample.
"""

from __future__ import annotations

import time

from evals.agent_performance import metrics
from evals.agent_performance.workload import ModelClock, TurnSample, resident_mb, turns
from evals.common import thresholds
from evals.common.agent_world import AgentWorld
from evals.common.context import SuiteContext
from evals.common.results import CaseResult, Measurement, SuiteResult
from evals.common.sql import QueryCounter
from evals.common.timing import measure
from evals.common.world import prepare

WARMUP_RUNS = 1
TURNS_PER_RUN = 8
#: Timed runs and memory turns, by profile.
WORKLOADS = {"ci": (2, 25), "local": (3, 50)}
SLOW_MS = 50.0


QUOTE_TURNS = "quote-turns-complete"
MEMORY_TURNS_CASE = "memory-turns-complete"
STATEMENTS_CASE = "statements-per-turn-within-budget"
STATEMENTS_MEASUREMENT = "db.statements_per_turn_max"
CASES = (QUOTE_TURNS, MEMORY_TURNS_CASE, STATEMENTS_CASE)


def run(ctx: SuiteContext) -> SuiteResult:
    started = time.perf_counter()
    result = SuiteResult(ctx.suite, ctx.area, ctx.tier)
    if not any(ctx.wants(case_id) for case_id in CASES):
        return result
    prepare(ctx.root)
    with AgentWorld(ctx.root, ctx.secret) as world, QueryCounter(slow_ms=SLOW_MS) as counter:
        clock = ModelClock()
        clock.attach(world.model)
        recorded: list[list[TurnSample]] = []

        def one_run() -> list[float]:
            samples = turns(world, counter, clock, TURNS_PER_RUN)
            recorded.append(samples)
            return [sample.overhead_ms for sample in samples]

        repeats, memory_turns = WORKLOADS[ctx.profile]
        ctx.say(f"timing: {WARMUP_RUNS} warm-up and {repeats} runs of {TURNS_PER_RUN} turns")
        measure(one_run, warmup=WARMUP_RUNS, repeats=repeats)
        timed = recorded[WARMUP_RUNS:]
        flat = [sample for run_samples in timed for sample in run_samples]
        ctx.say(f"memory: {memory_turns} turns")
        before = resident_mb()
        long_run = turns(world, counter, clock, memory_turns)
        after = resident_mb()
    result.metrics = [
        *metrics.timing(timed),
        *metrics.sizes(flat, len(clock.tool_sizes)),
        *metrics.database(flat, len([q for q in counter.slow if q.scope == "turn"])),
        *metrics.memory(before, after),
    ]
    evidence = ctx.write_evidence(
        "turns.json",
        {
            "timed_turns": [sample.as_dict() for sample in flat],
            "memory_turns": [sample.as_dict() for sample in long_run],
            "rss_mb": {"before": round(before, 2), "after": round(after, 2)},
            "largest_tools_bytes": sorted(clock.tool_sizes.items(), key=lambda item: -item[1])[:15],
            "slow_statements": [q.__dict__ for q in counter.slow],
        },
    )
    result.cases = asked_cases(ctx, flat, long_run, evidence)
    result.seconds = round(time.perf_counter() - started, 2)
    return result


def asked_cases(
    ctx: SuiteContext, timed: list[TurnSample], memory: list[TurnSample], evidence: str
) -> list[CaseResult]:
    """The cases this run asked for, out of the timed turns and the memory run's turns."""
    every_case = [
        _case(
            QUOTE_TURNS,
            timed,
            evidence,
            "Every timed turn is a whole quote turn, so a fast failure cannot pass for a fast turn.",
        ),
        _case(
            MEMORY_TURNS_CASE,
            memory,
            evidence,
            "The memory run's turns all complete, so the growth measured is that of real turns.",
        ),
        _statements_case(ctx.suite, timed),
    ]
    return [case for case in every_case if ctx.wants(case.id, case.issues)]


def statements_budget(suite: str) -> float:
    """The most SQL statements one quote turn may run: the suite's budget on this case's measurement."""
    subject = f"{STATEMENTS_CASE}.{STATEMENTS_MEASUREMENT}"
    for entry in thresholds.load(suite).budget:
        if (
            entry["measurement"] == subject
            and entry.get("max") is not None
            and not entry.get(thresholds.WHILE_KNOWN)
        ):
            return float(entry["max"])
    raise ValueError(f"{suite} has no budget on {subject}")


def _statements_case(suite: str, samples: list[TurnSample]) -> CaseResult:
    most = max((sample.statements for sample in samples), default=0)
    budget = statements_budget(suite)
    misses = (
        []
        if most <= budget
        else [f"a quote turn ran {most} SQL statements; at most {budget:g} may"]
    )
    return CaseResult(
        id=STATEMENTS_CASE,
        passed=not misses,
        why="A quote turn runs no more SQL statements than its budget, so a new query per turn is a choice made on purpose.",
        misses=misses,
        measurements=[Measurement(STATEMENTS_MEASUREMENT, float(most), "statements")],
        evidence=f"{len(samples)} turns, at most {most} statements",
    )


def _case(case_id: str, samples: list[TurnSample], evidence: str, why: str) -> CaseResult:
    misses = metrics.turn_misses(samples)
    return CaseResult(
        id=case_id,
        passed=not misses,
        why=why,
        misses=misses,
        evidence=f"{len(samples)} turns",
        evidence_path=evidence,
    )
