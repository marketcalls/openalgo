"""Open interest in the units an option's price is quoted in, however the exchange counts it."""

import functools
from datetime import date, datetime
from typing import Literal

from utils.logging import get_logger
from utils.mcx_contracts import MCX_SIZE_REVISIONS, price_units_per_lot

logger = get_logger(__name__)

OpenInterestUnit = Literal["units", "lots"]

# NSE and BSE publish F&O open interest in underlying units and MCX publishes it
# in lots, and brokers pass the figure on as it comes: a Zerodha chain reads
# NIFTY open interest in lakhs of units and GOLDM at 391. An index or stock
# asked for by its cash exchange has its options on NFO or BFO.
_EXCHANGES_COUNTING_UNITS = frozenset({"NFO", "BFO", "NSE", "NSE_INDEX", "BSE", "BSE_INDEX"})
_EXCHANGES_COUNTING_LOTS = frozenset({"MCX"})


def oi_unit(exchange: str) -> OpenInterestUnit | None:
    """
    What an exchange's open interest figure counts: "units", "lots", or None
    where that has not been established (CDS, BCD, NCDEX, CRYPTO).
    """
    code = exchange.upper()
    if code in _EXCHANGES_COUNTING_UNITS:
        return "units"
    if code in _EXCHANGES_COUNTING_LOTS:
        return "lots"
    return None


def units_per_oi(
    exchange: str,
    lot_size: float,
    *,
    underlying: str,
    expiry: date | None,
    if_unit_unknown: float,
) -> float:
    """
    What one count of an exchange's open interest is in the units the price is quoted in.

    NFO and BFO open interest is in units already. MCX open interest is in lots,
    and an MCX lot holds the price units of its contract specification: GOLDM is
    100 g quoted per 10 g, so 10, not its lot size of 100. An MCX product whose
    size is not known is counted by the broker's lot size. On an exchange whose
    unit oi_unit() does not know, one count is `if_unit_unknown`.
    """
    unit = oi_unit(exchange)
    if unit == "units":
        return 1
    if unit is None:
        return if_unit_unknown
    per_lot = price_units_per_lot(underlying, expiry)
    if per_lot is not None:
        return per_lot
    _warn_counted_by_lot_size(underlying, expiry is not None)
    return lot_size


def oi_units(
    oi: float, exchange: str, lot_size: float, *, underlying: str, expiry: date | None
) -> float:
    """
    Open interest in the units the option's price is quoted in. A count on an
    exchange whose unit is not known is taken as a lot of `lot_size`.
    """
    per_count = units_per_oi(
        exchange, lot_size, underlying=underlying, expiry=expiry, if_unit_unknown=lot_size
    )
    return oi * per_count


def contract_expiry(expiry_date: str | None) -> date | None:
    """The day a DDMMMYY expiry names, None when it names none."""
    try:
        return datetime.strptime(expiry_date or "", "%d%b%y").date()
    except ValueError:
        return None


@functools.cache
def _warn_counted_by_lot_size(underlying: str, expiry_known: bool) -> None:
    revised = isinstance(underlying, str) and underlying.strip().upper() in MCX_SIZE_REVISIONS
    if revised and not expiry_known:
        logger.warning(
            f"{underlying} changed its contract size, and its option chain gives no expiry "
            "that says which size applies, so its open interest is counted by the broker's "
            "lot size."
        )
        return
    logger.warning(
        f"{underlying} is not in the MCX contract table (utils/mcx_contracts.py), so its "
        "open interest is counted by the broker's lot size, which is right only when "
        "the contract is quoted in the unit it trades in. Add its contract size."
    )
