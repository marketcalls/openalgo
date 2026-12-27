"""
Option Greeks Service
Calculates option Greeks (Delta, Gamma, Theta, Vega, Rho) and Implied Volatility
for options across all supported exchanges (NFO, BFO, CDS, MCX)

Uses Black-76 model (opengreeks) - appropriate for options on futures/forwards
which is the correct model for Indian F&O markets (NFO, BFO, MCX, CDS).
opengreeks is a Rust reimplementation with byte-identical signatures to py_vollib.
"""

import math
import re
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from database.market_calendar_db import (
    DEFAULT_MARKET_TIMINGS,
    get_effective_session_window,
    get_market_timing,
)
from services.broker_busy import BROKER_BUSY_MESSAGE, BROKER_BUSY_STATUS, is_broker_busy
from utils.constants import CRYPTO_EXCHANGES, INDEX_DERIVATIVE_UNDERLYINGS
from utils.logging import get_logger

# opengreeks is lazy-loaded inside calculate_greeks() and check_opengreeks_availability().

logger = get_logger(__name__)

INDIA_TZ = ZoneInfo("Asia/Kolkata")

# Exchange-specific symbol mappings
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

CURRENCY_SYMBOLS = {"USDINR", "EURINR", "GBPINR", "JPYINR"}

COMMODITY_SYMBOLS = {
    "GOLD",
    "GOLDM",
    "GOLDPETAL",
    "SILVER",
    "SILVERM",
    "SILVERMIC",
    "CRUDEOIL",
    "CRUDEOILM",
    "NATURALGAS",
    "COPPER",
    "ZINC",
    "LEAD",
    "ALUMINIUM",
    "NICKEL",
    "COTTONCANDY",
    "MENTHAOIL",
}

# Default interest rates by exchange (annualized %)
# Set to 0 - users should explicitly define interest rate if needed
DEFAULT_INTEREST_RATES = {
    "NFO": 0,  # NSE F&O
    "BFO": 0,  # BSE F&O
    "CDS": 0,  # Currency derivatives
    "MCX": 0,  # Commodities
}

MONTH_MAP = {
    "JAN": 1,
    "FEB": 2,
    "MAR": 3,
    "APR": 4,
    "MAY": 5,
    "JUN": 6,
    "JUL": 7,
    "AUG": 8,
    "SEP": 9,
    "OCT": 10,
    "NOV": 11,
    "DEC": 12,
}

# Expiry cut-off time (IST wall clock), for the exchanges where it is a fixed
# clock time.
EXCHANGE_EXPIRY_TIMES = {
    # A currency contract is settled on the RBI reference rate of its expiry
    # date and stops trading at 12:30 that day, on NSE and BSE alike: SEBI
    # Master Circular for Stock Exchanges and Clearing Corporations, chapter 5,
    # clauses 5.1.8 and 7.1.7.
    "CDS": (12, 30),
    "BCD": (12, 30),
    # Delta Exchange India is the one broker on CRYPTO. Its options guide
    # (guides.delta.exchange/delta-exchange-india-user-guide/derivatives-guide/options-guide)
    # says "All options contract settle at 5:30 PM IST".
    "CRYPTO": (17, 30),
}

# Underlyings that settle at another time than the rest of their exchange.
# Delta Exchange India's product list (GET /v2/products, settlement_time) gives
# every XAUT option 16:00 UTC.
UNDERLYING_EXPIRY_TIMES = {
    ("CRYPTO", "XAUT"): (21, 30),
}

# Exchanges whose options are written on a commodity future. Such an option is
# settled on that future's daily settlement price on the option's expiry day
# (MCX contract specifications, "Due Date Rate (Final Settlement Price)"; SEBI
# circular SEBI/HO/CDMRD/DMP/CIR/P/2017/55 of 13 June 2017, annexure A), and it
# trades for the future's hours, which end at 23:30 or 23:55 with US daylight
# saving time. Its cut-off is the close of the expiry day's session, read from
# the market calendar. An option in goods may be settled apart from this,
# which is one reason a caller can pass its own cut-off.
SESSION_CLOSE_EXPIRY_EXCHANGES = frozenset({"MCX", "NCO"})

# NFO and BFO, and anything else that follows the equity-derivatives session.
# This is when an option stops having time value, not when it stops trading.
# SEBI circular HO/47/11/11(3)2025-MRD-POD2/I/23843/2026 of 15 October 2026,
# para 4.9.1, settles expiring index and stock contracts alike on the VWAP of
# the last 30 minutes of continuous cash trading, which ends at 15:30. A stock
# contract trades on to 15:45 on its expiry day (para 4.2.5) with its exercise
# already decided, so 15:45 here would price time value that is not there.
DEFAULT_EXPIRY_TIME = (15, 30)

MCX_INDEX_SYMBOLS = {"MCXBULLDEX", "MCXMETLDEX", "MCXENRGDEX", "MCXCOMPDEX"}

# What an in-the-money option becomes at expiry, by exchange and kind of
# underlying: "delivery" leaves a position in the underlying, "cash" a fixed
# amount of money. A contract that is not listed is treated as cash.
# Stock, index and currency: SEBI Master Circular for Stock Exchanges and
# Clearing Corporations, chapter 5, clause 3.1.10 ("Physical settlement is
# mandatory for all stock derivatives"), clauses 1.1.8 and 2.1.8 (index), and
# clauses 5.1.7 and 6.1.7 (currency). Commodity: SEBI FAQs on commodity
# derivatives, para 26.3 (an option on a commodity future devolves into that
# future) and para 26.5 (an option on a commodity index is settled in cash).
# Crypto: Delta Exchange India options guide (open positions are closed at the
# settlement price).
OPTION_SETTLEMENT: dict[tuple[str, str], str] = {
    ("NFO", "stock"): "delivery",
    ("NFO", "index"): "cash",
    ("BFO", "stock"): "delivery",
    ("BFO", "index"): "cash",
    ("MCX", "commodity"): "delivery",
    ("MCX", "index"): "cash",
    ("CDS", "currency"): "cash",
    ("BCD", "currency"): "cash",
    ("CRYPTO", "crypto"): "cash",
}


def session_close(exchange: str, on_date: date) -> datetime | None:
    """When an exchange's session ends on a date, from the market calendar.

    The calendar's window for the date carries the exchange's timings, its
    holidays and its special sessions. On a date the calendar holds no session
    for, the answer is the exchange's regular close.

    Args:
        exchange: Exchange code
        on_date: The trading date

    Returns:
        The close in IST, or None for an exchange the calendar does not know
    """
    window = get_effective_session_window(on_date, exchange)
    if window is not None:
        return datetime.fromtimestamp(window["end_ms"] / 1000, tz=INDIA_TZ)
    regular = get_market_timing(exchange) or DEFAULT_MARKET_TIMINGS.get(exchange.upper())
    if regular is None:
        return None
    midnight = datetime(on_date.year, on_date.month, on_date.day, tzinfo=INDIA_TZ)
    return midnight + timedelta(milliseconds=regular["end_offset"])


def get_exchange_expiry_time(
    exchange: str,
    custom_expiry_time: str | None = None,
    base_symbol: str | None = None,
    *,
    expiry_date: date,
) -> tuple[int, int]:
    """
    Resolve the expiry cut-off time for an exchange.

    This is the single source of truth for how far into the expiry day an option
    still has time value. Both the greeks path and the option chain read it, so
    the two agree on time to expiry.

    Args:
        exchange: Exchange code (NFO, BFO, CDS, MCX, ...)
        custom_expiry_time: Optional override in "HH:MM" format
        base_symbol: Underlying, for one that settles apart from its exchange
        expiry_date: The expiry day, for an exchange whose cut-off is the close
            of that day's session

    Returns:
        Tuple of (hour, minute) in IST

    Raises:
        ValueError: If custom_expiry_time is malformed or out of range
    """
    if not custom_expiry_time:
        by_underlying = UNDERLYING_EXPIRY_TIMES.get((exchange, base_symbol or ""))
        if by_underlying:
            return by_underlying
        if exchange in SESSION_CLOSE_EXPIRY_EXCHANGES:
            close = session_close(exchange, expiry_date)
            if close is not None:
                # The cut-off is a time on the expiry day, so a session that
                # runs past midnight is cut at the day's last minute.
                return (close.hour, close.minute) if close.date() == expiry_date else (23, 59)
        return EXCHANGE_EXPIRY_TIMES.get(exchange, DEFAULT_EXPIRY_TIME)

    time_parts = custom_expiry_time.split(":")
    if len(time_parts) != 2:
        raise ValueError(
            f"Invalid expiry_time format: {custom_expiry_time}. Use HH:MM format (e.g., '15:30', '19:00')"
        )

    try:
        expiry_hour = int(time_parts[0])
        expiry_minute = int(time_parts[1])
    except ValueError as e:
        raise ValueError(f"Failed to parse expiry_time '{custom_expiry_time}': {str(e)}") from e

    if not (0 <= expiry_hour <= 23) or not (0 <= expiry_minute <= 59):
        raise ValueError(
            f"Invalid expiry_time values: {custom_expiry_time}. Hour must be 0-23, minute must be 0-59"
        )

    return expiry_hour, expiry_minute


def get_expiry_datetime(
    expiry_date: str,
    exchange: str,
    custom_expiry_time: str | None = None,
    base_symbol: str | None = None,
) -> datetime:
    """
    Build the IST-localized expiry datetime from a DDMMMYY expiry code.

    Args:
        expiry_date: Expiry in DDMMMYY format (e.g. "28NOV25")
        exchange: Exchange code, used to pick the cut-off time
        custom_expiry_time: Optional override in "HH:MM" format
        base_symbol: Underlying, for one that settles apart from its exchange

    Returns:
        Timezone-aware datetime in IST

    Raises:
        ValueError: If the expiry code cannot be parsed
    """
    code = expiry_date.strip().upper()
    match = re.fullmatch(r"(\d{2})([A-Z]{3})(\d{2})", code)
    if not match:
        raise ValueError(f"Invalid expiry format: {expiry_date}. Expected DDMMMYY (e.g. 28NOV25)")

    day, month_str, year = match.groups()
    if month_str not in MONTH_MAP:
        raise ValueError(f"Invalid month in expiry: {expiry_date}")

    expiry_day = date(int("20" + year), MONTH_MAP[month_str], int(day))
    expiry_hour, expiry_minute = get_exchange_expiry_time(
        exchange, custom_expiry_time, base_symbol, expiry_date=expiry_day
    )

    return datetime(
        expiry_day.year,
        expiry_day.month,
        expiry_day.day,
        expiry_hour,
        expiry_minute,
        tzinfo=INDIA_TZ,
    )


def check_opengreeks_availability():
    """Check if opengreeks library is available"""
    try:
        from opengreeks.black76 import implied_volatility as black_iv  # noqa: F401

        return True, None, None
    except ImportError:
        logger.error("opengreeks library not installed. Install with: pip install opengreeks")
        return (
            False,
            {
                "status": "error",
                "message": "Option Greeks calculation requires opengreeks library. Install with: pip install opengreeks",
            },
            500,
        )


def parse_option_symbol(
    symbol: str, exchange: str, custom_expiry_time: str | None = None
) -> tuple[str, datetime, float, str]:
    """
    Parse option symbol to extract underlying, expiry, strike, and option type

    Format: SYMBOL[DD][MMM][YY][STRIKE][CE/PE]
    Examples:
        NFO: NIFTY28NOV2424000CE, RELIANCE28NOV241500PE
        BFO: SENSEX28NOV24100000CE
        CDS: USDINR28NOV2483.50CE
        MCX: GOLD28NOV2472000CE

    Args:
        symbol: Option symbol
        exchange: Exchange code
        custom_expiry_time: Optional custom expiry time in "HH:MM" format

    Returns:
        base_symbol: Underlying symbol
        expiry: Expiry datetime, naive and to be read as IST
        strike: Strike price (float, in same units as spot)
        opt_type: CE or PE
    """
    try:
        # CRYPTO canonical format (BTC28FEB2580000CE) uses the same
        # Indian F&O-style symbology as NFO/MCX — the regex below handles both.

        # Underlying symbols may contain digits, ampersands, and hyphens.
        # Anchor the pattern so malformed trailing text is not silently accepted.
        # Strike can have a decimal point for currencies.
        match = re.match(
            r"^([A-Z0-9&-]+?)(\d{2})([A-Z]{3})(\d{2})([\d.]+)(CE|PE)\Z",
            symbol.upper(),
        )

        if not match:
            raise ValueError(f"Invalid option symbol format: {symbol}")

        base_symbol, day, month_str, year, strike_str, opt_type = match.groups()

        if month_str not in MONTH_MAP:
            raise ValueError(f"Invalid month in option symbol: {symbol}")

        expiry_day = date(int("20" + year), MONTH_MAP[month_str], int(day))
        expiry_hour, expiry_minute = get_exchange_expiry_time(
            exchange, custom_expiry_time, base_symbol, expiry_date=expiry_day
        )
        if custom_expiry_time:
            logger.info(f"Using custom expiry time: {custom_expiry_time}")

        # Deliberately naive, and treated as IST by every caller. Callers compare
        # this against naive timestamps of their own — historical candle times in
        # iv_chart_service, datetime.now() in vol_surface_service — and Python
        # refuses to compare naive against aware. calculate_time_to_expiry()
        # localizes it when it needs a real instant. Use get_expiry_datetime()
        # instead when you want a timezone-aware expiry.
        expiry = datetime(
            expiry_day.year,
            expiry_day.month,
            expiry_day.day,
            expiry_hour,
            expiry_minute,
        )

        # Convert strike to proper format
        # Strike must be in same units as futures price for Black-76
        strike = float(strike_str)

        logger.info(
            f"Parsed symbol {symbol}: base={base_symbol}, expiry={expiry}, strike={strike}, type={opt_type}"
        )

        return base_symbol, expiry, strike, opt_type.upper()

    except Exception as e:
        logger.exception(f"Error parsing option symbol {symbol}: {e}")
        raise ValueError(f"Failed to parse option symbol {symbol}: {str(e)}") from e


def get_underlying_exchange(base_symbol: str, options_exchange: str) -> str:
    """
    Determine the underlying exchange based on symbol and options exchange

    Returns:
        Exchange code for fetching underlying price
    """
    # NSE Index options
    if base_symbol in NSE_INDEX_SYMBOLS:
        return "NSE_INDEX"

    # BSE Index options
    if base_symbol in BSE_INDEX_SYMBOLS:
        return "BSE_INDEX"

    # Currency options
    if base_symbol in CURRENCY_SYMBOLS or options_exchange == "CDS":
        return "CDS"

    # Commodity options
    if base_symbol in COMMODITY_SYMBOLS or options_exchange == "MCX":
        return "MCX"

    # Crypto options — underlying is on the same exchange
    if options_exchange.upper() in CRYPTO_EXCHANGES:
        return options_exchange.upper()

    # Default to NSE for equity options
    return "NSE"


def option_instrument(base_symbol: str, exchange: str) -> str:
    """The kind of underlying an option is written on: one of the kinds in OPTION_SETTLEMENT."""
    exchange = exchange.upper()
    if exchange in CRYPTO_EXCHANGES:
        return "crypto"
    if exchange == "MCX":
        return "index" if base_symbol in MCX_INDEX_SYMBOLS else "commodity"
    if exchange in ("CDS", "BCD") or base_symbol in CURRENCY_SYMBOLS:
        return "currency"
    if (
        base_symbol in NSE_INDEX_SYMBOLS
        or base_symbol in BSE_INDEX_SYMBOLS
        or base_symbol in INDEX_DERIVATIVE_UNDERLYINGS
    ):
        return "index"
    return "stock"


def exercise_delivers_underlying(base_symbol: str, exchange: str) -> bool:
    """Whether an in-the-money leg ends as a position in its underlying rather than as cash."""
    kind = (exchange.upper(), option_instrument(base_symbol, exchange))
    return OPTION_SETTLEMENT.get(kind) == "delivery"


def delta_after_cutoff(
    opt_type: str, underlying_price: float, strike: float, delivers_underlying: bool
) -> float:
    """Delta of a leg whose settlement price is fixed.

    In the money and settled by delivery, the leg is a position in its
    underlying: 1 for a call, -1 for a put. Out of the money it is worth
    nothing, and a cash-settled leg is a fixed amount of money that no longer
    moves with the underlying: 0 in both cases.

    Args:
        opt_type: "CE" or "PE"
        underlying_price: The price that decides in or out of the money
        strike: Strike price
        delivers_underlying: From exercise_delivers_underlying()
    """
    if not delivers_underlying:
        return 0.0
    if opt_type == "CE":
        return 1.0 if underlying_price > strike else 0.0
    return -1.0 if underlying_price < strike else 0.0


def _resolve_forward_price(
    base_symbol: str,
    options_exchange: str,
    underlying_exchange: str,
    expiry: datetime,
    api_key: str | None,
    synth_cache: dict | None = None,
) -> float | None:
    """
    Black-76 forward for an option's Greeks: the per-expiry SYNTHETIC FUTURE
    (ATM_strike + ATM_CE - ATM_PE, put-call parity) for every F&O underlying and
    expiry: index, stocks, MCX, CDS. When neither the ATM pair nor the strikes
    around it give one, the underlying the ATM strike was found from stands in:
    spot, or on MCX and CDS, which list no spot to quote, the future the
    expiry's options are written on.
    Returns None to mean "fall back to spot" (the synthetic future failed for
    another reason, e.g. the option quotes could not be had).

    Single source of truth for the forward rule. Cached per
    (underlying, underlying_exchange, expiry) via synth_cache.
    """
    if synth_cache is None:
        synth_cache = {}
    expiry_code = expiry.strftime("%d%b%y").upper()  # DDMMMYY, e.g. 26JUN25
    key = (base_symbol, underlying_exchange, expiry_code)
    if key in synth_cache:
        return synth_cache[key]

    price = None
    try:
        from services.synthetic_future_service import calculate_synthetic_future

        ok, resp, _ = calculate_synthetic_future(
            base_symbol, underlying_exchange, expiry_code, api_key
        )
        price = resp.get("synthetic_future_price") if ok else resp.get("underlying_ltp")
    except Exception as e:
        logger.warning(f"Synthetic future calc failed for {base_symbol} {expiry_code}: {e}")
    synth_cache[key] = price
    return price


def calculate_time_to_expiry(expiry: datetime) -> tuple[float, float]:
    """
    Calculate time to expiry in years (for the Black-76 model).

    The math library (opengreeks) expects time to expiry in YEARS.
    Also returns days for display purposes.

    Returns:
        Tuple of (time_in_years, time_in_days): the time left to the expiry
        cut-off, or (0.0, 0.0) at and after it.
    """
    if expiry.tzinfo is None:
        expiry_for_calc = expiry.replace(tzinfo=INDIA_TZ)
        current_time = datetime.now(INDIA_TZ)
    else:
        expiry_for_calc = expiry
        current_time = datetime.now(expiry.tzinfo)

    if expiry_for_calc <= current_time:
        logger.warning(f"Expiry cut-off has passed: {expiry_for_calc}")
        return 0.0, 0.0

    # Calculate time to expiry
    time_delta = expiry_for_calc - current_time
    days_to_expiry = time_delta.total_seconds() / (60 * 60 * 24)
    years_to_expiry = days_to_expiry / 365.0

    logger.info(f"Time to expiry: {days_to_expiry:.4f} days ({years_to_expiry:.6f} years)")

    return years_to_expiry, days_to_expiry


def expiry_session_is_over(exchange: str, expiry: datetime) -> bool:
    """Whether the session an option expires in has closed.

    From its cut-off to that close a leg is still in the book, with its
    settlement price fixed. After the close the contract is gone. An exchange
    the market calendar does not know has no such stretch.

    Args:
        exchange: The option's exchange code
        expiry: The expiry cut-off, a naive value being IST
    """
    cutoff = expiry.replace(tzinfo=INDIA_TZ) if expiry.tzinfo is None else expiry
    close = session_close(exchange, cutoff.astimezone(INDIA_TZ).date())
    return close is None or datetime.now(INDIA_TZ) > close


def _expired_option_greeks_response(
    option_symbol: str,
    exchange: str,
    base_symbol: str,
    expiry: datetime,
    strike: float,
    opt_type: str,
    spot_price: float,
    option_price: float,
    interest_rate: float | None,
) -> dict[str, Any]:
    """
    What a leg answers in a batch once its expiry session has closed.

    The batch answers it as a success so one expired leg does not fail the
    basket. Like the settled answer of _past_cutoff_response() it has no time
    value and no implied volatility; unlike it, the option no longer exists, so
    every Greek is 0.
    """
    if opt_type == "CE":
        intrinsic_value = max(spot_price - strike, 0)
    else:
        intrinsic_value = max(strike - spot_price, 0)

    return {
        "status": "success",
        "symbol": option_symbol,
        "exchange": exchange,
        "underlying": base_symbol,
        "strike": round(strike, 2),
        "option_type": opt_type,
        "expiry_date": expiry.strftime("%d-%b-%Y"),
        "days_to_expiry": 0,
        "spot_price": round(spot_price, 2),
        "option_price": round(option_price, 2),
        "intrinsic_value": round(intrinsic_value, 2),
        "time_value": 0,
        "interest_rate": round(interest_rate or 0, 2),
        "implied_volatility": None,
        "greeks": {
            "delta": 0,
            "gamma": 0,
            "theta": 0,
            "vega": 0,
            "rho": 0,
        },
        "note": "Option has expired - Greeks are no longer applicable",
    }


def _is_expired_option_response(response: dict[str, Any]) -> bool:
    message = str(response.get("message", "")).lower()
    return "option has expired" in message


# opengreeks 0.2.0 searches volatility up to 5.0 and answers 5.0 (500 percent)
# for any price above what that volatility gives.
_AT_SOLVER_CAP = 5.0 - 1e-6
# Undiscounted, a Black-76 price depends on volatility and time only through
# sigma * sqrt(t), so the same search run over 100 years reaches a sigma *
# sqrt(t) of 50, which puts any option at its forward (call) or strike (put)
# to double precision.
_WIDE_TENOR_YEARS = 100.0
# opengreeks 0.2.0 raises this for a price above what any volatility gives.
ABOVE_THEORETICAL_MAXIMUM = "price exceeds theoretical maximum"

IV_CEILING_INSIDE_A_DAY = 5.0
ONE_DAY_IN_YEARS = 1 / 365
STALE_PRICE_NOTE = (
    "Implied volatility not reported: with under a day to expiry this price needs "
    "more than 500 percent volatility, a move the time left cannot carry, so it is "
    "most likely a last trade from earlier. The Greeks are those of a leg worth its "
    "intrinsic value."
)
ABOVE_BOUND_NOTE = (
    "Implied volatility not reported: no volatility gives this price, which is at "
    "or above the forward (call) or the strike (put). The Greeks are those of a leg "
    "worth its intrinsic value."
)


def iv_too_high_for_time_left(sigma: Any, years: Any) -> Any:
    """
    Whether a solved volatility is more than the time left can carry.

    With under a day to expiry an IV above 500 percent prices a move within
    hours, or seconds, that no listed underlying is priced for. The price that
    needs it is a last trade from earlier, so neither the IV nor the Greeks
    solved from it mean anything. More than a day out such an IV prices a move
    over days, which an event can carry, and it is reported. Takes floats or
    NumPy arrays.
    """
    return (years < ONE_DAY_IN_YEARS) & (sigma > IV_CEILING_INSIDE_A_DAY)


def at_or_above_no_arbitrage_bound(
    price: float, forward: float, strike: float, rate: float, years: float, flag: str
) -> bool:
    """Whether no volatility gives the price: it is at or above the discounted forward (call) or strike (put)."""
    return price >= (forward if flag == "c" else strike) * math.exp(-rate * years)


def theoretical_delta(flag: str, forward: float, strike: float) -> float:
    """Delta of a leg worth its intrinsic value: 1 (call) or -1 (put) in the money, 0 out of it."""
    if flag == "c":
        return 1.0 if forward > strike else 0.0
    return -1.0 if strike > forward else 0.0


def black76_implied_volatility(
    price: float, forward: float, strike: float, rate: float, years: float, flag: str
) -> float:
    """Black-76 implied volatility as a decimal, above 500 percent too.

    Takes the arguments of opengreeks.black76.implied_volatility, in its
    order, and raises what it raises. A price at or above the discounted
    forward (call) or strike (put) raises ValueError(ABOVE_THEORETICAL_MAXIMUM):
    opengreeks answers 500 percent for one exactly at it.
    """
    from opengreeks import black76

    if at_or_above_no_arbitrage_bound(price, forward, strike, rate, years, flag):
        raise ValueError(ABOVE_THEORETICAL_MAXIMUM)
    sigma = black76.implied_volatility(price, forward, strike, rate, years, flag)
    if sigma < _AT_SOLVER_CAP:
        return sigma
    undiscounted = price * math.exp(rate * years)
    total = black76.implied_volatility(undiscounted, forward, strike, 0.0, _WIDE_TENOR_YEARS, flag)
    return total * math.sqrt(_WIDE_TENOR_YEARS / years)


def _iv_not_reported_response(
    option_symbol: str,
    exchange: str,
    base_symbol: str,
    expiry: datetime,
    strike: float,
    opt_type: str,
    days_to_expiry: float,
    spot_price: float,
    option_price: float,
    intrinsic_value: float,
    interest_rate: float,
    note: str,
) -> dict[str, Any]:
    """
    A leg whose price gives no volatility worth reporting: IV None, the Greeks of
    a leg worth its intrinsic value (delta 1 or -1 in the money, 0 out of it, the
    rest 0), and why.
    """
    flag = "c" if opt_type == "CE" else "p"
    return {
        "status": "success",
        "symbol": option_symbol,
        "exchange": exchange,
        "underlying": base_symbol,
        "strike": round(strike, 2),
        "option_type": opt_type,
        "expiry_date": expiry.strftime("%d-%b-%Y"),
        "days_to_expiry": round(days_to_expiry, 4),
        "spot_price": round(spot_price, 2),
        "option_price": round(option_price, 2),
        "intrinsic_value": round(intrinsic_value, 2),
        "time_value": round(max(option_price - intrinsic_value, 0), 2),
        "interest_rate": round(interest_rate, 2),
        "implied_volatility": None,
        "greeks": {
            "delta": theoretical_delta(flag, spot_price, strike),
            "gamma": 0,
            "theta": 0,
            "vega": 0,
            "rho": 0,
        },
        "note": note,
    }


def _past_cutoff_response(
    option_symbol: str,
    exchange: str,
    base_symbol: str,
    expiry: datetime,
    strike: float,
    opt_type: str,
    spot_price: float,
    option_price: float,
    interest_rate: float | None,
) -> dict[str, Any]:
    """What a leg answers from its expiry cut-off to the close of that session.

    Its settlement price is fixed, so its value is intrinsic and no volatility
    is left to solve for: time value is 0, implied volatility is None, and
    gamma, theta, vega and rho are 0. Delta is what the leg has become, from
    delta_after_cutoff(). The exchange's settlement price is not known here, so
    spot_price stands in for it. The contract may still be trading (a stock
    option trades to 15:45 on its expiry day), so the answer does not call it
    expired.
    """
    cutoff = expiry.strftime("%H:%M IST on %d-%b-%Y")
    delivers = exercise_delivers_underlying(base_symbol, exchange)
    if delivers:
        delta_note = (
            "Delta is 1 (call) or -1 (put) when the leg is in the money, because it is "
            "exercised into its underlying, and 0 when it is out of the money."
        )
    else:
        delta_note = (
            "Delta is 0 because this contract settles in cash and no longer moves "
            "with its underlying."
        )

    response = _expired_option_greeks_response(
        option_symbol=option_symbol,
        exchange=exchange,
        base_symbol=base_symbol,
        expiry=expiry,
        strike=strike,
        opt_type=opt_type,
        spot_price=spot_price,
        option_price=option_price,
        interest_rate=interest_rate,
    )
    response["greeks"] = {
        "delta": delta_after_cutoff(opt_type, spot_price, strike, delivers),
        "gamma": 0,
        "theta": 0,
        "vega": 0,
        "rho": 0,
    }
    response["note"] = (
        f"Settlement price fixed at {cutoff}: no time value is left, so implied "
        f"volatility is not available. {delta_note} In or out of the money is "
        "judged against spot_price, the underlying price this answer used, not the "
        "exchange's settlement price: for a strike close to it, check the "
        "settlement price."
    )
    return response


def calculate_chain_greeks(
    strikes: list[float],
    ce_prices: list[float | None],
    pe_prices: list[float | None],
    forward_price: float,
    time_to_expiry_years: float,
    interest_rate: float | None = None,
) -> tuple[list[dict[str, Any] | None], list[dict[str, Any] | None]]:
    """
    Compute IV and Greeks for an entire option chain in one vectorized pass.

    Uses the opengreeks Black-76 ``*_array`` batch functions, which solve the
    whole strike ladder inside a single Rust call rather than one Python call
    per leg. A 40-strike chain (80 legs) costs roughly 70 microseconds, which is
    cheap enough to attach to every option-chain response.

    Legs with no time value and legs whose IV does not converge fall back to
    theoretical Greeks (IV 0, delta +/-1 in the money and 0 out of it,
    everything else 0) so the numbers agree with calculate_greeks(). A leg
    priced at or above what any volatility gives, or whose IV is more than the
    time left can carry (iv_too_high_for_time_left), gets IV None with those
    theoretical Greeks, and a "note" saying why.

    Args:
        strikes: Strike ladder
        ce_prices: Call prices aligned to strikes; 0 or None where unavailable
        pe_prices: Put prices aligned to strikes; 0 or None where unavailable
        forward_price: Underlying forward or futures price
        time_to_expiry_years: Time to expiry in years
        interest_rate: Risk-free rate as an annualized percentage

    Returns:
        Tuple of (ce_greeks, pe_greeks). Each is aligned to strikes and holds a
        dict per leg, or None where Greeks are not computable at all.
    """
    count = len(strikes)
    if count == 0:
        return [], []

    empty: list[dict[str, Any] | None] = [None] * count

    try:
        import numpy as np
        from opengreeks import black76
    except ImportError:
        logger.error("opengreeks not installed; option chain Greeks unavailable")
        return list(empty), list(empty)

    if forward_price <= 0 or time_to_expiry_years <= 0:
        logger.warning(
            f"Cannot compute chain Greeks: forward={forward_price}, t={time_to_expiry_years}"
        )
        return list(empty), list(empty)

    rate_decimal = (interest_rate or 0) / 100.0
    strike_arr = np.asarray(strikes, dtype=float)
    forward_arr = np.full(count, float(forward_price))
    tenor_arr = np.full(count, float(time_to_expiry_years))

    def _side(prices: list[float | None], flag: str) -> list[dict[str, Any] | None]:
        price_arr = np.asarray([float(p) if p else 0.0 for p in prices], dtype=float)

        intrinsic = (
            np.maximum(forward_arr - strike_arr, 0.0)
            if flag == "c"
            else np.maximum(strike_arr - forward_arr, 0.0)
        )
        time_value = price_arr - intrinsic

        priced = (price_arr > 0) & (strike_arr > 0)
        # Same rule as calculate_greeks(): with no time value there is nothing to invert.
        no_time_value = priced & ((time_value <= 0) | ((intrinsic > 0) & (time_value < 0.01)))
        bound = (forward_arr if flag == "c" else strike_arr) * np.exp(-rate_decimal * tenor_arr)
        above_bound = priced & ~no_time_value & (price_arr >= bound)
        solvable = priced & ~no_time_value & ~above_bound

        sigma = np.full(count, np.nan)
        solvable_idx = np.flatnonzero(solvable)
        if solvable_idx.size:
            try:
                sigma[solvable_idx] = black76.implied_volatility_array(
                    price_arr[solvable_idx],
                    forward_arr[solvable_idx],
                    strike_arr[solvable_idx],
                    rate_decimal,
                    tenor_arr[solvable_idx],
                    flag,
                )
                capped = solvable_idx[sigma[solvable_idx] >= _AT_SOLVER_CAP]
                if capped.size:
                    total = black76.implied_volatility_array(
                        price_arr[capped] * np.exp(rate_decimal * tenor_arr[capped]),
                        forward_arr[capped],
                        strike_arr[capped],
                        0.0,
                        np.full(capped.size, _WIDE_TENOR_YEARS),
                        flag,
                    )
                    sigma[capped] = total * np.sqrt(_WIDE_TENOR_YEARS / tenor_arr[capped])
            except Exception:
                # A whole-array failure is unexpected; per-leg misses come back as NaN.
                logger.exception("Vectorized IV solve failed for the chain")

        # Non-convergent legs come back NaN and join the theoretical bucket.
        converged = solvable & np.isfinite(sigma) & (sigma > 0)
        too_high = converged & iv_too_high_for_time_left(sigma, tenor_arr)
        converged &= ~too_high
        theoretical = priced & ~converged & ~too_high & ~above_bound

        delta = np.zeros(count)
        gamma = np.zeros(count)
        theta = np.zeros(count)
        vega = np.zeros(count)

        converged_idx = np.flatnonzero(converged)
        if converged_idx.size:
            args = (
                flag,
                forward_arr[converged_idx],
                strike_arr[converged_idx],
                tenor_arr[converged_idx],
                rate_decimal,
                sigma[converged_idx],
            )
            # opengreeks already returns trader units: theta per day, vega per 1% vol.
            delta[converged_idx] = black76.delta_array(*args)
            gamma[converged_idx] = black76.gamma_array(*args)
            theta[converged_idx] = black76.theta_array(*args)
            vega[converged_idx] = black76.vega_array(*args)

        # Only an in-the-money leg collapses to +/-1 delta. An out-of-the-money
        # leg whose IV will not converge is worth ~0 and has ~0 delta, so keying
        # the fallback off the flag alone would invert its sign.
        signed_delta = 1.0 if flag == "c" else -1.0
        fallback_delta = np.where(intrinsic > 0, signed_delta, 0.0)

        out: list[dict[str, Any] | None] = [None] * count

        for i in range(count):
            if converged[i]:
                out[i] = {
                    "iv": round(float(sigma[i]) * 100.0, 2),
                    "delta": round(float(delta[i]), 4),
                    "gamma": round(float(gamma[i]), 6),
                    "theta": round(float(theta[i]), 4),
                    "vega": round(float(vega[i]), 4),
                }
            elif too_high[i] or above_bound[i]:
                out[i] = {
                    "iv": None,
                    "delta": float(fallback_delta[i]),
                    "gamma": 0,
                    "theta": 0,
                    "vega": 0,
                    "note": STALE_PRICE_NOTE if too_high[i] else ABOVE_BOUND_NOTE,
                }
            elif theoretical[i]:
                out[i] = {
                    "iv": 0,
                    "delta": float(fallback_delta[i]),
                    "gamma": 0,
                    "theta": 0,
                    "vega": 0,
                }

        return out

    return _side(ce_prices, "c"), _side(pe_prices, "p")


def calculate_greeks(
    option_symbol: str,
    exchange: str,
    spot_price: float,
    option_price: float,
    interest_rate: float = None,
    expiry_time: str = None,
    api_key: str = None,
) -> tuple[bool, dict[str, Any], int]:
    """
    Calculate Option Greeks using Black-76 model (opengreeks)

    Black-76 is the appropriate model for options on futures/forwards,
    which includes Indian F&O markets (NFO, BFO, MCX, CDS).

    Args:
        option_symbol: Option symbol (e.g., NIFTY28NOV2424000CE)
        exchange: Exchange code (NFO, BFO, CDS, MCX)
        spot_price: Underlying futures/forward price
        option_price: Current option price
        interest_rate: Risk-free interest rate (annualized %)
        expiry_time: Optional custom expiry time in "HH:MM" format
        api_key: API key for logging/tracking

    Returns:
        Tuple of (success, response_dict, status_code)
    """
    try:
        # opengreeks is lazy-loaded to keep startup snappy (Rust core, NumPy-only deps).
        try:
            from opengreeks import black76

            black_delta = black76.delta
            black_gamma = black76.gamma
            black_iv = black76_implied_volatility
            black_rho = black76.rho
            black_theta = black76.theta
            black_vega = black76.vega
        except ImportError:
            logger.error("opengreeks library not installed.")
            return (
                False,
                {
                    "status": "error",
                    "message": "Option Greeks calculation requires opengreeks library. Install with: pip install opengreeks",
                },
                500,
            )

        # Parse option symbol with custom expiry time if provided
        base_symbol, expiry, strike, opt_type = parse_option_symbol(
            option_symbol, exchange, expiry_time
        )

        # Calculate time to expiry (returns years and days)
        time_to_expiry_years, time_to_expiry_days = calculate_time_to_expiry(expiry)

        if time_to_expiry_years <= 0 and expiry_session_is_over(exchange, expiry):
            return (
                False,
                {
                    "status": "error",
                    "message": f"Option has expired on {expiry.strftime('%d-%b-%Y')}",
                },
                400,
            )

        # Use default interest rate if not provided
        if interest_rate is None:
            interest_rate = DEFAULT_INTEREST_RATES.get(exchange, 0)

        # Convert interest rate from percentage to decimal
        # opengreeks expects decimal (0.065 for 6.5%)
        interest_rate_decimal = interest_rate / 100.0

        # Validate inputs
        if spot_price <= 0 or option_price <= 0:
            return (
                False,
                {"status": "error", "message": "Spot price and option price must be positive"},
                400,
            )

        if strike <= 0:
            return False, {"status": "error", "message": "Strike price must be positive"}, 400

        if time_to_expiry_years <= 0:
            return (
                True,
                _past_cutoff_response(
                    option_symbol=option_symbol,
                    exchange=exchange,
                    base_symbol=base_symbol,
                    expiry=expiry,
                    strike=strike,
                    opt_type=opt_type,
                    spot_price=spot_price,
                    option_price=option_price,
                    interest_rate=interest_rate,
                ),
                200,
            )

        # Set option flag for opengreeks ('c' for call, 'p' for put)
        flag = "c" if opt_type == "CE" else "p"

        # Calculate intrinsic value to validate option price
        if opt_type == "CE":
            intrinsic_value = max(spot_price - strike, 0)
        else:  # PE
            intrinsic_value = max(strike - spot_price, 0)

        # Check if option price is at or below intrinsic value (deep ITM with no time value)
        # In this case, return theoretical deep ITM Greeks instead of error (like Opstra does)
        time_value = option_price - intrinsic_value
        if time_value <= 0 or (intrinsic_value > 0 and time_value < 0.01):
            # Deep ITM option with no/negligible time value
            # Return theoretical Greeks: IV=0, Delta=+/-1, Gamma=0, Theta=0, Vega=0
            logger.info("Deep ITM option with no time value - returning theoretical Greeks")

            response = {
                "status": "success",
                "symbol": option_symbol,
                "exchange": exchange,
                "underlying": base_symbol,
                "strike": round(strike, 2),
                "option_type": opt_type,
                "expiry_date": expiry.strftime("%d-%b-%Y"),
                "days_to_expiry": round(time_to_expiry_days, 4),
                "spot_price": round(spot_price, 2),
                "option_price": round(option_price, 2),
                "intrinsic_value": round(intrinsic_value, 2),
                "time_value": round(max(time_value, 0), 2),
                "interest_rate": round(interest_rate, 2),
                "implied_volatility": 0,  # No IV for deep ITM
                "greeks": {
                    "delta": 1.0 if opt_type == "CE" else -1.0,  # Deep ITM delta
                    "gamma": 0,
                    "theta": 0,
                    "vega": 0,
                    "rho": 0,
                },
                "note": "Deep ITM option with no time value - theoretical Greeks returned",
            }
            return True, response, 200

        # Calculate Implied Volatility using Black-76 model
        try:
            # black_iv(price, F, K, r, t, flag)
            # Returns IV as decimal (e.g., 0.15 for 15%)
            implied_volatility_decimal = black_iv(
                option_price, spot_price, strike, interest_rate_decimal, time_to_expiry_years, flag
            )
            # Convert to percentage for display
            implied_volatility = implied_volatility_decimal * 100.0

        except Exception as e:
            error_msg = str(e)
            if ABOVE_THEORETICAL_MAXIMUM in error_msg:
                return (
                    True,
                    _iv_not_reported_response(
                        option_symbol=option_symbol,
                        exchange=exchange,
                        base_symbol=base_symbol,
                        expiry=expiry,
                        strike=strike,
                        opt_type=opt_type,
                        days_to_expiry=time_to_expiry_days,
                        spot_price=spot_price,
                        option_price=option_price,
                        intrinsic_value=intrinsic_value,
                        interest_rate=interest_rate,
                        note=ABOVE_BOUND_NOTE,
                    ),
                    200,
                )
            logger.exception(f"Error calculating IV: {e}")
            # If IV calculation fails due to numerical issues, return theoretical deep ITM Greeks
            if (
                "intrinsic" in error_msg.lower()
                or "below" in error_msg.lower()
                or "convergence" in error_msg.lower()
            ):
                logger.info(
                    "IV calculation failed - returning theoretical Greeks for deep ITM option"
                )
                response = {
                    "status": "success",
                    "symbol": option_symbol,
                    "exchange": exchange,
                    "underlying": base_symbol,
                    "strike": round(strike, 2),
                    "option_type": opt_type,
                    "expiry_date": expiry.strftime("%d-%b-%Y"),
                    "days_to_expiry": round(time_to_expiry_days, 4),
                    "spot_price": round(spot_price, 2),
                    "option_price": round(option_price, 2),
                    "intrinsic_value": round(intrinsic_value, 2),
                    "time_value": round(max(time_value, 0), 2),
                    "interest_rate": round(interest_rate, 2),
                    "implied_volatility": 0,  # No IV calculable
                    "greeks": {
                        "delta": 1.0 if opt_type == "CE" else -1.0,
                        "gamma": 0,
                        "theta": 0,
                        "vega": 0,
                        "rho": 0,
                    },
                    "note": "IV calculation not possible - theoretical deep ITM Greeks returned",
                }
                return True, response, 200
            return (
                False,
                {
                    "status": "error",
                    "message": f"Failed to calculate Implied Volatility: {error_msg}",
                },
                500,
            )

        if iv_too_high_for_time_left(implied_volatility_decimal, time_to_expiry_years):
            return (
                True,
                _iv_not_reported_response(
                    option_symbol=option_symbol,
                    exchange=exchange,
                    base_symbol=base_symbol,
                    expiry=expiry,
                    strike=strike,
                    opt_type=opt_type,
                    days_to_expiry=time_to_expiry_days,
                    spot_price=spot_price,
                    option_price=option_price,
                    intrinsic_value=intrinsic_value,
                    interest_rate=interest_rate,
                    note=STALE_PRICE_NOTE,
                ),
                200,
            )

        # Calculate Greeks using Black-76 model
        try:
            # All Greek functions: func(flag, F, K, t, r, sigma)
            # sigma is IV as decimal
            delta = black_delta(
                flag,
                spot_price,
                strike,
                time_to_expiry_years,
                interest_rate_decimal,
                implied_volatility_decimal,
            )
            gamma = black_gamma(
                flag,
                spot_price,
                strike,
                time_to_expiry_years,
                interest_rate_decimal,
                implied_volatility_decimal,
            )
            theta = black_theta(
                flag,
                spot_price,
                strike,
                time_to_expiry_years,
                interest_rate_decimal,
                implied_volatility_decimal,
            )
            vega = black_vega(
                flag,
                spot_price,
                strike,
                time_to_expiry_years,
                interest_rate_decimal,
                implied_volatility_decimal,
            )
            rho = black_rho(
                flag,
                spot_price,
                strike,
                time_to_expiry_years,
                interest_rate_decimal,
                implied_volatility_decimal,
            )

            # Note: opengreeks Black-76 returns Greeks in trader-friendly units:
            # - theta: already daily theta (no conversion needed)
            # - vega: already per 1% vol change (no conversion needed)

        except Exception as e:
            logger.exception(f"Error calculating Greeks: {e}")
            return (
                False,
                {"status": "error", "message": f"Failed to calculate Greeks: {str(e)}"},
                500,
            )

        # Build response
        response = {
            "status": "success",
            "symbol": option_symbol,
            "exchange": exchange,
            "underlying": base_symbol,
            "strike": round(strike, 2),
            "option_type": opt_type,
            "expiry_date": expiry.strftime("%d-%b-%Y"),
            "days_to_expiry": round(time_to_expiry_days, 4),
            "spot_price": round(spot_price, 2),
            "option_price": round(option_price, 2),
            "interest_rate": round(interest_rate, 2),
            "implied_volatility": round(implied_volatility, 2),
            "greeks": {
                "delta": round(delta, 4),
                "gamma": round(gamma, 6),
                "theta": round(theta, 4),
                "vega": round(vega, 4),
                "rho": round(rho, 6),
            },
        }

        logger.info(f"Greeks calculated successfully for {option_symbol} using Black-76 model")
        return True, response, 200

    except ValueError as e:
        logger.error(f"Validation error in calculate_greeks: {e}")
        return False, {"status": "error", "message": str(e)}, 400

    except Exception as e:
        logger.exception(f"Unexpected error in calculate_greeks: {e}")
        return (
            False,
            {"status": "error", "message": f"Failed to calculate option Greeks: {str(e)}"},
            500,
        )


def get_option_greeks(
    option_symbol: str,
    exchange: str,
    interest_rate: float | None = None,
    forward_price: float | None = None,
    underlying_symbol: str | None = None,
    underlying_exchange: str | None = None,
    expiry_time: str | None = None,
    api_key: str | None = None,
) -> tuple[bool, dict[str, Any], int]:
    """
    Get option Greeks by fetching current market prices and calculating

    Args:
        option_symbol: Option symbol
        exchange: Exchange code (NFO, BFO, CDS, MCX)
        interest_rate: Optional interest rate (default from exchange mapping)
        forward_price: Optional custom forward/synthetic futures price. If provided, skips underlying fetch.
        underlying_symbol: Optional underlying symbol to use for spot price (e.g., NIFTY or NIFTY28NOV24FUT)
        underlying_exchange: Optional underlying exchange (e.g., NSE_INDEX or NFO)
        expiry_time: Optional custom expiry time in "HH:MM" format (e.g., "19:00" for MCX)
        api_key: API key for authentication

    Returns:
        Tuple of (success, response_dict, status_code)
    """
    try:
        # Import here to avoid circular dependency
        from services.quotes_service import get_quotes

        # Parse symbol to get underlying (if not provided)
        base_symbol, expiry, strike, opt_type = parse_option_symbol(
            option_symbol, exchange, expiry_time
        )

        # Determine the forward/futures price to use
        if forward_price:
            # User provided custom forward price (e.g., synthetic future)
            spot_price = forward_price
            logger.info(f"Using custom forward price: {forward_price}")
        else:
            # Fetch underlying price from broker
            # Use provided underlying symbol/exchange or derive from option symbol
            if underlying_symbol:
                spot_symbol = underlying_symbol
                logger.info(f"Using custom underlying symbol: {underlying_symbol}")
            else:
                spot_symbol = base_symbol

            if underlying_exchange:
                spot_exchange = underlying_exchange
                logger.info(f"Using custom underlying exchange: {underlying_exchange}")
            else:
                spot_exchange = get_underlying_exchange(base_symbol, exchange)

            # Black-76 forward = per-expiry synthetic future for all F&O; spot
            # fallback. Skipped when the caller supplied a custom underlying
            # (e.g. a FUT symbol).
            resolved_forward = None
            if not underlying_symbol or underlying_symbol == base_symbol:
                resolved_forward = _resolve_forward_price(
                    base_symbol, exchange, spot_exchange, expiry, api_key
                )

            if resolved_forward:
                spot_price = resolved_forward
                logger.info(f"Using forward {resolved_forward} for {option_symbol}")
                success = True
            else:
                # Fetch underlying spot price
                logger.info(f"Fetching spot price for {spot_symbol} from {spot_exchange}")
                success, spot_response, status_code = get_quotes(
                    spot_symbol, spot_exchange, api_key
                )

                if not success:
                    return (
                        False,
                        {
                            "status": "error",
                            "message": f"Failed to fetch underlying price: {spot_response.get('message', 'Unknown error')}",
                        },
                        status_code,
                    )

                spot_price = spot_response.get("data", {}).get("ltp")
            if not spot_price:
                return False, {"status": "error", "message": "Underlying LTP not available"}, 404

        # Fetch option price
        logger.info(f"Fetching option price for {option_symbol} from {exchange}")
        success, option_response, status_code = get_quotes(option_symbol, exchange, api_key)

        if not success:
            return (
                False,
                {
                    "status": "error",
                    "message": f"Failed to fetch option price: {option_response.get('message', 'Unknown error')}",
                },
                status_code,
            )

        option_price = option_response.get("data", {}).get("ltp")
        if not option_price:
            return False, {"status": "error", "message": "Option LTP not available"}, 404

        # Calculate Greeks
        return calculate_greeks(
            option_symbol=option_symbol,
            exchange=exchange,
            spot_price=spot_price,
            option_price=option_price,
            interest_rate=interest_rate,
            expiry_time=expiry_time,
            api_key=api_key,
        )

    except Exception as e:
        logger.exception(f"Error in get_option_greeks: {e}")
        return False, {"status": "error", "message": f"Failed to get option Greeks: {str(e)}"}, 500


def _busy_multi_greeks(response: dict[str, Any]) -> tuple[bool, dict[str, Any], int]:
    """Refuse a whole multi-Greeks request whose prices were refused as busy.

    Only the gthread worker refuses a broker request for waiting too long, and
    a refusal is immediate, so the trader retries the batch rather than
    receiving Greeks for some legs and "Option LTP not available" for the rest.
    """
    message = (response or {}).get("message") or BROKER_BUSY_MESSAGE
    return False, {"status": "error", "message": message}, BROKER_BUSY_STATUS


def get_multi_option_greeks(
    symbols: list,
    interest_rate: float | None = None,
    expiry_time: str | None = None,
    api_key: str | None = None,
) -> tuple[bool, dict[str, Any], int]:
    """
    Get option Greeks for multiple symbols in a single call.
    Optimized to fetch spot prices once per underlying and batch option prices
    via get_multiquotes(), minimizing broker API calls.

    Args:
        symbols: List of dicts with 'symbol', 'exchange', optional 'underlying_symbol', 'underlying_exchange'
        interest_rate: Optional common interest rate for all symbols
        expiry_time: Optional common expiry time for all symbols
        api_key: API key for authentication

    Returns:
        Tuple of (success, response_dict, status_code)
    """
    from services.quotes_service import get_multiquotes, get_quotes

    # Early return for empty symbols list
    if not symbols:
        return (
            True,
            {"status": "success", "data": [], "summary": {"total": 0, "success": 0, "failed": 0}},
            200,
        )

    results = [None] * len(symbols)
    success_count = 0
    failed_count = 0

    # Step 1: Parse all symbols and group by underlying for spot price fetch
    parsed_symbols = {}  # leg index -> (base_symbol, expiry, strike, opt_type)
    spot_keys = {}  # (spot_symbol, spot_exchange) -> spot_price
    symbol_to_spot_key = {}  # leg index -> (spot_symbol, spot_exchange)
    symbol_forward = {}  # leg index -> Black-76 forward (synthetic future)
    synth_cache = {}  # (base, underlying_exchange, expiry_code) -> synthetic future

    for idx, sym_req in enumerate(symbols):
        symbol = sym_req.get("symbol")
        exchange = sym_req.get("exchange")
        try:
            batch_key = idx
            base_symbol, expiry, strike, opt_type = parse_option_symbol(
                symbol, exchange, expiry_time
            )
            parsed_symbols[batch_key] = (base_symbol, expiry, strike, opt_type)

            # Determine spot symbol/exchange for this option (also the fallback
            # if the synthetic future cannot be computed for an index weekly)
            passed_underlying = sym_req.get("underlying_symbol")
            spot_symbol = passed_underlying or base_symbol
            spot_exchange = sym_req.get("underlying_exchange") or get_underlying_exchange(
                base_symbol, exchange
            )
            spot_key = (spot_symbol, spot_exchange)
            spot_keys[spot_key] = None  # will be filled with price
            symbol_to_spot_key[batch_key] = spot_key

            # Black-76 forward = per-expiry synthetic future for all F&O; spot
            # fallback. Skipped if the caller passed a custom underlying
            # (e.g. an explicit FUT symbol).
            if not passed_underlying or passed_underlying == base_symbol:
                forward = _resolve_forward_price(
                    base_symbol, exchange, spot_exchange, expiry, api_key, synth_cache
                )
                if forward:
                    symbol_forward[batch_key] = forward
        except Exception as e:
            logger.warning(f"Failed to parse symbol {symbol}: {e}")
            failed_count += 1
            results[idx] = {
                "status": "error",
                "symbol": symbol,
                "exchange": exchange,
                "message": f"Failed to parse option symbol: {str(e)}",
            }

    # Step 2: Fetch spot prices — one API call per unique underlying
    for spot_key in spot_keys:
        spot_symbol, spot_exchange = spot_key
        try:
            logger.info(f"Fetching spot price for {spot_symbol} from {spot_exchange}")
            success, spot_response, status_code = get_quotes(spot_symbol, spot_exchange, api_key)
            if success:
                spot_price = spot_response.get("data", {}).get("ltp")
                if spot_price:
                    spot_keys[spot_key] = spot_price
                else:
                    logger.warning(f"No LTP in spot response for {spot_symbol}")
            elif is_broker_busy(status_code):
                return _busy_multi_greeks(spot_response)
            else:
                logger.warning(
                    f"Failed to fetch spot for {spot_symbol}: {spot_response.get('message')}"
                )
        except Exception as e:
            logger.warning(f"Error fetching spot for {spot_symbol}: {e}")

    # Step 3: Batch fetch all option prices via get_multiquotes()
    option_symbols_to_fetch = []
    seen_quotes = set()
    for idx, sym_req in enumerate(symbols):
        symbol = sym_req.get("symbol")
        exchange = sym_req.get("exchange")
        if idx in parsed_symbols and (symbol, exchange) not in seen_quotes:
            seen_quotes.add((symbol, exchange))
            option_symbols_to_fetch.append(
                {
                    "symbol": symbol,
                    "exchange": exchange,
                }
            )

    # Fallback exchange per requested symbol. Every broker adapter echoes the
    # requested exchange today, but a result that omitted it would key every
    # price under (symbol, None) and fail the whole batch rather than one leg.
    # A symbol requested on two exchanges maps to None: guessing either one
    # would reintroduce the collision, so only those legs go unpriced.
    requested_exchange = {}
    for item in option_symbols_to_fetch:
        sym_name = item["symbol"]
        requested_exchange[sym_name] = None if sym_name in requested_exchange else item["exchange"]

    option_prices = {}  # (symbol, exchange) -> ltp
    if option_symbols_to_fetch:
        logger.info(f"Batch fetching {len(option_symbols_to_fetch)} option prices via multiquotes")
        try:
            mq_success, mq_response, mq_status = get_multiquotes(
                symbols=option_symbols_to_fetch, api_key=api_key
            )
            if not mq_success and is_broker_busy(mq_status):
                return _busy_multi_greeks(mq_response)
            if mq_success and "results" in mq_response:
                for result in mq_response["results"]:
                    sym = result.get("symbol")
                    exch = result.get("exchange") or requested_exchange.get(sym)
                    if sym and "data" in result:
                        ltp = result["data"].get("ltp")
                        if ltp:
                            option_prices[(sym, exch)] = ltp
        except Exception as e:
            logger.warning(f"Multiquotes fetch failed: {e}")

    # Step 4: Calculate Greeks for each symbol using fetched prices
    for idx, sym_req in enumerate(symbols):
        symbol = sym_req.get("symbol")
        exchange = sym_req.get("exchange")
        batch_key = idx

        # Skip if already failed during parsing
        if batch_key not in parsed_symbols:
            continue

        # Forward price: synthetic future for index weeklies, else spot.
        # Falls back to spot if the synthetic future could not be computed.
        spot_key = symbol_to_spot_key.get(batch_key)
        spot_price = symbol_forward.get(batch_key) or (
            spot_keys.get(spot_key) if spot_key else None
        )
        if not spot_price:
            failed_count += 1
            results[idx] = {
                "status": "error",
                "symbol": symbol,
                "exchange": exchange,
                "message": f"Failed to fetch underlying price for {spot_key[0] if spot_key else 'unknown'}",
            }
            continue

        # Get option price
        option_price = option_prices.get((symbol, exchange))
        if not option_price:
            failed_count += 1
            results[idx] = {
                "status": "error",
                "symbol": symbol,
                "exchange": exchange,
                "message": "Option LTP not available",
            }
            continue

        # Calculate Greeks (pure math, no API calls)
        try:
            calc_success, calc_response, calc_status = calculate_greeks(
                option_symbol=symbol,
                exchange=exchange,
                spot_price=spot_price,
                option_price=option_price,
                interest_rate=interest_rate,
                expiry_time=expiry_time,
                api_key=api_key,
            )
            if calc_success:
                success_count += 1
            else:
                if _is_expired_option_response(calc_response):
                    base_symbol, expiry, strike, opt_type = parsed_symbols[batch_key]
                    calc_response = _expired_option_greeks_response(
                        option_symbol=symbol,
                        exchange=exchange,
                        base_symbol=base_symbol,
                        expiry=expiry,
                        strike=strike,
                        opt_type=opt_type,
                        spot_price=spot_price,
                        option_price=option_price,
                        interest_rate=interest_rate,
                    )
                    success_count += 1
                else:
                    failed_count += 1
                    calc_response.setdefault("symbol", symbol)
                    calc_response.setdefault("exchange", exchange)
            results[idx] = calc_response
        except Exception as e:
            logger.exception(f"Error calculating Greeks for {symbol}: {e}")
            failed_count += 1
            results[idx] = {
                "status": "error",
                "symbol": symbol,
                "exchange": exchange,
                "message": str(e),
            }

    response = {
        "status": "success" if failed_count == 0 else "partial" if success_count > 0 else "error",
        "data": results,
        "summary": {"total": len(symbols), "success": success_count, "failed": failed_count},
    }
    if failed_count > 0:
        messages = []
        for result in results:
            if result.get("status") == "error" and result.get("message"):
                message = result["message"]
                if message not in messages:
                    messages.append(message)
        if messages:
            if response["status"] == "error":
                response["message"] = (
                    f"All option Greeks calculations failed: {'; '.join(messages[:3])}"
                )
            else:
                response["message"] = (
                    f"{failed_count} option Greeks calculation(s) failed: {'; '.join(messages[:3])}"
                )

    logger.info(f"Multi Greeks completed: {success_count}/{len(symbols)} successful")

    # Return False only when ALL operations fail (status='error')
    # Return True for 'success' or 'partial' (at least some succeeded)
    is_success = response["status"] != "error"
    return is_success, response, 200
