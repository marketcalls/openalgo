"""Write the reference tables the math suites and the frontend evals read: ``python -m evals.math.vectors``.

The expected values come from :mod:`evals.math.reference` alone. The tables
are committed so the frontend tests, which cannot call Python, read the same
numbers, and the ``vectors-are-the-reference`` case recomputes them on every
run, so a table edited by hand or a reference that changed fails at once.
"""

from __future__ import annotations

import json
import random
from typing import Any

from evals.math import (
    chain,
    expiry_data,
    fills,
    formatting,
    forward_data,
    indicators_data,
    orders_data,
    portfolio_data,
    reference,
)
from evals.math.cases import DATA
from evals.math.strategies import template_table

MINUTES_PER_YEAR = 365 * 24 * 60

#: (id, flag, forward, strike, minutes to expiry, rate in percent, sigma, family)
BLACK76_INPUTS: tuple[tuple[str, str, float, float, int, float, float, str], ...] = (
    ("atm-call-7d", "c", 24000.0, 24000.0, 7 * 1440, 0.0, 0.15, "core"),
    ("atm-put-7d", "p", 24000.0, 24000.0, 7 * 1440, 0.0, 0.15, "core"),
    ("atm-call-30d", "c", 24120.0, 24100.0, 30 * 1440, 0.0, 0.14, "core"),
    ("otm-call-30d", "c", 24120.0, 24800.0, 30 * 1440, 0.0, 0.13, "core"),
    ("otm-put-30d", "p", 24120.0, 23300.0, 30 * 1440, 0.0, 0.17, "core"),
    ("itm-call-30d", "c", 24120.0, 23500.0, 30 * 1440, 0.0, 0.16, "core"),
    ("deep-itm-call-30d", "c", 24000.0, 21600.0, 30 * 1440, 0.0, 0.20, "deep"),
    ("deep-itm-put-30d", "p", 24000.0, 26400.0, 30 * 1440, 0.0, 0.20, "deep"),
    ("deep-otm-call-30d", "c", 24000.0, 27600.0, 30 * 1440, 0.0, 0.20, "deep"),
    ("deep-otm-put-90d", "p", 24000.0, 18000.0, 90 * 1440, 0.0, 0.30, "deep"),
    ("rate-positive-call", "c", 24000.0, 24200.0, 60 * 1440, 6.5, 0.15, "rate"),
    ("rate-positive-put", "p", 24000.0, 24200.0, 60 * 1440, 6.5, 0.15, "rate"),
    ("rate-negative-call", "c", 24000.0, 23800.0, 60 * 1440, -0.5, 0.15, "rate"),
    ("rate-negative-put", "p", 24000.0, 23800.0, 60 * 1440, -0.5, 0.15, "rate"),
    ("iv-low-bound", "c", 24000.0, 24000.0, 30 * 1440, 0.0, 0.01, "bounds"),
    ("iv-high-bound", "c", 24000.0, 25200.0, 7 * 1440, 0.0, 2.5, "bounds"),
    ("iv-above-500-percent", "c", 24000.0, 26400.0, 2 * 1440, 0.0, 6.0, "bounds"),
    ("expiry-day-30-minutes", "c", 24000.0, 24000.0, 30, 0.0, 0.15, "expiry-day"),
    ("expiry-day-10-minutes", "p", 24000.0, 24020.0, 10, 0.0, 0.15, "expiry-day"),
    ("haug-black76", "c", 19.0, 19.0, int(0.75 * MINUTES_PER_YEAR), 10.0, 0.28, "core"),
)

NORM_CDF_POINTS: tuple[float, ...] = (
    -8.0,
    -6.0,
    -4.5,
    -3.0,
    -2.326347874,
    -1.959963985,
    -1.5,
    -1.0,
    -0.5,
    -0.1,
    0.0,
    0.1,
    0.5,
    1.0,
    1.5,
    1.959963985,
    2.326347874,
    3.0,
    4.5,
    6.0,
    8.0,
)


def black76_table() -> list[dict[str, Any]]:
    rows = []
    for name, flag, forward, strike, minutes, rate_pct, sigma, family in BLACK76_INPUTS:
        option = reference.Option(
            flag, forward, strike, minutes / MINUTES_PER_YEAR, rate_pct / 100.0, sigma
        )
        rows.append(
            {
                "id": name,
                "family": family,
                "flag": flag,
                "forward": forward,
                "strike": strike,
                "minutes": minutes,
                "rate_pct": rate_pct,
                "sigma": sigma,
                "expected": reference.black76(option),
            }
        )
    return rows


PARITY_SEED = 1913
PARITY_POINTS = 60


def parity_table() -> list[dict[str, Any]]:
    """Call and put priced on one forward, strike, time, rate and volatility, drawn from a seeded grid."""
    rng = random.Random(PARITY_SEED)
    rows = []
    for index in range(PARITY_POINTS):
        forward = rng.choice((95.0, 1800.0, 24000.0, 52000.0))
        strike = round(forward * rng.uniform(0.85, 1.15) / 5) * 5 or 5.0
        minutes = rng.choice((90, 1440, 7 * 1440, 30 * 1440, 90 * 1440, 365 * 1440))
        rate_pct = rng.choice((0.0, 0.0, 6.5, -0.5))
        sigma = round(rng.uniform(0.08, 0.9), 4)
        years = minutes / MINUTES_PER_YEAR
        call = reference.black76(
            reference.Option("c", forward, strike, years, rate_pct / 100, sigma)
        )
        put = reference.black76(
            reference.Option("p", forward, strike, years, rate_pct / 100, sigma)
        )
        rows.append(
            {
                "id": f"parity-{index:02d}",
                "forward": forward,
                "strike": float(strike),
                "minutes": minutes,
                "rate_pct": rate_pct,
                "sigma": sigma,
                "call": call["price"],
                "put": put["price"],
                "discount": float(reference.dec(years * -rate_pct / 100).exp()),
            }
        )
    return rows


def norm_cdf_table() -> list[dict[str, float]]:
    return [{"x": x, "cdf": reference.norm_cdf(x)} for x in NORM_CDF_POINTS]


def tables() -> dict[str, Any]:
    return {
        "black76": {
            "about": "Black-76 inputs and their reference price and Greeks (theta per day, vega and rho per point). Written by python -m evals.math.vectors.",
            "minutes_per_year": MINUTES_PER_YEAR,
            "vectors": black76_table(),
        },
        "norm_cdf": {
            "about": "The standard normal distribution function at fixed points, from the 60-digit reference. Written by python -m evals.math.vectors.",
            "points": norm_cdf_table(),
        },
        "strategy_templates": template_table(),
        "parity": {
            "about": "Call and put on the same terms by the Black-76 reference; C - P equals the discount times (F - K). Written by python -m evals.math.vectors.",
            "minutes_per_year": MINUTES_PER_YEAR,
            "points": parity_table(),
        },
        "option_chain": chain.table(),
        "expiry_close": expiry_data.table(),
        "chain_forward": forward_data.table(),
        "fill_sequences": fills.table(),
        "indicators": indicators_data.table(),
        "portfolio": portfolio_data.table(),
        "orders": orders_data.table(),
        "formatting": formatting.table(),
    }


def write() -> list[str]:
    written = []
    for name, payload in tables().items():
        path = DATA / f"{name}.json"
        path.write_text(json.dumps(payload, indent=1) + "\n", encoding="utf-8")
        written.append(path.name)
    return written


def main() -> int:
    for name in write():
        print(f"wrote evals/math/data/{name}")  # noqa: T201 (the command's own output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
