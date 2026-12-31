"""Options priced at a fixed moment, their time left running to the settlement cut-off (#2695).

The trading close moved twice in 2026 and a stock series now trades to 15:45
on its expiry day, while the settlement price of every series is fixed by
15:30 (``reference.SETTLEMENT_CUTOFF`` names the sources). The legs sit in
each window of the trading close, and on a stock expiry day before and after
the cut-off, so a service or a page that prices to the trading close reads the
wrong days to expiry on them. Written to ``data/expiry_close.json`` by
``python -m evals.math.vectors`` for the frontend evals.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from evals.math import reference


@dataclass(frozen=True)
class Leg:
    """One call of an "index" or "stock" ``series``, valued ``at`` an IST moment."""

    root: str
    series: str
    expiry: str
    strike: float
    forward: float
    sigma: float
    at: datetime

    @property
    def cutoff(self) -> datetime:
        return reference.expiry_instant(self.expiry)

    @property
    def days(self) -> float:
        """Days of time value left: none once the settlement price is fixed."""
        return max(0.0, (self.cutoff - self.at).total_seconds() / 86400)

    @property
    def years(self) -> float:
        return self.days / 365

    @property
    def symbol(self) -> str:
        return f"{self.root}{self.expiry}{int(self.strike)}CE"


def _ist(year: int, month: int, day: int, hour: int, minute: int) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=reference.IST)


WEEK_OUT = Leg("NIFTY", "index", "30DEC26", 24200.0, 24000.0, 0.15, _ist(2026, 12, 23, 15, 30))
INDEX_EXPIRY_DAY = Leg(
    "NIFTY", "index", "29DEC26", 24000.0, 24000.0, 0.15, _ist(2026, 12, 29, 15, 20)
)
#: Ninety minutes before the cut-off, clear of the last-hour floor the index leg meets; a
#: service pricing to the 15:45 trading close would count 105.
STOCK_EXPIRY_DAY = Leg(
    "RELIANCE", "stock", "29DEC26", 1300.0, 1300.0, 0.25, _ist(2026, 12, 29, 14, 0)
)
#: Five minutes after the cut-off, ten before the series stops trading.
STOCK_AFTER_CUTOFF = Leg(
    "RELIANCE", "stock", "29DEC26", 1300.0, 1300.0, 0.25, _ist(2026, 12, 29, 15, 35)
)
STOCK_TRADING_CLOSE = _ist(2026, 12, 29, 15, 45)
#: Two days out: one leg in each window of the trading close, index and stock.
TRADING_CLOSE_WINDOWS = (
    Leg("NIFTY", "index", "28JUL26", 24000.0, 24000.0, 0.15, _ist(2026, 7, 26, 12, 0)),
    Leg("NIFTY", "index", "29SEP26", 24000.0, 24000.0, 0.15, _ist(2026, 9, 27, 12, 0)),
    Leg("NIFTY", "index", "29DEC26", 24000.0, 24000.0, 0.15, _ist(2026, 12, 27, 12, 0)),
    Leg("RELIANCE", "stock", "29DEC26", 1300.0, 1300.0, 0.25, _ist(2026, 12, 27, 12, 0)),
)


def table() -> dict[str, Any]:
    return {
        "about": "Days of time value left at a fixed moment: to the 15:30 IST settlement cut-off in every window of the NSE and BSE trading close, and none after it (#2695). Written by python -m evals.math.vectors.",
        "legs": [
            {
                "root": leg.root,
                "series": leg.series,
                "expiry": leg.expiry,
                "at": leg.at.isoformat(),
                "cutoff": leg.cutoff.isoformat(),
                "days": leg.days,
            }
            for leg in (
                *TRADING_CLOSE_WINDOWS,
                INDEX_EXPIRY_DAY,
                STOCK_EXPIRY_DAY,
                STOCK_AFTER_CUTOFF,
            )
        ],
    }
