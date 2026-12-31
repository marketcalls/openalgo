"""Master contract fixtures for the symbol cache: rows written out, rows generated, and a clock past the reset.

The cache under test is the one OpenAlgo runs, ``database.token_db_enhanced``,
loaded from the scratch world's ``symtoken`` table exactly as a login loads it.
"""

from __future__ import annotations

import json
import random
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, tzinfo
from pathlib import Path
from typing import Any
from unittest import mock

DATA = Path(__file__).resolve().parent / "data"
BROKER = "evals"
EXCHANGES: tuple[str, ...] = ("NSE", "BSE", "NFO", "BFO", "CDS", "MCX")


@dataclass(frozen=True)
class Row:
    """One master contract row, as a broker plugin stores it in ``symtoken``."""

    symbol: str
    brsymbol: str
    name: str
    exchange: str
    brexchange: str
    token: str
    expiry: str | None = None
    strike: float | None = None
    lotsize: int = 1
    instrumenttype: str = "EQ"
    tick_size: float = 0.05

    @property
    def identity(self) -> tuple[str, str]:
        """What names one instrument: its exchange and its token."""
        return self.exchange, self.token


def collisions() -> tuple[Row, ...]:
    """The written-out fixture: twelve rows over seven exchanges sharing six tokens."""
    raw = json.loads((DATA / "symbol_collisions.json").read_text(encoding="utf-8"))
    return tuple(Row(**row) for row in raw["rows"])


def _derivative(
    rng: random.Random, exchange: str, index: int
) -> tuple[str, str | None, float | None, str]:
    underlying = {"NFO": "NIFTY", "BFO": "SENSEX", "CDS": "USDINR", "MCX": "CRUDEOIL"}[exchange]
    strike = float(rng.randrange(100, 900) * 50)
    kind = rng.choice(("CE", "PE", "FUT"))
    if kind == "FUT":
        return f"{underlying}{index:03d}31DEC26FUT", "31-DEC-26", None, kind
    return f"{underlying}{index:03d}31DEC26{int(strike)}{kind}", "31-DEC-26", strike, kind


def generated(per_exchange: int, seed: int) -> tuple[Row, ...]:
    """Rows over six exchanges whose tokens are drawn from one shared pool, so most collide.

    Within an exchange the symbol, the broker symbol and the token are each
    unique, as in a real master contract; across exchanges they repeat.
    """
    rng = random.Random(seed)
    pool = [str(10_000 + number) for number in range(int(per_exchange * 1.25))]
    rows: list[Row] = []
    for exchange in EXCHANGES:
        tokens = rng.sample(pool, per_exchange)
        for index, token in enumerate(tokens):
            if exchange in ("NSE", "BSE"):
                symbol, expiry, strike, kind = f"EQ{index:05d}", None, None, "EQ"
            else:
                symbol, expiry, strike, kind = _derivative(rng, exchange, index)
            rows.append(
                Row(
                    symbol=symbol,
                    brsymbol=f"{symbol}-{exchange[:1]}",
                    name=symbol[:6],
                    exchange=exchange,
                    brexchange=exchange,
                    token=token,
                    expiry=expiry,
                    strike=strike,
                    instrumenttype=kind,
                )
            )
    return tuple(rows)


def store(rows: Sequence[Row]) -> None:
    """Replace the scratch master contract with ``rows`` and load the symbol cache from it."""
    from database import qty_freeze_db, token_db_enhanced
    from database import symbol as symbol_db

    symbol_db.init_db()
    qty_freeze_db.init_db()
    session = symbol_db.db_session
    try:
        session.query(symbol_db.SymToken).delete()
        session.bulk_insert_mappings(symbol_db.SymToken, [asdict(row) for row in rows])
        session.commit()
    finally:
        session.remove()
    token_db_enhanced.clear_cache()
    if not token_db_enhanced.load_cache_for_broker(BROKER):
        raise RuntimeError("the symbol cache did not load the fixture")
    symbol_db.db_session.remove()


def unload() -> None:
    """Empty the symbol cache and the scratch master contract."""
    from database import symbol as symbol_db
    from database import token_db_enhanced

    token_db_enhanced.clear_cache()
    try:
        symbol_db.db_session.query(symbol_db.SymToken).delete()
        symbol_db.db_session.commit()
    finally:
        symbol_db.db_session.remove()


@contextmanager
def past_the_reset(minutes_after: int = 1) -> Iterator[datetime]:
    """The symbol cache's clock moved to ``minutes_after`` past its next session reset.

    Yields the reset time. Only ``database.token_db_enhanced`` reads the moved
    clock; everything else keeps the real one.
    """
    from database import token_db_enhanced

    reset = token_db_enhanced.get_cache().next_reset_time
    if reset is None:
        raise RuntimeError("the symbol cache holds no session reset time")
    shift = reset - datetime.now(reset.tzinfo) + timedelta(minutes=minutes_after)

    class ShiftedClock(datetime):
        @classmethod
        def now(cls, tz: tzinfo | None = None) -> Any:
            return datetime.now(tz) + shift

    with mock.patch.object(token_db_enhanced, "datetime", ShiftedClock):
        yield reset
