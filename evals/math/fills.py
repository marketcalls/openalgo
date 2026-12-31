"""Fill sequences that every P&L surface must agree on, and the reference totals for them.

A sequence holds one contract's fills in time order: entries, partial exits,
re-entries, flips through zero, longs and shorts. Its reference answer is the
cash-flow total (:func:`evals.math.reference.cash_flow_pnl`), which needs no
cost basis rule, plus the weighted-average-cost split into realized and open.
``python -m evals.math.vectors`` writes them to ``data/fill_sequences.json``.
"""

from __future__ import annotations

import random
from collections.abc import Sequence
from typing import Any

from evals.math import reference

SEED = 20261209
LOT = 75
SEQUENCES = 24
HAND_WRITTEN: dict[str, tuple[tuple[str, int, float], ...]] = {
    "partial-exit-then-rally": (("BUY", 100, 100.0), ("SELL", 50, 110.0)),
    "flip-long-to-short": (("BUY", 150, 200.0), ("SELL", 225, 210.0)),
    "short-cover-in-parts": (("SELL", 150, 300.0), ("BUY", 75, 290.0), ("BUY", 75, 305.0)),
    "exit-and-reenter": (("BUY", 75, 100.0), ("SELL", 75, 104.0), ("BUY", 150, 102.0)),
}
HAND_WRITTEN_MARKS: dict[str, float] = {
    "partial-exit-then-rally": 120.0,
    "flip-long-to-short": 205.0,
    "short-cover-in-parts": 295.0,
    "exit-and-reenter": 106.0,
}


def _random_sequence(rng: random.Random) -> tuple[list[tuple[str, int, float]], float]:
    price = rng.choice((95.0, 180.0, 245.5, 412.0))
    position = 0
    fills: list[tuple[str, int, float]] = []
    for _ in range(rng.randint(3, 8)):
        price = round(max(price + rng.choice((-1, 1)) * rng.randint(0, 40) * 0.05 * 10, 0.05), 2)
        lots = rng.randint(1, 4)
        if position != 0 and rng.random() < 0.55:
            side = "SELL" if position > 0 else "BUY"
            lots = rng.randint(1, abs(position) // LOT + 2)
        else:
            side = rng.choice(("BUY", "SELL"))
        quantity = lots * LOT
        fills.append((side, quantity, price))
        position += quantity if side == "BUY" else -quantity
    mark = round(price + rng.randint(-30, 30) * 0.05 * 10, 2)
    return fills, max(mark, 0.05)


def sequences() -> dict[str, tuple[list[tuple[str, int, float]], float]]:
    rng = random.Random(SEED)
    found: dict[str, tuple[list[tuple[str, int, float]], float]] = {
        name: (list(fills), HAND_WRITTEN_MARKS[name]) for name, fills in HAND_WRITTEN.items()
    }
    for index in range(SEQUENCES):
        found[f"generated-{index:02d}"] = _random_sequence(rng)
    return found


def as_fills(raw: Sequence[Sequence[Any]]) -> list[reference.Fill]:
    return [reference.Fill(str(side), float(qty), float(px)) for side, qty, px in raw]


def table() -> dict[str, Any]:
    rows = []
    for name, (raw, mark) in sequences().items():
        fills = as_fills(raw)
        quantity, average, realized = reference.average_cost(fills)
        rows.append(
            {
                "id": name,
                "fills": [list(fill) for fill in raw],
                "mark": mark,
                "expected": {
                    "total": reference.cash_flow_pnl(fills, mark),
                    "open_quantity": quantity,
                    "average_price": average,
                    "realized": realized,
                },
            }
        )
    return {
        "about": "One contract's fills in time order with the mark they are valued at, and the reference total (cash flow) and weighted-average-cost split. Written by python -m evals.math.vectors.",
        "lot_size": LOT,
        "sequences": rows,
    }
