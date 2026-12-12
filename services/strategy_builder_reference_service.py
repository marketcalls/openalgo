"""Resolve the canonical underlying reference used by Strategy Builder charts."""

import re
from collections.abc import Iterable, Mapping
from datetime import date, datetime
from typing import Any

from database.token_db_enhanced import fno_search_symbols
from services.option_symbol_service import (
    NO_SPOT_EXCHANGES,
    no_underlying_future_message,
    resolve_underlying_quote,
)
from utils.constants import CRYPTO_EXCHANGES, INSTRUMENT_PERPFUT

NSE_INDEX_SYMBOLS = {
    "NIFTY",
    "BANKNIFTY",
    "FINNIFTY",
    "MIDCPNIFTY",
    "NIFTYNXT50",
    "NIFTYIT",
    "NIFTYPHARMA",
    "NIFTYBANK",
}

BSE_INDEX_SYMBOLS = {"SENSEX", "BANKEX", "SENSEX50"}


def get_quote_exchange(base_symbol: str, underlying_exchange: str) -> str:
    """Resolve the exchange used for an underlying quote or history request."""
    upper = (underlying_exchange or "").upper()
    if base_symbol in NSE_INDEX_SYMBOLS:
        return "NSE_INDEX"
    if base_symbol in BSE_INDEX_SYMBOLS:
        return "BSE_INDEX"
    if upper == "NFO":
        return "NSE"
    if upper == "BFO":
        return "BSE"
    if upper in ("NSE_INDEX", "BSE_INDEX"):
        return upper
    return upper


_OPTION_EXPIRY = re.compile(r"(\d{2}[A-Z]{3}\d{2})[\d.]+(?:CE|PE)$")


def nearest_leg_expiry(legs: Iterable[Mapping[str, Any]]) -> str | None:
    """The soonest expiry among option legs, as DDMMMYY, or None when no leg names one.

    A strategy chart draws one underlying line, so legs on several expiries
    are drawn against the future of the leg that expires first.
    """
    found: dict[date, str] = {}
    for leg in legs:
        match = _OPTION_EXPIRY.search(str(leg.get("symbol") or "").upper())
        if match is None:
            continue
        try:
            found[datetime.strptime(match.group(1), "%d%b%y").date()] = match.group(1)
        except ValueError:
            continue
    return found[min(found)] if found else None


def resolve_strategy_builder_reference(
    base_symbol: str,
    exchange: str,
    underlying_symbol: str | None = None,
    underlying_exchange: str | None = None,
    expiry: str | None = None,
) -> tuple[str, str] | None:
    """Return one symbol/exchange pair for both chart history and latest quote.

    A canonical pair supplied by the option-chain response takes precedence.
    Venues without a tradable spot fall back to the future the options of
    ``expiry`` (DDMMMYY) are written on, or to their near-month future when no
    expiry is given.
    """
    base = (base_symbol or "").strip().upper()
    venue = (exchange or "").strip().upper()
    if underlying_symbol and underlying_exchange:
        return underlying_symbol.strip().upper(), underlying_exchange.strip().upper()
    if venue in CRYPTO_EXCHANGES:
        perpetuals = fno_search_symbols(
            query=f"{base}USDFUT",
            exchange=venue,
            instrumenttype=INSTRUMENT_PERPFUT,
            limit=1,
        )
        if not perpetuals:
            return None
        perpetual = perpetuals[0]
        return perpetual["symbol"].strip().upper(), (
            perpetual.get("exchange") or venue
        ).strip().upper()
    if venue in NO_SPOT_EXCHANGES:
        return resolve_underlying_quote(base, venue, expiry=expiry)
    return base, get_quote_exchange(base, venue)


def missing_reference_message(base_symbol: str, exchange: str, expiry: str | None) -> str:
    """Why :func:`resolve_strategy_builder_reference` found nothing to quote."""
    venue = (exchange or "").strip().upper()
    return no_underlying_future_message(
        base_symbol, venue, expiry if venue in NO_SPOT_EXCHANGES else None
    )
