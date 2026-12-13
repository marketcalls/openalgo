"""Open interest in the units an option's price is quoted in, however the exchange counts it."""

import functools
from datetime import date, datetime

from utils.logging import get_logger
from utils.mcx_contracts import price_units_per_lot

logger = get_logger(__name__)

# NSE and BSE publish F&O open interest in underlying units and MCX publishes it
# in lots, and brokers pass the figure on as it comes: a Zerodha chain reads
# NIFTY open interest in lakhs of units and GOLDM at 391. An index or stock
# asked for by its cash exchange has its options on NFO or BFO.
_EXCHANGES_COUNTING_UNITS = frozenset({"NFO", "BFO", "NSE", "NSE_INDEX", "BSE", "BSE_INDEX"})


def oi_counts_lots(exchange: str) -> bool:
    """Whether an exchange's open interest figure counts lots rather than units."""
    return exchange.upper() not in _EXCHANGES_COUNTING_UNITS


def units_per_oi(exchange: str, lot_size: float, *, underlying: str, expiry: date | None) -> float:
    """
    What one count of an exchange's open interest is in the units the price is quoted in.

    NFO and BFO open interest is in units already. MCX open interest is in lots,
    and an MCX lot holds the price units of its contract specification: GOLDM is
    100 g quoted per 10 g, so 10, not its lot size of 100. An MCX product
    missing from that specification is counted by the broker's lot size. Every
    other exchange (CRYPTO, CDS, BCD, NCDEX) is read as lots of its lot size:
    what their figure counts has not been checked.
    """
    if not oi_counts_lots(exchange):
        return 1
    if exchange.upper() == "MCX":
        per_lot = price_units_per_lot(underlying, expiry)
        if per_lot is not None:
            return per_lot
        _warn_counted_by_lot_size(underlying)
    return lot_size


def oi_units(
    oi: float, exchange: str, lot_size: float, *, underlying: str, expiry: date | None
) -> float:
    """Open interest in the units the option's price is quoted in."""
    return oi * units_per_oi(exchange, lot_size, underlying=underlying, expiry=expiry)


def contract_expiry(expiry_date: str | None) -> date | None:
    """The day a DDMMMYY expiry names, None when it names none."""
    try:
        return datetime.strptime(expiry_date or "", "%d%b%y").date()
    except ValueError:
        return None


@functools.cache
def _warn_counted_by_lot_size(underlying: str) -> None:
    logger.warning(
        f"{underlying} is not in the MCX contract table (utils/mcx_contracts.py), so its "
        "open interest is counted by the broker's lot size, which is right only when "
        "the contract is quoted in the unit it trades in. Add its contract size."
    )
