"""
The forward an option chain prices every Greek off.

Expected values come from put-call parity at rate 0 (call - put = forward -
strike) and from a Black-76 price written out here, never from the service.
"""

import math
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from services.option_chain_service import _attach_chain_greeks, _forward_from_chain


def _pair(strike: float, forward: float, put: float) -> dict:
    """A call and put that parity ties to ``forward``."""
    return {"strike": strike, "ce": {"ltp": put + forward - strike}, "pe": {"ltp": put}}


def _unpriced(strike: float) -> dict:
    return {"strike": strike, "ce": {"ltp": 0}, "pe": {"ltp": 0}}


def _ladder(strikes: list[float], forward: float) -> list[dict]:
    return [_pair(strike, forward, put=200.0 + index) for index, strike in enumerate(strikes)]


def test_bad_atm_pair_is_outvoted_by_the_strikes_around_it():
    """MCX CRUDEOIL: the future at 9237, the real forward 9125, the ATM pair saying 8861.5."""
    chain = _ladder([9150.0, 9200.0, 9250.0, 9300.0, 9350.0], forward=9125.0)
    chain[2] = {"strike": 9250.0, "ce": {"ltp": 90.0}, "pe": {"ltp": 478.5}}

    assert _forward_from_chain(chain, 9250.0, 9237.0) == pytest.approx(9125.0)


def test_three_pairs_are_enough_to_outvote_one():
    chain = _ladder([23950.0, 24000.0, 24050.0], forward=24030.0)
    chain[1] = _pair(24000.0, forward=24990.0, put=140.0)

    assert _forward_from_chain(chain, 24000.0, 24000.0) == pytest.approx(24030.0)


def test_lone_atm_pair_far_from_the_underlying_is_not_used():
    chain = [{"strike": 24000.0, "ce": {"ltp": 1100.0}, "pe": {"ltp": 140.0}}]

    assert _forward_from_chain(chain, 24000.0, 24000.0) == 24000.0


def test_two_pairs_cannot_outvote_so_the_underlying_is_the_forward():
    chain = [
        _pair(24000.0, forward=24960.0, put=140.0),
        _pair(24050.0, forward=24030.0, put=180.0),
        _unpriced(23950.0),
    ]

    assert _forward_from_chain(chain, 24000.0, 24000.0) == 24000.0


def test_lone_atm_pair_near_the_underlying_is_kept():
    chain = [{"strike": 24000.0, "ce": {"ltp": 400.0}, "pe": {"ltp": 100.0}}]

    assert _forward_from_chain(chain, 24000.0, 24000.0) == pytest.approx(24300.0)


def test_agreeing_atm_pair_stays_the_forward():
    """The ATM pair's own number, not the median of the strikes around it."""
    chain = [
        _pair(23900.0, forward=24030.0, put=120.0),
        _pair(23950.0, forward=24031.0, put=150.0),
        _pair(24000.0, forward=24036.5, put=190.0),
        _pair(24050.0, forward=24032.0, put=230.0),
        _pair(24100.0, forward=24033.0, put=270.0),
    ]

    assert _forward_from_chain(chain, 24000.0, 24000.0) == pytest.approx(24036.5)


def test_carry_the_strikes_agree_on_is_kept_however_far_from_the_underlying():
    """A year of carry puts the forward 5.5% over spot; the strikes around the ATM pair confirm it."""
    chain = _ladder([23900.0, 23950.0, 24000.0, 24050.0, 24100.0], forward=25320.0)

    assert _forward_from_chain(chain, 24000.0, 24000.0) == pytest.approx(25320.0)


def test_one_bad_neighbour_does_not_displace_a_good_atm_pair():
    chain = _ladder([23950.0, 24000.0, 24050.0], forward=24030.0)
    chain[2] = _pair(24050.0, forward=25300.0, put=180.0)

    assert _forward_from_chain(chain, 24000.0, 24000.0) == pytest.approx(24030.0)


def test_strikes_beyond_two_either_side_have_no_vote():
    """Deep strikes hold stale prices; eight of them siding with a bad ATM pair do not confirm it."""
    strikes = [23700.0 + 50.0 * step for step in range(13)]
    chain = [
        _pair(strike, forward=24030.0 if abs(strike - 24000.0) <= 100.0 else 24990.0, put=300.0)
        for strike in strikes
    ]
    chain[6] = _pair(24000.0, forward=24990.0, put=190.0)

    assert _forward_from_chain(chain, 24000.0, 24000.0) == pytest.approx(24030.0)


def test_stale_strikes_around_a_fresh_atm_pair_do_not_displace_it():
    """A stock gaps up 4%: the ATM pair has traded, the strikes around it still hold yesterday's prices."""
    chain = [
        _pair(1000.0, forward=1001.0, put=5.0),
        _pair(1020.0, forward=1004.0, put=10.0),
        _pair(1040.0, forward=1041.5, put=24.0),
        _pair(1060.0, forward=1003.0, put=65.0),
        _pair(1080.0, forward=1002.0, put=82.0),
    ]

    assert _forward_from_chain(chain, 1040.0, 1040.0) == pytest.approx(1041.5)


def test_unpriced_atm_pair_falls_back_to_the_underlying():
    chain = _ladder([23950.0, 24000.0, 24050.0], forward=24030.0)
    chain[1] = {"strike": 24000.0, "ce": {"ltp": 0}, "pe": {"ltp": 190.0}}

    assert _forward_from_chain(chain, 24000.0, 24000.0) == 24000.0


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _black76(forward: float, strike: float, years: float, sigma: float) -> tuple[float, float]:
    """Undiscounted Black-76 call and put."""
    spread = sigma * math.sqrt(years)
    d1 = (math.log(forward / strike) + 0.5 * spread * spread) / spread
    d2 = d1 - spread
    call = forward * _norm_cdf(d1) - strike * _norm_cdf(d2)
    put = strike * _norm_cdf(-d2) - forward * _norm_cdf(-d1)
    return call, put


def test_every_leg_keeps_its_volatility_when_the_atm_pair_is_bad():
    """A flat 15% chain a week out: one bad ATM pair must not bend the IV of the other strikes."""
    forward, sigma, days = 24030.0, 0.15, 7
    chain: list[dict[str, Any]] = []
    for strike in (23800.0, 23900.0, 24000.0, 24100.0, 24200.0):
        call, put = _black76(forward, strike, days / 365.0, sigma)
        chain.append({"strike": strike, "ce": {"ltp": call}, "pe": {"ltp": put}})
    chain[2]["pe"]["ltp"] += 960.0
    expiry = datetime.now(ZoneInfo("Asia/Kolkata")) + timedelta(days=days)

    _attach_chain_greeks(chain, expiry, _forward_from_chain(chain, 24000.0, 24000.0), None)

    others = [row for row in chain if row["strike"] != 24000.0]
    assert len(others) == 4
    for row in others:
        assert row["ce"]["implied_volatility"] == pytest.approx(15.0, abs=0.05)
        assert row["pe"]["implied_volatility"] == pytest.approx(15.0, abs=0.05)
