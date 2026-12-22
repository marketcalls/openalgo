import asyncio
import json
import math
import os
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import nullcontext
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pandas as pd

from broker.flattrade.api.rate_limit import (
    DATA_LIMITER,
    is_rate_limit_error,
    rate_limit_retry_delay,
    wait_before_retry,
)
from database.market_calendar_db import get_market_timings_for_date
from database.token_db import get_br_symbol, get_oa_symbol, get_token
from utils import broker_timing, runtime
from utils.broker_backpressure import BrokerBusyError
from utils.httpx_client import get_httpx_client
from utils.logging import get_logger
from utils.shared_executors import get_executor

# Which quote fan-out this process uses. asyncio.run() cannot run under
# eventlet's monkey-patched loop, so production has always taken the thread
# pool path; only the dev server takes the asyncio one. The gthread worker
# stays on the thread pool too: production must not switch to a path it has
# never run. utils.runtime answers both questions without importing eventlet.
USE_ASYNC = not (runtime.is_monkey_patched() or runtime.gthread_active())

logger = get_logger(__name__)

IST = ZoneInfo("Asia/Kolkata")

#: Threads in the shared quote pool. Matches the multiquote batch size, which is
#: the most one request fans out at a time.
QUOTE_POOL_SIZE = 10

#: Workers in the pool each call starts for itself off gthread, as it always has.
PER_CALL_QUOTE_WORKERS = 40


def _quote_pool():
    """The executor for one quote batch, as a context manager.

    Under the gthread worker it is one process-wide pool, which the ``with``
    block must not shut down: a pool per call started real OS threads for
    every batch of every request. Under eventlet and on the development server
    it is a pool of its own per call, exactly as before, so no threads outlive
    the call and the health monitor counts what it always counted.
    """
    if runtime.gthread_active():
        return nullcontext(get_executor("flattrade-quotes", QUOTE_POOL_SIZE))
    return ThreadPoolExecutor(max_workers=PER_CALL_QUOTE_WORKERS)

# Request pacing for Flattrade data APIs (issue #1663).
#
# The dual sliding-window limiter now lives in broker/flattrade/api/rate_limit.py
# so that order_api.py, funds.py and margin_api.py share the same windows — they
# previously issued unpaced requests against the same account, which meant the
# window this module maintained was never the whole picture (issue #1806).
# Module-level aliases are kept so the existing call sites below read unchanged.
_apply_rate_limit = DATA_LIMITER.acquire
_apply_rate_limit_async = DATA_LIMITER.acquire_async
_is_rate_limit_error = is_rate_limit_error


def _candle_number(candle: dict, key: str) -> float | None:
    """A numeric candle field, or None when Flattrade sent it null, empty or not at all.

    ``float(candle.get(key, 0))`` raised TypeError on a null (which the candle
    loop does not catch, so one bad row failed the whole history request) and
    turned a missing price into a real-looking 0. NaN and infinity are treated
    as missing too: float() accepts them, a NaN price would be charted, and
    int(inf) raises OverflowError, which the candle loop does not catch.
    """
    value = candle.get(key)
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


#: Index history follows its exchange's session in the market calendar.
_CALENDAR_EXCHANGE = {"NSE_INDEX": "NSE", "BSE_INDEX": "BSE"}


def _session_open(day, exchange: str, cache: dict) -> datetime | None:
    """When the exchange's session opens on `day`, from OpenAlgo's market calendar.

    Returned as a naive IST wall-clock datetime, the form TPSeries candle times
    are parsed into. A special session answers its own open (Muhurat 2026:
    14:20). None when the calendar has no session for the day or cannot be
    read: no session time is assumed here. `cache` holds one answer per day
    for the length of one history request.
    """
    key = (day, exchange)
    if key not in cache:
        opened = None
        calendar_exchange = _CALENDAR_EXCHANGE.get(exchange, exchange)
        try:
            for row in get_market_timings_for_date(day) or []:
                if row.get("exchange") == calendar_exchange and row.get("start_time"):
                    stamp = datetime.fromtimestamp(int(row["start_time"]) / 1000, IST)
                    opened = stamp.replace(tzinfo=None, second=0, microsecond=0)
                    break
        except Exception:
            logger.exception(f"Market timings for {day} could not be read")
        cache[key] = opened
    return cache[key]


def _open_at_discovered_price(rows: list[dict], exchange: str, minutes: int) -> list[dict]:
    """Start each session at the pre-open discovered price, without the pre-open bars.

    TPSeries returns bars from before the session opens. On a normal day that
    is a flat 09:14 bar at the pre-open discovered price; on Muhurat 2026
    (session 14:20) it was 14:05 to 14:19: the previous close as a placeholder
    (SBIN 1018.50, a 14:05 bar whose open sat above its high) and then the
    discovered price (1023.20). None of them is a trade in the session, and
    the chart refuses a whole page on one bar before the open ("Could not
    load older history").

    The discovered price is the exchange's opening price: Flattrade's daily
    candle opens there (SBIN 8 Nov 1023.20, 9 Nov 1030.00), while its first
    session bar opened at the first continuous trade (1023.70, 1027.60). So
    each day's first session bar takes the last pre-open close as its open,
    widening its high or low to hold it, and the pre-open bars are left out.
    Their volume is not added: the matched quantity cannot be told apart from
    the placeholder bars' volume.

    A bar that starts before the open but runs past it holds session trades,
    so it is moved to the open, not left out. A day the calendar does not
    cover keeps every bar as sent.
    """
    opens: dict = {}
    pre_close: dict = {}
    kept: list[dict] = []
    for row in rows:
        day = row["dt"].date()
        session_open = _session_open(day, exchange, opens)
        if session_open is None or row["dt"] >= session_open:
            kept.append(row)
            continue
        if row["dt"] + timedelta(minutes=minutes) <= session_open:
            if day not in pre_close or row["dt"] > pre_close[day][0]:
                pre_close[day] = (row["dt"], row["close"])
            continue
        kept.append({**row, "dt": session_open, "timestamp": int(session_open.timestamp())})

    # A bar moved to the open can meet one TPSeries already put there.
    merged: dict = {}
    for row in sorted(kept, key=lambda r: r["dt"]):
        same = merged.get(row["timestamp"])
        if same is None:
            merged[row["timestamp"]] = dict(row)
            continue
        same["high"] = max(same["high"], row["high"])
        same["low"] = min(same["low"], row["low"])
        same["close"] = row["close"]
        same["volume"] += row["volume"]
        same["oi"] = row["oi"]
    kept = list(merged.values())

    first_of_day: dict = {}
    for row in kept:
        first_of_day.setdefault(row["dt"].date(), row)
    for day, (_, price) in pre_close.items():
        first = first_of_day.get(day)
        if first is None:
            continue
        first["open"] = price
        first["high"] = max(first["high"], price)
        first["low"] = min(first["low"], price)
    return kept


def get_api_response(endpoint, auth, method="POST", payload=None, retry_count=0):
    """
    Common function to make API calls to Flattrade using httpx with connection pooling.
    Applies global rate limiting and retries with exponential backoff on rate-limit errors.
    """
    # Apply rate limiting before making the request
    _apply_rate_limit()

    AUTH_TOKEN = auth
    full_api_key = os.getenv("BROKER_API_KEY")
    api_key = full_api_key.split(":::")[0]

    if payload is None:
        data = {"uid": api_key, "actid": api_key}
    else:
        data = payload
        data["uid"] = api_key
        data["actid"] = api_key

    payload_str = "jData=" + json.dumps(data) + "&jKey=" + AUTH_TOKEN

    # Get the shared httpx client
    client = get_httpx_client()

    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    url = f"https://piconnect.flattrade.in{endpoint}"

    response = client.request(method, url, content=payload_str, headers=headers)
    data = response.text

    # Print raw response for debugging
    logger.info(f"Raw Response: {data}")

    try:
        parsed = json.loads(data)
    except json.JSONDecodeError as e:
        logger.error(f"Error decoding JSON: {e}")
        logger.info(f"Response data: {data}")
        raise

    # Clamp to whatever ceiling the rejection names, then retry, so the retry is
    # not just a slower repeat of a request this account was never provisioned
    # to make.
    retry_delay = rate_limit_retry_delay(parsed, DATA_LIMITER, retry_count, endpoint)
    if retry_delay is not None:
        wait_before_retry(retry_delay)
        return get_api_response(endpoint, auth, method, payload, retry_count + 1)

    return parsed


class BrokerData:
    def __init__(self, auth_token):
        """Initialize Flattrade data handler with authentication token"""
        self.auth_token = auth_token
        # Map common timeframe format to Flattrade resolutions
        self.timeframe_map = {
            # Minutes
            "1m": "1",  # 1 minute
            "3m": "3",  # 3 minutes
            "5m": "5",  # 5 minutes
            "10m": "10",  # 10 minutes
            "15m": "15",  # 15 minutes
            "30m": "30",  # 30 minutes
            # Hours
            "1h": "60",  # 1 hour (60 minutes)
            "2h": "120",  # 2 hours (120 minutes)
            # Daily
            "D": "D",  # Daily data
        }

    def get_quotes(self, symbol: str, exchange: str) -> dict:
        """
        Get real-time quotes for given symbol
        Args:
            symbol: Trading symbol
            exchange: Exchange (e.g., NSE, BSE)
        Returns:
            dict: Simplified quote data with required fields including OI
        """
        try:
            # Convert symbol to broker format and get token
            br_symbol = get_br_symbol(symbol, exchange)
            token = get_token(symbol, exchange)

            if exchange == "NSE_INDEX":
                exchange = "NSE"
            elif exchange == "BSE_INDEX":
                exchange = "BSE"

            payload = {
                "uid": os.getenv("BROKER_API_KEY").split(":::")[0],
                "exch": exchange,
                "token": token,
            }

            response = get_api_response("/PiConnectAPI/GetQuotes", self.auth_token, payload=payload)

            if response.get("stat") != "Ok":
                raise Exception(
                    f"Error from Flattrade API: {response.get('emsg', 'Unknown error')}"
                )

            # Return simplified quote data as dict (not list) - INCLUDING OI and TICK SIZE
            return {
                "bid": float(response.get("bp1", 0)),
                "ask": float(response.get("sp1", 0)),
                "open": float(response.get("o", 0)),
                "high": float(response.get("h", 0)),
                "low": float(response.get("l", 0)),
                "ltp": float(response.get("lp", 0)),
                "prev_close": float(response.get("c", 0)) if "c" in response else 0,
                "volume": int(float(response.get("v", 0))),
                "oi": int(response.get("oi", 0)),
                "tick_size": float(response.get("ti", 0)) if response.get("ti") else None,
            }

        except BrokerBusyError:
            raise
        except Exception as e:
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
            # Flattrade has no bulk-quote endpoint, so this is one GetQuotes call
            # per symbol. Chunking keeps the in-flight fan-out bounded; the
            # PACING is owned by DATA_LIMITER, not by this loop.
            #
            # There used to be a fixed 1.1s sleep between chunks as a "safety
            # margin". It was doing more harm than good once the shared limiter
            # landed: it is per-invocation, so it cannot see the OTHER option
            # chain fetches running concurrently (the live log for 2026-09-01
            # shows three 42-symbol fetches starting at 11:16:41, :44 and :49
            # before any of them finished), while the limiter's rolling window is
            # global and does bound them together. All the sleep added was ~4.4s
            # of latency per call, which pushed each response out far enough for
            # the next refresh to pile on top of it.
            BATCH_SIZE = 10

            if len(symbols) > BATCH_SIZE:
                logger.info(f"Processing {len(symbols)} symbols in batches of {BATCH_SIZE}")
                all_results = []

                for i in range(0, len(symbols), BATCH_SIZE):
                    batch = symbols[i : i + BATCH_SIZE]
                    logger.debug(
                        f"Processing batch {i // BATCH_SIZE + 1}: symbols {i + 1} to {min(i + BATCH_SIZE, len(symbols))}"
                    )

                    batch_results = self._process_quotes_batch(batch)
                    all_results.extend(batch_results)

                logger.info(
                    f"Successfully processed {len(all_results)} quotes in {(len(symbols) + BATCH_SIZE - 1) // BATCH_SIZE} batches"
                )
                return all_results
            else:
                return self._process_quotes_batch(symbols)

        except Exception as e:
            logger.exception("Error fetching multiquotes")
            raise Exception(f"Error fetching multiquotes: {e}")

    def _fetch_single_quote_sync(
        self,
        symbol: str,
        exchange: str,
        api_exchange: str,
        token: str,
        api_key: str,
        retry_count: int = 0,
    ) -> dict:
        """
        Fetch quote for a single symbol synchronously (for ThreadPoolExecutor).
        Honors the global rate limiter and retries with exponential backoff on rate-limit errors.
        """
        try:
            # Serialize through the shared rate limiter
            _apply_rate_limit()

            data = {"uid": api_key, "actid": api_key, "exch": api_exchange, "token": token}

            payload_str = "jData=" + json.dumps(data) + "&jKey=" + self.auth_token
            headers = {"Content-Type": "application/x-www-form-urlencoded"}
            url = "https://piconnect.flattrade.in/PiConnectAPI/GetQuotes"

            # Shared pooled client rather than a bare httpx.post: this runs once
            # per symbol under a ThreadPoolExecutor, so a per-call connection is
            # a socket churned for every quote in the batch.
            http_response = get_httpx_client().post(
                url, content=payload_str, headers=headers, timeout=10.0
            )
            response = http_response.json()

            if response.get("stat") != "Ok":
                # Retry on rate-limit error
                retry_delay = rate_limit_retry_delay(
                    response, DATA_LIMITER, retry_count, f"{symbol}@{exchange}"
                )
                if retry_delay is not None:
                    wait_before_retry(retry_delay)
                    return self._fetch_single_quote_sync(
                        symbol, exchange, api_exchange, token, api_key, retry_count + 1
                    )
                return {
                    "symbol": symbol,
                    "exchange": exchange,
                    "error": response.get("emsg", "Unknown error"),
                }

            return {
                "symbol": symbol,
                "exchange": exchange,
                "data": {
                    "bid": float(response.get("bp1", 0)),
                    "ask": float(response.get("sp1", 0)),
                    "open": float(response.get("o", 0)),
                    "high": float(response.get("h", 0)),
                    "low": float(response.get("l", 0)),
                    "ltp": float(response.get("lp", 0)),
                    "prev_close": float(response.get("c", 0)) if "c" in response else 0,
                    "volume": int(float(response.get("v", 0))),
                    "oi": int(response.get("oi", 0)),
                    "tick_size": float(response.get("ti", 0)) if response.get("ti") else None,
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
        api_key: str,
        retry_count: int = 0,
    ) -> dict:
        """
        Fetch quote for a single symbol asynchronously.
        Honors the global rate limiter and retries with exponential backoff on rate-limit errors.
        """
        try:
            # Serialize through the shared rate limiter (async-safe sleep)
            await _apply_rate_limit_async()

            data = {"uid": api_key, "actid": api_key, "exch": api_exchange, "token": token}

            payload_str = "jData=" + json.dumps(data) + "&jKey=" + self.auth_token
            headers = {"Content-Type": "application/x-www-form-urlencoded"}
            url = "https://piconnect.flattrade.in/PiConnectAPI/GetQuotes"

            # Use async httpx client
            with broker_timing.broker_call():
                http_response = await client.post(url, content=payload_str, headers=headers)
            response = http_response.json()

            if response.get("stat") != "Ok":
                # Retry on rate-limit error
                retry_delay = rate_limit_retry_delay(
                    response, DATA_LIMITER, retry_count, f"{symbol}@{exchange}"
                )
                if retry_delay is not None:
                    await asyncio.sleep(retry_delay)
                    broker_timing.add_queue_wait(retry_delay)
                    return await self._fetch_single_quote_async(
                        client, symbol, exchange, api_exchange, token, api_key, retry_count + 1
                    )
                logger.warning(
                    f"Error fetching quote for {symbol}@{exchange}: {response.get('emsg', 'Unknown error')}"
                )
                return {
                    "symbol": symbol,
                    "exchange": exchange,
                    "error": response.get("emsg", "Unknown error"),
                }

            # Parse and format quote data
            return {
                "symbol": symbol,
                "exchange": exchange,
                "data": {
                    "bid": float(response.get("bp1", 0)),
                    "ask": float(response.get("sp1", 0)),
                    "open": float(response.get("o", 0)),
                    "high": float(response.get("h", 0)),
                    "low": float(response.get("l", 0)),
                    "ltp": float(response.get("lp", 0)),
                    "prev_close": float(response.get("c", 0)) if "c" in response else 0,
                    "volume": int(float(response.get("v", 0))),
                    "oi": int(response.get("oi", 0)),
                    "tick_size": float(response.get("ti", 0)) if response.get("ti") else None,
                },
            }

        except Exception as e:
            logger.warning(f"Error processing quote for {symbol}@{exchange}: {str(e)}")
            return {"symbol": symbol, "exchange": exchange, "error": str(e)}

    async def _process_quotes_batch_async(self, symbols: list, api_key: str) -> list:
        """
        Process a batch of symbols using async httpx
        """
        results = []

        # High connection limits for maximum concurrency
        limits = httpx.Limits(max_connections=100, max_keepalive_connections=100)
        async with httpx.AsyncClient(timeout=10.0, limits=limits) as client:
            tasks = [
                self._fetch_single_quote_async(
                    client,
                    item["symbol"],
                    item["exchange"],
                    item["api_exchange"],
                    item["token"],
                    api_key,
                )
                for item in symbols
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
            symbols: List of dicts with 'symbol' and 'exchange' keys (max 40)
        Returns:
            list: List of quote data for the batch
        """
        skipped_symbols = []
        prepared_symbols = []

        # Pre-fetch API key
        full_api_key = os.getenv("BROKER_API_KEY")
        api_key = full_api_key.split(":::")[0]

        # Step 1: Pre-resolve all tokens sequentially (database access)
        for item in symbols:
            symbol = item["symbol"]
            exchange = item["exchange"]

            br_symbol = get_br_symbol(symbol, exchange)
            token = get_token(symbol, exchange)

            if not br_symbol or not token:
                logger.warning(
                    f"Skipping symbol {symbol} on {exchange}: could not resolve broker symbol or token"
                )
                skipped_symbols.append(
                    {
                        "symbol": symbol,
                        "exchange": exchange,
                        "error": "Could not resolve broker symbol or token",
                    }
                )
                continue

            # Normalize exchange for indices
            api_exchange = exchange
            if exchange == "NSE_INDEX":
                api_exchange = "NSE"
            elif exchange == "BSE_INDEX":
                api_exchange = "BSE"

            prepared_symbols.append(
                {
                    "symbol": symbol,
                    "exchange": exchange,
                    "api_exchange": api_exchange,
                    "token": token,
                }
            )

        if not prepared_symbols:
            return skipped_symbols

        # Step 2: Make concurrent API calls
        start_time = time.time()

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
            results = asyncio.run(self._process_quotes_batch_async(prepared_symbols, api_key))
        else:
            # Thread pool approach (works in any context); see _quote_pool.
            # DATA_LIMITER, not the pool size, owns the pacing.
            results = []
            with _quote_pool() as executor:
                future_to_symbol = {
                    executor.submit(
                        broker_timing.carry(self._fetch_single_quote_sync),
                        item["symbol"],
                        item["exchange"],
                        item["api_exchange"],
                        item["token"],
                        api_key,
                    ): item
                    for item in prepared_symbols
                }

                for future in as_completed(future_to_symbol):
                    try:
                        result = future.result()
                        results.append(result)
                    except Exception as e:
                        item = future_to_symbol[future]
                        results.append(
                            {
                                "symbol": item["symbol"],
                                "exchange": item["exchange"],
                                "error": str(e),
                            }
                        )

        elapsed = time.time() - start_time
        logger.debug(
            f"Batch of {len(prepared_symbols)} symbols completed in {elapsed:.2f}s ({len(prepared_symbols) / max(elapsed, 0.001):.1f} symbols/sec)"
        )

        return skipped_symbols + results

    def get_depth(self, symbol: str, exchange: str) -> dict:
        """
        Get market depth for given symbol
        Args:
            symbol: Trading symbol
            exchange: Exchange (e.g., NSE, BSE)
        Returns:
            dict: Market depth data with bids, asks and other details
        """
        try:
            # Convert symbol to broker format and get token
            br_symbol = get_br_symbol(symbol, exchange)
            token = get_token(symbol, exchange)

            if exchange == "NSE_INDEX":
                exchange = "NSE"
            elif exchange == "BSE_INDEX":
                exchange = "BSE"

            payload = {
                "uid": os.getenv("BROKER_API_KEY").split(":::")[0],
                "exch": exchange,
                "token": token,
            }

            response = get_api_response("/PiConnectAPI/GetQuotes", self.auth_token, payload=payload)

            if response.get("stat") != "Ok":
                raise Exception(
                    f"Error from Flattrade API: {response.get('emsg', 'Unknown error')}"
                )

            # Format bids and asks data
            bids = []
            asks = []

            # Process top 5 bids and asks
            for i in range(1, 6):
                bids.append(
                    {
                        "price": float(response.get(f"bp{i}", 0)),
                        "quantity": int(response.get(f"bq{i}", 0)),
                        "orders": int(response.get(f"bo{i}", 0)),  # Added order count
                    }
                )
                asks.append(
                    {
                        "price": float(response.get(f"sp{i}", 0)),
                        "quantity": int(response.get(f"sq{i}", 0)),
                        "orders": int(response.get(f"so{i}", 0)),  # Added order count
                    }
                )

            # Return depth data
            return {
                "bids": bids,
                "asks": asks,
                "totalbuyqty": sum(bid["quantity"] for bid in bids),
                "totalsellqty": sum(ask["quantity"] for ask in asks),
                "high": float(response.get("h", 0)),
                "low": float(response.get("l", 0)),
                "ltp": float(response.get("lp", 0)),
                "ltq": int(response.get("ltq", 0)),  # Last Traded Quantity
                "open": float(response.get("o", 0)),
                "prev_close": float(response.get("c", 0)) if "c" in response else 0,
                "volume": int(float(response.get("v", 0))),
                "oi": int(response.get("oi", 0)),  # Open Interest
            }

        except BrokerBusyError:
            raise
        except Exception as e:
            raise Exception(f"Error fetching market depth: {str(e)}")

    def get_history(
        self, symbol: str, exchange: str, interval: str, start_date, end_date
    ) -> pd.DataFrame:
        """
        Get historical data for given symbol
        Args:
            symbol: Trading symbol
            exchange: Exchange (e.g., NSE, BSE)
            interval: Candle interval in common format:
                     Minutes: 1m, 5m, 15m, 30m
                     Hours: 1h
                     Days: D
            start_date: Start date (string in YYYY-MM-DD format OR datetime.date object)
            end_date: End date (string in YYYY-MM-DD format OR datetime.date object)
        Returns:
            pd.DataFrame: Historical data with columns [timestamp, open, high, low, close, volume, oi]
        """
        try:
            # Check if interval is supported
            if interval not in self.timeframe_map:
                supported = list(self.timeframe_map.keys())
                raise Exception(
                    f"Unsupported interval '{interval}'. Supported intervals are: {', '.join(supported)}"
                )

            # Convert symbol to broker format and get token
            br_symbol = get_br_symbol(symbol, exchange)
            token = get_token(symbol, exchange)
            # Keep the OpenAlgo exchange: get_quotes below must resolve the token
            # against it, not the broker exchange (SENSEX lives under BSE_INDEX).
            oa_exchange = exchange

            if exchange == "NSE_INDEX":
                exchange = "NSE"
            elif exchange == "BSE_INDEX":
                exchange = "BSE"

            # Convert dates to string format if they are date objects
            if hasattr(start_date, "strftime"):  # Check if it's a date/datetime object
                start_date_str = start_date.strftime("%Y-%m-%d")
            else:
                start_date_str = str(start_date)

            if hasattr(end_date, "strftime"):  # Check if it's a date/datetime object
                end_date_str = end_date.strftime("%Y-%m-%d")
            else:
                end_date_str = str(end_date)

            # Convert dates to epoch timestamps
            start_ts = int(
                datetime.strptime(start_date_str + " 00:00:00", "%Y-%m-%d %H:%M:%S").timestamp()
            )
            end_ts = int(
                datetime.strptime(end_date_str + " 23:59:59", "%Y-%m-%d %H:%M:%S").timestamp()
            )

            # For daily data, use EODChartData endpoint
            if interval == "D":
                # Format symbol as NSE:SYMBOL
                formatted_symbol = f"{exchange}:{br_symbol}"
                payload = {
                    "sym": formatted_symbol,
                    "from": str(start_ts),  # Use epoch timestamp
                    "to": str(end_ts),  # Use epoch timestamp
                }
                logger.debug(f"EOD Payload: {payload}")  # Debug print
                try:
                    response = get_api_response(
                        "/PiConnectAPI/EODChartData", self.auth_token, payload=payload
                    )
                    logger.debug(f"EOD Response: {response}")  # Debug print
                except BrokerBusyError:
                    raise
                except Exception as e:
                    logger.error(f"Error in EOD request: {e}")
                    response = []  # Continue with empty response to try quotes
            else:
                # For intraday data, use TPSeries endpoint
                payload = {
                    "uid": os.getenv("BROKER_API_KEY").split(":::")[0],
                    "exch": exchange,
                    "token": token,
                    "st": str(start_ts),  # Start time in epoch
                    "et": str(end_ts),  # End time in epoch
                    "intrv": self.timeframe_map[interval],  # Changed to intrv
                }
                logger.debug(f"Intraday Payload: {payload}")  # Debug print
                response = get_api_response(
                    "/PiConnectAPI/TPSeries", self.auth_token, payload=payload
                )
                logger.debug(f"Intraday Response: {response}")  # Debug print

            # Check if response is a dict (error case) or list (success case)
            if isinstance(response, dict):
                if response.get("stat") == "Not_Ok":
                    raise Exception(
                        f"Error from Flattrade API: {response.get('emsg', 'Unknown error')}"
                    )
            elif not isinstance(response, list):
                raise Exception("Invalid response format from Flattrade API")

            # Convert response to DataFrame
            data = []
            for candle in response:
                if isinstance(candle, str):
                    candle = json.loads(candle)

                try:
                    # Both endpoints use into/inth/intl/intc for OHLC and intv for
                    # volume. A candle missing any price is skipped rather than
                    # filled with 0, which would chart as a crash to zero.
                    op = _candle_number(candle, "into")
                    hi = _candle_number(candle, "inth")
                    lo = _candle_number(candle, "intl")
                    cl = _candle_number(candle, "intc")
                    if None in (op, hi, lo, cl):
                        logger.warning(f"Skipping Flattrade candle with missing OHLC: {candle}")
                        continue
                    volume = int(_candle_number(candle, "intv") or 0)
                    oi = int(_candle_number(candle, "oi") or 0)

                    # Parse timestamp based on interval
                    if interval == "D":
                        # EOD data format: "21-SEP-2022"; ssboe is the epoch timestamp
                        ssboe = _candle_number(candle, "ssboe")
                        if ssboe is None:
                            logger.warning(f"Skipping Flattrade EOD candle with no ssboe: {candle}")
                            continue
                        timestamp = int(ssboe)
                        # Flattrade's BSE index EOD rows (SENSEX) often carry a close
                        # outside the day's high/low. Widen the range to cover open
                        # and close so the candle stays valid for charting.
                        if hi < max(op, cl) or lo > min(op, cl):
                            logger.debug(f"Inconsistent EOD candle from Flattrade: {candle}")
                            hi = max(hi, op, cl)
                            lo = min(lo, op, cl)
                        data.append(
                            {
                                "timestamp": timestamp,
                                "open": op,
                                "high": hi,
                                "low": lo,
                                "close": cl,
                                "volume": volume,
                                "oi": oi,
                            }
                        )
                    else:
                        # Intraday format: "02-06-2020 15:46:23"
                        try:
                            candle_dt = datetime.strptime(candle["time"], "%d-%m-%Y %H:%M:%S")
                            timestamp = int(candle_dt.timestamp())
                        except ValueError:
                            logger.info(f"Error parsing timestamp: {candle['time']}")
                            continue

                        # Skip candles with all zero values
                        if op == 0 and hi == 0 and lo == 0 and cl == 0:
                            continue

                        data.append(
                            {
                                "dt": candle_dt,
                                "timestamp": timestamp,
                                "open": op,
                                "high": hi,
                                "low": lo,
                                "close": cl,
                                # During NSE's closing auction (15:30-15:45 from
                                # 7 December 2026) Flattrade's cumulative 'v'
                                # switches to a separate counter and back, so
                                # 'intv' (its bar-to-bar difference) goes
                                # negative, e.g. INFY -13,357,992 at 15:20 when
                                # the auction ran from 15:15. A bar cannot trade
                                # negative volume and the chart rejects the
                                # whole history on one, so floor it at 0.
                                "volume": max(volume, 0),
                                "oi": oi,
                            }
                        )
                except (KeyError, TypeError, ValueError) as e:
                    logger.error(f"Error parsing candle data: {e}, Candle: {candle}")
                    continue
            if interval != "D":
                data = _open_at_discovered_price(data, exchange, int(self.timeframe_map[interval]))
                for row in data:
                    del row["dt"]
            df = pd.DataFrame(data)
            if df.empty:
                df = pd.DataFrame(
                    columns=["timestamp", "open", "high", "low", "close", "volume", "oi"]
                )

            # For daily data, append today's data from quotes if it's missing
            if interval == "D":
                # Create today's timestamp at 00:00:00 UTC then add 5:30 hours for IST (to match Angel's format)
                # This ensures daily candles align with IST trading hours
                utc_today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
                ist_today = utc_today + timedelta(hours=5, minutes=30)
                today_ts = int(ist_today.timestamp())

                # Only get today's data if it's within the requested range
                if today_ts >= start_ts and today_ts <= end_ts:
                    if df.empty or df["timestamp"].max() < today_ts:
                        try:
                            # Get today's data from quotes
                            quotes = self.get_quotes(symbol, oa_exchange)

                            if quotes:
                                today_data = {
                                    "timestamp": today_ts,
                                    "open": float(quotes.get("open", 0)),
                                    "high": float(quotes.get("high", 0)),
                                    "low": float(quotes.get("low", 0)),
                                    "close": float(quotes.get("ltp", 0)),  # Use LTP as close
                                    "volume": int(float(quotes.get("volume", 0))),
                                    "oi": 0,  # OI not available in quotes data
                                }
                                logger.info(f"Today's quote data: {today_data}")
                                # Append today's data
                                df = pd.concat([df, pd.DataFrame([today_data])], ignore_index=True)
                                logger.info(
                                    "Added today's data from quotes",
                                )
                        except Exception as e:
                            logger.info(f"Error fetching today's data from quotes: {e}")
                else:
                    logger.info(
                        f"Today ({today_ts}) is outside requested range ({start_ts} to {end_ts})"
                    )

            # Sort by timestamp
            df = df.sort_values("timestamp")

            # Reorder columns to match Angel format
            df = df[["close", "high", "low", "open", "timestamp", "volume", "oi"]]

            return df

        except BrokerBusyError:
            raise
        except Exception as e:
            raise Exception(f"Error fetching historical data: {str(e)}")

    def get_intervals(self) -> list:
        """
        Get list of supported intervals
        Returns:
            list: List of supported intervals
        """
        return list(self.timeframe_map.keys())
