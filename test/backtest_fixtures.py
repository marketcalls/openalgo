"""The fixed bars the backtest tests run on, served as the history service serves them."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pandas as pd

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "backtest"
EXAMPLES = (
    Path(__file__).resolve().parent.parent / ".claude" / "skills" / "backtesting" / "examples"
)
IST = "Asia/Kolkata"
FILES = {
    ("SBIN", "NSE", "D"): "sbin_daily.csv",
    ("SBIN", "NSE", "5m"): "sbin_5m.csv",
    ("NIFTY", "NSE_INDEX", "D"): "nifty_daily.csv",
}


def example(name: str) -> str:
    """One of the skill's worked examples."""
    return (EXAMPLES / f"{name}.py").read_text(encoding="utf-8")


def records(
    symbol: str, exchange: str, interval: str, start: str, end: str
) -> list[dict[str, Any]]:
    """The fixture's candles from ``start`` to ``end``, both days included, as history rows."""
    name = FILES.get((symbol, exchange, interval))
    if name is None:
        return []
    frame = pd.read_csv(FIXTURES / name)
    days = (
        pd.to_datetime(frame["timestamp"], unit="s", utc=True)
        .dt.tz_convert(IST)
        .dt.strftime("%Y-%m-%d")
    )
    kept = frame[(days >= start) & (days <= end)]
    return kept.to_dict("records")


def fake_history(
    calls: list[tuple] | None = None,
) -> Callable[..., tuple[bool, dict[str, Any], int]]:
    """A ``history_service.get_history`` that answers from the fixture, Historify first."""

    def get_history(
        symbol: str,
        exchange: str,
        interval: str,
        start_date: str,
        end_date: str,
        api_key: str | None = None,
        source: str = "api",
        **_: Any,
    ) -> tuple[bool, dict[str, Any], int]:
        if calls is not None:
            calls.append((symbol, exchange, interval, start_date, end_date, source))
        rows = records(symbol, exchange, interval, start_date, end_date)
        if not rows:
            return (
                False,
                {"status": "error", "message": f"No data found for {symbol}:{exchange}"},
                404,
            )
        return True, {"status": "success", "data": rows}, 200

    return get_history


def frame_of(rows: list[dict[str, Any]]) -> pd.DataFrame:
    """Rows as the engine reads own bars: IST timestamps and the price and volume columns."""
    frame = pd.DataFrame(rows)
    frame["timestamp"] = pd.to_datetime(frame["timestamp"], unit="s", utc=True).dt.tz_convert(IST)
    return frame[["timestamp", "open", "high", "low", "close", "volume"]]
