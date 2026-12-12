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

from services import quotes_service
from services import synthetic_future_service as sfs
from services.option_greeks_service import (
    _resolve_forward_price,
    get_multi_option_greeks,
    get_option_greeks,
)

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
        assert body["underlying_ltp"] == vector["underlying_ltp"]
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


def test_an_unpriced_atm_leg_asks_the_two_strikes_either_side(monkeypatch):
    """On main this returned 24000 + 0 - 190 = 23810; 23950 and 24050 both say 24030."""
    market = _market(monkeypatch, "two strikes that agree stand in for an unpriced ATM pair")

    ok, body, status = _synthetic_future()

    assert (ok, status) == (True, 200)
    assert body["synthetic_future_price"] == 24030.0
    assert body["forward_source"] == "strikes_around_atm"
    assert sorted(market.quoted[1]) == sorted(
        _symbol(strike, kind) for strike in (23950, 24050) for kind in ("CE", "PE")
    )


def test_an_unpriced_atm_leg_the_strikes_cannot_stand_in_for_is_refused(monkeypatch):
    """Never 24000 + 0 - 190: the refusal carries the underlying the ATM strike was found from."""
    market = _market(
        monkeypatch, "strikes that disagree beside an unpriced ATM pair give no forward"
    )

    ok, body, status = _synthetic_future()

    assert (ok, status) == (False, 404)
    assert "no traded price" in body["message"]
    assert body["underlying_ltp"] == 24000.0
    assert len(market.quoted) == 2


def test_failed_quotes_around_the_atm_strike_leave_the_atm_pair_standing(monkeypatch):
    """9250 plus 90 less 478.5: a failed read of the strikes around is no evidence against it."""
    market = _market(monkeypatch, "a bad ATM pair is outvoted by the strikes around it")
    market.failing_from_call = 2

    ok, body, status = _synthetic_future()

    assert (ok, status) == (True, 200)
    assert body["synthetic_future_price"] == 8861.5
    assert body["forward_source"] == "atm_pair_unconfirmed"
    assert len(market.quoted) == 2


def test_greeks_get_the_checked_forward_then_the_underlying_the_atm_strike_was_found_from(
    monkeypatch,
):
    expiry = datetime(2026, 12, 30, 15, 30)

    _market(monkeypatch, "a bad ATM pair is outvoted by the strikes around it")
    assert _resolve_forward_price(UNDERLYING, "NFO", "NSE_INDEX", expiry, "key") == 9125.0

    _market(monkeypatch, "two strikes that agree stand in for an unpriced ATM pair")
    assert _resolve_forward_price(UNDERLYING, "NFO", "NSE_INDEX", expiry, "key") == 24030.0

    _market(monkeypatch, "an unpriced ATM pair with nothing around it gives no forward")
    assert _resolve_forward_price(UNDERLYING, "NFO", "NSE_INDEX", expiry, "key") == 24000.0


def test_greeks_get_no_forward_when_the_option_quotes_fail(monkeypatch):
    market = _market(monkeypatch, "a bad ATM pair is outvoted by the strikes around it")
    market.failing_from_call = 1

    forward = _resolve_forward_price(UNDERLYING, "NFO", "NSE_INDEX", datetime(2026, 12, 30), "key")

    assert forward is None


class NoSpotMarket:
    """An exchange that lists a product's futures and options but no spot, as MCX and CDS do."""

    def __init__(
        self, base: str, exchange: str, near_future_ltp: float, pairs: list[list[float]]
    ) -> None:
        expiry = datetime.now(ZoneInfo("Asia/Kolkata")) + timedelta(days=29)
        self.base = base
        self.exchange = exchange
        self.expiry = expiry.strftime("%d%b%y").upper()
        self.near_future_ltp = near_future_ltp
        self.strikes = [strike for strike, _call, _put in pairs]
        self.ltps: dict[str, float] = {}
        for strike, call, put in pairs:
            self.ltps[self.symbol(strike, "CE")] = call
            self.ltps[self.symbol(strike, "PE")] = put
        self.spot_quotes_asked: list[str] = []

    def symbol(self, strike: float, kind: str) -> str:
        return f"{self.base}{self.expiry}{strike:g}{kind}"

    def option_symbol(self, **asked: Any) -> tuple[bool, dict[str, Any], int]:
        atm = min(self.strikes, key=lambda strike: abs(strike - self.near_future_ltp))
        return (
            True,
            {
                "symbol": self.symbol(atm, asked["option_type"]),
                "exchange": self.exchange,
                "underlying_ltp": self.near_future_ltp,
            },
            200,
        )

    def multiquotes(
        self, symbols: list[dict[str, str]], api_key: str
    ) -> tuple[bool, dict[str, Any], int]:
        results = [
            {
                "symbol": item["symbol"],
                "exchange": item["exchange"],
                "data": {"ltp": self.ltps[item["symbol"]]},
            }
            for item in symbols
        ]
        return True, {"status": "success", "results": results}, 200

    def quotes(self, symbol: str, exchange: str, api_key: str) -> tuple[bool, dict[str, Any], int]:
        if symbol not in self.ltps:
            self.spot_quotes_asked.append(symbol)
            return False, {"status": "error", "message": f"Symbol {symbol} not found"}, 404
        return True, {"status": "success", "data": {"ltp": self.ltps[symbol]}}, 200

    def serve(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(sfs, "get_option_symbol", self.option_symbol)
        monkeypatch.setattr(sfs, "get_available_strikes", lambda *_: list(self.strikes))
        monkeypatch.setattr(sfs, "get_multiquotes", self.multiquotes)
        monkeypatch.setattr(quotes_service, "get_quotes", self.quotes)
        monkeypatch.setattr(quotes_service, "get_multiquotes", self.multiquotes)


# The ATM put has not traded (LTP 0). On each exchange the option month trades
# under the near-month future the ATM strike is found from, by less than 2%:
# CRUDEOIL at 9399 beside 9522, USDINR at 84.6 beside 85.03.
NO_SPOT_CASES = {
    "MCX": ("CRUDEOIL", 9522.0, 9399.0, [9450.0, 300.0, 351.0], [9500.0, 271.5, 0.0], 9550.0),
    "CDS": ("USDINR", 85.03, 84.6, [84.5, 0.62, 0.52], [85.0, 0.36, 0.0], 85.5),
}


def _no_spot_market(exchange: str, strikes_around_priced: bool) -> tuple[NoSpotMarket, str]:
    base, near_future, forward, lower, atm, upper_strike = NO_SPOT_CASES[exchange]
    upper_put = round(upper_strike + lower[1] / 2 - forward, 4)
    upper = [upper_strike, lower[1] / 2, upper_put]
    if not strikes_around_priced:
        lower, upper = [lower[0], 0.0, lower[2]], [upper_strike, 0.0, upper_put]
    market = NoSpotMarket(base, exchange, near_future, [lower, atm, upper])
    return market, market.symbol(atm[0], "CE")


@pytest.mark.parametrize("exchange", ["MCX", "CDS"])
def test_greeks_with_an_unpriced_atm_leg_are_priced_off_the_strikes_around_it(
    monkeypatch, exchange
):
    market, atm_call = _no_spot_market(exchange, strikes_around_priced=True)
    market.serve(monkeypatch)

    ok, body, status = get_option_greeks(atm_call, exchange, api_key="key")

    assert (ok, status) == (True, 200), body
    assert body["spot_price"] == pytest.approx(NO_SPOT_CASES[exchange][2])
    assert market.spot_quotes_asked == []


@pytest.mark.parametrize("exchange", ["MCX", "CDS"])
def test_greeks_with_no_forward_from_the_options_use_the_near_future_not_a_bare_symbol(
    monkeypatch, exchange
):
    """Neither exchange lists the bare product, so a spot quote for it can only fail."""
    market, atm_call = _no_spot_market(exchange, strikes_around_priced=False)
    market.serve(monkeypatch)

    ok, body, status = get_option_greeks(atm_call, exchange, api_key="key")

    assert (ok, status) == (True, 200), body
    assert body["spot_price"] == pytest.approx(NO_SPOT_CASES[exchange][1])
    assert market.spot_quotes_asked == []


def test_greeks_do_not_take_strikes_the_near_future_does_not_vouch_for(monkeypatch):
    """CRUDEOIL strikes that agree on 9299, 2.3% under the future at 9522, may both be old prices."""
    market = NoSpotMarket(
        "CRUDEOIL",
        "MCX",
        9522.0,
        [[9450.0, 300.0, 451.0], [9500.0, 271.5, 0.0], [9550.0, 249.0, 500.0]],
    )
    market.serve(monkeypatch)

    ok, body, status = get_option_greeks(market.symbol(9500.0, "CE"), "MCX", api_key="key")

    assert (ok, status) == (True, 200), body
    assert body["spot_price"] == pytest.approx(9522.0)
    assert market.spot_quotes_asked == []


@pytest.mark.parametrize(
    ("strikes_around_priced", "forward_at"), [(True, 2), (False, 1)], ids=["strikes", "future"]
)
@pytest.mark.parametrize("exchange", ["MCX", "CDS"])
def test_multi_leg_greeks_with_an_unpriced_atm_leg_still_answer(
    monkeypatch, exchange, strikes_around_priced, forward_at
):
    market, atm_call = _no_spot_market(exchange, strikes_around_priced)
    market.serve(monkeypatch)

    ok, body, status = get_multi_option_greeks(
        [{"symbol": atm_call, "exchange": exchange}], api_key="key"
    )

    assert (ok, status) == (True, 200), body
    assert body["summary"] == {"total": 1, "success": 1, "failed": 0}
    assert body["data"][0]["spot_price"] == pytest.approx(NO_SPOT_CASES[exchange][forward_at])


def test_the_carry_allowance_runs_to_the_expiry_named():
    a_year_out = datetime.now(ZoneInfo("Asia/Kolkata")) + timedelta(days=365)

    years = sfs._years_to_expiry(a_year_out.strftime("%d%b%y").upper(), "NFO")

    assert years == pytest.approx(1.0, abs=2 / 365)
    assert sfs._years_to_expiry("not a date", "NFO") == 0.0
