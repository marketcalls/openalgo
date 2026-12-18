"""Timers and percentiles for performance cases, and the warm-up-then-repeat rule.

A performance case runs its workload once or more to warm up, then
``repeats`` times. Each run yields its own samples (one per order, per tick,
per turn), and the case reports, for p50, p95 and p99, the median across the
runs of that percentile within a run: a slow run cannot hide in an average,
and one noisy run cannot move the result.
"""

from __future__ import annotations

import math
import statistics
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass

from evals.common.results import Measurement

PERCENTILES: tuple[int, ...] = (50, 95, 99)


def percentile(samples: Sequence[float], p: float) -> float:
    """The ``p``th percentile by linear interpolation between the closest ranks."""
    if not samples:
        raise ValueError("a percentile needs at least one sample")
    if not 0 <= p <= 100:
        raise ValueError("p is from 0 to 100")
    ordered = sorted(samples)
    rank = (len(ordered) - 1) * p / 100
    low, high = math.floor(rank), math.ceil(rank)
    return ordered[low] + (ordered[high] - ordered[low]) * (rank - low)


@dataclass(frozen=True)
class Spread:
    """One run's samples, summarised."""

    count: int
    p50: float
    p95: float
    p99: float
    mean: float
    maximum: float


def spread(samples: Sequence[float]) -> Spread:
    return Spread(
        count=len(samples),
        p50=percentile(samples, 50),
        p95=percentile(samples, 95),
        p99=percentile(samples, 99),
        mean=statistics.fmean(samples),
        maximum=max(samples),
    )


@dataclass(frozen=True)
class RunStats:
    """The repeats of a workload: each run's spread and the median of each percentile across them."""

    runs: tuple[Spread, ...]

    def median_of(self, field_name: str) -> float:
        return statistics.median(getattr(run, field_name) for run in self.runs)

    def measurements(self, prefix: str, unit: str) -> list[Measurement]:
        """``<prefix>.p50``, ``.p95``, ``.p99`` and ``.max`` as the medians across runs."""
        names = ("p50", "p95", "p99", "maximum")
        return [
            Measurement(
                f"{prefix}.{'max' if name == 'maximum' else name}",
                round(self.median_of(name), 4),
                unit,
            )
            for name in names
        ]


def measure(workload: Callable[[], Sequence[float]], *, warmup: int, repeats: int) -> RunStats:
    """Run ``workload`` ``warmup`` times unrecorded, then ``repeats`` times recorded.

    ``workload`` returns the samples of one run.
    """
    if repeats < 1:
        raise ValueError("a measurement needs at least one recorded run")
    for _ in range(warmup):
        workload()
    return RunStats(tuple(spread(workload()) for _ in range(repeats)))


class Stopwatch:
    """Elapsed milliseconds on the monotonic performance clock."""

    def __init__(self) -> None:
        self.started = time.perf_counter()

    def ms(self) -> float:
        return (time.perf_counter() - self.started) * 1000.0


@contextmanager
def timed(samples: list[float]) -> Iterator[None]:
    """Append the block's duration in milliseconds to ``samples``."""
    watch = Stopwatch()
    try:
        yield
    finally:
        samples.append(watch.ms())
