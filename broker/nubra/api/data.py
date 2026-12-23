import json
import time
from datetime import date, timedelta

import pandas as pd

from broker.nubra.api import market_data_v2 as v2
from broker.nubra.api.baseurl import (
    SESSION_EXPIRED_STATUS,
    NubraSessionExpired,
    get_nubra_headers,
    get_url,
)
from database.market_calendar_db import get_market_timings_for_date
from database.token_db import get_br_symbol
from utils.httpx_client import get_httpx_client
from utils.logging import get_logger

logger = get_logger(__name__)

#: Index history follows its exchange's session in the market calendar.
_CALENDAR_EXCHANGE = {"NSE_INDEX": "NSE", "BSE_INDEX": "BSE"}

#: Length of one candle, in seconds, for each intraday interval Nubra serves.
_IST_OFFSET_SECONDS = 19800

#: What Nubra's timeseries rejection says when the window holds no candles.
_NO_CANDLES_REJECTION = "not found in data"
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
                response = client.post(url, headers=headers, content=payload)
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
        Get historical data for given symbol using Nubra's timeseries API.
        
        Data is fetched in chunks based on interval:
        - Intraday (1s to 1h): 30-day chunks (API limit: 3 months)
        - Daily: 365-day chunks (API limit: 10 years)
        - Weekly/Monthly: 1000-day chunks (API limit: 10 years)
        
        Args:
            symbol: Trading symbol
            exchange: Exchange (e.g., NSE, BSE, NFO, BFO, CDS, MCX, NSE_INDEX, BSE_INDEX)
            interval: Candle interval (1s, 1m, 2m, 3m, 5m, 15m, 30m, 1h, D, W, M)
            start_date: Start date (YYYY-MM-DD)
            end_date: End date (YYYY-MM-DD)
        Returns:
            pd.DataFrame: Historical data with columns [close, high, low, open, timestamp, volume, oi]
        """
        try:
            # Convert symbol to broker format
            br_symbol = get_br_symbol(symbol, exchange)
            logger.debug(f"Debug - Broker Symbol: {br_symbol}")

            # Check for unsupported timeframes
            if interval not in self.timeframe_map:
                supported = list(self.timeframe_map.keys())
                raise Exception(
                    f"Timeframe '{interval}' is not supported by Nubra. Supported timeframes are: {', '.join(supported)}"
                )

            # Determine instrument type based on exchange
            # Nubra supports: NSE, BSE, NFO, BFO, MCX, NSE_INDEX, BSE_INDEX
            # For NFO/BFO, Nubra expects exchange=NSE/BSE with type=FUT/OPT
            if exchange == "NSE_INDEX":
                instrument_type = "INDEX"
                api_exchange = "NSE"
            elif exchange == "BSE_INDEX":
                instrument_type = "INDEX"
                api_exchange = "BSE"
            elif exchange == "NFO":
                # NFO maps to NSE with FUT/OPT type
                if "CE" in symbol or "PE" in symbol:
                    instrument_type = "OPT"
                else:
                    instrument_type = "FUT"
                api_exchange = "NSE"  # Nubra expects NSE for F&O
            elif exchange == "BFO":
                # BFO maps to BSE with FUT/OPT type
                if "CE" in symbol or "PE" in symbol:
                    instrument_type = "OPT"
                else:
                    instrument_type = "FUT"
                api_exchange = "BSE"  # Nubra expects BSE for F&O
            elif exchange == "MCX":
                # MCX commodities are all derivatives (FUT/OPT); exchange stays MCX
                if "CE" in symbol or "PE" in symbol:
                    instrument_type = "OPT"
                else:
                    instrument_type = "FUT"
                api_exchange = "MCX"
            elif exchange in ["NSE", "BSE"]:
                instrument_type = "STOCK"
                api_exchange = exchange
            else:
                raise Exception(f"Exchange '{exchange}' is not supported by Nubra. Supported exchanges: NSE, BSE, NFO, BFO, MCX, NSE_INDEX, BSE_INDEX")

            # Indices carry no traded volume, and Nubra rejects the whole query
            # with {"error": "invalid field tick_volume"} if it is requested for
            # type=INDEX. The only volume field an INDEX accepts is
            # cumulative_volume, which is a running day total rather than a
            # per-candle figure, so asking for it would poison the volume
            # column - leave index candles at volume 0 instead.
            fields = ["open", "high", "low", "close"]
            if instrument_type != "INDEX":
                fields.append("tick_volume")
            # Open interest is a plain count (not paise) and exists for futures
            # and options on NSE, BSE and MCX (verified live 14-12-2026).
            if instrument_type in ("FUT", "OPT"):
                fields.append("cumulative_oi")

            # Convert dates to datetime objects
            from_date = pd.to_datetime(start_date)
            to_date = pd.to_datetime(end_date)

            # Set chunk size based on interval
            # Nubra limits: intraday = 3 months, daily+ = 10 years
            chunk_limits = {
                # Nubra refuses a query below 1m whose start and end fall on
                # different dates, so second data is fetched one day at a time.
                "1s": 1,
                "1m": 30,     # 30 days for minute data
                "2m": 30,
                "3m": 60,
                "5m": 60,
                "15m": 60,
                "30m": 90,
                "1h": 90,     # 90 days for hourly
                "D": 3650,    # Nubra serves daily candles up to 10 years in one query
                "W": 1000,    # ~3 years for weekly
                "M": 1500,    # ~4 years for monthly
            }
            chunk_days = chunk_limits.get(interval, 30)

            # Initialize list to store all candle data
            all_candles = {}

            # Most recent failure seen while chunking, as (kind, message). A
            # chunk that fails is not fatal on its own -- a long range can
            # legitimately span dates the contract did not trade -- but a run
            # that collects no candles at all and saw a failure must not
            # masquerade as an empty range.
            #
            # One ordered slot rather than one per kind: a rejection is Nubra
            # refusing the query while an exception is a local or transport
            # failure on our side, and reporting the wrong one sends
            # troubleshooting to the wrong system. Keeping them in separate
            # variables meant an early rejected chunk permanently outranked a
            # later connection failure, so the newest failure wins here.
            last_failure = None

            # Process data in chunks
            current_start = from_date
            while current_start <= to_date:
                # Calculate chunk end date
                current_end = min(current_start + timedelta(days=chunk_days - 1), to_date)

                # Ask for the whole UTC day rather than clipping to a session
                # window. The window this code used to send -- 03:45 to 10:00
                # UTC, i.e. 09:15 to 15:30 IST -- is the NSE cash session, so it
                # silently truncated every exchange that trades outside it: MCX
                # runs 09:00 to 23:30 IST, losing its first 15 minutes and its
                # entire evening session. Nubra only returns candles that
                # actually exist, so a wider window costs nothing and there is
                # no session table to keep in sync with exchange circulars.
                chunk_start = current_start.normalize()
                chunk_end = current_end.normalize() + timedelta(days=1) - timedelta(seconds=1)

                # Never ask beyond the present. pd.Timestamp.utcnow() is the
                # real UTC clock; the previous "local time minus 5:30" only
                # produced UTC on a server whose own timezone was IST.
                now_utc = pd.Timestamp.utcnow().tz_localize(None)
                if chunk_end > now_utc:
                    chunk_end = now_utc

                # A wholly future chunk would invert the range; stop instead of
                # asking Nubra for a window that ends before it starts.
                if chunk_end <= chunk_start:
                    logger.debug(
                        f"Debug - Skipping future chunk {current_start.date()} to {current_end.date()}"
                    )
                    break

                # Format dates as ISO strings
                start_iso = chunk_start.strftime("%Y-%m-%dT%H:%M:%S.000Z")
                end_iso = chunk_end.strftime("%Y-%m-%dT%H:%M:%S.000Z")

                logger.debug(f"Debug - Fetching chunk from {start_iso} to {end_iso}")

                # Build Nubra timeseries request payload
                payload = {
                    "query": [
                        {
                            "exchange": api_exchange,
                            "type": instrument_type,
                            "values": [br_symbol],
                            "fields": fields,
                            "startDate": start_iso,
                            "endDate": end_iso,
                            "interval": self.timeframe_map[interval],
                            "intraDay": False,
                            "realTime": False
                        }
                    ]
                }

                try:
                    # Make API call to Nubra's timeseries endpoint
                    response = get_api_response(
                        "/charts/timeseries",
                        self.auth_token,
                        "POST",
                        payload,
                    )

                    logger.debug(f"Nubra timeseries raw response: {json.dumps(response, indent=2) if isinstance(response, dict) else response}")

                    # Parse response. Anything that is not a "charts" envelope is
                    # a rejection - surface it, otherwise a malformed query looks
                    # identical to a genuinely empty range and the caller only
                    # ever sees "no data".
                    if (
                        isinstance(response, dict)
                        and response.get("error")
                        and _NO_CANDLES_REJECTION in str(response.get("error")).lower()
                    ):
                        # A window before the contract's first trading day comes
                        # back as an error naming a field "not found in data"
                        # (NIFTY29DEC26FUT before 30-09-2026), not as an empty
                        # series. It is a range with no candles, so it is
                        # skipped like one: raising it made the chart's request
                        # for older history fail with "History".
                        logger.debug(
                            f"Nubra has no candles for {br_symbol} from {start_iso} to {end_iso}"
                        )
                    elif isinstance(response, dict) and response.get("error"):
                        last_failure = ("rejection", str(response.get("error")))
                        logger.error(
                            f"Nubra timeseries rejected {br_symbol} "
                            f"({api_exchange}/{instrument_type}, {start_iso} to {end_iso}): "
                            f"{last_failure[1]}"
                        )
                    if response and response.get("message") == "charts":
                        result = response.get("result", [])
                        if result:
                            values_array = result[0].get("values", [])
                            symbol_data = None
                            for val in values_array:
                                if br_symbol in val:
                                    symbol_data = val[br_symbol]
                                    break

                            if symbol_data:
                                # Extract OHLCV arrays
                                open_data = symbol_data.get("open", [])
                                high_data = symbol_data.get("high", [])
                                low_data = symbol_data.get("low", [])
                                close_data = symbol_data.get("close", [])
                                volume_data = symbol_data.get("tick_volume", []) or symbol_data.get("cumulative_volume", [])
                                oi_data = symbol_data.get("cumulative_oi", [])

                                # Process each field and merge into all_candles
                                for item in open_data:
                                    ts = item.get("ts", 0)
                                    if ts not in all_candles:
                                        all_candles[ts] = {"timestamp": ts, "open": 0, "high": 0, "low": 0, "close": 0, "volume": 0}
                                    all_candles[ts]["open"] = float(item.get("v", 0)) / 100

                                for item in high_data:
                                    ts = item.get("ts", 0)
                                    if ts not in all_candles:
                                        all_candles[ts] = {"timestamp": ts, "open": 0, "high": 0, "low": 0, "close": 0, "volume": 0}
                                    all_candles[ts]["high"] = float(item.get("v", 0)) / 100

                                for item in low_data:
                                    ts = item.get("ts", 0)
                                    if ts not in all_candles:
                                        all_candles[ts] = {"timestamp": ts, "open": 0, "high": 0, "low": 0, "close": 0, "volume": 0}
                                    all_candles[ts]["low"] = float(item.get("v", 0)) / 100

                                for item in close_data:
                                    ts = item.get("ts", 0)
                                    if ts not in all_candles:
                                        all_candles[ts] = {"timestamp": ts, "open": 0, "high": 0, "low": 0, "close": 0, "volume": 0}
                                    all_candles[ts]["close"] = float(item.get("v", 0)) / 100

                                for item in volume_data:
                                    ts = item.get("ts", 0)
                                    if ts in all_candles:
                                        all_candles[ts]["volume"] = int(item.get("v", 0))

                                for item in oi_data:
                                    ts = item.get("ts", 0)
                                    if ts in all_candles:
                                        all_candles[ts]["oi"] = int(item.get("v", 0))

                                logger.debug(f"Debug - Chunk received {len(close_data)} candles")

                except NubraSessionExpired:
                    # Not a per-chunk failure -- every remaining chunk would
                    # fail the same way, and swallowing it would hand back an
                    # empty DataFrame that reads as "no data for this range".
                    raise

                except Exception as chunk_error:
                    last_failure = ("exception", str(chunk_error))
                    logger.error(f"Debug - Error fetching chunk {current_start} to {current_end}: {chunk_error}")

                # Move to next chunk
                current_start = current_end + timedelta(days=1)

                # Rate limit: 60 req/min = 1 req/sec (Nubra historical data limit)
                if current_start <= to_date:
                    time.sleep(1.0)

            # If no data was found, return empty DataFrame -- unless the run
            # only came up empty because Nubra rejected the query, in which case
            # the caller needs the reason rather than a silent empty result.
            if not all_candles:
                if last_failure:
                    kind, detail = last_failure
                    lead = (
                        "Nubra rejected the historical data request for"
                        if kind == "rejection"
                        else "Failed to fetch historical data for"
                    )
                    raise Exception(f"{lead} {symbol} ({exchange}, {interval}): {detail}")
                logger.debug("Debug - No data received from API")
                return pd.DataFrame(columns=["close", "high", "low", "open", "timestamp", "volume", "oi"])

            # Convert dictionary to list and sort by timestamp
            candles = list(all_candles.values())
            candles.sort(key=lambda x: x["timestamp"])

            # Create DataFrame
            df = pd.DataFrame(candles)

            # Convert nanosecond timestamp to datetime
            df["timestamp"] = pd.to_datetime(df["timestamp"], unit="ns")

            # For daily/weekly/monthly intervals, normalize to midnight (start of day)
            if interval in ["D", "W", "M"]:
                df["timestamp"] = df["timestamp"].dt.normalize()

            # Convert to Unix epoch (seconds)
            df["timestamp"] = df["timestamp"].astype("int64") // 10**9

            # Open interest comes from cumulative_oi for futures and options; a
            # candle without one, and every cash or index candle, carries 0.
            if "oi" not in df.columns:
                df["oi"] = 0
            df["oi"] = df["oi"].fillna(0)

            # Ensure proper column types
            numeric_columns = ["open", "high", "low", "close", "volume"]
            df[numeric_columns] = df[numeric_columns].apply(pd.to_numeric)
            # Nubra's tick volume can go negative (ALUMINI31DEC26FUT 5m on
            # 23-11-2026 21:45 held -1,387,600). The chart refuses a series with
            # one negative volume ("History contains an invalid candle") on every
            # interval that reads it, so the volume is 0 and the prices stay.
            df["volume"] = df["volume"].clip(lower=0)
            df["oi"] = df["oi"].astype(int)

            # Sort by timestamp and remove duplicates
            df = (
                df.sort_values("timestamp")
                .drop_duplicates(subset=["timestamp"])
                .reset_index(drop=True)
            )

            # Reorder columns to match OpenAlgo REST API format
            df = df[["close", "high", "low", "open", "timestamp", "volume", "oi"]]

            df = keep_session_candles(df, exchange, interval)

            logger.info(f"Debug - Received {len(df)} candles for {symbol}")
            return df

        except NubraSessionExpired:
            # Keep the type intact so callers can tell "log in again" apart
            # from an ordinary data-fetch failure.
            raise

        except Exception as e:
            logger.error(f"Debug - Error: {str(e)}")
            raise Exception(f"Error fetching historical data: {str(e)}")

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


