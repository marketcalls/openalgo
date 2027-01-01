import time
from datetime import datetime, timedelta
from typing import Any

import pandas as pd
import pytz

from broker.xt.api.client import public_get
from database.token_db import get_br_symbol, get_symbol_info
from utils.logging import get_logger

logger = get_logger(__name__)

IST = pytz.timezone("Asia/Kolkata")

# XT intervals: 1m,3m,5m,15m,30m,1h,2h,4h,6h,8h,12h,1d,3d,1w,1M
TIMEFRAME_MAP = {
    "1m": "1m",
    "3m": "3m",
    "5m": "5m",
    "15m": "15m",
    "30m": "30m",
    "1h": "1h",
    "2h": "2h",
    "4h": "4h",
    "6h": "6h",
    "8h": "8h",
    "12h": "12h",
    "D": "1d",
    "1d": "1d",
    "3d": "3d",
    "W": "1w",
    "1w": "1w",
    "M": "1M",
    "1M": "1M",
}


def _f(value: Any, default: float = 0.0) -> float:
    try:
        if value is None or value == "":
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _is_ok_result(data: dict[str, Any]) -> bool:
    rc = data.get("rc")
    if rc is None:
        rc = data.get("returnCode")
    if rc is None:
        return data.get("error") is None
    return rc in (0, "0")


def _brsymbol(symbol: str, exchange: str) -> str:
    br = get_br_symbol(symbol, exchange)
    if br:
        return str(br)
    # Fallback: convert BTCUSDT -> btc_usdt style best-effort.
    s = str(symbol).strip()
    if "_" in s:
        return s.lower()
    upper = s.upper()
    if upper.endswith("USDFUT"):
        base = upper[:-6]
        return f"{base.lower()}_usdt"
    for quote in ("USDT", "USDC", "BTC", "ETH", "INR"):
        if upper.endswith(quote) and len(s) > len(quote):
            return (s[: -len(quote)] + "_" + quote).lower()
    return s.lower()


def _is_futures(symbol: str, exchange: str) -> bool:
    info = get_symbol_info(symbol, exchange)
    return bool(info and getattr(info, "instrumenttype", "") == "PERPFUT")


class BrokerData:
    def __init__(
        self, auth_token: str | None, feed_token: str | None = None, user_id: str | None = None
    ) -> None:
        self.auth_token = auth_token
        self.feed_token = feed_token
        self.user_id = user_id
        self.timeframe_map = TIMEFRAME_MAP

    def _ticker_24h(self, brsymbol: str) -> dict[str, Any]:
        status, data, _ = public_get("/v4/public/ticker/24h", params={"symbol": brsymbol})
        if status != 200 or not isinstance(data, dict) or data.get("rc") != 0:
            raise Exception(f"XT ticker fetch failed for {brsymbol}")
        result = data.get("result")
        if isinstance(result, list):
            return result[0] if result else {}
        if isinstance(result, dict):
            return result
        return {}

    def _ticker_price(self, brsymbol: str) -> dict[str, Any]:
        status, data, _ = public_get("/v4/public/ticker/price", params={"symbol": brsymbol})
        if status != 200 or not isinstance(data, dict) or data.get("rc") != 0:
            return {}
        result = data.get("result")
        if isinstance(result, list):
            return result[0] if result else {}
        if isinstance(result, dict):
            return result
        return {}

    def _ticker_book(self, brsymbol: str) -> dict[str, Any]:
        status, data, _ = public_get("/v4/public/ticker/book", params={"symbol": brsymbol})
        if status != 200 or not isinstance(data, dict) or data.get("rc") != 0:
            return {}
        result = data.get("result")
        if isinstance(result, list):
            return result[0] if result else {}
        if isinstance(result, dict):
            return result
        return {}

    def _futures_ticker(self, brsymbol: str) -> dict[str, Any]:
        status, data, _ = public_get("/future/market/v1/public/q/ticker", params={"symbol": brsymbol})
        if status != 200 or not isinstance(data, dict) or not _is_ok_result(data):
            raise Exception(f"XT futures ticker fetch failed for {brsymbol}")
        result = data.get("result")
        if isinstance(result, list):
            return result[0] if result else {}
        if isinstance(result, dict):
            # Some responses nest under result.r
            if isinstance(result.get("r"), dict):
                return result["r"]
            return result
        return {}

    def get_quotes(self, symbol: str, exchange: str) -> dict[str, Any]:
        try:
            brsymbol = _brsymbol(symbol, exchange)
            if _is_futures(symbol, exchange):
                t = self._futures_ticker(brsymbol)
                ltp = _f(t.get("c") or t.get("lastPrice") or t.get("p"))
                return {
                    "bid": _f(t.get("bp") or t.get("bidPrice")),
                    "ask": _f(t.get("ap") or t.get("askPrice")),
                    "open": _f(t.get("o") or t.get("open")),
                    "high": _f(t.get("h") or t.get("high")),
                    "low": _f(t.get("l") or t.get("low")),
                    "ltp": ltp,
                    "prev_close": _f(t.get("o") or t.get("open")),
                    "volume": _f(t.get("a") or t.get("v") or t.get("volume")),
                    "oi": _f(t.get("oi") or t.get("openInterest")),
                }

            t24 = self._ticker_24h(brsymbol)
            book = self._ticker_book(brsymbol)
            # price ticker as fallback for ltp
            price_row = self._ticker_price(brsymbol)
            ltp = _f(t24.get("c")) or _f(price_row.get("p"))
            return {
                "bid": _f(book.get("bp")),
                "ask": _f(book.get("ap")),
                "open": _f(t24.get("o")),
                "high": _f(t24.get("h")),
                "low": _f(t24.get("l")),
                "ltp": ltp,
                "prev_close": _f(t24.get("o")),  # XT does not provide prev_close; use open
                "volume": _f(t24.get("q")),
                "oi": 0,
            }
        except Exception as e:
            raise Exception(f"Error fetching XT quotes for {symbol}: {e}") from e

    def get_depth(self, symbol: str, exchange: str) -> dict[str, Any]:
        try:
            brsymbol = _brsymbol(symbol, exchange)
            if _is_futures(symbol, exchange):
                status, data, _ = public_get(
                    "/future/market/v1/public/q/depth",
                    params={"symbol": brsymbol, "level": 5},
                )
                if status != 200 or not isinstance(data, dict) or not _is_ok_result(data):
                    raise Exception(f"XT futures depth fetch failed for {brsymbol}")
                result = data.get("result") or {}
                # XT futures depth uses b=bids, a=asks (arrays of [price, qty]).
                bids_raw = result.get("b") or result.get("bids") or []
                asks_raw = result.get("a") or result.get("asks") or []
                t = {}
                try:
                    t = self._futures_ticker(brsymbol)
                except Exception:
                    logger.exception("XT futures ticker unavailable for depth enrichment")
            else:
                status, data, _ = public_get(
                    "/v4/public/depth", params={"symbol": brsymbol, "limit": 5}
                )
                if status != 200 or not isinstance(data, dict) or data.get("rc") != 0:
                    raise Exception(f"XT depth fetch failed for {brsymbol}")
                result = data.get("result") or {}
                bids_raw = result.get("bids") or []
                asks_raw = result.get("asks") or []
                t = {}
                try:
                    t = self._ticker_24h(brsymbol)
                except Exception:
                    logger.exception("XT ticker 24h unavailable for depth enrichment")

            bids = []
            for row in bids_raw[:5]:
                if isinstance(row, (list, tuple)) and len(row) >= 2:
                    bids.append({"price": _f(row[0]), "quantity": _f(row[1])})
            asks = []
            for row in asks_raw[:5]:
                if isinstance(row, (list, tuple)) and len(row) >= 2:
                    asks.append({"price": _f(row[0]), "quantity": _f(row[1])})

            while len(bids) < 5:
                bids.append({"price": 0.0, "quantity": 0.0})
            while len(asks) < 5:
                asks.append({"price": 0.0, "quantity": 0.0})

            ltp = _f(t.get("c") or t.get("lastPrice") or t.get("p"))
            return {
                "bids": bids,
                "asks": asks,
                "high": _f(t.get("h") or t.get("high")),
                "low": _f(t.get("l") or t.get("low")),
                "ltp": ltp,
                "ltq": 0,
                "open": _f(t.get("o") or t.get("open")),
                "prev_close": _f(t.get("o") or t.get("open")),
                "volume": _f(t.get("q") or t.get("a") or t.get("v") or t.get("volume")),
                "oi": _f(t.get("oi") or t.get("openInterest")),
                "totalbuyqty": sum(b["quantity"] for b in bids),
                "totalsellqty": sum(a["quantity"] for a in asks),
            }
        except Exception as e:
            raise Exception(f"Error fetching XT depth for {symbol}: {e}") from e

    def _fetch_klines(
        self, brsymbol: str, xt_interval: str, start_ms: int, end_ms: int
    ) -> list[dict[str, Any]]:
        all_rows: list[dict[str, Any]] = []
        cursor = start_ms
        limit = 1000
        for _ in range(50):
            params = {
                "symbol": brsymbol,
                "interval": xt_interval,
                "startTime": cursor,
                "endTime": end_ms,
                "limit": limit,
            }
            status, data, _ = public_get("/v4/public/kline", params=params, timeout=30.0)
            if status != 200 or not isinstance(data, dict) or data.get("rc") != 0:
                raise Exception(f"XT kline fetch failed for {brsymbol}")
            result = data.get("result") or []
            if not isinstance(result, list) or not result:
                break
            batch = [row for row in result if isinstance(row, dict)]
            all_rows.extend(batch)
            if len(result) < limit:
                break
            last_t = batch[-1].get("t") if batch else None
            if last_t is None:
                break
            last_ms = int(last_t)
            if last_ms <= cursor or last_ms >= end_ms:
                break
            cursor = last_ms + 1
            time.sleep(0.05)
        return all_rows

    def _fetch_futures_klines(
        self, brsymbol: str, xt_interval: str, start_ms: int, end_ms: int
    ) -> list[dict[str, Any]]:
        all_rows: list[dict[str, Any]] = []
        cursor = start_ms
        limit = 1000
        for _ in range(50):
            params = {
                "symbol": brsymbol,
                "interval": xt_interval,
                "startTime": cursor,
                "endTime": end_ms,
                "limit": limit,
            }
            status, data, _ = public_get(
                "/future/market/v1/public/q/kline", params=params, timeout=30.0
            )
            if status != 200 or not isinstance(data, dict) or not _is_ok_result(data):
                raise Exception(f"XT futures kline fetch failed for {brsymbol}")
            result = data.get("result") or []
            if not isinstance(result, list) or not result:
                break
            batch = [row for row in result if isinstance(row, dict)]
            all_rows.extend(batch)
            if len(result) < limit:
                break
            last_t = batch[-1].get("t") if batch else None
            if last_t is None:
                break
            last_ms = int(last_t)
            if last_ms <= cursor or last_ms >= end_ms:
                break
            cursor = last_ms + 1
            time.sleep(0.05)
        return all_rows

    def get_history(
        self, symbol: str, exchange: str, interval: str, start_date: str, end_date: str
    ) -> pd.DataFrame:
        try:
            brsymbol = _brsymbol(symbol, exchange)
            xt_interval = self.timeframe_map.get(interval)
            if not xt_interval:
                raise Exception(f"Unsupported interval '{interval}' for XT.com")

            if hasattr(start_date, "strftime"):
                start_str = start_date.strftime("%Y-%m-%d")
            else:
                start_str = str(start_date)
            if hasattr(end_date, "strftime"):
                end_str = end_date.strftime("%Y-%m-%d")
            else:
                end_str = str(end_date)
            start_dt = IST.localize(datetime.strptime(start_str, "%Y-%m-%d"))
            end_dt = IST.localize(
                datetime.strptime(end_str, "%Y-%m-%d") + timedelta(days=1)
            ) - timedelta(seconds=1)
            fetch = self._fetch_futures_klines if _is_futures(symbol, exchange) else self._fetch_klines
            all_rows = fetch(
                brsymbol,
                xt_interval,
                int(start_dt.timestamp() * 1000),
                int(end_dt.timestamp() * 1000),
            )
            if not all_rows:
                return pd.DataFrame(
                    columns=["timestamp", "open", "high", "low", "close", "volume", "oi"]
                )

            rows = []
            for bar in all_rows:
                ts_ms = bar.get("t")
                if ts_ms is None:
                    continue
                rows.append(
                    {
                        "timestamp": int(int(ts_ms) / 1000),
                        "open": _f(bar.get("o")),
                        "high": _f(bar.get("h")),
                        "low": _f(bar.get("l")),
                        "close": _f(bar.get("c")),
                        "volume": _f(bar.get("q") or bar.get("v")),
                        "oi": 0,
                    }
                )
            df = pd.DataFrame(rows)
            if df.empty:
                return pd.DataFrame(
                    columns=["timestamp", "open", "high", "low", "close", "volume", "oi"]
                )
            return (
                df.drop_duplicates(subset=["timestamp"])
                .sort_values("timestamp")
                .reset_index(drop=True)
            )
        except Exception as e:
            raise Exception(f"Error fetching XT history for {symbol}: {e}") from e
