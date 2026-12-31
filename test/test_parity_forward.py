"""
The forward every Greek of an expiry is priced off, checked before it is used.

The cases live in ``test/fixtures/parity_forward/vectors.json``, each forward
written out by hand from put-call parity, and the browser's
``forwardFromParity`` answers the same file in ``optionGreeks.test.ts``.
"""

import json
import math
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from services import option_chain_service
from services.option_chain_service import (
    _attach_chain_greeks,
    _checked_forward_from_chain,
    _forward_from_chain,
)
from services.parity_forward import checked_forward

IST = ZoneInfo("Asia/Kolkata")
VECTORS = json.loads(
    (Path(__file__).parent / "fixtures" / "parity_forward" / "vectors.json").read_text(
        encoding="utf-8"
    )
)["vectors"]
BY_NAME = {vector["name"]: vector for vector in VECTORS}


def _rows(vector: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {"strike": strike, "ce": {"ltp": call}, "pe": {"ltp": put}}
        for strike, call, put in vector["pairs"]
    ]


def _name(vector: dict[str, Any]) -> str:
    return str(vector["name"])


def _expiry_in(years: float) -> datetime:
    return datetime.now(IST) + timedelta(days=365.0 * years)


def test_the_shared_cases_are_all_read():
    assert len(VECTORS) == 44
    assert sorted({vector["source"] for vector in VECTORS}) == [
        "atm_pair",
        "atm_pair_unconfirmed",
        "strikes_around_atm",
        "underlying",
    ]


@pytest.mark.parametrize("vector", VECTORS, ids=_name)
def test_checked_forward_answers_the_shared_cases(vector):
    checked = checked_forward(
        _rows(vector), vector["atm_strike"], vector["underlying_ltp"], vector["years_to_expiry"]
    )

    if vector["forward"] is None:
        assert checked is None
    else:
        assert checked is not None
        assert checked.price == pytest.approx(vector["forward"])
        assert checked.source == vector["source"]


@pytest.mark.parametrize("vector", VECTORS, ids=_name)
def test_a_chain_is_priced_off_the_checked_forward_and_says_where_it_came_from(vector):
    expected = vector["underlying_ltp"] if vector["forward"] is None else vector["forward"]

    forward, source = _checked_forward_from_chain(
        _rows(vector),
        vector["atm_strike"],
        vector["underlying_ltp"],
        _expiry_in(vector["years_to_expiry"]),
    )

    assert forward == pytest.approx(expected)
    assert source == vector["source"]


def test_a_chain_with_no_rows_is_priced_off_the_underlying():
    assert _checked_forward_from_chain([], 24000.0, 24000.0) == (24000.0, "underlying")


def test_with_no_expiry_given_no_carry_is_allowed():
    """A year out 25320 over 24000 is carry; with no expiry to go by it is 5.5% unexplained."""
    vector = BY_NAME["a year of carry on a lone ATM pair is not an error"]

    assert _checked_forward_from_chain(_rows(vector), 24000.0, 24000.0) == (
        25320.0,
        "atm_pair_unconfirmed",
    )
    assert _checked_forward_from_chain(_rows(vector), 24000.0, 24000.0, _expiry_in(1.0)) == (
        25320.0,
        "atm_pair",
    )


def test_the_forward_alone_is_there_for_callers_with_no_use_for_its_source():
    vector = BY_NAME["a bad ATM pair is outvoted by the strikes around it"]

    assert _forward_from_chain(_rows(vector), 9250.0, 9237.0) == 9125.0
    assert _forward_from_chain(_rows(vector), 9250.0, 9237.0, _expiry_in(0.05)) == 9125.0


def test_the_forward_alone_is_judged_by_the_expiry_it_is_given():
    """Three stale strikes on 24687 around an ATM pair on 25320: carry a year out, outvoted with no expiry."""
    vector = BY_NAME["stale strikes do not outvote an ATM pair a year of carry explains"]

    assert (
        _forward_from_chain(_rows(vector), 24000.0, 24000.0, expiry_dt=_expiry_in(1.0)) == 25320.0
    )
    assert _forward_from_chain(_rows(vector), 24000.0, 24000.0) == 24687.0


def _lone_pair(forward: float) -> list[dict[str, Any]]:
    return [{"strike": 20000.0, "ce": {"ltp": forward - 20000.0 + 2000.0}, "pe": {"ltp": 2000.0}}]


@pytest.mark.parametrize(
    ("years", "forward", "source"),
    [
        # 2% of 20000 is 400 points either side, and half a year of carry at
        # 10% is 1000 more above the underlying, none below it.
        (0.0, 20390.0, "atm_pair"),
        (0.0, 19610.0, "atm_pair"),
        (0.0, 20410.0, "atm_pair_unconfirmed"),
        (0.0, 19590.0, "atm_pair_unconfirmed"),
        (0.5, 21390.0, "atm_pair"),
        (0.5, 21410.0, "atm_pair_unconfirmed"),
        (0.5, 19610.0, "atm_pair"),
        (0.5, 19590.0, "atm_pair_unconfirmed"),
        (0.5, 18610.0, "atm_pair_unconfirmed"),
        # A time left below zero allows no carry, and takes nothing off the 2%.
        (-1.0, 20390.0, "atm_pair"),
        (-1.0, 19610.0, "atm_pair"),
    ],
)
def test_the_underlying_vouches_for_2_percent_either_side_and_for_carry_above_it_only(
    years, forward, source
):
    checked = checked_forward(_lone_pair(forward), 20000.0, 20000.0, years)

    assert checked == (forward, source)


@pytest.mark.parametrize(
    ("neighbour", "source"),
    [
        # The ATM pair says 21000, 5% over the underlying. 2% of 21000 is 420 points.
        (20590.0, "atm_pair"),
        (21410.0, "atm_pair"),
        (20570.0, "atm_pair_unconfirmed"),
        (21430.0, "atm_pair_unconfirmed"),
    ],
)
def test_a_strike_within_2_percent_of_the_atm_forward_agrees_with_it(neighbour, source):
    rows = [
        *_lone_pair(21000.0),
        {"strike": 20100.0, "ce": {"ltp": neighbour - 20100.0 + 300.0}, "pe": {"ltp": 300.0}},
    ]

    checked = checked_forward(rows, 20000.0, 20000.0)

    assert checked == (21000.0, source)


@pytest.mark.parametrize(
    ("second", "forward", "source"),
    [
        # Two strikes vote against an ATM pair on 21000. The lower says 20000,
        # and 2% of that is 400 points: a second within it makes a majority
        # of the three priced pairs, one outside it does not.
        (20390.0, 20195.0, "strikes_around_atm"),
        (20410.0, 21000.0, "atm_pair_unconfirmed"),
    ],
)
def test_strikes_outvote_the_atm_pair_only_when_within_2_percent_of_each_other(
    second, forward, source
):
    rows = [
        {"strike": 19900.0, "ce": {"ltp": 400.0}, "pe": {"ltp": 300.0}},
        *_lone_pair(21000.0),
        {"strike": 20100.0, "ce": {"ltp": second - 20100.0 + 300.0}, "pe": {"ltp": 300.0}},
    ]

    checked = checked_forward(rows, 20000.0, 20000.0)

    assert checked == (forward, source)


def _unpriced_atm_between(lower: float, upper: float) -> list[dict[str, Any]]:
    return [
        {"strike": 19900.0, "ce": {"ltp": lower - 19900.0 + 1000.0}, "pe": {"ltp": 1000.0}},
        {"strike": 20000.0, "ce": {"ltp": 250.0}, "pe": {"ltp": 0}},
        {"strike": 20100.0, "ce": {"ltp": upper - 20100.0 + 1000.0}, "pe": {"ltp": 1000.0}},
    ]


def test_strikes_stand_in_for_an_unpriced_atm_pair_only_when_within_2_percent_of_each_other():
    """The lower strike says 20000, and 2% of that is 400 points."""
    assert checked_forward(_unpriced_atm_between(20000.0, 20390.0), 20000.0, 20000.0) == (
        20195.0,
        "strikes_around_atm",
    )
    assert checked_forward(_unpriced_atm_between(20000.0, 20410.0), 20000.0, 20000.0) is None


@pytest.mark.parametrize(
    ("years", "both_say", "stands_in"),
    [
        (0.0, 20390.0, True),
        (0.0, 19610.0, True),
        (0.0, 20410.0, False),
        (0.0, 19590.0, False),
        (0.5, 21390.0, True),
        (0.5, 21410.0, False),
        (0.5, 19610.0, True),
        (0.5, 19590.0, False),
        (-1.0, 20390.0, True),
        (-1.0, 19610.0, True),
    ],
)
def test_strikes_standing_in_for_an_unpriced_atm_pair_are_held_to_the_underlying_as_an_atm_pair_is(
    years, both_say, stands_in
):
    """Two strikes that agree may both be old: 2% of 20000 either side, carry above it only."""
    checked = checked_forward(_unpriced_atm_between(both_say, both_say), 20000.0, 20000.0, years)

    assert checked == ((both_say, "strikes_around_atm") if stands_in else None)


def test_the_allowance_is_measured_from_the_underlying_not_from_the_atm_strike():
    """19750 is 1.25% under the ATM strike of 20000 and 2.7% under an underlying of 20300."""
    assert checked_forward(_lone_pair(19750.0), 20000.0, 20300.0) == (
        19750.0,
        "atm_pair_unconfirmed",
    )
    assert checked_forward(_unpriced_atm_between(19750.0, 19750.0), 20000.0, 20300.0) is None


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
    expiry = datetime.now(IST) + timedelta(days=days)

    _attach_chain_greeks(
        chain, expiry, _forward_from_chain(chain, 24000.0, 24000.0, expiry), None, "NFO", False
    )

    others = [row for row in chain if row["strike"] != 24000.0]
    assert len(others) == 4
    for row in others:
        assert row["ce"]["implied_volatility"] == pytest.approx(15.0, abs=0.05)
        assert row["pe"]["implied_volatility"] == pytest.approx(15.0, abs=0.05)


def _option_chain(
    monkeypatch: pytest.MonkeyPatch, vector: dict[str, Any], expiry: str = "28OCT25", **asked: Any
):
    """get_option_chain over one shared case, with the symbol master and the broker faked."""
    ltps = {}
    for strike, call, put in vector["pairs"]:
        ltps[f"NIFTY{expiry}{int(strike)}CE"] = call
        ltps[f"NIFTY{expiry}{int(strike)}PE"] = put

    def chain_symbols(base, expiry, strikes_with_labels, exchange):
        leg = {"exists": True, "label": "", "lotsize": 75, "tick_size": 0.05}
        return [
            {
                "strike": item["strike"],
                "ce": {**leg, "symbol": f"{base}{expiry}{int(item['strike'])}CE"},
                "pe": {**leg, "symbol": f"{base}{expiry}{int(item['strike'])}PE"},
            }
            for item in strikes_with_labels
        ]

    def multiquotes(symbols, api_key):
        results = [
            {"symbol": item["symbol"], "data": {"ltp": ltps[item["symbol"]]}} for item in symbols
        ]
        return True, {"status": "success", "results": results}, 200

    underlying = {"data": {"ltp": vector["underlying_ltp"], "prev_close": 0}}
    monkeypatch.setattr(option_chain_service, "get_quotes", lambda **_: (True, underlying, 200))
    monkeypatch.setattr(
        option_chain_service,
        "get_available_strikes",
        lambda *_: [float(strike) for strike, _call, _put in vector["pairs"]],
    )
    monkeypatch.setattr(option_chain_service, "get_option_symbols_for_chain", chain_symbols)
    monkeypatch.setattr(
        option_chain_service, "get_auth_token_broker", lambda *_, **__: (None, None, None)
    )
    monkeypatch.setattr(option_chain_service, "get_multiquotes", multiquotes)
    return option_chain_service.get_option_chain("NIFTY", "NSE_INDEX", expiry, 2, "key", **asked)


def test_the_option_chain_response_says_which_forward_it_priced_off(monkeypatch):
    vector = BY_NAME["two strikes that agree are enough to outvote the ATM pair"]

    ok, body, status = _option_chain(monkeypatch, vector, with_greeks=True)

    assert (ok, status) == (True, 200)
    assert body["atm_strike"] == 24000.0
    assert body["forward_price"] == 24030.0
    assert body["forward_source"] == "strikes_around_atm"


def test_the_option_chain_judges_carry_by_its_own_expiry(monkeypatch):
    """25320 over a spot of 24000 is a year of carry on an expiry a year out, so it is confirmed."""
    vector = BY_NAME["a year of carry on a lone ATM pair is not an error"]
    a_year_out = _expiry_in(1.0).strftime("%d%b%y").upper()

    ok, body, _status = _option_chain(monkeypatch, vector, expiry=a_year_out, with_greeks=True)

    assert ok
    assert body["forward_price"] == 25320.0
    assert body["forward_source"] == "atm_pair"


def test_an_expired_chain_allows_no_carry(monkeypatch):
    vector = BY_NAME["a year of carry on a lone ATM pair is not an error"]

    ok, body, _status = _option_chain(monkeypatch, vector, with_greeks=True)

    assert ok
    assert body["forward_price"] == 25320.0
    assert body["forward_source"] == "atm_pair_unconfirmed"


def test_the_option_chain_response_names_no_forward_source_without_greeks(monkeypatch):
    vector = BY_NAME["two strikes that agree are enough to outvote the ATM pair"]

    ok, body, _status = _option_chain(monkeypatch, vector)

    assert ok
    assert body["forward_price"] is None
    assert body["forward_source"] is None
