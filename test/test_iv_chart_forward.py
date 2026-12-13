"""The IV chart solves each candle off the forward that candle's own call and put imply.

Every candle is priced by the Black-76 formulas written out below at rate 0 and
one flat volatility, off a forward that is not the underlying's close. Read off
that forward both legs give the volatility back at every candle; read off the
underlying the call reads high and the put low.
"""

from datetime import datetime, timedelta
from math import erf, exp, log, pi, sqrt
from statistics import median
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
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
        times: list[datetime],
        closes: list[tuple[float, float]],
    ):
        self.name, self.expiry, self.expires = name, expiry, expires
        self.strike, self.volatility = strike, volatility
        self.underlying_symbol = name
        self.times = times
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

    def trades_at(self, forward: float, step: int) -> None:
        """Both legs of this candle traded at prices that put their pair's forward here."""
        for kind in ("CE", "PE"):
            self.candle(kind, step)["close"] = _price(
                kind, forward, self.strike, self.years(step), self.volatility
            )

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

    def chart(
        self, monkeypatch: pytest.MonkeyPatch, exchange: str = "NSE_INDEX", days: int = 1
    ) -> dict[str, Any]:
        quote = {"status": "success", "data": {"ltp": self.underlying[-1]}}
        monkeypatch.setattr(chart_service, "get_quotes", lambda **_: (True, quote, 200))
        monkeypatch.setattr(chart_service, "get_available_strikes", lambda *_: [self.strike])
        monkeypatch.setattr(chart_service, "get_history", self._history)
        monkeypatch.setattr(
            chart_service,
            "resolve_underlying_quote",
            lambda *_, **__: (self.underlying_symbol, exchange),
        )

        ok, response, status = chart_service.get_iv_chart_data(
            underlying=self.name,
            exchange=exchange,
            expiry_date=self.expiry,
            interval="5m",
            api_key="key",
            days=days,
        )

        assert (ok, status) == (True, 200), response
        return {entry["option_type"]: entry["iv_data"] for entry in response["data"]["series"]}


SESSION_OPENS = datetime(2026, 12, 23, 9, 15, tzinfo=IST)
SESSION_BEFORE_OPENS = datetime(2026, 12, 22, 9, 15, tzinfo=IST)
A_WEEK_OUT = datetime(2026, 12, 30, 15, 30, tzinfo=IST)
A_YEAR_OUT = datetime(2027, 12, 23, 15, 30, tzinfo=IST)
INDEX = [24000.0 + 30.0 * step - 2.0 * step * step for step in range(24)]
FUTURE_OVER_INDEX = 1.0025


def _every_five_minutes(opens: datetime, count: int) -> list[datetime]:
    return [opens + timedelta(minutes=5 * step) for step in range(count)]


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
        times=_every_five_minutes(SESSION_OPENS, len(INDEX)),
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
    market.goes_quiet("PE", step=20, repeating=13)

    series = market.chart(monkeypatch)

    _assert_flat(series["CE"])


def test_a_session_that_opens_quiet_takes_the_first_ratio_it_sees(monkeypatch):
    market = _nifty()
    market.goes_quiet("CE", step=0, repeating=5)
    market.goes_quiet("CE", step=1, repeating=5)

    series = market.chart(monkeypatch)

    _assert_flat(series["PE"])


def test_one_pair_off_inside_the_allowance_does_not_set_the_ratio_carried_after_it(monkeypatch):
    """The pair of one candle reads 180 over the index, 0.75%, where the forward is 60 over.

    The candles after it in which one leg is quiet are read at the median ratio of
    the last five pairs, not at that one pair's.
    """
    market = _nifty()
    market.trades_at(INDEX[6] * 1.0075, step=6)
    for step in (7, 8, 9):
        market.goes_quiet("PE", step=step, repeating=6)
    for step in (10, 11, 12):
        market.goes_quiet("CE", step=step, repeating=6)

    series = market.chart(monkeypatch)

    _assert_flat(series["CE"][7:10])
    _assert_flat(series["PE"][10:13])


def test_a_session_whose_first_pair_is_off_does_not_carry_it(monkeypatch):
    """Too few pairs before a quiet candle are topped up with the first ones after it."""
    market = _nifty()
    market.trades_at(INDEX[0] * 1.0075, step=0)
    for step in (1, 2):
        market.goes_quiet("PE", step=step, repeating=0)

    series = market.chart(monkeypatch)

    _assert_flat(series["CE"][1:3])


def test_a_session_with_one_pair_does_not_carry_it_when_that_pair_is_off(monkeypatch):
    """The review's case: the session's only pair puts the forward at 24180 where it is 24060.

    Carried to the other 23 candles it would price the call off a forward 120
    points high. One pair is too few to trust, and no session in the chart has
    three, so those candles read off the underlying, as before this change.
    """
    market = _nifty()
    market.trades_at(24180.0, step=0)
    for step in range(1, len(INDEX)):
        market.goes_quiet("PE", step=step, repeating=0)

    series = market.chart(monkeypatch)

    assert series["CE"][0]["forward_source"] == "atm_pair"
    for step, point in enumerate(series["CE"][1:], start=1):
        assert point["forward_source"] == "underlying", step
        assert point["iv"] == pytest.approx(
            market.off_the_underlying("CE", step), abs=IV_IS_REPORTED_TO
        )


def test_a_session_with_three_pairs_carries_its_own_ratio(monkeypatch):
    market = _nifty()
    for step in range(3, len(INDEX)):
        market.goes_quiet("PE", step=step, repeating=2)

    series = market.chart(monkeypatch)

    _assert_flat(series["CE"])
    assert {point["forward_source"] for point in series["CE"][3:]} == {"carried_ratio"}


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
    """In December MCX closes at 23:55, and its options expire then."""
    market = ChartMarket(
        "CRUDEOIL",
        "16DEC26",
        datetime(2026, 12, 16, 23, 55, tzinfo=IST),
        strike=9500.0,
        volatility=0.35,
        times=_every_five_minutes(datetime(2026, 12, 9, 9, 0, tzinfo=IST), 24),
        closes=[(9522.0 + 3.0 * step, 9460.0 + 3.0 * step) for step in range(24)],
    )
    market.underlying_symbol = "CRUDEOIL18DEC26FUT"
    market.history["CRUDEOIL18DEC26FUT"] = market.history.pop("CRUDEOIL")

    series = market.chart(monkeypatch, exchange="MCX")

    _assert_flat(series["CE"], 35.0)
    _assert_flat(series["PE"], 35.0)


EX_DIVIDEND = 19.0


def _a_stock_over_two_sessions(yesterday_over: float) -> ChartMarket:
    """A stock near 1000, 19 days from expiry at 25%, for a session before today and today.

    Its forward is the price less `yesterday_over` the session before, and the price today.
    """
    yesterday = [1000.0 + 2.0 * step for step in range(12)]
    today = [981.0 + 2.0 * step for step in range(12)]
    return ChartMarket(
        "RELIANCE",
        "11JAN27",
        datetime(2027, 1, 11, 15, 30, tzinfo=IST),
        strike=980.0,
        volatility=0.25,
        times=_every_five_minutes(SESSION_BEFORE_OPENS, 12)
        + _every_five_minutes(SESSION_OPENS, 12),
        closes=[(price, price - yesterday_over) for price in yesterday]
        + [(price, price) for price in today],
    )


def test_an_ex_dividend_morning_is_not_priced_at_the_ratio_of_the_day_before(monkeypatch):
    """Yesterday the forward sat the 19 dividend under the stock, 1.9%; today the stock went ex.

    Today's candles before the first one with both legs take today's ratio, not
    yesterday's, even on a one-day chart whose history reaches into yesterday.
    """
    market = _a_stock_over_two_sessions(yesterday_over=EX_DIVIDEND)
    for step in (12, 13, 14):
        market.goes_quiet("PE", step=step, repeating=11)
    for step in (15, 16, 17):
        market.goes_quiet("CE", step=step, repeating=11)

    series = market.chart(monkeypatch, exchange="NSE")

    assert len(series["CE"]) == len(series["PE"]) == 12
    _assert_flat(series["CE"][:3] + series["CE"][6:], 25.0)
    _assert_flat(series["PE"][3:], 25.0)


@pytest.mark.parametrize("pairs_today", [3, 2])
def test_an_ex_dividend_day_needs_three_pairs_to_leave_the_day_before_s_ratio(
    monkeypatch, pairs_today
):
    """With fewer than three pairs of its own a session borrows the ratio of the
    session before, here the 19 dividend that no longer applies today."""
    market = _a_stock_over_two_sessions(yesterday_over=EX_DIVIDEND)
    for step in range(12 + pairs_today, 24):
        market.goes_quiet("PE", step=step, repeating=11)

    series = market.chart(monkeypatch, exchange="NSE")

    today = series["CE"]
    _assert_flat(today[:pairs_today], 25.0)
    if pairs_today == 3:
        _assert_flat(today, 25.0)
        return
    yesterday_ratio = median(
        (market.forwards[step] / market.underlying[step]) for step in range(7, 12)
    )
    for step in range(12 + pairs_today, 24):
        point = today[step - 12]
        assert point["forward_source"] == "carried_ratio"
        assert point["iv"] == pytest.approx(
            market.read_off(market.underlying[step] * yesterday_ratio, "CE", step),
            abs=IV_IS_REPORTED_TO,
        )
        assert point["iv"] > 30


def test_on_daily_candles_a_day_without_its_own_pair_reads_off_the_underlying(monkeypatch):
    """Each day is a session of one candle, so no day has three pairs to lend."""
    days = [datetime(2026, 12, day, 15, 25, tzinfo=IST) for day in (16, 17, 18, 21, 22)]
    market = ChartMarket(
        "NIFTY",
        "30DEC26",
        A_WEEK_OUT,
        strike=24000.0,
        volatility=0.15,
        times=days,
        closes=[(index, index * FUTURE_OVER_INDEX) for index in INDEX[:5]],
    )
    market.goes_quiet("PE", step=2, repeating=1)

    series = market.chart(monkeypatch, days=5)

    assert [point["forward_source"] for point in series["CE"]] == [
        "atm_pair",
        "atm_pair",
        "underlying",
        "atm_pair",
        "atm_pair",
    ]
    assert series["CE"][2]["iv"] == pytest.approx(
        market.off_the_underlying("CE", 2), abs=IV_IS_REPORTED_TO
    )


class _CountingRatios(dict):
    def __init__(self, ratios):
        super().__init__(ratios)
        self.reads = 0

    def __getitem__(self, key):
        self.reads += 1
        return super().__getitem__(key)


def test_a_seconds_chart_reads_each_pair_a_fixed_number_of_times(monkeypatch):
    """A session of one-second candles is 22,500 of them; rebuilding the session's
    ratios at every quiet candle cost pairs times quiet candles (9.9 s for
    7,500 pairs). Here 600 candles, a pair at every third."""
    times = pd.date_range("2026-12-23 09:15:00", periods=600, freq="1s", tz=IST)
    volume = [TRADED if second % 3 == 0 else UNTRADED for second in range(600)]
    underlying = pd.DataFrame({"close": [24000.0] * 600}, index=times)
    call = pd.DataFrame({"close": [300.0] * 600, "volume": volume}, index=times)
    put = pd.DataFrame({"close": [240.0] * 600, "volume": volume}, index=times)
    read_by_chart: list[_CountingRatios] = []
    pair_ratios = chart_service._pair_ratios

    def counted(*args):
        ratios = _CountingRatios(pair_ratios(*args))
        read_by_chart.append(ratios)
        return ratios

    monkeypatch.setattr(chart_service, "_pair_ratios", counted)

    forwards = chart_service._forwards_by_candle(
        call, put, underlying, 24000.0, datetime(2026, 12, 30, 15, 30)
    )

    (ratios,) = read_by_chart
    assert len(ratios) == 200
    assert set(forwards["price"]) == {24060.0}
    assert ratios.reads <= 2 * len(ratios)


def test_a_session_with_no_pair_takes_the_ratio_of_the_session_before(monkeypatch):
    market = _a_stock_over_two_sessions(yesterday_over=0.0)
    for step in range(12, 24):
        market.goes_quiet("PE", step=step, repeating=11)

    series = market.chart(monkeypatch, exchange="NSE")

    _assert_flat(series["CE"], 25.0)
    assert {point["forward_source"] for point in series["CE"]} == {"carried_ratio"}


def test_a_session_with_no_pair_takes_the_ratio_of_the_nearest_session_before(monkeypatch):
    """Two sessions back the forward sat the 19 dividend under the stock; the
    session before today it did not, and that is the ratio today borrows."""
    prices = [1000.0 + 2.0 * step for step in range(6)]
    market = ChartMarket(
        "RELIANCE",
        "11JAN27",
        datetime(2027, 1, 11, 15, 30, tzinfo=IST),
        strike=980.0,
        volatility=0.25,
        times=_every_five_minutes(datetime(2026, 12, 21, 9, 15, tzinfo=IST), 6)
        + _every_five_minutes(SESSION_BEFORE_OPENS, 6)
        + _every_five_minutes(SESSION_OPENS, 6),
        closes=[(price, price - EX_DIVIDEND) for price in prices]
        + [(price, price) for price in prices]
        + [(price, price) for price in prices],
    )
    for step in range(12, 18):
        market.goes_quiet("PE", step=step, repeating=11)

    series = market.chart(monkeypatch, exchange="NSE")

    _assert_flat(series["CE"], 25.0)
    assert {point["forward_source"] for point in series["CE"]} == {"carried_ratio"}


def test_a_first_session_with_no_pair_takes_the_ratio_of_the_session_after(monkeypatch):
    market = _a_stock_over_two_sessions(yesterday_over=0.0)
    for step in range(12):
        market.goes_quiet("PE", step=step, repeating=0)

    series = market.chart(monkeypatch, exchange="NSE", days=2)

    _assert_flat(series["CE"], 25.0)
    assert {point["forward_source"] for point in series["CE"][:12]} == {"carried_ratio"}


def test_each_point_says_which_forward_it_was_priced_off(monkeypatch):
    market = _nifty()
    market.goes_quiet("PE", step=6, repeating=1)

    series = market.chart(monkeypatch)

    for kind in ("CE", "PE"):
        for step, point in enumerate(series[kind]):
            assert point["forward_source"] == ("carried_ratio" if step == 6 else "atm_pair"), step
            assert point["forward_price"] == pytest.approx(market.forwards[step], abs=0.0001)


def test_a_broker_that_sends_no_volume_on_option_candles_shows_at_every_point(monkeypatch):
    market = _nifty()
    for kind in ("CE", "PE"):
        for row in market.history[market.symbol(kind)]:
            row["volume"] = UNTRADED

    series = market.chart(monkeypatch)

    for kind in ("CE", "PE"):
        for step, point in enumerate(series[kind]):
            assert point["forward_source"] == "underlying"
            assert point["forward_price"] == INDEX[step]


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
