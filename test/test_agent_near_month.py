"""A bare underlying on a derivatives exchange is read as its near-month future.

"quote of CRUDEOIL" names no contract: MCX lists CRUDEOIL19DEC26FUT and the
months after it. The market data tools read such a name as the nearest
unexpired future, say so in their answer, and carry it on the card, while a
listed symbol and an index on its own exchange are never moved. The symbol
table here is the test database, seeded, and the clock is frozen.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace
from typing import Any

import pytest
from agno.exceptions import RetryAgentRun

from services.agent import viz_sink
from services.agent.frames import Viz
from services.agent.tools import SURFACE_CHAT, ToolContext, agno_available, snapshot_cards

pytestmark = pytest.mark.skipif(not agno_available(), reason="the agno package is not installed")

#: Each listed row: symbol, exchange, expiry and instrument type. The GOLD
#: family's other products expire before GOLD, so only an exact base match
#: lands on GOLD.
LISTED = [
    ("CRUDEOIL19DEC26FUT", "MCX", "19-DEC-26", "FUT"),
    ("CRUDEOIL19JAN27FUT", "MCX", "19-JAN-27", "FUT"),
    ("CRUDEOIL18NOV26FUT", "MCX", "18-NOV-26", "FUT"),
    ("GOLDPETAL31DEC26FUT", "MCX", "31-DEC-26", "FUT"),
    ("GOLDGUINEA31DEC26FUT", "MCX", "31-DEC-26", "FUT"),
    ("GOLDM05JAN27FUT", "MCX", "05-JAN-27", "FUT"),
    ("GOLD05FEB27FUT", "MCX", "05-FEB-27", "FUT"),
    ("NIFTY30DEC26FUT", "NFO", "30-DEC-26", "FUT"),
    ("NIFTY27JAN27FUT", "NFO", "27-JAN-27", "FUT"),
    ("NIFTY30DEC2624000CE", "NFO", "30-DEC-26", "CE"),
    ("SBIN", "NSE", "", "EQ"),
    ("NIFTY", "NSE_INDEX", "", "INDEX"),
]
TODAY = datetime(2026, 12, 11, 10, 0)
CRUDEOIL_NEAR = {
    "from": "CRUDEOIL",
    "symbol": "CRUDEOIL19DEC26FUT",
    "exchange": "MCX",
    "expiry": "19-DEC-26",
}


@pytest.fixture(scope="module")
def master():
    """The rows above in the test symbol table, removed afterwards."""
    from database.symbol import SymToken, db_session, init_db

    init_db()
    for symbol, exchange, expiry, kind in LISTED:
        if SymToken.query.filter_by(symbol=symbol, exchange=exchange).first() is None:
            db_session.add(
                SymToken(
                    symbol=symbol,
                    brsymbol=symbol,
                    name=symbol,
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
    for symbol, exchange, _expiry, _kind in LISTED:
        SymToken.query.filter_by(symbol=symbol, exchange=exchange).delete()
    db_session.commit()


def _frozen(moment: datetime) -> SimpleNamespace:
    """``datetime`` as the near-month lookup uses it, its clock stopped at ``moment``."""
    return SimpleNamespace(now=lambda tz=None: moment, strptime=datetime.strptime)


def _candles(**_: Any) -> dict[str, Any]:
    start = int(datetime(2026, 12, 11, 9, 0).timestamp())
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
            for index in range(3)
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
    from services import option_symbol_service, search_service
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
            for symbol, venue, _expiry, _kind in LISTED
            if venue == exchange and query in symbol
        ]
        return True, {"status": "success", "data": rows}, 200

    monkeypatch.setattr(OpenAlgoToolkit, "service_call", service_call)
    monkeypatch.setattr(search_service, "search_symbols", search)
    monkeypatch.setattr(option_symbol_service, "datetime", _frozen(TODAY))
    forget_previous_closes()
    yield state
    forget_previous_closes()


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


class TestABareUnderlyingIsItsNearMonth:
    def test_a_quote_of_crudeoil_is_its_near_month_future_and_says_so(self, broker):
        context, drawn = _drawing()

        said = _said(context, "market", "get_quote", {"symbol": "CRUDEOIL", "exchange": "MCX"})

        (asked,) = _read(broker, "get_quotes")
        assert (asked["symbol"], asked["exchange"]) == ("CRUDEOIL19DEC26FUT", "MCX")
        card = _card(drawn)
        assert card.title == "CRUDEOIL, near month: CRUDEOIL19DEC26FUT"
        assert card.source == "Quote CRUDEOIL19DEC26FUT"
        assert card.spec["args"] == {"symbol": "CRUDEOIL19DEC26FUT", "exchange": "MCX"}
        assert card.spec["data"]["symbol"] == "CRUDEOIL19DEC26FUT"
        assert card.spec["resolved"] == [CRUDEOIL_NEAR]
        assert (
            "CRUDEOIL on MCX is an underlying, not a contract: this is its near-month future "
            "CRUDEOIL19DEC26FUT (expiry 19-DEC-26), not a spot price."
        ) in said

    def test_depth_of_nifty_on_nfo_is_the_nifty_future_not_the_index(self, broker):
        context, drawn = _drawing()

        _said(context, "market", "get_depth", {"symbol": "NIFTY", "exchange": "NFO"})

        (asked,) = _read(broker, "get_depth")
        assert (asked["symbol"], asked["exchange"]) == ("NIFTY30DEC26FUT", "NFO")
        card = _card(drawn)
        assert card.title == "NIFTY, near month: NIFTY30DEC26FUT"
        assert card.spec["resolved"] == [
            {"from": "NIFTY", "symbol": "NIFTY30DEC26FUT", "exchange": "NFO", "expiry": "30-DEC-26"}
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
            {"symbol": "CRUDEOIL19DEC26FUT", "exchange": "MCX"},
            {"symbol": "GOLDM05JAN27FUT", "exchange": "MCX"},
            {"symbol": "SBIN", "exchange": "NSE"},
        ]
        card = _card(drawn)
        assert card.spec["resolved"] == [CRUDEOIL_NEAR]
        assert card.title == "Quotes CRUDEOIL19DEC26FUT, GOLDM05JAN27FUT, SBIN"
        assert "near-month future CRUDEOIL19DEC26FUT" in said

    @pytest.mark.parametrize(
        ("toolkit", "tool"), [("market", "get_history"), ("viz", "plot_price_chart")]
    )
    def test_a_chart_of_crudeoil_is_the_near_months_candles(self, broker, toolkit, tool):
        context, drawn = _drawing()

        said = _said(
            context, toolkit, tool, {"symbol": "CRUDEOIL", "exchange": "MCX", "interval": "15m"}
        )

        fetched = [kwargs for kwargs in _read(broker, "get_history") if kwargs["interval"] == "15m"]
        assert fetched and fetched[0]["symbol"] == "CRUDEOIL19DEC26FUT"
        card = _card(drawn)
        assert card.kind == "candles"
        assert card.title == "CRUDEOIL, near month: CRUDEOIL19DEC26FUT MCX 15m"
        assert card.spec["symbol"] == "CRUDEOIL19DEC26FUT"
        assert card.spec["resolved"] == [CRUDEOIL_NEAR]
        assert "not a spot price" in said


class TestTheNearMonthRolls:
    def test_the_day_after_expiry_reads_the_next_contract(self, broker, monkeypatch):
        from services import option_symbol_service

        monkeypatch.setattr(option_symbol_service, "datetime", _frozen(datetime(2026, 12, 20, 9)))
        context, drawn = _drawing()

        _said(context, "market", "get_quote", {"symbol": "CRUDEOIL", "exchange": "MCX"})

        assert _card(drawn).spec["args"]["symbol"] == "CRUDEOIL19JAN27FUT"

    def test_on_expiry_day_the_expiring_contract_is_still_read(self, broker, monkeypatch):
        from services import option_symbol_service

        monkeypatch.setattr(option_symbol_service, "datetime", _frozen(datetime(2026, 12, 19, 23)))
        context, drawn = _drawing()

        _said(context, "market", "get_quote", {"symbol": "CRUDEOIL", "exchange": "MCX"})

        assert _card(drawn).spec["args"]["symbol"] == "CRUDEOIL19DEC26FUT"

    def test_gold_reads_only_a_gold_future_never_goldm_or_goldpetal(self, broker):
        context, drawn = _drawing()

        _said(context, "market", "get_quote", {"symbol": "GOLD", "exchange": "MCX"})

        assert _card(drawn).spec["args"]["symbol"] == "GOLD05FEB27FUT"


class TestAListedOrUnknownNameIsNotMoved:
    @pytest.mark.parametrize(
        ("symbol", "exchange"),
        [("CRUDEOIL19DEC26FUT", "MCX"), ("NIFTY30DEC2624000CE", "NFO"), ("SBIN", "NSE")],
    )
    def test_a_listed_symbol_is_read_as_given(self, broker, monkeypatch, symbol, exchange):
        from services.agent.tools import near_month

        looked: list[str] = []
        monkeypatch.setattr(
            near_month, "find_near_month_futures", lambda name, _venue: looked.append(name)
        )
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
            "Near matches on MCX: CRUDEOIL19DEC26FUT, CRUDEOIL19JAN27FUT, CRUDEOIL18NOV26FUT."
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

    def test_an_unknown_name_in_a_watchlist_is_named_with_its_near_matches(self, broker):
        context, _drawn = _drawing()

        said = _said(context, "market", "get_quotes", {"symbols": "MCX:CRUDE, NSE:SBIN, MCX:CRUDE"})

        assert said.count("CRUDE is neither a symbol listed on MCX") == 1
        assert "Near matches on MCX: CRUDEOIL19DEC26FUT" in said
