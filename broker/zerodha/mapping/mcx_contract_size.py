"""MCX lot sizes, and the unit conversion Kite needs because of them.

Why this table exists
---------------------
Zerodha's instrument dump (``https://api.kite.trade/instruments/MCX``) reports
``lot_size = 1`` for every one of its ~15,000 MCX rows -- futures, options and
indices alike. That is not a data bug. For MCX, Kite denominates order
``quantity`` in *contracts*, so one contract is quantity 1. Zerodha say so
directly:

    "For all MCX instruments we say quantity(trading quantity) is 1 since
    exchange supports like that."
    -- https://kite.trade/forum/discussion/14531/

Every other Indian broker denominates MCX quantity in *units* and ships the
real market lot in its master contract -- Angel One reports CRUDEOIL as 100 and
COPPER as 2500. Left alone, the same one-lot crude order is ``quantity: 100`` on
Angel and ``quantity: 1`` on Zerodha, which breaks the promise of the OpenAlgo
API: one request body, any broker.

How this is resolved
--------------------
The same way symbol, product and price type already are. OpenAlgo has one
convention, and each broker adapter translates to whatever its broker speaks.
Here that convention is units, and Kite's contract count is confined to this
adapter:

    symtoken.lotsize   = the real market lot (CRUDEOIL 100), same as Angel
    outbound to Kite   = to_kite_quantity()   units -> contracts  (// lot)
    inbound from Kite  = from_kite_quantity() contracts -> units  (*  lot)

So ``quantity: 100`` on CRUDEOIL is one lot on every broker, and it reaches
api.kite.trade as 1. Nothing outside ``broker/zerodha/`` learns that MCX is
special, and ``quantity: 1`` is refused with the same "multiples of lot size"
error the other brokers already give.

The conversion belongs at a Kite boundary and nowhere else. Applying it twice
places a 100x order or a zero-quantity one, so every call site is either a
payload being built for api.kite.trade or a response just read back from it.

Lot size is not the price multiplier
------------------------------------
The sizes in ``utils/mcx_contracts.py`` are physical contract sizes, and the
unit they are measured in is not always the unit the contract is *quoted* in
(GOLD is 1 kg quoted per 10 g). Irrelevant to the conversion here, which is a
pure change of quantity units, but it is why these numbers are not also
written to ``contract_value``: the sandbox multiplies P&L by that field, and
doing both would square the factor.

An underlying missing from that table converts by a factor of 1, i.e. it keeps
the pass-through behaviour that predates this module.
"""

from __future__ import annotations

from utils.mcx_contracts import (
    MCX_CONTRACT_SIZES,
    MCX_QUOTATION_MULTIPLIERS,
    MCX_SIZE_REVISIONS,
)

#: Roots longest-first, so prefix matching resolves the specific contract before
#: the general one. "SILVERMIC26SEPFUT" must not match "SILVER", and
#: "CRUDEOILM26SEPFUT" must not match "CRUDEOIL" -- their sizes differ 30x and
#: 10x respectively.
_ROOTS_LONGEST_FIRST: tuple[tuple[str, int], ...] = tuple(
    sorted(MCX_CONTRACT_SIZES.items(), key=lambda kv: -len(kv[0]))
)


def price_multiplier(symbol: str | None, exchange: str | None) -> int:
    """What one contract's price must be multiplied by to value it in rupees.

    Returns 1 off MCX, so a non-MCX quantity times its price is unchanged.

    The underlying is resolved in full before the multiplier is looked up. A
    prefix match against this table alone would read GOLDPETAL as GOLD and
    value a 1 gram contract as though it were a kilo -- the same collision the
    lot-size table is ordered longest-first to avoid, which is why both now go
    through one resolver.
    """
    root = _underlying_root(symbol, exchange)
    if root is None:
        return 1
    multiplier = MCX_QUOTATION_MULTIPLIERS.get(root)
    if multiplier is not None:
        return multiplier
    # Quoted in the unit it trades in: the lot size is the multiplier.
    return units_per_contract(symbol, exchange)


def _underlying_root(symbol: str | None, exchange: str | None) -> str | None:
    """The full MCX underlying a symbol belongs to, or None.

    Resolved against the complete root list longest-first, so GOLDPETAL wins
    over GOLD and SILVERMIC over SILVER.
    """
    if not isinstance(symbol, str) or not symbol:
        return None
    if not isinstance(exchange, str) or exchange.strip().upper() != "MCX":
        return None
    text = symbol.strip().upper()
    for root, _size in _ROOTS_LONGEST_FIRST:
        if text.startswith(root):
            return root
    return None


class McxQuantityError(ValueError):
    """A quantity cannot be expressed as a whole number of MCX contracts."""


def _master_contract_lot_size(symbol: str, exchange: str) -> int | None:
    """The lot size the master contract holds for this exact contract.

    This is the authoritative factor, and not merely a better one. OpenAlgo
    computes an order as ``lots * symtoken.lotsize`` and this module divides
    that back down to contracts, so anything other than the same number turns
    a correct request into a wrong order. Reading the row also makes every
    expiry right for free, since each contract is its own row -- no symbol
    parsing, and no second place to update when MCX revises a size.

    Returns None when the lookup cannot be made (no database, no app context,
    an unseeded table), so the caller falls back to the static table.
    """
    try:
        from database.token_db import get_oa_symbol
        from database.token_db_enhanced import get_symbol_info

        info = get_symbol_info(symbol, exchange)
        if info is None:
            # Inbound call sites hold Kite's tradingsymbol, which is not what
            # symtoken is keyed on. One translation covers both directions.
            oa_symbol = get_oa_symbol(brsymbol=symbol, exchange=exchange)
            if oa_symbol and oa_symbol != symbol:
                info = get_symbol_info(oa_symbol, exchange)
        lot_size = getattr(info, "lotsize", None)
        if lot_size and int(lot_size) > 0:
            return int(lot_size)
    except Exception:
        # Never let a lookup failure break an order path; the table still answers.
        pass
    return None


def units_per_contract(symbol: str | None, exchange: str | None) -> int:
    """Conversion factor between OpenAlgo units and Kite contracts.

    Accepts a full trading symbol in either OpenAlgo or Kite form
    ("CRUDEOIL21SEP26FUT", "CRUDEOIL26SEPFUT", "CRUDEOIL26SEP8650CE") and
    resolves the underlying by longest prefix, since both forms lead with the
    root and neither carries it as a separate field at these call sites.

    Returns 1 -- a no-op conversion -- for every non-MCX exchange and for any
    MCX underlying missing from the table. A factor of 1 is the safe direction
    to fail: quantity reaches Kite unchanged rather than scaled by a number we
    are not sure of.
    """
    if not isinstance(symbol, str) or not symbol:
        return 1
    if not isinstance(exchange, str) or exchange.strip().upper() != "MCX":
        return 1

    # The master contract row wins: it is per contract, so it is already right
    # for a root whose size differs by expiry, and it is the same number the
    # quantity was built from.
    return _resolve_size(symbol, exchange) or 1


def _resolve_size(symbol: str | None, exchange: str | None) -> int | None:
    """The conversion factor, or None when it genuinely cannot be established.

    None is returned only for an underlying whose size MCX has revised, when
    the master contract row is unavailable. The static table is keyed by root
    alone, and a root under revision has two live sizes at once -- MCXBULLDEX
    is 30 into October 2026 and 15 from November -- so the table cannot answer
    without an expiry, and the symbol does not reliably carry one: Kite writes
    MCXBULLDEX26NOV30000CE (year, month, strike) where OpenAlgo writes
    MCXBULLDEX27NOV2630000CE (day, month, year, strike), and the two cannot be
    told apart by pattern.

    Guessing the pre-revision size sends half the order or twice it, so the
    callers decide: an outbound conversion refuses, an inbound one passes the
    quantity through unscaled.
    """
    if not isinstance(symbol, str) or not symbol:
        return 1
    if not isinstance(exchange, str) or exchange.strip().upper() != "MCX":
        return 1

    from_master = _master_contract_lot_size(symbol, exchange)
    if from_master is not None:
        return from_master

    text = symbol.strip().upper()
    for root, size in _ROOTS_LONGEST_FIRST:
        if text.startswith(root):
            return None if root in MCX_SIZE_REVISIONS else size
    return 1


def to_kite_quantity(
    quantity, symbol: str | None, exchange: str | None, field: str = "Quantity"
) -> int:
    """OpenAlgo units -> the contract count Kite expects. Outbound only.

    Args:
        field: what to call the offending value if it will not convert. An
            order carries more than one quantity, and reporting a bad
            ``disclosed_quantity`` as "Quantity" sends the user looking at the
            one field that was fine.

    Raises:
        McxQuantityError: the quantity is not a whole number of contracts.
            Refused rather than rounded -- rounding 150 CRUDEOIL down to 1
            contract silently halves the order, and rounding it up doubles it.
    """
    qty = int(quantity)
    size = _resolve_size(symbol, exchange)
    if size is None:
        raise McxQuantityError(
            f"Cannot size {symbol}: MCX has revised its contract size and the "
            f"master contract has no row for this expiry. Re-download the master "
            f"contract, then retry."
        )
    if size == 1:
        return qty
    contracts, remainder = divmod(abs(qty), size)
    if remainder:
        raise McxQuantityError(
            f"{field} must be in multiples of lot size {size} for {symbol}, got {abs(qty)}"
        )
    return -contracts if qty < 0 else contracts


def from_kite_quantity(quantity, symbol: str | None, exchange: str | None) -> int:
    """Kite contract count -> OpenAlgo units. Inbound only.

    Returns the input unchanged when it cannot be read as a number, so a
    malformed or absent field in a Kite response degrades to pass-through
    rather than breaking the whole orderbook.
    """
    size = units_per_contract(symbol, exchange)
    if size == 1:
        return quantity
    try:
        return int(quantity) * size
    except (TypeError, ValueError):
        return quantity
