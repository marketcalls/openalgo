"""MCX contract specifications: facts of the exchange, the same on every broker.

OpenAlgo's MCX lot size is the contract size in the unit the commodity trades
in: CRUDEOIL 100 (barrels), GOLDM 100 (grams), GOLD 1 (kilogram), ZINC 5
(tonnes). Every broker's master contract holds that number. A price is quoted
per a unit that is not always the trading unit:

    GOLD     1 KG     quoted per 10 g   -> price multiplier 100, not 1
    ZINC     5 MT     quoted per kg     -> price multiplier 5000, not 5
    SILVER   30 kg    quoted per kg     -> price multiplier 30 (agrees)

so a rupee figure for one contract is its price times the price units in one
lot, never its price times the lot size.

Source
------
https://zerodha.com/margin-calculator/Commodity/ scraped 2026-09-02, taken
verbatim. Cross-checked against Angel One's scrip master, which agrees on 27 of
the 29 rows; the exceptions are the index derivatives MCXBULLDEX and MCXMETLDEX,
which Angel reports as 1 and the calculator as 30 and 40.

CARDAMOM is absent from that scrape and is sourced from Angel One instead,
which reports 100 on every live expiry. Every other row was verified against
Angel's master as well, and after the MCXBULLDEX revision below the two agree
on all 30.
"""

from __future__ import annotations

from datetime import date

#: Underlying root -> units of the commodity in one contract.
#:
#: Keyed on the bare root ("CRUDEOIL", "GOLDM"), the ``name`` column of a
#: master contract, so a direct lookup resolves futures and options alike.
MCX_CONTRACT_SIZES: dict[str, int] = {
    "ALUMINI": 1,
    "ALUMINIUM": 5,
    # Absent from the Zerodha calculator scrape; taken from Angel One's scrip
    # master, which carries 100 on all five live expiries.
    "CARDAMOM": 100,
    "COPPER": 2500,
    "COTTON": 25,
    "COTTONOIL": 5,
    "CRUDEOIL": 100,
    "CRUDEOILM": 10,
    "ELECDMBL": 50,
    "GOLD": 1,
    "GOLDGUINEA": 8,
    "GOLDM": 100,
    "GOLDPETAL": 1,
    "GOLDTEN": 10,
    "KAPAS": 4,
    "LEAD": 5,
    "LEADMINI": 1,
    "MCXBULLDEX": 30,
    "MCXMETLDEX": 40,
    "MENTHAOIL": 360,
    "NATGASMINI": 250,
    "NATURALGAS": 1250,
    "NICKEL": 250,
    "SILVER": 30,
    "SILVER100": 100,
    "SILVERM": 5,
    "SILVERMIC": 1,
    "STEELREBAR": 5,
    "ZINC": 5,
    "ZINCMINI": 1,
}

#: Roots whose contract size MCX has revised, as (first expiry on the new size,
#: new size), ascending. A single number per root is not enough: MCX halved
#: MCXBULLDEX from the November 2026 contract, so September and October 2026
#: trade at 30 while November and December trade at 15, all live at once.
#: Confirmed against Angel One's scrip master, which carries both.
MCX_SIZE_REVISIONS: dict[str, tuple[tuple[date, int], ...]] = {
    "MCXBULLDEX": ((date(2026, 11, 1), 15),),
}

#: Underlying root -> units of the QUOTATION basis in one contract, where that
#: differs from the trading unit above. This is the number a price is multiplied
#: by to value one contract, and it is NOT the contract size:
#:
#:     GOLD        traded in 1 kg,   quoted per 10 g   -> 100, lot size 1
#:     GOLDM       traded in 100 g,  quoted per 10 g   -> 10,  lot size 100
#:     GOLDGUINEA  traded in 8 g,    quoted per 8 g    -> 1,   lot size 8
#:     ZINC        traded in 5 MT,   quoted per kg     -> 5000, lot size 5
#:
#: A root absent here quotes in the unit it trades in, so its contract size
#: already is the multiplier: CRUDEOIL is 100 barrels quoted per barrel, SILVER
#: is 30 kg quoted per kg. Only the gold family, the base metals and three
#: agricultural contracts diverge, and only those are listed.
#:
#: Every entry is `contract size / quotation unit`, written out so the number
#: can be checked against an MCX contract specification without deriving it
#: again. Both halves are stated because the trap here is a comment that
#: describes a different contract from the one the number came from: a reader
#: who trusts the prose over the value talks themselves out of a correct
#: multiplier.
#:
#: Used for valuation only. It never sizes an order.
MCX_QUOTATION_MULTIPLIERS: dict[str, int] = {
    "GOLD": 100,  # 1 kg / 10 g
    "GOLDM": 10,  # 100 g / 10 g
    "GOLDGUINEA": 1,  # 8 g / 8 g
    "GOLDTEN": 1,  # 10 g / 10 g
    "SILVER100": 10,  # 100 g / 10 g
    "ZINC": 5000,  # 5 MT / kg
    "ZINCMINI": 1000,  # 1 MT / kg
    "LEAD": 5000,  # 5 MT / kg
    "LEADMINI": 1000,  # 1 MT / kg
    "ALUMINIUM": 5000,  # 5 MT / kg
    "ALUMINI": 1000,  # 1 MT / kg
    "KAPAS": 200,  # 4,000 kg / 20 kg
    "COTTONOIL": 500,  # 5,000 kg / 10 kg
}


def get_contract_size(underlying: object, expiry: date | None = None) -> int | None:
    """Units of the commodity in one contract, or None if unknown.

    Takes an exact underlying root, as found in the ``name`` column of a
    master contract. Unknown is returned rather than a default of 1 on purpose:
    1 is a real lot size here (GOLD is 1 KG, SILVERMIC is 1 KG), so a caller
    cannot otherwise tell "one unit per contract" from "we have no idea".

    Args:
        expiry: the contract's expiry. Required to size a root that MCX has
            revised, since its old and new sizes are both live at once. Without
            it the pre-revision size is returned, which is right for the near
            months and wrong for the far ones.

    Anything that is not a string is unknown. The type check is not decoration:
    Kite ships rows with a blank ``name`` (8,000-odd of them on NSE, BSE and
    NCO), pandas reads those as float NaN, and NaN is *truthy*: a falsiness
    check passes it straight through to ``.strip()``.
    """
    if not isinstance(underlying, str):
        return None
    root = underlying.strip().upper()
    size = MCX_CONTRACT_SIZES.get(root)
    if size is None:
        return None
    if expiry is not None:
        for effective_from, revised in MCX_SIZE_REVISIONS.get(root, ()):
            if expiry >= effective_from:
                size = revised
    return size


def price_units_per_lot(underlying: object, expiry: date | None) -> int | None:
    """How many of the units an MCX contract's price is quoted in one lot holds.

    GOLDM is 10 (100 g quoted per 10 g), CRUDEOIL 100 (100 barrels quoted per
    barrel). None for a root in neither table, and for a root whose size MCX
    has revised when no expiry says which size applies.
    """
    if not isinstance(underlying, str):
        return None
    root = underlying.strip().upper()
    multiplier = MCX_QUOTATION_MULTIPLIERS.get(root)
    if multiplier is not None:
        return multiplier
    if expiry is None and root in MCX_SIZE_REVISIONS:
        return None
    return get_contract_size(root, expiry)
