"""
Synthetic Future Service

This service calculates synthetic futures price using ATM options.

A synthetic future is created by combining:
- Long Call + Short Put at the same strike (synthetic long future)

Formula:
Synthetic Future Price = Strike Price + Call Premium - Put Premium

The basis (difference from spot) indicates the cost of carry.

Every Greek of the expiry is priced off this number, so the ATM pair is checked
before it is returned, and replaced only when the strikes around it show it is
wrong: see services/parity_forward.py.
"""

from typing import Any

from services.option_greeks_service import calculate_time_to_expiry, get_expiry_datetime
from services.option_symbol_service import (
    construct_option_symbol,
    get_available_strikes,
    get_option_symbol,
)
from services.parity_forward import ATM_PAIR, STRIKES_EACH_SIDE, checked_forward
from services.quotes_service import get_multiquotes
from utils.logging import get_logger

logger = get_logger(__name__)


def _pair(strike: float, call_ltp: float | None, put_ltp: float | None) -> dict[str, Any]:
    return {"strike": strike, "ce": {"ltp": call_ltp}, "pe": {"ltp": put_ltp}}


def _years_to_expiry(expiry_date: str, options_exchange: str) -> float:
    try:
        return calculate_time_to_expiry(get_expiry_datetime(expiry_date, options_exchange))[0]
    except ValueError:
        return 0.0


def _pairs_around_atm(
    underlying: str, expiry_date: str, atm_strike: float, options_exchange: str, api_key: str
) -> list[dict[str, Any]]:
    """
    Quote the call and put at the two strikes either side of the ATM strike.

    Returns no pairs when the quotes cannot be had: the ATM pair then stands
    as it is, since a failed read is no evidence against it.
    """
    strikes = get_available_strikes(underlying, expiry_date, "CE", options_exchange)
    if atm_strike not in strikes:
        return []
    at = strikes.index(atm_strike)
    around = strikes[max(0, at - STRIKES_EACH_SIDE) : at] + strikes[at + 1 :][:STRIKES_EACH_SIDE]
    if not around:
        return []

    legs = {
        (strike, kind): construct_option_symbol(underlying, expiry_date, strike, kind)
        for strike in around
        for kind in ("CE", "PE")
    }
    success, quotes_response, _ = get_multiquotes(
        symbols=[{"symbol": symbol, "exchange": options_exchange} for symbol in legs.values()],
        api_key=api_key,
    )
    if not success:
        logger.warning(
            f"No quotes for the strikes around {atm_strike}, so the ATM pair of {underlying} "
            f"{expiry_date} stays unconfirmed: {quotes_response.get('message')}"
        )
        return []

    ltps = {
        result.get("symbol"): (result.get("data") or {}).get("ltp")
        for result in quotes_response.get("results", [])
    }
    return [
        _pair(strike, ltps.get(legs[strike, "CE"]), ltps.get(legs[strike, "PE"]))
        for strike in around
    ]


def calculate_synthetic_future(
    underlying: str, exchange: str, expiry_date: str, api_key: str
) -> tuple[bool, dict[str, Any], int]:
    """
    Calculate synthetic future price using ATM Call and Put options.

    Args:
        underlying: Underlying symbol (e.g., "NIFTY", "BANKNIFTY")
        exchange: Exchange (e.g., "NSE_INDEX", "NSE")
        expiry_date: Expiry date in DDMMMYY format (e.g., "28OCT25")
        api_key: OpenAlgo API key

    Returns:
        Tuple of (success, response_data, status_code)

    Response includes:
        - underlying: Underlying symbol
        - underlying_ltp: Current LTP of underlying
        - expiry: Expiry date
        - atm_strike: ATM strike price
        - synthetic_future_price: Calculated synthetic future price
        - forward_source: Where that price came from, a source of services/parity_forward.py
    """
    try:
        logger.info(f"Calculating synthetic future for {underlying} expiring {expiry_date}")

        # Step 1: Get ATM Call option symbol
        success_call, call_response, status_code = get_option_symbol(
            underlying=underlying,
            exchange=exchange,
            expiry_date=expiry_date,
            strike_int=None,  # Use actual strikes from database
            offset="ATM",
            option_type="CE",
            api_key=api_key,
        )

        if not success_call:
            logger.error(f"Failed to get ATM Call symbol: {call_response.get('message')}")
            return False, call_response, status_code

        call_symbol = call_response["symbol"]
        call_exchange = call_response["exchange"]
        underlying_ltp = call_response["underlying_ltp"]
        atm_strike = None

        # Extract ATM strike from the call symbol
        # For NIFTY28OCT2526000CE, we need to extract 26000
        # Format: [BASE][DDMMMYY][STRIKE][CE/PE]
        try:
            # Remove base symbol and date from the beginning
            base_symbol = underlying.upper()
            expiry_str = expiry_date.upper()
            temp = call_symbol.replace(base_symbol, "", 1).replace(expiry_str, "", 1)
            # Remove CE from the end
            strike_str = temp.replace("CE", "").replace("PE", "")
            atm_strike = float(strike_str)
            logger.info(f"Extracted ATM strike: {atm_strike}")
        except Exception as e:
            logger.exception(f"Failed to extract strike from {call_symbol}: {e}")
            return (
                False,
                {
                    "status": "error",
                    "message": f"Failed to parse strike from option symbol: {call_symbol}",
                },
                500,
            )

        # Step 2: Get ATM Put option symbol (reuse underlying_ltp to avoid redundant quote)
        success_put, put_response, status_code = get_option_symbol(
            underlying=underlying,
            exchange=exchange,
            expiry_date=expiry_date,
            strike_int=None,  # Use actual strikes from database
            offset="ATM",
            option_type="PE",
            api_key=api_key,
            underlying_ltp=underlying_ltp,
        )

        if not success_put:
            logger.error(f"Failed to get ATM Put symbol: {put_response.get('message')}")
            return False, put_response, status_code

        put_symbol = put_response.get("symbol")
        put_exchange = put_response.get("exchange")

        # Step 3: Get Call and Put LTPs in a single multiquotes request
        symbols = [
            {"symbol": call_symbol, "exchange": call_exchange},
            {"symbol": put_symbol, "exchange": put_exchange},
        ]
        success_quotes, quotes_response, status_code = get_multiquotes(
            symbols=symbols, api_key=api_key
        )

        if not success_quotes:
            logger.error(f"Failed to get option quotes: {quotes_response.get('message')}")
            return False, quotes_response, status_code

        # Extract LTPs from multiquotes response
        call_ltp = None
        put_ltp = None
        for result in quotes_response.get("results", []):
            if result.get("symbol") == call_symbol:
                call_ltp = result.get("data", {}).get("ltp")
            elif result.get("symbol") == put_symbol:
                put_ltp = result.get("data", {}).get("ltp")

        if call_ltp is None:
            return (
                False,
                {
                    "status": "error",
                    "message": f"Could not fetch LTP for Call option: {call_symbol}",
                },
                500,
            )

        if put_ltp is None:
            return (
                False,
                {"status": "error", "message": f"Could not fetch LTP for Put option: {put_symbol}"},
                500,
            )

        # Step 5: Calculate Synthetic Future Price
        # Formula: Strike + Call Premium - Put Premium
        atm_pair = _pair(atm_strike, call_ltp, put_ltp)
        years_to_expiry = _years_to_expiry(expiry_date, call_exchange)
        checked = checked_forward([atm_pair], atm_strike, underlying_ltp, years_to_expiry)
        if checked is None or checked.source != ATM_PAIR:
            # Unpriced, or away from the underlying: a far expiry's carry,
            # another contract month's future or a bad quote. The strikes around
            # the ATM pair are quoted only now, so a pair that agrees with the
            # underlying costs no extra broker call.
            around = _pairs_around_atm(
                underlying.upper(), expiry_date.upper(), atm_strike, call_exchange, api_key
            )
            checked = checked_forward(
                [atm_pair, *around], atm_strike, underlying_ltp, years_to_expiry
            )
        if checked is None:
            return (
                False,
                {
                    "status": "error",
                    "message": (
                        f"The ATM call or put of {underlying} {expiry_date} has no traded "
                        "price and the strikes around it give no forward the underlying "
                        "price supports, so its synthetic future cannot be worked out. Use "
                        "the listed future's price for this expiry."
                    ),
                    "underlying_ltp": underlying_ltp,
                },
                404,
            )
        synthetic_future_price = checked.price

        # Step 6: Calculate Basis (Cost of Carry)
        # Basis = Synthetic Future Price - Spot Price
        basis = synthetic_future_price - underlying_ltp

        logger.info(
            f"Synthetic Future calculated: Strike={atm_strike}, "
            f"Call={call_ltp}, Put={put_ltp}, "
            f"Synthetic={synthetic_future_price:.2f}, Basis={basis:.2f}"
        )

        # Step 7: Return response
        return (
            True,
            {
                "status": "success",
                "underlying": underlying,
                "underlying_ltp": underlying_ltp,
                "expiry": expiry_date,
                "atm_strike": atm_strike,
                "synthetic_future_price": round(synthetic_future_price, 2),
                "forward_source": checked.source,
            },
            200,
        )

    except Exception as e:
        logger.exception(f"Error calculating synthetic future: {e}")
        return (
            False,
            {
                "status": "error",
                "message": f"An error occurred while calculating synthetic future: {str(e)}",
            },
            500,
        )
