"""Implied volatility above 500 percent is solved, not stopped at 500.

opengreeks 0.2.0 searches volatility up to 5.0 and answers 5.0 for any price
above what 500 percent gives, so the option chain, the Greeks API, the IV chart
and Gamma Density all read such a leg as exactly 500 and price its Greeks there.
An option two days out at 600 percent is one such leg.

Black-76 prices a leg off its forward, strike, discount and sigma * sqrt(t)
alone, so every price below the forward (call) or the strike (put) has one
volatility, however large. The expected values here come from that formula
written out with math.erfc and a bisection over it, never from opengreeks.

With under a day to expiry an IV above 500 percent is not reported: a last
traded price left over from a minute ago, one second before the cut-off, solves
to thousands of percent and Greeks to match (theta in the millions), and the
time left cannot carry the move such a volatility prices. Such a leg, and one
priced at or above what any volatility gives, has the Greeks of a leg worth its
intrinsic value, so an in-the-money leg keeps its full delta in a position.
"""

import math
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

os.environ.setdefault("API_KEY_PEPPER", "test-pepper-value-at-least-32-chars")
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd  # noqa: E402
import pytest  # noqa: E402

import services.option_greeks_service as greeks_service  # noqa: E402
from services import gamma_density_service, iv_chart_service  # noqa: E402

IST = ZoneInfo("Asia/Kolkata")
SECONDS_PER_YEAR = 365 * 86400
TWO_DAYS = 2 / 365
ONE_SECOND = 1 / SECONDS_PER_YEAR
ONE_HOUR = 3600 / SECONDS_PER_YEAR
A_MINUTE_INSIDE_A_DAY = (86400 - 60) / SECONDS_PER_YEAR
A_MINUTE_OUTSIDE_A_DAY = (86400 + 60) / SECONDS_PER_YEAR
FIVE_MINUTES = 300 / SECONDS_PER_YEAR


def _intrinsic_only(delta, note=None):
    """The chain's answer for a leg whose IV is not reported."""
    leg = {"iv": None, "delta": delta, "gamma": 0, "theta": 0, "vega": 0}
    return leg if note is None else {**leg, "note": note}


def _stale(delta):
    return _intrinsic_only(delta, greeks_service.STALE_PRICE_NOTE)


def _normal_cdf(x):
    return 0.5 * math.erfc(-x / math.sqrt(2))


def _normal_pdf(x):
    return math.exp(-x * x / 2) / math.sqrt(2 * math.pi)


def _black76(flag, forward, strike, years, rate, sigma):
    """Price and Greeks in opengreeks' units: theta per day, vega per 1 percent."""
    spread = sigma * math.sqrt(years)
    d1 = math.log(forward / strike) / spread + spread / 2
    d2 = d1 - spread
    discount = math.exp(-rate * years)
    if flag == "c":
        price = discount * (forward * _normal_cdf(d1) - strike * _normal_cdf(d2))
        delta = discount * _normal_cdf(d1)
    else:
        price = discount * (strike * _normal_cdf(-d2) - forward * _normal_cdf(-d1))
        delta = -discount * _normal_cdf(-d1)
    density = _normal_pdf(d1)
    return {
        "price": price,
        "delta": delta,
        "gamma": discount * density / (forward * spread),
        "theta": (-forward * discount * density * sigma / (2 * math.sqrt(years)) + rate * price)
        / 365,
        "vega": discount * forward * density * math.sqrt(years) * 0.01,
    }


def _reference_iv(flag, forward, strike, years, rate, price):
    """Bisection on sigma * sqrt(t), which the price rises with, from 1e-9 to 60."""
    low, high = 1e-9, 60.0
    for _ in range(200):
        middle = (low + high) / 2
        if _black76(flag, forward, strike, years, rate, middle / math.sqrt(years))["price"] < price:
            low = middle
        else:
            high = middle
    return (low + high) / 2 / math.sqrt(years)


def _assert_greeks(leg, expected, iv):
    assert leg["iv"] == pytest.approx(iv * 100, abs=0.006)
    assert leg["delta"] == pytest.approx(expected["delta"], abs=6e-5)
    assert leg["gamma"] == pytest.approx(expected["gamma"], abs=6e-7)
    assert leg["theta"] == pytest.approx(expected["theta"], abs=6e-5, rel=1e-6)
    assert leg["vega"] == pytest.approx(expected["vega"], abs=6e-5, rel=1e-6)


def test_the_reference_matches_hand_arithmetic():
    # sigma sqrt(t) = 6 * sqrt(2 / 365) = 0.444140; d1 = ln(24000 / 26400) / 0.444140
    # + 0.222070 = 0.007475 and d2 = -0.436665, so the call is
    # 24000 * N(0.007475) - 26400 * N(-0.436665) = 24000 * 0.502982 - 26400 * 0.331177
    # = 12071.57 - 8743.08.
    assert _black76("c", 24000.0, 26400.0, TWO_DAYS, 0.0, 6.0)["price"] == pytest.approx(
        3328.49, abs=0.01
    )
    assert _reference_iv("c", 24000.0, 26400.0, TWO_DAYS, 0.0, 3328.4919) == pytest.approx(
        6.0, abs=1e-6
    )


@pytest.mark.parametrize(
    ("flag", "strike", "rate", "sigma"),
    [
        pytest.param("c", 26400.0, 0.0, 6.0, id="call-600"),
        pytest.param("p", 21000.0, 0.065, 7.5, id="put-750-at-6.5-percent"),
    ],
)
def test_option_chain_solves_an_iv_above_500_percent(flag, strike, rate, sigma):
    expected = _black76(flag, 24000.0, strike, TWO_DAYS, rate, sigma)
    prices = [expected["price"]]

    ce, pe = greeks_service.calculate_chain_greeks(
        [strike],
        prices if flag == "c" else [None],
        [None] if flag == "c" else prices,
        24000.0,
        TWO_DAYS,
        rate * 100,
    )

    _assert_greeks((ce if flag == "c" else pe)[0], expected, sigma)


def test_option_chain_below_500_percent_is_unchanged():
    expected = _black76("c", 24000.0, 25200.0, 7 / 365, 0.0, 2.5)

    ce, _ = greeks_service.calculate_chain_greeks(
        [25200.0], [expected["price"]], [None], 24000.0, 7 / 365, 0.0
    )

    _assert_greeks(ce[0], expected, 2.5)


@pytest.mark.parametrize(
    ("forward", "strike", "years", "price", "delta"),
    [
        pytest.param(24000.0, 24000.0, ONE_SECOND, 10.0, 0.0, id="at-the-money-10"),
        pytest.param(24000.0, 24100.0, ONE_SECOND, 10.0, 0.0, id="out-of-the-money"),
        pytest.param(24000.0, 23950.0, ONE_SECOND, 60.0, 1.0, id="in-the-money"),
        pytest.param(
            24100.0, 24000.0, ONE_SECOND, 140.0, 1.0, id="review-call-140-over-intrinsic-100"
        ),
        pytest.param(24000.0, 24000.0, ONE_SECOND, 300.0, 0.0, id="review-at-the-money-300"),
        pytest.param(24000.0, 24000.0, 1e-12, 300.0, 0.0, id="review-a-trillionth-of-a-year"),
    ],
)
def test_a_stale_price_one_second_before_the_cutoff_is_not_reported(
    forward, strike, years, price, delta
):
    """Read as a number, the review's 140 on a 24000 call with the forward at 24100 is
    4,699 percent with delta 0.69 and theta -3.07 million a day."""
    assert _reference_iv("c", forward, strike, years, 0.0, price) > 5.0

    ce, _ = greeks_service.calculate_chain_greeks([strike], [price], [None], forward, years)

    assert ce[0] == _stale(delta)


@pytest.mark.parametrize(
    ("flag", "strike", "delta"),
    [pytest.param("c", 23000.0, 1.0, id="call"), pytest.param("p", 25000.0, -1.0, id="put")],
)
def test_a_deep_in_the_money_leg_five_minutes_out_keeps_its_full_delta(flag, strike, delta):
    """1002 for the 23000 call is 2 points over intrinsic, from the spread or a stale
    trade, and solves to 618 percent. Main read delta 0.96 at its 500 percent cap."""
    assert _reference_iv(flag, 24000.0, strike, FIVE_MINUTES, 0.0, 1002.0) > 5.0
    prices: list[float | None] = [1002.0]

    ce, pe = greeks_service.calculate_chain_greeks(
        [strike],
        prices if flag == "c" else [None],
        [None] if flag == "c" else prices,
        24000.0,
        FIVE_MINUTES,
    )

    assert (ce if flag == "c" else pe)[0] == _stale(delta)


def test_the_solver_still_finds_the_volatility_of_a_stale_price():
    """What is withheld is the report, not the solve."""
    sigma = greeks_service.black76_implied_volatility(10.0, 24000.0, 24000.0, 0.0, ONE_SECOND, "c")

    assert sigma == pytest.approx(
        _reference_iv("c", 24000.0, 24000.0, ONE_SECOND, 0.0, 10.0), rel=1e-9
    )


def test_the_line_is_a_day_600_percent_a_minute_inside_it_is_not_reported():
    expected = _black76("c", 24000.0, 24000.0, A_MINUTE_INSIDE_A_DAY, 0.0, 6.0)

    ce, _ = greeks_service.calculate_chain_greeks(
        [24000.0], [expected["price"]], [None], 24000.0, A_MINUTE_INSIDE_A_DAY
    )

    assert ce[0] == _stale(0.0)


def test_the_line_is_a_day_600_percent_a_minute_outside_it_is_reported():
    expected = _black76("c", 24000.0, 24000.0, A_MINUTE_OUTSIDE_A_DAY, 0.0, 6.0)

    ce, _ = greeks_service.calculate_chain_greeks(
        [24000.0], [expected["price"]], [None], 24000.0, A_MINUTE_OUTSIDE_A_DAY
    )

    _assert_greeks(ce[0], expected, 6.0)


@pytest.mark.parametrize(
    ("sigma", "reported"),
    [pytest.param(4.5, True, id="450-reported"), pytest.param(5.5, False, id="550-not")],
)
def test_inside_a_day_the_line_is_500_percent(sigma, reported):
    expected = _black76("p", 24000.0, 24000.0, ONE_HOUR, 0.0, sigma)

    _, pe = greeks_service.calculate_chain_greeks(
        [24000.0], [None], [expected["price"]], 24000.0, ONE_HOUR
    )

    if reported:
        _assert_greeks(pe[0], expected, sigma)
    else:
        assert pe[0] == _stale(0.0)


def test_the_option_chain_leg_carries_the_note_and_intrinsic_greeks(monkeypatch):
    from services import option_chain_service

    monkeypatch.setattr(
        option_chain_service, "calculate_time_to_expiry", lambda expiry: (ONE_SECOND, 1 / 86400)
    )
    chain: list[dict[str, Any]] = [
        {"strike": 24000.0, "ce": {"ltp": 140.0}, "pe": {"ltp": 0.05}},
        {"strike": 24200.0, "ce": {"ltp": 0.05}, "pe": {"ltp": 100.0}},
    ]

    option_chain_service._attach_chain_greeks(
        chain, datetime(2026, 12, 29, 15, 30), 24100.0, 0.0, "NFO", delivers_underlying=False
    )

    assert chain[0]["ce"] == {
        "ltp": 140.0,
        "greeks_note": greeks_service.STALE_PRICE_NOTE,
        "implied_volatility": None,
        "delta": 1.0,
        "gamma": 0,
        "theta": 0,
        "vega": 0,
    }
    assert chain[1]["pe"]["implied_volatility"] == 0
    assert chain[1]["pe"]["delta"] == -1.0


@pytest.mark.parametrize(
    ("flag", "strike", "price"),
    [
        pytest.param("c", 24000.0, 24000.0, id="call-at-the-forward"),
        pytest.param("p", 21000.0, 21000.0, id="put-at-the-strike"),
    ],
)
def test_no_volatility_gives_a_price_at_the_bound(flag, strike, price):
    """opengreeks answers 500 percent there, and the re-solve above it 19,521 percent."""
    with pytest.raises(ValueError, match=greeks_service.ABOVE_THEORETICAL_MAXIMUM):
        greeks_service.black76_implied_volatility(price, 24000.0, strike, 0.0, TWO_DAYS, flag)


@pytest.mark.parametrize(
    ("flag", "strike", "price", "delta"),
    [
        pytest.param("c", 24000.0, 24000.0, 0.0, id="call-at-the-money-at-the-forward"),
        pytest.param("c", 20000.0, 24000.0, 1.0, id="call-in-the-money-at-the-forward"),
        pytest.param("c", 20000.0, 24500.0, 1.0, id="call-above-the-forward"),
        pytest.param("p", 21000.0, 21000.0, 0.0, id="put-out-of-the-money-at-the-strike"),
        pytest.param("p", 26000.0, 26000.0, -1.0, id="put-in-the-money-at-the-strike"),
    ],
)
def test_the_option_chain_gives_a_leg_at_the_bound_no_iv_and_intrinsic_greeks(
    flag, strike, price, delta
):
    """The shape every path gives it: the Greeks API, the IV chart and legGreeks()."""
    ce, pe = greeks_service.calculate_chain_greeks(
        [strike],
        [price] if flag == "c" else [None],
        [None] if flag == "c" else [price],
        24000.0,
        TWO_DAYS,
    )

    assert (ce if flag == "c" else pe)[0] == _intrinsic_only(delta, greeks_service.ABOVE_BOUND_NOTE)


def test_the_reference_iv_of_the_stale_at_the_money_call():
    # At the money a Black-76 call is F (2 N(v / 2) - 1), so 10 = 24000 (2 N(v / 2) - 1)
    # gives N(v / 2) = 0.5002083 and v = 0.0010445; sigma = v / sqrt(1 / 31536000).
    sigma = _reference_iv("c", 24000.0, 24000.0, ONE_SECOND, 0.0, 10.0)

    assert sigma * 100 == pytest.approx(586.52, abs=0.01)


def _at(monkeypatch, moment):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return moment.astimezone(tz) if tz is not None else moment.replace(tzinfo=None)

    monkeypatch.setattr(greeks_service, "datetime", Clock)


@pytest.mark.parametrize(
    ("symbol", "flag", "strike", "rate", "sigma"),
    [
        pytest.param("NIFTY29DEC2626400CE", "c", 26400.0, 0.0, 6.0, id="call-600"),
        pytest.param("NIFTY29DEC2621000PE", "p", 21000.0, 0.065, 7.5, id="put-750-at-6.5-percent"),
    ],
)
def test_the_greeks_api_solves_an_iv_above_500_percent(
    monkeypatch, symbol, flag, strike, rate, sigma
):
    _at(monkeypatch, datetime(2026, 12, 27, 15, 30, tzinfo=IST))
    expected = _black76(flag, 24000.0, strike, TWO_DAYS, rate, sigma)

    ok, response, status = greeks_service.calculate_greeks(
        option_symbol=symbol,
        exchange="NFO",
        spot_price=24000.0,
        option_price=expected["price"],
        interest_rate=rate * 100,
    )

    assert ok and status == 200
    assert response["days_to_expiry"] == 2
    assert response["implied_volatility"] == pytest.approx(sigma * 100, abs=0.006)
    greeks = response["greeks"]
    assert greeks["delta"] == pytest.approx(expected["delta"], abs=6e-5)
    assert greeks["gamma"] == pytest.approx(expected["gamma"], abs=6e-7)
    assert greeks["theta"] == pytest.approx(expected["theta"], abs=6e-5, rel=1e-6)
    assert greeks["vega"] == pytest.approx(expected["vega"], abs=6e-5, rel=1e-6)


def test_the_greeks_api_with_one_second_left_does_not_report_the_stale_price(monkeypatch):
    """The review's case: a 24000 call at 140 with the forward at 24100, intrinsic 100."""
    _at(monkeypatch, datetime(2026, 12, 29, 15, 29, tzinfo=IST))
    monkeypatch.setattr(
        greeks_service, "calculate_time_to_expiry", lambda expiry: (ONE_SECOND, 1 / 86400)
    )

    ok, response, status = greeks_service.calculate_greeks(
        option_symbol="NIFTY29DEC2624000CE",
        exchange="NFO",
        spot_price=24100.0,
        option_price=140.0,
        interest_rate=0.0,
    )

    assert (ok, status) == (True, 200)
    assert response["implied_volatility"] is None
    assert response["greeks"] == {"delta": 1.0, "gamma": 0, "theta": 0, "vega": 0, "rho": 0}
    assert (response["intrinsic_value"], response["time_value"]) == (100.0, 40.0)
    assert response["note"] == greeks_service.STALE_PRICE_NOTE


@pytest.mark.parametrize(
    ("symbol", "delta"),
    [
        pytest.param("NIFTY29DEC2623000CE", 1.0, id="call"),
        pytest.param("NIFTY29DEC2625000PE", -1.0, id="put"),
    ],
)
def test_the_greeks_api_keeps_a_deep_in_the_money_leg_at_full_delta_five_minutes_out(
    monkeypatch, symbol, delta
):
    _at(monkeypatch, datetime(2026, 12, 29, 15, 25, tzinfo=IST))
    monkeypatch.setattr(
        greeks_service, "calculate_time_to_expiry", lambda expiry: (FIVE_MINUTES, 300 / 86400)
    )

    ok, response, status = greeks_service.calculate_greeks(
        option_symbol=symbol,
        exchange="NFO",
        spot_price=24000.0,
        option_price=1002.0,
        interest_rate=0.0,
    )

    assert (ok, status) == (True, 200)
    assert response["implied_volatility"] is None
    assert response["greeks"] == {"delta": delta, "gamma": 0, "theta": 0, "vega": 0, "rho": 0}
    assert response["note"] == greeks_service.STALE_PRICE_NOTE


@pytest.mark.parametrize(
    ("symbol", "price", "delta"),
    [
        pytest.param("NIFTY29DEC2624000CE", 24000.0, 0.0, id="call-at-the-forward"),
        pytest.param("NIFTY29DEC2621000PE", 21000.0, 0.0, id="put-at-the-strike"),
        pytest.param("NIFTY29DEC2624000CE", 24001.0, 0.0, id="call-above-the-forward"),
        pytest.param("NIFTY29DEC2620000CE", 24000.0, 1.0, id="in-the-money-call-at-the-forward"),
        pytest.param("NIFTY29DEC2626000PE", 26000.0, -1.0, id="in-the-money-put-at-the-strike"),
    ],
)
def test_the_greeks_api_answers_a_price_no_volatility_gives_without_an_iv(
    monkeypatch, symbol, price, delta
):
    """A price above the bound was an HTTP 500, and one at it read 19,521 percent."""
    _at(monkeypatch, datetime(2026, 12, 27, 15, 30, tzinfo=IST))

    ok, response, status = greeks_service.calculate_greeks(
        option_symbol=symbol,
        exchange="NFO",
        spot_price=24000.0,
        option_price=price,
        interest_rate=0.0,
    )

    assert (ok, status) == (True, 200)
    assert response["implied_volatility"] is None
    assert response["greeks"] == {"delta": delta, "gamma": 0, "theta": 0, "vega": 0, "rho": 0}
    assert response["note"] == greeks_service.ABOVE_BOUND_NOTE


def test_the_iv_chart_solves_a_candle_above_500_percent():
    expiry = datetime(2026, 12, 29, 15, 30)
    candle = pd.Timestamp("2026-12-27 15:30:00", tz=IST)
    price = _black76("c", 24000.0, 26400.0, TWO_DAYS, 0.0, 6.0)["price"]

    (point,) = iv_chart_service._calculate_iv_series(
        pd.DataFrame({"close": [price]}, index=[candle]),
        pd.DataFrame({"close": [24000.0]}, index=[candle]),
        26400.0,
        expiry,
        "c",
        0.0,
    )

    assert point["iv"] == pytest.approx(600.0, abs=0.006)


def _chart_point(price, strike, candle_time, flag="c"):
    (point,) = iv_chart_service._calculate_iv_series(
        pd.DataFrame({"close": [price]}, index=[pd.Timestamp(candle_time, tz=IST)]),
        pd.DataFrame({"close": [24000.0]}, index=[pd.Timestamp(candle_time, tz=IST)]),
        strike,
        datetime(2026, 12, 29, 15, 30),
        flag,
        0.0,
    )
    return point


@pytest.mark.parametrize(
    ("strike", "price", "candle_time", "delta"),
    [
        pytest.param(
            24000.0,
            _black76("c", 24000.0, 24000.0, ONE_HOUR, 0.0, 6.0)["price"],
            "2026-12-29 14:30:00",
            0.0,
            id="at-the-money-600-an-hour-out",
        ),
        pytest.param(23000.0, 1002.0, "2026-12-29 15:25:00", 1.0, id="deep-call-five-minutes-out"),
        pytest.param(20000.0, 24000.0, "2026-12-27 15:30:00", 1.0, id="call-at-the-forward"),
        pytest.param(24000.0, 24000.0, "2026-12-27 15:30:00", 0.0, id="at-the-money-at-the-bound"),
    ],
)
def test_the_iv_chart_gives_a_candle_without_an_iv_intrinsic_greeks(
    strike, price, candle_time, delta
):
    point = _chart_point(price, strike, candle_time)

    assert {key: point[key] for key in ("iv", "delta", "gamma", "theta", "vega")} == {
        "iv": None,
        "delta": delta,
        "gamma": 0.0,
        "theta": 0.0,
        "vega": 0.0,
    }
    assert point["option_price"] == price


def test_the_iv_chart_leaves_a_candle_with_no_time_value_empty():
    point = _chart_point(999.0, 23000.0, "2026-12-27 15:30:00")

    assert {key: point[key] for key in ("iv", "delta", "gamma", "theta", "vega")} == {
        "iv": None,
        "delta": None,
        "gamma": None,
        "theta": None,
        "vega": None,
    }


def test_gamma_density_counts_no_gamma_for_a_leg_whose_iv_is_not_reported(monkeypatch):
    """Such a leg is worth its intrinsic value, so its gamma is 0, as in the chain.
    The ATM IV, 20 percent here, would give the stale 23900 put and the 24100
    call priced at the forward a gamma of their own."""
    atm = _black76("c", 24000.0, 24000.0, ONE_HOUR, 0.0, 0.2)["price"]
    stale_put = _black76("p", 24000.0, 23900.0, ONE_HOUR, 0.0, 6.0)["price"]
    chain = [
        {"strike": 23900.0, "ce": {"ltp": 0, "oi": 0}, "pe": {"ltp": stale_put, "oi": 1000}},
        {"strike": 24000.0, "ce": {"ltp": atm, "oi": 1000}, "pe": {"ltp": atm, "oi": 1000}},
        {"strike": 24100.0, "ce": {"ltp": 24000.0, "oi": 1000}, "pe": {"ltp": 0, "oi": 0}},
    ]
    monkeypatch.setattr(
        gamma_density_service,
        "get_option_chain",
        lambda **_: (
            True,
            {"chain": chain, "underlying_ltp": 24000.0, "atm_strike": 24000.0},
            200,
        ),
    )
    monkeypatch.setattr(
        gamma_density_service, "_expiry_datetime", lambda *_: datetime(2026, 12, 29, 15, 30)
    )
    monkeypatch.setattr(
        gamma_density_service, "calculate_time_to_expiry", lambda _: (ONE_HOUR, 1 / 24)
    )
    monkeypatch.setattr(gamma_density_service, "_resolve_forward_price", lambda *_: 24000.0)

    ok, response, _ = gamma_density_service.calculate_gamma_density(
        "NIFTY", "NFO", "29DEC26", "key", 0
    )

    assert ok
    assert response["atm_iv"] == pytest.approx(20.0, abs=0.01)
    by_strike = {row["strike"]: row for row in response["chain"]}
    assert by_strike[23900.0]["density_expiry"] == 0
    assert by_strike[24100.0]["density_expiry"] == 0
    assert by_strike[24000.0]["density_expiry"] > 0
    assert (by_strike[23900.0]["iv"], by_strike[24100.0]["iv"]) == (None, None)


def test_gamma_density_reads_a_strike_above_500_percent():
    price = _black76("p", 24000.0, 21000.0, TWO_DAYS, 0.0, 7.5)["price"]

    iv = gamma_density_service._safe_iv(price, 24000.0, 21000.0, 0.0, TWO_DAYS, "p")

    assert iv == pytest.approx(7.5, abs=1e-6)
