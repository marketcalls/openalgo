"""Measurements from the recorded turns, and the checks that the turns themselves went right: all pure."""

from __future__ import annotations

import statistics
from collections.abc import Callable, Sequence

from evals.agent_performance.workload import TurnSample
from evals.common.results import Measurement
from evals.common.timing import RunStats, spread

Runs = Sequence[Sequence[TurnSample]]


def _stats(runs: Runs, value: Callable[[TurnSample], float | None]) -> RunStats | None:
    per_run = [[v for v in map(value, run) if v is not None] for run in runs]
    if not per_run or not all(per_run):
        return None
    return RunStats(tuple(spread(samples) for samples in per_run))


def timing(runs: Runs) -> list[Measurement]:
    """Per-turn server overhead, time to first frame, and where the overhead goes, in ms."""
    found: list[Measurement] = []
    parts: tuple[tuple[str, Callable[[TurnSample], float | None]], ...] = (
        ("turn_overhead_ms", lambda s: s.overhead_ms),
        ("first_frame_ms", lambda s: s.first_frame_ms),
        ("before_model_ms", lambda s: s.before_model_ms),
        ("after_model_ms", lambda s: s.after_model_ms),
        ("model_ms", lambda s: s.model_ms),
    )
    for name, value in parts:
        stats = _stats(runs, value)
        if stats is not None:
            found.extend(stats.measurements(name, "ms"))
    return found


def sizes(samples: Sequence[TurnSample], tool_count: int) -> list[Measurement]:
    """What the model is sent on a turn's first request, and how many requests a turn takes."""
    return [
        Measurement("tool_definition_bytes", float(max(s.tool_bytes for s in samples)), "bytes"),
        Measurement("system_prompt_bytes", float(max(s.system_bytes for s in samples)), "bytes"),
        Measurement("tools_offered", float(tool_count), "tools"),
        Measurement(
            "model_requests_per_turn",
            float(statistics.median(s.model_requests for s in samples)),
            "requests",
        ),
    ]


def database(samples: Sequence[TurnSample], slow_count: int) -> list[Measurement]:
    """SQL statements per turn, and how many ran slower than the slow mark."""
    counts = [s.statements for s in samples]
    return [
        Measurement("db.statements_per_turn", float(statistics.median(counts)), "statements"),
        Measurement("db.statements_per_turn_max", float(max(counts)), "statements"),
        Measurement("db.slow_statements", float(slow_count), "statements"),
    ]


def memory(before_mb: float, after_mb: float) -> list[Measurement]:
    """Resident memory growth over the memory run's turns."""
    return [
        Measurement("memory.rss_growth_mb", round(after_mb - before_mb, 2), "MB"),
        Measurement("memory.rss_mb", round(after_mb, 1), "MB"),
    ]


def turn_misses(samples: Sequence[TurnSample]) -> list[str]:
    """Why any turn does not count as a real quote turn: a fast failure must not pass for a fast turn."""
    misses: list[str] = []
    for number, sample in enumerate(samples, start=1):
        if sample.status != 200:
            misses.append(f"turn {number} answered {sample.status}")
        elif "error" in sample.frames:
            misses.append(f"turn {number} sent an error frame")
        elif "get_quote" not in sample.tools:
            misses.append(f"turn {number} never called get_quote")
        elif "done" not in sample.frames:
            misses.append(f"turn {number} never finished")
    return misses[:5]
