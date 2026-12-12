"""The IV chart solves each candle off the forward that candle's own call and put imply.

Every candle is priced by the Black-76 formulas written out below at rate 0 and
one flat volatility, off a forward that is not the underlying's close. Read off
that forward both legs give the volatility back at every candle; read off the
underlying the call reads high and the put low.
"""

from datetime import datetime, timedelta
from math import erf, exp, log, pi, sqrt
from typing import Any
from zoneinfo import ZoneInfo

import pytest

import services.iv_chart_service as chart_service

IST = ZoneInfo("Asia/Kolkata")
IV_IS_REPORTED_TO = 0.006
TRADED = 1500
UNTRADED = 0


def _cdf(x: float) -> float:
    return 0.5 * (1 + erf(x / sqrt(2)))


def _pdf(x: float) -> float:
    return exp(-0.5 * x * x) / sqrt(2 * pi)


def _d1(forward: float, strike: float, years: float, volatility: float) -> float:
    spread = volatility * sqrt(years)
    return (log(forward / strike) + 0.5 * spread * spread) / spread


def _price(kind: str, forward: float, strike: float, years: float, volatility: float) -> float:
    d1 = _d1(forward, strike, years, volatility)
    call = forward * _cdf(d1) - strike * _cdf(d1 - volatility * sqrt(years))
    return call if kind == "CE" else call - (forward - strike)


def _implied_percent(kind: str, price: float, forward: float, strike: float, years: float) -> float:
    """The volatility that prices the option off this forward, found by halving."""
    low, high = 0.001, 5.0
    for _ in range(80):
        middle = (low + high) / 2
        if _price(kind, forward, strike, years, middle) < price:
            low = middle
        else:
            high = middle
    return 100 * (low + high) / 2


class ChartMarket:
    """Candles of an underlying and one strike's call and put, priced at one flat volatility."""

    def __init__(
        self,
        name: str,
        expiry: str,
        expires: datetime,
        strike: float,
        volatility: float,
        opens: datetime,
        closes: list[tuple[float, float]],
    ):
        self.name, self.expiry, self.expires = name, expiry, expires
        self.strike, self.volatility = strike, volatility
        self.underlying_symbol = name
        self.times = [opens + timedelta(minutes=5 * step) for step in range(len(closes))]
        self.underlying = [close for close, _ in closes]
        self.forwards = [forward for _, forward in closes]
        self.history: dict[str, list[dict[str, Any]]] = {
            name: self._candles(self.underlying, UNTRADED),
            self.symbol("CE"): self._candles(self._option_closes("CE"), TRADED),
            self.symbol("PE"): self._candles(self._option_closes("PE"), TRADED),
        }
        self.unavailable: set[str] = set()
        self.asked: list[str] = []

    def symbol(self, kind: str) -> str:
        return f"{self.name}{self.expiry}{self.strike:g}{kind}"

    def years(self, step: int) -> float:
        return (self.expires - self.times[step]).total_seconds() / (365 * 24 * 60 * 60)

    def _option_closes(self, kind: str) -> list[float]:
        return [
            _price(kind, forward, self.strike, self.years(step), self.volatility)
            for step, forward in enumerate(self.forwards)
        ]

    def _candles(self, closes: list[float], volume: int) -> list[dict[str, Any]]:
        return [
            {
                "timestamp": int(time.timestamp()),
                "open": close,
                "high": close,
                "low": close,
                "close": close,
                "volume": volume,
                "oi": 0,
            }
            for time, close in zip(self.times, closes, strict=True)
        ]

    def candle(self, kind: str, step: int) -> dict[str, Any]:
        return self.history[self.symbol(kind)][step]

    def goes_quiet(self, kind: str, step: int, repeating: int) -> None:
        """No trade in this candle: the broker repeats an earlier candle's close with no volume."""
        self.candle(kind, step).update(close=self.candle(kind, repeating)["close"], volume=UNTRADED)

    def read_off(self, forward: float, kind: str, step: int) -> float:
        """What a candle's close reads when priced off this forward."""
        return _implied_percent(
            kind, self.candle(kind, step)["close"], forward, self.strike, self.years(step)
        )

    def off_the_underlying(self, kind: str, step: int) -> float:
        return self.read_off(self.underlying[step], kind, step)

    def _history(self, symbol: str, **_: Any) -> tuple[bool, dict[str, Any], int]:
        self.asked.append(symbol)
        if symbol in self.unavailable:
            return False, {"status": "error", "message": "No data"}, 400
        return True, {"status": "success", "data": [dict(row) for row in self.history[symbol]]}, 200

    def chart(self, monkeypatch: pytest.MonkeyPatch, exchange: str = "NSE_INDEX") -> dict[str, Any]:
        quote = {"status": "success", "data": {"ltp": self.underlying[-1]}}
        monkeypatch.setattr(chart_service, "get_quotes", lambda **_: (True, quote, 200))
        monkeypatch.setattr(chart_service, "get_available_strikes", lambda *_: [self.strike])
        monkeypatch.setattr(chart_service, "get_history", self._history)
        monkeypatch.setattr(
            chart_service, "resolve_underlying_quote", lambda *_: (self.underlying_symbol, exchange)
        )

        ok, response, status = chart_service.get_iv_chart_data(
            underlying=self.name,
            exchange=exchange,
            expiry_date=self.expiry,
            interval="5m",
            api_key="key",
            days=1,
        )

        assert (ok, status) == (True, 200), response
        return {entry["option_type"]: entry["iv_data"] for entry in response["data"]["series"]}


SESSION_OPENS = datetime(2026, 12, 23, 9, 15, tzinfo=IST)
A_WEEK_OUT = datetime(2026, 12, 30, 15, 30, tzinfo=IST)
A_YEAR_OUT = datetime(2027, 12, 23, 15, 30, tzinfo=IST)
INDEX = [24000.0 + 30.0 * step - 2.0 * step * step for step in range(24)]
FUTURE_OVER_INDEX = 1.0025


def _nifty(
    over: list[float] | None = None, expiry: str = "30DEC26", expires: datetime = A_WEEK_OUT
) -> ChartMarket:
    """NIFTY through a session, its forward a ratio over it at each candle (60 points by default)."""
    over = over or [FUTURE_OVER_INDEX] * len(INDEX)
    return ChartMarket(
        "NIFTY",
        expiry,
        expires,
        strike=24000.0,
        volatility=0.15,
        opens=SESSION_OPENS,
        closes=[(index, index * ratio) for index, ratio in zip(INDEX, over, strict=True)],
    )


def _assert_flat(points: list[dict[str, Any]], percent: float = 15.0) -> None:
    for step, point in enumerate(points):
        assert point["iv"] == pytest.approx(percent, abs=IV_IS_REPORTED_TO), step


def test_a_flat_market_with_the_future_over_the_index_reads_flat_on_both_legs(monkeypatch):
    """Off the index the call reads 16.4% to 17.8% and the put 10.1% to 13.2% through the session."""
    market = _nifty()

    series = market.chart(monkeypatch)

    for kind in ("CE", "PE"):
        assert len(series[kind]) == len(INDEX)
        _assert_flat(series[kind])
        for step, point in enumerate(series[kind]):
            assert point["underlying_price"] == INDEX[step]
            assert point["option_price"] == market.candle(kind, step)["close"]


def test_the_greeks_of_a_candle_are_priced_off_the_same_forward(monkeypatch):
    market = _nifty()

    series = market.chart(monkeypatch)

    for step, forward in enumerate(market.forwards):
        years = market.years(step)
        d1 = _d1(forward, 24000.0, years, 0.15)
        density = _pdf(d1)
        call, put = series["CE"][step], series["PE"][step]
        assert call["delta"] == pytest.approx(_cdf(d1), abs=0.00006)
        assert put["delta"] == pytest.approx(_cdf(d1) - 1, abs=0.00006)
        for point in (call, put):
            assert point["gamma"] == pytest.approx(
                density / (forward * 0.15 * sqrt(years)), abs=0.0000006
            )
            assert point["vega"] == pytest.approx(
                forward * density * sqrt(years) / 100, abs=0.00006
            )
            assert point["theta"] == pytest.approx(
                -forward * density * 0.15 / (2 * sqrt(years)) / 365, abs=0.00006
            )


@pytest.mark.parametrize(("quiet", "traded"), [("PE", "CE"), ("CE", "PE")])
def test_a_candle_one_leg_did_not_trade_in_gives_no_forward_of_its_own(monkeypatch, quiet, traded):
    """The index rose 80 points since the repeated close, so that pair's forward is 40 out.

    The leg that did trade is read off the index at the ratio of the candle before.
    """
    market = _nifty()
    market.goes_quiet(quiet, step=6, repeating=1)

    series = market.chart(monkeypatch)

    _assert_flat(series[traded])
    assert series[quiet][6]["iv"] == pytest.approx(
        market.read_off(market.forwards[6], quiet, 6), abs=IV_IS_REPORTED_TO
    )


def test_a_candle_the_other_leg_has_none_for_takes_the_last_ratio_too(monkeypatch):
    """Some brokers send no candle at all for an interval without a trade."""
    market = _nifty()
    del market.history[market.symbol("PE")][7]

    series = market.chart(monkeypatch)

    assert len(series["CE"]) == len(INDEX)
    assert len(series["PE"]) == len(INDEX) - 1
    _assert_flat(series["CE"])
    _assert_flat(series["PE"])


def test_the_ratio_carried_is_the_last_one_seen_not_the_next(monkeypatch):
    """The future is 60 over the index until midday and 24 over it after."""
    market = _nifty(over=[1.0025] * 12 + [1.001] * 12)
    market.goes_quiet("PE", step=11, repeating=3)

    series = market.chart(monkeypatch)

    _assert_flat(series["CE"])


def test_a_session_that_opens_quiet_takes_the_first_ratio_it_sees(monkeypatch):
    market = _nifty()
    market.goes_quiet("CE", step=0, repeating=5)
    market.goes_quiet("CE", step=1, repeating=5)

    series = market.chart(monkeypatch)

    _assert_flat(series["PE"])


def test_a_pair_the_underlying_does_not_vouch_for_is_not_taken_as_the_forward(monkeypatch):
    """One freak put print 800 over puts the pair's forward 3.3% under the index."""
    market = _nifty()
    market.candle("PE", 12)["close"] += 800.0

    series = market.chart(monkeypatch)

    _assert_flat(series["CE"])
    assert series["PE"][12]["iv"] == pytest.approx(
        market.read_off(market.forwards[12], "PE", 12), abs=IV_IS_REPORTED_TO
    )


def test_a_year_out_the_carry_in_the_forward_is_kept(monkeypatch):
    """5.5% over the index is a year of honest carry, inside what the chain's rule allows."""
    market = _nifty(over=[1.055] * len(INDEX), expiry="23DEC27", expires=A_YEAR_OUT)

    series = market.chart(monkeypatch)

    _assert_flat(series["CE"])
    _assert_flat(series["PE"])


def test_a_week_out_the_same_ratio_is_not_taken_and_the_chart_reads_as_before(monkeypatch):
    market = _nifty(over=[1.055] * len(INDEX))

    series = market.chart(monkeypatch)

    for step, point in enumerate(series["CE"]):
        assert point["iv"] == pytest.approx(
            market.off_the_underlying("CE", step), abs=IV_IS_REPORTED_TO
        )
    assert series["CE"][0]["iv"] > 90


def test_an_mcx_month_under_the_future_it_is_charted_beside_reads_flat(monkeypatch):
    market = ChartMarket(
        "CRUDEOIL",
        "16DEC26",
        datetime(2026, 12, 16, 23, 30, tzinfo=IST),
        strike=9500.0,
        volatility=0.35,
        opens=datetime(2026, 12, 9, 9, 0, tzinfo=IST),
        closes=[(9522.0 + 3.0 * step, 9460.0 + 3.0 * step) for step in range(24)],
    )
    market.underlying_symbol = "CRUDEOIL18DEC26FUT"
    market.history["CRUDEOIL18DEC26FUT"] = market.history.pop("CRUDEOIL")

    series = market.chart(monkeypatch, exchange="MCX")

    _assert_flat(series["CE"], 35.0)
    _assert_flat(series["PE"], 35.0)


def test_candles_that_report_no_volume_leave_the_chart_as_it_was(monkeypatch):
    """Without a volume figure a traded candle cannot be told from a repeated one."""
    market = _nifty()
    for row in market.history[market.symbol("PE")]:
        del row["volume"]

    series = market.chart(monkeypatch)

    for kind in ("CE", "PE"):
        for step, point in enumerate(series[kind]):
            assert point["iv"] == pytest.approx(
                market.off_the_underlying(kind, step), abs=IV_IS_REPORTED_TO
            )


@pytest.mark.parametrize(("lost", "kept"), [("PE", "CE"), ("CE", "PE")])
def test_a_leg_whose_history_is_missing_leaves_the_other_read_off_the_underlying(
    monkeypatch, lost, kept
):
    market = _nifty()
    market.unavailable.add(market.symbol(lost))

    series = market.chart(monkeypatch)

    assert list(series) == [kept]
    for step, point in enumerate(series[kept]):
        assert point["iv"] == pytest.approx(
            market.off_the_underlying(kept, step), abs=IV_IS_REPORTED_TO
        )


def test_the_forward_costs_the_chart_no_extra_history_request(monkeypatch):
    market = _nifty()

    market.chart(monkeypatch)

    assert market.asked == ["NIFTY", market.symbol("CE"), market.symbol("PE")]
