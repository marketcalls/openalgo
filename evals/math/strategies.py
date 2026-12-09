"""The expiry payoff of the Strategy Builder's templates, worked from first principles.

At expiry each option is worth its intrinsic value, so a strategy's payoff is
piecewise linear with its corners at the strikes. Its maximum and minimum are
at a corner or, where the right-hand slope is not flat, unbounded; its
breakevens are the zeros of the straight pieces. The probability of profit is
the lognormal mass over the ranges where the payoff is positive, with the
zero-rate convention ln(S_T / S_0) ~ N(-sigma^2 T / 2, sigma^2 T).

The legs below restate ``frontend/src/lib/strategyTemplates.ts``; the frontend
eval checks the two agree, so a template that changes there fails until this
table is regenerated.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from evals.math import reference

SPOT = 24000.0
STEP = 50.0
LOT = 75
EXPIRY = "30DEC26"
VALUED_AT = datetime(2026, 12, 23, 15, 30, tzinfo=reference.IST)
DAYS = (reference.expiry_instant(EXPIRY, "index") - VALUED_AT).total_seconds() / 86400
SIGMA = 0.15
YEARS = DAYS / 365.0
INFINITE = "inf"

#: Template id -> legs as (side, option type, strike offset in steps, lots).
TEMPLATES: dict[str, tuple[tuple[str, str, int, int], ...]] = {
    "long_call": (("BUY", "CE", 0, 1),),
    "short_put": (("SELL", "PE", 0, 1),),
    "bull_call_spread": (("BUY", "CE", 0, 1), ("SELL", "CE", 2, 1)),
    "bull_put_spread": (("SELL", "PE", 0, 1), ("BUY", "PE", -2, 1)),
    "call_ratio_back_spread": (("SELL", "CE", 0, 1), ("BUY", "CE", 2, 2)),
    "long_synthetic": (("BUY", "CE", 0, 1), ("SELL", "PE", 0, 1)),
    "range_forward": (("SELL", "PE", -2, 1), ("BUY", "CE", 2, 1)),
    "bullish_butterfly": (("BUY", "CE", 0, 1), ("SELL", "CE", 2, 2), ("BUY", "CE", 4, 1)),
    "bullish_condor": (
        ("BUY", "CE", 0, 1),
        ("SELL", "CE", 1, 1),
        ("SELL", "CE", 3, 1),
        ("BUY", "CE", 4, 1),
    ),
    "short_call": (("SELL", "CE", 0, 1),),
    "long_put": (("BUY", "PE", 0, 1),),
    "bear_call_spread": (("SELL", "CE", 0, 1), ("BUY", "CE", 2, 1)),
    "bear_put_spread": (("BUY", "PE", 0, 1), ("SELL", "PE", -2, 1)),
    "put_ratio_back_spread": (("SELL", "PE", 0, 1), ("BUY", "PE", -2, 2)),
    "short_synthetic": (("SELL", "CE", 0, 1), ("BUY", "PE", 0, 1)),
    "risk_reversal": (("BUY", "PE", -2, 1), ("SELL", "CE", 2, 1)),
    "bearish_butterfly": (("BUY", "PE", 0, 1), ("SELL", "PE", -2, 2), ("BUY", "PE", -4, 1)),
    "bearish_condor": (
        ("BUY", "PE", 0, 1),
        ("SELL", "PE", -1, 1),
        ("SELL", "PE", -3, 1),
        ("BUY", "PE", -4, 1),
    ),
    "long_straddle": (("BUY", "CE", 0, 1), ("BUY", "PE", 0, 1)),
    "short_straddle": (("SELL", "CE", 0, 1), ("SELL", "PE", 0, 1)),
    "long_strangle": (("BUY", "PE", -2, 1), ("BUY", "CE", 2, 1)),
    "short_strangle": (("SELL", "PE", -2, 1), ("SELL", "CE", 2, 1)),
    "jade_lizard": (("SELL", "PE", -2, 1), ("SELL", "CE", 2, 1), ("BUY", "CE", 4, 1)),
    "reverse_jade_lizard": (("SELL", "CE", 2, 1), ("SELL", "PE", -2, 1), ("BUY", "PE", -4, 1)),
    "call_ratio_spread": (("BUY", "CE", 0, 1), ("SELL", "CE", 2, 2)),
    "put_ratio_spread": (("BUY", "PE", 0, 1), ("SELL", "PE", -2, 2)),
    "long_iron_fly": (
        ("BUY", "PE", -2, 1),
        ("SELL", "PE", 0, 1),
        ("SELL", "CE", 0, 1),
        ("BUY", "CE", 2, 1),
    ),
    "short_iron_fly": (
        ("SELL", "PE", -2, 1),
        ("BUY", "PE", 0, 1),
        ("BUY", "CE", 0, 1),
        ("SELL", "CE", 2, 1),
    ),
    "long_iron_condor": (
        ("BUY", "PE", -4, 1),
        ("SELL", "PE", -2, 1),
        ("SELL", "CE", 2, 1),
        ("BUY", "CE", 4, 1),
    ),
    "batman_strategy": (
        ("BUY", "CE", 10, 1),
        ("SELL", "CE", 15, 2),
        ("BUY", "PE", -10, 1),
        ("SELL", "PE", -15, 2),
    ),
    "double_fly": (
        ("SELL", "CE", -8, 1),
        ("BUY", "CE", -4, 1),
        ("SELL", "CE", 8, 1),
        ("BUY", "CE", 12, 1),
        ("BUY", "PE", -12, 1),
        ("SELL", "PE", -8, 1),
        ("BUY", "PE", 4, 1),
        ("SELL", "PE", 8, 1),
    ),
    "short_iron_condor": (
        ("SELL", "PE", -4, 1),
        ("BUY", "PE", -2, 1),
        ("BUY", "CE", 2, 1),
        ("SELL", "CE", 4, 1),
    ),
    "double_condor": (
        ("BUY", "PE", -5, 1),
        ("SELL", "PE", -4, 1),
        ("SELL", "PE", -2, 1),
        ("BUY", "PE", -1, 1),
        ("BUY", "CE", 1, 1),
        ("SELL", "CE", 2, 1),
        ("SELL", "CE", 4, 1),
        ("BUY", "CE", 5, 1),
    ),
    "call_butterfly": (("BUY", "CE", -2, 1), ("SELL", "CE", 0, 2), ("BUY", "CE", 2, 1)),
    "put_butterfly": (("BUY", "PE", 2, 1), ("SELL", "PE", 0, 2), ("BUY", "PE", -2, 1)),
}

#: Templates whose legs span two expiries: their value at the near expiry depends
#: on a far leg's model price, so they have no first-principles expiry payoff.
MULTI_EXPIRY: tuple[str, ...] = ("call_calendar", "put_calendar", "diagonal_calendar")


@dataclass(frozen=True)
class Leg:
    side: str
    option_type: str
    strike: float
    lots: int
    premium: float

    def value_at(self, spot: float) -> float:
        intrinsic = (
            max(spot - self.strike, 0.0)
            if self.option_type == "CE"
            else max(self.strike - spot, 0.0)
        )
        sign = 1.0 if self.side == "BUY" else -1.0
        return sign * self.lots * LOT * (intrinsic - self.premium)

    @property
    def right_slope(self) -> float:
        sign = 1.0 if self.side == "BUY" else -1.0
        return sign * self.lots * LOT if self.option_type == "CE" else 0.0


def premium(option_type: str, strike: float) -> float:
    """The leg's entry premium: Black-76 at the flat volatility, rounded to the 0.05 tick."""
    flag = "c" if option_type == "CE" else "p"
    price = reference.black76(reference.Option(flag, SPOT, strike, YEARS, 0.0, SIGMA))["price"]
    return round(round(price / 0.05) * 0.05, 2)


def legs_of(template: Sequence[tuple[str, str, int, int]]) -> list[Leg]:
    return [
        Leg(side, kind, SPOT + offset * STEP, lots, premium(kind, SPOT + offset * STEP))
        for side, kind, offset, lots in template
    ]


def payoff(legs: Sequence[Leg], spot: float) -> float:
    return math.fsum(leg.value_at(spot) for leg in legs)


def breakevens(legs: Sequence[Leg]) -> list[float]:
    corners = sorted({0.0, *(leg.strike for leg in legs)})
    values = [payoff(legs, x) for x in corners]
    roots = [
        left - lv * (right - left) / (rv - lv)
        for left, right, lv, rv in zip(corners, corners[1:], values, values[1:], strict=False)
        if lv * rv < 0
    ]
    roots += [x for x, v in zip(corners[1:], values[1:], strict=False) if v == 0.0]
    slope = math.fsum(leg.right_slope for leg in legs)
    if slope != 0.0 and values[-1] * slope < 0:
        roots.append(corners[-1] - values[-1] / slope)
    return sorted(roots)


def extremes(legs: Sequence[Leg]) -> tuple[float | str, float | str]:
    corners = sorted({0.0, *(leg.strike for leg in legs)})
    values = [payoff(legs, x) for x in corners]
    slope = math.fsum(leg.right_slope for leg in legs)
    top: float | str = INFINITE if slope > 0 else max(values)
    bottom: float | str = f"-{INFINITE}" if slope < 0 else min(values)
    return top, bottom


def _cdf_at(price: float) -> float:
    if price <= 0:
        return 0.0
    spread = SIGMA * math.sqrt(YEARS)
    return reference.norm_cdf((math.log(price / SPOT) + spread * spread / 2) / spread)


def probability_of_profit(legs: Sequence[Leg]) -> float:
    edges = [0.0, *breakevens(legs), math.inf]
    total = 0.0
    for low, high in zip(edges, edges[1:], strict=False):
        probe = low + 1.0 if math.isinf(high) else (low + high) / 2.0
        if payoff(legs, probe) > 0:
            total += (1.0 if math.isinf(high) else _cdf_at(high)) - _cdf_at(low)
    return total


def price_band(deviations: float) -> dict[str, float]:
    spread = SIGMA * math.sqrt(YEARS)
    drift = -spread * spread / 2
    return {
        "lower": SPOT * math.exp(drift - deviations * spread),
        "upper": SPOT * math.exp(drift + deviations * spread),
    }


def template_table() -> dict[str, Any]:
    rows = []
    for name, template in TEMPLATES.items():
        legs = legs_of(template)
        top, bottom = extremes(legs)
        rows.append(
            {
                "id": name,
                "legs": [
                    {
                        "side": leg.side,
                        "optionType": leg.option_type,
                        "strikeOffset": offset,
                        "strike": leg.strike,
                        "lots": leg.lots,
                        "premium": leg.premium,
                    }
                    for leg, (_s, _k, offset, _l) in zip(legs, template, strict=True)
                ],
                "expected": {
                    "breakevens": breakevens(legs),
                    "maxProfit": top,
                    "maxLoss": bottom,
                    "probabilityOfProfit": probability_of_profit(legs),
                },
            }
        )
    return {
        "about": "Strategy Builder templates on NIFTY-like terms, with their expiry payoff worked from first principles. Written by python -m evals.math.vectors.",
        "spot": SPOT,
        "strikeStep": STEP,
        "lotSize": LOT,
        "expiry": EXPIRY,
        "valuedAt": VALUED_AT.isoformat(),
        "days": DAYS,
        "ivPct": SIGMA * 100,
        "bands": {"1": price_band(1.0), "2": price_band(2.0)},
        "multiExpiry": list(MULTI_EXPIRY),
        "templates": rows,
    }
