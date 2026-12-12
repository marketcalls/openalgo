"""A bare underlying on a derivatives exchange, read as its near-month future.

``CRUDEOIL`` on MCX names no contract: MCX lists ``CRUDEOIL19DEC26FUT`` and the
months after it, and no spot. The market data tools read such a name as its
nearest unexpired future, matched on the exact base so GOLD never lands on
GOLDM or GOLDPETAL, and say which contract they read so the figure is never
taken for a spot price. On its expiry day a contract stays the near month
until its own session closes, by the market calendar, and the next one is read
after that.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy.exc import SQLAlchemyError

from database.symbol import SymToken
from services import option_symbol_service, search_service
from services.contract_session import contract_session_window
from utils.logging import get_logger

logger = get_logger(__name__)

__all__ = [
    "MAX_NEAR_MATCHES",
    "NEAR_MONTH_EXCHANGES",
    "NearMonth",
    "Resolution",
    "instruments_loaded",
    "resolve_unlisted",
    "unknown_name",
]

#: The exchanges where a bare underlying names its near-month future.
NEAR_MONTH_EXCHANGES = frozenset({"MCX", "NFO", "BFO", "CDS"})
#: Most listed symbols an unknown name's answer offers instead.
MAX_NEAR_MATCHES = 5
#: How the trader loads the instrument list, in the app's own words.
LOAD_MASTER_CONTRACTS = (
    "Master contracts download after login; to load them now, open the Master Contract "
    "page and choose Force Download."
)


@dataclass(frozen=True)
class NearMonth:
    """A bare underlying the model named, and the near-month future read for it."""

    asked: str
    symbol: str
    exchange: str
    expiry: str
    expires_today: bool = False

    @property
    def title(self) -> str:
        due = " (expires today)" if self.expires_today else ""
        return f"{self.asked}, near month: {self.symbol}{due}"

    @property
    def notice(self) -> str:
        line = (
            f"{self.asked} on {self.exchange} is an underlying, not a contract: this is its "
            f"near-month future {self.symbol} (expiry {self.expiry}), not a spot price."
        )
        return f"{line} It expires today." if self.expires_today else line

    def wire(self) -> dict[str, Any]:
        """The card's ``resolved`` entry: ``{from, symbol, exchange, expiry, expires_today}``."""
        return {
            "from": self.asked,
            "symbol": self.symbol,
            "exchange": self.exchange,
            "expiry": self.expiry,
            "expires_today": self.expires_today,
        }


@dataclass(frozen=True)
class Resolution:
    """What a name the symbol database does not list on an exchange turned out to be.

    Attributes:
        near: The near-month future it reads as, when it is an underlying.
        unreadable: Set when the instrument list cannot answer at all: it is
            not loaded for the exchange, or the lookup failed. Says which, and
            how to load it.
    """

    near: NearMonth | None = None
    unreadable: str = ""


def resolve_unlisted(name: str, exchange: str) -> Resolution:
    """Read a name the symbol database does not list on ``exchange``.

    Args:
        name: The name, in capitals.
        exchange: The exchange the model asked for.

    Returns:
        The near-month future when ``exchange`` is a derivatives exchange and
        ``name`` is the base of a live future there; otherwise an empty
        resolution, or one saying the instrument list cannot answer.
    """
    if exchange not in NEAR_MONTH_EXCHANGES:
        return Resolution()
    now = option_symbol_service.ist_now()
    try:
        upcoming = option_symbol_service.upcoming_futures(name, exchange, now.date())
        near = _trading(name, upcoming, now)
        if near is not None or upcoming:
            return Resolution(near)
        loaded = instruments_loaded(exchange)
    except SQLAlchemyError:
        logger.exception("Near-month lookup for %s on %s failed", name, exchange)
        return Resolution(
            unreadable=(
                f"Master contract lookup failed for {name} on {exchange}, so whether it is "
                f"listed is unknown. Try once more. {LOAD_MASTER_CONTRACTS}"
            )
        )
    if loaded:
        return Resolution()
    return Resolution(
        unreadable=(
            f"Master contracts not ready: OpenAlgo holds no {exchange} instruments, so {name} "
            f"cannot be looked up. {LOAD_MASTER_CONTRACTS} If {exchange} stays empty, this "
            "broker may not offer it."
        )
    )


def instruments_loaded(exchange: str) -> bool:
    """Whether the master contract holds any instrument on ``exchange``.

    Raises:
        SQLAlchemyError: When the symbol table cannot be read.
    """
    return SymToken.query.filter(SymToken.exchange == exchange).first() is not None


def _trading(name: str, upcoming: list[dict[str, Any]], now: datetime) -> NearMonth | None:
    today = now.date()
    for future in upcoming:
        symbol, exchange = str(future["symbol"]), str(future["exchange"])
        due = future["expiry_date"] == today
        if due and _close_has_passed(symbol, exchange, now):
            continue
        return NearMonth(name, symbol, exchange, str(future["expiry"]), due)
    return None


def _close_has_passed(symbol: str, exchange: str, now: datetime) -> bool:
    """Whether the contract's session today is known to have ended. The market
    calendar answers None for a failed read as for a closed day, so None is not
    taken as a close: the contract stays the near month, flagged as expiring."""
    window = contract_session_window(symbol, exchange, now.date())
    return window is not None and now.timestamp() * 1000 > window["end_ms"]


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
