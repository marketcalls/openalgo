"""
IV Chart Service
Calculates intraday Implied Volatility time series for option symbols.

Uses historical OHLCV candle data and Black-76 model to compute IV at each
candle's close price, off the forward that candle's own call and put imply.
Returns IV time series suitable for charting.
"""

from bisect import bisect_left
from datetime import date, datetime, timedelta
from statistics import median

import pandas as pd
import pytz

from database.token_db_enhanced import fno_search_symbols
from services.history_service import get_history
from services.option_greeks_service import (
    DEFAULT_INTEREST_RATES,
    at_or_above_no_arbitrage_bound,
    black76_implied_volatility,
    iv_too_high_for_time_left,
    parse_option_symbol,
    theoretical_delta,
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
from services.parity_forward import ATM_PAIR, UNDERLYING, checked_forward
from services.quotes_service import get_quotes
from services.strategy_chart_service import (
    _cap_last_n_trading_dates,
    _resolve_trading_window,
)
from utils.constants import CRYPTO_EXCHANGES, INSTRUMENT_PERPFUT
from utils.logging import get_logger

# opengreeks is lazy-loaded inside _calculate_iv_series() and get_iv_chart_data().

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

# forward_source of a candle priced at a ratio taken from other candles' pairs.
CARRIED_RATIO = "carried_ratio"
# A carried ratio is the median of this many pairs, so one pair that the
# underlying vouches for but that is still off cannot set it.
PAIRS_IN_A_CARRIED_RATIO = 5
# A session carries its own ratio once this many of its candles gave one: with
# fewer, one pair that is off would set the ratio of every other candle in it.
PAIRS_FOR_A_SESSION_RATIO = 3


def calculate_time_to_expiry_at(candle_time, expiry):
    """
    Calculate time to expiry in years from a specific candle timestamp.

    Unlike calculate_time_to_expiry() which uses datetime.now(), this
    calculates relative to an arbitrary historical timestamp for IV
    computation on past candles.

    Args:
        candle_time: datetime of the candle (naive, treated as IST)
        expiry: datetime of option expiry (naive, IST)

    Returns:
        Tuple of (time_in_years, time_in_days): the time left to the expiry
        cut-off, or (0.0, 0.0) at and after it.
    """
    if expiry <= candle_time:
        return 0.0, 0.0

    time_delta = expiry - candle_time
    days_to_expiry = time_delta.total_seconds() / (60 * 60 * 24)
    years_to_expiry = days_to_expiry / 365.0

    return years_to_expiry, days_to_expiry


def _get_quote_exchange(base_symbol, underlying_exchange):
    """Determine the exchange to use for fetching underlying quotes."""
    if base_symbol in NSE_INDEX_SYMBOLS:
        return "NSE_INDEX"
    if base_symbol in BSE_INDEX_SYMBOLS:
        return "BSE_INDEX"
    if underlying_exchange.upper() in ("NFO", "BFO"):
        return "NSE" if underlying_exchange.upper() == "NFO" else "BSE"
    # Crypto options — underlying is on the same exchange
    if underlying_exchange.upper() in CRYPTO_EXCHANGES:
        return underlying_exchange.upper()
    return underlying_exchange.upper()


def _convert_timestamp_to_ist(df):
    """
    Convert timestamp column in a history DataFrame to IST datetime index.
    Returns the dataframe with 'datetime' index in IST, or None on failure.
    """
    ist = pytz.timezone("Asia/Kolkata")

    try:
        if "timestamp" not in df.columns:
            logger.warning("No timestamp field found in history data")
            return None

        # Try as Unix timestamp (seconds)
        try:
            df["datetime"] = pd.to_datetime(df["timestamp"], unit="s", utc=True)
            df["datetime"] = df["datetime"].dt.tz_convert(ist)
        except Exception:
            # Try as milliseconds
            try:
                df["datetime"] = pd.to_datetime(df["timestamp"], unit="ms", utc=True)
                df["datetime"] = df["datetime"].dt.tz_convert(ist)
            except Exception:
                # Try as string datetime
                df["datetime"] = pd.to_datetime(df["timestamp"])
                if df["datetime"].dt.tz is None:
                    df["datetime"] = df["datetime"].dt.tz_localize("UTC").dt.tz_convert(ist)
                else:
                    df["datetime"] = df["datetime"].dt.tz_convert(ist)

        df.set_index("datetime", inplace=True)
        df = df.sort_index()
        return df
    except Exception as e:
        logger.warning(f"Error converting timestamps: {e}")
        return None


def get_iv_chart_data(
    underlying,
    exchange,
    expiry_date,
    interval,
    api_key,
    days=1,
):
    """
    Calculate intraday IV time series for ATM CE and PE options.

    Args:
        underlying: Underlying symbol (e.g., "NIFTY", "BANKNIFTY")
        exchange: Underlying exchange (e.g., "NSE_INDEX", "BSE_INDEX")
        expiry_date: Expiry in DDMMMYY format (e.g., "06FEB26")
        interval: Candle interval (e.g., "5m", "1m", "15m")
        api_key: OpenAlgo API key
        days: Number of days of history to load (default 1)

    Returns:
        Tuple of (success, response_dict, status_code)
    """
    try:
        from opengreeks.black76 import implied_volatility as black_iv  # noqa: F401
    except ImportError:
        return (
            False,
            {
                "status": "error",
                "message": "opengreeks library required for IV calculation. Install with: pip install opengreeks",
            },
            500,
        )

    try:
        ist = pytz.timezone("Asia/Kolkata")
        # Generous calendar window; the returned IV series is post-filtered
        # to the last N distinct trading dates that actually have data.
        start_date_str, end_date_str = _resolve_trading_window(days, ist)

        # Step 1: Determine quote exchange and options exchange
        base_symbol = underlying.upper()
        quote_exchange = _get_quote_exchange(base_symbol, exchange)
        options_exchange = get_option_exchange(quote_exchange)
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
            underlying_quote_symbol = _perp[0]["symbol"]
        elif exchange.upper() in NO_SPOT_EXCHANGES:
            # MCX and the currency segments have no tradable spot: the future
            # this expiry's options are written on is the pricing reference.
            # Without this the quote is fetched for a symbol that does not
            # exist and the tool renders empty.
            _resolved = resolve_underlying_quote(base_symbol, exchange.upper(), expiry=expiry_date)
            if _resolved is None:
                return (
                    False,
                    {
                        "status": "error",
                        "message": no_underlying_future_message(base_symbol, exchange, expiry_date),
                    },
                    404,
                )
            underlying_quote_symbol, quote_exchange = _resolved
        else:
            underlying_quote_symbol = base_symbol

        # Step 2: Get underlying LTP to resolve ATM strike
        success, quote_response, status_code = get_quotes(
            symbol=underlying_quote_symbol,
            exchange=quote_exchange,
            api_key=api_key,
        )
        if not success:
            return (
                False,
                {
                    "status": "error",
                    "message": f"Failed to fetch underlying quote: {quote_response.get('message', 'Unknown error')}",
                },
                status_code,
            )

        underlying_ltp = quote_response.get("data", {}).get("ltp", 0)
        if not underlying_ltp:
            return False, {"status": "error", "message": "Could not get underlying LTP"}, 400

        # Step 3: Resolve ATM CE and PE symbols
        available_strikes = get_available_strikes(
            base_symbol, expiry_date.upper(), "CE", options_exchange
        )
        if not available_strikes:
            return (
                False,
                {
                    "status": "error",
                    "message": f"No strikes found for {base_symbol} {expiry_date} on {options_exchange}",
                },
                404,
            )

        atm_strike = find_atm_strike_from_actual(underlying_ltp, available_strikes)
        if atm_strike is None:
            return False, {"status": "error", "message": "Could not determine ATM strike"}, 400

        _build_sym = (
            construct_crypto_option_symbol
            if exchange.upper() in CRYPTO_EXCHANGES
            else construct_option_symbol
        )
        ce_symbol = _build_sym(base_symbol, expiry_date.upper(), atm_strike, "CE")
        pe_symbol = _build_sym(base_symbol, expiry_date.upper(), atm_strike, "PE")

        # Step 4: Parse option symbols to get expiry datetime
        _, expiry_dt, strike, _ = parse_option_symbol(ce_symbol, options_exchange)

        # Step 5: Get interest rate
        interest_rate_pct = DEFAULT_INTEREST_RATES.get(options_exchange, 0)
        interest_rate_decimal = interest_rate_pct / 100.0

        # Step 6: Fetch intraday history for underlying and both option symbols
        # Underlying history - use the underlying exchange for index symbols
        underlying_history_exchange = quote_exchange
        # For index symbols like NIFTY on NSE_INDEX, the history service needs the right exchange
        success_u, resp_u, _ = get_history(
            symbol=underlying_quote_symbol,
            exchange=underlying_history_exchange,
            interval=interval,
            start_date=start_date_str,
            end_date=end_date_str,
            api_key=api_key,
        )

        success_ce, resp_ce, _ = get_history(
            symbol=ce_symbol,
            exchange=options_exchange,
            interval=interval,
            start_date=start_date_str,
            end_date=end_date_str,
            api_key=api_key,
        )

        success_pe, resp_pe, _ = get_history(
            symbol=pe_symbol,
            exchange=options_exchange,
            interval=interval,
            start_date=start_date_str,
            end_date=end_date_str,
            api_key=api_key,
        )

        if not success_u:
            return (
                False,
                {
                    "status": "error",
                    "message": f"Failed to fetch underlying history: {resp_u.get('message', 'Unknown error')}",
                },
                400,
            )

        # Step 7: Convert to DataFrames and align timestamps
        df_underlying = pd.DataFrame(resp_u.get("data", []))
        df_ce = pd.DataFrame(resp_ce.get("data", [])) if success_ce else pd.DataFrame()
        df_pe = pd.DataFrame(resp_pe.get("data", [])) if success_pe else pd.DataFrame()

        if df_underlying.empty:
            return (
                False,
                {"status": "error", "message": "No underlying history data available for today"},
                404,
            )

        # Convert timestamps to IST
        df_underlying = _convert_timestamp_to_ist(df_underlying)
        if df_underlying is None:
            return (
                False,
                {"status": "error", "message": "Failed to parse underlying timestamps"},
                500,
            )

        series_results = []

        # Step 8: Calculate IV for CE and PE
        df_ce = None if df_ce.empty else _convert_timestamp_to_ist(df_ce)
        df_pe = None if df_pe.empty else _convert_timestamp_to_ist(df_pe)
        forwards = _forwards_by_candle(df_ce, df_pe, df_underlying, strike, expiry_dt)
        for option_type, symbol, df_option in (("CE", ce_symbol, df_ce), ("PE", pe_symbol, df_pe)):
            if df_option is None:
                continue
            series_results.append(
                {
                    "symbol": symbol,
                    "option_type": option_type,
                    "strike": strike,
                    "iv_data": _calculate_iv_series(
                        df_option=df_option,
                        df_underlying=df_underlying,
                        strike=strike,
                        expiry_dt=expiry_dt,
                        flag="c" if option_type == "CE" else "p",
                        interest_rate=interest_rate_decimal,
                        forwards=forwards,
                    ),
                }
            )

        if not series_results:
            return (
                False,
                {"status": "error", "message": "No option history data available for today"},
                404,
            )

        # Trim each leg's iv_data to the last N distinct trading dates with
        # data. Using the same helper as strategy-chart / straddle keeps the
        # "last 3 days = last 3 trading days with data" behaviour consistent
        # across every /tools page.
        for entry in series_results:
            if "iv_data" in entry and isinstance(entry["iv_data"], list):
                entry["iv_data"] = _cap_last_n_trading_dates(entry["iv_data"], days, ist)

        return (
            True,
            {
                "status": "success",
                "data": {
                    "underlying": base_symbol,
                    "underlying_ltp": underlying_ltp,
                    "atm_strike": atm_strike,
                    "ce_symbol": ce_symbol,
                    "pe_symbol": pe_symbol,
                    "interval": interval,
                    "series": series_results,
                },
            },
            200,
        )

    except Exception as e:
        logger.exception(f"Error calculating IV chart data: {e}")
        return False, {"status": "error", "message": str(e)}, 500


def _traded(candle: pd.Series) -> bool:
    """
    Whether an option's candle holds a trade.

    A broker that sends a candle for an interval without one repeats the last
    price with no volume.
    """
    return float(candle["close"]) > 0 and float(candle.get("volume") or 0) > 0


def _pair_ratios(
    df_ce: pd.DataFrame | None,
    df_pe: pd.DataFrame | None,
    closes: pd.Series,
    strike: float,
    expiry_dt: datetime,
) -> dict[pd.Timestamp, float]:
    """
    Forward-to-underlying ratio of every candle that gives its own forward.

    That is a candle in which the call and the put both traded, whose pair's
    forward, strike + call - put, the underlying's close vouches for by the
    option chain's allowance.
    """
    ratios: dict[pd.Timestamp, float] = {}
    if df_ce is None or df_pe is None:
        return ratios
    for ts in df_ce.index.intersection(df_pe.index).intersection(closes.index):
        ce_candle, pe_candle = df_ce.loc[ts], df_pe.loc[ts]
        if not (_traded(ce_candle) and _traded(pe_candle)):
            continue
        years_to_expiry, _ = calculate_time_to_expiry_at(ts.replace(tzinfo=None), expiry_dt)
        pair = {
            "strike": strike,
            "ce": {"ltp": float(ce_candle["close"])},
            "pe": {"ltp": float(pe_candle["close"])},
        }
        checked = checked_forward([pair], strike, closes[ts], years_to_expiry)
        if checked is not None and checked.source == ATM_PAIR:
            ratios[ts] = checked.price / closes[ts]
    return ratios


def _median_near(ratios: list[float], position: int) -> float:
    """
    Median of the PAIRS_IN_A_CARRIED_RATIO ratios nearest a position in a
    session's time-ordered ratios: the last ones before it, topped up with the
    first ones after it when fewer came before.
    """
    start = max(0, position - PAIRS_IN_A_CARRIED_RATIO)
    return median(ratios[start : start + PAIRS_IN_A_CARRIED_RATIO])


def _forwards_by_candle(
    df_ce: pd.DataFrame | None,
    df_pe: pd.DataFrame | None,
    df_underlying: pd.DataFrame,
    strike: float,
    expiry_dt: datetime,
) -> pd.DataFrame:
    """
    The Black-76 forward of every underlying candle, and where it came from.

    A candle that gives its own forward (see _pair_ratios) is priced off it:
    ATM_PAIR. Any other candle takes the underlying's close at the median
    forward-to-underlying ratio of the nearest candles of its own session that
    gave one, the ones before it first: CARRIED_RATIO. A session in which fewer
    than PAIRS_FOR_A_SESSION_RATIO candles gave one takes the ratio of the last
    ones of the nearest earlier session that has that many, or of the first ones
    of the nearest later one. With no such session in the chart the forward is
    the underlying's close: UNDERLYING. On daily candles every session is one
    candle, so a day without its own pair reads off the underlying.

    Args:
        df_ce: DataFrame with the call's OHLCV (datetime index in IST), or None
        df_pe: DataFrame with the put's OHLCV (datetime index in IST), or None
        df_underlying: DataFrame with underlying OHLCV (datetime index in IST)
        strike: Strike price of both legs
        expiry_dt: Expiry datetime (naive, IST)

    Returns:
        DataFrame on the underlying's index with the forward ("price") and its
        "source"
    """
    closes = df_underlying["close"].astype(float)
    ratios = _pair_ratios(df_ce, df_pe, closes, strike, expiry_dt)
    pair_times: dict[date, list[pd.Timestamp]] = {ts.date(): [] for ts in closes.index}
    for ts in sorted(ratios):
        pair_times[ts.date()].append(ts)
    session_ratios = {day: [ratios[ts] for ts in times] for day, times in pair_times.items()}
    sessions = sorted(pair_times)
    own_ratio = {day for day in sessions if len(pair_times[day]) >= PAIRS_FOR_A_SESSION_RATIO}

    def borrowed_ratio(day: date) -> float | None:
        earlier = [other for other in sessions if other < day and other in own_ratio]
        if earlier:
            last = session_ratios[earlier[-1]]
            return _median_near(last, len(last))
        later = [other for other in sessions if other > day and other in own_ratio]
        if later:
            return _median_near(session_ratios[later[0]], 0)
        return None

    borrowed = {day: borrowed_ratio(day) for day in sessions if day not in own_ratio}
    prices: list[float] = []
    sources: list[str] = []
    for ts, close in closes.items():
        day = ts.date()
        if ts in ratios:
            ratio, source = ratios[ts], ATM_PAIR
        elif day in own_ratio:
            position = bisect_left(pair_times[day], ts)
            ratio, source = _median_near(session_ratios[day], position), CARRIED_RATIO
        elif (carried := borrowed[day]) is not None:
            ratio, source = carried, CARRIED_RATIO
        else:
            ratio, source = 1.0, UNDERLYING
        prices.append(close * ratio)
        sources.append(source)
    return pd.DataFrame({"price": prices, "source": sources}, index=closes.index)


def _candle_iv_and_greeks(
    option_close: float,
    forward: float,
    strike: float,
    years_to_expiry: float,
    interest_rate: float,
    flag: str,
) -> dict[str, float | None]:
    """
    IV in percent and Greeks of one candle, each None where it cannot be solved.

    A price at or above the no-arbitrage bound, or whose IV is more than the
    time left can carry (iv_too_high_for_time_left), has IV None and the Greeks
    of a leg worth its intrinsic value, as in the Greeks API.
    """
    from opengreeks import black76

    unsolved: dict[str, float | None] = {
        "iv": None,
        "delta": None,
        "gamma": None,
        "theta": None,
        "vega": None,
    }
    if not (years_to_expiry > 0 and option_close > 0 and forward > 0):
        return unsolved
    intrinsic_only: dict[str, float | None] = {
        "iv": None,
        "delta": theoretical_delta(flag, forward, strike),
        "gamma": 0.0,
        "theta": 0.0,
        "vega": 0.0,
    }
    if at_or_above_no_arbitrage_bound(
        option_close, forward, strike, interest_rate, years_to_expiry, flag
    ):
        return intrinsic_only
    try:
        sigma = black76_implied_volatility(
            option_close, forward, strike, interest_rate, years_to_expiry, flag
        )
    except Exception:
        # No time value, or the solver did not converge.
        return unsolved
    if iv_too_high_for_time_left(sigma, years_to_expiry):
        return intrinsic_only
    solved = {**unsolved, "iv": round(sigma * 100.0, 2)}
    if sigma <= 0:
        return solved
    args = (flag, forward, strike, years_to_expiry, interest_rate, sigma)
    try:
        return {
            **solved,
            "delta": round(black76.delta(*args), 4),
            "gamma": round(black76.gamma(*args), 6),
            "theta": round(black76.theta(*args), 4),
            "vega": round(black76.vega(*args), 4),
        }
    except Exception:
        return solved


def _calculate_iv_series(
    df_option, df_underlying, strike, expiry_dt, flag, interest_rate, forwards
):
    """
    Calculate IV at each candle timestamp by aligning option and underlying data.

    Args:
        df_option: DataFrame with option OHLCV (datetime index in IST)
        df_underlying: DataFrame with underlying OHLCV (datetime index in IST)
        strike: Option strike price
        expiry_dt: Expiry datetime (naive, IST)
        flag: "c" for call, "p" for put
        interest_rate: Decimal interest rate (e.g., 0.0 for 0%)
        forwards: The Black-76 forward of each underlying candle and its
            source, from _forwards_by_candle

    Returns:
        List of dicts with time (unix seconds), iv, the Greeks, option_price,
        underlying_price, forward_price and forward_source
    """
    iv_data = []

    # Align on common timestamps using inner join
    common_index = df_option.index.intersection(df_underlying.index)

    for ts in common_index:
        option_close = float(df_option.loc[ts, "close"])
        underlying_close = float(df_underlying.loc[ts, "close"])

        # Calculate time to expiry from this candle's timestamp
        # Remove timezone info for comparison with naive expiry_dt
        candle_time_naive = ts.replace(tzinfo=None)
        years_to_expiry, _ = calculate_time_to_expiry_at(candle_time_naive, expiry_dt)

        forward = float(forwards.at[ts, "price"])
        iv_data.append(
            {
                "time": int(ts.timestamp()),
                **_candle_iv_and_greeks(
                    option_close, forward, strike, years_to_expiry, interest_rate, flag
                ),
                "option_price": option_close,
                "underlying_price": underlying_close,
                "forward_price": round(forward, 4),
                "forward_source": forwards.at[ts, "source"],
            }
        )

    return iv_data


def get_default_symbols(underlying, exchange, expiry_date, api_key):
    """
    Get ATM CE and PE symbol names for display.

    Args:
        underlying: Underlying symbol (e.g., "NIFTY")
        exchange: Exchange (e.g., "NSE_INDEX")
        expiry_date: Expiry in DDMMMYY format
        api_key: OpenAlgo API key

    Returns:
        Tuple of (success, response_dict, status_code)
    """
    try:
        base_symbol = underlying.upper()
        quote_exchange = _get_quote_exchange(base_symbol, exchange)
        options_exchange = get_option_exchange(quote_exchange)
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
            underlying_quote_symbol = _perp[0]["symbol"]
        elif exchange.upper() in NO_SPOT_EXCHANGES:
            # MCX and the currency segments have no tradable spot: the future
            # this expiry's options are written on is the pricing reference.
            # Without this the quote is fetched for a symbol that does not
            # exist and the tool renders empty.
            _resolved = resolve_underlying_quote(base_symbol, exchange.upper(), expiry=expiry_date)
            if _resolved is None:
                return (
                    False,
                    {
                        "status": "error",
                        "message": no_underlying_future_message(base_symbol, exchange, expiry_date),
                    },
                    404,
                )
            underlying_quote_symbol, quote_exchange = _resolved
        else:
            underlying_quote_symbol = base_symbol
        _build_sym = (
            construct_crypto_option_symbol
            if exchange.upper() in CRYPTO_EXCHANGES
            else construct_option_symbol
        )

        # Get underlying LTP
        success, quote_response, status_code = get_quotes(
            symbol=underlying_quote_symbol,
            exchange=quote_exchange,
            api_key=api_key,
        )
        if not success:
            return (
                False,
                {"status": "error", "message": "Failed to fetch underlying quote"},
                status_code,
            )

        underlying_ltp = quote_response.get("data", {}).get("ltp", 0)
        if not underlying_ltp:
            return False, {"status": "error", "message": "Could not get underlying LTP"}, 400

        # Resolve ATM
        available_strikes = get_available_strikes(
            base_symbol, expiry_date.upper(), "CE", options_exchange
        )
        if not available_strikes:
            return (
                False,
                {"status": "error", "message": f"No strikes found for {base_symbol} {expiry_date}"},
                404,
            )

        atm_strike = find_atm_strike_from_actual(underlying_ltp, available_strikes)
        if atm_strike is None:
            return False, {"status": "error", "message": "Could not determine ATM strike"}, 400

        ce_symbol = _build_sym(base_symbol, expiry_date.upper(), atm_strike, "CE")
        pe_symbol = _build_sym(base_symbol, expiry_date.upper(), atm_strike, "PE")

        return (
            True,
            {
                "status": "success",
                "data": {
                    "ce_symbol": ce_symbol,
                    "pe_symbol": pe_symbol,
                    "atm_strike": atm_strike,
                    "exchange": options_exchange,
                    "underlying_ltp": underlying_ltp,
                },
            },
            200,
        )

    except Exception as e:
        logger.exception(f"Error getting default symbols: {e}")
        return False, {"status": "error", "message": str(e)}, 500
