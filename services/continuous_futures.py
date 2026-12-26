"""Logical NFO index futures. Never synthesize a broker symbol or token."""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import date, datetime
from typing import TYPE_CHECKING, cast
from zoneinfo import ZoneInfo

if TYPE_CHECKING:
    from database.symbol import SymToken

_ALIAS = re.compile(r"(BANKNIFTY|NIFTY)([12])!")


def is_continuous(symbol: str, exchange: str | None) -> bool:
    return (
        exchange in (None, "NFO")
        and isinstance(symbol, str)
        and _ALIAS.fullmatch(symbol.upper()) is not None
    )


def select_contract(
    alias: str, contracts: Iterable[SymToken], today: date
) -> tuple[SymToken, str] | None:
    """Return the ranked listing and last date on which that rank is valid."""
    match = _ALIAS.fullmatch(alias.upper())
    if not match:
        return None
    root, rank = match.groups()
    months = {}
    for row in contracts:
        if row.exchange != "NFO" or row.instrumenttype not in ("FUT", "FUTIDX"):
            continue
        # The legacy SQLAlchemy model types instance values as Column[str].
        expiry_text = cast(str, row.expiry)
        try:
            expiry = datetime.strptime(expiry_text, "%d-%b-%y").date()
        except (TypeError, ValueError):
            continue
        if expiry < today or row.symbol != root + expiry_text.replace("-", "").upper() + "FUT":
            continue
        month = expiry.year, expiry.month
        if month in months:
            # Conflicting listings or duplicate broker tokens are unsafe to rank.
            return None
        months[month] = (expiry, row)
    listed = sorted(months.values())
    if len(listed) < int(rank):
        return None
    front = listed[0][0]
    expiry, row = listed[int(rank) - 1]
    if (expiry.year - front.year) * 12 + expiry.month - front.month != int(rank) - 1:
        return None
    return row, front.isoformat()


def resolve_continuous(alias: str) -> tuple[SymToken, str] | None:
    from database.symbol import SymToken, db_session

    root = alias[:-2].upper()
    rows = (
        db_session.query(SymToken)
        .filter(
            SymToken.exchange == "NFO",
            SymToken.instrumenttype.in_(("FUT", "FUTIDX")),
            SymToken.symbol.like(f"{root}%FUT"),
        )
        .all()
    )
    return select_contract(alias, rows, datetime.now(ZoneInfo("Asia/Kolkata")).date())


def market_symbol(symbol: str, exchange: str) -> str | None:
    if not is_continuous(symbol, exchange):
        return symbol
    resolved = resolve_continuous(symbol)
    return cast(str, resolved[0].symbol) if resolved else None
