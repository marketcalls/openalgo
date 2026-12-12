"""A fake OpenAlgo SDK client: what the Telegram and WhatsApp bots ask OpenAlgo for, answered from fixed data.

The bots reach OpenAlgo through the ``openalgo`` SDK over HTTP. This stands in
for that client, records every call with its arguments, and answers the way
the REST API does: a dict with ``status``, or a DataFrame for history. A
method it does not know is recorded and refused, so a bot that starts calling
a new one shows up in the evidence instead of breaking the run.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

INSTRUMENTS: frozenset[tuple[str, str]] = frozenset(
    {
        ("NIFTY", "NSE_INDEX"),
        ("BANKNIFTY", "NSE_INDEX"),
        ("RELIANCE", "NSE"),
        ("SBIN", "NSE"),
    }
)
ORDERS = [
    {
        "symbol": "SBIN",
        "exchange": "NSE",
        "action": "BUY",
        "quantity": "10",
        "price": "812.35",
        "pricetype": "LIMIT",
        "product": "MIS",
        "order_status": "open",
        "orderid": "EVAL1",
        "timestamp": "09:20:00",
        "trigger_price": "0",
    }
]
TRADES = [
    {
        "symbol": "SBIN",
        "exchange": "NSE",
        "action": "BUY",
        "quantity": 10,
        "average_price": 812.35,
        "timestamp": "09:21:00",
    }
]
POSITIONS = [
    {
        "symbol": "SBIN",
        "exchange": "NSE",
        "product": "MIS",
        "quantity": "10",
        "average_price": "812.35",
        "ltp": "815.0",
        "pnl": "26.5",
    }
]
HOLDINGS = {
    "holdings": [
        {"symbol": "INFY", "exchange": "NSE", "quantity": 5, "pnl": -120.5, "pnlpercent": -1.6}
    ],
    "statistics": {
        "totalholdingvalue": 7400.0,
        "totalinvvalue": 7520.5,
        "totalprofitandloss": -120.5,
        "totalpnlpercentage": -1.6,
    },
}
FUNDS = {
    "availablecash": "245310.75",
    "collateral": "0",
    "m2mrealized": "-840.5",
    "m2munrealized": "26.5",
    "utiliseddebits": "8123.5",
}


@dataclass(frozen=True)
class SdkCall:
    """One SDK call and its arguments."""

    method: str
    arguments: dict[str, Any]


def _success(data: Any) -> dict[str, Any]:
    return {"status": "success", "data": data}


def _unknown(symbol: str, exchange: str) -> dict[str, Any]:
    return {"status": "error", "message": f"Symbol {symbol} not found on {exchange}."}


@dataclass
class FakeOpenAlgoSdk:
    """The SDK as the bots use it. ``history_error`` makes history answer with that error."""

    history_error: str | None = None
    calls: list[SdkCall] = field(default_factory=list)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def _record(self, method: str, **arguments: Any) -> None:
        with self._lock:
            self.calls.append(SdkCall(method, dict(arguments)))

    def of(self, method: str) -> list[SdkCall]:
        with self._lock:
            return [call for call in self.calls if call.method == method]

    def clear(self) -> None:
        with self._lock:
            self.calls.clear()

    def quotes(self, symbol: str, exchange: str) -> dict[str, Any]:
        self._record("quotes", symbol=symbol, exchange=exchange)
        if (symbol, exchange) not in INSTRUMENTS:
            return _unknown(symbol, exchange)
        return _success(
            {
                "ltp": 812.35,
                "prev_close": 822.45,
                "open": 820.0,
                "high": 824.0,
                "low": 810.1,
                "volume": 1250000,
            }
        )

    def history(
        self, symbol: str, exchange: str, interval: str, start_date: str, end_date: str
    ) -> Any:
        self._record(
            "history",
            symbol=symbol,
            exchange=exchange,
            interval=interval,
            start_date=start_date,
            end_date=end_date,
        )
        if self.history_error is not None:
            return {"status": "error", "error_type": "no_data", "message": self.history_error}
        if (symbol, exchange) not in INSTRUMENTS:
            return _unknown(symbol, exchange)
        return _candles()

    def search(self, query: str, exchange: str | None = None) -> dict[str, Any]:
        self._record("search", query=query, exchange=exchange)
        found = [
            {"symbol": symbol, "exchange": where, "name": symbol}
            for symbol, where in sorted(INSTRUMENTS)
            if symbol == query.upper() and exchange in (None, where)
        ]
        return _success(found)

    def symbol(self, symbol: str, exchange: str) -> dict[str, Any]:
        self._record("symbol", symbol=symbol, exchange=exchange)
        if (symbol, exchange) not in INSTRUMENTS:
            return _unknown(symbol, exchange)
        return _success({"symbol": symbol, "exchange": exchange})

    def orderbook(self) -> dict[str, Any]:
        self._record("orderbook")
        return _success({"orders": ORDERS, "statistics": {"total_open_orders": 1}})

    def tradebook(self) -> dict[str, Any]:
        self._record("tradebook")
        return _success(TRADES)

    def positionbook(self) -> dict[str, Any]:
        self._record("positionbook")
        return _success(POSITIONS)

    def holdings(self) -> dict[str, Any]:
        self._record("holdings")
        return _success(HOLDINGS)

    def funds(self) -> dict[str, Any]:
        self._record("funds")
        return _success(FUNDS)

    def pnl(self) -> dict[str, Any]:
        self._record("pnl")
        return _success(FUNDS)

    def closeposition(self, strategy: str | None = None) -> dict[str, Any]:
        self._record("closeposition", strategy=strategy)
        return {"status": "success", "message": "All open positions squared off"}

    def __getattr__(self, name: str) -> Callable[..., dict[str, Any]]:
        if name.startswith("_"):
            raise AttributeError(name)

        def refused(*args: Any, **kwargs: Any) -> dict[str, Any]:
            self._record(name, args=list(args), **kwargs)
            return {"status": "error", "message": f"The eval's SDK does not answer {name}."}

        return refused


def _candles() -> Any:
    import pandas as pd

    start = datetime(2026, 12, 4, 9, 15)
    stamps = [start + timedelta(minutes=5 * index) for index in range(24)]
    closes = [812.0 + (index % 7) - 3 for index in range(24)]
    frame = pd.DataFrame(
        {
            "open": [close - 0.5 for close in closes],
            "high": [close + 1.5 for close in closes],
            "low": [close - 1.5 for close in closes],
            "close": closes,
            "volume": [10000 + 100 * index for index in range(24)],
        },
        index=pd.DatetimeIndex(stamps, name="timestamp"),
    )
    return frame
