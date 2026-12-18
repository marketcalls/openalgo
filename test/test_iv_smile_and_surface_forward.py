"""The IV smile and the volatility surface solve every IV off the expiry's own forward.

The chains are priced by the Black-76 formulas written out below at rate 0 and
one flat volatility, off a forward that is not the underlying price. Read off
that forward every strike gives the volatility back; read off the underlying
the calls read high and the puts low.
"""

from dataclasses import dataclass
from datetime import datetime, tzinfo
from math import erf, log, sqrt
from typing import Any, Self
from zoneinfo import ZoneInfo

import pytest

import services.iv_smile_service as smile_service
import services.option_greeks_service as greeks_service
import services.vol_surface_service as surface_service

IST = ZoneInfo("Asia/Kolkata")
IV_IS_REPORTED_TO = 0.006


def _cdf(x: float) -> float:
    return 0.5 * (1 + erf(x / sqrt(2)))


def _call(forward: float, strike: float, years: float, volatility: float) -> float:
    spread = volatility * sqrt(years)
    d1 = (log(forward / strike) + 0.5 * spread * spread) / spread
    return forward * _cdf(d1) - strike * _cdf(d1 - spread)


def _put(forward: float, strike: float, years: float, volatility: float) -> float:
    return _call(forward, strike, years, volatility) - (forward - strike)


def _clock_at(moment: datetime) -> type[datetime]:
    class Clock(datetime):
        @classmethod
        def now(cls, tz: tzinfo | None = None) -> Self:
            stamp = moment.astimezone(tz) if tz is not None else moment.replace(tzinfo=None)
            return cls.combine(stamp.date(), stamp.timetz())

    return Clock


@dataclass(frozen=True)
class Expiry:
    """One expiry of an underlying, every option on it at one volatility off one forward."""

    name: str
    code: str
    forward: float
    years: float
    volatility: float

    def symbol(self, strike: float, kind: str) -> str:
        return f"{self.name}{self.code}{strike:g}{kind}"

    def ltp(self, strike: float, kind: str) -> float:
        price = _call if kind == "CE" else _put
        return price(self.forward, strike, self.years, self.volatility)

    def rows(self, strikes: tuple[float, ...]) -> list[dict[str, Any]]:
        return [
            {
                "strike": strike,
                "ce": {"symbol": self.symbol(strike, "CE"), "ltp": self.ltp(strike, "CE")},
                "pe": {"symbol": self.symbol(strike, "PE"), "ltp": self.ltp(strike, "PE")},
            }
            for strike in strikes
        ]


NOW = datetime(2026, 12, 23, 15, 30, tzinfo=IST)
NIFTY_STRIKES = tuple(float(strike) for strike in range(22800, 25300, 100))
NIFTY_SPOT = 24000.0
NEAR = Expiry("NIFTY", "30DEC26", forward=24060.0, years=7 / 365, volatility=0.15)
FAR = Expiry("NIFTY", "23DEC27", forward=25320.0, years=1.0, volatility=0.15)

MCX_NOW = datetime(2026, 12, 9, 23, 55, tzinfo=IST)
CRUDE_STRIKES = tuple(float(strike) for strike in range(9000, 10050, 50))
CRUDE = Expiry("CRUDEOIL", "16DEC26", forward=9460.0, years=7 / 365, volatility=0.35)
CRUDE_NEAR_FUTURE = 9522.0


def _smile(
    monkeypatch: pytest.MonkeyPatch,
    expiry: Expiry,
    exchange: str,
    underlying_ltp: float,
    rows: list[dict[str, Any]],
    atm_strike: float | None,
    now: datetime = NOW,
) -> dict[str, Any]:
    chain = {
        "status": "success",
        "underlying": expiry.name,
        "underlying_ltp": underlying_ltp,
        "atm_strike": atm_strike,
        "expiry_date": expiry.code,
        "chain": rows,
    }
    monkeypatch.setattr(smile_service, "get_option_chain", lambda **_: (True, chain, 200))
    monkeypatch.setattr(greeks_service, "datetime", _clock_at(now))

    ok, response, status = smile_service.get_iv_smile_data(
        underlying=expiry.name, exchange=exchange, expiry_date=expiry.code, api_key="key"
    )

    assert (ok, status) == (True, 200), response
    return response


def _assert_flat(response: dict[str, Any], percent: float) -> None:
    assert response["atm_iv"] == pytest.approx(percent, abs=IV_IS_REPORTED_TO)
    assert response["skew"] == pytest.approx(0.0, abs=2 * IV_IS_REPORTED_TO)
    for row in response["chain"]:
        assert row["ce_iv"] == pytest.approx(percent, abs=IV_IS_REPORTED_TO), row
        assert row["pe_iv"] == pytest.approx(percent, abs=IV_IS_REPORTED_TO), row


def test_a_flat_chain_over_spot_reads_flat_with_no_skew(monkeypatch):
    """Off spot the 5% wings read a skew of several points on a chain that has none."""
    response = _smile(monkeypatch, NEAR, "NFO", NIFTY_SPOT, NEAR.rows(NIFTY_STRIKES), 24000.0)

    assert len(response["chain"]) == len(NIFTY_STRIKES)
    _assert_flat(response, 15.0)
    assert response["spot_price"] == NIFTY_SPOT
    assert response["forward_price"] == pytest.approx(NEAR.forward, abs=1e-3)
    assert response["forward_source"] == "atm_pair"


def test_an_index_asked_for_by_its_cash_exchange_reads_flat_too(monkeypatch):
    response = _smile(monkeypatch, NEAR, "NSE_INDEX", NIFTY_SPOT, NEAR.rows(NIFTY_STRIKES), 24000.0)

    _assert_flat(response, 15.0)


def test_an_mcx_month_under_the_future_it_is_quoted_beside_reads_flat(monkeypatch):
    response = _smile(
        monkeypatch, CRUDE, "MCX", CRUDE_NEAR_FUTURE, CRUDE.rows(CRUDE_STRIKES), 9500.0, MCX_NOW
    )

    _assert_flat(response, 35.0)


def test_a_year_out_the_smile_keeps_the_carry_its_atm_pair_shows(monkeypatch):
    """The ATM pair sits 5.5% over the index; strikes last traded lower do not replace it."""
    strikes = (23800.0, 23900.0, 24000.0, 24100.0, 24200.0)
    stale = Expiry("NIFTY", FAR.code, forward=24687.0, years=1.0, volatility=0.15)
    rows = [
        (FAR if strike == 24000.0 else stale).rows((strike,))[0] | {"strike": strike}
        for strike in strikes
    ]
    a_year_before = datetime(2026, 12, 23, 15, 30, tzinfo=IST)

    response = _smile(monkeypatch, FAR, "NFO", NIFTY_SPOT, rows, 24000.0, a_year_before)

    assert response["atm_iv"] == pytest.approx(15.0, abs=IV_IS_REPORTED_TO)


def test_a_smile_with_no_atm_strike_named_is_read_off_the_underlying(monkeypatch):
    at_spot = Expiry("NIFTY", NEAR.code, forward=NIFTY_SPOT, years=7 / 365, volatility=0.15)

    response = _smile(monkeypatch, at_spot, "NFO", NIFTY_SPOT, at_spot.rows(NIFTY_STRIKES), None)

    for row in response["chain"]:
        assert row["ce_iv"] == pytest.approx(15.0, abs=IV_IS_REPORTED_TO), row
    assert (response["forward_price"], response["forward_source"]) == (NIFTY_SPOT, "underlying")


def test_a_smile_whose_atm_pair_is_unpriced_says_the_strikes_around_it_gave_the_forward(
    monkeypatch,
):
    rows = NEAR.rows(NIFTY_STRIKES)
    next(row for row in rows if row["strike"] == 24000.0)["pe"]["ltp"] = 0.0

    response = _smile(monkeypatch, NEAR, "NFO", NIFTY_SPOT, rows, 24000.0)

    assert response["forward_price"] == pytest.approx(NEAR.forward, abs=1e-3)
    assert response["forward_source"] == "strikes_around_atm"


class SurfaceMarket:
    """The broker calls the surface makes, answered from flat expiries, each off its own forward."""

    def __init__(self, underlying_ltp: float, strikes: tuple[float, ...], *expiries: Expiry):
        self.underlying_ltp = underlying_ltp
        self.strikes = list(strikes)
        self.expiries = {expiry.code: expiry for expiry in expiries}
        self.unpriced: set[str] = set()
        self.last_traded_off: dict[float, Expiry] = {}
        self.requests: list[list[str]] = []
        self.underlying_quotes = 0
        self.future_ltp: dict[str, float] = {}

    def quotes(self, symbol: str, **_: Any) -> tuple[bool, dict[str, Any], int]:
        self.underlying_quotes += 1
        ltp = self.future_ltp.get(symbol, self.underlying_ltp)
        return True, {"status": "success", "data": {"ltp": ltp}}, 200

    def multiquotes(
        self, symbols: list[dict[str, str]], api_key: str
    ) -> tuple[bool, dict[str, Any], int]:
        asked = [item["symbol"] for item in symbols]
        self.requests.append(asked)
        return True, {"results": [self._quote(symbol) for symbol in asked]}, 200

    def _quote(self, symbol: str) -> dict[str, Any]:
        expiry = next(e for code, e in self.expiries.items() if code in symbol)
        strike = float(symbol[len(expiry.name) + len(expiry.code) : -2])
        priced_off = self.last_traded_off.get(strike, expiry)
        ltp = 0.0 if symbol in self.unpriced else priced_off.ltp(strike, symbol[-2:])
        return {"symbol": symbol, "data": {"ltp": ltp}}

    def surface(
        self,
        monkeypatch: pytest.MonkeyPatch,
        exchange: str = "NSE_INDEX",
        strike_count: int = 4,
        now: datetime = NOW,
    ) -> dict[str, Any]:
        monkeypatch.setattr(surface_service, "get_quotes", self.quotes)
        monkeypatch.setattr(surface_service, "get_multiquotes", self.multiquotes)
        monkeypatch.setattr(surface_service, "get_available_strikes", lambda *_: self.strikes)
        monkeypatch.setattr(greeks_service, "datetime", _clock_at(now))
        name = next(iter(self.expiries.values())).name

        ok, response, status = surface_service.get_vol_surface_data(
            underlying=name,
            exchange=exchange,
            expiry_dates=list(self.expiries),
            strike_count=strike_count,
            api_key="key",
        )

        assert (ok, status) == (True, 200), response
        return response["data"]


def test_every_expiry_of_a_flat_surface_reads_flat(monkeypatch):
    """A week out the forward is 24060 and a year out 25320, over an index at 24000."""
    market = SurfaceMarket(NIFTY_SPOT, NIFTY_STRIKES, NEAR, FAR)

    data = market.surface(monkeypatch)

    assert data["strikes"] == [23600.0 + 100.0 * step for step in range(9)]
    assert [expiry["date"] for expiry in data["expiries"]] == ["30DEC26", "23DEC27"]
    for row in data["surface"]:
        assert row == pytest.approx([15.0] * 9, abs=IV_IS_REPORTED_TO)
    assert [expiry["forward_price"] for expiry in data["expiries"]] == pytest.approx(
        [NEAR.forward, FAR.forward], abs=1e-3
    )
    assert [expiry["forward_source"] for expiry in data["expiries"]] == ["atm_pair", "atm_pair"]
    assert data["underlying_ltp"] == NIFTY_SPOT
    assert data["atm_strike"] == 24000.0


def test_a_far_expiry_of_the_surface_keeps_the_carry_its_atm_pair_shows(monkeypatch):
    """A year out the ATM pair sits 5.5% over the index; strikes last traded lower do not replace it."""
    market = SurfaceMarket(NIFTY_SPOT, NIFTY_STRIKES, FAR)
    stale = Expiry("NIFTY", FAR.code, forward=24687.0, years=1.0, volatility=0.15)
    market.last_traded_off = dict.fromkeys((23800.0, 23900.0, 24100.0, 24200.0), stale)

    data = market.surface(monkeypatch)

    at_the_money = data["surface"][0][data["strikes"].index(24000.0)]
    assert at_the_money == pytest.approx(15.0, abs=IV_IS_REPORTED_TO)


def test_the_forward_costs_the_surface_no_extra_request(monkeypatch):
    """One multiquote an expiry, as before: the pairs the forward reads ride along in it."""
    market = SurfaceMarket(NIFTY_SPOT, NIFTY_STRIKES, NEAR, FAR)

    market.surface(monkeypatch)

    assert market.underlying_quotes == 1
    assert len(market.requests) == 2
    out_of_the_money = [NEAR.symbol(strike, "PE") for strike in (23600.0, 23700.0)]
    pairs = [
        NEAR.symbol(strike, kind)
        for strike in (23800.0, 23900.0, 24000.0, 24100.0, 24200.0)
        for kind in ("CE", "PE")
    ]
    assert set(out_of_the_money) | set(pairs) <= set(market.requests[0])
    assert len(market.requests[0]) == len(set(market.requests[0])) == 9 + 5


def test_a_narrow_surface_still_asks_for_the_listed_pairs_it_does_not_show(monkeypatch):
    """Two strikes are listed either side of the ATM strike and one is shown."""
    listed = (23800.0, 23900.0, 24000.0, 24100.0, 24200.0)
    market = SurfaceMarket(NIFTY_SPOT, listed, NEAR)

    data = market.surface(monkeypatch, strike_count=1)

    assert data["strikes"] == [23900.0, 24000.0, 24100.0]
    assert data["surface"] == [pytest.approx([15.0] * 3, abs=IV_IS_REPORTED_TO)]
    pairs = {NEAR.symbol(strike, kind) for strike in listed for kind in ("CE", "PE")}
    assert sorted(market.requests[0]) == sorted(pairs)


def test_a_narrow_surface_takes_the_forward_from_pairs_outside_the_strikes_it_shows(monkeypatch):
    """The ATM put and the call beside it are unpriced; the pairs left that agree lie outside the grid."""
    market = SurfaceMarket(NIFTY_SPOT, NIFTY_STRIKES, NEAR)
    market.unpriced.update({NEAR.symbol(24000.0, "PE"), NEAR.symbol(23900.0, "CE")})

    data = market.surface(monkeypatch, strike_count=1)

    assert data["surface"] == [pytest.approx([15.0] * 3, abs=IV_IS_REPORTED_TO)]
    assert data["expiries"][0]["forward_source"] == "strikes_around_atm"


def test_an_untraded_atm_put_leaves_the_strikes_around_it_to_give_the_forward(monkeypatch):
    market = SurfaceMarket(NIFTY_SPOT, NIFTY_STRIKES, NEAR)
    market.unpriced.add(NEAR.symbol(24000.0, "PE"))

    data = market.surface(monkeypatch)

    assert data["surface"] == [pytest.approx([15.0] * 9, abs=IV_IS_REPORTED_TO)]
    assert data["expiries"][0]["forward_price"] == pytest.approx(NEAR.forward, abs=1e-3)
    assert data["expiries"][0]["forward_source"] == "strikes_around_atm"


def test_a_surface_with_no_pair_priced_around_the_money_is_read_off_the_underlying(monkeypatch):
    """With no pair priced there is no forward to take, and the underlying is used as before."""
    at_spot = Expiry("NIFTY", NEAR.code, forward=NIFTY_SPOT, years=7 / 365, volatility=0.15)
    market = SurfaceMarket(NIFTY_SPOT, NIFTY_STRIKES, at_spot)
    market.unpriced.update(
        at_spot.symbol(strike, kind)
        for strike, kind in [
            (23800.0, "CE"),
            (23900.0, "CE"),
            (24000.0, "PE"),
            (24100.0, "PE"),
            (24200.0, "PE"),
        ]
    )

    data = market.surface(monkeypatch)

    assert data["surface"] == [pytest.approx([15.0] * 9, abs=IV_IS_REPORTED_TO)]
    assert data["expiries"][0]["forward_price"] == NIFTY_SPOT
    assert data["expiries"][0]["forward_source"] == "underlying"


def test_an_expiry_priced_off_the_underlying_says_so_beside_one_priced_off_its_pair(monkeypatch):
    """Only the far expiry's legs the surface shows are priced, so its row is read off the index."""
    market = SurfaceMarket(NIFTY_SPOT, NIFTY_STRIKES, NEAR, FAR)
    market.unpriced.update(
        FAR.symbol(strike, "CE" if strike < 24000.0 else "PE")
        for strike in (23800.0, 23900.0, 24000.0, 24100.0, 24200.0)
    )

    data = market.surface(monkeypatch)

    assert data["surface"][0] == pytest.approx([15.0] * 9, abs=IV_IS_REPORTED_TO)
    assert [(row["forward_price"], row["forward_source"]) for row in data["expiries"]] == [
        (pytest.approx(NEAR.forward, abs=1e-3), "atm_pair"),
        (NIFTY_SPOT, "underlying"),
    ]


def test_an_mcx_surface_reads_each_month_off_its_own_forward(monkeypatch):
    monkeypatch.setattr(
        surface_service,
        "resolve_underlying_quote",
        lambda *_, **__: ("CRUDEOIL18DEC26FUT", "MCX"),
    )
    later = Expiry("CRUDEOIL", "15JAN27", forward=9580.0, years=37 / 365, volatility=0.35)
    market = SurfaceMarket(CRUDE_NEAR_FUTURE, CRUDE_STRIKES, CRUDE, later)

    data = market.surface(monkeypatch, exchange="MCX", now=MCX_NOW)

    for row in data["surface"]:
        assert row == pytest.approx([35.0] * 9, abs=IV_IS_REPORTED_TO)


def test_each_mcx_month_is_read_off_its_own_future(monkeypatch):
    """December's future is 9300 and February's 9050. February's ATM pair is unpriced, and the
    strikes around it agree on 9050: its own future vouches for that, December's does not."""
    december = Expiry("CRUDEOIL", "16DEC26", forward=9300.0, years=7 / 365, volatility=0.35)
    february = Expiry("CRUDEOIL", "16FEB27", forward=9050.0, years=69 / 365, volatility=0.35)
    futures = {
        december.code: ("CRUDEOIL18DEC26FUT", "MCX"),
        february.code: ("CRUDEOIL18FEB27FUT", "MCX"),
    }
    monkeypatch.setattr(
        surface_service,
        "resolve_underlying_quote",
        lambda base, exchange, expiry=None: futures[expiry],
    )
    strikes = tuple(float(strike) for strike in range(8500, 10050, 50))
    market = SurfaceMarket(december.forward, strikes, december, february)
    market.future_ltp = {"CRUDEOIL18DEC26FUT": 9300.0, "CRUDEOIL18FEB27FUT": 9050.0}
    market.unpriced.update({february.symbol(9050.0, "CE"), february.symbol(9050.0, "PE")})

    data = market.surface(monkeypatch, exchange="MCX", now=MCX_NOW)

    assert data["surface"][1] == pytest.approx([35.0] * len(data["strikes"]), abs=IV_IS_REPORTED_TO)
    assert data["expiries"][1]["forward_source"] == "strikes_around_atm"
    assert data["expiries"][1]["forward_price"] == pytest.approx(9050.0, abs=1e-3)


def test_each_mcx_month_reads_the_legs_out_of_the_money_at_its_own_atm(monkeypatch):
    """December's future is 9450 and January's 9300. From 9300 to 9400 January's calls are out of
    the money and its puts in it, and the puts there have not traded: January reads its calls."""
    december = Expiry("CRUDEOIL", "16DEC26", forward=9450.0, years=7 / 365, volatility=0.35)
    january = Expiry("CRUDEOIL", "15JAN27", forward=9300.0, years=37 / 365, volatility=0.35)
    futures = {
        december.code: ("CRUDEOIL18DEC26FUT", "MCX"),
        january.code: ("CRUDEOIL19JAN27FUT", "MCX"),
    }
    monkeypatch.setattr(
        surface_service,
        "resolve_underlying_quote",
        lambda base, exchange, expiry=None: futures[expiry],
    )
    market = SurfaceMarket(december.forward, CRUDE_STRIKES, december, january)
    market.future_ltp = {"CRUDEOIL18DEC26FUT": 9450.0, "CRUDEOIL19JAN27FUT": 9300.0}
    market.unpriced.update({january.symbol(9350.0, "PE"), january.symbol(9400.0, "PE")})

    data = market.surface(monkeypatch, exchange="MCX", now=MCX_NOW)

    assert data["strikes"] == [9250.0, 9300.0, 9350.0, 9400.0, 9450.0, 9500.0]
    assert data["surface"][1] == pytest.approx([35.0] * 6, abs=IV_IS_REPORTED_TO)
    january_asks = market.requests[1]
    assert {january.symbol(strike, "CE") for strike in (9300.0, 9350.0, 9400.0)} <= set(
        january_asks
    )
    assert january.symbol(9250.0, "PE") in january_asks
