"""On an expiry day the Greeks price with the time really left, to a 15:30 cut-off.

Two things are held here.

The time left is the real time. A floor of 0.0001 years (52.56 minutes) once
stood in for it, so a 15 percent option ten minutes from the cut-off read 6.54.

The cut-off of an NFO or BFO series is 15:30 for an index and for a stock. SEBI
circular HO/47/11/11(3)2025-MRD-POD2/I/23843/2026 of 15 October 2026 lets a
stock contract trade to 15:45 on its expiry day (para 4.2.5) but settles it, as
it settles an index contract, on the VWAP of the last 30 minutes of continuous
cash trading, which ends at 15:30 (para 4.9.1). After 15:30 its exercise is
decided and it has no time value, so the answer is its intrinsic value with no
implied volatility and no Greeks. A 15:45 cut-off would read every stock IV low
on expiry day, by 37 percent at 15:20.

Reference prices come from the Black-76 formula written out below with
math.erfc, never from opengreeks, which is the code under test.
"""

import math
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

os.environ.setdefault("API_KEY_PEPPER", "test-pepper-value-at-least-32-chars")
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd  # noqa: E402
import pytest  # noqa: E402

import services.option_greeks_service as greeks_service  # noqa: E402
from services import option_chain_service  # noqa: E402
from services.iv_chart_service import calculate_time_to_expiry_at  # noqa: E402

IST = ZoneInfo("Asia/Kolkata")
MINUTES_PER_YEAR = 365 * 24 * 60
TEN_MINUTES_IN_DAYS = 0.0069
GREEK_NAMES = ("delta", "gamma", "theta", "vega", "rho")


def _normal_cdf(x):
    return 0.5 * math.erfc(-x / math.sqrt(2))


def _black76_call(forward, strike, minutes, sigma):
    """Black-76 call at a zero rate: F N(d1) - K N(d2)."""
    spread = sigma * math.sqrt(minutes / MINUTES_PER_YEAR)
    d1 = math.log(forward / strike) / spread + spread / 2
    return forward * _normal_cdf(d1) - strike * _normal_cdf(d1 - spread)


def _black76_gamma(forward, strike, minutes, sigma):
    """Black-76 gamma at a zero rate: n(d1) / (F sigma sqrt(T))."""
    spread = sigma * math.sqrt(minutes / MINUTES_PER_YEAR)
    d1 = math.log(forward / strike) / spread + spread / 2
    return math.exp(-d1 * d1 / 2) / math.sqrt(2 * math.pi) / (forward * spread)


def _at(monkeypatch, moment):
    """Freeze the Greeks service's clock at an IST moment."""

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return moment.astimezone(tz) if tz is not None else moment.replace(tzinfo=None)

    monkeypatch.setattr(greeks_service, "datetime", Clock)


def _ist(day, hour, minute, month=12):
    return datetime(2026, month, day, hour, minute, tzinfo=IST)


def test_the_reference_formula_matches_hand_arithmetic():
    # At the money a Black-76 call is F (2 N(v/2) - 1) with v = sigma sqrt(T).
    # Ten minutes at 15 percent: v = 0.15 * sqrt(10 / 525600) = 0.00065428, and
    # 24000 * 0.00065428 * 0.398942 = 6.2645.
    assert _black76_call(24000.0, 24000.0, 10, 0.15) == pytest.approx(6.2645, abs=1e-4)
    # n(0) / (F v) = 0.398942 / (24000 * 0.00065428) = 0.025406.
    assert _black76_gamma(24000.0, 24000.0, 10, 0.15) == pytest.approx(0.025406, abs=1e-6)


def test_index_option_ten_minutes_out_is_priced_with_ten_minutes(monkeypatch):
    _at(monkeypatch, _ist(29, 15, 20))

    ok, response, status = greeks_service.calculate_greeks(
        option_symbol="NIFTY29DEC2624000CE",
        exchange="NFO",
        spot_price=24000.0,
        option_price=_black76_call(24000.0, 24000.0, 10, 0.15),
        interest_rate=0.0,
    )

    assert ok and status == 200
    assert response["days_to_expiry"] == TEN_MINUTES_IN_DAYS
    assert response["implied_volatility"] == pytest.approx(15.0, abs=0.01)
    assert response["greeks"]["gamma"] == pytest.approx(0.025406, abs=1e-6)


def test_stock_option_ten_minutes_before_1530_is_priced_with_ten_minutes(monkeypatch):
    """A 15:45 cut-off would give 25 minutes here and read this 25 percent option at 15.81."""
    _at(monkeypatch, _ist(29, 15, 20))

    ok, response, status = greeks_service.calculate_greeks(
        option_symbol="RELIANCE29DEC261300CE",
        exchange="NFO",
        spot_price=1300.0,
        option_price=_black76_call(1300.0, 1300.0, 10, 0.25),
        interest_rate=0.0,
    )

    assert ok and status == 200
    assert response["days_to_expiry"] == TEN_MINUTES_IN_DAYS
    assert response["implied_volatility"] == pytest.approx(25.0, abs=0.01)


@pytest.mark.parametrize(
    ("symbol", "exchange", "expiry_code"),
    [
        ("NIFTY29DEC2624000CE", "NFO", "29DEC26"),
        ("RELIANCE29DEC261300CE", "NFO", "29DEC26"),
        ("SENSEX31DEC2680000PE", "BFO", "31DEC26"),
        ("RELIANCE31DEC261300PE", "BFO", "31DEC26"),
    ],
)
def test_time_value_cutoff_is_1530_for_index_and_stock_series(symbol, exchange, expiry_code):
    _, expiry, _, _ = greeks_service.parse_option_symbol(symbol, exchange)
    assert (expiry.hour, expiry.minute) == (15, 30)

    chain_expiry = greeks_service.get_expiry_datetime(expiry_code, exchange)
    assert (chain_expiry.hour, chain_expiry.minute) == (15, 30)


@pytest.mark.parametrize(
    ("symbol", "forward", "moment"),
    [
        ("RELIANCE29DEC261300CE", 1310.0, _ist(29, 15, 30)),
        ("RELIANCE29DEC261300CE", 1310.0, _ist(29, 15, 35)),
        ("NIFTY29DEC2624000CE", 24010.0, _ist(29, 15, 30)),
    ],
)
def test_at_and_after_the_cutoff_a_leg_answers_intrinsic_value_and_no_greeks(
    monkeypatch, symbol, forward, moment
):
    _at(monkeypatch, moment)

    ok, response, status = greeks_service.calculate_greeks(
        option_symbol=symbol,
        exchange="NFO",
        spot_price=forward,
        option_price=10.4,
        interest_rate=0.0,
    )

    assert ok and status == 200
    assert response["status"] == "success"
    assert response["days_to_expiry"] == 0
    assert response["intrinsic_value"] == 10.0
    assert response["implied_volatility"] is None
    assert [response["greeks"][name] for name in GREEK_NAMES] == [None] * len(GREEK_NAMES)
    assert response["note"].startswith("Settlement price fixed at 15:30 IST on 29-Dec-2026")
    assert "expired" not in response["note"].lower()


def test_one_minute_before_the_cutoff_the_leg_still_has_greeks(monkeypatch):
    _at(monkeypatch, _ist(29, 15, 29))

    ok, response, _ = greeks_service.calculate_greeks(
        option_symbol="RELIANCE29DEC261300CE",
        exchange="NFO",
        spot_price=1300.0,
        option_price=_black76_call(1300.0, 1300.0, 1, 0.25),
        interest_rate=0.0,
    )

    assert ok
    assert response["implied_volatility"] == pytest.approx(25.0, abs=0.01)
    assert response["greeks"]["delta"] == pytest.approx(0.5, abs=0.001)


def test_a_bad_price_is_refused_before_the_cutoff_answer(monkeypatch):
    _at(monkeypatch, _ist(29, 15, 35))

    ok, response, status = greeks_service.calculate_greeks(
        option_symbol="RELIANCE29DEC261300CE",
        exchange="NFO",
        spot_price=1310.0,
        option_price=0.0,
    )

    assert not ok and status == 400
    assert response["message"] == "Spot price and option price must be positive"


@pytest.mark.parametrize(
    ("symbol", "exchange", "forward", "sigma"),
    [
        ("CRUDEOIL17DEC266000CE", "MCX", 6000.0, 0.40),
        ("USDINR29DEC2690CE", "CDS", 90.0, 0.05),
        ("BTC25DEC26100000CE", "CRYPTO", 100000.0, 0.60),
    ],
)
def test_other_exchanges_price_with_the_time_left_to_their_own_cutoff(
    monkeypatch, symbol, exchange, forward, sigma
):
    _, expiry, strike, _ = greeks_service.parse_option_symbol(symbol, exchange)
    cutoff = expiry.replace(tzinfo=IST)

    for minutes, days in ((10, TEN_MINUTES_IN_DAYS), (120, 0.0833)):
        _at(monkeypatch, cutoff - timedelta(minutes=minutes))
        ok, response, _ = greeks_service.calculate_greeks(
            option_symbol=symbol,
            exchange=exchange,
            spot_price=forward,
            option_price=_black76_call(forward, strike, minutes, sigma),
            interest_rate=0.0,
        )
        assert ok
        assert response["days_to_expiry"] == days
        assert response["implied_volatility"] == pytest.approx(sigma * 100, abs=0.01)

    _at(monkeypatch, cutoff)
    ok, response, _ = greeks_service.calculate_greeks(
        option_symbol=symbol, exchange=exchange, spot_price=forward, option_price=1.0
    )
    assert ok
    assert response["implied_volatility"] is None


def test_option_chain_greeks_use_the_same_ten_minutes(monkeypatch):
    _at(monkeypatch, _ist(29, 15, 20))
    chain = [
        {
            "strike": 24000.0,
            "ce": {"ltp": _black76_call(24000.0, 24000.0, 10, 0.15)},
            "pe": None,
        }
    ]

    option_chain_service._attach_chain_greeks(
        chain, greeks_service.get_expiry_datetime("29DEC26", "NFO"), 24000.0, 0.0
    )

    assert chain[0]["ce"]["implied_volatility"] == pytest.approx(15.0, abs=0.01)
    assert chain[0]["ce"]["gamma"] == pytest.approx(0.025406, abs=1e-6)


def test_option_chain_leaves_greeks_off_after_the_cutoff(monkeypatch):
    _at(monkeypatch, _ist(29, 15, 35))
    chain = [{"strike": 1300.0, "ce": {"ltp": 10.4}, "pe": None}]

    option_chain_service._attach_chain_greeks(
        chain, greeks_service.get_expiry_datetime("29DEC26", "NFO"), 1310.0, 0.0
    )

    assert chain[0]["ce"] == {"ltp": 10.4}


def test_iv_chart_candle_ten_minutes_out_has_ten_minutes():
    _, expiry, _, _ = greeks_service.parse_option_symbol("NIFTY29DEC2624000CE", "NFO")

    years, days = calculate_time_to_expiry_at(pd.Timestamp("2026-12-29 15:20:00"), expiry)

    assert years == pytest.approx(10 / MINUTES_PER_YEAR, rel=1e-12)
    assert days == pytest.approx(10 / 1440, rel=1e-12)
