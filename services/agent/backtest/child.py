"""A backtest's own process: one checked strategy, run on the bars beside it.

Started by :mod:`services.agent.backtest.runner` through
:func:`services.agent.routine_code.run_script`, with ``-I``, in a scratch
folder holding the strategy, its bars and, when there is a benchmark, the
benchmark's closes. It imports nothing of the server: its settings, the names
of those files among them, arrive in the ``openalgo_routine`` module, and none
of them is a secret. It writes its result, and on success its trades and
tearsheet, into the same folder, and prints nothing of its own.

SECURITY: the strategy runs with only the builtins the check allows
(:data:`services.agent.backtest.check.BUILTINS`, handed in as ``builtins``) and
an ``__import__`` that loads only the modules of :data:`IMPORTABLE`, each with
only the names listed for it, whether or not this process has loaded it
already. ``time`` is among them because C code imports it through the
strategy's own ``__import__`` while a strategy frame runs: ``strftime`` on a
datetime does on CPython 3.12 to 3.14. It is a second fence behind
:mod:`services.agent.backtest.check`, not the boundary itself.
"""

from __future__ import annotations

import builtins
import json
import math
import sys
import traceback
import warnings
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import numpy as np
import openalgo.backtest as bt
import pandas as pd

IST = "Asia/Kolkata"
#: What a strategy's ``__import__`` loads: each module, and the names it may take from it.
#: numpy 2.x imports ``numpy._core._methods`` the first time an array is reduced
#: (``mean``, ``std``, ``sum``, ``clip`` and the rest), and ``numpy._core.arrayprint``
#: the first time one is printed, through the ``__import__`` of the frame that
#: asked, which is the strategy's.
IMPORTABLE: dict[str, frozenset[str]] = {
    "openalgo.backtest": frozenset(),
    "openalgo": frozenset({"ta"}),
    "math": frozenset(),
    "time": frozenset(),
    "numpy._core._methods": frozenset(),
    "numpy._core.arrayprint": frozenset(),
}

PERCENT_METRICS = (
    "total_return",
    "cagr",
    "volatility",
    "max_drawdown",
    "exposure",
    "win_rate",
    "best_year",
    "worst_year",
    "best_month",
    "worst_month",
)
OTHER_METRICS = (
    "start_equity",
    "end_equity",
    "net_profit",
    "max_drawdown_amount",
    "max_drawdown_days",
    "longest_drawdown_days",
    "sharpe",
    "sortino",
    "calmar",
    "trades",
    "open_trades",
    "winning_trades",
    "losing_trades",
    "profit_factor",
    "expectancy",
    "payoff_ratio",
    "average_win",
    "average_loss",
    "largest_win",
    "largest_loss",
    "max_consecutive_wins",
    "max_consecutive_losses",
    "total_costs",
    "total_slippage",
    "turnover",
)
BENCHMARK_METRICS = ("alpha", "beta", "correlation", "information_ratio", "tracking_error")
TRADE_COLUMNS = (
    "entry_time",
    "exit_time",
    "quantity",
    "entry_price",
    "exit_price",
    "net_pnl",
    "return_pct",
    "days_held",
    "exit_reason",
)
TRADES_SHOWN = 3
WARNINGS_SHOWN = 8
CURVE_POINTS = 400
MARKED_TRADES = 400
TRACEBACK_LINES = 12
MESSAGE_CHARS = 1500


def main() -> None:
    """Run the backtest the settings name and write ``result.json``, whatever happens."""
    settings = dict(sys.modules["openalgo_routine"].backtest)
    files = settings["files"]
    try:
        payload = run(settings, files)
    except Exception as exc:  # noqa: BLE001 - every failure goes back to the model to fix
        payload = failure(exc, files["strategy"])
    Path(files["result"]).write_text(json.dumps(payload, default=str), encoding="utf-8")


def run(settings: Mapping[str, Any], files: Mapping[str, str]) -> dict[str, Any]:
    """The strategy's backtest, shaped for the model and the card."""
    strategy = strategy_class(settings, files["strategy"])
    bars = read_bars(files["bars"])
    benchmark = read_benchmark(files["benchmark"])
    notes: list[str] = []
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        result = backtest(strategy, settings, bars, benchmark, notes)
    raised = [
        str(item.message) for item in caught if "verified only up to" not in str(item.message)
    ]
    trades = result.trade_list()
    trades.to_csv(files["trades"])
    result.tearsheet(files["tearsheet"])
    return shaped(result, trades, bars, [*result.warnings, *raised, *notes])


def strategy_class(settings: Mapping[str, Any], name: str) -> type:
    """The strategy class, its module run with the allowed builtins only."""
    path = Path(name).resolve()
    allowed = {name: getattr(builtins, name) for name in settings["builtins"]}
    allowed["__build_class__"] = builtins.__build_class__
    allowed["__import__"] = _importer(builtins.__import__)
    namespace: dict[str, Any] = {"__builtins__": allowed, "__name__": "strategy"}
    exec(compile(path.read_text(encoding="utf-8"), str(path), "exec"), namespace)  # noqa: S102
    found = namespace.get(settings["class_name"])
    if not (isinstance(found, type) and issubclass(found, bt.Strategy)):
        raise TypeError(f"{settings['class_name']} is not a bt.Strategy class")
    return found


def _importer(real: Callable[..., Any]) -> Callable[..., Any]:
    def guarded(
        name: str, globals_: Any = None, locals_: Any = None, fromlist: Any = (), level: int = 0
    ) -> Any:
        names = IMPORTABLE.get(name)
        taken = {str(item) for item in fromlist or ()}
        if level != 0 or names is None or not taken <= names:
            raise ImportError(f"{name} cannot be imported in a strategy")
        return real(name, globals_, locals_, fromlist, level)

    return guarded


def read_bars(name: str) -> pd.DataFrame:
    """The strategy's bars, their timestamps in IST."""
    frame = pd.read_csv(name)
    frame["timestamp"] = pd.to_datetime(frame["timestamp"], unit="s", utc=True).dt.tz_convert(IST)
    return frame


def read_benchmark(name: str) -> pd.Series | None:
    """The benchmark's daily closes by session date, or None without one."""
    path = Path(name)
    if not path.exists():
        return None
    frame = pd.read_csv(path)
    stamps = pd.to_datetime(frame["timestamp"], unit="s", utc=True).dt.tz_convert(IST)
    return pd.Series(
        frame["close"].to_numpy(), index=pd.DatetimeIndex(stamps.dt.date), name="close"
    )


def backtest(
    strategy: type,
    settings: Mapping[str, Any],
    bars: pd.DataFrame,
    benchmark: pd.Series | None,
    notes: list[str],
) -> Any:
    """``bt.backtest`` on the bars, with no client; again without the benchmark if it is what failed."""
    run_with: dict[str, Any] = {
        "data": bars,
        "start": settings["start"],
        "end": settings["end"],
        "capital": float(settings["capital"]),
    }
    if benchmark is None:
        return bt.backtest(strategy, None, **run_with)
    try:
        return bt.backtest(strategy, None, benchmark=benchmark, **run_with)
    except bt.errors.ConfigError as exc:
        if "benchmark" not in str(exc).lower():
            raise
        notes.append(f"The benchmark could not be used ({exc}); the run has none.")
        return bt.backtest(strategy, None, **run_with)


def clean(value: Any) -> Any:
    """A JSON value: numpy scalars as Python, NaN and infinity as None, floats to 4 places."""
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, float):
        return None if math.isnan(value) or math.isinf(value) else round(value, 4)
    if isinstance(value, pd.Timestamp | pd.Timedelta):
        return None if pd.isna(value) else str(value)
    return value


def shaped(
    result: Any, trades: pd.DataFrame, bars: pd.DataFrame, warned: list[str]
) -> dict[str, Any]:
    """What the run found: the model's figures, in percent where named so, and the card's series."""
    metrics = result.metrics
    figures = {f"{name}_pct": _percent(metrics.get(name)) for name in PERCENT_METRICS}
    figures.update({name: clean(metrics.get(name)) for name in OTHER_METRICS})
    holding = metrics.get("average_holding_seconds")
    figures["average_holding_days"] = clean(holding / 86400) if holding is not None else None
    benchmark_return = metrics.get("benchmark_total_return")
    return {
        "status": "ok",
        "period": {"start": clean(metrics.get("start")), "end": clean(metrics.get("end"))},
        "metrics": figures,
        "benchmark_return_pct": _percent(benchmark_return),
        "benchmark_metrics": {name: clean(metrics.get(name)) for name in BENCHMARK_METRICS}
        if benchmark_return is not None
        else {},
        "yearly_returns_pct": yearly(result),
        "trades_by_exit_reason": {
            str(reason): int(count)
            for reason, count in trades["exit_reason"].value_counts().items()
        }
        if len(trades)
        else {},
        "best_trades": compact(trades.nlargest(TRADES_SHOWN, "net_pnl")) if len(trades) else [],
        "worst_trades": compact(trades.nsmallest(TRADES_SHOWN, "net_pnl")) if len(trades) else [],
        "warnings": list(dict.fromkeys(str(item)[:400] for item in warned))[:WARNINGS_SHOWN],
        "summary_text": result.summary(),
        "card": card(result, bars),
    }


def _percent(value: Any) -> Any:
    value = clean(value)
    return None if value is None else round(float(value) * 100, 2)


def yearly(result: Any) -> dict[str, Any]:
    """Each calendar year's return, in percent."""
    returns = result.performance.yearly_returns
    return {str(year): _percent(value) for year, value in returns.items()}


def compact(trades: pd.DataFrame) -> list[dict[str, Any]]:
    """The trades the model reads: entry and exit, size, prices, P&L, days held and why it ended."""
    rows = []
    for _index, row in trades.iterrows():
        rows.append({name: clean(row.get(name)) for name in TRADE_COLUMNS})
    return rows


def card(result: Any, bars: pd.DataFrame) -> dict[str, Any]:
    """The series the card draws: equity against the benchmark, drawdown, and the trades on the chart."""
    equity = result.equity["equity_rupees"]
    picked = np.unique(np.linspace(0, len(equity) - 1, min(len(equity), CURVE_POINTS)).astype(int))
    drawdown = result.performance.drawdown.reindex(equity.index)
    benchmark = result.performance.benchmark_equity
    if benchmark is not None:
        benchmark = benchmark.reindex(equity.index).ffill()
    points = []
    for position in picked:
        stamp = equity.index[position]
        points.append(
            {
                "time": int(stamp.timestamp()),
                "equity": clean(float(equity.iloc[position])),
                "drawdown_pct": _percent(drawdown.iloc[position]),
                "benchmark": clean(float(benchmark.iloc[position]))
                if benchmark is not None
                else None,
            }
        )
    return {"curve": points, "markers": markers(result, bars)}


def markers(result: Any, bars: pd.DataFrame) -> list[dict[str, Any]]:
    """Each closed trade's entry and exit, at the open of the bar it filled in, as the chart marks a backtest."""
    trades = result.trades
    if trades is None or not len(trades):
        return []
    opens = bars["timestamp"].astype("int64").to_numpy() // 10**6
    marks: list[dict[str, Any]] = []
    for _index, trade in trades.tail(MARKED_TRADES).iterrows():
        long = trade["direction"] == "long"
        units = clean(trade["entry_units"])
        number = int(trade["trade_id"])
        for kind, stamp, price, side in (
            ("entry", trade["entry_time"], trade["entry_price_rupees"], "buy" if long else "sell"),
            ("exit", trade["exit_time"], trade["exit_price_rupees"], "sell" if long else "buy"),
        ):
            if pd.isna(stamp):
                continue
            moment = int(pd.Timestamp(stamp).value // 10**6)
            at = int(np.searchsorted(opens, moment, side="right")) - 1
            marks.append(
                {
                    "time": int(opens[max(at, 0)]),
                    "kind": kind,
                    "side": side,
                    "units": units,
                    "price": clean(price),
                    "tag": "",
                    "tradeIndex": number,
                }
            )
    return marks


def failure(exc: BaseException, strategy_file: str) -> dict[str, Any]:
    """The error the model reads to fix its strategy: the message, and the strategy's own lines in the traceback."""
    frames = [
        f"line {frame.lineno}, in {frame.name}: {(frame.line or '').strip()}"
        for frame in traceback.extract_tb(exc.__traceback__)
        if Path(frame.filename).name == strategy_file
    ]
    message = f"{type(exc).__name__}: {exc}"
    return {
        "status": "error",
        "error": message[:MESSAGE_CHARS],
        "traceback": frames[-TRACEBACK_LINES:],
    }


if __name__ == "__main__":
    main()
