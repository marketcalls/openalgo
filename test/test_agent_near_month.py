"""A bare underlying on a derivatives exchange is read as its near-month future.

"quote of CRUDEOIL" names no contract: MCX lists CRUDEOIL18DEC26FUT and the
months after it. The market data tools read such a name as the nearest
unexpired future, say so in their answer, and carry it on the card, while a
listed symbol and an index on its own exchange are never moved. On its expiry
day a contract stays the near month until its own session closes. The symbol
table here is the test database, seeded; the clock is frozen on the Indian
exchanges' time, and the market calendar answers with the app's default hours.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, time
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from agno.exceptions import RetryAgentRun
from sqlalchemy.exc import OperationalError

from services.agent import viz_sink
from services.agent.frames import Viz
from services.agent.tools import SURFACE_CHAT, ToolContext, agno_available, snapshot_cards

pytestmark = pytest.mark.skipif(not agno_available(), reason="the agno package is not installed")

IST = ZoneInfo("Asia/Kolkata")

#: Each listed row: symbol, underlying, exchange, expiry and instrument type.
#: The GOLD family's other products expire before GOLD, so only an exact base
#: match lands on GOLD.
LISTED = [
    ("CRUDEOIL18NOV26FUT", "CRUDEOIL", "MCX", "18-NOV-26", "FUT"),
    ("CRUDEOIL18DEC26FUT", "CRUDEOIL", "MCX", "18-DEC-26", "FUT"),
    ("CRUDEOIL19JAN27FUT", "CRUDEOIL", "MCX", "19-JAN-27", "FUT"),
    ("GOLDPETAL31DEC26FUT", "GOLDPETAL", "MCX", "31-DEC-26", "FUT"),
    ("GOLDGUINEA31DEC26FUT", "GOLDGUINEA", "MCX", "31-DEC-26", "FUT"),
    ("GOLDM05JAN27FUT", "GOLDM", "MCX", "05-JAN-27", "FUT"),
    ("GOLD05FEB27FUT", "GOLD", "MCX", "05-FEB-27", "FUT"),
    ("NIFTY30DEC26FUT", "NIFTY", "NFO", "30-DEC-26", "FUT"),
    ("NIFTY27JAN27FUT", "NIFTY", "NFO", "27-JAN-27", "FUT"),
    ("NIFTY30DEC2624000CE", "NIFTY", "NFO", "30-DEC-26", "CE"),
    ("SBIN", "SBIN", "NSE", "", "EQ"),
    ("NIFTY", "NIFTY", "NSE_INDEX", "", "INDEX"),
]
#: A Friday morning in India.
TODAY = datetime(2026, 12, 11, 10, 0)
CRUDEOIL_NEAR = {
    "from": "CRUDEOIL",
    "symbol": "CRUDEOIL18DEC26FUT",
    "exchange": "MCX",
    "expiry": "18-DEC-26",
    "expires_today": False,
}
CRUDEOIL_LINE = (
    "CRUDEOIL on MCX is an underlying, not a contract: this is its near-month future "
    "CRUDEOIL18DEC26FUT (expiry 18-DEC-26), not a spot price."
)


@pytest.fixture(scope="module")
def master():
    """The rows above in the test symbol table, removed afterwards."""
    from database.symbol import SymToken, db_session, init_db

    init_db()
    for symbol, name, exchange, expiry, kind in LISTED:
        if SymToken.query.filter_by(symbol=symbol, exchange=exchange).first() is None:
            db_session.add(
                SymToken(
                    symbol=symbol,
                    brsymbol=symbol,
                    name=name,
                    exchange=exchange,
                    brexchange=exchange,
                    token=f"t-{symbol}-{exchange}",
                    expiry=expiry,
                    strike=-1.0,
                    lotsize=1,
                    instrumenttype=kind,
                    tick_size=0.05,
                )
            )
    db_session.commit()
    yield
    for symbol, _name, exchange, _expiry, _kind in LISTED:
        SymToken.query.filter_by(symbol=symbol, exchange=exchange).delete()
    db_session.commit()


def _frozen(moment: datetime, machine: str = "Asia/Kolkata") -> SimpleNamespace:
    """``datetime`` stopped at ``moment`` in India, on a machine set to the ``machine`` zone."""
    instant = moment.replace(tzinfo=IST)

    def now(tz: Any = None) -> datetime:
        if tz is not None:
            return instant.astimezone(tz)
        return instant.astimezone(ZoneInfo(machine)).replace(tzinfo=None)

    return SimpleNamespace(now=now, strptime=datetime.strptime)


def _default_hours(query_date: date, exchange: str) -> dict[str, Any] | None:
    """The market calendar's window on a day with no holiday row: the default hours."""
    from database.market_calendar_db import DEFAULT_MARKET_TIMINGS

    if query_date.weekday() >= 5:
        return None
    hours = DEFAULT_MARKET_TIMINGS[exchange]
    midnight = int(datetime.combine(query_date, time.min, tzinfo=IST).timestamp() * 1000)
    return {
        "start_ms": midnight + hours["start_offset"],
        "end_ms": midnight + hours["end_offset"],
        "is_special": False,
    }


def _candles(**_: Any) -> dict[str, Any]:
    start = int(datetime(2026, 12, 11, 9, 0, tzinfo=IST).timestamp())
    return {
        "status": "success",
        "data": [
            {
                "timestamp": start + 900 * index,
                "open": 6000.0,
                "high": 6010.0,
                "low": 5990.0,
                "close": 6000.0 + index,
                "volume": 5,
            }
            for index in range(60)
        ],
    }


ANSWERS: dict[str, Any] = {
    "get_quotes": {"status": "success", "data": {"ltp": 6012.0, "prev_close": 5990.0}},
    "get_multiquotes": lambda symbols, **_: {
        "status": "success",
        "results": [{**pair, "data": {"ltp": 100.0}} for pair in symbols],
    },
    "get_depth": {
        "status": "success",
        "data": {"bids": [{"price": 24100, "quantity": 75}], "asks": [], "ltp": 24101.0},
    },
    "get_history": _candles,
    "get_intervals": {"status": "success", "data": {"minutes": ["15m"], "days": ["D"]}},
}


@pytest.fixture
def broker(master, monkeypatch):
    """The services answer from :data:`ANSWERS` and are counted; the clock is frozen."""
    from services import contract_session, option_symbol_service, search_service
    from services.agent.tools.base import OpenAlgoToolkit
    from services.agent.tools.price_reference import forget_previous_closes

    state = SimpleNamespace(calls=[], answers=dict(ANSWERS), searched=[])

    def service_call(_kit, function, *_args, **kwargs):
        name = getattr(function, "__name__", "")
        state.calls.append((name, kwargs))
        answer = state.answers[name]
        return answer(**kwargs) if callable(answer) else answer

    def search(query, exchange=None, api_key=None):
        state.searched.append((query, exchange))
        rows = [
            {"symbol": symbol, "exchange": venue}
            for symbol, _name, venue, _expiry, _kind in LISTED
            if venue == exchange and query in symbol
        ]
        return True, {"status": "success", "data": rows}, 200

    monkeypatch.setattr(OpenAlgoToolkit, "service_call", service_call)
    monkeypatch.setattr(search_service, "search_symbols", search)
    monkeypatch.setattr(option_symbol_service, "datetime", _frozen(TODAY))
    monkeypatch.setattr(contract_session, "get_effective_session_window", _default_hours)
    forget_previous_closes()
    yield state
    forget_previous_closes()


def _at(monkeypatch: pytest.MonkeyPatch, moment: datetime, machine: str = "Asia/Kolkata") -> None:
    from services import option_symbol_service

    monkeypatch.setattr(option_symbol_service, "datetime", _frozen(moment, machine))


def _drawing() -> tuple[ToolContext, list[Any]]:
    drawn: list[Any] = viz_sink.new_sink()
    context = ToolContext(api_key="k", surface=SURFACE_CHAT, user_id="alice")
    extras = {viz_sink.SINK_KEY: drawn, snapshot_cards.KEY: snapshot_cards.SnapshotCards()}
    return replace(context, extras=extras), drawn


def _run(context: ToolContext, toolkit: str, tool: str, arguments: dict[str, Any]) -> Any:
    from services.agent import tools as agent_tools
    from services.agent.engines import bridge_tools

    (kit,) = agent_tools.build_toolkits(context, only={toolkit})
    function = kit.get_functions()[tool]
    return bridge_tools.run_function(bridge_tools.prepare(function), dict(arguments))


def _said(context: ToolContext, toolkit: str, tool: str, arguments: dict[str, Any]) -> str:
    outcome = _run(context, toolkit, tool, arguments)
    assert not outcome.is_error, outcome.text
    return outcome.text


def _card(drawn: list[Any]) -> Viz:
    (frame,) = viz_sink.drain(drawn)
    assert isinstance(frame, Viz)
    return frame


def _read(state: SimpleNamespace, name: str) -> list[dict[str, Any]]:
    return [kwargs for called, kwargs in state.calls if called == name]


def _quoted(broker: SimpleNamespace, symbol: str, exchange: str = "MCX") -> dict[str, Any]:
    context, drawn = _drawing()
    _said(context, "market", "get_quote", {"symbol": symbol, "exchange": exchange})
    return _card(drawn).spec


class TestABareUnderlyingIsItsNearMonth:
    def test_a_quote_of_crudeoil_is_its_near_month_future_and_says_so(self, broker):
        context, drawn = _drawing()

        said = _said(context, "market", "get_quote", {"symbol": "CRUDEOIL", "exchange": "MCX"})

        (asked,) = _read(broker, "get_quotes")
        assert (asked["symbol"], asked["exchange"]) == ("CRUDEOIL18DEC26FUT", "MCX")
        card = _card(drawn)
        assert card.title == "CRUDEOIL, near month: CRUDEOIL18DEC26FUT"
        assert card.source == "Quote CRUDEOIL18DEC26FUT"
        assert card.spec["args"] == {"symbol": "CRUDEOIL18DEC26FUT", "exchange": "MCX"}
        assert card.spec["data"]["symbol"] == "CRUDEOIL18DEC26FUT"
        assert card.spec["resolved"] == [CRUDEOIL_NEAR]
        assert CRUDEOIL_LINE in said
        assert "expires today" not in said

    def test_depth_of_nifty_on_nfo_is_the_nifty_future_not_the_index(self, broker):
        context, drawn = _drawing()

        _said(context, "market", "get_depth", {"symbol": "NIFTY", "exchange": "NFO"})

        (asked,) = _read(broker, "get_depth")
        assert (asked["symbol"], asked["exchange"]) == ("NIFTY30DEC26FUT", "NFO")
        card = _card(drawn)
        assert card.title == "NIFTY, near month: NIFTY30DEC26FUT"
        assert card.spec["resolved"] == [
            {
                "from": "NIFTY",
                "symbol": "NIFTY30DEC26FUT",
                "exchange": "NFO",
                "expiry": "30-DEC-26",
                "expires_today": False,
            }
        ]

    def test_nifty_on_its_index_exchange_stays_the_index(self, broker):
        context, drawn = _drawing()

        _said(context, "market", "get_quote", {"symbol": "NIFTY", "exchange": "NSE_INDEX"})

        (asked,) = _read(broker, "get_quotes")
        assert (asked["symbol"], asked["exchange"]) == ("NIFTY", "NSE_INDEX")
        card = _card(drawn)
        assert card.spec["resolved"] == [] and card.title == "Quote NIFTY"

    def test_in_a_watchlist_only_the_bare_name_is_resolved(self, broker):
        context, drawn = _drawing()

        said = _said(
            context,
            "market",
            "get_quotes",
            {
                "symbols": [
                    {"symbol": "CRUDEOIL", "exchange": "MCX"},
                    {"symbol": "GOLDM05JAN27FUT", "exchange": "MCX"},
                    {"symbol": "SBIN", "exchange": "NSE"},
                ]
            },
        )

        (asked,) = _read(broker, "get_multiquotes")
        assert asked["symbols"] == [
            {"symbol": "CRUDEOIL18DEC26FUT", "exchange": "MCX"},
            {"symbol": "GOLDM05JAN27FUT", "exchange": "MCX"},
            {"symbol": "SBIN", "exchange": "NSE"},
        ]
        card = _card(drawn)
        assert card.spec["resolved"] == [CRUDEOIL_NEAR]
        assert card.title == "Quotes CRUDEOIL18DEC26FUT, GOLDM05JAN27FUT, SBIN"
        assert "near-month future CRUDEOIL18DEC26FUT" in said

    @pytest.mark.parametrize(
        ("toolkit", "tool"), [("market", "get_history"), ("viz", "plot_price_chart")]
    )
    def test_a_chart_of_crudeoil_is_the_near_months_candles(self, broker, toolkit, tool):
        context, drawn = _drawing()

        said = _said(
            context, toolkit, tool, {"symbol": "CRUDEOIL", "exchange": "MCX", "interval": "15m"}
        )

        fetched = [kwargs for kwargs in _read(broker, "get_history") if kwargs["interval"] == "15m"]
        assert fetched and fetched[0]["symbol"] == "CRUDEOIL18DEC26FUT"
        card = _card(drawn)
        assert card.kind == "candles"
        assert card.title == "CRUDEOIL, near month: CRUDEOIL18DEC26FUT MCX 15m"
        assert card.spec["symbol"] == "CRUDEOIL18DEC26FUT"
        assert card.spec["resolved"] == [CRUDEOIL_NEAR]
        assert card.spec["tick_size"] == 0.05
        assert "not a spot price" in said


class TestTheNearMonthRolls:
    def test_the_day_after_expiry_reads_the_next_contract(self, broker, monkeypatch):
        _at(monkeypatch, datetime(2026, 12, 19, 9))

        assert _quoted(broker, "CRUDEOIL")["args"]["symbol"] == "CRUDEOIL19JAN27FUT"

    def test_on_expiry_day_before_the_close_the_expiring_contract_is_read_and_flagged(
        self, broker, monkeypatch
    ):
        _at(monkeypatch, datetime(2026, 12, 18, 23, 0))
        context, drawn = _drawing()

        said = _said(context, "market", "get_quote", {"symbol": "CRUDEOIL", "exchange": "MCX"})

        card = _card(drawn)
        assert card.spec["args"]["symbol"] == "CRUDEOIL18DEC26FUT"
        assert card.title == "CRUDEOIL, near month: CRUDEOIL18DEC26FUT (expires today)"
        assert card.spec["resolved"] == [{**CRUDEOIL_NEAR, "expires_today": True}]
        assert f"{CRUDEOIL_LINE} It expires today." in said

    def test_a_calendar_that_cannot_be_read_keeps_the_expiring_contract_and_flags_it(
        self, broker, monkeypatch
    ):
        from database import market_calendar_db
        from services import contract_session

        def locked(*_args: Any, **_kwargs: Any) -> None:
            raise OperationalError("SELECT", {}, Exception("database is locked"))

        monkeypatch.setattr(market_calendar_db, "get_special_session", locked)
        monkeypatch.setattr(
            contract_session,
            "get_effective_session_window",
            market_calendar_db.get_effective_session_window,
        )
        _at(monkeypatch, datetime(2026, 12, 18, 14, 0))

        spec = _quoted(broker, "CRUDEOIL")

        assert spec["args"]["symbol"] == "CRUDEOIL18DEC26FUT"
        assert spec["resolved"][0]["expires_today"] is True

    def test_after_the_close_on_expiry_day_the_next_contract_is_read(self, broker, monkeypatch):
        _at(monkeypatch, datetime(2026, 12, 18, 23, 58))

        spec = _quoted(broker, "CRUDEOIL")

        assert spec["args"]["symbol"] == "CRUDEOIL19JAN27FUT"
        assert spec["resolved"][0]["expires_today"] is False

    @pytest.mark.parametrize(
        ("moment", "read", "due"),
        [
            (datetime(2026, 12, 30, 15, 0), "NIFTY30DEC26FUT", True),
            (datetime(2026, 12, 30, 15, 40), "NIFTY27JAN27FUT", False),
            (datetime(2026, 12, 30, 16, 0), "NIFTY27JAN27FUT", False),
        ],
    )
    def test_an_index_future_rolls_when_its_own_expiry_day_session_ends(
        self, broker, monkeypatch, moment, read, due
    ):
        _at(monkeypatch, moment)

        spec = _quoted(broker, "NIFTY", "NFO")

        assert spec["args"]["symbol"] == read
        assert spec["resolved"][0]["expires_today"] is due

    def test_gold_reads_only_a_gold_future_never_goldm_or_goldpetal(self, broker):
        assert _quoted(broker, "GOLD")["args"]["symbol"] == "GOLD05FEB27FUT"


class TestTheDateIsIndias:
    #: 22:00 in India on CRUDEOIL18DEC26FUT's expiry day, with MCX open to
    #: 23:55, is already the 19th in Auckland.
    LATE_EVENING = datetime(2026, 12, 18, 22, 0)

    def test_the_shared_lookup_keeps_a_contract_on_its_expiry_day_in_any_zone(
        self, broker, monkeypatch
    ):
        from services.option_symbol_service import find_near_month_futures

        _at(monkeypatch, self.LATE_EVENING, machine="Pacific/Auckland")

        assert find_near_month_futures("CRUDEOIL", "MCX") == {
            "symbol": "CRUDEOIL18DEC26FUT",
            "exchange": "MCX",
            "expiry": "18-DEC-26",
        }

    def test_a_quote_on_a_machine_ahead_of_india_reads_the_contract_still_trading(
        self, broker, monkeypatch
    ):
        _at(monkeypatch, self.LATE_EVENING, machine="Pacific/Auckland")

        spec = _quoted(broker, "CRUDEOIL")

        assert spec["args"]["symbol"] == "CRUDEOIL18DEC26FUT"
        assert spec["resolved"][0]["expires_today"] is True

    def test_the_option_chains_lookup_does_not_roll_after_the_close(self, broker, monkeypatch):
        from services.option_symbol_service import find_near_month_futures

        _at(monkeypatch, datetime(2026, 12, 18, 23, 58))

        near = find_near_month_futures("CRUDEOIL", "MCX")

        assert near is not None and near["symbol"] == "CRUDEOIL18DEC26FUT"


class TestShowInstrumentAndIndicatorsReadTheNearMonth:
    def test_show_instrument_draws_the_near_months_card(self, broker):
        context, drawn = _drawing()

        said = _said(
            context,
            "instrument",
            "show_instrument",
            {"symbol": "CRUDEOIL", "exchange": "MCX", "interval": "15m"},
        )

        quoted = _read(broker, "get_quotes")
        assert quoted and quoted[0]["symbol"] == "CRUDEOIL18DEC26FUT"
        card = _card(drawn)
        assert card.title == "CRUDEOIL, near month: CRUDEOIL18DEC26FUT MCX"
        assert card.spec["symbol"] == "CRUDEOIL18DEC26FUT"
        assert card.spec["resolved"] == [CRUDEOIL_NEAR]
        assert CRUDEOIL_LINE in said

    @pytest.mark.parametrize(
        ("tool", "arguments"),
        [
            ("compute_indicator", {"indicator": "sma", "params": {"period": 5}}),
            ("compute_indicators_batch", {"indicators": ["sma"]}),
        ],
    )
    def test_an_indicator_on_crudeoil_is_computed_on_the_near_month(self, broker, tool, arguments):
        context, _drawn = _drawing()

        said = _said(
            context,
            "indicators",
            tool,
            {"symbol": "CRUDEOIL", "exchange": "MCX", "interval": "15m", **arguments},
        )

        fetched = _read(broker, "get_history")
        assert fetched and {kwargs["symbol"] for kwargs in fetched} == {"CRUDEOIL18DEC26FUT"}
        assert CRUDEOIL_LINE in said

    def test_a_scan_of_bare_names_scans_their_near_months(self, broker):
        context, _drawn = _drawing()

        said = _said(
            context,
            "indicators",
            "scan_symbols",
            {
                "symbols": ["CRUDEOIL", "GOLD"],
                "exchange": "MCX",
                "indicator": "sma",
                "params": {"period": 5},
                "condition": "sma > 0",
                "interval": "15m",
            },
        )

        fetched = {kwargs["symbol"] for kwargs in _read(broker, "get_history")}
        assert fetched == {"CRUDEOIL18DEC26FUT", "GOLD05FEB27FUT"}
        assert CRUDEOIL_LINE in said


class TestAListedOrUnknownNameIsNotMoved:
    @pytest.mark.parametrize(
        ("symbol", "exchange"),
        [("CRUDEOIL18DEC26FUT", "MCX"), ("NIFTY30DEC2624000CE", "NFO"), ("SBIN", "NSE")],
    )
    def test_a_listed_symbol_is_read_as_given(self, broker, monkeypatch, symbol, exchange):
        from services import option_symbol_service

        looked: list[str] = []

        def upcoming(name: str, _venue: str, _today: object) -> list[dict]:
            looked.append(name)
            return []

        monkeypatch.setattr(option_symbol_service, "upcoming_futures", upcoming)
        context, drawn = _drawing()

        said = _said(context, "market", "get_quote", {"symbol": symbol, "exchange": exchange})

        (asked,) = _read(broker, "get_quotes")
        assert (asked["symbol"], asked["exchange"]) == (symbol, exchange)
        assert looked == []
        card = _card(drawn)
        assert card.spec["resolved"] == [] and card.title == f"Quote {symbol}"
        assert "near-month" not in said

    def test_an_unknown_name_draws_no_card_and_offers_the_near_matches(self, broker):
        def refused(**_: Any) -> Any:
            raise RetryAgentRun("Symbol CRUDE not found on MCX.")

        broker.answers["get_quotes"] = refused
        context, drawn = _drawing()

        outcome = _run(context, "market", "get_quote", {"symbol": "CRUDE", "exchange": "MCX"})

        assert outcome.is_error
        assert "Symbol CRUDE not found on MCX." in outcome.text
        assert (
            "Near matches on MCX: CRUDEOIL18NOV26FUT, CRUDEOIL18DEC26FUT, CRUDEOIL19JAN27FUT."
            in outcome.text
        )
        assert viz_sink.drain(drawn) == []
        assert broker.searched == [("CRUDE", "MCX")]

    def test_near_matches_stop_at_five(self, broker, monkeypatch):
        from services import search_service
        from services.agent.tools.near_month import MAX_NEAR_MATCHES, unknown_name

        rows = [{"symbol": f"SILVERX{index}FUT"} for index in range(8)] + [{"symbol": "XSILVER"}]
        monkeypatch.setattr(
            search_service,
            "search_symbols",
            lambda **_: (True, {"status": "success", "data": rows}, 200),
        )

        said = unknown_name("SILVERX", "MCX", "k")

        assert said.count("SILVERX") == 1 + MAX_NEAR_MATCHES
        assert "XSILVER" not in said

    def test_an_unknown_name_in_a_watchlist_is_named_once_with_its_near_matches(self, broker):
        context, _drawn = _drawing()

        said = _said(context, "market", "get_quotes", {"symbols": "MCX:CRUDE, NSE:SBIN, MCX:CRUDE"})

        assert said.count("CRUDE is neither a symbol listed on MCX") == 1
        assert "Near matches on MCX: CRUDEOIL18NOV26FUT" in said


class TestAnInstrumentListThatCannotAnswer:
    def test_an_exchange_with_no_instruments_loaded_says_the_list_is_not_ready(self, broker):
        def refused(**_: Any) -> Any:
            raise RetryAgentRun("Symbol USDINR not found on CDS.")

        broker.answers["get_quotes"] = refused
        context, drawn = _drawing()

        outcome = _run(context, "market", "get_quote", {"symbol": "USDINR", "exchange": "CDS"})

        assert outcome.is_error
        assert "Master contracts not ready: OpenAlgo holds no CDS instruments" in outcome.text
        assert "open the Master Contract page and choose Force Download" in outcome.text
        assert "neither a symbol" not in outcome.text
        assert broker.searched == []
        assert viz_sink.drain(drawn) == []

    def test_a_lookup_that_fails_says_so_rather_than_that_the_name_is_unknown(
        self, broker, monkeypatch
    ):
        from services import option_symbol_service

        def broken(*_: Any) -> Any:
            raise OperationalError("SELECT", {}, Exception("database is locked"))

        def refused(**_: Any) -> Any:
            raise RetryAgentRun("Symbol CRUDE not found on MCX.")

        monkeypatch.setattr(option_symbol_service, "upcoming_futures", broken)
        broker.answers["get_quotes"] = refused
        context, _drawn = _drawing()

        outcome = _run(context, "market", "get_quote", {"symbol": "CRUDE", "exchange": "MCX"})

        assert outcome.is_error
        assert "Master contract lookup failed for CRUDE on MCX" in outcome.text
        assert "neither a symbol" not in outcome.text

    def test_a_watchlist_on_an_unloaded_exchange_says_the_list_is_not_ready(self, broker):
        context, _drawn = _drawing()

        said = _said(context, "market", "get_quotes", {"symbols": "CDS:USDINR, NSE:SBIN"})

        assert said.count("Master contracts not ready: OpenAlgo holds no CDS instruments") == 1
