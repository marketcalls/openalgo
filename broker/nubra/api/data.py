import json
import time
from datetime import date

import httpx
import pandas as pd

from broker.nubra.api import history_v2
from broker.nubra.api import market_data_v2 as v2
from broker.nubra.api.baseurl import (
    SESSION_EXPIRED_STATUS,
    NubraSessionExpired,
    get_nubra_headers,
    get_url,
)
from database.market_calendar_db import get_market_timings_for_date
from utils.httpx_client import get_httpx_client
from utils.logging import get_logger

logger = get_logger(__name__)

#: Index history follows its exchange's session in the market calendar.
_CALENDAR_EXCHANGE = {"NSE_INDEX": "NSE", "BSE_INDEX": "BSE"}

#: Length of one candle, in seconds, for each intraday interval Nubra serves.
_IST_OFFSET_SECONDS = 19800

_INTRADAY_SECONDS = {"1s": 1, "1m": 60, "2m": 120, "3m": 180, "5m": 300, "15m": 900, "30m": 1800, "1h": 3600}


def _session_window_epoch(day: date, exchange: str, cache: dict) -> tuple[int, int] | None:
    """The exchange's session on `day` as (open, close) epoch seconds, from the market calendar.

    A special session answers its own window (Muhurat). None when the calendar has
    no session for the day or cannot be read: no session time is assumed here.
    `cache` holds one answer per day for the length of one history request.
    """
    key = (day, exchange)
    if key not in cache:
        window = None
        calendar_exchange = _CALENDAR_EXCHANGE.get(exchange, exchange)
        try:
            for row in get_market_timings_for_date(day) or []:
                if row.get("exchange") == calendar_exchange and row.get("start_time") and row.get("end_time"):
                    window = (int(row["start_time"]) // 1000, int(row["end_time"]) // 1000)
                    break
        except Exception:
            logger.exception(f"Market timings for {day} could not be read")
        cache[key] = window
    return cache[key]


def keep_session_candles(df: pd.DataFrame, exchange: str, interval: str) -> pd.DataFrame:
    """Keep only the intraday candles that belong to the exchange's session.

    Nubra sends more than the session: the pre-open discovered price as a flat
    candle (RELIANCE 11-12-2026 09:09), one tick at 09:14:59, a flat candle every
    minute from 08:50 for an index, and from 7 December 2026 the closing session
    after 15:30 (1m to 15:39, a 5m candle at 15:35, a 15m candle at 15:30). The
    chart builds 10m, 45m, 2h, 3h and 4h from these and refuses the whole series
    when one source candle starts outside the session ("Unknown source candle
    boundaries"). So a candle that ends at or before the open, or starts at or
    after the close, is left out, and a candle that starts before the open but
    runs past it holds session trades and is moved to the open (the 1h candle at
    14:00 on the Muhurat session of 8 November, which opens at 14:20). A day the
    calendar does not cover keeps every candle, and so does a daily, weekly or
    monthly one.
    """
    length = _INTRADAY_SECONDS.get(interval)
    if length is None or df.empty:
        return df
    windows: dict = {}
    stamps = []
    keep = []
    for ts in df["timestamp"]:
        ts = int(ts)
        window = _session_window_epoch(pd.Timestamp(ts + _IST_OFFSET_SECONDS, unit="s").date(), exchange, windows)
        if window is None:
            stamps.append(ts)
            keep.append(True)
            continue
        opened, closed = window
        keep.append(ts + length > opened and ts < closed)
        stamps.append(max(ts, opened))
    out = df.assign(timestamp=stamps)[keep]
    if not out["timestamp"].is_unique:
        # A candle moved to the open can meet one already there.
        out = out.groupby("timestamp", as_index=False).agg(
            {"close": "last", "high": "max", "low": "min", "open": "first", "volume": "sum", "oi": "last"}
        )
    return out.reset_index(drop=True)


def _not_in_master_contract(symbol: str, exchange: str) -> str:
    return (
        f"{symbol} on {exchange} is not in the symbol list. "
        "Check the symbol, or download the master contract again."
    )


def _not_known_to_nubra(symbol: str, exchange: str) -> str:
    return (
        f"Nubra has no market data for {symbol} on {exchange}. "
        "Download the master contract again if the symbol is still traded."
    )


def _post_read(client: httpx.Client, url: str, headers: dict, payload: str) -> httpx.Response:
    """POST a market data read, sending it once more when its answer is lost.

    On Windows the shared HTTP/2 connection can lose an answer (WinError 10035).
    The shared client repeats a lost GET but never a POST, which could be an
    order. Nubra's market data is read by POST, and nothing here sends an order.
    """
    try:
        return client.post(url, headers=headers, content=payload)
    except (httpx.ReadError, httpx.RemoteProtocolError) as lost:
        logger.warning(f"Nubra's answer was lost ({lost}); asking again")
        return client.post(url, headers=headers, content=payload)


def get_api_response(endpoint, auth, method="GET", payload=""):
    """Helper function to make API calls to Nubra with 429 rate limit handling."""
    AUTH_TOKEN = auth

    # Get the shared httpx client with connection pooling
    client = get_httpx_client()

    headers = get_nubra_headers(AUTH_TOKEN)

    if isinstance(payload, dict):
        payload = json.dumps(payload)

    url = get_url(endpoint)

    max_retries = 3
    base_delay = 1.0

    for attempt in range(max_retries):
        try:
            if method == "GET":
                response = client.get(url, headers=headers)
            elif method == "POST":
                response = _post_read(client, url, headers, payload)
            else:
                response = client.request(method, url, headers=headers, content=payload)

            # Handle rate limiting with exponential backoff
            if response.status_code == 429:
                delay = base_delay * (2 ** attempt)
                logger.warning(
                    f"Rate limit hit (429) on {endpoint}, retrying in {delay:.1f}s "
                    f"(attempt {attempt + 1}/{max_retries})"
                )
                if attempt < max_retries - 1:
                    time.sleep(delay)
                    continue
                else:
                    logger.error(f"Rate limit exceeded after {max_retries} retries on {endpoint}")
                    raise Exception(f"Rate limit exceeded on {endpoint}. Please reduce request frequency.")

            # Add status attribute for compatibility with the existing codebase
            response.status = response.status_code

            # Nubra answers 440, and Market Data V2 also 401, once the session has
            # ended. Both need a new login rather than a retry.
            if response.status_code in (401, SESSION_EXPIRED_STATUS):
                logger.error(f"Nubra session expired (HTTP {response.status_code}) on {endpoint}")
                raise NubraSessionExpired()

            if response.status_code == 403:
                logger.debug("Debug - API returned 403 Forbidden")
                logger.debug(f"Debug - Response text: {response.text}")
                raise Exception("Authentication failed. Please check your auth token.")

            answer = json.loads(response.text)
            if response.status_code == 400 and endpoint.startswith("/marketdata/v2/"):
                raise v2.NubraRequestRefused(answer.get("error") or "the request is invalid")
            return answer
        except json.JSONDecodeError:
            logger.error(f"Debug - Failed to parse response. Status code: {response.status_code}")
            logger.debug(f"Debug - Response text: {response.text}")
            raise Exception(f"Failed to parse API response (status {response.status_code})")


class BrokerData:
    def __init__(self, auth_token):
        """Initialize Nubra data handler with authentication token"""
        self.auth_token = auth_token
        # Map OpenAlgo timeframe format to Nubra intervals
        # Nubra supports: 1s, 1m, 2m, 3m, 5m, 15m, 30m, 1h, 1d, 1w, 1mt
        self.timeframe_map = {
            # Seconds
            "1s": "1s",
            # Minutes
            "1m": "1m",
            "2m": "2m",
            "3m": "3m",
            "5m": "5m",
            "15m": "15m",
            "30m": "30m",
            # Hours
            "1h": "1h",
            # Daily
            "D": "1d",
            # Weekly
            "W": "1w",
            # Monthly
            "M": "1mt",
        }

    def _post(self, endpoint: str, body: dict) -> dict:
        """Send one Market Data V2 request with this session."""
        return get_api_response(endpoint, self.auth_token, "POST", body)

    def _read_one(self, symbol: str, exchange: str, levels: int) -> tuple[dict, int]:
        """One symbol's raw V2 quote and open interest, or an error naming what to do."""
        instrument = v2.resolve(symbol, exchange)
        if instrument is None:
            raise v2.NubraMarketDataError(_not_in_master_contract(symbol, exchange))
        items = v2.read_items(self._post, [instrument], levels)
        if instrument not in items:
            raise v2.NubraMarketDataError(_not_known_to_nubra(symbol, exchange))
        open_interest = v2.read_open_interest(self._post, items)
        return items[instrument], open_interest.get(instrument, 0)

    def get_quotes(self, symbol: str, exchange: str) -> dict:
        """
        Get the latest quote for a symbol, during the session and after it.

        Args:
            symbol: Trading symbol
            exchange: Exchange (e.g., NSE, BSE, NFO, BFO, MCX, NSE_INDEX, BSE_INDEX)
        Returns:
            dict: bid, ask, open, high, low, ltp, prev_close, volume and oi
        """
        item, open_interest = self._read_one(symbol, exchange, levels=1)
        return v2.to_quote(item, open_interest)

    def get_multiquotes(self, symbols: list) -> list:
        """
        Get the latest quotes for many symbols, up to 500 in one request.

        Args:
            symbols: List of dicts with 'symbol' and 'exchange' keys
                     Example: [{'symbol': 'SBIN', 'exchange': 'NSE'}, ...]
        Returns:
            list: One entry per symbol, in the order asked, with its quote under
                  'data', or an 'error' for a symbol that could not be read:
                  [{'symbol': 'SBIN', 'exchange': 'NSE', 'data': {...}}, ...]
        """
        asked = [
            (s["symbol"], s["exchange"], v2.resolve(s["symbol"], s["exchange"])) for s in symbols
        ]
        items = v2.read_items(self._post, [i for _, _, i in asked if i is not None], levels=1)
        open_interest = v2.read_open_interest(self._post, items)

        results = []
        for symbol, exchange, instrument in asked:
            row = {"symbol": symbol, "exchange": exchange}
            if instrument is None:
                row["error"] = _not_in_master_contract(symbol, exchange)
            elif instrument not in items:
                row["error"] = _not_known_to_nubra(symbol, exchange)
            else:
                row["data"] = v2.to_quote(items[instrument], open_interest.get(instrument, 0))
            results.append(row)
        return results

    def _process_quotes_batch(self, symbols: list) -> list:
        """
        Deprecated: This was an Angel-specific batch method.
        Redirecting to get_multiquotes for compatibility.
        """
        return self.get_multiquotes(symbols)

    def get_history(
        self, symbol: str, exchange: str, interval: str, start_date: str, end_date: str
    ) -> pd.DataFrame:
        """
        Get historical candles for a symbol.

        Args:
            symbol: Trading symbol
            exchange: Exchange (e.g., NSE, BSE, NFO, BFO, MCX, NSE_INDEX, BSE_INDEX)
            interval: Candle interval (1s, 1m, 2m, 3m, 5m, 15m, 30m, 1h, D, W, M)
            start_date: Start date (YYYY-MM-DD)
            end_date: End date (YYYY-MM-DD)
        Returns:
            pd.DataFrame: Historical data with columns [close, high, low, open, timestamp, volume, oi]
        """
        if interval not in self.timeframe_map:
            supported = ", ".join(self.timeframe_map)
            raise v2.NubraMarketDataError(
                f"Nubra has no {interval} candles. Choose one of: {supported}."
            )
        instrument = v2.resolve(symbol, exchange)
        if instrument is None:
            raise v2.NubraMarketDataError(_not_in_master_contract(symbol, exchange))

        sessions: dict = {}
        windows = history_v2.split_range(
            interval,
            pd.to_datetime(start_date).date(),
            pd.to_datetime(end_date).date(),
            lambda day: _session_window_epoch(day, exchange, sessions),
        )
        df = history_v2.read_candles(
            self._post, instrument, interval, self.timeframe_map[interval], windows
        )
        df = keep_session_candles(df, exchange, interval)
        logger.info(f"Nubra history: {len(df)} {interval} candles for {symbol} on {exchange}")
        return df

    def get_oi_history(
        self, symbol: str, exchange: str, interval: str, start_date: str, end_date: str
    ) -> pd.DataFrame:
        """
        Get historical OI data for given symbol.
        
        Note: Nubra's API does not provide a separate OI data endpoint.
        This method returns an empty DataFrame to maintain API compatibility.
        
        Args:
            symbol: Trading symbol
            exchange: Exchange (e.g., NFO, BFO, CDS, MCX)
            interval: Candle interval
            start_date: Start date (YYYY-MM-DD)
            end_date: End date (YYYY-MM-DD)
        Returns:
            pd.DataFrame: Empty DataFrame with columns [timestamp, oi]
        """
        logger.info(f"OI history not available from Nubra API for {symbol}")
        return pd.DataFrame(columns=["timestamp", "oi"])

    def get_depth(self, symbol: str, exchange: str) -> dict:
        """
        Get five levels of market depth for a symbol.

        An index has no order book, so its levels are empty and its prices are filled.

        Args:
            symbol: Trading symbol
            exchange: Exchange (e.g., NSE, BSE, NFO, BFO, MCX, NSE_INDEX, BSE_INDEX)
        Returns:
            dict: Market depth data with bids, asks and other details
        """
        item, open_interest = self._read_one(symbol, exchange, levels=v2.DEPTH_LEVELS)
        return v2.to_depth(item, open_interest)

    def get_intervals(self) -> list:
        """
        Get list of supported intervals for historical data.
        
        Based on Nubra API: 1s, 1m, 2m, 3m, 5m, 15m, 30m, 1h, 1d, 1w
        OpenAlgo supported: 1m, 3m, 5m, 15m, 30m, 1h, D
        
        Returns:
            list: List of supported interval strings
        """
        return list(self.timeframe_map.keys())


