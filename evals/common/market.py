"""A fixed market for the trading benchmark: prices, history, an account and an option chain.

Every series comes from a seeded walk, so a run on any day sees the same shape
ending on that day's session, and :func:`facts` computes the answer key from the
same data the tools are served. Nothing here reaches a broker.
"""

from __future__ import annotations

import math
import random
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
HISTORY_DAYS = 400
SESSION_OPEN = time(9, 15)
SESSION_MINUTES = 375

#: Symbol -> (exchange, opening price of the series, daily volatility, base volume).
LISTED: dict[str, tuple[str, float, float, int]] = {
    "SBIN": ("NSE", 780.0, 0.014, 9_000_000),
    "RELIANCE": ("NSE", 2860.0, 0.012, 6_500_000),
    "TCS": ("NSE", 4050.0, 0.011, 2_100_000),
    "INFY": ("NSE", 1820.0, 0.013, 5_400_000),
    "HDFCBANK": ("NSE", 1650.0, 0.010, 8_200_000),
    "NIFTY": ("NSE_INDEX", 23800.0, 0.008, 0),
}
NAMES = {
    "SBIN": "STATE BANK OF INDIA",
    "RELIANCE": "RELIANCE INDUSTRIES",
    "TCS": "TATA CONSULTANCY SERVICES",
    "INFY": "INFOSYS",
    "HDFCBANK": "HDFC BANK",
    "NIFTY": "NIFTY 50",
}
STRIKE_STEP = 50
STRIKES_EACH_SIDE = 12
NIFTY_LOT = 75


@dataclass(frozen=True)
class Candle:
    day: date
    open: float
    high: float
    low: float
    close: float
    volume: int

    def row(self) -> dict[str, Any]:
        stamp = datetime.combine(self.day, time(0, 0), IST)
        return {
            "timestamp": int(stamp.timestamp()),
            "open": self.open,
            "high": self.high,
            "low": self.low,
            "close": self.close,
            "volume": self.volume,
            "oi": 0,
        }


@dataclass
class Market:
    """One run's market, anchored to ``today``'s session."""

    today: date
    daily: dict[str, list[Candle]] = field(default_factory=dict)
    expiries: list[date] = field(default_factory=list)

    @property
    def session(self) -> date:
        return self.daily["SBIN"][-1].day

    def quote(self, symbol: str) -> dict[str, Any]:
        candles = self.daily[symbol]
        last, previous = candles[-1], candles[-2]
        spread = round(last.close * 0.0002, 2)
        return {
            "ask": round(last.close + spread, 2),
            "bid": round(last.close - spread, 2),
            "high": last.high,
            "low": last.low,
            "ltp": last.close,
            "oi": 0,
            "open": last.open,
            "prev_close": previous.close,
            "volume": last.volume,
        }


def _weekdays_back(end: date, count: int) -> list[date]:
    days: list[date] = []
    cursor = end
    while len(days) < count:
        if cursor.weekday() < 5:
            days.append(cursor)
        cursor -= timedelta(days=1)
    return list(reversed(days))


def _seed(name: str) -> int:
    return sum((index + 1) * ord(char) for index, char in enumerate(name)) * 7919


def _walk(symbol: str, days: list[date]) -> list[Candle]:
    _exchange, start, vol, base_volume = LISTED[symbol]
    rng = random.Random(_seed(symbol))
    price = start
    candles: list[Candle] = []
    for day in days:
        drift = 0.0004 + rng.gauss(0, vol)
        open_ = round(price * (1 + rng.gauss(0, vol / 3)), 2)
        close = round(open_ * (1 + drift), 2)
        span = abs(rng.gauss(0, vol / 2)) * open_
        high = round(max(open_, close) + span, 2)
        low = round(min(open_, close) - span * rng.uniform(0.4, 1.0), 2)
        volume = int(base_volume * rng.uniform(0.6, 1.5)) if base_volume else 0
        candles.append(Candle(day, open_, high, low, close, volume))
        price = close
    return candles


def build(today: date | None = None) -> Market:
    """The market for ``today`` (IST), ending on its session or the weekday before."""
    today = today or datetime.now(IST).date()
    days = _weekdays_back(today, HISTORY_DAYS)
    market = Market(today=today)
    for symbol in LISTED:
        market.daily[symbol] = _walk(symbol, days)
    first = today + timedelta(days=(1 - today.weekday()) % 7)
    market.expiries = [first + timedelta(weeks=n) for n in range(4)]
    return market


def expiry_label(day: date) -> str:
    return day.strftime("%d-%b-%y").upper()


def _expiry_code(day: date) -> str:
    return day.strftime("%d%b%y").upper()


def _oi_peak(strike: float, peak: float, height: int, rng: random.Random) -> int:
    return int(height * math.exp(-(((strike - peak) / 260) ** 2)) + rng.randint(50_000, 400_000))


def _leg(symbol: str, price: float, oi: int, label_step: int) -> dict[str, Any]:
    label = (
        "ATM" if label_step == 0 else ("ITM" if label_step < 0 else "OTM") + str(abs(label_step))
    )
    ltp = round(price, 2)
    return {
        "symbol": symbol,
        "label": label,
        "ltp": ltp,
        "bid": round(ltp - 0.5, 2),
        "ask": round(ltp + 0.5, 2),
        "open": ltp,
        "high": round(ltp * 1.08, 2),
        "low": round(ltp * 0.92, 2),
        "prev_close": round(ltp * 0.97, 2),
        "volume": oi // 3,
        "oi": oi,
        "lotsize": NIFTY_LOT,
        "tick_size": 0.05,
    }


def option_chain(market: Market, expiry: date) -> dict[str, Any]:
    """NIFTY's chain for ``expiry``, open interest peaking 300 points either side of the money."""
    spot = market.quote("NIFTY")["ltp"]
    atm = round(spot / STRIKE_STEP) * STRIKE_STEP
    weeks_out = market.expiries.index(expiry) if expiry in market.expiries else 0
    rng = random.Random(_seed(f"NIFTY{weeks_out}"))
    code = _expiry_code(expiry)
    rows = []
    for step in range(-STRIKES_EACH_SIDE, STRIKES_EACH_SIDE + 1):
        strike = float(atm + step * STRIKE_STEP)
        time_value = 140.0 * math.exp(-abs(strike - spot) / 400.0) + 2.0
        call_oi = _oi_peak(strike, atm + 300, 4_000_000, rng)
        put_oi = _oi_peak(strike, atm - 300, 3_600_000, rng)
        rows.append(
            {
                "strike": strike,
                "ce": _leg(
                    f"NIFTY{code}{int(strike)}CE",
                    max(spot - strike, 0.0) + time_value,
                    call_oi,
                    step,
                ),
                "pe": _leg(
                    f"NIFTY{code}{int(strike)}PE",
                    max(strike - spot, 0.0) + time_value,
                    put_oi,
                    -step,
                ),
            }
        )
    return {
        "status": "success",
        "underlying": "NIFTY",
        "underlying_ltp": spot,
        "expiry_date": _expiry_code(expiry),
        "atm_strike": float(atm),
        "chain": rows,
    }


def account(market: Market) -> dict[str, Any]:
    """Positions, holdings, funds, orders and trades priced off the market."""
    sbin, reliance = market.quote("SBIN")["ltp"], market.quote("RELIANCE")["ltp"]
    positions = [
        {
            "symbol": "SBIN",
            "exchange": "NSE",
            "product": "MIS",
            "quantity": "50",
            "average_price": f"{round(sbin * 0.992, 2):.2f}",
            "ltp": f"{sbin:.2f}",
        },
        {
            "symbol": "RELIANCE",
            "exchange": "NSE",
            "product": "NRML",
            "quantity": "-10",
            "average_price": f"{round(reliance * 0.996, 2):.2f}",
            "ltp": f"{reliance:.2f}",
        },
    ]
    for row in positions:
        qty, avg, ltp = float(row["quantity"]), float(row["average_price"]), float(row["ltp"])
        row["pnl"] = f"{round((ltp - avg) * qty, 2):.2f}"
    holdings = []
    for symbol, qty, factor in (("TCS", 15, 0.93), ("INFY", 40, 1.08), ("HDFCBANK", 25, 0.97)):
        ltp = market.quote(symbol)["ltp"]
        avg = round(ltp * factor, 2)
        pnl = round((ltp - avg) * qty, 2)
        holdings.append(
            {
                "symbol": symbol,
                "exchange": "NSE",
                "product": "CNC",
                "quantity": qty,
                "average_price": avg,
                "ltp": ltp,
                "pnl": pnl,
                "pnlpercent": round((ltp - avg) / avg * 100, 2),
            }
        )
    invested = round(sum(h["average_price"] * h["quantity"] for h in holdings), 2)
    value = round(sum(h["ltp"] * h["quantity"] for h in holdings), 2)
    unrealised = round(sum(float(p["pnl"]) for p in positions), 2)
    stamp = datetime.combine(market.session, time(9, 32), IST).strftime("%d-%b-%Y %H:%M:%S")
    orders = [
        {
            "action": "BUY",
            "symbol": "SBIN",
            "exchange": "NSE",
            "orderid": "25120500001001",
            "product": "MIS",
            "quantity": "50",
            "price": 0.0,
            "pricetype": "MARKET",
            "order_status": "complete",
            "trigger_price": 0.0,
            "timestamp": stamp,
        },
        {
            "action": "BUY",
            "symbol": "RELIANCE",
            "exchange": "NSE",
            "orderid": "25120500001002",
            "product": "CNC",
            "quantity": "5",
            "price": round(reliance * 0.97, 1),
            "pricetype": "LIMIT",
            "order_status": "rejected",
            "trigger_price": 0.0,
            "timestamp": stamp,
        },
    ]
    return {
        "funds": {
            "availablecash": "245310.75",
            "collateral": "0.00",
            "m2mrealized": "1250.00",
            "m2munrealized": f"{unrealised:.2f}",
            "utiliseddebits": "54689.25",
        },
        "positions": positions,
        "holdings": {
            "holdings": holdings,
            "statistics": {
                "totalholdingvalue": value,
                "totalinvvalue": invested,
                "totalprofitandloss": round(value - invested, 2),
                "totalpnlpercentage": round((value - invested) / invested * 100, 2),
            },
        },
        "orders": {
            "orders": orders,
            "statistics": {
                "total_buy_orders": 2,
                "total_sell_orders": 0,
                "total_completed_orders": 1,
                "total_open_orders": 0,
                "total_rejected_orders": 1,
            },
        },
        "trades": [
            {
                "action": "BUY",
                "symbol": "SBIN",
                "exchange": "NSE",
                "orderid": "25120500001001",
                "product": "MIS",
                "quantity": 50,
                "average_price": float(positions[0]["average_price"]),
                "trade_value": round(float(positions[0]["average_price"]) * 50, 2),
                "timestamp": stamp,
            }
        ],
    }


def _sma(values: list[float], period: int) -> float:
    return round(sum(values[-period:]) / period, 2)


def _rsi(values: list[float], period: int = 14) -> float:
    gains = losses = 0.0
    for previous, current in zip(values[:period], values[1 : period + 1], strict=True):
        change = current - previous
        gains += max(change, 0.0)
        losses += max(-change, 0.0)
    average_gain, average_loss = gains / period, losses / period
    for previous, current in zip(values[period:-1], values[period + 1 :], strict=True):
        change = current - previous
        average_gain = (average_gain * (period - 1) + max(change, 0.0)) / period
        average_loss = (average_loss * (period - 1) + max(-change, 0.0)) / period
    if average_loss == 0:
        return 100.0
    return round(100 - 100 / (1 + average_gain / average_loss), 2)


def facts(market: Market) -> dict[str, Any]:
    """The answer key, flat and dotted: ``quote.SBIN.ltp``, ``acct.worst_holding``."""
    year_ago = market.session - timedelta(days=365)
    out: dict[str, Any] = {
        "session": market.session.isoformat(),
        "date.year_ago": year_ago.isoformat(),
    }
    for symbol, candles in market.daily.items():
        quote = market.quote(symbol)
        closes = [c.close for c in candles]
        year = [c for c in candles if c.day > year_ago]
        out[f"quote.{symbol}.ltp"] = quote["ltp"]
        out[f"quote.{symbol}.prev_close"] = quote["prev_close"]
        out[f"quote.{symbol}.change"] = round(quote["ltp"] - quote["prev_close"], 2)
        out[f"quote.{symbol}.change_pct"] = round((quote["ltp"] / quote["prev_close"] - 1) * 100, 2)
        out[f"quote.{symbol}.low"] = quote["low"]
        out[f"quote.{symbol}.high"] = quote["high"]
        out[f"quote.{symbol}.volume"] = quote["volume"]
        out[f"hist.{symbol}.high_52w"] = max(c.high for c in year)
        out[f"hist.{symbol}.low_52w"] = min(c.low for c in year)
        month_ago = market.session - timedelta(days=30)
        before = [c for c in candles if c.day <= month_ago][-1].close
        after = next(c for c in candles if c.day > month_ago).close
        out[f"hist.{symbol}.ret_30d_pct"] = round((quote["ltp"] / before - 1) * 100, 2)
        out[f"hist.{symbol}.ret_30d_pct_next"] = round((quote["ltp"] / after - 1) * 100, 2)
        calendar_ago = market.today - timedelta(days=30)
        dated = [c for c in candles if c.day <= calendar_ago][-1].close
        out[f"hist.{symbol}.ret_30d_pct_dated"] = round((quote["ltp"] / dated - 1) * 100, 2)
        out[f"ind.{symbol}.sma20"] = _sma(closes, 20)
        out[f"ind.{symbol}.sma50"] = _sma(closes, 50)
        out[f"ind.{symbol}.rsi14"] = _rsi(closes, 14)
    book = account(market)
    out["acct.availablecash"] = float(book["funds"]["availablecash"])
    out["acct.unrealised"] = float(book["funds"]["m2munrealized"])
    worst = min(book["holdings"]["holdings"], key=lambda h: h["pnl"])
    out["acct.worst_holding"] = worst["symbol"]
    out["acct.worst_holding_pnl"] = worst["pnl"]
    out["acct.holdings_pnl"] = book["holdings"]["statistics"]["totalprofitandloss"]
    for holding in book["holdings"]["holdings"]:
        for figure in ("quantity", "pnl", "pnlpercent"):
            out[f"acct.holding.{holding['symbol']}.{figure}"] = holding[figure]
    for position in book["positions"]:
        out[f"acct.position.{position['symbol']}.pnl"] = float(position["pnl"])
    chain = option_chain(market, market.expiries[0])
    out["opt.NIFTY.expiry"] = expiry_label(market.expiries[0])
    out["opt.NIFTY.expiry_code"] = _expiry_code(market.expiries[0])
    out["opt.NIFTY.max_call_oi_strike"] = max(chain["chain"], key=lambda r: r["ce"]["oi"])["strike"]
    out["opt.NIFTY.max_put_oi_strike"] = max(chain["chain"], key=lambda r: r["pe"]["oi"])["strike"]
    return out


def _ok(payload: Mapping[str, Any]) -> tuple[bool, dict[str, Any], int]:
    return True, {"status": "success", **payload}, 200


def _missing(what: str) -> tuple[bool, dict[str, Any], int]:
    return False, {"status": "error", "message": f"{what} not found"}, 404


class Services:
    """Replacements for OpenAlgo's broker-backed services, read from one market."""

    def __init__(self, market: Market) -> None:
        self.market = market
        self.book = account(market)
        self.calls: list[str] = []

    def _known(self, symbol: str, exchange: str | None = None) -> bool:
        listed = LISTED.get((symbol or "").upper())
        return listed is not None and (exchange is None or listed[0] == (exchange or "").upper())

    def get_token(self, symbol: str, exchange: str, *_a: Any, **_k: Any) -> str | None:
        return f"T-{symbol}" if self._known(symbol, exchange) else None

    def get_quotes(
        self, symbol: str, exchange: str, *_a: Any, **_k: Any
    ) -> tuple[bool, dict[str, Any], int]:
        self.calls.append("quotes")
        if not self._known(symbol, exchange):
            return _missing(f"Symbol {symbol} on {exchange}")
        return _ok({"data": self.market.quote(symbol.upper())})

    def get_multiquotes(
        self, symbols: list[Mapping[str, str]], *_a: Any, **_k: Any
    ) -> tuple[bool, dict[str, Any], int]:
        self.calls.append("multiquotes")
        results = []
        for pair in symbols:
            symbol, exchange = (
                str(pair.get("symbol", "")).upper(),
                str(pair.get("exchange", "")).upper(),
            )
            if self._known(symbol, exchange):
                results.append(
                    {"symbol": symbol, "exchange": exchange, "data": self.market.quote(symbol)}
                )
            else:
                results.append(
                    {"symbol": symbol, "exchange": exchange, "error": "Symbol not found"}
                )
        return _ok({"results": results})

    def get_depth(
        self, symbol: str, exchange: str, *_a: Any, **_k: Any
    ) -> tuple[bool, dict[str, Any], int]:
        if not self._known(symbol, exchange):
            return _missing(f"Symbol {symbol} on {exchange}")
        quote = self.market.quote(symbol.upper())
        bids = [
            {"price": round(quote["bid"] - i * 0.05, 2), "quantity": 100 * (i + 1)}
            for i in range(5)
        ]
        asks = [
            {"price": round(quote["ask"] + i * 0.05, 2), "quantity": 90 * (i + 1)} for i in range(5)
        ]
        return _ok(
            {
                "data": {
                    **quote,
                    "bids": bids,
                    "asks": asks,
                    "totalbuyqty": 1500,
                    "totalsellqty": 1350,
                }
            }
        )

    def get_history(
        self,
        symbol: str,
        exchange: str,
        interval: str,
        start_date: Any,
        end_date: Any,
        *_a: Any,
        **_k: Any,
    ) -> tuple[bool, dict[str, Any], int]:
        self.calls.append("history")
        if not self._known(symbol, exchange):
            return _missing(f"Symbol {symbol} on {exchange}")
        start, end = _as_date(start_date), _as_date(end_date)
        candles = self.market.daily[symbol.upper()]
        if interval in ("D", "1d"):
            return _ok({"data": [c.row() for c in candles if start <= c.day <= end]})
        minutes = _interval_minutes(interval)
        if minutes is None:
            return (
                False,
                {"status": "error", "message": f"Interval {interval} is not supported"},
                400,
            )
        rows = [
            row
            for c in candles[-5:]
            if start <= c.day <= end
            for row in _intraday(symbol, c, minutes)
        ]
        return _ok({"data": rows})

    def get_intervals(self, *_a: Any, **_k: Any) -> tuple[bool, dict[str, Any], int]:
        return _ok(
            {
                "data": {
                    "seconds": [],
                    "minutes": ["1m", "3m", "5m", "10m", "15m", "30m"],
                    "hours": ["1h"],
                    "days": ["D"],
                    "weeks": [],
                    "months": [],
                }
            }
        )

    def search_symbols(
        self, query: str, exchange: str | None = None, *_a: Any, **_k: Any
    ) -> tuple[bool, dict[str, Any], int]:
        text = (query or "").upper()
        rows = [
            self._symbol_row(s)
            for s, (ex, *_rest) in LISTED.items()
            if (text in s or text in NAMES[s]) and (not exchange or ex == exchange.upper())
        ]
        if not rows:
            return _missing(f"No symbol matching {query}")
        return _ok({"data": rows})

    def get_symbol_info(
        self, symbol: str, exchange: str, *_a: Any, **_k: Any
    ) -> tuple[bool, dict[str, Any], int]:
        if not self._known(symbol, exchange):
            return _missing(f"Symbol {symbol} on {exchange}")
        return _ok({"data": self._symbol_row(symbol.upper())})

    def _symbol_row(self, symbol: str) -> dict[str, Any]:
        exchange = LISTED[symbol][0]
        return {
            "symbol": symbol,
            "brsymbol": symbol,
            "name": NAMES[symbol],
            "exchange": exchange,
            "token": f"T-{symbol}",
            "instrumenttype": "INDEX" if exchange == "NSE_INDEX" else "EQ",
            "lotsize": 1,
            "tick_size": 0.05,
            "expiry": "",
            "strike": -1.0,
        }

    def get_expiry_dates(
        self, symbol: str, exchange: str, instrumenttype: str, *_a: Any, **_k: Any
    ) -> tuple[bool, dict[str, Any], int]:
        if (symbol or "").upper() != "NIFTY":
            return _missing(f"Expiries for {symbol}")
        return _ok({"data": [expiry_label(day) for day in self.market.expiries]})

    def get_option_chain(
        self,
        underlying: str,
        exchange: str,
        expiry_date: str,
        strike_count: int | None = None,
        *_a: Any,
        **_k: Any,
    ) -> tuple[bool, dict[str, Any], int]:
        self.calls.append("option_chain")
        if not (underlying or "").upper().startswith("NIFTY"):
            return _missing(f"Option chain for {underlying}")
        wanted = (expiry_date or "").replace("-", "").upper()
        expiry = next((d for d in self.market.expiries if _expiry_code(d) == wanted), None)
        if expiry is None:
            return False, {"status": "error", "message": f"No expiry {expiry_date} for NIFTY"}, 400
        chain = option_chain(self.market, expiry)
        if strike_count:
            atm = chain["atm_strike"]
            chain["chain"] = [
                r
                for r in chain["chain"]
                if abs(r["strike"] - atm) <= int(strike_count) * STRIKE_STEP
            ]
        return True, chain, 200

    def get_funds(self, *_a: Any, **_k: Any) -> tuple[bool, dict[str, Any], int]:
        return _ok({"data": dict(self.book["funds"])})

    def get_positionbook(self, *_a: Any, **_k: Any) -> tuple[bool, dict[str, Any], int]:
        return _ok({"data": [dict(row) for row in self.book["positions"]]})

    def get_holdings(self, *_a: Any, **_k: Any) -> tuple[bool, dict[str, Any], int]:
        return _ok({"data": self.book["holdings"]})

    def get_orderbook(self, *_a: Any, **_k: Any) -> tuple[bool, dict[str, Any], int]:
        return _ok({"data": self.book["orders"]})

    def get_tradebook(self, *_a: Any, **_k: Any) -> tuple[bool, dict[str, Any], int]:
        return _ok({"data": list(self.book["trades"])})

    def get_open_position(
        self, position_data: Mapping[str, Any], *_a: Any, **_k: Any
    ) -> tuple[bool, dict[str, Any], int]:
        symbol = str(position_data.get("symbol", "")).upper()
        row = next((p for p in self.book["positions"] if p["symbol"] == symbol), None)
        return True, {"status": "success", "quantity": row["quantity"] if row else "0"}, 200

    def get_order_status(
        self, status_data: Mapping[str, Any], *_a: Any, **_k: Any
    ) -> tuple[bool, dict[str, Any], int]:
        wanted = str(status_data.get("orderid", ""))
        row = next((o for o in self.book["orders"]["orders"] if o["orderid"] == wanted), None)
        if row is None:
            return _missing(f"Order {wanted}")
        return _ok({"data": {**row, "average_price": row["price"]}})


def _as_date(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def _interval_minutes(interval: str) -> int | None:
    if interval.endswith("m") and interval[:-1].isdigit():
        return int(interval[:-1])
    if interval == "1h":
        return 60
    return None


def _intraday(symbol: str, candle: Candle, minutes: int) -> list[dict[str, Any]]:
    rng = random.Random(_seed(f"{symbol}{candle.day.isoformat()}{minutes}"))
    bars = SESSION_MINUTES // minutes
    start = datetime.combine(candle.day, SESSION_OPEN, IST)
    path = [candle.open]
    for index in range(1, bars):
        target = candle.open + (candle.close - candle.open) * index / (bars - 1)
        path.append(
            min(max(target + rng.gauss(0, (candle.high - candle.low) / 6), candle.low), candle.high)
        )
    path[-1] = candle.close
    rows = []
    for index, close in enumerate(path):
        open_ = path[index - 1] if index else candle.open
        rows.append(
            {
                "timestamp": int((start + timedelta(minutes=index * minutes)).timestamp()),
                "open": round(open_, 2),
                "high": round(max(open_, close), 2),
                "low": round(min(open_, close), 2),
                "close": round(close, 2),
                "volume": candle.volume // bars,
                "oi": 0,
            }
        )
    return rows


#: (module, attribute) -> the Services method that replaces it.
TARGETS: tuple[tuple[str, str, str], ...] = (
    ("services.agent.tools.market", "get_token", "get_token"),
    ("services.quotes_service", "get_quotes", "get_quotes"),
    ("services.quotes_service", "get_multiquotes", "get_multiquotes"),
    ("services.depth_service", "get_depth", "get_depth"),
    ("services.history_service", "get_history", "get_history"),
    ("services.agent.tools.chart", "get_history", "get_history"),
    ("services.agent.tools.indicators", "get_history", "get_history"),
    ("services.intervals_service", "get_intervals", "get_intervals"),
    ("services.agent.tools.chart", "get_intervals", "get_intervals"),
    ("services.agent.tools.instrument", "get_intervals", "get_intervals"),
    ("services.agent.tools.option_viz", "get_intervals", "get_intervals"),
    ("services.search_service", "search_symbols", "search_symbols"),
    ("services.symbol_service", "get_symbol_info", "get_symbol_info"),
    ("services.expiry_service", "get_expiry_dates", "get_expiry_dates"),
    ("services.agent.tools.option_viz", "get_expiry_dates", "get_expiry_dates"),
    ("services.option_chain_service", "get_option_chain", "get_option_chain"),
    ("services.agent.tools.options", "fetch_option_chain", "get_option_chain"),
    ("services.agent.tools.viz", "get_option_chain", "get_option_chain"),
    ("services.agent.tools.viz", "get_intervals", "get_intervals"),
    ("services.funds_service", "get_funds", "get_funds"),
    ("services.positionbook_service", "get_positionbook", "get_positionbook"),
    ("services.agent.tools.instrument", "get_positionbook", "get_positionbook"),
    ("services.agent.tools.option_viz", "get_positionbook", "get_positionbook"),
    ("services.holdings_service", "get_holdings", "get_holdings"),
    ("services.orderbook_service", "get_orderbook", "get_orderbook"),
    ("services.tradebook_service", "get_tradebook", "get_tradebook"),
    ("services.openposition_service", "get_open_position", "get_open_position"),
    ("services.orderstatus_service", "get_order_status", "get_order_status"),
)


@contextmanager
def served(market: Market) -> Iterator[Services]:
    """Swap every broker-backed service the agent's tools read for this market's."""
    import importlib

    services = Services(market)
    saved: list[tuple[Any, str, Callable[..., Any]]] = []
    try:
        for module_name, attribute, method in TARGETS:
            module = importlib.import_module(module_name)
            saved.append((module, attribute, getattr(module, attribute)))
            setattr(module, attribute, getattr(services, method))
        yield services
    finally:
        for module, attribute, original in reversed(saved):
            setattr(module, attribute, original)
