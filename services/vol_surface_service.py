"""
Volatility Surface Service
Computes a 3D implied volatility surface across strikes and expiries
at the current instant using live option chain quotes + Black-76 IV calculation.
Each expiry is priced off its own forward, the one its ATM call and put imply.

Uses OTM convention: CE IV for strikes >= ATM, PE IV for strikes < ATM, where ATM
is each expiry's own, found from that expiry's reference price.
"""

from typing import Any

from database.token_db_enhanced import fno_search_symbols
from services.option_chain_service import _checked_forward_from_chain
from services.option_greeks_service import (
    calculate_greeks,
    get_expiry_datetime,
    parse_option_symbol,
)
from services.option_symbol_service import (
    NO_SPOT_EXCHANGES,
    construct_crypto_option_symbol,
    construct_option_symbol,
    find_atm_strike_from_actual,
    get_available_strikes,
    get_option_exchange,
    no_underlying_future_message,
    resolve_underlying_quote,
)
from services.parity_forward import STRIKES_EACH_SIDE
from services.quotes_service import get_multiquotes, get_quotes
from utils.constants import CRYPTO_EXCHANGES, INSTRUMENT_PERPFUT
from utils.logging import get_logger

logger = get_logger(__name__)

# Index symbols that need NSE_INDEX/BSE_INDEX for quotes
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


def _get_quote_exchange(base_symbol: str, exchange: str) -> str:
    """Determine the exchange to use for fetching underlying quotes."""
    if base_symbol in NSE_INDEX_SYMBOLS:
        return "NSE_INDEX"
    if base_symbol in BSE_INDEX_SYMBOLS:
        return "BSE_INDEX"
    if exchange.upper() in ("NFO", "BFO"):
        return "NSE" if exchange.upper() == "NFO" else "BSE"
    # Crypto options — underlying is on the same exchange
    if exchange.upper() in CRYPTO_EXCHANGES:
        return exchange.upper()
    return exchange.upper()


def _strikes_the_forward_reads(listed: list[float], atm: float) -> list[float]:
    """The ATM strike and the listed strikes either side, whose calls and puts imply the forward."""
    at = listed.index(atm)
    return listed[max(0, at - STRIKES_EACH_SIDE) : at + STRIKES_EACH_SIDE + 1]


def _surface_leg(strike: float, atm: float) -> str:
    """The out-of-the-money leg the surface reads at a strike: the call at and above ATM, the put below."""
    return "CE" if strike >= atm else "PE"


def _left_out_note(left_out: dict[str, str]) -> str:
    """The sentence shown when the surface covers only some of the expiries asked for."""
    expiries = ", ".join(f"{expiry} ({reason})" for expiry, reason in left_out.items())
    return f"The surface leaves out {expiries}."


def get_vol_surface_data(
    underlying: str,
    exchange: str,
    expiry_dates: list[str],
    strike_count: int,
    api_key: str,
) -> tuple[bool, dict[str, Any], int]:
    """
    Compute a volatility surface across multiple expiries at the current instant.

    Args:
        underlying: Base symbol (e.g., "NIFTY")
        exchange: Exchange for quotes (e.g., "NSE_INDEX")
        expiry_dates: List of expiry dates in DDMMMYY format
        strike_count: Number of strikes above and below ATM
        api_key: OpenAlgo API key

    Returns:
        Tuple of (success, response_data, status_code)
    """
    try:
        if not expiry_dates:
            return False, {"status": "error", "message": "At least one expiry is required"}, 400

        base_symbol = underlying.upper()
        quote_exchange = _get_quote_exchange(base_symbol, exchange)
        options_exchange = get_option_exchange(quote_exchange)
        left_out: dict[str, str] = {}
        # CRYPTO: look up the canonical perpetual symbol from cache (e.g. BTC → BTCUSDFUT)
        if exchange.upper() in CRYPTO_EXCHANGES:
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
            references = dict.fromkeys(expiry_dates, (_perp[0]["symbol"], quote_exchange))
        elif exchange.upper() in NO_SPOT_EXCHANGES:
            # MCX and the currency segments have no tradable spot: each expiry is
            # priced against the future its options are written on, so two
            # expiries can have two references. Without a future the quote is
            # fetched for a symbol that does not exist and the tool renders empty.
            references = {}
            for expiry in expiry_dates:
                _resolved = resolve_underlying_quote(base_symbol, exchange.upper(), expiry=expiry)
                if _resolved is None:
                    left_out[expiry] = f"no {base_symbol} futures contract expires on or after it"
                    continue
                references[expiry] = _resolved
            if not references:
                return (
                    False,
                    {
                        "status": "error",
                        "message": no_underlying_future_message(
                            base_symbol, exchange, expiry_dates[0]
                        ),
                    },
                    404,
                )
        else:
            references = dict.fromkeys(expiry_dates, (base_symbol, quote_exchange))
        # Symbol builder: CRYPTO canonical format vs Indian FNO suffix format
        _build_sym = (
            construct_crypto_option_symbol
            if exchange.upper() in CRYPTO_EXCHANGES
            else construct_option_symbol
        )

        # Step 1: Fetch the LTP of each reference once
        reference_ltp = {}
        unpriced = []
        for reference_symbol, reference_exchange in dict.fromkeys(references.values()):
            success, quote_response, status_code = get_quotes(
                symbol=reference_symbol, exchange=reference_exchange, api_key=api_key
            )
            if not success:
                unpriced.append(
                    (
                        False,
                        {
                            "status": "error",
                            "message": f"Failed to fetch LTP for {base_symbol}: {quote_response.get('message', '')}",
                        },
                        status_code,
                    )
                )
                continue

            ltp = quote_response.get("data", {}).get("ltp")
            if not ltp:
                unpriced.append(
                    (False, {"status": "error", "message": f"No LTP for {base_symbol}"}, 500)
                )
                continue
            reference_ltp[(reference_symbol, reference_exchange)] = ltp

        if not reference_ltp:
            return unpriced[0]

        # Step 2: For each expiry, get strikes and find ATM
        expiry_strike_data = []
        for expiry in expiry_dates:
            if expiry not in references:
                continue
            underlying_ltp = reference_ltp.get(references[expiry])
            if underlying_ltp is None:
                left_out[expiry] = f"{references[expiry][0]} returned no price"
                continue

            strikes = get_available_strikes(base_symbol, expiry, "CE", options_exchange)
            if not strikes:
                logger.warning(f"No strikes found for {base_symbol} expiry {expiry}, skipping")
                continue

            atm = find_atm_strike_from_actual(underlying_ltp, strikes)
            if atm is None:
                continue

            atm_idx = strikes.index(atm)
            start = max(0, atm_idx - strike_count)
            end = min(len(strikes), atm_idx + strike_count + 1)
            selected = strikes[start:end]

            expiry_strike_data.append(
                {
                    "expiry": expiry,
                    "parity_strikes": _strikes_the_forward_reads(strikes, atm),
                    "strikes": selected,
                    "atm": atm,
                    "underlying_ltp": underlying_ltp,
                }
            )

        if not expiry_strike_data:
            return False, {"status": "error", "message": "No valid expiry data found"}, 404

        # Step 3: Use intersection of strikes for a rectangular grid
        strike_sets = [set(e["strikes"]) for e in expiry_strike_data]
        common_strikes = sorted(strike_sets[0].intersection(*strike_sets[1:]))

        if len(common_strikes) < 3:
            # Fallback: use first expiry's strikes (surface may have gaps)
            common_strikes = sorted(expiry_strike_data[0]["strikes"])

        atm_strike = expiry_strike_data[0]["atm"]
        underlying_ltp = expiry_strike_data[0]["underlying_ltp"]

        # Step 4: For each expiry, fetch option LTPs and compute IV
        surface = []  # surface[expiry_idx][strike_idx] = IV
        expiry_info = []

        for ed in expiry_strike_data:
            expiry = ed["expiry"]

            # Build symbol list for multiquotes - OTM convention
            symbols_to_fetch = []
            symbol_map = {}  # symbol -> (strike, option_type)

            for strike in common_strikes:
                opt_type = _surface_leg(strike, ed["atm"])
                sym = _build_sym(base_symbol, expiry, strike, opt_type)

                symbols_to_fetch.append({"symbol": sym, "exchange": options_exchange})
                symbol_map[sym] = (strike, opt_type)

            for strike in ed["parity_strikes"]:
                for opt_type in ("CE", "PE"):
                    sym = _build_sym(base_symbol, expiry, strike, opt_type)
                    if sym not in symbol_map:
                        symbols_to_fetch.append({"symbol": sym, "exchange": options_exchange})
                        symbol_map[sym] = (strike, opt_type)

            # Batch fetch all LTPs
            success_q, quotes_resp, _ = get_multiquotes(symbols=symbols_to_fetch, api_key=api_key)

            quotes_map = {}
            if success_q and "results" in quotes_resp:
                for result in quotes_resp["results"]:
                    sym = result.get("symbol")
                    if sym:
                        data = result.get("data", result)
                        quotes_map[sym] = data.get("ltp", 0)

            forward_price, forward_source = _checked_forward_from_chain(
                [
                    {
                        "strike": strike,
                        "ce": {
                            "ltp": quotes_map.get(_build_sym(base_symbol, expiry, strike, "CE"))
                        },
                        "pe": {
                            "ltp": quotes_map.get(_build_sym(base_symbol, expiry, strike, "PE"))
                        },
                    }
                    for strike in ed["parity_strikes"]
                ],
                ed["atm"],
                ed["underlying_ltp"],
                expiry_dt=get_expiry_datetime(expiry, options_exchange),
            )

            # Compute IV for each strike
            iv_row = []
            for strike in common_strikes:
                sym = _build_sym(base_symbol, expiry, strike, _surface_leg(strike, ed["atm"]))

                option_ltp = quotes_map.get(sym, 0)

                if not option_ltp or option_ltp <= 0:
                    iv_row.append(None)
                    continue

                try:
                    ok, greeks_resp, _ = calculate_greeks(
                        option_symbol=sym,
                        exchange=options_exchange,
                        spot_price=forward_price,
                        option_price=option_ltp,
                    )
                    if ok and greeks_resp.get("status") == "success":
                        iv_val = greeks_resp.get("implied_volatility")
                        iv_row.append(round(iv_val, 2) if iv_val and iv_val > 0 else None)
                    else:
                        iv_row.append(None)
                except Exception:
                    iv_row.append(None)

            surface.append(iv_row)

            # Compute DTE from parsed symbol
            try:
                test_sym = _build_sym(base_symbol, expiry, common_strikes[0], "CE")
                _, expiry_dt, _, _ = parse_option_symbol(test_sym, options_exchange)
                from datetime import datetime

                dte = round(max(0, (expiry_dt - datetime.now()).total_seconds() / 86400), 1)
            except Exception:
                dte = 0
            expiry_info.append(
                {
                    "date": expiry,
                    "dte": dte,
                    "forward_price": forward_price,
                    "forward_source": forward_source,
                }
            )

        response = {
            "status": "success",
            "data": {
                "underlying": base_symbol,
                "underlying_ltp": underlying_ltp,
                "atm_strike": atm_strike,
                "strikes": common_strikes,
                "expiries": expiry_info,
                "surface": surface,
            },
        }
        if left_out:
            response["message"] = _left_out_note(left_out)
        return True, response, 200

    except Exception as e:
        logger.exception(f"Error computing vol surface: {e}")
        return False, {"status": "error", "message": str(e)}, 500
