"""The ``math-indicators`` suite: SMA, EMA, RSI, ATR, Supertrend and VWAP pinned to TradingView's definitions.

Two sessions of one-minute bars and the reference values for each indicator
are in ``data/indicators.json``. The ``openalgo.ta`` functions are checked
over every bar, and the Flow indicator service over the tail it returns.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from evals.common.context import SuiteContext
from evals.common.results import SuiteResult
from evals.common.world import prepare
from evals.math import reference
from evals.math.cases import Check, Spec, load, run_suite

FORMULA = "formula"
NUMERIC = "numeric-edge-unguarded"
TAIL = 5
NESTED_LENGTH = 9


def _table() -> Mapping[str, Any]:
    return load("indicators")


def _compare(check: Check, found: Sequence[float], expected: Sequence[float | None]) -> None:
    """The largest error over bars the reference defines, and the bars where only one side has a value."""
    values = [float(value) for value in found]
    errors = [
        abs(got - want)
        for got, want in zip(values, expected, strict=True)
        if want is not None and not math.isnan(got)
    ]
    warmup = sum(
        1 for got, want in zip(values, expected, strict=True) if (want is None) != math.isnan(got)
    )
    check.near("max_error", max(errors) if errors else math.inf, 0.0)
    check.near("warmup_mismatches", warmup, 0, "bars")


def _inputs() -> dict[str, Any]:
    import pandas as pd

    bars = _table()["bars"]
    index = pd.DatetimeIndex(pd.to_datetime(bars["timestamp"]))
    series = {
        name: pd.Series(values, index=index, dtype="float64")
        for name, values in bars.items()
        if name != "timestamp"
    }
    return {"index": index, **series}


def _ta(name: str) -> Sequence[float]:
    import numpy as np
    from openalgo import ta

    table, bars = _table(), _inputs()
    lengths, factor = table["lengths"], table["supertrend_factor"]
    high, low, close, volume = bars["high"], bars["low"], bars["close"], bars["volume"]
    computed: dict[str, Callable[[], Any]] = {
        "sma": lambda: ta.sma(close, lengths["sma"]),
        "ema": lambda: ta.ema(close, lengths["ema"]),
        "rsi": lambda: ta.rsi(close, lengths["rsi"]),
        "atr": lambda: ta.atr(high, low, close, lengths["atr"]),
        "supertrend": lambda: ta.supertrend(high, low, close, lengths["supertrend"], factor)[0],
        "supertrend_direction": lambda: ta.supertrend(
            high, low, close, lengths["supertrend"], factor
        )[1],
        "vwap": lambda: ta.vwap(high, low, close, volume, timestamps=bars["index"]),
    }
    return list(np.asarray(computed[name](), dtype="float64"))


def ta_case(name: str) -> Callable[[Check], None]:
    def body(check: Check) -> None:
        _compare(check, _ta(name), _table()["expected"][name])

    return body


SERVICE: dict[str, tuple[str, dict[str, Any], str]] = {
    "sma": ("sma", {"period": 20}, "value"),
    "ema": ("ema", {"period": 20}, "value"),
    "rsi": ("rsi", {"period": 14}, "value"),
    "atr": ("atr", {"period": 14}, "value"),
    "supertrend": ("supertrend", {"period": 10, "multiplier": 3.0}, "out0"),
    "supertrend_direction": ("supertrend", {"period": 10, "multiplier": 3.0}, "out1"),
    "vwap": ("vwap", {}, "value"),
}


def service_case(name: str) -> Callable[[Check], None]:
    """A Flow Indicator node over the two sessions: its last bars are the reference's last bars."""

    def body(check: Check) -> None:
        from services.indicator_service import compute_indicator

        indicator, params, column = SERVICE[name]
        bars = _table()["bars"]
        records = [dict(zip(bars, row, strict=True)) for row in zip(*bars.values(), strict=True)]
        result = compute_indicator(
            records, indicator, params, lookback_bars=len(records), tail_bars=TAIL
        )
        if not check.holds(
            f"the service refused: {result.get('message')}", result.get("status") == "success"
        ):
            return
        expected = _table()["expected"][name][-TAIL:]
        for offset, (row, want) in enumerate(zip(result["series"], expected, strict=True)):
            check.near(f"bar_{offset - TAIL}", row[column], want)

    return body


def check_nested_warmup(check: Check) -> None:
    """SMA(9) of RSI(14): the RSI warm-up bars are skipped, not carried into every later value (#2029)."""
    from services.indicator_service import compute_indicator

    rsi = [math.nan if value is None else value for value in _table()["expected"]["rsi"]]
    defined = [value for value in rsi if not math.isnan(value)]
    expected = [value for value in reference.sma(defined, NESTED_LENGTH) if value is not None][
        -TAIL:
    ]
    result = compute_indicator(
        None, "sma", {"period": NESTED_LENGTH}, source_series=rsi, tail_bars=TAIL
    )
    if not check.holds(
        f"the service refused: {result.get('message')}", result.get("status") == "success"
    ):
        return
    for offset, (row, want) in enumerate(zip(result["series"], expected, strict=True)):
        check.near(f"bar_{offset - TAIL}", row["value"], want)


INDICATORS = ("sma", "ema", "rsi", "atr", "supertrend", "supertrend_direction", "vwap")


def specs() -> list[Spec]:
    found = [
        Spec(
            f"ta-{name.replace('_', '-')}",
            f"openalgo.ta {name} matches TradingView's definition on every bar, warm-up included.",
            FORMULA,
            ta_case(name),
        )
        for name in INDICATORS
    ]
    found += [
        Spec(
            f"indicator-service-{name.replace('_', '-')}",
            f"A Flow Indicator node's {name} tail matches the reference over two sessions.",
            FORMULA,
            service_case(name),
        )
        for name in INDICATORS
    ]
    found.append(
        Spec(
            "indicator-nested-warmup",
            "An indicator chained on another skips the upstream warm-up bars.",
            NUMERIC,
            check_nested_warmup,
            (2029,),
        )
    )
    return found


def run(ctx: SuiteContext) -> SuiteResult:
    prepare(ctx.root)
    return run_suite(ctx, specs())
