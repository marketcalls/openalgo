"""Open interest as a count of underlying units, however the exchange counts it."""

# NSE and BSE publish F&O open interest in underlying units and MCX publishes it
# in lots, and brokers pass the figure on as it comes: a Zerodha chain reads
# NIFTY open interest in lakhs of units and GOLDM, whose lot is 10, at 391.
_EXCHANGES_COUNTING_UNITS = frozenset({"NFO", "BFO"})


def oi_units(oi: float, exchange: str, lot_size: float) -> float:
    """
    Open interest in underlying units.

    NFO and BFO open interest is in units already. MCX open interest is in lots,
    so it is multiplied by the lot size. Every other exchange (CRYPTO, CDS, BCD,
    NCDEX) is read as MCX is: what their figure counts has not been checked.
    """
    if exchange.upper() in _EXCHANGES_COUNTING_UNITS:
        return oi
    return oi * lot_size
