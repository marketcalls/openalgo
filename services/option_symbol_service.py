"""
Option Symbol Service

This service helps fetch option symbols based on underlying, expiry, strike offset, and option type.
It calculates ATM based on current LTP and returns the appropriate option symbol.

Two methods are supported:
1. NEW (RECOMMENDED): Uses actual strikes from database - more accurate, handles unequal strike intervals
2. OLD (LEGACY): Uses strike_int parameter - may construct non-existent symbols if strikes are unequal

Example Usage (NEW METHOD - Recommended):
    Input:
        underlying: "NIFTY"
        exchange: "NSE_INDEX"
        expiry_date: "28OCT25"
        strike_int: None  (or omit this parameter)
        offset: "ITM2"
        option_type: "CE"

    Output:
        symbol: "NIFTY28OCT2523500CE"  (based on actual 2nd ITM strike from database)

Example Usage (OLD METHOD - Legacy):
    Input:
        underlying: "NIFTY"
        exchange: "NSE_INDEX"
        expiry_date: "28OCT25"
        strike_int: 50
        offset: "ITM2"
        option_type: "CE"

    Output:
        symbol: "NIFTY28OCT2523500CE"  (if ATM is 23600, ITM2 = 23600 - 2*50 = 23500)
"""

import importlib
import math
import re
from datetime import date, datetime
from typing import Any, Optional
from zoneinfo import ZoneInfo

from database.auth_db import get_auth_token_broker
from database.symbol import SymToken, db_session
from services.flow_node_contracts import parse_underlying_symbol
from services.quotes_service import (
    get_multiquotes,
    get_quotes,
    get_single_request_multiquote_limit,
)
from utils import real_threading
from utils.constants import CRYPTO_EXCHANGES
from utils.logging import get_logger
from utils.thread_safe_cache import LockedTTLCache

logger = get_logger(__name__)

# ============================================================================
# STRIKES CACHE - In-Memory Cache for Ultra-Fast Lookups
# ============================================================================
# Key: (base_symbol, expiry, option_type, exchange). Value: the sorted strikes
# as a tuple, so no caller can change the copy every other caller reads.
#
# Three rules keep a lookup from being refused for the rest of the day:
#
# * An empty result is never stored. A lookup that runs while a master
#   contract download has deleted the old rows and not yet inserted the new
#   ones finds nothing, and storing that would answer "No strikes found ...
#   update master contract" for every later order on that underlying, even
#   after the download finished.
# * Entries expire, so strikes the exchange lists during the day are picked up
#   without a restart. A master contract load can drop everything at once with
#   clear_strikes_cache().
# * Every read and write is one atomic operation on a locked cache. A plain
#   dict tested with ``in`` and then indexed raised KeyError when a clear ran
#   in between, and that KeyError also came back as "no strikes".
#
# The lock is a real one because the agent's tools call this from a real OS
# thread; it guards dictionary work only, and the database query runs outside it.

#: Most (underlying, expiry, type, exchange) combinations held at once.
STRIKES_CACHE_MAXSIZE = 4096

#: How long a strike list is reused before it is read again, in seconds.
STRIKES_CACHE_TTL_SECONDS = 3600

_STRIKES_CACHE = LockedTTLCache(maxsize=STRIKES_CACHE_MAXSIZE, ttl=STRIKES_CACHE_TTL_SECONDS)
_CACHE_STATS = {"hits": 0, "misses": 0, "total_queries": 0}
_CACHE_STATS_LOCK = real_threading.Lock()


def _count_strikes_lookup(hit: bool) -> None:
    """Record one lookup in the cache statistics."""
    with _CACHE_STATS_LOCK:
        _CACHE_STATS["total_queries"] += 1
        _CACHE_STATS["hits" if hit else "misses"] += 1


def get_strikes_cache_stats() -> dict:
    """Get cache statistics for monitoring"""
    with _CACHE_STATS_LOCK:
        stats = dict(_CACHE_STATS)
    total = stats["total_queries"]
    hit_rate = (stats["hits"] / total * 100) if total > 0 else 0.0
    return {
        "hits": stats["hits"],
        "misses": stats["misses"],
        "total_queries": total,
        "hit_rate": f"{hit_rate:.2f}%",
        "cached_entries": len(_STRIKES_CACHE),
    }


def clear_strikes_cache():
    """Clear the strikes cache (call when master contracts are updated).

    A lookup already reading the database when this runs still gets its own
    result, but that result is not stored, so nothing read before the clear
    can come back after it.
    """
    _STRIKES_CACHE.clear()
    with _CACHE_STATS_LOCK:
        for key in _CACHE_STATS:
            _CACHE_STATS[key] = 0
    logger.info("Strikes cache cleared")


#: Exchanges whose options have no tradable spot instrument. The underlying
#: reference for pricing is the near-month future instead: MCX lists
#: CRUDEOIL19AUG26FUT but no plain CRUDEOIL, so asking for a spot quote there
#: returns nothing and the whole chain comes back empty.
NO_SPOT_EXCHANGES = frozenset({"MCX", "CDS", "BCD", "NCDEX", "NCO"})

#: The Indian exchanges' clock. An expiry is a trading date in India, so a
#: machine set to another zone must not decide which day it is.
IST = ZoneInfo("Asia/Kolkata")


def ist_now() -> datetime:
    """The time now on the Indian exchanges' clock, whatever the machine's zone."""
    return datetime.now(IST)


def _extract_multiquote_data(
    response: dict[str, Any], symbol: str, exchange: str
) -> dict[str, Any] | None:
    """Return one symbol's normalized quote from a multiquote response."""
    results = response.get("results", [])
    if not isinstance(results, list):
        return None

    for result in results:
        if not isinstance(result, dict):
            continue
        if result.get("symbol") != symbol:
            continue
        if result.get("exchange") and result["exchange"] != exchange:
            continue
        data = result.get("data")
        if isinstance(data, dict):
            return data
    return None


def find_near_month_futures(base_symbol: str, exchange: str) -> dict[str, Any] | None:
    """Nearest non-expired FUT contract for a base symbol on an exchange.

    The ATM-pricing source for option chains on exchanges with no spot: the
    caller asks for ``CRUDEOIL`` and gets ``CRUDEOIL19AUG26FUT``, whichever
    expiry is soonest and has not rolled off. A contract expiring today, by
    the date in India, is still the nearest.

    Args:
        base_symbol: Product base, e.g. "CRUDEOIL", "GOLD".
        exchange: Exchange to search, e.g. "MCX".

    Returns:
        ``{"symbol", "exchange", "expiry"}`` for the nearest contract, or None
        when the product has no unexpired future or the lookup failed.
    """
    upcoming = _unexpired_futures(base_symbol, exchange)
    return _contract(upcoming[0]) if upcoming else None


def find_option_contract_futures(
    base_symbol: str, exchange: str, expiry: str
) -> dict[str, Any] | None:
    """The FUT contract an option expiring on ``expiry`` is written on.

    An MCX option is an option on a future, and its future is rarely the
    soonest one. A CRUDEOIL option expires two business days before the
    contract it devolves into, so 17NOV26 options belong to CRUDEOIL19NOV26FUT
    while CRUDEOIL19OCT26FUT is still trading. A GOLD option is listed every
    month on a future listed every other month, so 30JUN26 and 29JUL26 options
    both belong to GOLD05AUG26FUT. In each case it is the first future that
    expires on or after the option. On the currency segments, where futures
    and monthly options expire together, that same contract is the forward
    for the option's expiry.

    Args:
        base_symbol: Product base, e.g. "CRUDEOIL", "GOLD".
        exchange: Exchange to search, e.g. "MCX".
        expiry: The option's expiry as DDMMMYY, e.g. "17NOV26".

    Returns:
        ``{"symbol", "exchange", "expiry"}`` for that contract. None when
        ``expiry`` is not a DDMMMYY date, when no listed future expires on or
        after it, or when the lookup failed: a future that expires before the
        option is another month's price and is never offered in its place.
    """
    try:
        option_expiry = datetime.strptime((expiry or "").strip(), "%d%b%y").date()
    except ValueError:
        return None
    for contract in _unexpired_futures(base_symbol, exchange):
        if contract["expiry_date"] >= option_expiry:
            return _contract(contract)
    return None


def _unexpired_futures(base_symbol: str, exchange: str) -> list[dict[str, Any]]:
    try:
        return upcoming_futures(base_symbol, exchange, ist_now().date())
    except Exception:
        logger.exception(f"Error looking up futures for {base_symbol} on {exchange}")
        return []


def _contract(listed: dict[str, Any]) -> dict[str, Any]:
    return {key: listed[key] for key in ("symbol", "exchange", "expiry")}


def upcoming_futures(base_symbol: str, exchange: str, today: date) -> list[dict[str, Any]]:
    """Every FUT contract of a base symbol on an exchange expiring on or after ``today``.

    The base must match exactly. MCX lists several products that share a
    prefix but are entirely different contracts - GOLD, GOLDM, GOLDGUINEA,
    GOLDPETAL and GOLDTEN all exist, in 10g, 100g, 8g, 1g and 10g sizes, so
    their prices differ by orders of magnitude. A plain ``LIKE 'GOLD%FUT'``
    would happily return GOLDPETAL and price the entire chain against a number
    roughly a tenth of the right one. The regex below anchors on the base
    followed immediately by the DDMMMYY expiry block, so GOLD matches only
    GOLD{DDMMMYY}FUT.

    Args:
        base_symbol: Product base, e.g. "CRUDEOIL", "GOLD".
        exchange: Exchange to search, e.g. "MCX".
        today: The trading date in India.

    Returns:
        ``{"symbol", "exchange", "expiry", "expiry_date"}`` per contract,
        nearest first: ``expiry`` as the master spells it, ``expiry_date`` read.

    Raises:
        Exception: Whatever the symbol table raises when it cannot be read.
    """
    base = (base_symbol or "").upper()
    exch = (exchange or "").upper()
    if not base or not exch:
        return []

    rows = SymToken.query.filter(
        SymToken.symbol.like(f"{base}%FUT"),
        SymToken.exchange == exch,
        SymToken.instrumenttype == "FUT",
        SymToken.expiry.isnot(None),
        SymToken.expiry != "",
    ).all()

    exact = re.compile(rf"^{re.escape(base)}\d{{2}}[A-Z]{{3}}\d{{2}}FUT$")
    candidates = []
    for row in rows:
        if not exact.match(row.symbol or ""):
            continue  # GOLDM / GOLDPETAL / CRUDEOILM etc
        try:
            expiry = datetime.strptime(row.expiry, "%d-%b-%y").date()
        except (ValueError, TypeError):
            continue
        if expiry >= today:
            candidates.append((expiry, row))

    candidates.sort(key=lambda pair: pair[0])
    return [
        {
            "symbol": row.symbol,
            "exchange": row.exchange,
            "expiry": row.expiry,
            "expiry_date": expiry,
        }
        for expiry, row in candidates
    ]


def resolve_underlying_quote(
    base_symbol: str, exchange: str, expiry: str | None = None
) -> tuple[str, str] | None:
    """The (symbol, exchange) to quote for a chain's underlying reference.

    On an exchange with no spot instrument that is a future: the contract an
    option expiring on ``expiry`` (DDMMMYY) is written on, or the near-month
    contract when no option expiry is given.

    Returns None when an exchange that needs a future has none available, so
    the caller can say why rather than fetching a quote for a symbol that does
    not exist.
    """
    exch = (exchange or "").upper()
    if exch not in NO_SPOT_EXCHANGES:
        return (base_symbol, exch)

    if expiry:
        fut = find_option_contract_futures(base_symbol, exch, expiry)
    else:
        fut = find_near_month_futures(base_symbol, exch)
    if fut is None:
        return None
    return (fut["symbol"], fut["exchange"])


def no_underlying_future_message(base_symbol: str, exchange: str, expiry: str | None = None) -> str:
    """Why :func:`resolve_underlying_quote` had no contract to offer, for the trader."""
    venue = (exchange or "").upper()
    if expiry:
        return (
            f"No {base_symbol} futures contract on {venue} expires on or after "
            f"{expiry.upper()}, so there is no contract to price a {expiry.upper()} option "
            "against. Check the expiry, or re-download the master contract."
        )
    return (
        f"No unexpired {base_symbol} futures contract on {venue}, so there is no reference "
        "price. Check the symbol, or re-download the master contract."
    )


# ============================================================================
# INPUT VALIDATION - Guards for the resolver boundary
# ============================================================================
#: Option types this resolver understands. Every strike calculation below
#: branches on CE and treats anything else as a put, so an unrecognised type
#: such as "CALL", "C" or None used to resolve to the put strike instead of
#: being refused. The symbol built around it then failed the master-contract
#: lookup, so the caller saw a confusing "not found" where the real fault was
#: the option type.
VALID_OPTION_TYPES = ("CE", "PE")


def _is_finite_number(value: Any) -> bool:
    """Whether a value is a real number that is neither NaN nor infinite.

    math.isfinite() is used rather than an isinstance() check so that a numpy
    scalar off a pandas or DuckDB path is still accepted - np.int64 is not an
    int - while strings, None and sequences raise TypeError and are refused.
    bool is excluded explicitly because it is an int subclass, so True would
    otherwise pass as a strike interval of 1.

    OverflowError and ValueError are refused alongside TypeError: an int too
    large to convert to a float raises OverflowError, and Decimal("sNaN")
    raises ValueError. Both are reachable from the public endpoint, because
    OptionSymbolSchema validates a range, not a magnitude or a numeric type.
    """
    if isinstance(value, bool):
        return False
    try:
        return math.isfinite(value)
    except (TypeError, OverflowError, ValueError):
        return False


def _has_usable_ltp(quote: Any) -> bool:
    """Return whether a quote payload contains a finite numeric LTP."""
    return isinstance(quote, dict) and _is_finite_number(quote.get("ltp"))


def _get_option_symbol_quote_batch_limit(credential: str | None) -> int:
    """Return how many quotes the authenticated broker serves in one request.

    The broker adapter owns the limit (see get_single_request_multiquote_limit);
    a broker that declares none returns 1, which disables the combined request.
    """
    if not isinstance(credential, str) or not credential:
        return 1

    try:
        _, broker_name = get_auth_token_broker(credential)
    except Exception:
        logger.exception("Unable to determine broker for option-symbol quote batching")
        return 1

    return get_single_request_multiquote_limit(broker_name)


def validate_option_type(option_type: Any) -> str:
    """Normalize an option type to CE or PE.

    Args:
        option_type: Option type supplied by the caller, in any case.

    Returns:
        "CE" or "PE".

    Raises:
        ValueError: If the option type is missing or unsupported.
    """
    if isinstance(option_type, str):
        normalized = option_type.strip().upper()
        if normalized in VALID_OPTION_TYPES:
            return normalized

    raise ValueError(f"Invalid option_type: {option_type!r}. Supported option types are CE and PE.")


def validate_strike_interval(strike_int: Any) -> float:
    """Validate a strike interval before it is used as a divisor.

    Args:
        strike_int: Strike interval supplied by the caller.

    Returns:
        The strike interval as a float, so every caller is guaranteed a value
        it can divide by. Returning it unchanged would not be: Decimal("50")
        is finite and positive, but float / Decimal raises TypeError. The
        conversion also covers Fraction and numpy scalars uniformly.

    Raises:
        ValueError: If the interval is not a positive finite number. Zero
            raises ZeroDivisionError inside the ATM calculation, and a
            negative, NaN or infinite interval produces a strike that no
            exchange lists.
    """
    if not _is_finite_number(strike_int) or strike_int <= 0:
        raise ValueError(
            f"Invalid strike_int: {strike_int!r}. Strike interval must be a positive number."
        )
    return float(strike_int)


def get_atm_strike(ltp: float, strike_int: int) -> float:
    """
    Calculate ATM strike price based on LTP and strike interval.

    Args:
        ltp: Last Traded Price of the underlying
        strike_int: Strike interval/difference

    Returns:
        ATM strike price rounded to nearest strike interval

    Raises:
        ValueError: If strike_int is not a positive finite number.

    Example:
        LTP = 23587.50, strike_int = 50
        ATM = round(23587.50 / 50) * 50 = 23600
    """
    strike_int = validate_strike_interval(strike_int)
    atm_strike = round(ltp / strike_int) * strike_int
    logger.info(f"Calculated ATM: LTP={ltp}, strike_int={strike_int}, ATM={atm_strike}")
    return atm_strike


def calculate_offset_strike(
    atm_strike: float, offset: str, strike_int: int, option_type: str
) -> float:
    """
    Calculate the target strike based on ATM and offset.

    Args:
        atm_strike: ATM strike price
        offset: Offset like "ATM", "ITM1", "ITM2", "OTM1", "OTM2"
        strike_int: Strike interval
        option_type: "CE" or "PE"

    Returns:
        Target strike price

    Logic:
        For CE (Call):
            - ITM: ATM - (N * strike_int)  [Lower strike]
            - OTM: ATM + (N * strike_int)  [Higher strike]

        For PE (Put):
            - ITM: ATM + (N * strike_int)  [Higher strike]
            - OTM: ATM - (N * strike_int)  [Lower strike]

    Raises:
        ValueError: If option_type is not CE or PE, if strike_int is not a
            positive finite number, or if the offset is unrecognised.

    Example:
        ATM = 23600, strike_int = 50, option_type = "CE", offset = "ITM2"
        Target = 23600 - (2 * 50) = 23500
    """
    option_type = validate_option_type(option_type)
    strike_int = validate_strike_interval(strike_int)
    offset = offset.upper()

    if offset == "ATM":
        target_strike = atm_strike
    elif offset.startswith("ITM"):
        # Extract the number (ITM1 -> 1, ITM2 -> 2)
        num = int(offset[3:])
        if option_type == "CE":
            # For Call, ITM means lower strike
            target_strike = atm_strike - (num * strike_int)
        else:  # PE
            # For Put, ITM means higher strike
            target_strike = atm_strike + (num * strike_int)
    elif offset.startswith("OTM"):
        # Extract the number (OTM1 -> 1, OTM2 -> 2)
        num = int(offset[3:])
        if option_type == "CE":
            # For Call, OTM means higher strike
            target_strike = atm_strike + (num * strike_int)
        else:  # PE
            # For Put, OTM means lower strike
            target_strike = atm_strike - (num * strike_int)
    else:
        logger.error(f"Invalid offset: {offset}")
        raise ValueError(f"Invalid offset: {offset}")

    logger.info(
        f"Calculated target strike: ATM={atm_strike}, offset={offset}, type={option_type}, target={target_strike}"
    )
    return target_strike


def construct_option_symbol(
    base_symbol: str, expiry_date: str, strike: float, option_type: str
) -> str:
    """
    Construct option symbol in OpenAlgo format.

    Format: [Base Symbol][Expiry Date][Strike Price][Option Type]

    Args:
        base_symbol: Base symbol like "NIFTY", "BANKNIFTY", "RELIANCE"
        expiry_date: Expiry in DDMMMYY format like "28OCT25"
        strike: Strike price like 23500 or 292.5
        option_type: "CE" or "PE"

    Returns:
        Option symbol like "NIFTY28OCT2523500CE" or "VEDL25APR24292.5CE"

    Examples:
        construct_option_symbol("NIFTY", "28MAR24", 20800, "CE") -> "NIFTY28MAR2420800CE"
        construct_option_symbol("VEDL", "25APR24", 292.5, "CE") -> "VEDL25APR24292.5CE"
    """
    # Format strike: Remove .0 if it's a whole number, otherwise keep decimal
    if strike == int(strike):
        strike_str = str(int(strike))
    else:
        strike_str = str(strike)

    option_symbol = f"{base_symbol}{expiry_date}{strike_str}{option_type.upper()}"
    logger.debug(f"Constructed option symbol: {option_symbol}")
    return option_symbol


def construct_crypto_option_symbol(
    base_symbol: str, expiry_date: str, strike: float, option_type: str
) -> str:
    """
    Construct crypto option symbol in OpenAlgo canonical format.

    Format is aligned with standard option symbols:
    [Base Symbol][Expiry Date][Strike Price][Option Type]

    Examples:
        BTC28FEB2580000CE
        ETH28FEB252500PE
    """
    return construct_option_symbol(base_symbol, expiry_date, strike, option_type)


def find_option_in_database(option_symbol: str, exchange: str) -> dict[str, Any] | None:
    """
    Find the option symbol in the database and return its details.

    Args:
        option_symbol: Constructed option symbol like "NIFTY28OCT2523500CE"
        exchange: Exchange like "NFO", "BFO", "MCX", "CDS"

    Returns:
        Dictionary with symbol details or None if not found
    """
    try:
        # Query the database
        result = (
            db_session.query(SymToken)
            .filter(SymToken.symbol == option_symbol, SymToken.exchange == exchange)
            .first()
        )

        if result:
            logger.info(f"Found option in database: {option_symbol} on {exchange}")
            return {
                "symbol": result.symbol,
                "brsymbol": result.brsymbol,
                "name": result.name,
                "exchange": result.exchange,
                "brexchange": result.brexchange,
                "token": result.token,
                "expiry": result.expiry,
                "strike": result.strike,
                "lotsize": result.lotsize,
                "instrumenttype": result.instrumenttype,
                "tick_size": result.tick_size,
            }
        else:
            logger.warning(f"Option symbol not found in database: {option_symbol} on {exchange}")
            return None

    except Exception as e:
        logger.exception(f"Error querying database for option symbol: {e}")
        return None


def _query_available_strikes(
    base_symbol: str, expiry_date: str, option_type: str, exchange: str
) -> list:
    """Read the sorted strikes for one underlying, expiry and type from SymToken."""
    # Convert expiry from DDMMMYY to DD-MMM-YY format used in database
    # e.g., "28OCT25" -> "28-OCT-25"
    expiry_formatted = f"{expiry_date[:2]}-{expiry_date[2:5]}-{expiry_date[5:]}"

    if exchange.upper() in CRYPTO_EXCHANGES:
        # CRYPTO canonical format: BTC28FEB2580000CE (Indian F&O-style, no dashes)
        # Prefix-match on base symbol; let expiry + instrumenttype + exchange narrow it.
        underlying_pattern = f"{base_symbol.upper()}%"
        results = (
            db_session.query(SymToken.strike)
            .filter(
                SymToken.symbol.like(underlying_pattern),
                SymToken.expiry == expiry_formatted.upper(),
                SymToken.instrumenttype == option_type.upper(),
                SymToken.exchange.in_(CRYPTO_EXCHANGES),
            )
            .distinct()
            .order_by(SymToken.strike)
            .all()
        )
        return [r.strike for r in results if r.strike is not None and r.strike > 0]

    # Construct symbol pattern: BASE + EXPIRY (without hyphens) + % wildcard
    # e.g., "NIFTY" + "18NOV25" + "%" = "NIFTY18NOV25%"
    expiry_no_hyphen = expiry_date.upper()  # Already in DDMMMYY format
    symbol_pattern = f"{base_symbol}{expiry_no_hyphen}%{option_type.upper()}"

    # Query database for all strikes matching the criteria
    # Using LIKE to match symbol pattern and filter by exchange and instrumenttype
    results = (
        db_session.query(SymToken.strike)
        .filter(
            SymToken.symbol.like(symbol_pattern),
            SymToken.expiry == expiry_formatted.upper(),
            SymToken.instrumenttype == option_type.upper(),
            SymToken.exchange == exchange.upper(),
        )
        .distinct()
        .order_by(SymToken.strike)
        .all()
    )
    return [result.strike for result in results if result.strike is not None]


def get_available_strikes(
    base_symbol: str, expiry_date: str, option_type: str, exchange: str
) -> list:
    """
    Fetch all available strikes from cache or database for a given underlying, expiry, and option type.
    Uses in-memory cache for ultra-fast lookups (O(1) instead of database query).

    Only a non-empty result is cached (see the note on _STRIKES_CACHE), and
    every caller gets its own list.

    Args:
        base_symbol: Base symbol like "NIFTY", "BANKNIFTY", "RELIANCE"
        expiry_date: Expiry in DDMMMYY format like "28OCT25"
        option_type: "CE" or "PE"
        exchange: Options exchange like "NFO", "BFO", "MCX", "CDS"

    Returns:
        Sorted list of available strike prices (ascending order)

    Example:
        get_available_strikes("NIFTY", "28OCT25", "CE", "NFO")
        -> [23000, 23050, 23100, 23150, 23200, ...]
    """
    try:
        # Normalize inputs for cache key
        cache_key = (
            base_symbol.upper(),
            expiry_date.upper(),
            option_type.upper(),
            exchange.upper(),
        )

        loaded = False

        def _load() -> tuple:
            nonlocal loaded
            loaded = True
            logger.debug(
                f"Cache MISS: Querying database for {base_symbol} {expiry_date} {option_type}"
            )
            return tuple(_query_available_strikes(base_symbol, expiry_date, option_type, exchange))

        # One atomic read; the query runs outside the lock, and an empty
        # result is handed back without being stored.
        strikes = _STRIKES_CACHE.get_or_load(cache_key, _load, should_cache=bool)
        _count_strikes_lookup(hit=not loaded)

        if not loaded:
            logger.debug(
                f"Cache HIT: {len(strikes)} strikes for {base_symbol} {expiry_date} {option_type}"
            )
        elif strikes:
            logger.info(
                f"Cached {len(strikes)} strikes for {base_symbol} {expiry_date} {option_type} on {exchange}"
            )
            logger.info(f"Strike range: {strikes[0]} to {strikes[-1]}")
        else:
            logger.debug(
                f"No strikes in the master contract for {base_symbol} {expiry_date} "
                f"{option_type} on {exchange}; not cached, so the next lookup reads it again"
            )

        return list(strikes)

    except Exception as e:
        logger.exception(f"Error fetching available strikes: {e}")
        return []


def find_atm_strike_from_actual(ltp: float, available_strikes: list) -> float | None:
    """
    Find the ATM strike from actual available strikes based on LTP.
    ATM is the strike closest to the current LTP.

    Args:
        ltp: Last Traded Price of the underlying
        available_strikes: List of available strike prices (sorted)

    Returns:
        ATM strike price (closest to LTP) or None if no strikes available

    Example:
        LTP = 23587.50
        Available strikes = [23000, 23100, 23200, ..., 23500, 23600, 23700, ...]
        ATM = 23600 (closest to 23587.50)
    """
    if not available_strikes:
        logger.warning("No available strikes to find ATM")
        return None

    if not _is_finite_number(ltp):
        # min() with a NaN key compares false against every strike and returns
        # the first one, which would then be reported as the ATM strike.
        logger.error(f"Cannot find ATM strike from a non-numeric LTP: {ltp!r}")
        return None

    # Find the strike closest to LTP
    atm_strike = min(available_strikes, key=lambda x: abs(x - ltp))

    logger.debug(f"Found ATM strike: {atm_strike} (LTP: {ltp})")
    return atm_strike


def calculate_offset_strike_from_actual(
    atm_strike: float, offset: str, option_type: str, available_strikes: list
) -> float | None:
    """
    Calculate the target strike based on ATM and offset using actual available strikes.

    Args:
        atm_strike: ATM strike price
        offset: Offset like "ATM", "ITM1", "ITM2", "OTM1", "OTM2"
        option_type: "CE" or "PE"
        available_strikes: List of available strike prices (sorted ascending)

    Returns:
        Target strike price or None if offset is out of range

    Raises:
        ValueError: If option_type is not CE or PE.

    Logic:
        For CE (Call):
            - ITM: Lower strikes (traverse down the list from ATM)
            - OTM: Higher strikes (traverse up the list from ATM)

        For PE (Put):
            - ITM: Higher strikes (traverse up the list from ATM)
            - OTM: Lower strikes (traverse down the list from ATM)

    Example:
        ATM = 23600, available_strikes = [23000, 23100, ..., 23500, 23600, 23700, ...],
        option_type = "CE", offset = "ITM2"

        ATM index = position of 23600 in list
        For CE ITM2: Move 2 positions DOWN from ATM
        Result: 23400 (actual strike from database)
    """
    option_type = validate_option_type(option_type)

    if not available_strikes or atm_strike not in available_strikes:
        logger.error(f"ATM strike {atm_strike} not found in available strikes")
        return None

    offset = offset.upper()

    # Find the index of ATM in the sorted strikes list
    atm_index = available_strikes.index(atm_strike)

    if offset == "ATM":
        target_strike = atm_strike
        logger.info(f"Target strike (ATM): {target_strike}")
        return target_strike

    # Extract the offset number (ITM1 -> 1, OTM2 -> 2)
    if offset.startswith("ITM"):
        num = int(offset[3:])
        if option_type == "CE":
            # For Call, ITM means lower strikes (move backwards in list)
            target_index = atm_index - num
        else:  # PE
            # For Put, ITM means higher strikes (move forward in list)
            target_index = atm_index + num

    elif offset.startswith("OTM"):
        num = int(offset[3:])
        if option_type == "CE":
            # For Call, OTM means higher strikes (move forward in list)
            target_index = atm_index + num
        else:  # PE
            # For Put, OTM means lower strikes (move backwards in list)
            target_index = atm_index - num
    else:
        logger.error(f"Invalid offset: {offset}")
        return None

    # Check if target index is within bounds
    if target_index < 0 or target_index >= len(available_strikes):
        logger.error(
            f"Offset {offset} out of range. ATM index: {atm_index}, Target index: {target_index}, Available strikes: {len(available_strikes)}"
        )
        return None

    target_strike = available_strikes[target_index]
    logger.info(
        f"Target strike: {target_strike} (ATM: {atm_strike}, offset: {offset}, type: {option_type})"
    )
    return target_strike


def get_option_exchange(underlying_exchange: str) -> str:
    """
    Map underlying exchange to options exchange.

    Args:
        underlying_exchange: Exchange like "NSE_INDEX", "NSE", "BSE_INDEX", "BSE"

    Returns:
        Options exchange like "NFO", "BFO", "MCX", "CDS"

    Logic:
        NSE / NSE_INDEX -> NFO
        BSE / BSE_INDEX -> BFO
        MCX / NCO / NCDEX -> same exchange (commodities)
        CDS / BCD -> same exchange (currency options)
    """
    underlying_exchange = underlying_exchange.upper()

    if underlying_exchange in ["NSE", "NSE_INDEX"]:
        return "NFO"
    elif underlying_exchange in ["BSE", "BSE_INDEX"]:
        return "BFO"
    elif underlying_exchange == "MCX":
        return "MCX"
    elif underlying_exchange == "CDS":
        return "CDS"
    elif underlying_exchange in ("NCO", "BCD", "NCDEX"):
        # NSE commodities, BSE currency and NCDEX also list their options on
        # the same exchange. Falling through to the NFO default sent the strike
        # lookup to the wrong segment, so the chain came back empty. See #1748.
        return underlying_exchange
    elif underlying_exchange in CRYPTO_EXCHANGES:
        return underlying_exchange
    else:
        logger.warning(f"Unknown exchange mapping for: {underlying_exchange}, defaulting to NFO")
        return "NFO"


def get_option_symbol(
    underlying: str,
    exchange: str,
    expiry_date: str | None,
    strike_int: int | None,
    offset: str,
    option_type: str,
    api_key: str,
    underlying_ltp: float | None = None,
    include_quotes: bool = False,
) -> tuple[bool, dict[str, Any], int]:
    """
    Main function to get option symbol based on underlying and parameters.

    Args:
        underlying: Underlying symbol (e.g., "NIFTY", "NIFTY28OCT25FUT", "RELIANCE")
        exchange: Exchange (e.g., "NSE_INDEX", "NSE", "NFO")
        expiry_date: Expiry date in DDMMMYY format (optional if embedded in underlying)
        strike_int: Strike interval (e.g., 50 for NIFTY). Optional - if not provided, will use actual strikes from database
        offset: Offset from ATM (e.g., "ATM", "ITM1", "OTM2")
        option_type: Option type ("CE" or "PE")
        api_key: OpenAlgo API key
        underlying_ltp: Optional pre-fetched LTP to avoid redundant quote requests
        include_quotes: Include the selected option's quote in the response. When no
            LTP is supplied, the underlying and candidate option symbols are fetched
            in one multiquote request when the broker's batch limit allows it.

    Returns:
        Tuple of (success, response_data, status_code)
    """
    try:
        # Step 0: Refuse unusable inputs before spending a quote request or a
        # database lookup on them. Flow, multi-leg orders and MCP call this
        # resolver directly, without the REST schema that checks these two
        # fields, so the resolver validates them for itself. The ValueErrors
        # raised here are answered as HTTP 400 at the bottom of this function.
        option_type = validate_option_type(option_type)
        if strike_int is not None:
            strike_int = validate_strike_interval(strike_int)

        # Step 1: Parse underlying to extract base symbol and expiry
        base_symbol, embedded_expiry = parse_underlying_symbol(underlying)

        # Determine final expiry date
        # Explicit expiry_date takes precedence (e.g., MCX option expiry differs from futures expiry)
        final_expiry = expiry_date or embedded_expiry
        if not final_expiry:
            logger.error("No expiry date provided or found in underlying symbol")
            return (
                False,
                {
                    "status": "error",
                    "message": "Expiry date required. Provide via expiry_date parameter or embed in underlying (e.g., NIFTY28OCT25FUT).",
                },
                400,
            )

        # Step 2: Determine the quote exchange (where to fetch LTP from)
        # If exchange is already NFO/BFO, we need to get LTP from index/equity exchange
        quote_exchange = exchange
        if exchange.upper() in ["NFO", "BFO"]:
            # User passed options exchange, need to map back to index/equity
            if base_symbol in [
                "NIFTY",
                "BANKNIFTY",
                "FINNIFTY",
                "MIDCPNIFTY",
                "NIFTYNXT50",
                "INDIAVIX",
            ]:
                quote_exchange = "NSE_INDEX"
            elif base_symbol in ["SENSEX", "BANKEX", "SENSEX50"]:
                quote_exchange = "BSE_INDEX"
            else:
                # Assume it's an equity symbol
                quote_exchange = "NSE" if exchange.upper() == "NFO" else "BSE"

        # Construct the symbol to fetch quotes for
        # For MCX/CDS: no spot symbol exists, so use the full futures symbol for LTP
        # For NSE/BSE: use base symbol (spot/index symbol exists)
        # For CRYPTO: use perpetual future (e.g. BTC → BTCUSDFUT)
        if exchange.upper() in CRYPTO_EXCHANGES:
            from database.token_db_enhanced import fno_search_symbols
            from utils.constants import INSTRUMENT_PERPFUT

            _perp = fno_search_symbols(
                query=f"{base_symbol}USDFUT",
                exchange=exchange,
                instrumenttype=INSTRUMENT_PERPFUT,
                limit=1,
            )
            if not _perp:
                return (
                    False,
                    {
                        "status": "error",
                        "message": f"No perpetual futures found for {base_symbol} on {exchange}",
                    },
                    404,
                )
            quote_symbol = _perp[0]["symbol"]
            quote_exchange = exchange.upper()
        elif embedded_expiry:
            if exchange.upper() in ["MCX", "CDS"]:
                quote_symbol = underlying.upper()
            else:
                quote_symbol = base_symbol
        elif exchange.upper() in NO_SPOT_EXCHANGES:
            # The caller named a bare product ("CRUDEOIL") on an exchange that
            # lists no spot instrument, so there is nothing to quote for the ATM
            # reference. Price it off the future this expiry's options are
            # written on, which is what the option chain, the IV surface and
            # the straddle charts do. A quote for the bare product asks MCX for
            # a symbol that cannot exist and the order fails with "Could not
            # determine LTP".
            resolved = resolve_underlying_quote(base_symbol, exchange.upper(), expiry=final_expiry)
            if not resolved:
                return (
                    False,
                    {
                        "status": "error",
                        "message": no_underlying_future_message(
                            base_symbol, exchange, final_expiry
                        ),
                    },
                    404,
                )
            quote_symbol, quote_exchange = resolved
        else:
            quote_symbol = underlying

        # Step 3: Get the underlying LTP. An include_quotes request can resolve the
        # target strike from the same snapshot as the option quote by asking for the
        # underlying and every candidate strike together.
        options_exchange = get_option_exchange(quote_exchange)
        quote_batch: dict[tuple[str, str], dict[str, Any]] = {}
        quote_batch_used = False
        batched_underlying_ltp = None
        quote_candidate_strikes = None

        if include_quotes and underlying_ltp is None:
            quote_candidate_strikes = get_available_strikes(
                base_symbol, final_expiry, option_type, options_exchange
            )
            quote_batch_limit = _get_option_symbol_quote_batch_limit(api_key)
            batch_size = len(quote_candidate_strikes) + 1 if quote_candidate_strikes else 0
            if quote_candidate_strikes and batch_size <= quote_batch_limit:
                quote_symbols = [{"symbol": quote_symbol, "exchange": quote_exchange}]
                quote_symbols.extend(
                    {
                        "symbol": construct_option_symbol(
                            base_symbol, final_expiry, strike, option_type
                        ),
                        "exchange": options_exchange,
                    }
                    for strike in quote_candidate_strikes
                )
                batch_success, batch_response, _ = get_multiquotes(quote_symbols, api_key)
                if batch_success and isinstance(batch_response, dict):
                    batch_results = batch_response.get("results", [])
                    if not isinstance(batch_results, list):
                        batch_results = []
                    for result in batch_results:
                        if not isinstance(result, dict):
                            continue
                        result_symbol = result.get("symbol")
                        result_exchange = result.get("exchange") or (
                            quote_exchange if result_symbol == quote_symbol else options_exchange
                        )
                        result_data = result.get("data")
                        if result_symbol and isinstance(result_data, dict):
                            quote_batch[(result_symbol, result_exchange)] = result_data

                    underlying_quote = _extract_multiquote_data(
                        batch_response, quote_symbol, quote_exchange
                    )
                    if underlying_quote is not None:
                        batched_underlying_ltp = underlying_quote.get("ltp")
                        quote_batch_used = _has_usable_ltp(underlying_quote)
                else:
                    batch_message = (
                        batch_response.get("message", "Unknown error")
                        if isinstance(batch_response, dict)
                        else "Invalid multiquote response"
                    )
                    logger.warning(
                        f"Unable to batch quotes for {underlying}; falling back to the standard quote path: "
                        f"{batch_message}"
                    )
            elif quote_candidate_strikes:
                # Expected on every adapter outside the allowlist, so keep it off
                # the warning channel for what is a normal opt-in request.
                logger.debug(
                    f"Skipping batched option-symbol quotes for {underlying}: "
                    f"{batch_size} instruments exceed the broker limit of {quote_batch_limit}"
                )
            else:
                logger.debug(
                    f"Skipping batched option-symbol quotes for {underlying}: no candidate strikes"
                )

        if underlying_ltp is not None:
            ltp = underlying_ltp
            logger.info(f"Using provided LTP: {ltp} for {quote_symbol}")
        elif quote_batch_used:
            ltp = batched_underlying_ltp
            logger.info(f"Using batched LTP: {ltp} for {quote_symbol}")
        else:
            logger.info(f"Fetching LTP for: {quote_symbol} on {quote_exchange}")

            success, quote_response, status_code = get_quotes(
                symbol=quote_symbol, exchange=quote_exchange, api_key=api_key
            )

            if not success:
                logger.error(
                    f"Failed to fetch quotes: {quote_response.get('message', 'Unknown error')}"
                )
                return (
                    False,
                    {
                        "status": "error",
                        "message": f"Failed to fetch LTP for {quote_symbol}. {quote_response.get('message', 'Unknown error')}",
                    },
                    status_code,
                )

            # Extract LTP from quote response
            ltp = quote_response.get("data", {}).get("ltp")
            if ltp is None:
                logger.error(f"LTP not found in quote response for {quote_symbol}")
                return (
                    False,
                    {"status": "error", "message": f"Could not determine LTP for {quote_symbol}."},
                    500,
                )

            logger.info(f"Got LTP: {ltp} for {quote_symbol}")

        # A non-finite LTP resolves to a strike no exchange lists, so stop
        # here rather than constructing a symbol around NaN or infinity.
        if not _is_finite_number(ltp):
            logger.error(f"Unusable LTP {ltp!r} for {quote_symbol}")
            return (
                False,
                {
                    "status": "error",
                    "message": f"Could not determine a usable LTP for {quote_symbol}.",
                },
                500,
            )

        # Step 4: Determine calculation method based on strike_int parameter
        if strike_int is None:
            # NEW METHOD: Use actual strikes from database
            logger.info("Using actual strikes method (strike_int not provided)")

            # Fetch all available strikes for this underlying and expiry
            available_strikes = quote_candidate_strikes
            if available_strikes is None:
                available_strikes = get_available_strikes(
                    base_symbol, final_expiry, option_type, options_exchange
                )

            if not available_strikes:
                logger.error(
                    f"No strikes found in database for {base_symbol} {final_expiry} {option_type} on {options_exchange}"
                )
                return (
                    False,
                    {
                        "status": "error",
                        "message": f"No strikes found for {base_symbol} expiring {final_expiry}. Please check expiry date or update master contract.",
                    },
                    404,
                )

            # Find ATM from actual strikes
            atm_strike = find_atm_strike_from_actual(ltp, available_strikes)
            if atm_strike is None:
                logger.error("Failed to determine ATM strike from available strikes")
                return (
                    False,
                    {
                        "status": "error",
                        "message": "Failed to determine ATM strike from available strikes.",
                    },
                    500,
                )

            # Calculate target strike using actual strikes
            target_strike = calculate_offset_strike_from_actual(
                atm_strike, offset, option_type, available_strikes
            )
            if target_strike is None:
                logger.error(
                    f"Failed to calculate offset strike. Offset {offset} may be out of range."
                )
                return (
                    False,
                    {
                        "status": "error",
                        "message": f"Offset {offset} is out of range for available strikes. Please use a smaller offset.",
                    },
                    400,
                )

        else:
            # OLD METHOD: Use strike_int for backward compatibility
            logger.info(f"Using strike_int method (strike_int={strike_int})")

            # Calculate ATM strike using interval
            atm_strike = get_atm_strike(ltp, strike_int)

            # Calculate target strike based on offset
            target_strike = calculate_offset_strike(atm_strike, offset, strike_int, option_type)

        # Step 5: Construct option symbol
        option_symbol = construct_option_symbol(
            base_symbol, final_expiry, target_strike, option_type
        )

        # Step 6: Find option in database
        option_details = find_option_in_database(option_symbol, options_exchange)

        if not option_details:
            logger.warning(
                f"Option symbol {option_symbol} not found in database for {options_exchange}"
            )
            return (
                False,
                {
                    "status": "error",
                    "message": f"Option symbol {option_symbol} not found in {options_exchange}. Symbol may not exist or master contract needs update.",
                },
                404,
            )

        # Step 7: Get freeze quantity
        from database.qty_freeze_db import get_freeze_qty_for_option

        freeze_qty = get_freeze_qty_for_option(option_details["symbol"], option_details["exchange"])

        # An initial batch already contains the selected leg. If the caller supplied
        # the underlying LTP, fetch only that leg now. The fallback path also fetches
        # only the leg after its normal underlying request.
        option_quote = None
        if include_quotes:
            option_quote = quote_batch.get((option_details["symbol"], option_details["exchange"]))
            if not _has_usable_ltp(option_quote):
                quote_success, quote_response, quote_status = get_multiquotes(
                    [
                        {
                            "symbol": option_details["symbol"],
                            "exchange": option_details["exchange"],
                        }
                    ],
                    api_key,
                )
                if not quote_success:
                    return False, quote_response, quote_status
                option_quote = _extract_multiquote_data(
                    quote_response, option_details["symbol"], option_details["exchange"]
                )

            if not _has_usable_ltp(option_quote):
                return (
                    False,
                    {
                        "status": "error",
                        "message": f"Could not determine a usable LTP for {option_details['symbol']}.",
                    },
                    500,
                )

        # Step 8: Return success response with simplified format
        response_data = {
            "status": "success",
            "symbol": option_details["symbol"],
            "exchange": option_details["exchange"],
            "lotsize": option_details["lotsize"],
            "tick_size": option_details["tick_size"],
            "freeze_qty": freeze_qty,
            "underlying_ltp": ltp,
        }
        if include_quotes:
            response_data["quote"] = option_quote

        return (
            True,
            response_data,
            200,
        )

    except ValueError as e:
        logger.error(f"Validation error in get_option_symbol: {e}")
        return False, {"status": "error", "message": str(e)}, 400
    except Exception as e:
        logger.exception(f"Error in get_option_symbol: {e}")
        return (
            False,
            {
                "status": "error",
                "message": f"An error occurred while processing option symbol request: {str(e)}",
            },
            500,
        )
