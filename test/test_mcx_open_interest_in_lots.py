"""MCX open interest is counted in lots, and a lot holds its contract's price units.

NSE and BSE publish option open interest in units; MCX publishes it in lots
(the bhavcopy column is "OI (Lots)"). A rupee figure built on MCX open interest
therefore needs the units one lot holds in the unit its price is quoted in, and
that is not always the lot size: a GOLDM lot is 100 g quoted per 10 g.

Every expected rupee figure below is worked out from the physical contract
(lots x grams, barrels or kilograms per lot x rupees per gram, barrel or
kilogram), never from the table the code reads.
"""

import logging
import time
from datetime import date, datetime
from math import erf, exp, log, pi, sqrt
from typing import Any

import pytest

import broker.rupeezy.mapping.exchange as rupeezy_exchange
import broker.zerodha.mapping.mcx_contract_size as zerodha_mcx
import services.gamma_density_service as gamma_density
import services.oi_tracker_service as oi_tracker
import services.oi_units as oi_units_module
import services.strike_profile_service as strike_profile
from services.oi_units import oi_unit, oi_units, units_per_oi
from utils import mcx_contracts
from utils.mcx_contracts import price_units_per_lot

CRORE = 1e7
A_WEEK = 7 / 365
# Exchanges whose open interest unit has not been established.
UNPROVEN = pytest.mark.parametrize("exchange", ["CDS", "BCD", "NCDEX", "CRYPTO"])


# One option leg of each contract: (root, lot size in trading units, price per
# quotation unit, trading units per lot, rupees per trading unit).
CONTRACTS = [
    pytest.param("GOLDM", 100, 130000.0, 100, 130000.0 / 10, id="GOLDM 100 g quoted per 10 g"),
    pytest.param("GOLD", 1, 130000.0, 1000, 130000.0 / 10, id="GOLD 1 kg quoted per 10 g"),
    pytest.param("ZINC", 5, 280.0, 5000, 280.0, id="ZINC 5 MT quoted per kg"),
    pytest.param("CRUDEOIL", 100, 6500.0, 100, 6500.0, id="CRUDEOIL 100 bbl quoted per bbl"),
    pytest.param("SILVER", 30, 90000.0, 30, 90000.0, id="SILVER 30 kg quoted per kg"),
]


class TestPriceUnitsPerLot:
    @pytest.mark.parametrize(
        ("root", "expected"),
        [
            ("GOLDM", 10),
            ("GOLD", 100),
            ("GOLDPETAL", 1),
            ("ZINC", 5000),
            ("CRUDEOIL", 100),
            ("SILVER", 30),
            ("goldm", 10),
        ],
    )
    def test_a_lot_holds_its_contracts_price_units(self, root: str, expected: int) -> None:
        assert price_units_per_lot(root, None) == expected

    def test_a_revised_contract_is_read_at_its_own_expiry(self) -> None:
        assert price_units_per_lot("MCXBULLDEX", date(2026, 10, 28)) == 30
        assert price_units_per_lot("MCXBULLDEX", date(2026, 11, 27)) == 15

    def test_a_revised_contract_with_no_expiry_is_unknown(self) -> None:
        assert price_units_per_lot("MCXBULLDEX", None) is None

    def test_a_product_in_neither_table_is_unknown(self) -> None:
        assert price_units_per_lot("NEWMETAL", None) is None

    def test_no_revised_contract_has_a_quotation_multiplier_that_would_go_stale(self) -> None:
        revised = set(mcx_contracts.MCX_SIZE_REVISIONS)
        assert not revised & set(mcx_contracts.MCX_QUOTATION_MULTIPLIERS)

    def test_every_adapter_reads_the_one_table(self) -> None:
        shared = mcx_contracts.MCX_QUOTATION_MULTIPLIERS
        assert rupeezy_exchange.MCX_QUOTATION_MULTIPLIERS is shared
        assert zerodha_mcx.MCX_QUOTATION_MULTIPLIERS is shared


class TestOpenInterestInUnits:
    @pytest.mark.parametrize(
        ("root", "lot_size", "price", "units_per_lot", "rupees_per_unit"), CONTRACTS
    )
    def test_mcx_lots_value_the_contract_at_its_price(
        self, root: str, lot_size: int, price: float, units_per_lot: int, rupees_per_unit: float
    ) -> None:
        lots = 391
        rupees = lots * units_per_lot * rupees_per_unit
        units = oi_units(lots, "MCX", lot_size, underlying=root, expiry=None)
        assert units * price == pytest.approx(rupees)

    @pytest.mark.parametrize("exchange", ["NFO", "BFO", "NSE_INDEX", "BSE_INDEX", "nfo"])
    def test_nse_and_bse_open_interest_is_already_in_units(self, exchange: str) -> None:
        assert oi_units(600000, exchange, 75, underlying="NIFTY", expiry=None) == 600000
        assert oi_unit(exchange) == "units"

    def test_mcx_counts_lots(self) -> None:
        assert oi_unit("MCX") == "lots"

    @UNPROVEN
    def test_an_exchange_whose_unit_is_not_known_is_read_as_each_reader_says(
        self, exchange: str
    ) -> None:
        assert oi_unit(exchange) is None
        per_count = units_per_oi(
            exchange, 1000, underlying="USDINR", expiry=None, if_unit_unknown=1
        )
        assert per_count == 1
        assert oi_units(391, exchange, 1000, underlying="USDINR", expiry=None) == 391000

    def test_a_revised_contract_counts_its_own_expirys_lot(self) -> None:
        october = units_per_oi(
            "MCX", 30, underlying="MCXBULLDEX", expiry=date(2026, 10, 28), if_unit_unknown=1
        )
        november = units_per_oi(
            "MCX", 15, underlying="MCXBULLDEX", expiry=date(2026, 11, 27), if_unit_unknown=1
        )
        assert (october, november) == (30, 15)

    def test_a_product_missing_from_the_table_counts_its_lot_size_and_says_so(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        oi_units_module._warn_counted_by_lot_size.cache_clear()
        with caplog.at_level(logging.WARNING, logger="services.oi_units"):
            units = oi_units(391, "MCX", 7, underlying="NEWMETAL", expiry=None)
        assert units == 391 * 7
        assert any("NEWMETAL" in record.getMessage() for record in caplog.records)

    def test_a_revised_contract_with_no_expiry_counts_its_lot_size_and_says_why(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        oi_units_module._warn_counted_by_lot_size.cache_clear()
        with caplog.at_level(logging.WARNING, logger="services.oi_units"):
            units = oi_units(391, "MCX", 15, underlying="MCXBULLDEX", expiry=None)
        assert units == 391 * 15
        messages = [record.getMessage() for record in caplog.records]
        assert any("MCXBULLDEX changed its contract size" in message for message in messages)
        assert not any("not in the MCX contract table" in message for message in messages)


def _profile_chain(
    root: str, lot_size: int, price: float, *, gamma: float, delta: float
) -> dict[str, Any]:
    now = int(time.time())
    return {
        "status": "success",
        "underlying": root,
        "underlying_ltp": price,
        "forward_price": price,
        "expiry_date": "30DEC26",
        "expiry_ts": now + 3 * 86400,
        "server_ts": now,
        "chain": [
            {
                "strike": price,
                "ce": {
                    "symbol": f"{root}30DEC26{int(price)}CE",
                    "oi": 391,
                    "ltp": 10,
                    "lotsize": lot_size,
                    "gamma": gamma,
                    "delta": delta,
                    "implied_volatility": 15.0,
                },
                "pe": None,
            }
        ],
    }


class TestStrikeProfile:
    @pytest.mark.parametrize(
        ("root", "lot_size", "price", "units_per_lot", "rupees_per_unit"), CONTRACTS
    )
    def test_dex_is_the_delta_weighted_value_of_the_contracts(
        self,
        monkeypatch: pytest.MonkeyPatch,
        root: str,
        lot_size: int,
        price: float,
        units_per_lot: int,
        rupees_per_unit: float,
    ) -> None:
        chain = _profile_chain(root, lot_size, price, gamma=0.0, delta=0.5)
        monkeypatch.setattr(strike_profile, "get_option_chain", lambda **_: (True, chain, 200))

        ok, body, status = strike_profile.get_strike_profile(root, "MCX", ["30DEC26"], "key", None)

        assert (ok, status) == (True, 200), body
        notional = 391 * units_per_lot * rupees_per_unit
        cell = body["expiries"][0]["cells"][0]
        assert cell["ce_dex"] == pytest.approx(0.5 * notional / CRORE, abs=1e-4)
        assert cell["ce_oi"] == 391

    def test_gex_is_gamma_times_the_open_interest_in_price_units(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """391 GOLDM lots hold 3,910 units of 10 g, and a 1% move is Rs 1,300 on each unit."""
        gamma = 0.00002
        chain = _profile_chain("GOLDM", 100, 130000.0, gamma=gamma, delta=0.5)
        monkeypatch.setattr(strike_profile, "get_option_chain", lambda **_: (True, chain, 200))

        ok, body, _ = strike_profile.get_strike_profile("GOLDM", "MCX", ["30DEC26"], "key", None)

        assert ok, body
        delta_for_a_one_percent_move = gamma * 1300.0
        rupees = delta_for_a_one_percent_move * 3910 * 130000.0
        assert body["expiries"][0]["cells"][0]["ce_gex"] == pytest.approx(rupees / CRORE, abs=1e-4)


def _cdf(x: float) -> float:
    return 0.5 * (1 + erf(x / sqrt(2)))


def _d1(forward: float, strike: float, years: float, volatility: float) -> float:
    spread = volatility * sqrt(years)
    return (log(forward / strike) + 0.5 * spread * spread) / spread


def _call(forward: float, strike: float, years: float, volatility: float) -> float:
    d1 = _d1(forward, strike, years, volatility)
    return forward * _cdf(d1) - strike * _cdf(d1 - volatility * sqrt(years))


def _gamma(forward: float, strike: float, years: float, volatility: float) -> float:
    d1 = _d1(forward, strike, years, volatility)
    return exp(-0.5 * d1 * d1) / sqrt(2 * pi) / (forward * volatility * sqrt(years))


class TestGammaDensity:
    def test_density_counts_the_open_interest_in_price_units(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """CRUDEOIL at a flat 35 percent: 391 lots of 100 barrels are 39,100 barrels of gamma."""
        forward, volatility = 6500.0, 0.35
        strikes = (6400.0, 6500.0, 6600.0)
        rows = []
        for strike in strikes:
            call = _call(forward, strike, A_WEEK, volatility)
            rows.append(
                {
                    "strike": strike,
                    "ce": {"oi": 391, "ltp": call, "lotsize": 100},
                    "pe": {"oi": 0, "ltp": call - (forward - strike), "lotsize": 100},
                }
            )
        chain = {
            "status": "success",
            "underlying": "CRUDEOIL",
            "underlying_ltp": forward,
            "atm_strike": 6500.0,
            "chain": rows,
        }
        monkeypatch.setattr(gamma_density, "get_option_chain", lambda **_: (True, chain, 200))
        monkeypatch.setattr(gamma_density, "get_exchange_expiry_time", lambda *_, **__: (23, 30))
        monkeypatch.setattr(gamma_density, "calculate_time_to_expiry", lambda _: (A_WEEK, 7.0))
        monkeypatch.setattr(gamma_density, "_resolve_forward_price", lambda *_: forward)
        monkeypatch.setattr(gamma_density, "get_underlying_exchange", lambda *_: "MCX")

        ok, body, status = gamma_density.calculate_gamma_density(
            "CRUDEOIL", "MCX", "30DEC26", "key", interest_rate=0
        )

        assert (ok, status) == (True, 200), body
        for row in body["chain"]:
            gamma = _gamma(forward, row["strike"], A_WEEK, volatility)
            assert row["density_expiry"] == pytest.approx(gamma * 39100, rel=1e-3)


def _oi_chain(root: str, lot_size: int, rows: list[tuple[float, int, int]]) -> dict[str, Any]:
    return {
        "status": "success",
        "underlying": root,
        "underlying_ltp": rows[len(rows) // 2][0],
        "atm_strike": rows[len(rows) // 2][0],
        "expiry_date": "30DEC26",
        "chain": [
            {
                "strike": strike,
                "ce": {"oi": ce_oi, "volume": 0, "lotsize": lot_size},
                "pe": {"oi": pe_oi, "volume": 0, "lotsize": lot_size},
            }
            for strike, ce_oi, pe_oi in rows
        ],
    }


class TestOITrackerAndMaxPain:
    def _serve(self, monkeypatch: pytest.MonkeyPatch, chain: dict[str, Any]) -> None:
        monkeypatch.setattr(oi_tracker, "get_option_chain", lambda **_: (True, chain, 200))
        monkeypatch.setattr(oi_tracker, "_get_nearest_futures_price", lambda **_: None)

    @pytest.mark.parametrize(
        ("exchange", "root", "lot_size", "unit"),
        [("MCX", "GOLDM", 100, "lots"), ("NFO", "NIFTY", 75, "units")],
    )
    def test_the_reply_says_what_its_open_interest_counts(
        self,
        monkeypatch: pytest.MonkeyPatch,
        exchange: str,
        root: str,
        lot_size: int,
        unit: str,
    ) -> None:
        self._serve(monkeypatch, _oi_chain(root, lot_size, [(100.0, 391, 310)]))

        ok, body, _ = oi_tracker.get_oi_data(root, exchange, "30DEC26", "key")

        assert ok, body
        assert body["oi_unit"] == unit
        assert body["chain"][0]["ce_oi"] == 391

    def test_max_pain_values_mcx_lots_at_their_contracts_price_units(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """
        At 130000, the 129000 calls' 100 lots of 100 g are Rs 100 a gram in the
        money (Rs 10,00,000) and so are the 131000 puts' 100 lots: Rs 20 lakh,
        0.2 crore. The max pain strike does not move.
        """
        rows = [(129000.0, 100, 300), (130000.0, 200, 200), (131000.0, 300, 100)]
        self._serve(monkeypatch, _oi_chain("GOLDM", 100, rows))

        ok, body, _ = oi_tracker.calculate_max_pain("GOLDM", "MCX", "30DEC26", "key")

        assert ok, body
        assert body["max_pain_strike"] == 130000.0
        pain = {row["strike"]: row["total_pain_cr"] for row in body["pain_data"]}
        assert pain == {129000.0: 0.4, 130000.0: 0.2, 131000.0: 0.4}

    def test_max_pain_on_nfo_is_unchanged(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """NIFTY open interest is in units: 75,000 units Rs 100 in the money is Rs 75 lakh."""
        rows = [(23900.0, 75000, 0), (24000.0, 0, 0), (24100.0, 0, 75000)]
        self._serve(monkeypatch, _oi_chain("NIFTY", 75, rows))

        ok, body, _ = oi_tracker.calculate_max_pain("NIFTY", "NFO", "30DEC26", "key")

        assert ok, body
        pain = {row["strike"]: row["total_pain_cr"] for row in body["pain_data"]}
        assert pain[24000.0] == 1.5


def test_the_expiry_a_chain_names_is_read_as_its_day() -> None:
    assert oi_units_module.contract_expiry("30DEC26") == datetime(2026, 12, 30).date()
    assert oi_units_module.contract_expiry("") is None
    assert oi_units_module.contract_expiry(None) is None


class TestExchangesWhoseUnitIsNotKnownReadAsBefore:
    """CDS, BCD, NCDEX and CRYPTO open interest is used as published, as it always was."""

    @UNPROVEN
    def test_strike_profile_uses_the_published_count(
        self, monkeypatch: pytest.MonkeyPatch, exchange: str
    ) -> None:
        gamma, spot = 0.0002, 8500.0
        chain = _profile_chain("USDINR", 1000, spot, gamma=gamma, delta=0.5)
        monkeypatch.setattr(strike_profile, "get_option_chain", lambda **_: (True, chain, 200))

        ok, body, status = strike_profile.get_strike_profile(
            "USDINR", exchange, ["30DEC26"], "key", None
        )

        assert (ok, status) == (True, 200), body
        cell = body["expiries"][0]["cells"][0]
        assert cell["ce_oi"] == 391
        assert cell["ce_dex"] == pytest.approx(0.5 * 391 * spot / CRORE, abs=1e-4)
        assert cell["ce_gex"] == pytest.approx(gamma * 391 * spot * spot * 0.01 / CRORE, abs=1e-4)

    @UNPROVEN
    def test_gamma_density_uses_the_published_count(
        self, monkeypatch: pytest.MonkeyPatch, exchange: str
    ) -> None:
        forward, volatility = 8500.0, 0.35
        rows = []
        for strike in (8400.0, 8500.0, 8600.0):
            call = _call(forward, strike, A_WEEK, volatility)
            rows.append(
                {
                    "strike": strike,
                    "ce": {"oi": 391, "ltp": call, "lotsize": 1000},
                    "pe": {"oi": 0, "ltp": call - (forward - strike), "lotsize": 1000},
                }
            )
        chain = {
            "status": "success",
            "underlying": "USDINR",
            "underlying_ltp": forward,
            "atm_strike": 8500.0,
            "chain": rows,
        }
        monkeypatch.setattr(gamma_density, "get_option_chain", lambda **_: (True, chain, 200))
        monkeypatch.setattr(gamma_density, "get_exchange_expiry_time", lambda *_, **__: (15, 30))
        monkeypatch.setattr(gamma_density, "calculate_time_to_expiry", lambda _: (A_WEEK, 7.0))
        monkeypatch.setattr(gamma_density, "_resolve_forward_price", lambda *_: forward)
        monkeypatch.setattr(gamma_density, "get_underlying_exchange", lambda *_: exchange)

        ok, body, status = gamma_density.calculate_gamma_density(
            "USDINR", exchange, "30DEC26", "key", interest_rate=0
        )

        assert (ok, status) == (True, 200), body
        for row in body["chain"]:
            gamma = _gamma(forward, row["strike"], A_WEEK, volatility)
            assert row["density_expiry"] == pytest.approx(gamma * 391, rel=1e-3)

    @UNPROVEN
    def test_max_pain_uses_the_published_count(
        self, monkeypatch: pytest.MonkeyPatch, exchange: str
    ) -> None:
        """391 calls 100 in the money and 391 puts 100 in the money: 78,200 of pain."""
        rows = [(8400.0, 391, 0), (8500.0, 0, 0), (8600.0, 0, 391)]
        monkeypatch.setattr(
            oi_tracker, "get_option_chain", lambda **_: (True, _oi_chain("USDINR", 1000, rows), 200)
        )
        monkeypatch.setattr(oi_tracker, "_get_nearest_futures_price", lambda **_: None)

        ok, body, _ = oi_tracker.calculate_max_pain("USDINR", exchange, "30DEC26", "key")

        assert ok, body
        pain = {row["strike"]: row["total_pain"] for row in body["pain_data"]}
        assert pain[8500.0] == 78200

    @UNPROVEN
    def test_the_oi_tracker_says_it_does_not_know_the_unit(
        self, monkeypatch: pytest.MonkeyPatch, exchange: str
    ) -> None:
        chain = _oi_chain("USDINR", 1000, [(8500.0, 391, 310)])
        monkeypatch.setattr(oi_tracker, "get_option_chain", lambda **_: (True, chain, 200))
        monkeypatch.setattr(oi_tracker, "_get_nearest_futures_price", lambda **_: None)

        ok, body, _ = oi_tracker.get_oi_data("USDINR", exchange, "30DEC26", "key")

        assert ok, body
        assert body["oi_unit"] is None
        assert body["chain"][0]["ce_oi"] == 391
