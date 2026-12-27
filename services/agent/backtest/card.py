"""A backtest's result card, and the line a chat app sends in its place.

The card is a ``viz`` frame of kind ``backtest``: every number on it comes from
the run's own result, never from the model. A chat app cannot draw it, so it
sends :func:`chat_line` instead, with the tearsheet's address on this server.
"""

from __future__ import annotations

import ast
import os
from collections.abc import Mapping
from typing import Any

KIND = "backtest"
ROUTE = "/agent/api/backtests"
#: The figures of the card's strip, in its order.
STRIP = (
    "net_profit",
    "total_return_pct",
    "cagr_pct",
    "max_drawdown_pct",
    "max_drawdown_amount",
    "trades",
    "open_trades",
    "win_rate_pct",
    "profit_factor",
    "sharpe",
    "exposure_pct",
    "total_costs",
    "end_equity",
)
SIZERS = {
    "percent": "{0:g}% of equity per trade",
    "value": "Rs {0} per trade",
    "qty": "{0:g} shares per trade",
    "lots": "{0:g} lots per trade",
    "fixed_risk": "risking {0:g}% of equity per trade",
    "atr_risk": "risking {0:g}% of equity per trade, ATR sized",
}


def url(run_id: str, name: str) -> str:
    """The address of one of a run's files on this server."""
    return f"{ROUTE}/{run_id}/{name}"


def rupees(value: Any) -> str:
    """Rupees in the Indian grouping, whole: ``Rs 1,06,069`` and ``Rs -4,32,562``."""
    if not isinstance(value, int | float):
        return "Rs -"
    whole = round(float(value))
    digits = str(abs(whole))
    if len(digits) > 3:
        head, tail = digits[:-3], digits[-3:]
        pairs = [head[max(index - 2, 0) : index] for index in range(len(head), 0, -2)]
        digits = ",".join([*reversed(pairs), tail])
    return f"Rs {'-' if whole < 0 else ''}{digits}"


def position_size(code: str) -> str:
    """How the strategy sizes its trades, read from its first sizer, ``qty`` or ``lots``."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return ""
    for node in ast.walk(tree):
        found = _sizer(node) or _keyword_size(node)
        if found:
            return found
    return "all the equity, less the engine's cash buffer"


def _sizer(node: ast.AST) -> str:
    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
        return ""
    owner = node.func.value
    is_size = isinstance(owner, ast.Attribute) and owner.attr == "size"
    template = SIZERS.get(node.func.attr)
    if not is_size or template is None or not node.args:
        return ""
    first = node.args[0]
    if not isinstance(first, ast.Constant) or not isinstance(first.value, int | float):
        return ""
    value = rupees(first.value)[3:] if node.func.attr == "value" else first.value
    return template.format(value)


def _keyword_size(node: ast.AST) -> str:
    if not isinstance(node, ast.Call):
        return ""
    for keyword in node.keywords:
        if keyword.arg in ("qty", "lots") and isinstance(keyword.value, ast.Constant):
            return SIZERS[keyword.arg].format(keyword.value.value)
    return ""


def spec(
    run_id: str,
    found: Mapping[str, Any],
    header: Mapping[str, Any],
    code: str,
) -> dict[str, Any]:
    """The card: the header, the strip, the curves, the years, the best and worst trades, the marks and the code."""
    figures = found.get("metrics") or {}
    drawn = found.get("card") or {}
    yearly = found.get("yearly_returns_pct") or {}
    return {
        **header,
        "run_id": run_id,
        "metrics": {name: figures.get(name) for name in STRIP},
        "benchmark_return_pct": found.get("benchmark_return_pct"),
        "curve": drawn.get("curve") or [],
        "yearly": [[year, value] for year, value in yearly.items()],
        "best_trades": found.get("best_trades") or [],
        "worst_trades": found.get("worst_trades") or [],
        "markers": drawn.get("markers") or [],
        "tearsheet_url": url(run_id, "tearsheet"),
        "trades_url": url(run_id, "trades"),
        "code": code,
    }


def chat_line(shown: Mapping[str, Any]) -> str:
    """What a chat app sends for the card: the run in two lines, and where its tearsheet is."""
    figures = shown.get("metrics") or {}
    period = shown.get("period") or {}
    host = os.getenv("HOST_SERVER", "http://127.0.0.1:5000").rstrip("/")
    first = (
        f"Backtest of {shown.get('strategy')} on {shown.get('exchange')}:{shown.get('symbol')}, "
        f"{shown.get('interval')}, {period.get('start')} to {period.get('end')}, "
        f"capital {rupees(shown.get('capital'))}."
    )
    second = (
        f"Net profit {rupees(figures.get('net_profit'))} ({_percent(figures.get('total_return_pct'))}), "
        f"CAGR {_percent(figures.get('cagr_pct'))}, max drawdown {_percent(figures.get('max_drawdown_pct'))}, "
        f"{figures.get('trades')} trades, win rate {_percent(figures.get('win_rate_pct'))}."
    )
    return f"{first}\n{second}\nTearsheet: {host}{shown.get('tearsheet_url')}"


def _percent(value: Any) -> str:
    return f"{value:.2f}%" if isinstance(value, int | float) else "-"
