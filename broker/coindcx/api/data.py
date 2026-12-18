# CoinDCX market data: quotes, depth, history, multiquotes. All public, unsigned.
#
#   Spot     GET api.coindcx.com/exchange/ticker                 every market, one call
#            GET api.coindcx.com/market_data/orderbook?pair=..   depth 1,5,10,20,50,100,200
#            GET api.coindcx.com/market_data/candles             1m, 15m, 1h, 1d only
#   Futures  GET public.coindcx.com/market_data/v3/current_prices/futures/rt   every pair
#            GET public.coindcx.com/market_data/v3/orderbook/{pair}-futures/{10|20|50}
#            GET public.coindcx.com/market_data/candlesticks?pcode=f   1,5,15,30,60,240,480,1D
#   Options  GET public.coindcx.com/api/v1/options/ticker?symbol=..      one contract per call
#            GET public.coindcx.com/api/v1/options/orderbook/{symbol}
#            GET public.coindcx.com/api/v1/options/candlesticks/mark-price   1m, 5m, 60m, 1d
#            The candles are mark prices and carry no volume.
#
# Every failure raises: a quote, depth or history call never answers with zeros.

import time
from datetime import datetime, timedelta

import pandas as pd
import pytz

from broker.coindcx.api.client import CoinDCXError, error_message, public_get
from broker.coindcx.mapping.numbers import to_number
from database.token_db import get_symbol_info
from utils.logging import get_logger
from utils.thread_safe_cache import LockedTTLCache

logger = get_logger(__name__)

IST = pytz.timezone("Asia/Kolkata")
EXCHANGE = "CRYPTO"
SPOT_TOKEN_PREFIX = "S:"

# One snapshot call serves every symbol, so it is shared for a second.
_snapshots = LockedTTLCache(maxsize=4, ttl=1.0)
# An option ticker answers one contract, so a quote and a depth request made
# together for the same contract share one call.
# Seconds a contract's ticker is reused: a chain refresh asks for every contract, and
# each uncached one is a call to a host that blocks bursts.
_option_tickers = LockedTTLCache(maxsize=1024, ttl=5.0)

OPTION_TYPES = ("CE", "PE")

# OpenAlgo interval -> (native source resolution key, pandas rule or None)
# Native keys: spot "1m","15m","1h","1d"; futures "1","5","15","30","60","240","1D".
_SPOT_NATIVE = {"1m": "1m", "15m": "15m", "1h": "1h", "D": "1d"}
_FUT_NATIVE = {"1m": "1", "5m": "5", "15m": "15", "30m": "30", "1h": "60", "4h": "240", "D": "1D"}
# One futures candle call returns at most 30,000 candles and, when the range holds
# more, the OLDEST 30,000: the newest part is silently dropped. A range is read
# in windows of 25,000 candles of the resolution, so none is lost.
_FUT_SECONDS = {"1": 60, "5": 300, "15": 900, "30": 1800, "60": 3600, "240": 14400, "1D": 86400}
_FUT_WINDOW_CANDLES = 25_000
# Spot serves 1000 candles a call and only 1m, 15m, 1h and 1d, so every interval
# finer than 15m is built from 1m. Reading 60 days of 1m takes 87 calls and the
# chart gives up at about 20 seconds, so intraday spot history has a horizon: a
# range is clamped to its newest 60 pages (about 41 days of 1m) and what exists
# is returned, as the Indian plugins do where a broker keeps limited history.
_SPOT_MAX_1M_PAGES = 60
_SPOT_PAGE_CANDLES = 1000
_RESAMPLE = {  # interval -> (source interval, rule)
    "2m": ("1m", "2min"),
    "3m": ("1m", "3min"),
    "5m": ("1m", "5min"),
    "10m": ("1m", "10min"),
    "20m": ("1m", "20min"),
    "30m": ("15m", "30min"),
    "2h": ("1h", "2h"),
    "3h": ("1h", "3h"),
    "4h": ("1h", "4h"),
}

# Option candles: the mark price of a contract. Only these resolutions exist.
_OPT_NATIVE = {"1m": "1m", "5m": "5m", "1h": "60m", "D": "1d"}
_OPT_SECONDS = {"1m": 60, "5m": 300, "60m": 3600, "1d": 86400}
_OPT_RESAMPLE = {  # interval -> (source interval, rule)
    "2m": ("1m", "2min"),
    "3m": ("1m", "3min"),
    "10m": ("5m", "10min"),
    "15m": ("5m", "15min"),
    "20m": ("5m", "20min"),
    "30m": ("5m", "30min"),
    "2h": ("1h", "2h"),
    "3h": ("1h", "3h"),
    "4h": ("1h", "4h"),
}
# The cap on candles in one options call is not published, so a range is read in
# windows of 500 and, like spot, limited to the newest 40 windows.
_OPT_WINDOW_CANDLES = 500
_OPT_MAX_WINDOWS = 40

COLUMNS = ["timestamp", "open", "high", "low", "close", "volume", "oi"]


def _snapshot(kind: str) -> dict:
    """Spot: {market: ticker row}. Futures: {pair: price row}."""
    cached = _snapshots.get(kind)
    if cached is not None:
        return cached
    if kind == "spot":
        status, data, text = public_get("/exchange/ticker")
        if status != 200 or not isinstance(data, list):
            raise CoinDCXError(f"Spot ticker failed: {error_message(data, status, text)}", status)
        snap = {row["market"]: row for row in data if isinstance(row, dict) and row.get("market")}
    else:
        status, data, text = public_get("/market_data/v3/current_prices/futures/rt", host="public")
        if status != 200 or not isinstance(data, dict) or not isinstance(data.get("prices"), dict):
            raise CoinDCXError(
                f"Futures prices failed: {error_message(data, status, text)}", status
            )
        snap = data["prices"]
    _snapshots[kind] = snap
    return snap


def spot_last_price(market: str) -> float:
    """Last traded price of a spot market. Raises when CoinDCX has none, so a
    conversion never runs on a guessed rate."""
    price = to_number((_snapshot("spot").get(market) or {}).get("last_price"))
    if price is None or price <= 0:
        raise CoinDCXError(f"No price for {market}, so the balance cannot be valued")
    return price


def _price_fields(info):
    """(ltp, high, low, change_pct, bid, ask) from the shared snapshot. Missing -> None."""
    if info.instrumenttype == "SPOT":
        row = _snapshot("spot").get(info.brsymbol)
        if row is None:
            raise CoinDCXError(f"No ticker for {info.brsymbol}")
        return (
            to_number(row.get("last_price")),
            to_number(row.get("high")),
            to_number(row.get("low")),
            to_number(row.get("change_24_hour")),
            to_number(row.get("bid")),
            to_number(row.get("ask")),
        )
    row = _snapshot("futures").get(info.brsymbol)
    if row is None:
        raise CoinDCXError(f"No price for {info.brsymbol}")
    return (
        to_number(row.get("ls")),
        to_number(row.get("h")),
        to_number(row.get("l")),
        to_number(row.get("pc")),
        None,
        None,
    )


def _option_ticker(info) -> dict:
    """The ticker row of one option contract."""
    cached = _option_tickers.get(info.brsymbol)
    if cached is not None:
        return cached
    status, data, text = public_get(
        "/api/v1/options/ticker", params={"symbol": info.brsymbol}, host="public"
    )
    rows = data.get("data") if isinstance(data, dict) else None
    if (
        status != 200
        or data.get("status") != "success"
        or not rows
        or not isinstance(rows[0], dict)
    ):
        raise CoinDCXError(
            f"Option ticker failed for {info.brsymbol}: {_option_error(data, status, text)}", status
        )
    _option_tickers[info.brsymbol] = rows[0]
    return rows[0]


def _option_error(data, status, text) -> str:
    """The options service nests its message under `error`."""
    err = data.get("error") if isinstance(data, dict) else None
    if isinstance(err, dict):
        return str(err.get("details") or err.get("message") or status)
    return error_message(data, status, text)


def _option_quote(info) -> dict:
    """A quote from the option ticker.

    The ticker has no open or previous close, so both are the price 24 hours
    ago, derived from the 24-hour change, as multiquotes do for the other
    products.
    """
    row = _option_ticker(info)
    ltp, pct = to_number(row.get("lastPrice")), to_number(row.get("change24h"))
    ago = ltp / (1 + pct) if ltp is not None and pct is not None and pct != -1 else None
    return {
        "ltp": ltp,
        "open": ago,
        "high": to_number(row.get("highPrice24h")),
        "low": to_number(row.get("lowPrice24h")),
        "volume": to_number(row.get("volume24h")),
        "prev_close": ago,
        "bid": to_number(row.get("bidPrice")),
        "ask": to_number(row.get("askPrice")),
        "oi": to_number(row.get("openInterest")),
    }


def _resolve(symbol: str, exchange: str):
    if str(exchange).upper() != EXCHANGE:
        raise CoinDCXError(f"CoinDCX serves only the {EXCHANGE} exchange, not '{exchange}'")
    info = get_symbol_info(symbol, EXCHANGE)
    if not info or info.instrumenttype not in ("SPOT", "PERPFUT", *OPTION_TYPES):
        raise CoinDCXError(f"Symbol '{symbol}' not found on {EXCHANGE}")
    return info


def _spot_pair(info) -> str:
    token = str(info.token)
    return token[len(SPOT_TOKEN_PREFIX) :] if token.startswith(SPOT_TOKEN_PREFIX) else token


def _fetch_book(info, levels: int):
    """(bids, asks) as lists of (price, qty), best first, at most `levels` long."""
    if info.instrumenttype in OPTION_TYPES:
        status, data, text = public_get(f"/api/v1/options/orderbook/{info.brsymbol}", host="public")
        book = data.get("data") if isinstance(data, dict) else None
        if status != 200 or not isinstance(book, dict):
            raise CoinDCXError(f"Order book failed: {_option_error(data, status, text)}", status)
        data = book
    elif info.instrumenttype == "SPOT":
        depth = min(d for d in (1, 5, 10, 20, 50, 100, 200) if d >= levels)
        status, data, text = public_get(
            "/market_data/orderbook", params={"pair": _spot_pair(info), "depth": depth}
        )
    else:
        depth = min(d for d in (10, 20, 50) if d >= levels)
        status, data, text = public_get(
            f"/market_data/v3/orderbook/{info.brsymbol}-futures/{depth}", host="public"
        )
    if status != 200 or not isinstance(data, dict) or "bids" not in data or "asks" not in data:
        raise CoinDCXError(f"Order book failed: {error_message(data, status, text)}", status)

    def side(raw, reverse):
        rows = []
        for price, qty in (raw or {}).items():
            p, q = to_number(price), to_number(qty)
            if p is not None and q is not None:
                rows.append((p, q))
        rows.sort(key=lambda r: r[0], reverse=reverse)
        return rows[:levels]

    return side(data["bids"], True), side(data["asks"], False)


class BrokerData:
    """CoinDCX market data provider. The auth token is unused: every call is public."""

    TIMEFRAME_MAP = {
        k: k
        for k in ("1m", "2m", "3m", "5m", "10m", "15m", "20m", "30m", "1h", "2h", "3h", "4h", "D")
    }

    def __init__(self, auth_token=None):
        self.auth_token = auth_token
        self.timeframe_map = self.TIMEFRAME_MAP

    # -- quotes --------------------------------------------------------------

    def _day_candles(self, info):
        """(today_open, today_volume, previous_close) from the two latest daily bars."""
        end = datetime.now(pytz.UTC)
        df = self._fetch_native(info, "D", end - timedelta(days=4), end)
        if df.empty:
            return None, None, None
        today = df.iloc[-1]
        prev = df.iloc[-2]["close"] if len(df) > 1 else None
        return today["open"], today["volume"], prev

    def get_quotes(self, symbol: str, exchange: str) -> dict:
        info = _resolve(symbol, exchange)
        if info.instrumenttype in OPTION_TYPES:
            return _option_quote(info)
        ltp, high, low, _pct, bid, ask = _price_fields(info)
        if info.instrumenttype == "PERPFUT":
            bids, asks = _fetch_book(info, 1)
            bid = bids[0][0] if bids else None
            ask = asks[0][0] if asks else None
        open_, volume, prev_close = self._day_candles(info)
        return {
            "ltp": ltp,
            "open": open_,
            "high": high,
            "low": low,
            "volume": volume,
            "prev_close": prev_close,
            "bid": bid,
            "ask": ask,
        }

    def get_multiquotes(self, symbols: list) -> list:
        """Quotes for many symbols from the shared snapshots (one call per product).

        The snapshots carry no open or volume, so `open` and `prev_close` are
        the price 24 hours ago, derived from the 24-hour change, and volume is
        left out. Use get_quotes for exact daily figures.
        """
        results = []
        for item in symbols:
            sym, exch = item["symbol"], item["exchange"]
            try:
                info = _resolve(sym, exch)
                if info.instrumenttype in OPTION_TYPES:
                    quote = _option_quote(info)
                    quote.pop("volume")  # multiquotes leave volume out for every product
                    results.append({"symbol": sym, "exchange": exch, "data": quote})
                    continue
                ltp, high, low, pct, bid, ask = _price_fields(info)
                ago = ltp / (1 + pct / 100) if ltp is not None and pct is not None else None
                results.append(
                    {
                        "symbol": sym,
                        "exchange": exch,
                        "data": {
                            "ltp": ltp,
                            "open": ago,
                            "high": high,
                            "low": low,
                            "prev_close": ago,
                            "bid": bid,
                            "ask": ask,
                        },
                    }
                )
            except Exception as e:
                if e.__class__.__name__ == "BrokerBusyError":
                    raise
                results.append({"symbol": sym, "exchange": exch, "error": str(e)})
        return results

    # -- depth ---------------------------------------------------------------

    def get_depth(self, symbol: str, exchange: str) -> dict:
        info = _resolve(symbol, exchange)
        bids, asks = _fetch_book(info, 5)
        quote = self.get_quotes(symbol, exchange)

        def levels(rows):
            out = [{"price": p, "quantity": q} for p, q in rows]
            while len(out) < 5:
                out.append({"price": 0, "quantity": 0})
            return out

        return {
            "bids": levels(bids),
            "asks": levels(asks),
            "ltp": quote["ltp"],
            "open": quote["open"],
            "high": quote["high"],
            "low": quote["low"],
            "prev_close": quote["prev_close"],
            "volume": quote["volume"],
            "totalbuyqty": sum(q for _, q in bids),
            "totalsellqty": sum(q for _, q in asks),
        }

    # -- history -------------------------------------------------------------

    def get_history(self, symbol, exchange, interval, start_date, end_date) -> pd.DataFrame:
        if interval not in self.TIMEFRAME_MAP:
            raise CoinDCXError(
                f"Unsupported interval '{interval}'. Supported: {', '.join(self.TIMEFRAME_MAP)}"
            )
        info = _resolve(symbol, exchange)
        start = self._ist_day(start_date, end_of_day=False)
        end = min(self._ist_day(end_date, end_of_day=True), datetime.now(pytz.UTC))
        if end < start:
            return pd.DataFrame(columns=COLUMNS)

        is_option = info.instrumenttype in OPTION_TYPES
        native = (
            _OPT_NATIVE
            if is_option
            else _SPOT_NATIVE
            if info.instrumenttype == "SPOT"
            else _FUT_NATIVE
        )
        if info.instrumenttype == "SPOT" and (
            interval == "1m" or _RESAMPLE.get(interval, (None,))[0] == "1m"
        ):
            horizon = end - timedelta(minutes=_SPOT_PAGE_CANDLES * _SPOT_MAX_1M_PAGES)
            if start < horizon:
                logger.info(
                    f"CoinDCX spot {symbol} {interval}: range clamped to the newest "
                    f"{_SPOT_MAX_1M_PAGES} pages of 1m candles ({horizon:%Y-%m-%d} onward)"
                )
                start = horizon
        if interval in native:
            df = self._fetch_native(info, interval, start, end)
        else:
            source, rule = (_OPT_RESAMPLE if is_option else _RESAMPLE)[interval]
            if source not in native:
                raise CoinDCXError(f"Interval '{interval}' is not available for {symbol}")
            df = self._resample(self._fetch_native(info, source, start, end), rule)
        return df[
            (df["timestamp"] >= int(start.timestamp())) & (df["timestamp"] <= int(end.timestamp()))
        ].reset_index(drop=True)

    @staticmethod
    def _ist_day(value, end_of_day: bool):
        """A YYYY-MM-DD date read as an IST calendar day, returned as UTC datetime."""
        if isinstance(value, str):
            day = datetime.strptime(value, "%Y-%m-%d")
        else:
            day = datetime(value.year, value.month, value.day)
        day = day.replace(hour=23, minute=59, second=59) if end_of_day else day
        return IST.localize(day).astimezone(pytz.UTC)

    def _fetch_native(self, info, interval, start, end) -> pd.DataFrame:
        """Candles in the product's own resolution, ascending, de-duplicated."""
        rows = []
        if info.instrumenttype == "SPOT":
            end_ms, start_ms = int(end.timestamp() * 1000), int(start.timestamp() * 1000)
            while end_ms >= start_ms:
                status, data, text = public_get(
                    "/market_data/candles",
                    params={
                        "pair": _spot_pair(info),
                        "interval": _SPOT_NATIVE[interval],
                        "startTime": start_ms,
                        "endTime": end_ms,
                        "limit": 1000,
                    },
                    timeout=30.0,
                )
                if status != 200 or not isinstance(data, list):
                    raise CoinDCXError(
                        f"Candles failed: {error_message(data, status, text)}", status
                    )
                rows.extend(data)
                if len(data) < 1000:
                    break
                oldest = min(int(c["time"]) for c in data)
                end_ms = oldest - 1  # candles come newest first
        elif info.instrumenttype in OPTION_TYPES:
            rows = self._fetch_option_candles(info, _OPT_NATIVE[interval], start, end)
        else:
            resolution = _FUT_NATIVE[interval]
            window = _FUT_SECONDS[resolution] * _FUT_WINDOW_CANDLES
            cursor, last = int(start.timestamp()), int(end.timestamp())
            while cursor <= last:
                stop = min(cursor + window, last)
                status, data, text = public_get(
                    "/market_data/candlesticks",
                    params={
                        "pair": info.brsymbol,
                        "from": cursor,
                        "to": stop,
                        "resolution": resolution,
                        "pcode": "f",
                    },
                    host="public",
                    timeout=60.0,
                )
                # "no_data" is the broker's answer for a window with no candles (before
                # the contract existed, say): an empty series, as spot gives, not a failure.
                answered = isinstance(data, dict) and data.get("s") in ("ok", "no_data")
                if status != 200 or not answered:
                    raise CoinDCXError(
                        f"Candles failed: {error_message(data, status, text)}", status
                    )
                rows.extend(data.get("data") or [])
                cursor = stop + 1

        records = []
        for c in rows:
            o, h, lo, cl, v, t = (
                to_number(c.get(k)) for k in ("open", "high", "low", "close", "volume", "time")
            )
            if None in (o, h, lo, cl, t):
                continue
            records.append(
                {
                    "timestamp": int(t // 1000),
                    "open": o,
                    "high": h,
                    "low": lo,
                    "close": cl,
                    "volume": v if v is not None else 0.0,
                    "oi": 0,
                }
            )
        if not records:
            return pd.DataFrame(columns=COLUMNS)
        df = pd.DataFrame(records)
        return (
            df.sort_values("timestamp").drop_duplicates("timestamp").reset_index(drop=True)[COLUMNS]
        )

    @staticmethod
    def _fetch_option_candles(info, resolution, start, end) -> list:
        """Mark-price candles of one option contract, read in windows."""
        step = _OPT_SECONDS[resolution]
        window = step * _OPT_WINDOW_CANDLES
        cursor, last = int(start.timestamp()), int(end.timestamp())
        floor = last - window * _OPT_MAX_WINDOWS
        if cursor < floor:
            logger.info(
                f"CoinDCX option {info.symbol} {resolution}: range clamped to the newest "
                f"{_OPT_MAX_WINDOWS} windows ({datetime.fromtimestamp(floor, pytz.UTC):%Y-%m-%d} onward)"
            )
            cursor = floor
        rows: list = []
        # Newest window first: a contract has candles from its listing onward, so the
        # first empty window after data is the end of its history and older windows
        # would only be empty calls (about 30 of them for a day-old contract).
        empty_in_a_row = 0
        stop = last
        while stop >= cursor:
            begin = max(stop - window, cursor)
            status, data, text = public_get(
                "/api/v1/options/candlesticks/mark-price",
                params={
                    "symbol": info.brsymbol,
                    "resolution": resolution,
                    "from": begin * 1000,
                    "to": stop * 1000,
                },
                host="public",
                timeout=30.0,
            )
            body = data.get("data") if isinstance(data, dict) else None
            if status != 200 or not isinstance(body, dict) or data.get("status") != "success":
                raise CoinDCXError(
                    f"Option candles failed for {info.brsymbol}: {_option_error(data, status, text)}",
                    status,
                )
            found = [c for c in body.get("candles") or [] if isinstance(c, dict)]
            rows.extend(found)
            if found:
                empty_in_a_row = 0
            else:
                empty_in_a_row += 1
                if rows or empty_in_a_row >= 2:
                    break
            stop = begin - 1
        return rows

    @staticmethod
    def _resample(df: pd.DataFrame, rule: str) -> pd.DataFrame:
        if df.empty:
            return df
        idx = pd.to_datetime(df["timestamp"], unit="s", utc=True)
        frame = df.set_index(idx)
        out = frame.resample(rule, origin="epoch", label="left", closed="left").agg(
            {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
        )
        out = out.dropna(subset=["open"])
        out["timestamp"] = (out.index.astype("int64") // 10**9).astype("int64")
        out["oi"] = 0
        return out.reset_index(drop=True)[COLUMNS]

    def get_intervals(self) -> list:
        return list(self.TIMEFRAME_MAP.keys())
