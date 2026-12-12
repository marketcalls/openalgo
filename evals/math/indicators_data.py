"""The fixed OHLCV series the indicator cases run on, and the reference values for it.

Two sessions of one-minute bars from a seeded walk, so a VWAP that does not
restart at the second session's open shows. ``python -m evals.math.vectors``
writes the series and the reference values to ``data/indicators.json``.
"""

from __future__ import annotations

import random
from datetime import datetime, timedelta
from typing import Any

from evals.math import reference

SEED = 314
BARS_PER_SESSION = 90
SESSIONS = ("2026-12-21", "2026-12-22")
LENGTHS = {"sma": 20, "ema": 20, "rsi": 14, "atr": 14, "supertrend": 10}
SUPERTREND_FACTOR = 3.0


def series() -> dict[str, list[Any]]:
    rng = random.Random(SEED)
    out: dict[str, list[Any]] = {
        key: [] for key in ("timestamp", "open", "high", "low", "close", "volume")
    }
    close = 1000.0
    for day in SESSIONS:
        start = datetime.fromisoformat(f"{day}T09:15:00+05:30")
        for minute in range(BARS_PER_SESSION):
            opening = close
            close = round(close * (1 + rng.gauss(0.0, 0.004)), 2)
            out["timestamp"].append((start + timedelta(minutes=minute)).isoformat())
            out["open"].append(opening)
            out["high"].append(round(max(opening, close) * (1 + abs(rng.gauss(0, 0.0015))), 2))
            out["low"].append(round(min(opening, close) * (1 - abs(rng.gauss(0, 0.0015))), 2))
            out["close"].append(close)
            out["volume"].append(rng.randint(500, 9000))
    return out


def table() -> dict[str, Any]:
    bars = series()
    high, low, close, volume = bars["high"], bars["low"], bars["close"], bars["volume"]
    line, direction = reference.supertrend(
        high, low, close, LENGTHS["supertrend"], SUPERTREND_FACTOR
    )
    sessions = [stamp[:10] for stamp in bars["timestamp"]]
    return {
        "about": "Two sessions of one-minute bars and their reference indicator values, in TradingView's conventions: EMA seeded with the first value, RSI and ATR on Wilder's average seeded with a simple mean, Supertrend direction -1 while up, VWAP on hlc3 restarted each session. Written by python -m evals.math.vectors.",
        "lengths": LENGTHS,
        "supertrend_factor": SUPERTREND_FACTOR,
        "bars": bars,
        "expected": {
            "sma": reference.sma(close, LENGTHS["sma"]),
            "ema": reference.ema(close, LENGTHS["ema"]),
            "rsi": reference.rsi(close, LENGTHS["rsi"]),
            "atr": reference.atr(high, low, close, LENGTHS["atr"]),
            "supertrend": line,
            "supertrend_direction": direction,
            "vwap": reference.session_vwap(high, low, close, volume, sessions),
        },
    }
