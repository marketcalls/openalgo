"""The Straddle PnL Simulator answers with its P&L series and the days to the
contract's own expiry cut-off."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from services import custom_straddle_service, straddle_chart_service

STRIKES = [23950.0, 24000.0, 24050.0]
CANDLES = [
    int(datetime(2026, 12, 17, 3, 45 + minute, tzinfo=UTC).timestamp()) for minute in range(3)
]


class _ClockAt(datetime):
    """``now`` is 28 December 2026, 13:00 IST: 23 hours 30 minutes before a 12:30 cut-off."""

    @classmethod
    def now(cls, tz=None):
        moment = datetime(2026, 12, 28, 7, 30, tzinfo=UTC)
        return moment.astimezone(tz) if tz is not None else moment.replace(tzinfo=None)


def _history(close: float) -> dict[str, Any]:
    return {"data": [{"timestamp": ts, "close": close} for ts in CANDLES]}


@pytest.fixture
def market(monkeypatch):
    """A broker with three one-minute candles for the underlying and every option."""
    monkeypatch.setattr(straddle_chart_service, "datetime", _ClockAt)
    monkeypatch.setattr(
        custom_straddle_service,
        "_resolve_trading_window",
        lambda days, ist: ("2026-12-17", "2026-12-17"),
    )
    monkeypatch.setattr(custom_straddle_service, "get_available_strikes", lambda *_args: STRIKES)

    def history(symbol: str, **_: Any):
        return True, _history(100.0 if symbol.endswith(("CE", "PE")) else 24010.0), 200

    monkeypatch.setattr(custom_straddle_service, "get_history", history)
    monkeypatch.setattr(
        custom_straddle_service, "get_quotes", lambda **_: (True, {"data": {"ltp": 24010.0}}, 200)
    )
    return monkeypatch


@pytest.mark.parametrize(
    ("exchange", "underlying", "options_exchange", "days"),
    [("NFO", "NIFTY", "NFO", 1), ("CDS", "USDINR", "CDS", 0)],
)
def test_a_simulation_answers_with_the_days_to_the_contract_s_own_cut_off(
    market, exchange, underlying, options_exchange, days
):
    market.setattr(custom_straddle_service, "_get_quote_exchange", lambda symbol, exch: exch)
    market.setattr(custom_straddle_service, "get_option_exchange", lambda _quote: options_exchange)
    market.setattr(
        custom_straddle_service,
        "resolve_underlying_quote",
        lambda symbol, exch, expiry: (f"{symbol}{expiry}FUT", exch),
    )

    ok, answer, status = custom_straddle_service.get_custom_straddle_simulation(
        underlying, exchange, "29DEC26", "1m", "key", days=1, lot_size=1
    )

    assert (ok, status) == (True, 200), answer
    assert answer["data"]["days_to_expiry"] == days
    assert len(answer["data"]["pnl_series"]) == len(CANDLES)
