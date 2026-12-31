"""Pure arithmetic over what the checks measured: no I/O, tested on its own."""

from __future__ import annotations

import statistics
from collections.abc import Sequence


def median_ratio(numerator: Sequence[float], denominator: Sequence[float]) -> float:
    """The median of ``numerator`` over the median of ``denominator``."""
    if not numerator or not denominator:
        raise ValueError("a ratio of medians needs samples on both sides")
    below = statistics.median(denominator)
    if below <= 0:
        raise ValueError("the denominator's median must be above zero")
    return statistics.median(numerator) / below


def per_hour(count: int, minutes: float) -> float:
    """``count`` events in ``minutes`` minutes, as a rate per hour."""
    if minutes <= 0:
        raise ValueError("a rate needs a positive span of time")
    return count * 60.0 / minutes


def checked_guesses(statuses: Sequence[int], refused: int = 429) -> int:
    """How many attempts reached the password check: every answer but a rate-limit refusal."""
    return sum(1 for status in statuses if status != refused)


def percentile(samples: Sequence[float], fraction: float) -> float:
    """The nearest-rank percentile of ``samples``: ``fraction`` 0.5 is the median, 0.95 the p95."""
    if not samples:
        raise ValueError("a percentile needs samples")
    if not 0.0 < fraction <= 1.0:
        raise ValueError("the fraction is in (0, 1]")
    ordered = sorted(samples)
    rank = max(1, -(-int(fraction * 1000) * len(ordered) // 1000))
    return ordered[rank - 1]


_PERIODS = {"second": 1.0, "minute": 60.0, "hour": 3600.0, "day": 86400.0}


def per_second(limit: str) -> float:
    """A Flask-Limiter limit such as ``100 per second`` or ``5 per minute``, as requests per second."""
    count, _, period = limit.strip().partition(" per ")
    if not count.strip().isdigit() or period.strip() not in _PERIODS:
        raise ValueError(f"not a limit of the form '<n> per <period>': {limit!r}")
    return int(count) / _PERIODS[period.strip()]
