import asyncio
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from datetime import datetime, timedelta

import httpx
import pandas as pd

from broker.definedge.api.baseurl import DATA_URL, get_url
from broker.definedge.api.rate_limiter import MIN_INTERVAL, rate_limited_request
from database.token_db import get_br_symbol, get_token
from utils import runtime
from utils.broker_backpressure import BrokerBusyError
from utils.logging import get_logger
from utils.shared_executors import get_executor
from utils.thread_safe_cache import LockedTTLCache

# Which quote fan-out this process uses. asyncio.run() cannot run under
# eventlet's monkey-patched loop, so production has always taken the thread
# pool path; only the dev server takes the asyncio one. The gthread worker
# stays on the thread pool too: production must not switch to a path it has
# never run. utils.runtime answers both questions without importing eventlet.
USE_ASYNC = not (runtime.is_monkey_patched() or runtime.gthread_active())

logger = get_logger(__name__)

# Threads in the shared pool for quotes and OI backfill. The per-call pools it
# replaces were capped at the same ten; pacing is rate_limiter's job.
QUOTE_POOL_SIZE = 10


def _quote_pool(tasks: int):
    """The executor for one fan-out of ``tasks`` calls, as a context manager.

    Under the gthread worker it is one process-wide pool, which the ``with``
    block must not shut down: a pool per call started real OS threads for
    every batch of every request. Under eventlet and on the development server
    it is a pool of its own per call, sized as before, so no threads outlive
    the call and the health monitor counts what it always counted.
    """
    if runtime.gthread_active():
        return nullcontext(get_executor("definedge-quotes", QUOTE_POOL_SIZE))
    return ThreadPoolExecutor(max_workers=max(1, min(tasks, QUOTE_POOL_SIZE)))


def authenticate_broker(api_token, api_secret, otp):
    """
    Authenticate with DefinedGe Securities broker
    Returns: (auth_token, error_message)
    """
    try:
        from broker.definedge.api.auth_api import authenticate_broker as auth_broker

        return auth_broker(api_token, api_secret, otp)
    except Exception as e:
        logger.error(f"Authentication failed: {e}")
        return None, str(e)


def get_quotes(symbol, exchange, auth_token):
    """Get real-time quotes for a symbol"""
    try:
        api_session_key, susertoken, api_token = auth_token.split(":::")

        # Use httpx client for consistency
        from utils.httpx_client import get_httpx_client

        client = get_httpx_client()

        # Get token for the symbol
        from database.token_db import get_token

        token_id = get_token(symbol, exchange)

        logger.debug(f"Getting quotes for {symbol} ({exchange}) with token: {token_id}")

        # Handle index symbols - map to their respective exchanges
        api_exchange = exchange
        if exchange == "NSE_INDEX":
            api_exchange = "NSE"
        elif exchange == "BSE_INDEX":
            api_exchange = "BSE"
        elif exchange == "MCX_INDEX":
            api_exchange = "MCX"

        headers = {"Authorization": api_session_key}

        # Definedge quotes endpoint: /quotes/{exchange}/{token}
        url = get_url(f"/quotes/{api_exchange}/{token_id}")

        response = rate_limited_request(client, "GET", url, headers=headers)

        logger.debug(f"Quotes API Response Status: {response.status_code}")

        if response.status_code != 200:
            logger.error(
                f"Quotes API error: Status {response.status_code}, Response: {response.text}"
            )
            return {"status": "error", "message": f"API returned status {response.status_code}"}

        logger.debug(f"Quotes API Response: {response.text}")

        return response.json()

    except BrokerBusyError:
        raise
    except Exception as e:
        logger.error(f"Error getting quotes: {e}")
        return {"status": "error", "message": str(e)}


# --- Open Interest backfill ---
# Definedge's REST quotes API returns NO open interest field (confirmed against
# both the API docs and live derivative responses). OI is only available from
# the websocket touchline feed and from the historical data API's OI column.
# For REST consumers (option chain, OI tracker, multiquotes) we backfill OI
# from the last minute candle of the history API, cached briefly per token.
_DERIVATIVE_EXCHANGES = {"NFO", "BFO", "MCX", "CDS", "BCD"}
_OI_CACHE_TTL = 60.0  # seconds
# Most tokens whose OI is remembered at once. An option chain is a few hundred
# tokens, and the worker never restarts, so entries expire and are evicted
# rather than accumulating one per contract ever quoted.
_OI_CACHE_MAXSIZE = 4096
_oi_cache = LockedTTLCache(maxsize=_OI_CACHE_MAXSIZE, ttl=_OI_CACHE_TTL)  # {(segment, token): oi}

# History chunks are retried on transient failures - dropping one silently
# removes up to a full chunk (30 days of 1m candles) from the series.
CHUNK_FETCH_ATTEMPTS = 3
CHUNK_RETRY_BACKOFF = 0.5  # seconds; grows 0.5, 1.0 between attempts
# 4xx is normally terminal (expired session, unknown token), but 408 Request
# Timeout and 425 Too Early are timing rather than client error, and this loop is
# their only handler - rate_limited_request passes both straight through.
# 429 is deliberately absent: rate_limited_request already owns it with four
# requests and 1/2/4s backoff that honors Retry-After. Retrying it again here
# would issue twelve requests against an endpoint asking us to slow down, on a
# weaker 0.5s backoff than the one that just failed.
_TRANSIENT_4XX = {408, 425}

# Session open per segment, used as the resampling origin. Definedge serves
# NSE/BSE/NFO/BFO (09:15) plus CDS/MCX (09:00); commodity and currency segments
# open on the hour, so resampling them from a 09:15 origin buckets the
# 09:00-09:14 candles into a bar stamped before the market opened.
_SESSION_OPEN_MINUTE = {"MCX": 0, "MCX_INDEX": 0, "CDS": 0, "BCD": 0, "NCDEX": 0}
_DEFAULT_SESSION_OPEN_MINUTE = 15  # NSE/BSE/NFO/BFO open at 09:15


def fetch_latest_oi(segment, token, api_session_key):
    """Fetch latest open interest for a derivative from its last minute candle.

    Returns 0 if OI cannot be determined (equity tokens, API errors, no data).
    """
    cached = _oi_cache.get((segment, token))
    if cached is not None:
        return cached

    oi = 0
    try:
        from utils.httpx_client import get_httpx_client

        client = get_httpx_client()
        now = datetime.now()
        # 4-day window survives weekends/holiday clusters; we only read the last row
        from_str = (now - timedelta(days=4)).strftime("%d%m%Y") + "0915"
        to_str = now.strftime("%d%m%Y%H%M")
        url = f"{DATA_URL}/history/{segment}/{token}/minute/{from_str}/{to_str}"

        response = rate_limited_request(
            client, "GET", url, headers={"Authorization": api_session_key}
        )
        if response.status_code == 200:
            text = response.text.strip()
            if text:
                # CSV row: Dateandtime, Open, High, Low, Close, Volume, OI
                last_row = text.rsplit("\n", 1)[-1].split(",")
                if len(last_row) >= 7:
                    oi = int(float(last_row[6]))
    except BrokerBusyError:
        # Refused by the rate limiter (gthread only): the quote stands with an
        # OI of 0, as for any failure here, but nothing is cached, so the next
        # refresh asks again instead of showing 0 for a minute.
        logger.debug(f"OI backfill for {segment}/{token} refused by the rate limiter")
        return 0
    except Exception as e:
        logger.debug(f"OI backfill failed for {segment}/{token}: {e}")

    _oi_cache[(segment, token)] = oi
    return oi


def get_security_info(symbol, exchange, auth_token):
    """Get security information via GET /securityinfo/{exchange}/{token}"""
    try:
        api_session_key, susertoken, api_token = auth_token.split(":::")

        from utils.httpx_client import get_httpx_client

        client = get_httpx_client()

        token_id = get_token(symbol, exchange)
        if not token_id:
            return {"status": "error", "message": f"Could not resolve token for {symbol}"}

        headers = {"Authorization": api_session_key}
        url = get_url(f"/securityinfo/{exchange}/{token_id}")

        response = rate_limited_request(client, "GET", url, headers=headers)
        return response.json()

    except Exception as e:
        logger.error(f"Error getting security info: {e}")
        return {"status": "error", "message": str(e)}


def get_margin_info(auth_token, basket_payload):
    """Get order margin for a basket of orders via POST /margin.

    basket_payload must follow the API's Basket Margin Request format:
    {"basketlists": [{exchange, tradingsymbol, quantity, price, product_type, order_type, price_type}, ...]}
    """
    try:
        api_session_key, susertoken, api_token = auth_token.split(":::")

        from utils.httpx_client import get_httpx_client

        client = get_httpx_client()

        headers = {"Authorization": api_session_key, "Content-Type": "application/json"}

        response = rate_limited_request(
            client, "POST", get_url("/margin"), json=basket_payload, headers=headers
        )
        return response.json()

    except Exception as e:
        logger.error(f"Error getting margin info: {e}")
        return {"status": "error", "message": str(e)}


def get_limits(auth_token):
    """Get account limits"""
    try:
        api_session_key, susertoken, api_token = auth_token.split(":::")

        from utils.httpx_client import get_httpx_client

        client = get_httpx_client()

        headers = {"Authorization": api_session_key}

        response = rate_limited_request(client, "GET", get_url("/limits"), headers=headers)
        return response.json()

    except Exception as e:
        logger.error(f"Error getting limits: {e}")
        return {"status": "error", "message": str(e)}


class BrokerData:
    def __init__(self, auth_token):
        """Initialize DefinedGe data handler with authentication token"""
        self.auth_token = auth_token
        # Map common timeframe format to DefinedGe resolutions
        # Definedge only supports: 1m, 5m, 15m, 30m, 1h, D
        self.timeframe_map = {
            # Minutes
            "1m": "minute",
            "5m": "minute",
            "15m": "minute",
            "30m": "minute",
            # Hours
            "1h": "minute",
            # Daily
            "D": "day",
        }

    def get_quotes(self, symbol: str, exchange: str) -> dict:
        """
        Get real-time quotes for given symbol
        Args:
            symbol: Trading symbol
            exchange: Exchange (e.g., NSE, BSE, NFO, BFO, CDS, MCX)
        Returns:
            dict: Quote data with required fields
        """
        try:
            # Use the updated get_quotes function with correct endpoint
            response = get_quotes(symbol, exchange, self.auth_token)

            logger.debug(f"Raw quotes response: {response}")

            if response.get("status") == "error":
                raise Exception(response.get("message", "Unknown error"))

            # Check if response has SUCCESS status
            if response.get("status") != "SUCCESS":
                raise Exception(f"API returned status: {response.get('status', 'Unknown')}")

            # Map Definedge response fields to OpenAlgo format
            # Definedge fields based on the documentation:
            # - best_bid_price1 -> bid
            # - best_ask_price1 -> ask
            # - day_open -> open
            # - day_high -> high
            # - day_low -> low
            # - ltp -> ltp
            # - Previous close might be calculated or use day_open
            # - volume -> volume
            # - OI is not in equity but might be in derivatives

            # Quotes API has no OI field - backfill from history for derivatives
            oi = 0
            if exchange in _DERIVATIVE_EXCHANGES:
                api_session_key = self.auth_token.split(":::")[0]
                token = get_token(symbol, exchange)
                if token:
                    oi = fetch_latest_oi(exchange, token, api_session_key)

            return {
                "bid": float(response.get("best_bid_price1", 0)),
                "ask": float(response.get("best_ask_price1", 0)),
                "open": float(response.get("day_open", 0)),
                "high": float(response.get("day_high", 0)),
                "low": float(response.get("day_low", 0)),
                "ltp": float(response.get("ltp", 0)),
                "prev_close": float(
                    response.get("day_open", response.get("ltp", 0))
                ),  # Use day_open as prev_close
                "volume": int(response.get("volume") or 0),
                "oi": oi,
            }

        except BrokerBusyError:
            raise
        except Exception as e:
            logger.error(f"Error in get_quotes: {str(e)}")
            raise Exception(f"Error fetching quotes: {str(e)}")

    def get_multiquotes(self, symbols: list) -> list:
        """
        Get real-time quotes for multiple symbols with automatic batching
        Definedge API doesn't have a native multi-quote endpoint, so we use concurrent requests

        Args:
            symbols: List of dicts with 'symbol' and 'exchange' keys
                     Example: [{'symbol': 'SBIN', 'exchange': 'NSE'}, ...]
        Returns:
            list: List of quote data for each symbol with format:
                  [{'symbol': 'SBIN', 'exchange': 'NSE', 'data': {...}}, ...]
        """
        try:
            # Bound concurrency per batch; request pacing itself is handled by
            # the shared per-host rate limiter, so no extra inter-batch sleep
            BATCH_SIZE = 20  # Process 20 symbols per batch

            if len(symbols) > BATCH_SIZE:
                logger.debug(f"Processing {len(symbols)} symbols in batches of {BATCH_SIZE}")
                all_results = []

                for i in range(0, len(symbols), BATCH_SIZE):
                    batch = symbols[i : i + BATCH_SIZE]
                    logger.info(
                        f"Processing batch {i // BATCH_SIZE + 1}: symbols {i + 1} to {min(i + BATCH_SIZE, len(symbols))}"
                    )

                    batch_results = self._process_quotes_batch(batch)
                    all_results.extend(batch_results)

                logger.debug(
                    f"Successfully processed {len(all_results)} quotes in {(len(symbols) + BATCH_SIZE - 1) // BATCH_SIZE} batches"
                )
                return all_results
            else:
                return self._process_quotes_batch(symbols)

        except BrokerBusyError:
            raise
        except Exception as e:
            logger.exception("Error fetching multiquotes")
            raise Exception(f"Error fetching multiquotes: {e}")

    def _fetch_single_quote_sync(
        self, symbol: str, exchange: str, api_exchange: str, token: str, api_session_key: str
    ) -> dict:
        """
        Fetch quote for a single symbol synchronously (for ThreadPoolExecutor)
        """
        try:
            url = get_url(f"/quotes/{api_exchange}/{token}")
            headers = {"Authorization": api_session_key}

            # Use shared httpx client for connection pooling
            from utils.httpx_client import get_httpx_client

            client = get_httpx_client()
            http_response = rate_limited_request(client, "GET", url, headers=headers, timeout=10.0)

            if http_response.status_code != 200:
                return {
                    "symbol": symbol,
                    "exchange": exchange,
                    "error": f"API returned status {http_response.status_code}",
                }

            response = http_response.json()

            if response.get("status") != "SUCCESS":
                return {
                    "symbol": symbol,
                    "exchange": exchange,
                    "error": response.get("status", "Unknown error"),
                }

            return {
                "symbol": symbol,
                "exchange": exchange,
                "data": {
                    "bid": float(response.get("best_bid_price1", 0)),
                    "ask": float(response.get("best_ask_price1", 0)),
                    "open": float(response.get("day_open", 0)),
                    "high": float(response.get("day_high", 0)),
                    "low": float(response.get("day_low", 0)),
                    "ltp": float(response.get("ltp", 0)),
                    "prev_close": float(response.get("day_open", response.get("ltp", 0))),
                    "volume": int(response.get("volume", 0)),
                    "oi": 0,
                },
            }

        except Exception as e:
            return {"symbol": symbol, "exchange": exchange, "error": str(e)}

    async def _fetch_single_quote_async(
        self,
        client: httpx.AsyncClient,
        symbol: str,
        exchange: str,
        api_exchange: str,
        token: str,
        api_session_key: str,
        stagger: float = 0.0,
    ) -> dict:
        """
        Fetch quote for a single symbol asynchronously.
        stagger delays this request so concurrent batch requests stay paced
        without blocking the event loop.
        """
        try:
            if stagger > 0:
                await asyncio.sleep(stagger)

            url = get_url(f"/quotes/{api_exchange}/{token}")
            headers = {"Authorization": api_session_key}

            http_response = await client.get(url, headers=headers)

            if http_response.status_code != 200:
                return {
                    "symbol": symbol,
                    "exchange": exchange,
                    "error": f"API returned status {http_response.status_code}",
                }

            response = http_response.json()

            if response.get("status") != "SUCCESS":
                logger.warning(
                    f"Error fetching quote for {symbol}@{exchange}: {response.get('status', 'Unknown error')}"
                )
                return {
                    "symbol": symbol,
                    "exchange": exchange,
                    "error": response.get("status", "Unknown error"),
                }

            return {
                "symbol": symbol,
                "exchange": exchange,
                "data": {
                    "bid": float(response.get("best_bid_price1", 0)),
                    "ask": float(response.get("best_ask_price1", 0)),
                    "open": float(response.get("day_open", 0)),
                    "high": float(response.get("day_high", 0)),
                    "low": float(response.get("day_low", 0)),
                    "ltp": float(response.get("ltp", 0)),
                    "prev_close": float(response.get("day_open", response.get("ltp", 0))),
                    "volume": int(response.get("volume", 0)),
                    "oi": 0,
                },
            }

        except Exception as e:
            logger.warning(f"Error processing quote for {symbol}@{exchange}: {str(e)}")
            return {"symbol": symbol, "exchange": exchange, "error": str(e)}

    async def _process_quotes_batch_async(self, symbols: list, api_session_key: str) -> list:
        """
        Process a batch of symbols using async httpx
        """
        limits = httpx.Limits(max_connections=100, max_keepalive_connections=100)
        async with httpx.AsyncClient(timeout=10.0, limits=limits) as client:
            tasks = [
                self._fetch_single_quote_async(
                    client,
                    item["symbol"],
                    item["exchange"],
                    item["api_exchange"],
                    item["token"],
                    api_session_key,
                    stagger=i * MIN_INTERVAL,
                )
                for i, item in enumerate(symbols)
            ]
            results = await asyncio.gather(*tasks, return_exceptions=True)

        # Convert exceptions to error dicts
        final_results = []
        for i, result in enumerate(results):
            if isinstance(result, Exception):
                final_results.append(
                    {
                        "symbol": symbols[i]["symbol"],
                        "exchange": symbols[i]["exchange"],
                        "error": str(result),
                    }
                )
            else:
                final_results.append(result)

        return final_results

    def _process_quotes_batch(self, symbols: list) -> list:
        """
        Process a single batch of symbols using concurrent API calls
        Args:
            symbols: List of dicts with 'symbol' and 'exchange' keys (max 10)
        Returns:
            list: List of quote data for the batch
        """
        skipped_symbols = []
        prepared_symbols = []

        # Get auth token
        api_session_key, susertoken, api_token = self.auth_token.split(":::")

        # Step 1: Pre-resolve all tokens sequentially (database access)
        for item in symbols:
            symbol = item["symbol"]
            exchange = item["exchange"]

            token = get_token(symbol, exchange)

            if not token:
                logger.warning(f"Skipping symbol {symbol} on {exchange}: could not resolve token")
                skipped_symbols.append(
                    {"symbol": symbol, "exchange": exchange, "error": "Could not resolve token"}
                )
                continue

            # Map exchange to API format
            api_exchange = exchange
            if exchange == "NSE_INDEX":
                api_exchange = "NSE"
            elif exchange == "BSE_INDEX":
                api_exchange = "BSE"
            elif exchange == "MCX_INDEX":
                api_exchange = "MCX"

            prepared_symbols.append(
                {
                    "symbol": symbol,
                    "exchange": exchange,
                    "api_exchange": api_exchange,
                    "token": token,
                }
            )

        if not prepared_symbols:
            logger.warning("No valid symbols to fetch quotes for")
            return skipped_symbols

        # Step 2: Make concurrent API calls
        # Runtime check: even if USE_ASYNC is True, asyncio.run() will crash
        # if called from within an already-running event loop
        use_async = USE_ASYNC
        if use_async:
            try:
                asyncio.get_running_loop()
                use_async = False
            except RuntimeError:
                pass

        if use_async:
            # Async approach with httpx.AsyncClient
            results = asyncio.run(
                self._process_quotes_batch_async(prepared_symbols, api_session_key)
            )
        else:
            # Thread pool approach, through rate_limited_request's shared pacing
            # and 429 retry; see _quote_pool.
            with _quote_pool(len(prepared_symbols)) as executor:
                futures = [
                    executor.submit(
                        self._fetch_single_quote_sync,
                        item["symbol"],
                        item["exchange"],
                        item["api_exchange"],
                        item["token"],
                        api_session_key,
                    )
                    for item in prepared_symbols
                ]
                results = [f.result() for f in futures]

        # Step 3: Backfill OI for derivative symbols (quotes API carries no OI).
        # fetch_latest_oi caches per token, so repeated chain refreshes are cheap.
        token_map = {item["symbol"]: item for item in prepared_symbols}
        oi_targets = [
            r
            for r in results
            if r.get("data") is not None and r.get("exchange") in _DERIVATIVE_EXCHANGES
        ]
        if oi_targets:
            with _quote_pool(len(oi_targets)) as executor:
                oi_futures = {
                    executor.submit(
                        fetch_latest_oi,
                        token_map[r["symbol"]]["api_exchange"],
                        token_map[r["symbol"]]["token"],
                        api_session_key,
                    ): r
                    for r in oi_targets
                    if r["symbol"] in token_map
                }
                for future, result in oi_futures.items():
                    try:
                        result["data"]["oi"] = future.result()
                    except Exception as e:
                        logger.debug(f"OI backfill failed for {result['symbol']}: {e}")

        return skipped_symbols + results

    def get_history(
        self, symbol: str, exchange: str, interval: str, start_date: str, end_date: str
    ) -> pd.DataFrame:
        """
        Get historical data for given symbol
        Args:
            symbol: Trading symbol
            exchange: Exchange (e.g., NSE, BSE, NFO, BFO, CDS, MCX)
            interval: Candle interval (1m, 3m, 5m, 10m, 15m, 30m, 1h, D)
            start_date: Start date (YYYY-MM-DD)
            end_date: End date (YYYY-MM-DD)
        Returns:
            pd.DataFrame: Historical data with columns [timestamp, open, high, low, close, volume, oi]
        """
        try:
            # Convert symbol to broker format and get token
            br_symbol = get_br_symbol(symbol, exchange)
            token = get_token(symbol, exchange)

            # Field is named `instrument` rather than `token` on purpose: the log
            # sanitizer redacts any `*token=` value as a credential, which would
            # hide the very identifier needed to replay a request upstream.
            logger.debug(
                f"Definedge history request: {symbol}@{exchange} -> brsymbol={br_symbol} "
                f"instrument={token} interval={interval} range={start_date}..{end_date}"
            )

            # Check for unsupported timeframes
            if interval not in self.timeframe_map:
                supported = list(self.timeframe_map.keys())
                logger.warning(
                    f"Timeframe '{interval}' is not supported by Definedge. Supported timeframes are: {', '.join(supported)}"
                )
                # Return empty DataFrame instead of raising exception
                return pd.DataFrame(
                    columns=["close", "high", "low", "open", "timestamp", "volume", "oi"]
                )

            # Convert dates to datetime objects
            from_date = pd.to_datetime(start_date)
            to_date = pd.to_datetime(end_date)

            # For intraday data, span the whole calendar day of each boundary.
            # Anchoring to NSE session hours (09:15-15:30) silently drops candles:
            # MCX runs 09:00-23:30 and CDS/BCD 09:00-17:00, so a 15:30 end cut off
            # the entire evening session on the last requested day, and a 09:15
            # start cut off the 09:00-09:14 candles on the first one.
            if interval != "D":
                from_date = from_date.replace(hour=0, minute=0)

                # If end_date is today, stop at the current time.
                # Anchor "now" to IST wall-clock (not the server's local time) so
                # the client-side clip below stays correct on UTC/non-IST hosts.
                # Definedge candle timestamps are naive IST; comparing them against
                # a server-local now() would truncate the most recent candles by the
                # host's UTC offset (~5.5h of missing data on a UTC deployment).
                current_time = pd.Timestamp.now(tz="Asia/Kolkata").tz_localize(None)
                if to_date.date() == current_time.date():
                    to_date = current_time.replace(second=0, microsecond=0)
                else:
                    # For any other date, run to the end of that day
                    to_date = to_date.replace(hour=23, minute=59)
            else:
                # For daily data, use 00:00
                from_date = from_date.replace(hour=0, minute=0)
                to_date = to_date.replace(hour=0, minute=0)

            # Initialize empty list to store DataFrames
            dfs = []

            # Set chunk size based on interval
            # Definedge limits: Daily (20 years), Intraday (6 months), Tick (2 days)
            # Definedge only supports: 1m, 5m, 15m, 30m, 1h, D
            interval_limits = {
                "1m": 30,  # minute - 30 days per chunk
                "5m": 90,  # 5 minutes - 90 days per chunk
                "15m": 150,  # 15 minutes - 150 days per chunk
                "30m": 180,  # 30 minutes - 180 days per chunk (6 months max)
                "1h": 180,  # 60 minutes - 180 days per chunk (6 months max)
                "D": 365,  # day - 365 days per chunk
            }

            chunk_days = interval_limits.get(interval, 30)

            # Map interval to Definedge timeframe
            # Definedge only accepts 'minute', 'day', or 'tick' as timeframe
            # For all minute-based intervals, we get 1-minute data and resample
            timeframe = self.timeframe_map.get(interval, "day")

            # Get auth token
            api_session_key, susertoken, api_token = self.auth_token.split(":::")

            # Process data in chunks
            current_start = from_date
            while current_start <= to_date:
                # Calculate chunk end date
                current_end = min(current_start + timedelta(days=chunk_days - 1), to_date)

                if interval == "D":
                    next_start = current_end + timedelta(days=1)
                else:
                    # A chunk end must sit at the END of its calendar day.
                    # timedelta arithmetic carries the start time-of-day forward, so
                    # the boundary landed mid-session and every candle after it on the
                    # chunk's last day was never requested - one whole trading day lost
                    # per chunk (30 days for 1m). That hole only became visible once
                    # Definedge started honoring the `to` boundary, which it previously
                    # ignored (see the clip below and issue #1753).
                    current_end = min(current_end.replace(hour=23, minute=59), to_date)
                    next_start = current_end.normalize() + timedelta(days=1)

                # Format dates for Definedge API (ddMMyyyyHHmm)
                from_date_str = current_start.strftime("%d%m%Y%H%M")
                to_date_str = current_end.strftime("%d%m%Y%H%M")

                # Build URL for Definedge historical data API
                # Format: /sds/history/{segment}/{token}/{timeframe}/{from}/{to}
                # Definedge only accepts 'minute', 'day', or 'tick' as timeframe
                # Handle index symbols - NSE_INDEX should be mapped to NSE
                segment = exchange.upper()
                if segment == "NSE_INDEX":
                    segment = "NSE"
                elif segment == "BSE_INDEX":
                    segment = "BSE"
                elif segment == "MCX_INDEX":
                    segment = "MCX"

                url = f"{DATA_URL}/history/{segment}/{token}/{timeframe}/{from_date_str}/{to_date_str}"

                # Log the exact upstream call so a gap can be replayed verbatim in
                # curl/Bruno. The api_session_key is deliberately never logged -
                # only whether one is present.
                logger.debug(
                    f"Definedge history chunk {current_start} -> {current_end} | "
                    f"segment={segment} instrument={token} timeframe={timeframe} "
                    f"from={from_date_str} to={to_date_str} | "
                    f"GET {url} | auth_key_present={bool(api_session_key)}"
                )

                try:
                    # Use httpx client for consistency
                    from utils.httpx_client import get_httpx_client

                    headers = {"Authorization": api_session_key}

                    # Retry transient failures. A dropped chunk is a silent hole of
                    # up to `chunk_days` in the returned series, so a timeout or a
                    # 5xx must not be accepted on the first try. 4xx is terminal
                    # (expired session, unknown token) and is not retried.
                    response = None
                    fetch_error = None
                    for attempt in range(CHUNK_FETCH_ATTEMPTS):
                        try:
                            client = get_httpx_client()
                            response = rate_limited_request(client, "GET", url, headers=headers)
                            if response.status_code == 200:
                                break
                            fetch_error = f"HTTP {response.status_code}: {response.text[:200]}"
                            if (
                                400 <= response.status_code < 500
                                and response.status_code not in _TRANSIENT_4XX
                            ):
                                break
                        except BrokerBusyError:
                            raise
                        except Exception as request_error:
                            response = None
                            fetch_error = str(request_error)
                        if attempt < CHUNK_FETCH_ATTEMPTS - 1:
                            time.sleep(CHUNK_RETRY_BACKOFF * (attempt + 1))

                    if response is None or response.status_code != 200:
                        logger.warning(
                            f"Definedge history chunk {current_start} to {current_end} for "
                            f"{symbol}@{exchange} failed ({fetch_error}); "
                            "these candles will be missing from the result"
                        )
                        current_start = next_start
                        continue

                    # Parse CSV response
                    # Format for day/minute: Dateandtime, Open, High, Low, Close, Volume, OI
                    # Format for tick: UTC(seconds), LTP, LTQ, OI
                    csv_data = response.text.strip()

                    # Row count straight off the wire, before any parsing - this is
                    # what distinguishes an upstream gap from one we introduce.
                    raw_rows = csv_data.count("\n") + 1 if csv_data else 0
                    logger.debug(
                        f"Definedge history response: instrument={token} status={response.status_code} "
                        f"bytes={len(response.text)} raw_rows={raw_rows}"
                    )

                    if not csv_data:
                        logger.debug(
                            f"Debug - Empty response for chunk {current_start} to {current_end}"
                        )
                        current_start = next_start
                        continue

                    # Log first few lines of CSV for debugging
                    csv_lines = csv_data.split("\n")[:5]
                    logger.debug(f"Debug - First few lines of CSV: {csv_lines}")
                    logger.debug(f"Debug - Total lines in CSV: {len(csv_data.split('\n'))}")
                    logger.debug(f"Debug - Timeframe: {timeframe}, Interval: {interval}")

                    # Parse CSV data
                    from io import StringIO

                    if timeframe == "tick":
                        # For tick data: UTC(seconds), LTP, LTQ, OI
                        chunk_df = pd.read_csv(
                            StringIO(csv_data),
                            names=["timestamp", "close", "volume", "oi"],
                            header=None,
                        )
                        # For tick data, we need to set OHLC as same as close
                        chunk_df["open"] = chunk_df["close"]
                        chunk_df["high"] = chunk_df["close"]
                        chunk_df["low"] = chunk_df["close"]
                    else:
                        # For day/minute data: Dateandtime, Open, High, Low, Close, Volume, OI (only 6 columns, no OI for equity)
                        # Check number of columns in the CSV
                        first_line = csv_lines[0] if csv_lines else ""
                        num_columns = len(first_line.split(","))

                        if num_columns == 6:
                            # No OI column (equity data)
                            chunk_df = pd.read_csv(
                                StringIO(csv_data),
                                names=["datetime", "open", "high", "low", "close", "volume"],
                                header=None,
                            )
                            chunk_df["oi"] = 0  # Add OI column with 0 values
                        else:
                            # With OI column (derivatives data)
                            chunk_df = pd.read_csv(
                                StringIO(csv_data),
                                names=["datetime", "open", "high", "low", "close", "volume", "oi"],
                                header=None,
                            )

                        # Convert datetime string to timestamp
                        # Definedge format is ddMMyyyyHHmm (e.g., 010920250915 = 01-09-2025 09:15)
                        # read_csv parses this all-digit column as int64, which strips the
                        # leading zero on single-digit days (1-9): "010620260915" -> 10620260915.
                        # Left-pad back to 12 chars so %d%m%Y%H%M parses; otherwise those
                        # candles parse to NaT and are silently dropped (e.g. all of Jun 1-9).
                        chunk_df["datetime"] = chunk_df["datetime"].astype(str).str.zfill(12)

                        # For daily data, the format is the same as minute data but with 0000 for time
                        if timeframe == "day":
                            # Daily data has format ddMMyyyyHHmm with 0000 for time
                            # e.g., 10920250000 = 01-09-2025 00:00
                            sample_date = chunk_df["datetime"].iloc[0] if not chunk_df.empty else ""
                            logger.debug(
                                f"Debug - Sample date for daily data: '{sample_date}', length: {len(str(sample_date))}"
                            )

                            if len(str(sample_date)) == 11:
                                # Format is ddMMyyyyHHmm (11 digits for dates after year 999)
                                # First digit is day (1-3), so prepend 0 if needed
                                chunk_df["datetime"] = (
                                    chunk_df["datetime"].astype(str).str.zfill(12)
                                )
                                chunk_df["timestamp"] = pd.to_datetime(
                                    chunk_df["datetime"], format="%d%m%Y%H%M", errors="coerce"
                                )
                            elif len(str(sample_date)) == 12:
                                # Format is already ddMMyyyyHHmm (12 digits)
                                chunk_df["timestamp"] = pd.to_datetime(
                                    chunk_df["datetime"], format="%d%m%Y%H%M", errors="coerce"
                                )
                            else:
                                # Try the standard format anyway
                                chunk_df["timestamp"] = pd.to_datetime(
                                    chunk_df["datetime"], format="%d%m%Y%H%M", errors="coerce"
                                )
                        else:
                            # Minute data has format ddMMyyyyHHmm
                            chunk_df["timestamp"] = pd.to_datetime(
                                chunk_df["datetime"], format="%d%m%Y%H%M", errors="coerce"
                            )

                        # Drop the datetime column
                        chunk_df = chunk_df.drop("datetime", axis=1)

                        # Remove rows with invalid timestamps. Surface the count -
                        # an unparseable date format is otherwise a silent data loss
                        # (this is how the int64 leading-zero bug hid for months).
                        unparsed = int(chunk_df["timestamp"].isna().sum())
                        if unparsed:
                            logger.warning(
                                f"Definedge history: dropped {unparsed} of {len(chunk_df)} rows "
                                f"for {symbol}@{exchange} with unparseable timestamps"
                            )
                        chunk_df = chunk_df.dropna(subset=["timestamp"])

                    # Log DataFrame info after parsing
                    logger.debug(f"Debug - DataFrame shape after parsing: {chunk_df.shape}")
                    logger.debug(f"Debug - DataFrame columns: {chunk_df.columns.tolist()}")
                    if not chunk_df.empty:
                        logger.debug(
                            f"Debug - First row of DataFrame: {chunk_df.iloc[0].to_dict() if len(chunk_df) > 0 else 'Empty'}"
                        )

                    # Check if we have valid data
                    if chunk_df.empty:
                        logger.debug(
                            f"No valid data after parsing CSV for {timeframe} timeframe"
                        )
                        logger.debug("This might be due to incorrect date parsing")
                        current_start = next_start
                        continue

                    # For minute intervals other than 1m, we need to resample
                    # Definedge returns 1-minute data that we resample to the desired interval
                    if interval != "D" and timeframe == "minute" and interval != "1m":
                        interval_minutes = {"5m": 5, "15m": 15, "30m": 30, "1h": 60}

                        if interval in interval_minutes:
                            try:
                                # Ensure timestamp is datetime
                                if not pd.api.types.is_datetime64_any_dtype(chunk_df["timestamp"]):
                                    chunk_df["timestamp"] = pd.to_datetime(chunk_df["timestamp"])

                                # Remove any NaT values before resampling
                                chunk_df = chunk_df.dropna(subset=["timestamp"])

                                if not chunk_df.empty:
                                    chunk_df = chunk_df.set_index("timestamp")

                                    # Align bins to the segment's own session open, not
                                    # a hardcoded 09:15. MCX/CDS/BCD open at 09:00, so a
                                    # 15-minute origin buckets their 09:00-09:14 candles
                                    # into bars stamped 08:45 (30m) and 08:15 (1h) -
                                    # before the market opened. 5m and 15m are unaffected
                                    # either way since 15 divides evenly into both.
                                    offset_minutes = _SESSION_OPEN_MINUTE.get(
                                        exchange.upper(), _DEFAULT_SESSION_OPEN_MINUTE
                                    )

                                    # Resample with the offset to align with market hours
                                    resample_rule = f"{interval_minutes[interval]}min"
                                    resampled = chunk_df.resample(
                                        resample_rule, offset=f"{offset_minutes}min"
                                    )

                                    chunk_df = pd.DataFrame(
                                        {
                                            "open": resampled["open"].first(),
                                            "high": resampled["high"].max(),
                                            "low": resampled["low"].min(),
                                            "close": resampled["close"].last(),
                                            "volume": resampled["volume"].sum(),
                                            "oi": resampled["oi"].last(),
                                        }
                                    ).dropna()

                                    chunk_df = chunk_df.reset_index()
                            except Exception as resample_error:
                                logger.debug(
                                    f"Debug - Error during resampling: {str(resample_error)}"
                                )
                                # Continue with original 1-minute data if resampling fails

                    # Don't convert timestamp to Unix epoch here - keep as datetime for now
                    # We'll convert it later after combining all chunks, similar to Angel
                    if "timestamp" in chunk_df.columns:
                        if chunk_df["timestamp"].dtype == "object":
                            chunk_df["timestamp"] = pd.to_datetime(chunk_df["timestamp"])
                        elif pd.api.types.is_numeric_dtype(chunk_df["timestamp"]):
                            # Convert Unix timestamp to datetime for consistency
                            chunk_df["timestamp"] = pd.to_datetime(chunk_df["timestamp"], unit="s")
                        elif not pd.api.types.is_datetime64_any_dtype(chunk_df["timestamp"]):
                            chunk_df["timestamp"] = pd.to_datetime(chunk_df["timestamp"])

                    if not chunk_df.empty:
                        # Log the date range of data received
                        min_ts = chunk_df["timestamp"].min()
                        max_ts = chunk_df["timestamp"].max()
                        logger.debug(f"Debug - Chunk data range: {min_ts} to {max_ts}")
                        logger.debug(
                            f"Debug - Received {len(chunk_df)} candles for chunk {current_start.date()} to {current_end.date()}"
                        )
                        dfs.append(chunk_df)
                    else:
                        logger.debug("Debug - Empty DataFrame after processing chunk")

                except Exception as chunk_error:
                    logger.error(
                        f"Debug - Error fetching chunk {current_start} to {current_end}: {str(chunk_error)}"
                    )
                    current_start = next_start
                    continue

                # Move to next chunk
                current_start = next_start

            # If no data was found, return empty DataFrame
            if not dfs:
                logger.debug("Debug - No data received from API, returning empty DataFrame")
                return pd.DataFrame(
                    columns=["close", "high", "low", "open", "timestamp", "volume", "oi"]
                )

            logger.debug(f"Debug - Total chunks collected: {len(dfs)}")

            # Combine all chunks
            df = pd.concat(dfs, ignore_index=True)
            logger.debug(f"Debug - Combined DataFrame shape: {df.shape}")

            # Ensure timestamp is datetime type (it should already be)
            if "timestamp" in df.columns:
                df["timestamp"] = pd.to_datetime(df["timestamp"])

            # Clip to the caller-requested window.
            # Definedge's /sds/history endpoint honors the `from` boundary but
            # ignores `to` - it returns every candle from `from` up to the latest
            # available data. Without this clip, an end_date in the past still
            # returns candles well beyond it. Timestamps here are still naive IST,
            # matching from_date/to_date, so the comparison is correct.
            df = df[(df["timestamp"] >= from_date) & (df["timestamp"] <= to_date)].reset_index(
                drop=True
            )

            if df.empty:
                logger.debug(
                    "Debug - No data within requested range after clipping to "
                    f"{from_date} - {to_date}"
                )
                return pd.DataFrame(
                    columns=["close", "high", "low", "open", "timestamp", "volume", "oi"]
                )

            # Handle timestamps based on interval type
            if interval == "D":
                # For daily timeframe, ensure timestamps are at midnight
                df["timestamp"] = pd.to_datetime(df["timestamp"]).dt.normalize()
                # Don't add any offset for daily data - keep at midnight
                # Convert to Unix epoch (treating as naive timestamp, will be interpreted as UTC)
                df["timestamp"] = df["timestamp"].astype("int64") // 10**9
            else:
                # For intraday intervals (minute data)
                # Definedge returns timestamps in IST (Indian Standard Time)
                # We need to localize them as IST and convert to UTC before converting to Unix epoch
                # This ensures the OpenAlgo client interprets them correctly
                # Localize as IST (the timestamps from Definedge are in IST)
                df["timestamp"] = df["timestamp"].dt.tz_localize("Asia/Kolkata")
                # Convert to UTC for storage as Unix epoch
                df["timestamp"] = df["timestamp"].dt.tz_convert("UTC")
                # Now convert to Unix epoch (this will be in UTC)
                df["timestamp"] = (
                    df["timestamp"].astype("int64") // 10**9
                )  # Convert to Unix epoch in seconds

            # Ensure numeric columns
            numeric_columns = ["open", "high", "low", "close", "volume"]
            for col in numeric_columns:
                if col in df.columns:
                    df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0)

            # Ensure OI column exists and is numeric
            if "oi" not in df.columns:
                df["oi"] = 0
            else:
                df["oi"] = pd.to_numeric(df["oi"], errors="coerce").fillna(0).astype(int)

            # Sort by timestamp and remove duplicates
            if "timestamp" in df.columns:
                df = (
                    df.sort_values("timestamp")
                    .drop_duplicates(subset=["timestamp"])
                    .reset_index(drop=True)
                )

            # Reorder columns to match OpenAlgo format (timestamp should be 5th column)
            # Order: close, high, low, open, timestamp, volume, oi
            df = df[["close", "high", "low", "open", "timestamp", "volume", "oi"]]

            logger.debug(f"Debug - Final DataFrame shape: {df.shape}")
            logger.debug(f"Debug - Timestamp dtype: {df['timestamp'].dtype}")
            logger.info(f"Successfully fetched {len(df)} candles for {symbol}")

            return df

        except BrokerBusyError:
            raise
        except Exception as e:
            logger.warning(f"Debug - Definedge historical data error: {str(e)}")
            # Return empty DataFrame instead of raising exception to prevent system crashes
            return pd.DataFrame(
                columns=["close", "high", "low", "open", "timestamp", "volume", "oi"]
            )

    def get_depth(self, symbol: str, exchange: str) -> dict:
        """
        Get market depth for given symbol
        Args:
            symbol: Trading symbol
            exchange: Exchange (e.g., NSE, BSE, NFO, BFO, CDS, MCX)
        Returns:
            dict: Market depth data with bids, asks and other details
        """
        try:
            # Get quotes data which includes depth information
            response = get_quotes(symbol, exchange, self.auth_token)

            logger.debug(f"Depth API response: {response}")

            if response.get("status") == "error":
                raise Exception(response.get("message", "Unknown error"))

            if response.get("status") != "SUCCESS":
                raise Exception(f"API returned status: {response.get('status', 'Unknown')}")

            # Format bids and asks with exactly 5 entries each
            bids = []
            asks = []

            # Process buy orders (top 5) - Definedge format
            for i in range(1, 6):
                bid_price = response.get(f"best_bid_price{i}", 0)
                bid_qty = response.get(f"best_bid_qty{i}", 0)
                bids.append(
                    {
                        "price": float(bid_price) if bid_price else 0,
                        "quantity": int(bid_qty) if bid_qty else 0,
                    }
                )

            # Process sell orders (top 5) - Definedge format
            for i in range(1, 6):
                ask_price = response.get(f"best_ask_price{i}", 0)
                ask_qty = response.get(f"best_ask_qty{i}", 0)
                asks.append(
                    {
                        "price": float(ask_price) if ask_price else 0,
                        "quantity": int(ask_qty) if ask_qty else 0,
                    }
                )

            # Calculate total buy/sell quantities
            totalbuyqty = sum(bid["quantity"] for bid in bids)
            totalsellqty = sum(ask["quantity"] for ask in asks)

            # Quotes API has no OI field - backfill from history for derivatives
            oi = 0
            if exchange in _DERIVATIVE_EXCHANGES:
                api_session_key = self.auth_token.split(":::")[0]
                token = get_token(symbol, exchange)
                if token:
                    oi = fetch_latest_oi(exchange, token, api_session_key)

            # Return depth data in common format
            return {
                "bids": bids,
                "asks": asks,
                "high": float(response.get("day_high", 0)),
                "low": float(response.get("day_low", 0)),
                "ltp": float(response.get("ltp", 0)),
                "ltq": int(response.get("last_traded_qty") or 0),
                "open": float(response.get("day_open", 0)),
                "prev_close": float(response.get("day_open", 0)),  # Use day_open as prev_close
                "volume": int(response.get("volume") or 0),
                "oi": oi,
                "totalbuyqty": totalbuyqty,
                "totalsellqty": totalsellqty,
            }

        except BrokerBusyError:
            raise
        except Exception as e:
            logger.error(f"Error in get_depth: {str(e)}")
            raise Exception(f"Error fetching market depth: {str(e)}")
