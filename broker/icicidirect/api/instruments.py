"""Resolve OpenAlgo symbols to Breeze contracts, and Breeze rows back to OpenAlgo symbols.

The symbol table is the only source: a symbol that is not listed is refused,
never built from its text, because the Breeze code for a contract is not
always its OpenAlgo symbol (``NIFTY BANK`` is ``CNXBAN`` on Breeze).
"""

from broker.icicidirect.api.errors import BreezeError
from broker.icicidirect.database.master_contract_db import find_symbol_for_code, lookup_contract
from broker.icicidirect.mapping import expiry
from broker.icicidirect.mapping.instrument import (
    SUPPORTED_EXCHANGES,
    Instrument,
    build_instrument,
    derivative_symbol,
)


def require_supported_exchange(exchange: str) -> None:
    """Refuse an exchange this plugin does not trade or quote."""
    if exchange not in SUPPORTED_EXCHANGES:
        raise BreezeError(
            "ICICI Direct trades NSE equity and NFO derivatives through this broker. "
            f"{exchange or 'This exchange'} is not available here."
        )


def resolve_instrument(symbol: str, exchange: str) -> Instrument:
    """The Breeze contract for an OpenAlgo symbol, or a refusal that says what to do."""
    require_supported_exchange(exchange)
    contract = lookup_contract(symbol, exchange)
    if contract is None:
        raise BreezeError(
            f"{symbol} was not found on {exchange}. Check the symbol, or refresh the symbol "
            "list from the Broker Configuration page, then try again."
        )
    return build_instrument(
        symbol=symbol,
        exchange=exchange,
        stock_code=contract.brsymbol,
        instrument_type=contract.instrumenttype,
        expiry=contract.expiry,
        strike=contract.strike,
        tick_size=contract.tick_size,
        lotsize=contract.lotsize,
    )


def symbol_for_row(
    stock_code: str,
    exchange: str,
    expiry_master: str,
    strike: float | None,
    instrument_type: str,
) -> str:
    """The OpenAlgo symbol for a Breeze row.

    The stored symbol wins. A contract the table does not hold yet is named
    from its Breeze code, so the row still shows and can still be found.
    """
    if exchange == "NSE":
        return find_symbol_for_code(stock_code, "NSE", "", None, "EQ") or stock_code
    if exchange == "NFO" and expiry_master:
        found = find_symbol_for_code(stock_code, "NFO", expiry_master, strike, instrument_type)
        if found:
            return found
        return derivative_symbol(stock_code, expiry.suffix(expiry_master), strike, instrument_type)
    return stock_code
