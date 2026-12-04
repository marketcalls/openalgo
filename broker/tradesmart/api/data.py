import json
import math
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import nullcontext
from datetime import date, datetime, timedelta

import pandas as pd

from broker.tradesmart.api.baseurl import parse_auth, post, resolve_uid
from broker.tradesmart.api.rate_limiter import (
    MAX_RETRIES,
    TRADESMART_QUOTE_MAX_PER_SECOND,
    apply_rate_limit,
    is_rate_limit_error,
    retry_delay,
)
from database.market_calendar_db import get_market_timings_for_date
from database.token_db import get_br_symbol, get_token
from utils import runtime
from utils.broker_backpressure import BrokerBusyError
from utils.logging import get_logger
from utils.shared_executors import get_executor
from utils.thread_safe_cache import LockedTTLCache

logger = get_logger(__name__)

# Under the gthread worker the REST quote fallback uses one process-wide pool of
# this size instead of up to 90 new threads per request: those are real OS
# threads there, outside the request pool, all competing for the shared httpx
# connections that order placement also uses.
_REST_QUOTE_SHARED_WORKERS = 16


def _rest_quote_pool(pending: int):
    """The executor for one REST quote fan-out, as a context manager.

    Under eventlet and the dev server this is a pool of its own per call,
    exactly as before. Under gthread it is the shared pool, which the ``with``
    block must not shut down.
    """
    if runtime.gthread_active():
        return nullcontext(get_executor("tradesmart-rest-quotes", _REST_QUOTE_SHARED_WORKERS))
    # Sized to the quote budget (100/sec), not the general one: threads are
    # spawned lazily, so a short list still costs only len(pending) threads.
    return ThreadPoolExecutor(max_workers=min(TRADESMART_QUOTE_MAX_PER_SECOND, pending))


def _as_float(value, default=0.0):
    """Noren numbers arrive as strings, and as ``''`` or absent when unset."""
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _as_int(value, default=0):
    """Integer form of :func:`_as_float`; volumes and OI still arrive as '123.0'."""
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _candle_price(value: object) -> float:
    """A TPSeries/EOD price, or NaN when it is absent, blank or not finite.

    Reading an absent price as 0.0 made a real-looking candle with a zero open
    or low; NaN lets _repair_candles drop the bar instead.
    """
    price = _as_float(value, math.nan)
    return price if math.isfinite(price) else math.nan


def _candle_count(value: object) -> int:
    """A volume or OI as an int; absent, blank or non-finite reads as 0.

    int(float("inf")) raises OverflowError, which failed the whole history.
    """
    count = _as_float(value, 0.0)
    return int(count) if math.isfinite(count) else 0


# Index tsym as /GetSecurityInfo reports it, keyed (exchange, token). The scrip
# master's TradingSymbol for an NSE index ('NIFTY INDEX', 'FINNIFTY') is not the
# name /EODChartData accepts ('Nifty 50', 'Nifty Fin Service'), and neither file
# column matches it for every index. Index tsyms change rarely; a day's TTL keeps
# a rename from sticking past the next session.
_index_tsym_cache = LockedTTLCache(maxsize=64, ttl=24 * 3600)


def _index_eod_symbol(exchange: str, token: str, fallback: str, auth_token: str) -> str:
    """The tsym /EODChartData needs for an index, resolved by token.

    Falls back to the stored broker symbol when /GetSecurityInfo does not
    answer, so a failed lookup costs nothing that was working before.
    """
    key = (exchange, str(token))
    cached = _index_tsym_cache.get(key)
    if cached:
        return cached
    try:
        apply_rate_limit("/GetSecurityInfo")
        info = post(
            "/GetSecurityInfo",
            {"uid": resolve_uid(auth_token), "exch": exchange, "token": str(token)},
            auth_token,
        ).json()
    except Exception:
        logger.exception(f"GetSecurityInfo failed for {exchange}:{token}")
        return fallback
    tsym = info.get("tsym") if isinstance(info, dict) and info.get("stat") == "Ok" else None
    if not tsym:
        return fallback
    _index_tsym_cache[key] = tsym
    return tsym


def _drop_preopen_bars(df: pd.DataFrame) -> pd.DataFrame:
    """Drop the pre-open bar TPSeries puts at the start of a session.

    On NSE/BSE cash and indices, 1m TPSeries opens each date with a bar holding
    the pre-open discovered price: flat OHLC and zero volume (RELIANCE
    18-11-2026 09:14 1370.0 x4, vol 0, before the 09:15 bar that opens at
    1367.0). It is not a trade, and the session's first candle is the one after
    it (QA HS-07). F&O and MCX send no such bar.

    It is recognised by its shape, not a session time, so special sessions are
    covered too: the first bar of an IST date that is flat, has zero volume and
    is followed by more bars that date. Index bars always carry zero volume,
    but their first trading bar is not flat, so it is kept.
    """
    if df.empty:
        return df
    df = df.sort_values("timestamp").reset_index(drop=True)
    day = pd.to_datetime(df["timestamp"], unit="s", utc=True).dt.tz_convert("Asia/Kolkata").dt.date
    first_of_day = ~day.duplicated(keep="first")
    more_that_day = day.duplicated(keep=False)
    flat = (df["open"] == df["high"]) & (df["high"] == df["low"]) & (df["low"] == df["close"])
    preopen = first_of_day & more_that_day & flat & (df["volume"] == 0)
    if preopen.any():
        logger.debug(f"Dropped {int(preopen.sum())} pre-open bar(s) from TPSeries history")
    return df[~preopen].reset_index(drop=True)


def _today_candle(quotes: dict, today_ts: int) -> dict | None:
    """Today's daily candle from a quote, or None when a price is not usable.

    The quote reads an absent price as 0, and a 0 open or low passes
    _repair_candles (it is finite) and is charted as a drop to zero, so the
    candle is left out until the quote carries all four prices.
    """
    prices = {
        "open": _candle_price(quotes.get("open")),
        "high": _candle_price(quotes.get("high")),
        "low": _candle_price(quotes.get("low")),
        "close": _candle_price(quotes.get("ltp")),
    }
    if not all(price > 0 for price in prices.values()):
        logger.info("HISTORY API - Leaving out today's daily candle: the quote has no full OHLC")
        return None
    return {"timestamp": today_ts, **prices, "volume": _candle_count(quotes.get("volume")), "oi": 0}


def _repair_candles(df: pd.DataFrame, exchange: str, symbol: str, interval: str) -> pd.DataFrame:
    """Make every candle satisfy low <= open, close <= high with volume >= 0.

    Chart clients validate that invariant and reject the whole series over one
    bad bar ("History contains an invalid candle" on /trading).

    TPSeries reports a bar's volume (``intv``) as the change in the running day
    volume, and on NSE that running total drops back at 15:20 for the closing
    session. Observed on NSE BHEL 1m: 30-11-2026 15:20 intv=-6,740,114, then
    -707, -68 and -193 at 15:22, 15:23 and 15:28; the 15:20 bar of 01-12,
    02-12 and 03-12 is negative too. Same Noren behaviour and the same repair as
    broker/shoonya/api/data.py::_repair_candles: the open and the close are
    prices that traded, so the wick is widened to cover them, and a volume that
    cannot be true is zeroed rather than costing the bar its prices. Rows still
    missing an OHLC value are dropped: a NaN reaches the client as an invalid
    candle too, and there is no honest repair.
    """
    if df.empty:
        return df

    ohlc = ["open", "high", "low", "close"]

    # notna() accepts infinities, which the chart rejects as well.
    df = df.copy()
    df[ohlc] = df[ohlc].replace([math.inf, -math.inf], math.nan)
    usable = df[ohlc].notna().all(axis=1)
    if not usable.all():
        logger.warning(
            f"HISTORY API - Dropping {int((~usable).sum())} candle(s) with missing "
            f"OHLC for {exchange}:{symbol} {interval}"
        )
        df = df[usable].reset_index(drop=True)
        if df.empty:
            return df

    high = df[ohlc].max(axis=1)
    low = df[ohlc].min(axis=1)
    broken = (high != df["high"]) | (low != df["low"])
    if broken.any():
        logger.info(
            f"HISTORY API - Widened {int(broken.sum())} candle(s) whose high/low "
            f"excluded their own open/close for {exchange}:{symbol} {interval}"
        )
        df["high"] = high
        df["low"] = low

    volume = pd.to_numeric(df["volume"], errors="coerce")
    invalid = ~(volume.abs() < math.inf) | (volume < 0)
    if invalid.any():
        logger.warning(
            f"HISTORY API - Zeroing {int(invalid.sum())} negative or unreadable volume(s) "
            f"for {exchange}:{symbol} {interval}"
        )
        df["volume"] = volume.where(~invalid, 0).astype("int64")
    return df


#: Index history follows its exchange's session in the market calendar.
_CALENDAR_EXCHANGE = {"NSE_INDEX": "NSE", "BSE_INDEX": "BSE"}


def _session_window(day: date, exchange: str, cache: dict) -> tuple[int, int] | None:
    """The exchange's session on `day` as epoch seconds, from OpenAlgo's market calendar.

    A special session answers its own window (Muhurat 2026: 14:20 to 15:30).
    None when the calendar has no session that day or cannot be read: no
    session time is assumed here. `cache` holds one answer per day for one
    history request.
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


def _merge_same_time(rows: list[dict]) -> list[dict]:
    """Fold rows that now share a timestamp, in the order they traded."""
    merged: dict[int, dict] = {}
    for row in rows:
        same = merged.get(row["timestamp"])
        if same is None:
            merged[row["timestamp"]] = dict(row)
            continue
        same["high"] = max(same["high"], row["high"])
        same["low"] = min(same["low"], row["low"])
        same["close"] = row["close"]
        same["volume"] += row["volume"]
        same["oi"] = row["oi"]
    return sorted(merged.values(), key=lambda r: r["timestamp"])


def _fit_to_session(df: pd.DataFrame, exchange: str, bar_seconds: int) -> pd.DataFrame:
    """Keep every intraday bar inside the exchange session the chart resamples against.

    /trading builds 2m, 45m, 3h and 4h from TradeSmart's 1m, 15m, 1h and 2h
    bars by session, and refuses the whole history over one bar outside it
    ("Unknown source candle boundaries"). TPSeries sends such bars: on Muhurat
    2026 (session 14:20 to 15:30) BSE 15m and 1h start at 14:15 and CDS 15m,
    1h and 2h run to a 15:30 bar; BFO 1m has bars from 09:09 and at 15:41 on
    ordinary days.

    As for Flattrade (broker/flattrade/api/data.py::_open_at_discovered_price),
    a bar wholly before the open is a pre-open bar: it is left out and the
    day's first session bar opens at its close, the discovered price. A bar
    that starts before the open but runs past it is moved to the open. A bar
    at or after the close holds trades the calendar does not show, so it is
    folded into the day's last session bar rather than thrown away; with no
    session bar that day it is left out, since stamping it at the open would
    show after-hours trades as the opening. A day the calendar does not cover
    keeps every bar as sent. A bar without a finite price is left out before
    any of this, as _repair_candles would drop it: merged into a session bar it
    would take that bar's close, and the session bar with it.
    """
    if df.empty:
        return df
    days = pd.to_datetime(df["timestamp"], unit="s", utc=True).dt.tz_convert("Asia/Kolkata").dt.date
    windows: dict = {}
    pre_open_close: dict = {}
    last_in_session: dict = {}
    rows: list[dict] = []
    outside = 0
    for row, day in zip(df.to_dict("records"), days, strict=True):
        if not all(math.isfinite(row[key]) for key in ("open", "high", "low", "close")):
            continue
        window = _session_window(day, exchange, windows)
        stamp = int(row["timestamp"])
        if window is None or window[0] <= stamp < window[1]:
            rows.append(row)
            if window is not None:
                last_in_session[day] = stamp
            continue
        outside += 1
        opens, closes = window
        if stamp + bar_seconds <= opens:
            pre_open_close[day] = row["close"]
        elif stamp < opens:
            rows.append({**row, "timestamp": opens})
            last_in_session[day] = opens
        elif day in last_in_session:
            rows.append({**row, "timestamp": last_in_session[day]})
    if not outside:
        return df

    fitted = _merge_same_time(rows)
    first_of_day: dict = {}
    for row in fitted:
        first_of_day.setdefault(pd.Timestamp(row["timestamp"], unit="s", tz="UTC").tz_convert("Asia/Kolkata").date(), row)
    for day, price in pre_open_close.items():
        first = first_of_day.get(day)
        if first is not None:
            first["open"] = price
            first["high"] = max(first["high"], price)
            first["low"] = min(first["low"], price)
    logger.info(
        f"HISTORY API - Fitted {outside} bar(s) outside the {exchange} session into it"
    )
    return pd.DataFrame(fitted, columns=df.columns)


def _normalize_data_exchange(exchange):
    """Map OpenAlgo index pseudo-exchanges to their parent cash exchange for data."""
    if exchange == "NSE_INDEX":
        return "NSE"
    if exchange == "BSE_INDEX":
        return "BSE"
    return exchange


def _get_api_response(endpoint, auth, payload, retry_count=0):
    """Rate-limited POST returning parsed JSON (dict or list).

    Paced by the gates in broker.tradesmart.api.rate_limiter: quote endpoints
    against their own 100/sec budget, every other endpoint against the shared
    10/sec + 120/min per-user budget.

    Retries with exponential backoff when TradeSmart reports a rate-limit hit,
    so a burst of quote requests (e.g. a 90+ symbol option chain or the OI
    tracker) degrades to slower-but-successful instead of failing the batch.
    """
    apply_rate_limit(endpoint)
    payload.setdefault("uid", resolve_uid(auth))
    response = post(endpoint, payload, auth)
    parsed = json.loads(response.text)

    if is_rate_limit_error(parsed) and retry_count < MAX_RETRIES:
        delay = retry_delay(retry_count)
        logger.warning(
            f"TradeSmart rate limit hit on {endpoint} ({parsed.get('emsg')}). "
            f"Retrying in {delay}s (attempt {retry_count + 1}/{MAX_RETRIES})"
        )
        time.sleep(delay)
        return _get_api_response(endpoint, auth, payload, retry_count + 1)

    return parsed


# ---------------------------------------------------------------------------
# WebSocket-backed bulk quotes
#
# Why this exists:
# Noren exposes no batch-quote endpoint -- ``/GetQuotes`` takes exactly one
# token. An option chain of 41 strikes is 82 legs, so the REST path costs 82
# separate round trips per refresh. Quotes are metered at 100/sec (see
# ``broker.tradesmart.api.rate_limiter``), so the pacing gate no longer blocks
# that, but 82 sequential HTTP requests every 30 seconds is still 82 requests'
# worth of latency and connection overhead for data one subscribe delivers.
#
# The streaming API has no such problem. One subscribe message carries every
# token::
#
#     {"t": "d", "k": "NFO|54321#NFO|54322#..."}
#
# and the broker answers with a ``dk`` acknowledgement per token containing the
# full snapshot -- ltp, OHLC, volume, OI and five levels of depth. That is the
# whole chain in a single round trip, and it costs nothing against the REST
# budget. The docs note that "touchline and depth messages after the first
# acknowledgement may contain only the changed fields", which is why updates are
# merged into the snapshot rather than replacing it.
#
# Depth (``t=d``) rather than touchline (``t=t``) because the option chain needs
# bid/ask and quantities, which touchline does not carry. The browser's own
# option-chain subscription uses Depth mode for the same reason.
#
# Connection model:
# The socket lives in a module-level registry, NOT on the BrokerData instance:
# ``services/quotes_service.py`` and ``services/option_chain_service.py`` build a
# fresh ``BrokerData(auth_token)`` for every request, so an instance attribute is
# empty on arrival and the connection would be rebuilt and re-authenticated on
# every call. This mirrors ``broker.aliceblue.api.data``, which hit exactly that
# problem.
#
# Keyed by bearer token so a re-login gets a fresh socket instead of reusing one
# authenticated with a dead token. OpenAlgo is single-user and single-broker per
# instance, so any key other than the current one is stale by definition and is
# closed when a new one appears -- that keeps the registry at one live socket
# without needing a logout hook.
#
# Opening a second Noren session is safe here: TradeSmart already runs two
# concurrently in production, the market-data adapter
# (``broker/tradesmart/streaming/tradesmart_adapter.py``) and the order-update
# adapter (``tradesmart_order_adapter.py``), which the latter documents as
# deliberately "its own connection rather than" a shared one.
#
# Subscriptions are left open after a fetch so the next poll is served from the
# warm snapshot cache instead of another round trip, bounded by
# ``MAX_SUBSCRIBED_SCRIPS`` with least-recently-used eviction.
# ---------------------------------------------------------------------------

#: Resolved on first use by :func:`_websocket_cls`. Tests substitute a double
#: by setting this directly.
TradeSmartWebSocket = None


def _websocket_cls():
    """The Noren websocket client, imported lazily.

    Not a module-scope import for two reasons. ``broker.tradesmart.streaming``
    imports the market-data adapter in its ``__init__``, that adapter imports
    ``websocket_proxy``, and ``websocket_proxy.__init__`` imports the adapter
    back -- so entering the streaming package first raises ImportError on the
    half-built module. Importing ``websocket_proxy`` first resolves the cycle
    the same way the running app does.

    Deferring it also keeps the whole proxy stack out of the import path of
    ``broker.tradesmart.api.data``, which every quote request loads and which
    otherwise has no reason to pull in the streaming server.
    """
    global TradeSmartWebSocket
    if TradeSmartWebSocket is None:
        import websocket_proxy  # noqa: F401  (import for cycle ordering only)
        from broker.tradesmart.streaming.tradesmart_websocket import (
            TradeSmartWebSocket as _cls,
        )

        TradeSmartWebSocket = _cls
    return TradeSmartWebSocket


#: Upper bound on scrips held subscribed on the shared socket. An option chain
#: is ~82 legs, so this absorbs several underlyings and expiries before
#: evicting. Well under the 1000/connection ceiling the proxy assumes.
MAX_SUBSCRIBED_SCRIPS = 500

#: How long to wait for the acknowledgements of a freshly subscribed batch.
#: Already-subscribed scrips are served from cache and do not wait at all.
SNAPSHOT_TIMEOUT = 4.0

_POLL_INTERVAL = 0.02

#: Noren message types carrying market data: depth/touchline acknowledgements
#: (full snapshot) and their subsequent feeds (changed fields only).
_DATA_MESSAGE_TYPES = frozenset({"dk", "df", "tk", "tf"})

_REGISTRY: dict[str, "_QuoteStream"] = {}
_REGISTRY_LOCK = threading.Lock()


def scrip_key(exchange: str, token: str) -> str:
    """Noren subscription key for one instrument, ``EXCHANGE|TOKEN``."""
    return f"{exchange}|{token}"


class _QuoteStream:
    """One authenticated Noren socket plus the snapshot cache it feeds.

    Thread-safe: the websocket reader thread writes snapshots while request
    threads read them.
    """

    def __init__(self, uid: str, bearer: str):
        self._uid = uid
        self._bearer = bearer
        self._lock = threading.RLock()
        self._snapshots: dict[str, dict] = {}
        # scrip -> last time it was asked for; ordered oldest-first for eviction.
        self._subscribed: OrderedDict[str, float] = OrderedDict()
        self._ws: TradeSmartWebSocket | None = None

    # -- connection ------------------------------------------------------

    def _ensure_connected(self) -> bool:
        """Connect if needed. Returns whether a live socket is available."""
        with self._lock:
            if self._ws is not None and self._ws.is_connected():
                return True

            # Drop whatever was there before replacing it, so a dead socket and
            # its reader/heartbeat threads are not left behind.
            self._close_locked()

            ws = _websocket_cls()(
                user_id=self._uid,
                actid=self._uid,
                accesstoken=self._bearer,
                on_message=self._on_message,
            )
            if not ws.connect():
                logger.warning("TradeSmart quote stream failed to connect")
                try:
                    ws.stop()
                except Exception as exc:
                    logger.warning(f"Error stopping unconnected quote stream: {exc}")
                return False

            self._ws = ws
            # A new socket has none of the old subscriptions, and the cached
            # snapshots behind them are no longer being refreshed.
            self._subscribed.clear()
            self._snapshots.clear()
            logger.info("TradeSmart quote stream connected")
            return True

    def _close_locked(self) -> None:
        """Stop the socket and forget its state. Caller holds the lock."""
        ws, self._ws = self._ws, None
        self._subscribed.clear()
        self._snapshots.clear()
        if ws is None:
            return
        try:
            ws.stop()
        except Exception as exc:
            logger.warning(f"Error closing TradeSmart quote stream: {exc}")

    def stop(self) -> None:
        with self._lock:
            self._close_locked()

    # -- feed ------------------------------------------------------------

    def _on_message(self, _ws, message: str) -> None:
        """Merge one feed message into the snapshot cache.

        Noren sends the complete record on the first acknowledgement and only
        changed fields afterwards, so fields are merged rather than replaced --
        a delta carrying just ``lp`` must not erase OI and depth.
        """
        try:
            data = json.loads(message)
        except (json.JSONDecodeError, TypeError):
            return

        if data.get("t") not in _DATA_MESSAGE_TYPES:
            return

        exchange = data.get("e")
        token = data.get("tk")
        if not exchange or not token:
            return

        key = scrip_key(exchange, token)
        with self._lock:
            # Only track what we currently hold a subscription for. Eviction
            # walks _subscribed, so a snapshot keyed outside it could never be
            # reclaimed: an unsubscribe the broker rejected, or ticks still in
            # flight for a scrip just given back, would grow this dict for the
            # life of the worker. _subscribed is written before the subscribe
            # message goes out, so acknowledgements are never dropped as
            # untracked.
            if key not in self._subscribed:
                return

            snapshot = self._snapshots.get(key)
            if snapshot is None:
                self._snapshots[key] = dict(data)
            else:
                snapshot.update(data)

    # -- subscription ----------------------------------------------------

    def _evict_locked(self, keep: set[str]) -> None:
        """Unsubscribe least-recently-used scrips until back under the cap.

        ``keep`` is the current request's scrips, which are never evicted.
        """
        stale = []
        while len(self._subscribed) > MAX_SUBSCRIBED_SCRIPS:
            for key in list(self._subscribed):
                if key not in keep:
                    del self._subscribed[key]
                    self._snapshots.pop(key, None)
                    stale.append(key)
                    break
            else:
                # Everything left belongs to this request; nothing to give back.
                break

        if stale and self._ws is not None:
            try:
                self._ws.unsubscribe_depth("#".join(stale))
            except Exception as exc:
                logger.warning(f"Error unsubscribing {len(stale)} stale scrips: {exc}")

    def snapshots(self, scrips: list[str], timeout: float = SNAPSHOT_TIMEOUT) -> dict[str, dict]:
        """Return the latest snapshot for each of ``scrips``.

        Subscribes anything not already subscribed, then waits until every
        requested scrip has data or ``timeout`` elapses. Returns whatever
        arrived -- partial results are useful, the caller backfills the rest.
        Returns ``{}`` when no socket could be established, which is the
        caller's signal to fall back to REST.
        """
        if not scrips:
            return {}

        if not self._ensure_connected():
            return {}

        requested = set(scrips)
        now = time.monotonic()

        with self._lock:
            fresh = [key for key in scrips if key not in self._subscribed]
            for key in scrips:
                self._subscribed[key] = now
                self._subscribed.move_to_end(key)
            self._evict_locked(requested)
            ws = self._ws

        if fresh and ws is not None:
            # One message for the whole batch; this is the entire point.
            if not ws.subscribe_depth("#".join(fresh)):
                logger.warning(f"TradeSmart depth subscribe failed for {len(fresh)} scrips")
                with self._lock:
                    for key in fresh:
                        self._subscribed.pop(key, None)
                return {}
            logger.info(f"TradeSmart quote stream subscribed {len(fresh)} new scrips")

        deadline = time.monotonic() + timeout
        while True:
            with self._lock:
                missing = [key for key in scrips if key not in self._snapshots]
            if not missing or time.monotonic() >= deadline:
                break
            time.sleep(_POLL_INTERVAL)

        with self._lock:
            found = {key: dict(self._snapshots[key]) for key in scrips if key in self._snapshots}

        if len(found) < len(scrips):
            logger.info(
                f"TradeSmart quote stream returned {len(found)}/{len(scrips)} snapshots; "
                "remainder falls back to REST"
            )
        return found


def get_quote_stream(auth_token: str) -> _QuoteStream | None:
    """The pooled stream for ``auth_token``, creating it if needed.

    Returns None when the token carries no usable credentials.
    """
    uid = resolve_uid(auth_token)
    _, bearer = parse_auth(auth_token)
    if not uid or not bearer:
        logger.warning("Cannot start TradeSmart quote stream: missing uid or access token")
        return None

    with _REGISTRY_LOCK:
        existing = _REGISTRY.get(bearer)
        if existing is not None:
            return existing

        # Single-user, single-broker instance: any other key is a token this
        # process has already replaced, so close it instead of leaking its
        # socket and threads until shutdown.
        stale = list(_REGISTRY.values())
        _REGISTRY.clear()
        stream = _QuoteStream(uid, bearer)
        _REGISTRY[bearer] = stream

    for old in stale:
        old.stop()

    return stream


def close_all_streams() -> None:
    """Disconnect and drop every pooled quote stream.

    For shutdown and for logout, where the session behind these connections is
    about to be revoked. Without it the sockets and their reader and heartbeat
    threads would outlive the session that authenticated them.
    """
    with _REGISTRY_LOCK:
        streams = list(_REGISTRY.values())
        _REGISTRY.clear()
    for stream in streams:
        stream.stop()


class BrokerData:
    def __init__(self, auth_token):
        """Initialize TradeSmart data handler with an access token."""
        self.auth_token = auth_token
        # OpenAlgo interval -> TradeSmart TPSeries interval (minutes). 'D' -> EOD.
        self.timeframe_map = {
            "1m": "1",
            "3m": "3",
            "5m": "5",
            "10m": "10",
            "15m": "15",
            "30m": "30",
            "1h": "60",
            "2h": "120",
            "D": "D",
        }

    def _quote_dict(self, response):
        """Build the OpenAlgo quote dict from a Noren market-data record.

        Serves both ``/GetQuotes`` responses and streaming depth snapshots --
        they share Noren's field names. Values are coerced defensively because
        the feed sends numbers as strings and omits or blanks fields that have
        no value yet on an illiquid strike.
        """
        return {
            "bid": _as_float(response.get("bp1")),
            "ask": _as_float(response.get("sp1")),
            "bid_qty": _as_int(response.get("bq1")),
            "ask_qty": _as_int(response.get("sq1")),
            "open": _as_float(response.get("o")),
            "high": _as_float(response.get("h")),
            "low": _as_float(response.get("l")),
            "ltp": _as_float(response.get("lp")),
            "prev_close": _as_float(response.get("c")) if "c" in response else 0,
            "volume": _as_int(response.get("v")),
            "oi": _as_int(response.get("oi")),
            "tick_size": _as_float(response.get("ti")) if response.get("ti") else None,
        }

    def get_quotes(self, symbol: str, exchange: str) -> dict:
        """Get a quote snapshot for a single symbol."""
        try:
            token = get_token(symbol, exchange)
            api_exchange = _normalize_data_exchange(exchange)

            payload = {"exch": api_exchange, "token": token}
            response = _get_api_response("/GetQuotes", self.auth_token, payload)

            if response.get("stat") != "Ok":
                raise Exception(
                    f"Error from TradeSmart API: {response.get('emsg', 'Unknown error')}"
                )
            return self._quote_dict(response)
        except BrokerBusyError:
            # Refused by the pacer (gthread only): keep its sentence and type.
            raise
        except Exception as e:
            raise Exception(f"Error fetching quotes: {str(e)}") from e

    def get_multiquotes(self, symbols: list) -> list:
        """Get quotes for many symbols.

        Served from the streaming feed, not REST. TradeSmart has no batch-quote
        endpoint and caps REST at 10 req/sec + 120/min per user, so an 82-leg
        option chain costs 82 calls -- roughly 10s, and 164 calls/minute once
        the UI refreshes every 30s, which no pacing can fit under a 120/minute
        ceiling. One Noren depth subscription carries every token in a single
        message and answers with a full snapshot per token, off the REST budget
        entirely (see the WebSocket-backed bulk quotes section above).

        Anything the feed does not supply -- no socket, a subscribe failure, or
        scrips whose acknowledgement did not arrive in time -- falls back to the
        REST fan-out, so this degrades to the previous behaviour rather than
        returning holes.

        Returns ``[{'symbol','exchange','data'|'error'}, ...]``.
        """
        if not symbols:
            return []

        prepared = []
        results = []
        for item in symbols:
            symbol = item["symbol"]
            exchange = item["exchange"]
            token = get_token(symbol, exchange)
            if not token:
                results.append(
                    {"symbol": symbol, "exchange": exchange, "error": "Token not resolved"}
                )
                continue
            prepared.append(
                {
                    "symbol": symbol,
                    "exchange": exchange,
                    "api_exchange": _normalize_data_exchange(exchange),
                    "token": token,
                }
            )

        if not prepared:
            return results

        pending = self._extend_from_stream(prepared, results)
        if not pending:
            return results

        logger.info(f"Fetching {len(pending)} TradeSmart quotes over REST")
        with _rest_quote_pool(len(pending)) as executor:
            future_map = {executor.submit(self._fetch_single_quote, item): item for item in pending}
            for future in as_completed(future_map):
                item = future_map[future]
                try:
                    results.append(future.result())
                except Exception as e:
                    results.append(
                        {"symbol": item["symbol"], "exchange": item["exchange"], "error": str(e)}
                    )

        return results

    def _extend_from_stream(self, prepared: list, results: list) -> list:
        """Append every quote the feed can serve to ``results``.

        Returns the items it could not serve, for the REST fallback. A failure
        anywhere here is not fatal: the whole batch simply stays pending.
        """
        try:
            stream = get_quote_stream(self.auth_token)
            if stream is None:
                return prepared

            keyed = {scrip_key(item["api_exchange"], item["token"]): item for item in prepared}
            snapshots = stream.snapshots(list(keyed))
        except Exception as e:
            # Never let a streaming problem fail a quote request that REST can
            # still answer.
            logger.warning(f"TradeSmart quote stream unavailable, using REST: {e}")
            return prepared

        pending = []
        for key, item in keyed.items():
            snapshot = snapshots.get(key)
            if snapshot is None:
                pending.append(item)
                continue
            results.append(
                {
                    "symbol": item["symbol"],
                    "exchange": item["exchange"],
                    # Feed and GetQuotes share Noren's field names (lp, bp1,
                    # sp1, o, h, l, c, v, oi), so the same mapper serves both.
                    "data": self._quote_dict(snapshot),
                }
            )
        return pending

    def _fetch_single_quote(self, item: dict) -> dict:
        """Fetch one quote (used by the multiquotes thread pool)."""
        try:
            payload = {"exch": item["api_exchange"], "token": item["token"]}
            response = _get_api_response("/GetQuotes", self.auth_token, payload)
            if response.get("stat") != "Ok":
                return {
                    "symbol": item["symbol"],
                    "exchange": item["exchange"],
                    "error": response.get("emsg", "Unknown error"),
                }
            return {
                "symbol": item["symbol"],
                "exchange": item["exchange"],
                "data": self._quote_dict(response),
            }
        except Exception as e:
            return {"symbol": item["symbol"], "exchange": item["exchange"], "error": str(e)}

    def get_depth(self, symbol: str, exchange: str) -> dict:
        """Get 5-level market depth for a single symbol."""
        try:
            token = get_token(symbol, exchange)
            api_exchange = _normalize_data_exchange(exchange)

            payload = {"exch": api_exchange, "token": token}
            response = _get_api_response("/GetQuotes", self.auth_token, payload)

            if response.get("stat") != "Ok":
                raise Exception(
                    f"Error from TradeSmart API: {response.get('emsg', 'Unknown error')}"
                )

            bids = []
            asks = []
            for i in range(1, 6):
                bids.append(
                    {
                        "price": float(response.get(f"bp{i}", 0)),
                        "quantity": int(float(response.get(f"bq{i}", 0))),
                        "orders": int(float(response.get(f"bo{i}", 0))),
                    }
                )
                asks.append(
                    {
                        "price": float(response.get(f"sp{i}", 0)),
                        "quantity": int(float(response.get(f"sq{i}", 0))),
                        "orders": int(float(response.get(f"so{i}", 0))),
                    }
                )

            return {
                "bids": bids,
                "asks": asks,
                "totalbuyqty": sum(bid["quantity"] for bid in bids),
                "totalsellqty": sum(ask["quantity"] for ask in asks),
                "high": float(response.get("h", 0)),
                "low": float(response.get("l", 0)),
                "ltp": float(response.get("lp", 0)),
                "ltq": int(float(response.get("ltq", 0))),
                "open": float(response.get("o", 0)),
                "prev_close": float(response.get("c", 0)) if "c" in response else 0,
                "volume": int(float(response.get("v", 0))),
                "oi": int(float(response.get("oi", 0))),
            }
        except BrokerBusyError:
            # Refused by the pacer (gthread only): keep its sentence and type.
            raise
        except Exception as e:
            raise Exception(f"Error fetching market depth: {str(e)}") from e

    # Alias required by some services
    get_market_depth = get_depth

    def get_history(
        self, symbol: str, exchange: str, interval: str, start_date, end_date
    ) -> pd.DataFrame:
        """Get historical candles.

        Daily uses /EODChartData (sym = EXCH:BRSYMBOL); intraday uses /TPSeries.
        Returns a DataFrame [timestamp, open, high, low, close, volume, oi] with
        ``timestamp`` in epoch seconds.
        """
        try:
            if interval not in self.timeframe_map:
                supported = list(self.timeframe_map.keys())
                raise Exception(
                    f"Unsupported interval '{interval}'. Supported: {', '.join(supported)}"
                )

            br_symbol = get_br_symbol(symbol, exchange)
            token = get_token(symbol, exchange)
            api_exchange = _normalize_data_exchange(exchange)

            start_date_str = (
                start_date.strftime("%Y-%m-%d")
                if hasattr(start_date, "strftime")
                else str(start_date)
            )
            end_date_str = (
                end_date.strftime("%Y-%m-%d") if hasattr(end_date, "strftime") else str(end_date)
            )

            start_ts = int(
                datetime.strptime(start_date_str + " 00:00:00", "%Y-%m-%d %H:%M:%S").timestamp()
            )
            end_ts = int(
                datetime.strptime(end_date_str + " 23:59:59", "%Y-%m-%d %H:%M:%S").timestamp()
            )

            if interval == "D":
                eod_symbol = br_symbol
                if exchange in ("NSE_INDEX", "BSE_INDEX"):
                    eod_symbol = _index_eod_symbol(
                        api_exchange, token, br_symbol, self.auth_token
                    )
                payload = {
                    "sym": f"{api_exchange}:{eod_symbol}",
                    "from": str(start_ts),
                    "to": str(end_ts),
                }
                apply_rate_limit("/EODChartData")
                try:
                    response = json.loads(post("/EODChartData", payload, self.auth_token).text)
                except Exception as e:
                    logger.error(f"EOD request error: {e}")
                    response = []
            else:
                payload = {
                    "uid": resolve_uid(self.auth_token),
                    "exch": api_exchange,
                    "token": token,
                    "st": str(start_ts),
                    "et": str(end_ts),
                    "intrv": self.timeframe_map[interval],
                }
                apply_rate_limit("/TPSeries")
                response = json.loads(post("/TPSeries", payload, self.auth_token).text)

            if isinstance(response, dict):
                if response.get("stat") == "Not_Ok":
                    emsg = response.get("emsg", "Unknown error")
                    # "no data" is a benign empty result, not an error. TradeSmart's
                    # Noren backend serves no historical series for the CDS currency
                    # segment, and illiquid contracts can have no trades in the window.
                    # Return an empty frame so the caller renders an empty/live chart
                    # instead of surfacing a 500 and logging a traceback every cycle.
                    if "no data" in emsg.lower():
                        return pd.DataFrame(
                            columns=["close", "high", "low", "open", "timestamp", "volume", "oi"]
                        )
                    raise Exception(f"Error from TradeSmart API: {emsg}")
            elif not isinstance(response, list):
                raise Exception("Invalid response format from TradeSmart API")

            data = []
            for candle in response:
                if isinstance(candle, str):
                    candle = json.loads(candle)
                try:
                    if interval == "D":
                        timestamp = int(candle.get("ssboe", 0))
                    else:
                        try:
                            timestamp = int(
                                datetime.strptime(candle["time"], "%d-%m-%Y %H:%M:%S").timestamp()
                            )
                        except (ValueError, KeyError):
                            # Fall back to the epoch field if present
                            if candle.get("ssboe"):
                                timestamp = int(candle["ssboe"])
                            else:
                                continue
                        # _as_float: a null price must reach _candle_price and be
                        # dropped there; float(None) failed the whole history.
                        if all(
                            _as_float(candle.get(key)) == 0
                            for key in ("into", "inth", "intl", "intc")
                        ):
                            continue

                    data.append(
                        {
                            "timestamp": timestamp,
                            "open": _candle_price(candle.get("into")),
                            "high": _candle_price(candle.get("inth")),
                            "low": _candle_price(candle.get("intl")),
                            "close": _candle_price(candle.get("intc")),
                            "volume": _candle_count(candle.get("intv")),
                            "oi": _candle_count(candle.get("oi")),
                        }
                    )
                except (KeyError, TypeError, ValueError) as e:
                    logger.error(f"Error parsing candle: {e}, Candle: {candle}")
                    continue

            df = pd.DataFrame(data)
            if df.empty:
                df = pd.DataFrame(
                    columns=["timestamp", "open", "high", "low", "close", "volume", "oi"]
                )
            elif interval != "D":
                df = _drop_preopen_bars(df)
                df = _fit_to_session(df, exchange, int(self.timeframe_map[interval]) * 60)

            # For daily data, append today's candle from quotes if missing. Use an
            # IST-midnight epoch (+5:30) to match the cross-broker daily convention.
            if interval == "D":
                utc_today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
                ist_today = utc_today + timedelta(hours=5, minutes=30)
                today_ts = int(ist_today.timestamp())

                if start_ts <= today_ts <= end_ts and (
                    df.empty or df["timestamp"].max() < today_ts
                ):
                    try:
                        quotes = self.get_quotes(symbol, exchange)
                        today_data = _today_candle(quotes, today_ts) if quotes else None
                        if today_data:
                            df = pd.concat([df, pd.DataFrame([today_data])], ignore_index=True)
                    except Exception as e:
                        logger.info(f"Error fetching today's candle from quotes: {e}")

            df = df.sort_values("timestamp")
            df = _repair_candles(df, exchange, symbol, interval)
            df = df[["close", "high", "low", "open", "timestamp", "volume", "oi"]]
            return df.reset_index(drop=True)

        except BrokerBusyError:
            # Refused by the pacer (gthread only): keep its sentence and type.
            raise
        except Exception as e:
            raise Exception(f"Error fetching historical data: {str(e)}") from e

    def get_intervals(self) -> list:
        """Return supported interval keys."""
        return list(self.timeframe_map.keys())
