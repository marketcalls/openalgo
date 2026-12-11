"""A bare underlying on a derivatives exchange, read as its near-month future.

``CRUDEOIL`` on MCX names no contract: MCX lists ``CRUDEOIL19DEC26FUT`` and the
months after it, and no spot. The market data tools read such a name as its
nearest unexpired future, matched on the exact base so GOLD never lands on
GOLDM or GOLDPETAL, and say which contract they read so the figure is never
taken for a spot price.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from services import search_service
from services.option_symbol_service import find_near_month_futures

__all__ = [
    "MAX_NEAR_MATCHES",
    "NEAR_MONTH_EXCHANGES",
    "NearMonth",
    "near_month_of",
    "unknown_name",
]

#: The exchanges where a bare underlying names its near-month future.
NEAR_MONTH_EXCHANGES = frozenset({"MCX", "NFO", "BFO", "CDS"})
#: Most listed symbols an unknown name's answer offers instead.
MAX_NEAR_MATCHES = 5


@dataclass(frozen=True)
class NearMonth:
    """A bare underlying the model named, and the near-month future read for it."""

    asked: str
    symbol: str
    exchange: str
    expiry: str

    @property
    def title(self) -> str:
        return f"{self.asked}, near month: {self.symbol}"

    @property
    def notice(self) -> str:
        return (
            f"{self.asked} on {self.exchange} is an underlying, not a contract: this is its "
            f"near-month future {self.symbol} (expiry {self.expiry}), not a spot price."
        )

    def wire(self) -> dict[str, str]:
        """The card's ``resolved`` entry: ``{from, symbol, exchange, expiry}``."""
        return {
            "from": self.asked,
            "symbol": self.symbol,
            "exchange": self.exchange,
            "expiry": self.expiry,
        }


def near_month_of(symbol: str, exchange: str) -> NearMonth | None:
    """The near-month future of ``symbol`` on ``exchange``, for a name not listed there.

    Args:
        symbol: A name the symbol database does not list on ``exchange``.
        exchange: The exchange the model asked for.

    Returns:
        The future, or None when ``exchange`` is not a derivatives exchange or
        ``symbol`` is the base of no unexpired future there.
    """
    if exchange not in NEAR_MONTH_EXCHANGES:
        return None
    found = find_near_month_futures(symbol, exchange)
    if not found:
        return None
    return NearMonth(symbol, str(found["symbol"]), str(found["exchange"]), str(found["expiry"]))


def _near_matches(name: str, exchange: str, api_key: str) -> list[str]:
    success, payload, _status = search_service.search_symbols(
        query=name, exchange=exchange, api_key=api_key
    )
    rows = payload.get("data") if success and isinstance(payload, Mapping) else None
    found: list[str] = []
    for row in rows if isinstance(rows, list) else []:
        symbol = str(row.get("symbol") or "") if isinstance(row, Mapping) else ""
        if symbol.startswith(name) and symbol not in found:
            found.append(symbol)
        if len(found) == MAX_NEAR_MATCHES:
            break
    return found


def unknown_name(name: str, exchange: str, api_key: str) -> str:
    """What to tell the model about a name that is neither listed nor an underlying.

    Args:
        name: The name the model passed.
        exchange: The exchange it was asked on.
        api_key: The run's API key, for the symbol search.

    Returns:
        One sentence, with up to :data:`MAX_NEAR_MATCHES` listed symbols on
        ``exchange`` that start with ``name``.
    """
    matches = _near_matches(name, exchange, api_key)
    offered = (
        f"Near matches on {exchange}: {', '.join(matches)}."
        if matches
        else f"No symbol listed on {exchange} starts with {name}."
    )
    return (
        f"{name} is neither a symbol listed on {exchange} nor an underlying with a live "
        f"future there. {offered}"
    )
