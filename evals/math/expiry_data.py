"""Options priced at a fixed moment, each closing when the dated expiry rule says (#2695).

The time left is the only input that changes between them, so a service or a
page that closes every series at one fixed time reads the wrong days to expiry
in every window where the close differs. Written to ``data/expiry_close.json``
by ``python -m evals.math.vectors`` for the frontend evals.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from evals.math import reference


@dataclass(frozen=True)
class Leg:
    """One call valued ``at`` an IST moment, closing at the dated rule's time for its series."""

    root: str
    series: str
    expiry: str
    strike: float
    forward: float
    sigma: float
    at: datetime

    @property
    def closes(self) -> datetime:
        return reference.expiry_instant(self.expiry, self.series)

    @property
    def days(self) -> float:
        return (self.closes - self.at).total_seconds() / 86400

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
STOCK_EXPIRY_DAY = Leg(
    "RELIANCE", "stock", "29DEC26", 1300.0, 1300.0, 0.25, _ist(2026, 12, 29, 15, 35)
)
#: Two days out: one leg in each window of the dated close, index and stock.
DATED_CLOSES = (
    Leg("NIFTY", "index", "28JUL26", 24000.0, 24000.0, 0.15, _ist(2026, 7, 26, 12, 0)),
    Leg("NIFTY", "index", "29SEP26", 24000.0, 24000.0, 0.15, _ist(2026, 9, 27, 12, 0)),
    Leg("NIFTY", "index", "29DEC26", 24000.0, 24000.0, 0.15, _ist(2026, 12, 27, 12, 0)),
    Leg("RELIANCE", "stock", "29DEC26", 1300.0, 1300.0, 0.25, _ist(2026, 12, 27, 12, 0)),
)


def table() -> dict[str, Any]:
    return {
        "about": "Days to expiry at a fixed moment under the dated NSE and BSE expiry close (#2695). Written by python -m evals.math.vectors.",
        "legs": [
            {
                "root": leg.root,
                "series": leg.series,
                "expiry": leg.expiry,
                "at": leg.at.isoformat(),
                "closes": leg.closes.isoformat(),
                "days": leg.days,
            }
            for leg in (*DATED_CLOSES, INDEX_EXPIRY_DAY, STOCK_EXPIRY_DAY)
        ],
    }
