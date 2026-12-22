import concurrent.futures
import functools
import json
import threading
import time
from contextlib import nullcontext
from datetime import date, datetime, timedelta
from urllib.parse import quote as url_quote

import pandas as pd

from broker.nubra.api.baseurl import (
    SESSION_EXPIRED_STATUS,
    NubraSessionExpired,
    get_nubra_headers,
    get_url,
)
from database.market_calendar_db import get_market_timings_for_date
from database.token_db import get_br_symbol, get_symbol_info, get_token
from utils import runtime
from utils.broker_backpressure import BrokerBusyError, max_queue_wait
from utils.httpx_client import get_httpx_client
from utils.logging import get_logger
from utils.shared_executors import get_executor

from .nubrawebsocket import NubraWebSocket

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


# --- How many requests may wait on the Nubra feed at once, under gthread ---
# A quote or depth request here subscribes on a WebSocket and then waits
# seconds for the data, holding its thread the whole time. Under the gthread
# worker those are request threads from a fixed pool, so at most
# _FEED_WAITERS_MAX requests wait at once. The next waits at most the data
# ceiling of utils.broker_backpressure for a place, and falls back to the REST
# API, as it does when the feed is down.
# Under eventlet and the development server nothing is capped, as before.
_FEED_WAITERS_MAX = 8
_feed_waiters = threading.BoundedSemaphore(_FEED_WAITERS_MAX)
_feed_gate_held = threading.local()
_FEED_BUSY_MESSAGE = (
    "Too many live quote and depth requests are already waiting on the Nubra "
    "feed. Try again in a few seconds."
)


def _feed_gated(on_busy=None):
    """Decorate a method that waits on the feed; a no-op outside gthread.

    Args:
        on_busy: Called with the method's arguments instead of raising when no
            place frees up in time, for a method that has another way to answer.
    """

    def decorate(method):
        @functools.wraps(method)
        def wrapper(*args, **kwargs):
            # Nested gated calls on one thread already hold a place.
            if not runtime.gthread_active() or getattr(_feed_gate_held, "held", False):
                return method(*args, **kwargs)
            if not _feed_waiters.acquire(timeout=max_queue_wait("data")):
                logger.warning(f"Nubra feed: {method.__name__} refused, all places taken")
                if on_busy is not None:
                    return on_busy(*args, **kwargs)
                raise BrokerBusyError(_FEED_BUSY_MESSAGE)
            _feed_gate_held.held = True
            try:
                return method(*args, **kwargs)
            finally:
                _feed_gate_held.held = False
                _feed_waiters.release()

        return wrapper

    return decorate


# --- Waiting on the feed ---------------------------------------------------
# A quote or depth request subscribes and then waits for its data. It used to
# wait a fixed time, or look every half second for a book; it now looks every
# _FEED_POLL_SECONDS and stops as soon as what it reads is complete. What it
# reads, and how, is unchanged, so the answer is the same one, only sooner.
#
# Complete means, per channel:
# * an orderbook: five priced levels on each side (the depth request itself is
#   what turns five levels on, so an earlier, shallower book can come first),
#   plus the greeks channel's open interest, which arrives separately;
# * an instrument's quote on the index channel: its first message, which
#   carries every field the answer reads. That channel is read before the
#   orderbook, so only it can end a quote's wait early.
# An index quote comes from one minute candles, and nothing shows the first
# candle is the current one, so index quotes keep the full wait.
_FEED_POLL_SECONDS = 0.05
_QUOTE_WAIT_SECONDS = 2.0
_DEPTH_STEP_SECONDS = 0.5
_DEPTH_STEPS = 10


def _wait_for_feed(ready, seconds: float) -> bool:
    """Look every _FEED_POLL_SECONDS until ready() is true, for at most ``seconds``.

    True as soon as it is, False once the time is up. time.sleep yields to the
    other requests under eventlet and holds only this request's thread elsewhere.
    """
    deadline = time.monotonic() + seconds
    while not ready():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(_FEED_POLL_SECONDS, remaining))
    return True


def _book_complete(depth) -> bool:
    """Whether a cached orderbook entry has five priced levels a side and its open interest."""
    if not depth or not depth.get("ltp", 0) > 0 or "oi" not in depth:
        return False
    bids = depth.get("bids") or []
    asks = depth.get("asks") or []
    if len(bids) < 5 or len(asks) < 5:
        return False
    return all(level.get("price", 0) > 0 for level in bids[:5] + asks[:5])


# Workers for the quote fan-out when no WebSocket is available.
_QUOTE_FANOUT_WORKERS = 5


def _quote_fanout_pool():
    """The executor for one quote fan-out, as a context manager.

    Under eventlet and the dev server this is a pool of its own per call,
    exactly as before. Under the gthread worker, where those would be new real
    OS threads on every request, it is one process-wide pool of the same size,
    which the ``with`` block must not shut down.
    """
    if runtime.gthread_active():
        return nullcontext(get_executor("nubra-quotes", _QUOTE_FANOUT_WORKERS))
    return concurrent.futures.ThreadPoolExecutor(max_workers=_QUOTE_FANOUT_WORKERS)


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

            # 440 is Nubra's session-expired code and, per the V3 docs, a
            # re-authentication case rather than a retriable error.
            if response.status_code == SESSION_EXPIRED_STATUS:
                logger.error(f"Nubra session expired (HTTP 440) on {endpoint}")
                raise NubraSessionExpired()

            if response.status_code == 403:
                logger.debug("Debug - API returned 403 Forbidden")
                logger.debug(f"Debug - Response text: {response.text}")
                raise Exception("Authentication failed. Please check your auth token.")

            return json.loads(response.text)
        except json.JSONDecodeError:
            logger.error(f"Debug - Failed to parse response. Status code: {response.status_code}")
            logger.debug(f"Debug - Response text: {response.text}")
            raise Exception(f"Failed to parse API response (status {response.status_code})")


class BrokerData:
    def __init__(self, auth_token):
        """Initialize Nubra data handler with authentication token"""
        self.auth_token = auth_token
        self._websocket = None
        self._ws_lock = threading.Lock()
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

    def close(self):
        """Close the WebSocket connection and release resources."""
        with self._ws_lock:
            if self._websocket:
                try:
                    self._websocket.close()
                except Exception:
                    pass
                self._websocket = None

    def __del__(self):
        """Safety net destructor to ensure WebSocket is cleaned up."""
        try:
            self.close()
        except Exception:
            pass

    def get_websocket(self, force_new=False):
        """
        Get or create the Nubra WebSocket instance for real-time data.

        Args:
            force_new: Force creation of a new connection

        Returns:
            NubraWebSocket instance or None if creation fails
        """
        with self._ws_lock:
            # Check if existing connection is valid
            if not force_new and self._websocket and self._websocket.is_connected:
                return self._websocket

            try:
                if not self.auth_token:
                    logger.error("Auth token not available for WebSocket")
                    return None

                # Clean up existing connection
                if self._websocket:
                    try:
                        self._websocket.close()
                    except Exception:
                        pass

                logger.debug("Creating new Nubra WebSocket connection")
                ws = NubraWebSocket(self.auth_token)
                ws.connect()

                # Wait for connection via event (more efficient than polling)
                ws._connected_event.wait(timeout=10)

                if not ws.is_connected:
                    logger.warning("Nubra WebSocket connection timed out")
                    try:
                        ws.close()
                    except Exception:
                        pass
                    return None

                self._websocket = ws
                logger.debug("Nubra WebSocket connected successfully")
                return self._websocket

            except Exception as e:
                logger.error(f"Error creating Nubra WebSocket: {e}")
                return None

    def get_quotes(self, symbol: str, exchange: str) -> dict:
        """
        Get real-time quotes for given symbol.
        
        Strategy:
        1. Try WebSocket index channel first (works for indices AND instruments)
        2. Fall back to the REST API, which still answers after the close:
           /orderbooks/{ref_id} for instruments, /optionchains/{name}/price
           for indices
        3. Return zeros if nothing works

        An option whose open interest is still 0 has it read from the option chain.
        
        Args:
            symbol: Trading symbol
            exchange: Exchange (e.g., NSE, BSE, NFO, BFO, CDS, MCX, NSE_INDEX, BSE_INDEX)
        Returns:
            dict: Quote data with required fields
        """
        return self._with_option_oi(self._read_quote(symbol, exchange), symbol, exchange)

    def _read_quote(self, symbol: str, exchange: str) -> dict:
        """get_quotes without the option chain read, which a batch does once per expiry."""
        try:
            # --- Attempt 1: WebSocket index channel ---
            ws_quote = self._get_quotes_via_websocket(symbol, exchange)
            if ws_quote:
                return self._with_prev_close(ws_quote, symbol, exchange)

            # --- Attempt 2: REST API ---
            rest_quote = self._get_quotes_via_rest(symbol, exchange)
            if rest_quote:
                return rest_quote

            # --- Fallback: return zeros ---
            logger.info(f"No quote data available for {symbol} on {exchange}")
            return {
                "bid": 0,
                "ask": 0,
                "open": 0,
                "high": 0,
                "low": 0,
                "ltp": 0,
                "prev_close": 0,
                "volume": 0,
                "oi": 0,
            }

        except NubraSessionExpired:
            raise

        except Exception as e:
            logger.error(f"Error fetching quotes for {symbol} on {exchange}: {str(e)}")
            raise Exception(f"Error fetching quotes: {str(e)}")

    def _with_prev_close(self, quote: dict, symbol: str, exchange: str) -> dict:
        """Fill a zero prev_close from the REST quote.

        The index feed carries the previous close and the orderbook and candle
        feeds do not, so a quote answered from one of those (whichever feed
        delivers first wins) left it 0, intermittently. The REST quote sends it
        with every reply.
        """
        if quote.get("prev_close"):
            return quote
        try:
            rest_quote = self._get_quotes_via_rest(symbol, exchange)
        except NubraSessionExpired:
            raise
        except Exception:
            logger.exception(f"Previous close for {symbol} on {exchange} could not be read")
            return quote
        if rest_quote and rest_quote.get("prev_close"):
            return {**quote, "prev_close": rest_quote["prev_close"]}
        return quote

    def _with_option_oi(self, answer: dict, symbol: str, exchange: str) -> dict:
        """Fill an option quote's or depth's zero open interest from the option chain."""
        if not answer.get("oi"):
            self._fill_from_option_chain([(symbol, exchange, answer)])
        return answer

    def _fill_from_option_chain(self, entries: list[tuple[str, str, dict]]) -> None:
        """Fill the open interest the feed did not send, in place, from Nubra's option chain.

        Open interest comes over the greeks feed, which is silent once the
        exchange has closed, and /orderbooks carries none, so every option read
        0 after the close. /optionchains still answers then, with a whole expiry
        in one request. A zero LTP or volume is filled from the same row; a value
        already present is kept. Entries that are not options are left alone.

        Args:
            entries: (symbol, exchange, quote or depth dict) for each option.
        """
        chains: dict[tuple[str, str, str], dict[str, dict]] = {}
        for symbol, exchange, answer in entries:
            if exchange.endswith("_INDEX"):
                continue
            info = get_symbol_info(symbol, exchange)
            if not info or info.instrumenttype not in ("CE", "PE") or not info.name or not info.expiry:
                continue
            key = (info.name, info.brexchange, info.expiry)
            if key not in chains:
                chains[key] = self._option_chain_rows(*key)
            row = chains[key].get(str(info.token))
            if not row:
                continue
            answer["oi"] = answer.get("oi") or int(row.get("oi") or 0)
            answer["ltp"] = answer.get("ltp") or float(row.get("ltp") or 0) / 100
            answer["volume"] = answer.get("volume") or int(row.get("volume") or 0)

    def _option_chain_rows(self, name: str, api_exchange: str, expiry: str) -> dict[str, dict]:
        """One expiry's option rows from GET /optionchains/{name}, keyed by ref_id.

        Empty when Nubra does not answer: the quotes already read are still good,
        so a failed chain leaves them as they are.
        """
        try:
            day = datetime.strptime(expiry, "%d-%b-%y").strftime("%Y%m%d")
            response = get_api_response(
                f"/optionchains/{url_quote(name, safe='')}?exchange={api_exchange}&expiry={day}",
                self.auth_token,
                "GET",
            )
            chain = response.get("chain")
            if not chain:
                logger.warning(f"No option chain for {name} {expiry}: {response.get('error')}")
                return {}
            rows = (chain.get("ce") or []) + (chain.get("pe") or [])
            return {str(row["ref_id"]): row for row in rows if row.get("ref_id")}
        except NubraSessionExpired:
            raise
        except Exception:
            logger.exception(f"Option chain for {name} {expiry} could not be read")
            return {}

    def _get_index_quote_via_rest(self, symbol: str, exchange: str) -> dict | None:
        """An index's last value and previous close from GET /optionchains/{name}/price.

        The feed sends an index nothing after the close, while this keeps
        answering with the closing value. It knows some indices by their feed
        name (INDIA_VIX) and others only by their option underlying (MIDCPNIFTY,
        whose feed name is NIFTY MID SELECT), so both are tried. It carries no
        open, high or low, which stay 0.

        Returns:
            dict: Quote data in OpenAlgo format, or None when Nubra serves no
                price for the index.
        """
        api_exchange = exchange.removesuffix("_INDEX")
        br_symbol = get_br_symbol(symbol, exchange) or symbol
        for name in dict.fromkeys((br_symbol, symbol)):
            response = get_api_response(
                f"/optionchains/{url_quote(name, safe='')}/price?exchange={api_exchange}",
                self.auth_token,
                "GET",
            )
            price = response.get("price")
            if price:
                return {
                    "bid": 0,
                    "ask": 0,
                    "open": 0,
                    "high": 0,
                    "low": 0,
                    "ltp": float(price) / 100,
                    "prev_close": float(response.get("prev_close") or 0) / 100,
                    "volume": 0,
                    "oi": 0,
                }
        logger.warning(f"Nubra serves no REST price for {symbol} on {exchange}")
        return None

    @_feed_gated(on_busy=lambda self, symbol, exchange: None)
    def _get_quotes_via_websocket(self, symbol: str, exchange: str) -> dict:
        """
        Try to get quotes via WebSocket channels.

        For indices: subscribes to the OHLCV channel (open) and the index
        channel (previous close, which the OHLCV channel does not carry).
        For instruments: subscribes to BOTH index and orderbook channels in
        parallel, waits once, then checks both — eliminating the double
        subscribe/wait cycle that previously added ~5s latency.

        Uses try/finally to guarantee unsubscribe even on exceptions.

        Returns:
            dict: Quote data in OpenAlgo format, or None if not available
        """
        websocket = None
        subscribed_type = None  # Track what we subscribed to for cleanup
        br_symbol = None
        ws_exchange = None
        token_int = None
        orderbook_subscribed = False
        index_also = False  # index request that also holds the index channel

        try:
            websocket = self.get_websocket()
            if not websocket or not websocket.is_connected:
                logger.debug("WebSocket not available, skipping WS quotes")
                return None

            # Determine the broker symbol and WS exchange
            br_symbol = get_br_symbol(symbol, exchange) or symbol
            if exchange == "NSE_INDEX":
                ws_exchange = "NSE"
            elif exchange == "BSE_INDEX":
                ws_exchange = "BSE"
            elif exchange in ("NFO", "CDS"):
                ws_exchange = "NSE"
            elif exchange == "BFO":
                ws_exchange = "BSE"
            else:
                ws_exchange = exchange

            is_index_request = exchange.endswith("_INDEX")

            if is_index_request:
                logger.info(f"Subscribing to WS OHLVC (1m) for {br_symbol} on {ws_exchange}")
                success = websocket.subscribe_ohlcv([br_symbol], "1m", ws_exchange)
                if success:
                    subscribed_type = "ohlcv"
                    index_also = bool(websocket.subscribe_index([br_symbol], ws_exchange))
            else:
                logger.info(f"Subscribing to WS index for {br_symbol} on {ws_exchange}")
                success = websocket.subscribe_index([br_symbol], ws_exchange)
                if success:
                    subscribed_type = "index"

                # Also subscribe to orderbook + greeks in parallel as fallback
                # (avoids a second subscribe/wait cycle if index channel yields no data)
                token = get_token(symbol, exchange)
                if token and str(token).isdigit():
                    token_int = int(token)
                    if websocket.subscribe_orderbook([token_int]):
                        websocket.change_orderbook_depth(5)
                        websocket.subscribe_greeks([token_int])
                        orderbook_subscribed = True

            if not success:
                return None

            # Single wait for all channels to deliver data. For an instrument it
            # ends as soon as the index channel, which is read first below, has
            # its quote; otherwise it lasts the full time, as before.
            def index_quote_arrived():
                quote = websocket.get_quote(ws_exchange, br_symbol)
                if not quote or quote.get("ltp", 0) <= 0:
                    return False
                # An index quote is complete once the index channel has added
                # the previous close to the candle channel's open.
                return not is_index_request or not index_also or quote.get("prev_close", 0) > 0

            _wait_for_feed(index_quote_arrived, _QUOTE_WAIT_SECONDS)

            # Check index/OHLCV channel first
            quote = websocket.get_quote(ws_exchange, br_symbol)

            if quote and quote.get("ltp", 0) > 0:
                logger.info(f"WS quote for {symbol}: LTP={quote['ltp']}")
                return {
                    "bid": float(quote.get("bid", 0)),
                    "ask": float(quote.get("ask", 0)),
                    "open": float(quote.get("open", 0)),
                    "high": float(quote.get("high", 0)),
                    "low": float(quote.get("low", 0)),
                    "ltp": float(quote.get("ltp", 0)),
                    "prev_close": float(quote.get("prev_close", 0)),
                    "volume": int(quote.get("volume", 0)),
                    "oi": int(quote.get("volume_oi", 0)),
                }

            # Check orderbook channel (already subscribed in parallel for instruments)
            if orderbook_subscribed and token_int is not None:
                depth = websocket.get_market_depth(token_int)
                if depth and depth.get("ltp", 0) > 0:
                    logger.info(f"WS quote (via depth) for {symbol}: LTP={depth['ltp']}")
                    best_bid = depth["bids"][0]["price"] if depth.get("bids") else 0
                    best_ask = depth["asks"][0]["price"] if depth.get("asks") else 0

                    return {
                        "bid": best_bid,
                        "ask": best_ask,
                        "open": float(depth.get("open", 0)),
                        "high": float(depth.get("high", 0)),
                        "low": float(depth.get("low", 0)),
                        "ltp": float(depth.get("ltp", 0)),
                        "prev_close": float(depth.get("prev_close", 0)),
                        "volume": int(depth.get("volume", 0)),
                        "oi": int(depth.get("oi", 0)),
                    }

            logger.debug(f"No WS quote data for {symbol} (checked index and orderbook)")
            return None

        except Exception as e:
            logger.warning(f"WebSocket quote failed for {symbol}: {e}")
            return None

        finally:
            # Guarantee unsubscribe even on exceptions
            if websocket:
                try:
                    if subscribed_type == "ohlcv" and br_symbol and ws_exchange:
                        websocket.unsubscribe_ohlcv([br_symbol], "1m", ws_exchange)
                    elif subscribed_type == "index" and br_symbol and ws_exchange:
                        websocket.unsubscribe_index([br_symbol], ws_exchange)
                    if index_also:
                        websocket.unsubscribe_index([br_symbol], ws_exchange)
                    if orderbook_subscribed and token_int is not None:
                        websocket.unsubscribe_orderbook([token_int])
                        websocket.unsubscribe_greeks([token_int])
                except Exception:
                    pass

    def _get_quotes_via_rest(self, symbol: str, exchange: str) -> dict:
        """
        Get quotes via Nubra's REST API.

        Instruments: GET /orderbooks/{ref_id}?levels=1, which needs a numeric
        ref_id. An index has none, so it is read from its price endpoint instead.

        Returns:
            dict: Quote data in OpenAlgo format, or None if failed
        """
        try:
            if exchange.endswith("_INDEX"):
                return self._get_index_quote_via_rest(symbol, exchange)

            # Get token (ref_id) for the symbol
            token = get_token(symbol, exchange)
            
            if not token:
                logger.warning(f"Could not find token for symbol {symbol} on {exchange}")
                return None

            # Verify token is numeric (ref_id)
            if not str(token).isdigit():
                logger.warning(f"Invalid token '{token}' for {symbol}. REST API requires numeric ref_id.")
                return None

            logger.debug(f"Fetching REST quotes for {symbol} on {exchange} with token {token}")

            # Call Nubra's orderbooks API with 1 level of depth for quotes
            response = get_api_response(
                f"/orderbooks/{token}?levels=1", self.auth_token, "GET"
            )
            
            # Extract orderBook data from response
            orderbook = response.get("orderBook", {})
            
            if not orderbook:
                logger.warning(f"Empty orderbook response for {symbol} on {exchange}")
                return None

            # Parse bid/ask from arrays
            # Prices are in paise, need to convert to rupees (divide by 100)
            bids = orderbook.get("bid", [])
            asks = orderbook.get("ask", [])

            bid_price = float(bids[0].get("p", 0)) / 100 if bids else 0
            ask_price = float(asks[0].get("p", 0)) / 100 if asks else 0
            ltp = float(orderbook.get("ltp", 0)) / 100

            # /orderbooks returns bid, ask, ltp, ltq, volume, ts and prev_close
            # only -- verified live across NSE, NFO and MCX ref_ids. It carries
            # no open/high/low and no open interest, so those stay 0 here and
            # are filled by the WebSocket path above, which does supply them.
            # Reading them off this response would look correct and always
            # yield zero.
            return {
                "bid": bid_price,
                "ask": ask_price,
                "open": 0,
                "high": 0,
                "low": 0,
                "ltp": ltp,
                "prev_close": float(orderbook.get("prev_close", 0)) / 100,
                "volume": int(orderbook.get("volume", 0)),
                "oi": 0,
            }

        except NubraSessionExpired:
            # An expired session is not a per-symbol failure. Returning None
            # here would let get_quotes() fall through to its zeroed-quote
            # fallback, reporting a dead session as a live price of 0.
            raise

        except Exception as e:
            # Propagate authentication errors
            if "Authentication failed" in str(e):
                raise

            logger.error(f"REST quote error for {symbol} on {exchange}: {str(e)}")
            return None

    @_feed_gated(
        on_busy=lambda self, symbols: self._get_multiquotes_sequential(symbols, use_ws=False)
    )
    def get_multiquotes(self, symbols: list) -> list:
        """
        Get real-time quotes for multiple symbols using batch WebSocket subscriptions.

        Instead of subscribing/waiting/unsubscribing per symbol (2s+ each), this method
        batch-subscribes ALL symbols at once, waits a single 2s window, then retrieves
        all cached data. Falls back to REST for any symbols that didn't get WS data,
        and to the option chain for options whose open interest the feed did not send.
        Uses try/finally to guarantee batch unsubscribe even on exceptions.

        Args:
            symbols: List of dicts with 'symbol' and 'exchange' keys
                     Example: [{'symbol': 'SBIN', 'exchange': 'NSE'}, ...]
        Returns:
            list: List of quote data for each symbol with format:
                  [{'symbol': 'SBIN', 'exchange': 'NSE', 'data': {...}}, ...]
        """
        websocket = None
        all_tokens = []
        index_by_exchange = {}

        try:
            websocket = self.get_websocket()
            if not websocket or not websocket.is_connected:
                logger.info("WebSocket not available, using REST fallback for multiquotes")
                # Under gthread a per-symbol feed attempt would queue at the
                # feed gate for a socket that is not there; go straight to REST.
                return self._get_multiquotes_sequential(
                    symbols, use_ws=not runtime.gthread_active()
                )

            results = []
            failed_symbols = []
            without_oi = []  # (symbol, exchange, data) the greeks feed sent no OI for

            # Classify symbols: orderbook (instruments) vs OHLCV (indices)
            orderbook_items = []  # (symbol, exchange, token_int)
            index_items = []      # (symbol, exchange, br_symbol, ws_exchange)

            for item in symbols:
                symbol = item["symbol"]
                exchange = item["exchange"]

                if exchange.endswith("_INDEX"):
                    br_symbol = get_br_symbol(symbol, exchange) or symbol
                    ws_exchange = "NSE" if exchange == "NSE_INDEX" else "BSE"
                    index_items.append((symbol, exchange, br_symbol, ws_exchange))
                else:
                    token = get_token(symbol, exchange)
                    if token and str(token).isdigit():
                        orderbook_items.append((symbol, exchange, int(token)))
                    else:
                        failed_symbols.append(item)

            # --- Batch subscribe orderbook + greeks (instruments) ---
            all_tokens = [t[2] for t in orderbook_items]
            if all_tokens:
                websocket.subscribe_orderbook(all_tokens)
                websocket.change_orderbook_depth(5)
                websocket.subscribe_greeks(all_tokens)
                logger.debug(f"Batch subscribed {len(all_tokens)} orderbook+greeks tokens")

            # --- Batch subscribe OHLCV (indices) ---
            for symbol, exchange, br_symbol, ws_exchange in index_items:
                index_by_exchange.setdefault(ws_exchange, []).append((symbol, exchange, br_symbol))

            for ws_exchange, syms in index_by_exchange.items():
                br_syms = [s[2] for s in syms]
                websocket.subscribe_ohlcv(br_syms, "1m", ws_exchange)

            # --- Single wait for all data to arrive ---
            # Up to the same two seconds, ending as soon as every instrument's
            # book is complete. A batch with an index waits the full time.
            def batch_arrived():
                if index_items:
                    return False
                return all(
                    _book_complete(websocket.get_market_depth(token_int))
                    for _symbol, _exchange, token_int in orderbook_items
                )

            _wait_for_feed(batch_arrived, _QUOTE_WAIT_SECONDS)

            # --- Collect orderbook results ---
            for symbol, exchange, token_int in orderbook_items:
                depth = websocket.get_market_depth(token_int)
                if depth and depth.get("ltp", 0) > 0:
                    best_bid = depth["bids"][0]["price"] if depth.get("bids") else 0
                    best_ask = depth["asks"][0]["price"] if depth.get("asks") else 0
                    results.append({
                        "symbol": symbol,
                        "exchange": exchange,
                        "data": {
                            "bid": best_bid,
                            "ask": best_ask,
                            "open": float(depth.get("open", 0)),
                            "high": float(depth.get("high", 0)),
                            "low": float(depth.get("low", 0)),
                            "ltp": float(depth.get("ltp", 0)),
                            "prev_close": float(depth.get("prev_close", 0)),
                            "volume": int(depth.get("volume", 0)),
                            "oi": int(depth.get("oi", 0)),
                        }
                    })
                    if "oi" not in depth:
                        without_oi.append((symbol, exchange, results[-1]["data"]))
                else:
                    failed_symbols.append({"symbol": symbol, "exchange": exchange})

            # --- Collect index results ---
            for ws_exchange, syms in index_by_exchange.items():
                for symbol, exchange, br_symbol in syms:
                    quote = websocket.get_quote(ws_exchange, br_symbol)
                    if quote and quote.get("ltp", 0) > 0:
                        results.append({
                            "symbol": symbol,
                            "exchange": exchange,
                            "data": {
                                "bid": float(quote.get("bid", 0)),
                                "ask": float(quote.get("ask", 0)),
                                "open": float(quote.get("open", 0)),
                                "high": float(quote.get("high", 0)),
                                "low": float(quote.get("low", 0)),
                                "ltp": float(quote.get("ltp", 0)),
                                "prev_close": float(quote.get("prev_close", 0)),
                                "volume": int(quote.get("volume", 0)),
                                "oi": int(quote.get("volume_oi", 0)),
                            }
                        })
                    else:
                        failed_symbols.append({"symbol": symbol, "exchange": exchange})

            # --- REST fallback for any symbols that didn't get WS data ---
            if failed_symbols:
                logger.info(f"Batch WS: {len(failed_symbols)}/{len(symbols)} symbols need REST fallback")
                for item in failed_symbols:
                    sym = item["symbol"]
                    exch = item["exchange"]
                    try:
                        rest_quote = self._get_quotes_via_rest(sym, exch)
                        results.append({
                            "symbol": sym,
                            "exchange": exch,
                            "data": rest_quote or {
                                "bid": 0, "ask": 0, "open": 0, "high": 0,
                                "low": 0, "ltp": 0, "prev_close": 0, "volume": 0, "oi": 0,
                            }
                        })
                        without_oi.append((sym, exch, results[-1]["data"]))
                    except NubraSessionExpired:
                        # Not a per-symbol failure -- every remaining symbol
                        # would fail identically, and the zeroed placeholder
                        # below would publish a dead session as real prices.
                        raise

                    except Exception as e:
                        logger.warning(f"REST fallback failed for {sym}: {e}")
                        results.append({
                            "symbol": sym,
                            "exchange": exch,
                            "data": {
                                "bid": 0, "ask": 0, "open": 0, "high": 0,
                                "low": 0, "ltp": 0, "prev_close": 0, "volume": 0, "oi": 0,
                            }
                        })

            self._fill_from_option_chain(without_oi)

            logger.info(f"Batch multiquotes: {len(results)} results for {len(symbols)} symbols")
            return results

        except NubraSessionExpired:
            raise

        except Exception as e:
            logger.exception("Error fetching multiquotes (batch)")
            raise Exception(f"Error fetching multiquotes: {e}")

        finally:
            # Guarantee batch unsubscribe even on exceptions
            if websocket:
                try:
                    if all_tokens:
                        websocket.unsubscribe_orderbook(all_tokens)
                        websocket.unsubscribe_greeks(all_tokens)
                    for ws_exchange, syms in index_by_exchange.items():
                        br_syms = [s[2] for s in syms]
                        websocket.unsubscribe_ohlcv(br_syms, "1m", ws_exchange)
                except Exception:
                    pass

    def _get_multiquotes_sequential(self, symbols: list, use_ws: bool = True) -> list:
        """
        Fallback: fetch quotes one-by-one when WebSocket is not available.
        Uses REST API with thread pool for concurrency.

        Args:
            symbols: List of dicts with 'symbol' and 'exchange' keys.
            use_ws: False skips the per-symbol feed attempt. The feed gate's
                refusal passes False (gthread only): each pool worker would
                otherwise wait the whole ceiling at the same gate again before
                reaching REST, holding the request far past the bound the gate
                exists to keep.
        """
        import concurrent.futures

        results = []
        fetch = self._read_quote if use_ws else self._get_quotes_rest_only

        def fetch_single_quote(item):
            symbol = item["symbol"]
            exchange = item["exchange"]
            try:
                quote_data = fetch(symbol, exchange)
                return {"symbol": symbol, "exchange": exchange, "data": quote_data}
            except NubraSessionExpired:
                # Let it out of the worker so the batch fails as a whole rather
                # than reporting an expired session as N per-symbol errors.
                raise
            except Exception as e:
                logger.warning(f"Failed to fetch quote for {symbol}: {e}")
                return {"symbol": symbol, "exchange": exchange, "error": str(e)}

        with _quote_fanout_pool() as executor:
            future_to_symbol = {executor.submit(fetch_single_quote, item): item for item in symbols}
            for future in concurrent.futures.as_completed(future_to_symbol):
                try:
                    results.append(future.result())
                except NubraSessionExpired:
                    raise
                except Exception as e:
                    logger.error(f"Generate quote exception: {e}")

        self._fill_from_option_chain(
            [
                (item["symbol"], item["exchange"], item["data"])
                for item in results
                if "data" in item and not item["data"].get("oi")
            ]
        )
        return results

    def _get_quotes_rest_only(self, symbol: str, exchange: str) -> dict:
        """_read_quote without the feed attempt: REST, then zeros, as _read_quote falls back."""
        try:
            rest_quote = self._get_quotes_via_rest(symbol, exchange)
            if rest_quote:
                return rest_quote
            logger.info(f"No quote data available for {symbol} on {exchange}")
            return {
                "bid": 0,
                "ask": 0,
                "open": 0,
                "high": 0,
                "low": 0,
                "ltp": 0,
                "prev_close": 0,
                "volume": 0,
                "oi": 0,
            }
        except NubraSessionExpired:
            raise
        except Exception as e:
            logger.error(f"Error fetching quotes for {symbol} on {exchange}: {str(e)}")
            raise Exception(f"Error fetching quotes: {str(e)}") from e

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
        Get market depth for given symbol.
        
        Strategy:
        1. Try WebSocket orderbook channel first (works for instruments)
        2. Fall back to REST API /orderbooks/{ref_id}?levels=5
        3. Return zeros for indices (no depth available)
        
        Args:
            symbol: Trading symbol
            exchange: Exchange (e.g., NSE, BSE, NFO, BFO, CDS, MCX, NSE_INDEX, BSE_INDEX)
        Returns:
            dict: Market depth data with bids, asks and other details
        """
        try:
            # --- Attempt 1: WebSocket orderbook channel (non-index only) ---
            if not exchange.endswith('_INDEX'):
                ws_depth = self._get_depth_via_websocket(symbol, exchange)
                if ws_depth:
                    return self._with_option_oi(ws_depth, symbol, exchange)

                # --- Attempt 2: REST API fallback ---
                rest_depth = self._get_depth_via_rest(symbol, exchange)
                if rest_depth:
                    return self._with_option_oi(rest_depth, symbol, exchange)

            # --- Fallback: return zeros (indices or no data) ---
            if exchange.endswith('_INDEX'):
                logger.info(f"Index depth not available for {symbol} on {exchange}")
            return {
                "bids": [{"price": 0, "quantity": 0} for _ in range(5)],
                "asks": [{"price": 0, "quantity": 0} for _ in range(5)],
                "high": 0,
                "low": 0,
                "ltp": 0,
                "ltq": 0,
                "open": 0,
                "prev_close": 0,
                "volume": 0,
                "oi": 0,
                "totalbuyqty": 0,
                "totalsellqty": 0,
            }

        except NubraSessionExpired:
            raise

        except Exception as e:
            raise Exception(f"Error fetching market depth: {str(e)}")

    @_feed_gated(on_busy=lambda self, symbol, exchange: None)
    def _get_depth_via_websocket(self, symbol: str, exchange: str) -> dict:
        """
        Try to get market depth via WebSocket orderbook channel.
        Uses try/finally to guarantee unsubscribe even on exceptions.

        Returns:
            dict: Depth data in OpenAlgo format, or None if not available
        """
        websocket = None
        token_int = None
        subscribed = False

        try:
            websocket = self.get_websocket()
            if not websocket or not websocket.is_connected:
                logger.debug("WebSocket not available, skipping WS depth")
                return None

            # Get token (ref_id) for orderbook subscription
            token = get_token(symbol, exchange)
            if not token or not str(token).isdigit():
                logger.debug(f"No numeric token for {symbol}, can't use WS orderbook")
                return None

            token_int = int(token)
            logger.debug(f"Subscribing to WS orderbook+greeks for token {token_int}")
            success = websocket.subscribe_orderbook([token_int])
            if not success:
                return None
            subscribed = True

            # Set orderbook depth (required to activate data flow, per SDK pattern)
            websocket.change_orderbook_depth(5)
            websocket.subscribe_greeks([token_int])

            # Poll for data (check every 0.5s, up to 5s). Within each half
            # second, a complete book ends the wait at once; otherwise the book
            # is read at the half second as before.
            depth = None
            for _ in range(_DEPTH_STEPS):
                if _wait_for_feed(
                    lambda: _book_complete(websocket.get_market_depth(token_int)),
                    _DEPTH_STEP_SECONDS,
                ):
                    depth = websocket.get_market_depth(token_int)
                    break
                depth = websocket.get_market_depth(token_int)
                if depth and depth.get("ltp", 0) > 0:
                    break

            if depth and depth.get("ltp", 0) > 0:
                logger.info(f"WS depth for {symbol}: LTP={depth['ltp']}")

                bids = depth.get("bids", [{"price": 0, "quantity": 0}] * 5)
                asks = depth.get("asks", [{"price": 0, "quantity": 0}] * 5)

                formatted_bids = [{"price": float(b.get("price", 0)), "quantity": int(b.get("quantity", 0))} for b in bids[:5]]
                formatted_asks = [{"price": float(a.get("price", 0)), "quantity": int(a.get("quantity", 0))} for a in asks[:5]]

                return {
                    "bids": formatted_bids,
                    "asks": formatted_asks,
                    "high": float(depth.get("high", 0)),
                    "low": float(depth.get("low", 0)),
                    "ltp": float(depth.get("ltp", 0)),
                    "ltq": int(depth.get("ltq", 0)),
                    "open": float(depth.get("open", 0)),
                    "prev_close": float(depth.get("prev_close", 0)),
                    "volume": int(depth.get("volume", 0)),
                    "oi": int(depth.get("oi", 0)),
                    "totalbuyqty": int(depth.get("totalbuyqty", 0)),
                    "totalsellqty": int(depth.get("totalsellqty", 0)),
                }

            logger.debug(f"No WS depth data for {symbol}")
            return None

        except Exception as e:
            logger.warning(f"WebSocket depth failed for {symbol}: {e}")
            return None

        finally:
            # Guarantee unsubscribe even on exceptions
            if websocket and subscribed and token_int is not None:
                try:
                    websocket.unsubscribe_orderbook([token_int])
                    websocket.unsubscribe_greeks([token_int])
                except Exception:
                    pass

    def _get_depth_via_rest(self, symbol: str, exchange: str) -> dict:
        """
        Get market depth via Nubra's REST orderbooks API.
        Original REST implementation preserved as fallback.
        
        Nubra API: GET /orderbooks/{ref_id}?levels=5
        
        Returns:
            dict: Depth data in OpenAlgo format, or None if failed
        """
        try:
            if exchange.endswith('_INDEX'):
                return None

            token = get_token(symbol, exchange)
            
            if not token:
                logger.warning(f"Could not find token for symbol {symbol} on {exchange}")
                return None

            if not str(token).isdigit():
                logger.warning(f"Invalid token '{token}' for {symbol}. REST requires numeric ref_id.")
                return None

            logger.debug(f"Fetching REST depth for {symbol} on {exchange} with token {token}")

            response = get_api_response(
                f"/orderbooks/{token}?levels=5", self.auth_token, "GET"
            )

            logger.debug(f"Nubra REST depth raw response: {json.dumps(response, indent=2) if isinstance(response, dict) else response}")

            orderbook = response.get("orderBook", {})
            if not orderbook:
                logger.warning(f"Empty orderbook response for {symbol}. Raw: {str(response)[:200]}")
                return None

            # Parse bid/ask from arrays
            # Nubra format: {"p": price in paise, "q": quantity, "o": num_orders}
            bid_orders = orderbook.get("bid", [])
            ask_orders = orderbook.get("ask", [])
            
            bids = []
            asks = []

            for i in range(5):
                if i < len(bid_orders):
                    bid = bid_orders[i]
                    bids.append({
                        "price": float(bid.get("p", 0)) / 100,
                        "quantity": int(bid.get("q", 0))
                    })
                else:
                    bids.append({"price": 0, "quantity": 0})

            for i in range(5):
                if i < len(ask_orders):
                    ask = ask_orders[i]
                    asks.append({
                        "price": float(ask.get("p", 0)) / 100,
                        "quantity": int(ask.get("q", 0))
                    })
                else:
                    asks.append({"price": 0, "quantity": 0})

            totalbuyqty = sum(bid.get("q", 0) for bid in bid_orders)
            totalsellqty = sum(ask.get("q", 0) for ask in ask_orders)
            
            ltp = float(orderbook.get("ltp", 0)) / 100
            ltq = int(orderbook.get("ltq", 0))
            volume = int(orderbook.get("volume", 0))

            return {
                "bids": bids,
                "asks": asks,
                "high": float(orderbook.get("high", 0)) / 100,
                "low": float(orderbook.get("low", 0)) / 100,
                "ltp": ltp,
                "ltq": ltq,
                "open": float(orderbook.get("open", 0)) / 100,
                "prev_close": float(orderbook.get("prev_close", 0)) / 100,
                "volume": volume,
                "oi": int(orderbook.get("oi", 0)),
                "totalbuyqty": totalbuyqty,
                "totalsellqty": totalsellqty,
            }

        except NubraSessionExpired:
            # Same reasoning as _get_quotes_via_rest: returning None here lets
            # get_depth() fall through to its zeroed-depth fallback, reporting a
            # dead session as an empty book.
            raise

        except Exception as e:
            logger.error(f"REST depth error for {symbol} on {exchange}: {str(e)}")
            return None

    def get_intervals(self) -> list:
        """
        Get list of supported intervals for historical data.
        
        Based on Nubra API: 1s, 1m, 2m, 3m, 5m, 15m, 30m, 1h, 1d, 1w
        OpenAlgo supported: 1m, 3m, 5m, 15m, 30m, 1h, D
        
        Returns:
            list: List of supported interval strings
        """
        return list(self.timeframe_map.keys())


