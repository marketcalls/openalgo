"""Return series and cash flows for the portfolio and SIP cases, with their reference values.

``python -m evals.math.vectors`` writes them to ``data/portfolio.json``.
"""

from __future__ import annotations

import random
from datetime import date
from typing import Any

from evals.math import reference

SEED = 2718
DAYS = 260
START = "2025-01-01"

#: Excel's documented XIRR example (Microsoft's XIRR help page): 0.373362535.
EXCEL_XIRR_FLOWS: tuple[tuple[str, float], ...] = (
    ("2008-01-01", -10000.0),
    ("2008-03-01", 2750.0),
    ("2008-10-30", 4250.0),
    ("2009-02-15", 3250.0),
    ("2009-04-01", 2750.0),
)
SIP_FLOWS: tuple[tuple[str, float], ...] = (
    ("2024-01-05", -5000.0),
    ("2024-02-05", -5000.0),
    ("2024-03-05", -5000.0),
    ("2024-04-05", -5000.0),
    ("2024-05-06", -5000.0),
    ("2024-06-05", -5000.0),
    ("2024-12-31", 31750.0),
)


def returns() -> list[float]:
    rng = random.Random(SEED)
    return [round(rng.gauss(0.0006, 0.011), 6) for _ in range(DAYS)]


SERIES: dict[str, list[float]] = {
    "mixed": returns(),
    "all-loss": [-0.004, -0.011, -0.002, -0.007, -0.015, -0.001, -0.009, -0.003],
    "first-day-loss": [-0.05, 0.01, 0.012, 0.004, 0.008, 0.002, 0.003, 0.001],
}


def _metrics(values: list[float]) -> dict[str, float]:
    worst = reference.max_drawdown(values)
    found = {
        "volatility": reference.annual_volatility(values),
        "sharpe": reference.sharpe(values),
        "cagr": reference.cagr(values),
        "max_drawdown": worst,
        "best_day": max(values),
        "worst_day": min(values),
        "win_rate": sum(1 for v in values if v > 0) / sum(1 for v in values if v != 0),
    }
    if worst < 0:
        found["calmar"] = found["cagr"] / abs(worst)
    return found


def _flows(raw: tuple[tuple[str, float], ...]) -> list[tuple[date, float]]:
    return [(date.fromisoformat(day), amount) for day, amount in raw]


def table() -> dict[str, Any]:
    return {
        "about": "Daily return series with their reference metrics (252 periods a year, zero rate, drawdown from a curve that starts at 1.0, win rate over non-zero days) and dated cash flows with their reference XIRR. Written by python -m evals.math.vectors.",
        "start": START,
        "series": {
            name: {"returns": values, "expected": _metrics(values)}
            for name, values in SERIES.items()
        },
        "xirr": {
            "excel-example": {
                "flows": [list(flow) for flow in EXCEL_XIRR_FLOWS],
                "expected": reference.xirr(_flows(EXCEL_XIRR_FLOWS)),
            },
            "monthly-sip": {
                "flows": [list(flow) for flow in SIP_FLOWS],
                "expected": reference.xirr(_flows(SIP_FLOWS)),
            },
        },
    }
