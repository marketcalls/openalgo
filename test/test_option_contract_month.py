"""An option on MCX or a currency segment is priced against the future it is written on.

An MCX option is an option on a future, and that future is rarely the soonest
one. A CRUDEOIL option expires two business days before the contract it
devolves into, so the 17 November 2026 options belong to the future expiring on
19 November while the October future is still trading. GOLD lists an option
every month on a future listed every other month, so the June and the July
options both belong to the August future. In each case it is the first future
that expires on or after the option.

The MCX pairings below are written out by hand from the exchange's contract
specifications, not worked out by the code under test. The currency rows hold
the same rule on a segment whose futures and monthly options expire together.
The prices are the ones a trader reported: with the October future at 9522 and
the November future at 9300, a 17NOV26 chain belongs at 9300.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

import pytest

from services import (
    custom_straddle_service,
    iv_chart_service,
    multi_strike_oi_service,
    oi_tracker_service,
    option_chain_service,
    option_symbol_service,
    quotes_service,
    straddle_chart_service,
    strategy_builder_reference_service,
    strategy_chart_service,
    vol_surface_service,
)
from services.option_symbol_service import find_near_month_futures, resolve_underlying_quote
from services.strategy_module import symbol_resolver

LISTED = (
    ("CRUDEOIL19OCT26FUT", "CRUDEOIL", "MCX", "19-OCT-26"),
    ("CRUDEOIL19NOV26FUT", "CRUDEOIL", "MCX", "19-NOV-26"),
    ("CRUDEOIL18DEC26FUT", "CRUDEOIL", "MCX", "18-DEC-26"),
    ("GOLD05JUN26FUT", "GOLD", "MCX", "05-JUN-26"),
    ("GOLD05AUG26FUT", "GOLD", "MCX", "05-AUG-26"),
    ("GOLD05OCT26FUT", "GOLD", "MCX", "05-OCT-26"),
    ("USDINR29DEC26FUT", "USDINR", "CDS", "29-DEC-26"),
    ("USDINR27JAN27FUT", "USDINR", "CDS", "27-JAN-27"),
)

#: (today, product, exchange, option expiry, the future it is written on)
PAIRINGS = (
    ("12OCT26", "CRUDEOIL", "MCX", "15OCT26", "CRUDEOIL19OCT26FUT"),
    ("12OCT26", "CRUDEOIL", "MCX", "17NOV26", "CRUDEOIL19NOV26FUT"),
    ("12OCT26", "CRUDEOIL", "MCX", "16DEC26", "CRUDEOIL18DEC26FUT"),
    ("19OCT26", "CRUDEOIL", "MCX", "17NOV26", "CRUDEOIL19NOV26FUT"),
    ("20APR26", "GOLD", "MCX", "27MAY26", "GOLD05JUN26FUT"),
    ("20APR26", "GOLD", "MCX", "30JUN26", "GOLD05AUG26FUT"),
    ("20APR26", "GOLD", "MCX", "29JUL26", "GOLD05AUG26FUT"),
    ("20APR26", "GOLD", "MCX", "31AUG26", "GOLD05OCT26FUT"),
    ("20APR26", "GOLD", "MCX", "25SEP26", "GOLD05OCT26FUT"),
    ("01DEC26", "USDINR", "CDS", "11DEC26", "USDINR29DEC26FUT"),
    ("01DEC26", "USDINR", "CDS", "29DEC26", "USDINR29DEC26FUT"),
    ("01DEC26", "USDINR", "CDS", "27JAN27", "USDINR27JAN27FUT"),
)

OCTOBER, NOVEMBER, DECEMBER = "CRUDEOIL19OCT26FUT", "CRUDEOIL19NOV26FUT", "CRUDEOIL18DEC26FUT"
PRICES = {OCTOBER: 9522.0, NOVEMBER: 9300.0, DECEMBER: 9250.0}
STRIKES = [float(strike) for strike in range(9000, 9801, 50)]


class Reached(Exception):
    """Raised by a stub to stop a tool once it has asked for its underlying."""


@pytest.fixture(scope="module", autouse=True)
def listed_futures():
    from database.symbol import SymToken, db_session, init_db

    init_db()
    added = []
    for symbol, name, exchange, expiry in LISTED:
        if SymToken.query.filter_by(symbol=symbol, exchange=exchange).first() is None:
            db_session.add(
                SymToken(
                    symbol=symbol,
                    brsymbol=symbol,
                    name=name,
                    exchange=exchange,
                    brexchange=exchange,
                    token=f"contract-month-{symbol}",
                    expiry=expiry,
                    strike=-1.0,
                    lotsize=100,
                    instrumenttype="FUT",
                    tick_size=1.0,
                )
            )
            added.append((symbol, exchange))
    db_session.commit()
    yield
    for symbol, exchange in added:
        SymToken.query.filter_by(symbol=symbol, exchange=exchange).delete()
    db_session.commit()


def _today(monkeypatch: pytest.MonkeyPatch, day: str) -> None:
    moment = datetime.strptime(day, "%d%b%y").replace(hour=10, tzinfo=option_symbol_service.IST)
    monkeypatch.setattr(option_symbol_service, "ist_now", lambda: moment)


@pytest.fixture
def mid_october(monkeypatch: pytest.MonkeyPatch) -> None:
    """12 October 2026: the October, November and December CRUDEOIL futures all trade."""
    _today(monkeypatch, "12OCT26")


def _quotes(
    monkeypatch: pytest.MonkeyPatch, module: Any, prices: dict[str, float] = PRICES
) -> list[tuple[str, str]]:
    asked: list[tuple[str, str]] = []

    def get_quotes(symbol: str, exchange: str, api_key: Any = None) -> tuple[bool, dict, int]:
        asked.append((symbol, exchange))
        if symbol not in prices:
            return False, {"status": "error", "message": f"No quote for {symbol}"}, 404
        return True, {"status": "success", "data": {"ltp": prices[symbol]}}, 200

    monkeypatch.setattr(module, "get_quotes", get_quotes)
    return asked


def _history(monkeypatch: pytest.MonkeyPatch, module: Any) -> list[tuple[str, str]]:
    asked: list[tuple[str, str]] = []

    def get_history(symbol: str, exchange: str, **_window: Any) -> tuple[bool, dict, int]:
        asked.append((symbol, exchange))
        return False, {"status": "error", "message": "No candles in this test"}, 400

    monkeypatch.setattr(module, "get_history", get_history)
    return asked


def _strikes(monkeypatch: pytest.MonkeyPatch, module: Any) -> None:
    monkeypatch.setattr(module, "get_available_strikes", lambda *_args, **_kwargs: list(STRIKES))


class TestTheFutureAnOptionIsWrittenOn:
    @pytest.mark.parametrize(("today", "base", "exchange", "expiry", "future"), PAIRINGS)
    def test_it_is_the_first_future_expiring_on_or_after_the_option(
        self, monkeypatch, today, base, exchange, expiry, future
    ):
        _today(monkeypatch, today)

        assert resolve_underlying_quote(base, exchange, expiry=expiry) == (future, exchange)

    def test_the_contract_carries_its_own_expiry(self, mid_october):
        assert option_symbol_service.find_option_contract_futures("CRUDEOIL", "MCX", "17NOV26") == {
            "symbol": NOVEMBER,
            "exchange": "MCX",
            "expiry": "19-NOV-26",
        }

    def test_the_expiry_is_read_whatever_its_case(self, mid_october):
        assert resolve_underlying_quote("CRUDEOIL", "MCX", expiry=" 17nov26 ") == (NOVEMBER, "MCX")

    def test_an_option_no_listed_future_outlives_is_refused(self, mid_october):
        """The December future expires before a January option does, so it is
        another month's price and must not stand in for the missing contract."""
        assert resolve_underlying_quote("CRUDEOIL", "MCX", expiry="15JAN27") is None

    @pytest.mark.parametrize("unreadable", ["NOV26", "31FEB27", "current", "17-NOV-2026"])
    def test_an_expiry_that_is_not_a_date_is_refused(self, mid_october, unreadable):
        assert resolve_underlying_quote("CRUDEOIL", "MCX", expiry=unreadable) is None

    @pytest.mark.parametrize("expiry", [None, ""])
    def test_no_option_expiry_keeps_the_near_month(self, mid_october, expiry):
        assert resolve_underlying_quote("CRUDEOIL", "MCX", expiry=expiry) == (OCTOBER, "MCX")
        assert resolve_underlying_quote("CRUDEOIL", "MCX") == (OCTOBER, "MCX")
        assert find_near_month_futures("CRUDEOIL", "MCX") == {
            "symbol": OCTOBER,
            "exchange": "MCX",
            "expiry": "19-OCT-26",
        }

    @pytest.mark.parametrize(
        ("base", "exchange"), [("NIFTY", "NFO"), ("NIFTY", "NSE_INDEX"), ("SENSEX", "BFO")]
    )
    def test_an_exchange_with_a_spot_ignores_the_expiry(self, mid_october, base, exchange):
        assert resolve_underlying_quote(base, exchange, expiry="29DEC26") == (base, exchange)

    def test_the_refusal_names_the_expiry_nothing_outlives(self):
        message = option_symbol_service.no_underlying_future_message("CRUDEOIL", "mcx", "15jan27")

        assert "No CRUDEOIL futures contract on MCX expires on or after 15JAN27" in message

    def test_the_refusal_without_an_expiry_names_the_product(self):
        message = option_symbol_service.no_underlying_future_message("CRUDEOIL", "MCX")

        assert "No unexpired CRUDEOIL futures contract on MCX" in message


def _chain_rows(base: str, expiry: str, strikes: list[dict[str, Any]], _exchange: str) -> list:
    def leg(row: dict[str, Any], kind: str) -> dict[str, Any]:
        return {
            "symbol": f"{base}{expiry}{int(row['strike'])}{kind}",
            "label": row[f"{kind.lower()}_label"],
            "exists": True,
            "lotsize": 100,
            "tick_size": 0.1,
        }

    return [
        {"strike": row["strike"], "ce": leg(row, "CE"), "pe": leg(row, "PE")} for row in strikes
    ]


class TestOptionChain:
    def _chain(self, monkeypatch, expiry: str) -> tuple[dict[str, Any], list[tuple[str, str]]]:
        asked = _quotes(monkeypatch, option_chain_service)
        _strikes(monkeypatch, option_chain_service)
        monkeypatch.setattr(option_chain_service, "get_option_symbols_for_chain", _chain_rows)

        ok, response, status = option_chain_service.get_option_chain(
            "CRUDEOIL", "MCX", expiry, 2, "key", with_quotes=False
        )

        assert ok, response
        assert status == 200
        return response, asked

    def test_a_november_chain_shows_the_november_future_and_its_atm(self, monkeypatch, mid_october):
        response, asked = self._chain(monkeypatch, "17NOV26")

        assert asked == [(NOVEMBER, "MCX")]
        assert (response["underlying_symbol"], response["underlying_exchange"]) == (NOVEMBER, "MCX")
        assert response["underlying_ltp"] == 9300.0
        assert response["atm_strike"] == 9300.0
        labels = {row["strike"]: row["ce"]["label"] for row in response["chain"]}
        assert labels == {
            9200.0: "ITM2",
            9250.0: "ITM1",
            9300.0: "ATM",
            9350.0: "OTM1",
            9400.0: "OTM2",
        }

    def test_a_december_chain_shows_the_december_future(self, monkeypatch, mid_october):
        response, _asked = self._chain(monkeypatch, "16DEC26")

        assert response["underlying_symbol"] == DECEMBER
        assert (response["underlying_ltp"], response["atm_strike"]) == (9250.0, 9250.0)

    def test_the_near_month_chain_is_unchanged(self, monkeypatch, mid_october):
        response, _asked = self._chain(monkeypatch, "15OCT26")

        assert response["underlying_symbol"] == OCTOBER
        assert (response["underlying_ltp"], response["atm_strike"]) == (9522.0, 9500.0)

    def test_a_chain_no_future_outlives_says_so(self, monkeypatch, mid_october):
        asked = _quotes(monkeypatch, option_chain_service)

        ok, response, status = option_chain_service.get_option_chain(
            "CRUDEOIL", "MCX", "15JAN27", 2, "key", with_quotes=False
        )

        assert (ok, status) == (False, 404)
        assert "expires on or after 15JAN27" in response["message"]
        assert asked == []


class TestOptionSymbol:
    def _resolve(self, monkeypatch, expiry: str, offset: str, option_type: str) -> dict[str, Any]:
        _quotes(monkeypatch, option_symbol_service)
        _strikes(monkeypatch, option_symbol_service)
        monkeypatch.setattr(
            option_symbol_service,
            "find_option_in_database",
            lambda symbol, exchange: {
                "symbol": symbol,
                "exchange": exchange,
                "brexchange": exchange,
                "token": "1",
                "lotsize": 100,
                "strike": 0.0,
                "expiry": "",
                "tick_size": 0.1,
            },
        )

        ok, response, _status = option_symbol_service.get_option_symbol(
            "CRUDEOIL", "MCX", expiry, None, offset, option_type, api_key="key"
        )

        assert ok, response
        return response

    @pytest.mark.parametrize(
        ("offset", "option_type", "symbol"),
        [
            ("ATM", "CE", "CRUDEOIL17NOV269300CE"),
            ("OTM2", "CE", "CRUDEOIL17NOV269400CE"),
            ("OTM2", "PE", "CRUDEOIL17NOV269200PE"),
            ("ITM1", "PE", "CRUDEOIL17NOV269350PE"),
        ],
    )
    def test_an_offset_is_counted_from_the_november_future(
        self, monkeypatch, mid_october, offset, option_type, symbol
    ):
        response = self._resolve(monkeypatch, "17NOV26", offset, option_type)

        assert response["symbol"] == symbol
        assert response["underlying_ltp"] == 9300.0

    def test_the_near_month_offset_is_unchanged(self, monkeypatch, mid_october):
        response = self._resolve(monkeypatch, "15OCT26", "OTM2", "CE")

        assert response["symbol"] == "CRUDEOIL15OCT269600CE"

    def test_an_option_no_future_outlives_is_refused(self, monkeypatch, mid_october):
        asked = _quotes(monkeypatch, option_symbol_service)

        ok, response, status = option_symbol_service.get_option_symbol(
            "CRUDEOIL", "MCX", "15JAN27", None, "ATM", "CE", api_key="key"
        )

        assert (ok, status) == (False, 404)
        assert "expires on or after 15JAN27" in response["message"]
        assert asked == []


class TestCharts:
    def test_the_straddle_chart_reads_the_november_future(self, monkeypatch, mid_october):
        _strikes(monkeypatch, straddle_chart_service)
        asked = _history(monkeypatch, straddle_chart_service)

        straddle_chart_service.get_straddle_chart_data("CRUDEOIL", "MCX", "17NOV26", "5m", "key")

        assert asked[0] == (NOVEMBER, "MCX")

    def test_the_custom_straddle_reads_the_november_future(self, monkeypatch, mid_october):
        _strikes(monkeypatch, custom_straddle_service)
        asked = _history(monkeypatch, custom_straddle_service)

        custom_straddle_service.get_custom_straddle_simulation(
            "CRUDEOIL", "MCX", "17NOV26", "5m", "key"
        )

        assert asked[0] == (NOVEMBER, "MCX")

    def test_the_iv_chart_reads_the_november_future(self, monkeypatch, mid_october):
        pytest.importorskip("opengreeks", reason="the IV chart needs opengreeks")
        quoted = _quotes(monkeypatch, iv_chart_service)
        _strikes(monkeypatch, iv_chart_service)
        asked = _history(monkeypatch, iv_chart_service)

        iv_chart_service.get_iv_chart_data("CRUDEOIL", "MCX", "17NOV26", "5m", "key")

        assert quoted == [(NOVEMBER, "MCX")]
        assert asked[0] == (NOVEMBER, "MCX")

    def test_the_iv_chart_names_the_november_atm_pair(self, monkeypatch, mid_october):
        _quotes(monkeypatch, iv_chart_service)
        _strikes(monkeypatch, iv_chart_service)

        ok, response, _status = iv_chart_service.get_default_symbols(
            "CRUDEOIL", "MCX", "17NOV26", "key"
        )

        assert ok, response
        assert response["data"] == {
            "ce_symbol": "CRUDEOIL17NOV269300CE",
            "pe_symbol": "CRUDEOIL17NOV269300PE",
            "atm_strike": 9300.0,
            "exchange": "MCX",
            "underlying_ltp": 9300.0,
        }

    @pytest.mark.parametrize(
        "chart",
        [
            lambda: straddle_chart_service.get_straddle_chart_data(
                "CRUDEOIL", "MCX", "15JAN27", "5m", "key"
            ),
            lambda: custom_straddle_service.get_custom_straddle_simulation(
                "CRUDEOIL", "MCX", "15JAN27", "5m", "key"
            ),
            lambda: iv_chart_service.get_default_symbols("CRUDEOIL", "MCX", "15JAN27", "key"),
        ],
        ids=["straddle", "custom straddle", "iv chart"],
    )
    def test_a_chart_no_future_outlives_says_so(self, mid_october, chart):
        ok, response, status = chart()

        assert (ok, status) == (False, 404)
        assert "expires on or after 15JAN27" in response["message"]


class TestVolSurface:
    @pytest.fixture
    def spots(self, monkeypatch) -> dict[str, set[float]]:
        """The underlying price each expiry's options were handed for their IV."""
        seen: dict[str, set[float]] = {}

        def calculate_greeks(
            option_symbol: str, exchange: str, spot_price: float, option_price: float
        ) -> tuple[bool, dict, int]:
            seen.setdefault(option_symbol[-13:-6], set()).add(spot_price)
            return True, {"status": "success", "implied_volatility": 30.0}, 200

        _strikes(monkeypatch, vol_surface_service)
        monkeypatch.setattr(vol_surface_service, "calculate_greeks", calculate_greeks)
        monkeypatch.setattr(
            vol_surface_service,
            "get_multiquotes",
            lambda symbols, api_key: (
                True,
                {"results": [{"symbol": row["symbol"], "data": {"ltp": 120.0}} for row in symbols]},
                200,
            ),
        )
        return seen

    def test_each_expiry_is_priced_against_its_own_future(self, monkeypatch, mid_october, spots):
        asked = _quotes(monkeypatch, vol_surface_service)

        ok, response, _status = vol_surface_service.get_vol_surface_data(
            "CRUDEOIL", "MCX", ["17NOV26", "16DEC26"], 2, "key"
        )

        assert ok, response
        assert asked == [(NOVEMBER, "MCX"), (DECEMBER, "MCX")]
        assert spots == {"17NOV26": {9300.0}, "16DEC26": {9250.0}}
        assert response["data"]["underlying_ltp"] == 9300.0
        assert response["data"]["atm_strike"] == 9300.0

    def test_two_expiries_on_one_future_quote_it_once(self, monkeypatch, spots):
        _today(monkeypatch, "20APR26")
        asked = _quotes(monkeypatch, vol_surface_service, {"GOLD05AUG26FUT": 9300.0})

        ok, response, _status = vol_surface_service.get_vol_surface_data(
            "GOLD", "MCX", ["30JUN26", "29JUL26"], 2, "key"
        )

        assert ok, response
        assert asked == [("GOLD05AUG26FUT", "MCX")]
        assert spots == {"30JUN26": {9300.0}, "29JUL26": {9300.0}}

    def test_an_expiry_no_future_outlives_is_left_out(self, monkeypatch, mid_october, spots):
        _quotes(monkeypatch, vol_surface_service)

        ok, response, _status = vol_surface_service.get_vol_surface_data(
            "CRUDEOIL", "MCX", ["17NOV26", "15JAN27"], 2, "key"
        )

        assert ok, response
        assert [row["date"] for row in response["data"]["expiries"]] == ["17NOV26"]
        assert set(spots) == {"17NOV26"}

    def test_a_surface_with_no_future_at_all_says_so(self, monkeypatch, mid_october):
        asked = _quotes(monkeypatch, vol_surface_service)

        ok, response, status = vol_surface_service.get_vol_surface_data(
            "CRUDEOIL", "MCX", ["15JAN27"], 2, "key"
        )

        assert (ok, status) == (False, 404)
        assert "expires on or after 15JAN27" in response["message"]
        assert asked == []


class TestOiTrackerFuturesPrice:
    def test_it_is_the_price_of_the_options_own_future(self, monkeypatch, mid_october):
        asked = _quotes(monkeypatch, oi_tracker_service)

        price = oi_tracker_service._get_nearest_futures_price("CRUDEOIL", "MCX", "17NOV26", "key")

        assert price == 9300.0
        assert asked == [(NOVEMBER, "MCX")]

    def test_there_is_none_when_no_future_outlives_the_option(self, monkeypatch, mid_october):
        asked = _quotes(monkeypatch, oi_tracker_service)

        assert (
            oi_tracker_service._get_nearest_futures_price("CRUDEOIL", "MCX", "15JAN27", "key")
            is None
        )
        assert asked == []

    def test_an_index_future_is_still_matched_by_its_own_expiry(self, monkeypatch):
        asked = _quotes(monkeypatch, oi_tracker_service, {"NIFTY29DEC26FUT": 24150.0})
        monkeypatch.setattr(
            oi_tracker_service,
            "fno_search_symbols",
            lambda **wanted: (
                [{"symbol": "NIFTY29DEC26FUT", "exchange": "NFO", "expiry": "29-DEC-26"}]
                if wanted.get("expiry") == "29-DEC-26"
                else []
            ),
        )
        monkeypatch.setattr(
            oi_tracker_service,
            "find_option_contract_futures",
            lambda *_args: pytest.fail("NFO futures are matched by expiry, as before"),
            raising=False,
        )

        price = oi_tracker_service._get_nearest_futures_price("NIFTY", "NFO", "29DEC26", "key")

        assert price == 24150.0
        assert asked == [("NIFTY29DEC26FUT", "NFO")]


def _leg(symbol: str) -> dict[str, Any]:
    return {
        "symbol": symbol,
        "exchange": "MCX",
        "side": "BUY",
        "segment": "OPTION",
        "active": True,
        "price": 10,
    }


STRATEGY_CHARTS = [
    (strategy_chart_service, strategy_chart_service.get_strategy_chart_data),
    (multi_strike_oi_service, multi_strike_oi_service.get_multi_strike_oi_data),
]


class TestStrategyBuilderCharts:
    @pytest.mark.parametrize(
        ("legs", "expiry"),
        [
            ([_leg("CRUDEOIL17NOV269300CE")], "17NOV26"),
            ([_leg("CRUDEOIL16DEC269300CE"), _leg("CRUDEOIL17NOV269300PE")], "17NOV26"),
            ([_leg("USDINR27JAN2783.50CE"), _leg("USDINR29DEC2683.50CE")], "29DEC26"),
            ([_leg("crudeoil17nov269300ce")], "17NOV26"),
            ([_leg("CRUDEOIL19NOV26FUT")], None),
            ([_leg("CRUDEOIL31FEB279300CE")], None),
            ([{"exchange": "MCX"}], None),
            ([], None),
        ],
    )
    def test_the_soonest_leg_expiry_is_read_from_the_leg_symbols(self, legs, expiry):
        assert strategy_builder_reference_service.nearest_leg_expiry(legs) == expiry

    @pytest.mark.parametrize(("module", "service"), STRATEGY_CHARTS)
    def test_the_underlying_line_is_the_legs_own_future(
        self, monkeypatch, mid_october, module, service
    ):
        asked = _history(monkeypatch, module)
        _quotes(monkeypatch, module)

        service(
            underlying="CRUDEOIL",
            exchange="MCX",
            legs=[_leg("CRUDEOIL17NOV269300CE")],
            interval="5m",
            api_key="key",
            days=1,
        )

        assert asked[0] == (NOVEMBER, "MCX")

    @pytest.mark.parametrize(("module", "service"), STRATEGY_CHARTS)
    def test_legs_on_two_expiries_are_drawn_against_the_sooner_ones_future(
        self, monkeypatch, mid_october, module, service
    ):
        asked = _history(monkeypatch, module)
        _quotes(monkeypatch, module)

        service(
            underlying="CRUDEOIL",
            exchange="MCX",
            legs=[_leg("CRUDEOIL16DEC269300CE"), _leg("CRUDEOIL17NOV269300PE")],
            interval="5m",
            api_key="key",
            days=1,
        )

        assert asked[0] == (NOVEMBER, "MCX")

    @pytest.mark.parametrize(("module", "service"), STRATEGY_CHARTS)
    def test_the_reference_the_chain_resolved_still_comes_first(
        self, monkeypatch, mid_october, module, service
    ):
        asked = _history(monkeypatch, module)
        _quotes(monkeypatch, module)

        service(
            underlying="CRUDEOIL",
            exchange="MCX",
            underlying_symbol=DECEMBER,
            underlying_exchange="MCX",
            legs=[_leg("CRUDEOIL17NOV269300CE")],
            interval="5m",
            api_key="key",
            days=1,
        )

        assert asked[0] == (DECEMBER, "MCX")

    def test_a_missing_crypto_reference_is_not_blamed_on_the_expiry(self):
        message = strategy_builder_reference_service.missing_reference_message(
            "BTC", "CRYPTO", "28FEB27"
        )

        assert "BTC" in message
        assert "28FEB27" not in message

    @pytest.mark.parametrize(("module", "service"), STRATEGY_CHARTS)
    def test_legs_no_future_outlives_say_so(self, monkeypatch, mid_october, module, service):
        asked = _history(monkeypatch, module)

        ok, response, status = service(
            underlying="CRUDEOIL",
            exchange="MCX",
            legs=[_leg("CRUDEOIL15JAN279300CE")],
            interval="5m",
            api_key="key",
            days=1,
        )

        assert (ok, status) == (False, 404)
        assert "expires on or after 15JAN27" in response["message"]
        assert asked == []


class TestStrategyModuleReference:
    def test_a_november_leg_is_measured_against_the_november_future(self, monkeypatch, mid_october):
        asked = _quotes(monkeypatch, quotes_service)

        quote = symbol_resolver.resolve_underlying_ltp("CRUDEOIL", "MCX", "key", expiry="17NOV26")

        assert quote.ok, quote.error
        assert (quote.symbol, quote.exchange, quote.ltp) == (NOVEMBER, "MCX", 9300.0)
        assert asked == [(NOVEMBER, "MCX")]

    def test_a_leg_no_future_outlives_is_refused(self, monkeypatch, mid_october):
        asked = _quotes(monkeypatch, quotes_service)

        quote = symbol_resolver.resolve_underlying_ltp("CRUDEOIL", "MCX", "key", expiry="15JAN27")

        assert not quote.ok
        assert quote.code == "no_underlying_contract"
        assert "expires on or after 15JAN27" in (quote.error or "")
        assert asked == []

    def test_no_expiry_keeps_the_near_month(self, monkeypatch, mid_october):
        _quotes(monkeypatch, quotes_service)

        quote = symbol_resolver.resolve_underlying_ltp("CRUDEOIL", "MCX", "key")

        assert (quote.symbol, quote.ltp) == (OCTOBER, 9522.0)


class TestAgentLiveCombo:
    @pytest.fixture
    def live(self) -> Any:
        pytest.importorskip("agno", reason="the agent's toolkits need agno")
        from services.agent.tools import live

        return live

    @staticmethod
    def _toolkit(live: Any) -> Any:
        def spot_price(symbol: str, exchange: str, **_kwargs: Any) -> float:
            raise Reached(symbol, exchange)

        toolkit = live.LiveToolkit.__new__(live.LiveToolkit)
        toolkit._spot_price = spot_price
        return toolkit

    @pytest.fixture
    def expiries(self, monkeypatch, live) -> None:
        monkeypatch.setattr(
            live,
            "listed_expiries",
            lambda _call, _base, _venue: ["15OCT26", "17NOV26", "16DEC26", "15JAN27"],
        )

    def test_a_named_structure_is_centred_on_its_own_future(self, mid_october, live, expiries):
        with pytest.raises(Reached) as reached:
            self._toolkit(live)._named_structure("CRUDEOIL", "MCX", "straddle", "17NOV26", 1, [])

        assert reached.value.args == (NOVEMBER, "MCX")

    def test_a_named_structure_no_future_outlives_is_refused(self, mid_october, live, expiries):
        from agno.exceptions import RetryAgentRun

        with pytest.raises(RetryAgentRun, match="no futures contract expiring on or after 15JAN27"):
            self._toolkit(live)._named_structure("CRUDEOIL", "MCX", "straddle", "15JAN27", 1, [])

    def test_named_contracts_are_centred_on_their_own_future(self, monkeypatch, mid_october, live):
        monkeypatch.setattr(
            live, "leg_symbol", lambda entry, _index, _base, _shorthand: (entry, "MCX")
        )
        monkeypatch.setattr(
            live,
            "resolve_contract",
            lambda _call, symbol, venue, _where: {
                "symbol": symbol,
                "exchange": venue,
                "segment": "OPTION",
                "expiry": "17NOV26",
                "base": "CRUDEOIL",
                "underlying_exchange": "MCX",
                "lotSize": 100,
            },
        )
        monkeypatch.setattr(
            live, "leg_side_and_lots", lambda _entry, _index, _lot, _notices: ("BUY", 1)
        )

        with pytest.raises(Reached) as reached:
            self._toolkit(live)._custom_combo(["CRUDEOIL17NOV269300CE"], "CRUDEOIL", None, [])

        assert reached.value.args == (NOVEMBER, "MCX")
