"""The ``math-portfolio`` suite: portfolio analytics and SIP returns against the reference.

The return series and cash flows are in ``data/portfolio.json``; the metric
conventions (252 periods a year, a zero rate, drawdown from a curve that
starts at 1.0) are written there with the values.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import date
from typing import Any

from evals.common.context import SuiteContext
from evals.common.results import SuiteResult
from evals.common.world import prepare
from evals.math.cases import Check, Spec, load, run_suite

FORMULA = "formula"
NUMERIC = "numeric-edge-unguarded"
SUMMARY_FIELDS = (
    "volatility",
    "sharpe",
    "cagr",
    "max_drawdown",
    "best_day",
    "worst_day",
    "win_rate",
    "calmar",
)
WEIGHTS = {"A": 80.0, "B": 5.0, "C": 5.0, "D": 5.0, "E": 5.0}


def _series(name: str) -> Mapping[str, Any]:
    return load("portfolio")["series"][name]


def _summary(name: str) -> dict[str, float]:
    import pandas as pd

    from portfolio.analytics import summary

    values = _series(name)["returns"]
    index = pd.bdate_range(load("portfolio")["start"], periods=len(values))
    return summary(pd.Series(values, index=index, dtype="float64"))


def portfolio_summary(name: str, fields: tuple[str, ...]) -> Callable[[Check], None]:
    def body(check: Check) -> None:
        expected = _series(name)["expected"]
        found = _summary(name)
        for field in fields:
            check.near(field, found[field], expected[field])

    return body


def sip_xirr(name: str) -> Callable[[Check], None]:
    def body(check: Check) -> None:
        from sip.xirr import xirr

        case = load("portfolio")["xirr"][name]
        flows: list[tuple[object, float]] = [
            (date.fromisoformat(day), float(amount)) for day, amount in case["flows"]
        ]
        check.near("xirr", xirr(flows), case["expected"])

    return body


def check_concentration(check: Check) -> None:
    """One holding at 80 percent and four at 5: HHI 0.65, about 1.54 holdings in effect."""
    from portfolio.analytics import concentration

    total = sum(WEIGHTS.values())
    hhi = sum((weight / total) ** 2 for weight in WEIGHTS.values())
    found = concentration(WEIGHTS)
    check.near("hhi", found["hhi"], hhi)
    check.near("effective_holdings", found["effective_holdings"], 1 / hhi)
    check.near("largest_weight", found["largest_weight"], max(WEIGHTS.values()) / total)


def specs() -> list[Spec]:
    return [
        Spec(
            "portfolio-summary",
            "Volatility, Sharpe, CAGR, drawdown, best and worst day, win rate and Calmar for a year of daily returns.",
            FORMULA,
            portfolio_summary("mixed", SUMMARY_FIELDS),
        ),
        Spec(
            "portfolio-drawdown-all-loss",
            "A portfolio that only falls has a drawdown; a 0 reads as never having lost.",
            NUMERIC,
            portfolio_summary("all-loss", ("max_drawdown", "calmar")),
        ),
        Spec(
            "portfolio-drawdown-first-day-loss",
            "A 5 percent loss on the first day that is never recovered is a 5 percent drawdown.",
            NUMERIC,
            portfolio_summary("first-day-loss", ("max_drawdown", "calmar")),
        ),
        Spec(
            "portfolio-concentration",
            "Herfindahl concentration and effective holdings for a lopsided portfolio.",
            FORMULA,
            check_concentration,
        ),
        Spec(
            "sip-xirr-excel-example",
            "XIRR on the example Excel documents gives Excel's answer.",
            FORMULA,
            sip_xirr("excel-example"),
        ),
        Spec(
            "sip-xirr-monthly",
            "XIRR of six monthly instalments redeemed at year end.",
            FORMULA,
            sip_xirr("monthly-sip"),
        ),
    ]


def run(ctx: SuiteContext) -> SuiteResult:
    prepare(ctx.root)
    return run_suite(ctx, specs())
