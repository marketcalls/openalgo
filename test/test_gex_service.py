"""GEX is gamma off the forward the chain implies, times the open interest in underlying units.

Every expected number comes from the Black-76 formulas written out below at
rate 0, and from open interest converted to units by hand.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta, tzinfo
from math import erf, exp, log, pi, sqrt
from typing import Any, Self
from zoneinfo import ZoneInfo

import pytest

import services.gex_service as gex_service
import services.option_greeks_service as greeks_service
from services.oi_units import oi_units

IST = ZoneInfo("Asia/Kolkata")
GAMMA_IS_REPORTED_TO = 6e-7
A_WEEK = 7 / 365


def _cdf(x: float) -> float:
    return 0.5 * (1 + erf(x / sqrt(2)))


def _d1(forward: float, strike: float, years: float, volatility: float) -> float:
    spread = volatility * sqrt(years)
    return (log(forward / strike) + 0.5 * spread * spread) / spread


def _call(forward: float, strike: float, years: float, volatility: float) -> float:
    d1 = _d1(forward, strike, years, volatility)
    return forward * _cdf(d1) - strike * _cdf(d1 - volatility * sqrt(years))


def _put(forward: float, strike: float, years: float, volatility: float) -> float:
    return _call(forward, strike, years, volatility) - (forward - strike)


def _gamma(forward: float, strike: float, years: float, volatility: float) -> float:
    d1 = _d1(forward, strike, years, volatility)
    return exp(-0.5 * d1 * d1) / sqrt(2 * pi) / (forward * volatility * sqrt(years))


@dataclass(frozen=True)
class Market:
    """One expiry at a flat volatility, a week from expiry, its forward above the underlying."""

    name: str
    exchange: str
    expiry: str
    now: datetime
    underlying_ltp: float
    forward: float
    volatility: float
    lot_size: int
    strikes: tuple[int, ...]
    call_oi: tuple[int, ...]
    put_oi: tuple[int, ...]
    call_units: tuple[int, ...]
    put_units: tuple[int, ...]
    years: float = A_WEEK

    @property
    def atm_strike(self) -> int:
        return self.strikes[len(self.strikes) // 2]

    @property
    def expires(self) -> datetime:
        return self.now + timedelta(days=365 * self.years)

    def rows(self) -> list[dict[str, Any]]:
        rows = []
        for strike, call_oi, put_oi in zip(self.strikes, self.call_oi, self.put_oi, strict=True):
            prices = (self.forward, strike, self.years, self.volatility)
            rows.append(
                {
                    "strike": strike,
                    "ce": self._leg(strike, "CE", _call(*prices), call_oi),
                    "pe": self._leg(strike, "PE", _put(*prices), put_oi),
                }
            )
        return rows

    def _leg(self, strike: int, kind: str, ltp: float, oi: int) -> dict[str, Any]:
        return {
            "symbol": f"{self.name}{self.expiry}{strike}{kind}",
            "ltp": ltp,
            "oi": oi,
            "lotsize": self.lot_size,
        }


NIFTY = Market(
    name="NIFTY",
    exchange="NFO",
    expiry="30DEC26",
    now=datetime(2026, 12, 23, 15, 30, tzinfo=IST),
    underlying_ltp=24000.0,
    forward=24120.0,
    volatility=0.15,
    lot_size=75,
    strikes=(23800, 23900, 24000, 24100, 24200),
    call_oi=(150000, 225000, 600000, 450000, 300000),
    put_oi=(450000, 375000, 525000, 150000, 75000),
    call_units=(150000, 225000, 600000, 450000, 300000),
    put_units=(450000, 375000, 525000, 150000, 75000),
)
SENSEX = Market(
    name="SENSEX",
    exchange="BFO",
    expiry="31DEC26",
    now=datetime(2026, 12, 24, 15, 30, tzinfo=IST),
    underlying_ltp=80000.0,
    forward=80300.0,
    volatility=0.14,
    lot_size=20,
    strikes=(79800, 79900, 80000, 80100, 80200),
    call_oi=(40000, 64000, 180000, 120000, 90000),
    put_oi=(110000, 96000, 150000, 42000, 28000),
    call_units=(40000, 64000, 180000, 120000, 90000),
    put_units=(110000, 96000, 150000, 42000, 28000),
)
CRUDEOIL = Market(
    name="CRUDEOIL",
    exchange="MCX",
    expiry="16DEC26",
    now=datetime(2026, 12, 9, 23, 30, tzinfo=IST),
    underlying_ltp=9500.0,
    forward=9530.0,
    volatility=0.35,
    lot_size=100,
    strikes=(9300, 9400, 9500, 9600, 9700),
    call_oi=(120, 301, 391, 371, 240),
    put_oi=(280, 350, 310, 95, 60),
    call_units=(12000, 30100, 39100, 37100, 24000),
    put_units=(28000, 35000, 31000, 9500, 6000),
)
# A GOLDM lot is 100 g and its price is quoted per 10 g, so a lot holds 10 of
# the units its gamma is per, not the 100 of its lot size.
GOLDM = Market(
    name="GOLDM",
    exchange="MCX",
    expiry="30DEC26",
    now=datetime(2026, 12, 23, 23, 30, tzinfo=IST),
    underlying_ltp=130000.0,
    forward=130200.0,
    volatility=0.15,
    lot_size=100,
    strikes=(129000, 129500, 130000, 130500, 131000),
    call_oi=(120, 301, 391, 371, 240),
    put_oi=(280, 350, 310, 95, 60),
    call_units=(1200, 3010, 3910, 3710, 2400),
    put_units=(2800, 3500, 3100, 950, 600),
)
MARKETS = pytest.mark.parametrize(
    "market", [NIFTY, SENSEX, CRUDEOIL, GOLDM], ids=lambda m: f"{m.exchange}-{m.name}"
)


def _clock_at(moment: datetime) -> type[datetime]:
    class Clock(datetime):
        @classmethod
        def now(cls, tz: tzinfo | None = None) -> Self:
            stamp = moment.astimezone(tz) if tz is not None else moment.replace(tzinfo=None)
            return cls.combine(stamp.date(), stamp.timetz())

    return Clock


def _gex(
    monkeypatch: pytest.MonkeyPatch,
    market: Market,
    rows: list[dict[str, Any]] | None = None,
    exchange: str | None = None,
    names_the_atm_strike: bool = True,
    asked_as: tuple[str, str] | None = None,
) -> dict[str, Any]:
    """The GEX of a market, asked for by (underlying, expiry) when that is not its name and expiry."""
    chain = {
        "status": "success",
        "underlying": market.name,
        "underlying_ltp": market.underlying_ltp,
        "atm_strike": market.atm_strike if names_the_atm_strike else None,
        "expiry_date": market.expiry,
        "expiry_ts": int(market.expires.timestamp()),
        "chain": market.rows() if rows is None else rows,
    }
    underlying, expiry_date = asked_as or (market.name, market.expiry)
    monkeypatch.setattr(gex_service, "get_option_chain", lambda **_: (True, chain, 200))
    monkeypatch.setattr(gex_service, "_get_nearest_futures_price", lambda **_: market.forward)
    monkeypatch.setattr(greeks_service, "datetime", _clock_at(market.now))

    ok, response, status = gex_service.get_gex_data(
        underlying=underlying,
        exchange=exchange or market.exchange,
        expiry_date=expiry_date,
        api_key="key",
    )

    assert (ok, status) == (True, 200), response
    return response


def _gex_within(units: float) -> float:
    return GAMMA_IS_REPORTED_TO * units + 0.01


@MARKETS
def test_gamma_is_solved_off_the_forward_the_chain_implies_not_off_the_underlying(
    monkeypatch: pytest.MonkeyPatch, market: Market
) -> None:
    response = _gex(monkeypatch, market)

    assert [row["strike"] for row in response["chain"]] == list(market.strikes)
    for row in response["chain"]:
        flat = _gamma(market.forward, row["strike"], market.years, market.volatility)
        assert row["ce_gamma"] == pytest.approx(flat, abs=GAMMA_IS_REPORTED_TO)
        assert row["pe_gamma"] == pytest.approx(flat, abs=GAMMA_IS_REPORTED_TO)


@MARKETS
def test_gex_is_gamma_times_the_open_interest_in_units(
    monkeypatch: pytest.MonkeyPatch, market: Market
) -> None:
    response = _gex(monkeypatch, market)

    calls = puts = 0.0
    for row, call_units, put_units in zip(
        response["chain"], market.call_units, market.put_units, strict=True
    ):
        gamma = _gamma(market.forward, row["strike"], market.years, market.volatility)
        assert row["ce_gex"] == pytest.approx(gamma * call_units, abs=_gex_within(call_units))
        assert row["pe_gex"] == pytest.approx(gamma * put_units, abs=_gex_within(put_units))
        assert row["net_gex"] == pytest.approx(row["ce_gex"] - row["pe_gex"], abs=0.02)
        calls += gamma * call_units
        puts += gamma * put_units

    assert response["total_ce_gex"] == pytest.approx(calls, abs=_gex_within(sum(market.call_units)))
    assert response["total_pe_gex"] == pytest.approx(puts, abs=_gex_within(sum(market.put_units)))
    assert response["total_net_gex"] == pytest.approx(
        response["total_ce_gex"] - response["total_pe_gex"], abs=0.05
    )


@MARKETS
def test_the_open_interest_and_lot_size_reported_are_the_brokers_own(
    monkeypatch: pytest.MonkeyPatch, market: Market
) -> None:
    response = _gex(monkeypatch, market)

    assert [row["ce_oi"] for row in response["chain"]] == list(market.call_oi)
    assert [row["pe_oi"] for row in response["chain"]] == list(market.put_oi)
    assert response["total_ce_oi"] == sum(market.call_oi)
    assert response["total_pe_oi"] == sum(market.put_oi)
    assert response["lot_size"] == market.lot_size
    assert response["oi_unit"] == ("lots" if market.exchange == "MCX" else "units")


def test_an_index_asked_for_by_its_cash_exchange_is_counted_as_its_option_exchange(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    response = _gex(monkeypatch, NIFTY, exchange="NSE_INDEX")

    atm = response["chain"][2]
    gamma = _gamma(NIFTY.forward, 24000, NIFTY.years, NIFTY.volatility)
    assert atm["ce_gex"] == pytest.approx(gamma * 600000, abs=_gex_within(600000))


def test_an_expiry_carried_in_the_underlying_needs_none_in_the_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The agent's gamma exposure chart asks for NIFTY30DEC26FUT with an empty expiry."""
    response = _gex(monkeypatch, NIFTY, asked_as=("NIFTY30DEC26FUT", ""))

    assert [row["strike"] for row in response["chain"]] == list(NIFTY.strikes)
    for row in response["chain"]:
        flat = _gamma(NIFTY.forward, row["strike"], NIFTY.years, NIFTY.volatility)
        assert row["ce_gamma"] == pytest.approx(flat, abs=GAMMA_IS_REPORTED_TO)


@pytest.mark.parametrize("asked_as", [None, ("NIFTY30DEC27FUT", "")], ids=["expiry", "embedded"])
def test_a_far_expiry_keeps_the_carry_its_atm_pair_shows(
    monkeypatch: pytest.MonkeyPatch, asked_as: tuple[str, str] | None
) -> None:
    """A year out the ATM pair sits 5.5% over the index. Strikes last traded lower do not replace it."""
    a_year_out = Market(
        name="NIFTY",
        exchange="NFO",
        expiry="30DEC27",
        now=datetime(2026, 12, 30, 15, 30, tzinfo=IST),
        underlying_ltp=24000.0,
        forward=25320.0,
        volatility=0.15,
        lot_size=75,
        strikes=(23800, 23900, 24000, 24100, 24200),
        call_oi=(7500, 7500, 7500, 7500, 7500),
        put_oi=(7500, 7500, 7500, 7500, 7500),
        call_units=(7500, 7500, 7500, 7500, 7500),
        put_units=(7500, 7500, 7500, 7500, 7500),
        years=1.0,
    )
    stale_forward = 24687.0
    rows = a_year_out.rows()
    for row in rows:
        if row["strike"] != a_year_out.atm_strike:
            row["ce"]["ltp"] = _call(stale_forward, row["strike"], 1.0, 0.15)
            row["pe"]["ltp"] = _put(stale_forward, row["strike"], 1.0, 0.15)

    response = _gex(monkeypatch, a_year_out, rows=rows, asked_as=asked_as)

    atm = response["chain"][2]
    assert atm["ce_gamma"] == pytest.approx(
        _gamma(25320.0, 24000, 1.0, 0.15), abs=GAMMA_IS_REPORTED_TO
    )


def test_a_week_out_the_same_premium_on_the_atm_pair_is_not_carry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """5.5% over the index is a year of carry, not a week's: the strikes around it are believed."""
    rows = NIFTY.rows()
    atm = rows[2]
    atm["ce"]["ltp"] = _call(25320.0, 24000, A_WEEK, 0.15)
    atm["pe"]["ltp"] = _put(25320.0, 24000, A_WEEK, 0.15)

    response = _gex(monkeypatch, NIFTY, rows=rows)

    beside = response["chain"][3]
    assert beside["ce_gamma"] == pytest.approx(
        _gamma(NIFTY.forward, 24100, A_WEEK, 0.15), abs=GAMMA_IS_REPORTED_TO
    )


def test_a_chain_with_no_priced_atm_pair_is_priced_off_the_underlying(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With calls only there is no parity forward, so the underlying is all there is."""
    rows = [
        {
            "strike": strike,
            "ce": {
                "symbol": f"NIFTY30DEC26{strike}CE",
                "ltp": _call(NIFTY.underlying_ltp, strike, A_WEEK, 0.15),
                "oi": 150000,
                "lotsize": 75,
            },
            "pe": None,
        }
        for strike in NIFTY.strikes
    ]

    response = _gex(monkeypatch, NIFTY, rows=rows)

    for row in response["chain"]:
        off_the_underlying = _gamma(NIFTY.underlying_ltp, row["strike"], A_WEEK, 0.15)
        assert row["ce_gamma"] == pytest.approx(off_the_underlying, abs=GAMMA_IS_REPORTED_TO)
        assert row["pe_gex"] == 0


def test_a_chain_that_names_no_atm_strike_is_priced_off_the_underlying(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = [
        {
            "strike": strike,
            "ce": {
                "symbol": f"NIFTY30DEC26{strike}CE",
                "ltp": _call(NIFTY.underlying_ltp, strike, A_WEEK, 0.15),
                "oi": 150000,
                "lotsize": 75,
            },
            "pe": {
                "symbol": f"NIFTY30DEC26{strike}PE",
                "ltp": _put(NIFTY.underlying_ltp, strike, A_WEEK, 0.15),
                "oi": 150000,
                "lotsize": 75,
            },
        }
        for strike in NIFTY.strikes
    ]

    response = _gex(monkeypatch, NIFTY, rows=rows, names_the_atm_strike=False)

    for row in response["chain"]:
        off_the_underlying = _gamma(NIFTY.underlying_ltp, row["strike"], A_WEEK, 0.15)
        assert row["pe_gamma"] == pytest.approx(off_the_underlying, abs=GAMMA_IS_REPORTED_TO)


@pytest.mark.parametrize(
    ("oi", "exchange", "underlying", "lot_size", "units"),
    [
        (9376575, "NFO", "NIFTY", 75, 9376575),
        (576220, "BFO", "SENSEX", 20, 576220),
        (391, "MCX", "GOLDM", 100, 3910),
        (391, "MCX", "CRUDEOIL", 100, 39100),
        (0, "MCX", "CRUDEOIL", 100, 0),
        (150000, "nfo", "NIFTY", 75, 150000),
        (391, "CDS", "USDINR", 1000, 391000),
        (391, "BCD", "USDINR", 1000, 391000),
        (391, "NCDEX", "GUARSEED", 5, 1955),
        (391, "CRYPTO", "BTC", 1, 391),
    ],
)
def test_open_interest_in_units(
    oi: int, exchange: str, underlying: str, lot_size: int, units: int
) -> None:
    assert oi_units(oi, exchange, lot_size, underlying=underlying, expiry=None) == units
