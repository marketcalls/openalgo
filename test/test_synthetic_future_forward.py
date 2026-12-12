"""
The synthetic future, checked the way the option chain's forward is.

The option symbol lookup and the quote service are replaced by a fake market
built from the shared cases in ``test/fixtures/parity_forward/vectors.json``.
"""

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from services import synthetic_future_service as sfs
from services.option_greeks_service import _resolve_forward_price

VECTORS = json.loads(
    (Path(__file__).parent / "fixtures" / "parity_forward" / "vectors.json").read_text(
        encoding="utf-8"
    )
)["vectors"]
BY_NAME = {vector["name"]: vector for vector in VECTORS}
UNDERLYING = "NIFTY"
EXPIRY = "30DEC26"


def _symbol(strike: float, kind: str) -> str:
    return f"{UNDERLYING}{EXPIRY}{int(strike)}{kind}"


def _lists_its_atm_strike(vector: dict[str, Any]) -> bool:
    return any(strike == vector["atm_strike"] for strike, _call, _put in vector["pairs"])


class Market:
    """One expiry's strikes and prices, with every quote request recorded."""

    def __init__(self, vector: dict[str, Any]):
        self.atm_strike = float(vector["atm_strike"])
        self.underlying_ltp = float(vector["underlying_ltp"])
        self.strikes = [float(strike) for strike, _call, _put in vector["pairs"]]
        self.ltps: dict[str, float] = {}
        for strike, call, put in vector["pairs"]:
            self.ltps[_symbol(strike, "CE")] = call
            self.ltps[_symbol(strike, "PE")] = put
        self.quoted: list[list[str]] = []
        self.failing_from_call: int | None = None

    def option_symbol(self, **asked: Any) -> tuple[bool, dict[str, Any], int]:
        assert asked["offset"] == "ATM"
        return (
            True,
            {
                "symbol": _symbol(self.atm_strike, asked["option_type"]),
                "exchange": "NFO",
                "underlying_ltp": self.underlying_ltp,
            },
            200,
        )

    def available_strikes(self, base_symbol: str, expiry_date: str, *_rest: Any) -> list[float]:
        assert (base_symbol, expiry_date) == (UNDERLYING, EXPIRY)
        return list(self.strikes)

    def multiquotes(
        self, symbols: list[dict[str, str]], api_key: str
    ) -> tuple[bool, dict[str, Any], int]:
        self.quoted.append([item["symbol"] for item in symbols])
        if self.failing_from_call is not None and len(self.quoted) >= self.failing_from_call:
            return False, {"status": "error", "message": "The broker is busy."}, 429
        results = [
            {
                "symbol": item["symbol"],
                "exchange": item["exchange"],
                "data": {"ltp": self.ltps[item["symbol"]]},
            }
            for item in symbols
        ]
        return True, {"status": "success", "results": results}, 200


def _market(monkeypatch: pytest.MonkeyPatch, name: str) -> Market:
    vector = BY_NAME[name]
    market = Market(vector)
    monkeypatch.setattr(sfs, "get_option_symbol", market.option_symbol)
    monkeypatch.setattr(sfs, "get_available_strikes", market.available_strikes)
    monkeypatch.setattr(sfs, "get_multiquotes", market.multiquotes)
    monkeypatch.setattr(sfs, "_years_to_expiry", lambda *_: vector["years_to_expiry"])
    return market


def _synthetic_future() -> tuple[bool, dict[str, Any], int]:
    return sfs.calculate_synthetic_future(UNDERLYING, "NSE_INDEX", EXPIRY, "key")


@pytest.mark.parametrize(
    "name", sorted(name for name, vector in BY_NAME.items() if _lists_its_atm_strike(vector))
)
def test_the_synthetic_future_answers_the_shared_cases(monkeypatch, name):
    _market(monkeypatch, name)
    vector = BY_NAME[name]

    ok, body, status = _synthetic_future()

    if vector["forward"] is None:
        assert (ok, status, body["status"]) == (False, 404, "error")
        assert "synthetic_future_price" not in body
    else:
        assert (ok, status) == (True, 200)
        assert body["synthetic_future_price"] == pytest.approx(vector["forward"])
        assert body["forward_source"] == vector["source"]


def test_a_pair_that_agrees_with_the_underlying_costs_no_extra_quotes(monkeypatch):
    """24000 plus 226.5 less 190: the number the service has always returned, from two quotes."""
    market = _market(
        monkeypatch, "an agreeing ATM pair stays the forward, not the median around it"
    )

    ok, body, _status = _synthetic_future()

    assert ok
    assert body["synthetic_future_price"] == 24036.5
    assert body["atm_strike"] == 24000.0
    assert body["forward_source"] == "atm_pair"
    assert market.quoted == [["NIFTY30DEC2624000CE", "NIFTY30DEC2624000PE"]]


def test_a_pair_away_from_the_underlying_asks_the_two_strikes_either_side(monkeypatch):
    market = _market(monkeypatch, "strikes beyond two either side have no vote")

    ok, body, _status = _synthetic_future()

    assert ok
    assert body["synthetic_future_price"] == 24030.0
    assert body["forward_source"] == "strikes_around_atm"
    assert len(market.quoted) == 2
    assert sorted(market.quoted[1]) == sorted(
        _symbol(strike, kind) for strike in (23900, 23950, 24050, 24100) for kind in ("CE", "PE")
    )


def test_a_pair_nothing_can_judge_is_returned_as_before_and_marked_unconfirmed(monkeypatch):
    """24000 plus 1100 less 140, with one strike beside it saying otherwise: still 24960."""
    _market(monkeypatch, "one strike cannot outvote the ATM pair")

    ok, body, status = _synthetic_future()

    assert (ok, status) == (True, 200)
    assert body["synthetic_future_price"] == 24960.0
    assert body["forward_source"] == "atm_pair_unconfirmed"


def test_an_unpriced_atm_leg_is_refused_not_read_as_a_price_of_zero(monkeypatch):
    """On main this returned 24000 + 0 - 190 = 23810 as the synthetic future."""
    market = _market(monkeypatch, "an unpriced ATM pair gives no forward")

    ok, body, status = _synthetic_future()

    assert (ok, status) == (False, 404)
    assert "no traded price" in body["message"]
    assert len(market.quoted) == 1


def test_failed_quotes_around_the_atm_strike_leave_the_atm_pair_standing(monkeypatch):
    """9250 plus 90 less 478.5: a failed read of the strikes around is no evidence against it."""
    market = _market(monkeypatch, "a bad ATM pair is outvoted by the strikes around it")
    market.failing_from_call = 2

    ok, body, status = _synthetic_future()

    assert (ok, status) == (True, 200)
    assert body["synthetic_future_price"] == 8861.5
    assert body["forward_source"] == "atm_pair_unconfirmed"
    assert len(market.quoted) == 2


def test_greeks_get_the_checked_forward_and_fall_back_to_spot_without_one(monkeypatch):
    expiry = datetime(2026, 12, 30, 15, 30)

    _market(monkeypatch, "a bad ATM pair is outvoted by the strikes around it")
    assert _resolve_forward_price(UNDERLYING, "NFO", "NSE_INDEX", expiry, "key") == 9125.0

    _market(monkeypatch, "an unpriced ATM pair gives no forward")
    assert _resolve_forward_price(UNDERLYING, "NFO", "NSE_INDEX", expiry, "key") is None


def test_the_carry_allowance_runs_to_the_expiry_named():
    a_year_out = datetime.now(ZoneInfo("Asia/Kolkata")) + timedelta(days=365)

    years = sfs._years_to_expiry(a_year_out.strftime("%d%b%y").upper(), "NFO")

    assert years == pytest.approx(1.0, abs=2 / 365)
    assert sfs._years_to_expiry("not a date", "NFO") == 0.0
