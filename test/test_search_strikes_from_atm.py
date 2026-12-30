"""Symbol Search: "N strikes from ATM" (issue #2977).

The filter keeps the listed strikes closest to each underlying's live price.
The price comes from one batched quote of every underlying in the results, and
the narrowing itself is checked here against a fixed quote snapshot, so no
broker is needed.
"""

import pytest

from blueprints.search import (
    MAX_STRIKES_FROM_ATM,
    _parse_strikes_from_atm,
    keep_nearest_strikes,
    nearest_strikes,
    option_groups,
    quote_targets,
)


def option(symbol, strike, exchange="NFO", **extra):
    """A row in the shape /search/api/search returns (no `underlying` key)."""
    row = {
        "symbol": symbol,
        "brsymbol": symbol,
        "name": symbol,
        "exchange": exchange,
        "brexchange": exchange,
        "token": "1",
        "expiry": "27-NOV-26",
        "strike": float(strike),
        "lotsize": 75,
        "contract_value": None,
        "instrumenttype": symbol[-2:],
        "freeze_qty": 1800,
    }
    row.update(extra)
    return row


NIFTY_STRIKES = [23000, 23200, 23400, 23500, 23600, 23800, 24000]
BANKNIFTY_STRIKES = [48000, 49000, 50000, 51000, 52000]


def chain(underlying, strikes):
    return [
        option(f"{underlying}27NOV26{strike}{kind}", strike)
        for strike in strikes
        for kind in ("CE", "PE")
    ]


class TestParseStrikes:
    @pytest.mark.parametrize("value,expected", [("20", 20), (" 3 ", 3), (None, None), ("", None)])
    def test_a_count_is_read(self, value, expected):
        assert _parse_strikes_from_atm(value) == expected

    @pytest.mark.parametrize("value", ["0", "-5", "many", "2.5"])
    def test_what_is_not_a_count_asks_for_no_narrowing(self, value):
        assert _parse_strikes_from_atm(value) is None

    def test_a_huge_count_is_capped(self):
        """One query must not turn into the whole chain with the filter showing."""
        assert _parse_strikes_from_atm("100000") == MAX_STRIKES_FROM_ATM


class TestNearestStrikes:
    def test_the_count_nearest_are_taken(self):
        assert nearest_strikes(NIFTY_STRIKES, 23587.5, 2) == [23500, 23600]

    def test_a_tie_takes_the_lower_strike(self):
        assert nearest_strikes([100, 110, 120], 110, 2) == [100, 110]

    def test_an_exact_hit_is_first(self):
        assert nearest_strikes([100, 110, 120], 110, 1) == [110]

    def test_duplicates_are_one_strike(self):
        assert nearest_strikes([110, 110, 100], 110, 2) == [100, 110]


class TestKeepNearestStrikes:
    def test_each_underlying_gets_its_own_window(self):
        rows = chain("NIFTY", NIFTY_STRIKES) + chain("BANKNIFTY", BANKNIFTY_STRIKES)
        prices = {("NIFTY", "NSE_INDEX"): 23587.5, ("BANKNIFTY", "NSE_INDEX"): 50100.0}

        kept = keep_nearest_strikes(rows, prices, 2)

        assert {row["strike"] for row in kept if row["symbol"].startswith("NIFTY")} == {
            23500.0,
            23600.0,
        }
        assert {row["strike"] for row in kept if row["symbol"].startswith("BANKNIFTY")} == {
            50000.0,
            51000.0,
        }
        # Both legs of each kept strike survive: calls and puts.
        assert len(kept) == 8

    def test_no_count_leaves_the_results_alone(self):
        rows = chain("NIFTY", NIFTY_STRIKES)
        assert keep_nearest_strikes(rows, {}, 0) == rows

    def test_an_underlying_without_a_price_keeps_its_rows(self):
        """A quote that could not be read must not empty the page."""
        rows = chain("NIFTY", NIFTY_STRIKES) + chain("BANKNIFTY", BANKNIFTY_STRIKES)
        kept = keep_nearest_strikes(rows, {("NIFTY", "NSE_INDEX"): 23587.5}, 2)

        banknifty = [row for row in kept if row["symbol"].startswith("BANKNIFTY")]
        assert len(banknifty) == len(BANKNIFTY_STRIKES) * 2
        assert len(kept) == 4 + len(BANKNIFTY_STRIKES) * 2

    def test_rows_without_a_strike_survive(self):
        rows = chain("NIFTY", NIFTY_STRIKES) + [
            option("NIFTY27NOV26FUT", 0, instrumenttype="FUT") | {"strike": None}
        ]
        kept = keep_nearest_strikes(rows, {("NIFTY", "NSE_INDEX"): 23587.5}, 1)

        assert any(row["symbol"] == "NIFTY27NOV26FUT" for row in kept)

    def test_a_third_far_strike_is_dropped(self):
        rows = chain("NIFTY", NIFTY_STRIKES)
        kept = keep_nearest_strikes(rows, {("NIFTY", "NSE_INDEX"): 23587.5}, 1)
        assert {row["strike"] for row in kept} == {23600.0}


class TestQuoteTargets:
    def test_an_index_is_quoted_from_the_index(self):
        rows = chain("NIFTY", [23600])
        assert quote_targets(rows) == {("NFO", "NIFTY"): ("NIFTY", "NSE_INDEX")}

    def test_a_stock_is_quoted_from_the_cash_market(self):
        rows = chain("RELIANCE", [1400])
        assert quote_targets(rows) == {("NFO", "RELIANCE"): ("RELIANCE", "NSE")}

    def test_the_future_in_the_results_is_the_reference(self):
        """On a venue with no tradable spot the option is priced off its future."""
        rows = [option("CRUDEOIL19DEC26FUT", 0, exchange="MCX")] + [
            option("CRUDEOIL19DEC265000CE", 5000, exchange="MCX")
        ]
        assert quote_targets(rows) == {("MCX", "CRUDEOIL"): ("CRUDEOIL19DEC26FUT", "MCX")}


class TestOptionGroups:
    def test_a_future_is_not_part_of_a_chain(self):
        rows = chain("NIFTY", [23600]) + [option("NIFTY27NOV26FUT", 0) | {"strike": None}]
        groups = option_groups(rows)
        assert set(groups) == {("NFO", "NIFTY")}
        assert len(groups[("NFO", "NIFTY")]) == 2
