import json
import os
import threading
import time
import urllib.parse
from datetime import datetime, timedelta

import httpx
import jwt
import pandas as pd

from broker.dhan.api.baseurl import get_url
from broker.dhan.mapping.transform_data import map_exchange_type
from database.token_db import get_br_symbol, get_oa_symbol, get_token
from utils.broker_backpressure import BrokerBusyError, check_queue_wait
from utils.httpx_client import get_httpx_client
from utils.logging import get_logger

logger = get_logger(__name__)

# Index exchanges share the session of their cash exchange.
_SESSION_EXCHANGE = {"NSE_INDEX": "NSE", "BSE_INDEX": "BSE", "MCX_INDEX": "MCX"}

# Listed under an exchange whose calendar is not theirs. GIFT NIFTY (NSE IFSC)
# trades about 06:30 to 02:45, so NSE's 15:30 close would cut real bars.
_OWN_HOURS = {("NSE_INDEX", "GIFTNIFTY")}


def _drop_bars_after_close(df: pd.DataFrame, symbol: str, exchange: str) -> pd.DataFrame:
    """Drop intraday bars that start at or after the session close of their day.

    After the close, Dhan's /v2/charts/intraday appends one flat, zero-volume
    bar stamped at the request time to NSE and BSE index series (SENSEX 15m:
    15:15, then 16:00). No session contains it, so the /charts chart's
    resampler refuses the whole series ("Unknown source candle boundaries")
    on 30m. Its shape cannot single it out: Dhan sends no index volume, and a
    quiet GIFT NIFTY bar is flat too. A day with no session in the calendar is
    left as it is, and special sessions (Muhurat) close when the calendar says.
    """
    from datetime import date as _date

    from database.market_calendar_db import get_market_timings_for_date

    if df.empty or (exchange, symbol) in _OWN_HOURS:
        return df
    session_exchange = _SESSION_EXCHANGE.get(exchange, exchange)
    days = pd.to_datetime(df["timestamp"], unit="s", utc=True).dt.tz_convert("Asia/Kolkata").dt.date
    keep = pd.Series(True, index=df.index)
    for day in days.unique():
        sessions = get_market_timings_for_date(_date.fromisoformat(str(day)))
        closes = [s["end_time"] for s in sessions if s.get("exchange") == session_exchange]
        if closes:
            on_day = days == day
            keep &= ~(on_day & (df["timestamp"] * 1000 >= max(closes)))
    dropped = int((~keep).sum())
    if dropped:
        logger.debug(f"Dropped {dropped} Dhan bar(s) after the {session_exchange} close")
    return df[keep].reset_index(drop=True)


def _repair_candles(df: pd.DataFrame, symbol: str, exchange: str, interval: str) -> pd.DataFrame:
    """Make every candle satisfy low <= open, close <= high.

    Dhan's daily futures history has candles whose close (sometimes the open)
    lies outside their own high and low: CRUDEOIL on 2024-07-19 came back with
    low 6712 and close 6702. The charts validate that and refuse the whole
    series over one such candle ("History contains an invalid candle"), on D
    and on any longer interval built from it (issue #2805).

    The open and the close are prices the broker reported, so the wick is
    widened to cover them and they are left as they are. A row with a zero
    price has no price there (get_history writes 0 for an empty field), and
    widening to it would draw a spike to zero, so it is dropped. The test is
    for zero, not for a positive price: crude has settled below zero.
    """
    if df.empty:
        return df
    ohlc = ["open", "high", "low", "close"]

    priced = (df[ohlc] != 0).all(axis=1)
    if not priced.all():
        logger.debug(
            f"Dropped {int((~priced).sum())} Dhan candle(s) without a price for "
            f"{exchange}:{symbol} {interval}"
        )
        df = df[priced].reset_index(drop=True)

    high = df[ohlc].max(axis=1)
    low = df[ohlc].min(axis=1)
    broken = (high != df["high"]) | (low != df["low"])
    if broken.any():
        logger.debug(
            f"Widened {int(broken.sum())} Dhan candle(s) whose high/low excluded their "
            f"own open/close for {exchange}:{symbol} {interval}"
        )
        df = df.assign(high=high, low=low)
    return df


# Rate limiters for Dhan API. Dhan enforces different limits per API class:
#   - Data/History APIs (/v2/charts/*):   5 req/s -> 0.2s spacing
#   - Quote APIs (/v2/marketfeed/*):       1 req/s -> 1.1s spacing
# Each class is throttled independently so fast history fetches don't get
# capped to the slower quote limit (and vice versa).
_rate_limit_lock = threading.Lock()
_last_api_call_time = {"data": 0.0, "quote": 0.0}
DHAN_DATA_INTERVAL = 0.2  # seconds between /v2/charts/* requests (5 req/s)
DHAN_QUOTE_INTERVAL = 1.1  # seconds between /v2/marketfeed/* requests (1 req/s)

# MCX index derivatives. Dhan classifies these as FUTIDX / OPTIDX, not the
# FUTCOM / OPTFUT used by the commodity contracts, so the history API needs the
# index instrument type for them.
MCX_INDEX_UNDERLYINGS = ("MCXBULLDEX", "MCXMETLDEX", "MCXENRGDEX")


def _apply_rate_limit(category="data"):
    """Apply per-category rate limiting to avoid Dhan API error 805 (too many requests).

    Each caller books the slot after the last one, so more quote calls than
    one a second queue without limit. Under the gthread worker every queued
    caller holds a request thread, so one whose slot is further away than
    ``utils.broker_backpressure.max_queue_wait("data")`` is refused before it
    books anything. Under eventlet and the dev server there is no bound.

    Raises:
        BrokerBusyError: Under gthread, when the slot is too far away.
    """
    global _last_api_call_time
    interval = DHAN_DATA_INTERVAL if category == "data" else DHAN_QUOTE_INTERVAL
    sleep_time = 0

    with _rate_limit_lock:
        current_time = time.time()
        time_since_last_call = current_time - _last_api_call_time[category]
        if time_since_last_call < interval:
            sleep_time = interval - time_since_last_call
        # Refused before the slot is reserved, so it delays nobody behind it.
        check_queue_wait(sleep_time, "data")
        # Update timestamp immediately to reserve this slot
        _last_api_call_time[category] = current_time + sleep_time

    # Sleep outside the lock to avoid blocking other threads
    if sleep_time > 0:
        logger.debug(
            f"Rate limiting ({category}): sleeping {sleep_time:.2f}s before Dhan API call"
        )
        time.sleep(sleep_time)


_RETRYABLE_TRANSPORT_ERRORS = (httpx.RemoteProtocolError, httpx.NetworkError)


def get_api_response(endpoint, auth, method="POST", payload="", retry_count=0):
    """Make API request to Dhan with rate limiting and retry logic"""
    MAX_RETRIES = 3
    RETRY_DELAY = 2.0  # Base delay for exponential backoff on rate limit (805)
    TRANSPORT_RETRY_DELAY = 0.25  # Short backoff for idempotent read retries (HTTP/2 GOAWAY, 5xx)

    # Apply rate limiting before making the request. Quote endpoints
    # (/v2/marketfeed/*) are capped at 1 req/s by Dhan; charts/history at 5 req/s.
    category = "quote" if endpoint.startswith("/v2/marketfeed") else "data"
    _apply_rate_limit(category)

    AUTH_TOKEN = auth

    # Get client_id from BROKER_API_KEY environment variable
    # Format: client_id:::api_key
    broker_api_key = os.getenv("BROKER_API_KEY")
    if not broker_api_key:
        raise Exception("BROKER_API_KEY not found in environment variables")

    if ":::" in broker_api_key:
        client_id = broker_api_key.split(":::")[0]
    else:
        client_id = broker_api_key

    if not client_id:
        raise Exception("Could not extract client ID from BROKER_API_KEY")

    logger.debug(f"Using client_id: {client_id} for Dhan API request")

    # Get the shared httpx client with connection pooling
    client = get_httpx_client()

    headers = {
        "access-token": AUTH_TOKEN,
        "client-id": client_id,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }

    url = get_url(endpoint)

    logger.debug(f"Making request to {url}")
    # logger.debug(f"Headers: {headers}")
    # logger.debug(f"Payload: {payload}")

    # All Dhan data/quote endpoints are idempotent reads sent over POST.
    # utils.httpx_client only auto-retries GET/HEAD/OPTIONS, so HTTP/2 GOAWAY
    # (<ConnectionTerminated>) or dropped sockets must be retried here.
    try:
        if method == "GET":
            res = client.get(url, headers=headers)
        elif method == "POST":
            res = client.post(url, headers=headers, content=payload)
        else:
            res = client.request(method, url, headers=headers, content=payload)
    except _RETRYABLE_TRANSPORT_ERRORS as exc:
        if retry_count < MAX_RETRIES:
            retry_delay = TRANSPORT_RETRY_DELAY * (2**retry_count)
            logger.warning(
                f"Transient Dhan transport error on {endpoint} ({exc}). "
                f"Retrying in {retry_delay:.2f}s... (attempt {retry_count + 1}/{MAX_RETRIES})"
            )
            time.sleep(retry_delay)
            return get_api_response(endpoint, auth, method, payload, retry_count + 1)
        raise

    # Add status attribute for compatibility with existing codebase
    res.status = res.status_code

    if res.status_code >= 500:
        if retry_count < MAX_RETRIES:
            retry_delay = TRANSPORT_RETRY_DELAY * (2**retry_count)
            logger.warning(
                f"Transient Dhan HTTP {res.status_code} on {endpoint}. "
                f"Retrying in {retry_delay:.2f}s... (attempt {retry_count + 1}/{MAX_RETRIES})"
            )
            time.sleep(retry_delay)
            return get_api_response(endpoint, auth, method, payload, retry_count + 1)
        raise Exception(f"Dhan HTTP {res.status_code} on {endpoint}")

    try:
        response = json.loads(res.text)
    except ValueError:
        if retry_count < MAX_RETRIES and 200 <= res.status_code < 300 and not res.text.strip():
            retry_delay = TRANSPORT_RETRY_DELAY * (2**retry_count)
            logger.warning(
                f"Empty Dhan response body on {endpoint} (HTTP {res.status_code}). "
                f"Retrying in {retry_delay:.2f}s... (attempt {retry_count + 1}/{MAX_RETRIES})"
            )
            time.sleep(retry_delay)
            return get_api_response(endpoint, auth, method, payload, retry_count + 1)
        raise

    logger.debug(f"Response status: {res.status}")
    logger.debug(f"Response: {json.dumps(response, indent=2)}")

    # Handle Dhan API error codes
    if response.get("status") == "failed":
        error_data = response.get("data", {})
        error_code = list(error_data.keys())[0] if error_data else "unknown"
        error_message = error_data.get(error_code, "Unknown error")

        # Handle rate limit error (805) with retry
        if error_code == "805" and retry_count < MAX_RETRIES:
            retry_delay = RETRY_DELAY * (2**retry_count)  # Exponential backoff
            logger.warning(
                f"Rate limit hit (805). Retrying in {retry_delay}s... (attempt {retry_count + 1}/{MAX_RETRIES})"
            )
            time.sleep(retry_delay)
            return get_api_response(endpoint, auth, method, payload, retry_count + 1)

        error_mapping = {
            "805": "Rate limit exceeded. Please wait before making more requests.",
            "806": "Data APIs not subscribed. Please subscribe to Dhan's market data service.",
            "810": "Authentication failed: Invalid client ID",
            "401": "Invalid or expired access token",
            "820": "Market data subscription required",
            "821": "Market data subscription required",
        }

        error_msg = error_mapping.get(error_code, f"Dhan API Error {error_code}: {error_message}")
        logger.error(f"API Error: {error_msg}")
        raise Exception(error_msg)

    return response


class BrokerData:
    def __init__(self, auth_token):
        """Initialize Dhan data handler with authentication token"""
        self.auth_token = auth_token
        # Map common timeframe format to Dhan resolutions
        self.timeframe_map = {
            # Minutes
            "1m": "1",  # 1 minute
            "5m": "5",  # 5 minutes
            "15m": "15",  # 15 minutes
            "25m": "25",  # 25 minutes
            "1h": "60",  # 1 hour (60 minutes)
            # Daily
            "D": "D",  # Daily data
        }

    def _convert_to_dhan_request(self, symbol, exchange):
        """Convert symbol and exchange to Dhan format"""
        br_symbol = get_br_symbol(symbol, exchange)
        # Extract security ID and determine exchange segment
        # This needs to be implemented based on your symbol mapping logic
        security_id = get_token(symbol, exchange)  # This should be mapped to Dhan's security ID
        # logger.info(f"exchange: {exchange}")
        if exchange == "NSE":
            exchange_segment = "NSE_EQ"
        elif exchange == "BSE":
            exchange_segment = "BSE_EQ"
        elif exchange == "NSE_INDEX":
            exchange_segment = "IDX_I"
        elif exchange == "BSE_INDEX":
            exchange_segment = "IDX_I"
        else:
            raise ValueError(f"Unsupported exchange: {exchange}")

        return security_id, exchange_segment

    def _convert_date_to_utc(self, date_str: str) -> str:
        """Convert IST date to UTC date for API request"""
        # Simply return the date string as the API expects YYYY-MM-DD format
        return date_str

    def _convert_timestamp_to_ist(self, timestamp: int, is_daily: bool = False) -> int:
        """Convert UTC timestamp to IST timestamp"""
        if is_daily:
            # For daily data, we want to show just the date
            # The Dhan API returns timestamps at UTC midnight
            # We need to adjust to show the correct IST date
            utc_dt = datetime.utcfromtimestamp(timestamp)
            # Add IST offset to get the correct IST date
            ist_dt = utc_dt + timedelta(hours=5, minutes=30)
            # Create timestamp for start of that IST day (00:00:00)
            # This will be 18:30 UTC of previous day
            start_of_day = datetime(ist_dt.year, ist_dt.month, ist_dt.day)
            # Return timestamp without timezone conversion (pandas will handle display)
            return int(start_of_day.timestamp() + 19800)  # Add 5:30 hours in seconds
        else:
            # For intraday data, convert to IST
            utc_dt = datetime.utcfromtimestamp(timestamp)
            # Add IST offset (+5:30)
            ist_dt = utc_dt + timedelta(hours=5, minutes=30)
            return int(ist_dt.timestamp())

    def _get_intraday_chunks(self, start_date, end_date) -> list:
        """Split date range into 90-day chunks for intraday data (Dhan API limit)"""
        # Handle both string and datetime.date objects
        if isinstance(start_date, str):
            start = datetime.strptime(start_date, "%Y-%m-%d")
        else:
            start = datetime.combine(start_date, datetime.min.time())

        if isinstance(end_date, str):
            end = datetime.strptime(end_date, "%Y-%m-%d")
        else:
            end = datetime.combine(end_date, datetime.min.time())
        chunks = []

        while start < end:
            chunk_end = min(start + timedelta(days=90), end)
            chunks.append((start.strftime("%Y-%m-%d"), chunk_end.strftime("%Y-%m-%d")))
            start = chunk_end

        return chunks

    def _get_exchange_segment(self, exchange: str) -> str:
        """Get exchange segment based on exchange"""
        exchange_map = {
            "NSE": "NSE_EQ",  # NSE Cash
            "BSE": "BSE_EQ",  # BSE Cash
            "NFO": "NSE_FNO",  # NSE F&O
            "BFO": "BSE_FNO",  # BSE F&O
            "MCX": "MCX_COMM",  # MCX Commodity
            "NCO": "NSE_COMM",  # NSE Commodity
            "CDS": "NSE_CURRENCY",  # NSE Currency
            "BCD": "BSE_CURRENCY",  # BSE Currency
            "NSE_INDEX": "IDX_I",  # NSE Index
            "BSE_INDEX": "IDX_I",  # BSE Index
        }
        return exchange_map.get(exchange)

    def _get_instrument_type(self, exchange: str, symbol: str) -> str:
        """Get instrument type based on exchange and symbol"""
        # For cash market (NSE, BSE)
        if exchange in ["NSE", "BSE"]:
            return "EQUITY"

        elif exchange in ["NSE_INDEX", "BSE_INDEX"]:
            return "INDEX"

        # For F&O market (NFO, BFO)
        elif exchange in ["NFO", "BFO"]:
            # First check for options (CE/PE at the end)
            if symbol.endswith("CE") or symbol.endswith("PE"):
                # For index options like NIFTY23JAN20200CE
                if any(
                    index in symbol
                    for index in [
                        "NIFTY",
                        "NIFTYNXT50",
                        "FINNIFTY",
                        "BANKNIFTY",
                        "MIDCPNIFTY",
                        "INDIAVIX",
                        "SENSEX",
                        "BANKEX",
                        "SENSEX50",
                    ]
                ):
                    return "OPTIDX"
                # For stock options
                return "OPTSTK"
            # Then check for futures
            else:
                # For index futures like NIFTY23JAN
                if any(
                    index in symbol
                    for index in [
                        "NIFTY",
                        "NIFTYNXT50",
                        "FINNIFTY",
                        "BANKNIFTY",
                        "MIDCPNIFTY",
                        "INDIAVIX",
                        "SENSEX",
                        "BANKEX",
                        "SENSEX50",
                    ]
                ):
                    return "FUTIDX"
                # For stock futures
                return "FUTSTK"

        # NSE commodity derivatives, listed by Dhan as OPTFUT like MCX.
        elif exchange == "NCO":
            if symbol.endswith("CE") or symbol.endswith("PE"):
                return "OPTFUT"
            return "FUTCOM"

        # For commodity market (MCX)
        elif exchange == "MCX":
            is_index = symbol.startswith(MCX_INDEX_UNDERLYINGS)
            # For commodity options on futures, or options on an MCX index
            if symbol.endswith("CE") or symbol.endswith("PE"):
                return "OPTIDX" if is_index else "OPTFUT"
            # For commodity futures, or an MCX index future
            return "FUTIDX" if is_index else "FUTCOM"

        # For currency market (CDS, BCD)
        elif exchange in ["CDS", "BCD"]:
            # For currency options
            if symbol.endswith("CE") or symbol.endswith("PE"):
                return "OPTCUR"
            # For currency futures
            return "FUTCUR"

        raise Exception(f"Unsupported exchange: {exchange}")

    def _is_trading_day(self, date_str) -> bool:
        """Check if the given date is a trading day (not weekend)"""
        # Handle both string and datetime.date objects
        if isinstance(date_str, str):
            date = datetime.strptime(date_str, "%Y-%m-%d")
        else:
            date = datetime.combine(date_str, datetime.min.time())
        return date.weekday() < 5  # 0-4 are Monday to Friday

    def _adjust_dates(self, start_date, end_date) -> tuple:
        """Adjust dates to nearest trading days"""
        # Handle both string and datetime.date objects
        if isinstance(start_date, str):
            start = datetime.strptime(start_date, "%Y-%m-%d")
        else:
            start = datetime.combine(start_date, datetime.min.time())

        if isinstance(end_date, str):
            end = datetime.strptime(end_date, "%Y-%m-%d")
        else:
            end = datetime.combine(end_date, datetime.min.time())

        # If start date is weekend, move to next Monday
        while start.weekday() >= 5:
            start += timedelta(days=1)

        # If end date is weekend, move to previous Friday
        while end.weekday() >= 5:
            end -= timedelta(days=1)

        return start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d")

    def _get_intraday_time_range(self, date_str: str) -> tuple:
        """
        Get intraday time range in IST for a given date
        Args:
            date_str: Date string in YYYY-MM-DD format
        Returns:
            tuple: (start_date, end_date) in YYYY-MM-DD format
        """
        # Simply return the same date for both start and end
        # The API will handle the full day's data automatically
        return date_str, date_str

    def get_history(
        self, symbol: str, exchange: str, interval: str, start_date, end_date
    ) -> pd.DataFrame:
        """
        Get historical data for given symbol
        Args:
            symbol: Trading symbol
            exchange: Exchange (e.g., NSE, BSE)
            interval: Candle interval in common format:
                     Minutes: 1m, 5m, 15m, 25m
                     Hours: 1h
                     Days: D
            start_date: Start date (YYYY-MM-DD) in IST
            end_date: End date (YYYY-MM-DD) in IST
        Returns:
            pd.DataFrame: Historical data with columns [timestamp, open, high, low, close, volume]
        """
        try:
            # Check if interval is supported
            if interval not in self.timeframe_map:
                supported = list(self.timeframe_map.keys())
                raise Exception(
                    f"Unsupported interval '{interval}'. Supported intervals are: {', '.join(supported)}"
                )

            # Convert datetime.date to string if needed
            if not isinstance(start_date, str):
                start_date = start_date.strftime("%Y-%m-%d")
            if not isinstance(end_date, str):
                end_date = end_date.strftime("%Y-%m-%d")

            # Adjust dates for trading days
            start_date, end_date = self._adjust_dates(start_date, end_date)

            # If both dates are weekends, return empty DataFrame
            if not self._is_trading_day(start_date) and not self._is_trading_day(end_date):
                logger.info("Both start and end dates are non-trading days")
                return pd.DataFrame(
                    columns=["timestamp", "open", "high", "low", "close", "volume", "oi"]
                )

            # If start and end dates are same, increase end date by one day
            if start_date == end_date:
                if isinstance(end_date, str):
                    end_dt = datetime.strptime(end_date, "%Y-%m-%d") + timedelta(days=1)
                else:
                    end_dt = datetime.combine(end_date, datetime.min.time()) + timedelta(days=1)
                end_date = end_dt.strftime("%Y-%m-%d")
                # logger.info(f"Start and end dates are same, increasing end date to: {end_date}")

            # Convert symbol to broker format and get securityId
            security_id = get_token(symbol, exchange)
            if not security_id:
                raise Exception(f"Could not find security ID for {symbol} on {exchange}")
            # logger.info(f"exchange: {exchange}")
            # Get exchange segment and instrument type
            exchange_segment = self._get_exchange_segment(exchange)
            if not exchange_segment:
                raise Exception(f"Unsupported exchange: {exchange}")
            # logger.info(f"exchange segment: {exchange_segment}")
            instrument_type = self._get_instrument_type(exchange, symbol)

            all_candles = []

            # Choose endpoint and prepare request data
            if interval == "D":
                # For daily data, use historical endpoint
                endpoint = "/v2/charts/historical"

                # Convert dates to UTC for API request
                utc_start_date = self._convert_date_to_utc(start_date)
                # For end date, add one day to include the end date in results
                if isinstance(end_date, str):
                    end_dt = datetime.strptime(end_date, "%Y-%m-%d") + timedelta(days=1)
                else:
                    end_dt = datetime.combine(end_date, datetime.min.time()) + timedelta(days=1)
                utc_end_date = self._convert_date_to_utc(end_dt.strftime("%Y-%m-%d"))

                request_data = {
                    "securityId": str(security_id),
                    "exchangeSegment": exchange_segment,
                    "instrument": instrument_type,
                    "fromDate": utc_start_date,
                    "toDate": utc_end_date,
                    "oi": True,
                }

                # Add expiryCode for all instruments (required by Dhan API)
                request_data["expiryCode"] = 0

                logger.debug(f"Making daily history request to {endpoint}")
                logger.debug(f"Request data: {json.dumps(request_data, indent=2)}")

                response = get_api_response(
                    endpoint, self.auth_token, "POST", json.dumps(request_data)
                )

                # Process response
                timestamps = response.get("timestamp", [])
                opens = response.get("open", [])
                highs = response.get("high", [])
                lows = response.get("low", [])
                closes = response.get("close", [])
                volumes = response.get("volume", [])
                openinterest = response.get("open_interest", [])

                for i in range(len(timestamps)):
                    # Convert UTC timestamp to IST with proper daily formatting
                    ist_timestamp = self._convert_timestamp_to_ist(timestamps[i], is_daily=True)
                    all_candles.append(
                        {
                            "timestamp": ist_timestamp,
                            "open": float(opens[i]) if opens[i] else 0,
                            "high": float(highs[i]) if highs[i] else 0,
                            "low": float(lows[i]) if lows[i] else 0,
                            "close": float(closes[i]) if closes[i] else 0,
                            "volume": int(float(volumes[i])) if volumes[i] else 0,
                            "oi": int(float(openinterest[i])) if openinterest[i] else 0,
                        }
                    )
            else:
                # For intraday data
                endpoint = "/v2/charts/intraday"

                # Handle both string and datetime.date objects
                if isinstance(end_date, str):
                    end_dt = datetime.strptime(end_date, "%Y-%m-%d")
                else:
                    end_dt = datetime.combine(end_date, datetime.min.time())

                if start_date == (end_dt - timedelta(days=1)).strftime("%Y-%m-%d"):
                    # For same day intraday data, use exact time range in IST
                    from_time = start_date
                    to_time = end_date  # This will be the next day as adjusted above

                    request_data = {
                        "securityId": str(security_id),
                        "exchangeSegment": exchange_segment,
                        "instrument": instrument_type,
                        "interval": self.timeframe_map[interval],
                        "fromDate": from_time,
                        "toDate": to_time,
                        "oi": True,
                        "expiryCode": 0,
                    }

                    logger.debug(f"Making intraday history request to {endpoint}")
                    logger.debug(f"Request data: {json.dumps(request_data, indent=2)}")

                    try:
                        response = get_api_response(
                            endpoint, self.auth_token, "POST", json.dumps(request_data)
                        )

                        # Process response
                        timestamps = response.get("timestamp", [])
                        opens = response.get("open", [])
                        highs = response.get("high", [])
                        lows = response.get("low", [])
                        closes = response.get("close", [])
                        volumes = response.get("volume", [])
                        openinterest = response.get("open_interest", [])

                        for i in range(len(timestamps)):
                            # Convert UTC timestamp to IST
                            ist_timestamp = self._convert_timestamp_to_ist(timestamps[i])
                            all_candles.append(
                                {
                                    "timestamp": ist_timestamp,
                                    "open": float(opens[i]) if opens[i] else 0,
                                    "high": float(highs[i]) if highs[i] else 0,
                                    "low": float(lows[i]) if lows[i] else 0,
                                    "close": float(closes[i]) if closes[i] else 0,
                                    "volume": int(float(volumes[i])) if volumes[i] else 0,
                                    "oi": int(float(openinterest[i])) if openinterest[i] else 0,
                                }
                            )
                    except BrokerBusyError:
                        raise
                    except Exception as e:
                        # Do not swallow same-day intraday failures into an empty HTTP-200
                        # DataFrame (which callers interpret as no_data / history unavailable).
                        logger.error(f"Error fetching intraday data: {str(e)}")
                        raise
                else:
                    # For multiple days, split into chunks
                    date_chunks = self._get_intraday_chunks(start_date, end_date)

                    # Track per-chunk candle counts (in chunk order) so we can detect
                    # interior gaps: an empty chunk bracketed by data-bearing chunks is
                    # almost certainly a bad empty-200 response, not a genuine absence.
                    chunk_results = []

                    for chunk_start, chunk_end in date_chunks:
                        # Skip only if the ENTIRE chunk range contains no trading day.
                        # The old check looked at the two endpoints only, which silently
                        # discarded a whole ~90-day chunk whenever both the start and end
                        # happened to fall on a weekend -- losing ~63 trading days inside
                        # it. That endpoint-only gate was the root cause of the recurring
                        # interior gaps (e.g. 2021-12-12..2022-03-12, both Sun/Sat).
                        cs_dt = datetime.strptime(chunk_start, "%Y-%m-%d")
                        ce_dt = datetime.strptime(chunk_end, "%Y-%m-%d")
                        if not any(
                            (cs_dt + timedelta(days=n)).weekday() < 5
                            for n in range((ce_dt - cs_dt).days + 1)
                        ):
                            continue

                        # Get time range for each day
                        from_time, _ = self._get_intraday_time_range(chunk_start)
                        _, to_time = self._get_intraday_time_range(chunk_end)

                        request_data = {
                            "securityId": str(security_id),
                            "exchangeSegment": exchange_segment,
                            "instrument": instrument_type,
                            "interval": self.timeframe_map[interval],
                            "fromDate": from_time,
                            "toDate": to_time,
                            "oi": True,
                            "expiryCode": 0,
                        }

                        logger.debug(f"Making intraday history request to {endpoint}")
                        logger.debug(f"Request data: {json.dumps(request_data, indent=2)}")

                        # Retry each chunk independently. get_api_response already
                        # retries Dhan error 805 (rate limit) internally; this outer
                        # loop covers transient network/5xx errors, exhausted 805
                        # retries, AND empty HTTP-200 responses (Dhan occasionally
                        # returns 200 with no candles for a valid window). A silently
                        # dropped 90-day chunk would otherwise leave a permanent hole
                        # in the stored history while the download still reported
                        # success, so we retry and ultimately surface the failure.
                        CHUNK_MAX_RETRIES = 3
                        last_error = None
                        chunk_candle_count = 0
                        for attempt in range(CHUNK_MAX_RETRIES):
                            try:
                                response = get_api_response(
                                    endpoint, self.auth_token, "POST", json.dumps(request_data)
                                )

                                # Build this chunk's candles separately so a retry
                                # never double-appends a partially processed chunk.
                                timestamps = response.get("timestamp", [])
                                opens = response.get("open", [])
                                highs = response.get("high", [])
                                lows = response.get("low", [])
                                closes = response.get("close", [])
                                volumes = response.get("volume", [])
                                openinterest = response.get("open_interest", [])
                                chunk_rows = []
                                for i in range(len(timestamps)):
                                    # Convert UTC timestamp to IST
                                    ist_timestamp = self._convert_timestamp_to_ist(timestamps[i])
                                    chunk_rows.append(
                                        {
                                            "timestamp": ist_timestamp,
                                            "open": float(opens[i]) if opens[i] else 0,
                                            "high": float(highs[i]) if highs[i] else 0,
                                            "low": float(lows[i]) if lows[i] else 0,
                                            "close": float(closes[i]) if closes[i] else 0,
                                            "volume": int(float(volumes[i])) if volumes[i] else 0,
                                            "oi": int(float(openinterest[i])) if openinterest[i] else 0,
                                        }
                                    )

                                # An empty 200 over a window that passed the trading-day
                                # gate is suspicious -- retry before accepting it.
                                if not chunk_rows and attempt < CHUNK_MAX_RETRIES - 1:
                                    backoff = 2.0 * (2**attempt)
                                    logger.warning(
                                        f"Chunk {chunk_start} to {chunk_end} returned 0 "
                                        f"candles (attempt {attempt + 1}/{CHUNK_MAX_RETRIES}); "
                                        f"retrying in {backoff:.1f}s"
                                    )
                                    time.sleep(backoff)
                                    continue

                                all_candles.extend(chunk_rows)
                                chunk_candle_count = len(chunk_rows)
                                last_error = None
                                break
                            except BrokerBusyError:
                                raise
                            except Exception as e:
                                last_error = e
                                if attempt < CHUNK_MAX_RETRIES - 1:
                                    backoff = 2.0 * (2**attempt)
                                    logger.warning(
                                        f"Error fetching chunk {chunk_start} to {chunk_end} "
                                        f"(attempt {attempt + 1}/{CHUNK_MAX_RETRIES}): {str(e)}. "
                                        f"Retrying in {backoff:.1f}s"
                                    )
                                    time.sleep(backoff)

                        if last_error is not None:
                            # Do NOT swallow the failure -- propagate so the caller
                            # (e.g. Historify) marks the symbol failed and can retry,
                            # instead of persisting a partial range as a success.
                            raise Exception(
                                f"Failed to fetch chunk {chunk_start} to {chunk_end} "
                                f"after {CHUNK_MAX_RETRIES} attempts: {str(last_error)}"
                            )

                        chunk_results.append((chunk_start, chunk_end, chunk_candle_count))

                    # Detect interior gaps: an empty chunk that has data-bearing chunks
                    # both before and after it. Leading empty chunks (before a symbol's
                    # listing date) and trailing ones (today's partial / post-delisting)
                    # are legitimate and left alone; only a hole *inside* a symbol's live
                    # history indicates a bad empty-200 response we must not persist.
                    nonempty_idx = [i for i, (_, _, c) in enumerate(chunk_results) if c > 0]
                    if nonempty_idx:
                        first_data, last_data = nonempty_idx[0], nonempty_idx[-1]
                        interior_empty = [
                            (s, e)
                            for i, (s, e, c) in enumerate(chunk_results)
                            if c == 0 and first_data < i < last_data
                        ]
                        if interior_empty:
                            ranges = ", ".join(f"{s} to {e}" for s, e in interior_empty)
                            raise Exception(
                                f"Dhan returned empty data for interior chunk(s) "
                                f"({ranges}) while surrounding chunks had data; refusing "
                                f"to persist a partial history with a gap. Retry the symbol."
                            )

            # For daily timeframe, check if today's date is within the range
            if interval == "D":
                today = datetime.now().strftime("%Y-%m-%d")
                if start_date <= today <= end_date:
                    logger.info(
                        "Today's date is within range for daily timeframe, fetching current day data from quotes API"
                    )
                    try:
                        # Get today's data from quotes API
                        quotes = self.get_quotes(symbol, exchange)
                        if quotes and quotes.get("ltp", 0) > 0:  # Only add if we got valid data
                            # Create today's timestamp at start of day (00:00:00) for consistency
                            today_dt = datetime.strptime(today, "%Y-%m-%d")
                            today_dt = today_dt.replace(hour=0, minute=0, second=0)
                            # Add IST offset (5:30 hours = 19800 seconds) to match historical data format
                            today_candle = {
                                "timestamp": int(
                                    today_dt.timestamp() + 19800
                                ),  # Add 5:30 hours in seconds
                                "open": float(quotes.get("open", 0)),
                                "high": float(quotes.get("high", 0)),
                                "low": float(quotes.get("low", 0)),
                                "close": float(quotes.get("ltp", 0)),  # Use LTP as current close
                                "volume": int(quotes.get("volume", 0)),
                                "oi": int(
                                    quotes.get("oi", 0)
                                ),  # Changed from 'open_interest' to 'oi'
                            }
                            all_candles.append(today_candle)
                    except Exception as e:
                        logger.error(f"Error fetching today's data from quotes: {str(e)}")

            # Create DataFrame from all candles
            df = pd.DataFrame(all_candles)
            if df.empty:
                df = pd.DataFrame(
                    columns=["timestamp", "open", "high", "low", "close", "volume", "oi"]
                )
            else:
                # Sort by timestamp and remove duplicates
                df = (
                    df.sort_values("timestamp")
                    .drop_duplicates(subset=["timestamp"])
                    .reset_index(drop=True)
                )
                if interval != "D":
                    df = _drop_bars_after_close(df, symbol, exchange)
                df = _repair_candles(df, symbol, exchange, interval)

            return df

        except BrokerBusyError:
            raise
        except Exception as e:
            logger.error(f"Error fetching historical data: {str(e)}")
            raise Exception(f"Error fetching historical data: {str(e)}")

    def get_quotes(self, symbol: str, exchange: str) -> dict:
        """
        Get real-time quotes for given symbol
        Args:
            symbol: Trading symbol
            exchange: Exchange (e.g., NSE, BSE)
        Returns:
            dict: Quote data with required fields
        """
        try:
            security_id = get_token(symbol, exchange)
            exchange_type = self._get_exchange_segment(
                exchange
            )  # Use the correct method for exchange type

            logger.debug(f"Getting quotes for symbol: {symbol}, exchange: {exchange}")
            logger.debug(f"Mapped security_id: {security_id}, exchange_type: {exchange_type}")

            payload = {
                exchange_type: [int(security_id)]  # Use the proper exchange type for indices
            }

            try:
                response = get_api_response(
                    "/v2/marketfeed/quote", self.auth_token, "POST", json.dumps(payload)
                )
                logger.debug(f"Quotes_Response: {response}")
                quote_data = (
                    response.get("data", {}).get(exchange_type, {}).get(str(security_id), {})
                )

                if not quote_data:
                    logger.warning(
                        f"No quote data found for {symbol} ({exchange_type}:{security_id})"
                    )
                    return {
                        "ltp": 0,
                        "open": 0,
                        "high": 0,
                        "low": 0,
                        "volume": 0,
                        "oi": 0,
                        "bid": 0,
                        "ask": 0,
                        "prev_close": 0,
                    }

                # Debug: Log actual quote_data keys to verify field names
                logger.debug(f"Quote data keys for {symbol}: {list(quote_data.keys())}")

                # Handle both last_price (documented) and lastPrice (potential camelCase)
                last_price = quote_data.get("last_price") or quote_data.get("lastPrice") or 0
                ohlc = quote_data.get("ohlc", {})

                # Transform to expected format
                result = {
                    "ltp": float(last_price),
                    "open": float(ohlc.get("open", 0)),
                    "high": float(ohlc.get("high", 0)),
                    "low": float(ohlc.get("low", 0)),
                    "volume": int(float(quote_data.get("volume", 0))),
                    "oi": int(float(quote_data.get("oi") or quote_data.get("open_interest") or 0)),
                    "bid": 0,  # Will be updated from depth
                    "ask": 0,  # Will be updated from depth
                    "prev_close": float(ohlc.get("close", 0)),
                }

                # Update bid/ask from depth if available
                depth = quote_data.get("depth", {})
                if depth:
                    buy_orders = depth.get("buy", [])
                    sell_orders = depth.get("sell", [])

                    if buy_orders:
                        result["bid"] = float(buy_orders[0].get("price", 0))
                    if sell_orders:
                        result["ask"] = float(sell_orders[0].get("price", 0))

                return result

            except Exception as e:
                if "not subscribed" in str(e).lower():
                    logger.error("Market data subscription error", exc_info=True)
                    return {
                        "ltp": 0,
                        "open": 0,
                        "high": 0,
                        "low": 0,
                        "volume": 0,
                        "bid": 0,
                        "ask": 0,
                        "prev_close": 0,
                        "error": str(e),
                    }
                raise

        except BrokerBusyError:
            raise
        except Exception as e:
            logger.error(f"Error in get_quotes: {str(e)}", exc_info=True)
            raise Exception(f"Error fetching quotes: {str(e)}")

    def get_multiquotes(self, symbols: list) -> list:
        """
        Get real-time quotes for multiple symbols with automatic batching
        Args:
            symbols: List of dicts with 'symbol' and 'exchange' keys
                     Example: [{'symbol': 'SBIN', 'exchange': 'NSE'}, ...]
        Returns:
            list: List of quote data for each symbol with format:
                  [{'symbol': 'SBIN', 'exchange': 'NSE', 'data': {...}}, ...]
        """
        try:
            BATCH_SIZE = 1000  # Dhan API supports up to 1000 per request
            RATE_LIMIT_DELAY = 1.0  # 1 request/sec = 1000 symbols/sec

            # If symbols exceed batch size, process in batches
            if len(symbols) > BATCH_SIZE:
                logger.info(f"Processing {len(symbols)} symbols in batches of {BATCH_SIZE}")
                all_results = []

                # Split symbols into batches
                for i in range(0, len(symbols), BATCH_SIZE):
                    batch = symbols[i : i + BATCH_SIZE]
                    logger.debug(
                        f"Processing batch {i // BATCH_SIZE + 1}: symbols {i + 1} to {min(i + BATCH_SIZE, len(symbols))}"
                    )

                    # Process this batch
                    batch_results = self._process_quotes_batch(batch)
                    all_results.extend(batch_results)

                    # Rate limit delay between batches
                    if i + BATCH_SIZE < len(symbols):
                        time.sleep(RATE_LIMIT_DELAY)

                logger.info(
                    f"Successfully processed {len(all_results)} quotes in {(len(symbols) + BATCH_SIZE - 1) // BATCH_SIZE} batches"
                )
                return all_results
            else:
                # Single batch processing
                return self._process_quotes_batch(symbols)

        except BrokerBusyError:
            raise
        except Exception as e:
            logger.exception("Error fetching multiquotes")
            raise Exception(f"Error fetching multiquotes: {e}")

    def _process_quotes_batch(self, symbols: list) -> list:
        """
        Process a single batch of symbols (internal method)
        Args:
            symbols: List of dicts with 'symbol' and 'exchange' keys (max 100)
        Returns:
            list: List of quote data for the batch
        """
        # Group symbols by exchange segment and build security ID map
        exchange_securities = {}  # {exchange_segment: [security_id1, security_id2, ...]}
        security_map = {}  # {exchange_segment:security_id -> {symbol, exchange}}

        skipped_symbols = []
        for item in symbols:
            symbol = item["symbol"]
            exchange = item["exchange"]

            try:
                security_id = get_token(symbol, exchange)
                exchange_segment = self._get_exchange_segment(exchange)

                # Skip if security_id or exchange_segment is None
                if not security_id:
                    logger.warning(
                        f"Skipping symbol {symbol} on {exchange}: could not resolve security ID"
                    )
                    skipped_symbols.append(symbol)
                    continue
                if not exchange_segment:
                    logger.warning(f"Skipping symbol {symbol} on {exchange}: unsupported exchange")
                    skipped_symbols.append(symbol)
                    continue

                # Add to exchange group
                if exchange_segment not in exchange_securities:
                    exchange_securities[exchange_segment] = []
                exchange_securities[exchange_segment].append(int(security_id))

                # Store mapping for response parsing
                security_map[f"{exchange_segment}:{security_id}"] = {
                    "symbol": symbol,
                    "exchange": exchange,
                    "security_id": security_id,
                }

            except Exception as e:
                logger.warning(f"Skipping symbol {symbol} on {exchange}: {str(e)}")
                skipped_symbols.append(symbol)
                continue

        if skipped_symbols:
            logger.warning(f"Skipped {len(skipped_symbols)} symbols: {skipped_symbols[:5]}...")

        # Return empty if no valid securities
        if not exchange_securities:
            logger.warning("No valid securities to fetch quotes for")
            return []

        logger.info(
            f"Requesting quotes for {sum(len(s) for s in exchange_securities.values())} instruments across {len(exchange_securities)} exchange segments"
        )
        logger.info(
            f"Exchange securities request (first 10): {dict(list(exchange_securities.items())[:1])}"
        )
        # Log the first 10 security IDs being requested
        for seg, ids in exchange_securities.items():
            logger.info(f"Requesting {seg}: {ids[:10]}... (total: {len(ids)})")

        # Make API call
        try:
            response = get_api_response(
                "/v2/marketfeed/quote", self.auth_token, "POST", json.dumps(exchange_securities)
            )
            logger.info(f"Multiquotes raw response status: {response.get('status')}")
            logger.info(
                f"Multiquotes response data keys: {list(response.get('data', {}).keys()) if response.get('data') else 'No data'}"
            )
            # Log first few security IDs from response for each segment
            for seg, seg_data in response.get("data", {}).items():
                if isinstance(seg_data, dict):
                    sample_ids = list(seg_data.keys())[:5]
                    # Check how many have actual LTP data
                    with_ltp = sum(
                        1
                        for sid, sdata in seg_data.items()
                        if isinstance(sdata, dict)
                        and (sdata.get("last_price") or sdata.get("lastPrice"))
                    )
                    logger.info(
                        f"Response segment '{seg}': {len(seg_data)} instruments, {with_ltp} with LTP data, sample IDs: {sample_ids}"
                    )
                    # Log first instrument's data structure for debugging
                    if sample_ids:
                        first_data = seg_data.get(sample_ids[0], {})
                        logger.debug(
                            f"Sample data for {sample_ids[0]}: last_price={first_data.get('last_price')}, volume={first_data.get('volume')}"
                        )
                else:
                    logger.warning(
                        f"Unexpected response format for segment '{seg}': {type(seg_data)}"
                    )
        except BrokerBusyError:
            raise
        except Exception as e:
            logger.error(f"API Error: {str(e)}")
            raise Exception(f"API Error: {str(e)}")

        # Parse response and build results
        results = []
        response_data = response.get("data", {})

        logger.debug(f"Response data keys: {response_data.keys()}")
        logger.debug(f"Security map keys: {list(security_map.keys())}")

        # Build results from security_map
        for key, original in security_map.items():
            exchange_segment, security_id = key.split(":")
            segment_data = response_data.get(exchange_segment, {})
            quote_data = segment_data.get(str(security_id), {})

            # Check if security_id exists in segment_data
            security_id_found = str(security_id) in segment_data if segment_data else False
            logger.debug(
                f"Looking for {exchange_segment}:{security_id} - segment has {len(segment_data) if segment_data else 0} items, security_id found: {security_id_found}"
            )

            if not quote_data:
                logger.warning(
                    f"No quote data found for {original['symbol']} (requested: {exchange_segment}:{security_id})"
                )
                results.append(
                    {
                        "symbol": original["symbol"],
                        "exchange": original["exchange"],
                        "error": "No quote data available",
                    }
                )
                continue

            # Debug: Log the actual quote_data structure to identify field names
            raw_last_price = quote_data.get("last_price") or quote_data.get("lastPrice")
            logger.debug(
                f"Quote data for {original['symbol']}: keys={list(quote_data.keys())}, last_price={raw_last_price}, volume={quote_data.get('volume')}"
            )

            # Parse and format quote data - handle both snake_case and camelCase
            ohlc = quote_data.get("ohlc", {})
            depth = quote_data.get("depth") or {}  # Guard against null depth
            buy_orders = depth.get("buy", [])
            sell_orders = depth.get("sell", [])

            # Handle both last_price (documented) and lastPrice (potential camelCase)
            last_price = quote_data.get("last_price") or quote_data.get("lastPrice") or 0
            volume = quote_data.get("volume") or 0
            oi = quote_data.get("oi") or quote_data.get("open_interest") or 0

            result_item = {
                "symbol": original["symbol"],
                "exchange": original["exchange"],
                "data": {
                    "bid": float(buy_orders[0].get("price", 0)) if buy_orders else 0,
                    "ask": float(sell_orders[0].get("price", 0)) if sell_orders else 0,
                    "open": float(ohlc.get("open", 0)),
                    "high": float(ohlc.get("high", 0)),
                    "low": float(ohlc.get("low", 0)),
                    "ltp": float(last_price),
                    "prev_close": float(ohlc.get("close", 0)),
                    "volume": int(float(volume)),
                    "oi": int(float(oi)),
                },
            }
            results.append(result_item)

        return results

    def get_depth(self, symbol: str, exchange: str) -> dict:
        """
        Get market depth for given symbol
        Args:
            symbol: Trading symbol
            exchange: Exchange (e.g., NSE, BSE)
        Returns:
            dict: Market depth data with bids and asks
        """
        try:
            security_id = get_token(symbol, exchange)
            exchange_type = self._get_exchange_segment(
                exchange
            )  # Use the correct method for exchange type

            # logger.info(f"Getting depth for symbol: {symbol}, exchange: {exchange}")
            # logger.info(f"Mapped security_id: {security_id}, exchange_type: {exchange_type}")

            payload = {
                exchange_type: [int(security_id)]  # Use the proper exchange type for indices
            }

            try:
                response = get_api_response(
                    "/v2/marketfeed/quote", self.auth_token, "POST", json.dumps(payload)
                )
                quote_data = (
                    response.get("data", {}).get(exchange_type, {}).get(str(security_id), {})
                )

                if not quote_data:
                    return {
                        "bids": [{"price": 0, "quantity": 0} for _ in range(5)],
                        "asks": [{"price": 0, "quantity": 0} for _ in range(5)],
                        "ltp": 0,
                        "ltq": 0,
                        "volume": 0,
                        "open": 0,
                        "high": 0,
                        "low": 0,
                        "prev_close": 0,
                        "oi": 0,
                        "totalbuyqty": 0,
                        "totalsellqty": 0,
                    }

                depth = quote_data.get("depth", {})
                ohlc = quote_data.get("ohlc", {})

                # Prepare bids and asks arrays
                bids = []
                asks = []

                # Process buy orders
                buy_orders = depth.get("buy", [])
                for i in range(5):
                    if i < len(buy_orders):
                        bids.append(
                            {
                                "price": float(buy_orders[i].get("price", 0)),
                                "quantity": int(buy_orders[i].get("quantity", 0)),
                            }
                        )
                    else:
                        bids.append({"price": 0, "quantity": 0})

                # Process sell orders
                sell_orders = depth.get("sell", [])
                for i in range(5):
                    if i < len(sell_orders):
                        asks.append(
                            {
                                "price": float(sell_orders[i].get("price", 0)),
                                "quantity": int(sell_orders[i].get("quantity", 0)),
                            }
                        )
                    else:
                        asks.append({"price": 0, "quantity": 0})

                result = {
                    "bids": bids,
                    "asks": asks,
                    "ltp": float(quote_data.get("last_price", 0)),
                    "ltq": int(quote_data.get("last_quantity", 0)),
                    "volume": int(quote_data.get("volume", 0)),
                    "open": float(ohlc.get("open", 0)),
                    "high": float(ohlc.get("high", 0)),
                    "low": float(ohlc.get("low", 0)),
                    "prev_close": float(ohlc.get("close", 0)),
                    "oi": int(quote_data.get("oi", 0)),
                    "totalbuyqty": sum(bid["quantity"] for bid in bids),
                    "totalsellqty": sum(ask["quantity"] for ask in asks),
                }

                return result

            except Exception as api_error:
                if "not subscribed" in str(api_error).lower():
                    logger.error("Market data subscription error", exc_info=True)
                    return {
                        "bids": [{"price": 0, "quantity": 0} for _ in range(5)],
                        "asks": [{"price": 0, "quantity": 0} for _ in range(5)],
                        "ltp": 0,
                        "ltq": 0,
                        "volume": 0,
                        "open": 0,
                        "high": 0,
                        "low": 0,
                        "prev_close": 0,
                        "oi": 0,
                        "totalbuyqty": 0,
                        "totalsellqty": 0,
                        "error": str(api_error),
                    }
                raise

        except BrokerBusyError:
            raise
        except Exception as e:
            logger.error(f"Error in get_depth: {str(e)}", exc_info=True)
            raise Exception(f"Error fetching market depth: {str(e)}")
