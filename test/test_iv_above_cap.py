"""Implied volatility above 500 percent is solved, not stopped at 500.

opengreeks 0.2.0 searches volatility up to 5.0 and answers 5.0 for any price
above what 500 percent gives, so the option chain, the Greeks API, the IV chart
and Gamma Density all read such a leg as exactly 500 and price its Greeks there.
That happens on an expiry day: an option two days out at 600 percent, or a last
traded price left over from a minute ago with one second to the cut-off.

Black-76 prices a leg off its forward, strike, discount and sigma * sqrt(t)
alone, so every price below the forward (call) or the strike (put) has one
volatility, however large. The expected values here come from that formula
written out with math.erfc and a bisection over it, never from opengreeks.
"""

import math
import os
import sys
from datetime import datetime
from pathlib import Path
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
    ("strike", "price"),
    [
        pytest.param(24000.0, 10.0, id="at-the-money"),
        pytest.param(24100.0, 10.0, id="out-of-the-money"),
        pytest.param(23950.0, 60.0, id="in-the-money"),
    ],
)
def test_a_stale_price_one_second_before_the_cutoff_gets_its_own_volatility(strike, price):
    """A minute-old 10 on an at-the-money NIFTY call is 586.52 percent with one second left, not 500."""
    sigma = _reference_iv("c", 24000.0, strike, ONE_SECOND, 0.0, price)
    expected = _black76("c", 24000.0, strike, ONE_SECOND, 0.0, sigma)
    assert sigma > 5.0

    ce, _ = greeks_service.calculate_chain_greeks([strike], [price], [None], 24000.0, ONE_SECOND)

    _assert_greeks(ce[0], expected, sigma)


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


def test_the_greeks_api_with_one_second_left_answers_the_stale_price(monkeypatch):
    """The time left is fixed at one second, as it is once the 52-minute floor on it is gone."""
    _at(monkeypatch, datetime(2026, 12, 29, 15, 29, tzinfo=IST))
    monkeypatch.setattr(
        greeks_service, "calculate_time_to_expiry", lambda expiry: (ONE_SECOND, 1 / 86400)
    )
    sigma = _reference_iv("c", 24000.0, 24100.0, ONE_SECOND, 0.0, 10.0)

    ok, response, status = greeks_service.calculate_greeks(
        option_symbol="NIFTY29DEC2624100CE",
        exchange="NFO",
        spot_price=24000.0,
        option_price=10.0,
        interest_rate=0.0,
    )

    assert ok and status == 200
    assert response["implied_volatility"] == pytest.approx(sigma * 100, abs=0.006)
    assert response["implied_volatility"] > 2000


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


def test_gamma_density_reads_a_strike_above_500_percent():
    price = _black76("p", 24000.0, 21000.0, TWO_DAYS, 0.0, 7.5)["price"]

    iv = gamma_density_service._safe_iv(price, 24000.0, 21000.0, 0.0, TWO_DAYS, "p")

    assert iv == pytest.approx(7.5, abs=1e-6)
