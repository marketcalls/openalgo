"""Reading a view: what each registry read answers, and when a kept answer is served.

Every server read is run through its real tool with the broker's services
replaced, so the outline the model's guide teaches is checked against what the
route really sends, and every market card comes back through the same path the
browser uses. Nothing here reaches a broker or the symbol database.
"""

from __future__ import annotations

import threading
from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from agent_engines_harness import wait_until
from sqlalchemy.exc import OperationalError

from services.agent import bots, view_reads, views
from services.agent.tools import SURFACE_CHAT, ToolContext, agno_available
from services.agent.tools.market import IST

pytestmark = pytest.mark.skipif(not agno_available(), reason="the agno package is not installed")

FUNDS = {
    "availablecash": "1000.00",
    "collateral": "0.00",
    "m2mrealized": "0.00",
    "m2munrealized": "0.00",
    "utiliseddebits": "0.00",
}
SESSION = datetime(2026, 12, 11, 9, 15, tzinfo=IST)


def _epoch(moment: datetime) -> int:
    return int(moment.timestamp())


def _candles(start: datetime, closes: list[float], step: timedelta) -> list[dict[str, Any]]:
    return [
        {
            "timestamp": _epoch(start + step * index),
            "open": close - 0.5,
            "high": close + 1,
            "low": close - 1,
            "close": close,
            "volume": 10,
        }
        for index, close in enumerate(closes)
    ]


INTRADAY = _candles(SESSION - timedelta(days=1), [1290.0, 1295.0], timedelta(minutes=5)) + (
    _candles(SESSION, [1305.0, 1312.0, 1322.0], timedelta(minutes=5))
)
DAILY = _candles(SESSION - timedelta(days=3), [1296.0, 1298.0, 1300.0], timedelta(days=1))


def _history(interval: str = "D", **_: Any) -> dict[str, Any]:
    if interval == "D":
        return {"status": "success", "data": DAILY}
    return {"status": "success", "data": INTRADAY}


def _quotes(symbols: list[dict[str, str]], **_: Any) -> dict[str, Any]:
    return {
        "status": "success",
        "results": [
            {
                "symbol": pair["symbol"],
                "exchange": pair["exchange"],
                "data": {"ltp": 120.0 if pair["exchange"] == "NFO" else 24010.0, "prev_close": 100},
            }
            for pair in symbols
        ],
    }


ANSWERS: dict[str, Any] = {
    "get_funds": {"status": "success", "data": FUNDS},
    "get_positionbook": {
        "status": "success",
        "data": [
            {
                "symbol": "SBIN",
                "exchange": "NSE",
                "product": "MIS",
                "quantity": "10",
                "average_price": "800.00",
                "ltp": "805.00",
                "pnl": "50.00",
            }
        ],
    },
    "get_holdings": {
        "status": "success",
        "data": {
            "holdings": [
                {"symbol": "INFY", "exchange": "NSE", "product": "CNC", "quantity": 5, "pnl": 100.0}
            ],
            "statistics": {"totalholdingvalue": 8000, "totalprofitandloss": 100},
        },
    },
    "get_orderbook": {
        "status": "success",
        "data": {
            "orders": [
                {
                    "orderid": "1",
                    "symbol": "SBIN",
                    "exchange": "NSE",
                    "action": "BUY",
                    "quantity": "1",
                    "price": 0,
                    "order_status": "complete",
                    "timestamp": "10:00:00",
                }
            ],
            "statistics": {"total_buy_orders": 1},
        },
    },
    "get_tradebook": {
        "status": "success",
        "data": [
            {
                "orderid": "1",
                "symbol": "SBIN",
                "exchange": "NSE",
                "action": "BUY",
                "quantity": 1,
                "average_price": 800.0,
                "trade_value": 800.0,
                "timestamp": "10:00:00",
            }
        ],
    },
    "get_quotes": {
        "status": "success",
        "data": {
            "ltp": 1520.5,
            "open": 1500,
            "high": 1530,
            "low": 1495,
            "prev_close": 1498,
            "volume": 10,
            "bid": 1520,
            "ask": 1521,
            "oi": 0,
        },
    },
    "get_multiquotes": _quotes,
    "get_depth": {
        "status": "success",
        "data": {
            "bids": [{"price": 1520, "quantity": 5}],
            "asks": [{"price": 1521, "quantity": 7}],
            "ltp": 1520.5,
            "totalbuyqty": 5,
            "totalsellqty": 7,
        },
    },
    "get_history": _history,
    "get_intervals": {
        "status": "success",
        "data": {"minutes": ["1m", "5m"], "hours": ["1h"], "days": ["D"]},
    },
    "get_expiry_dates": {"status": "success", "data": ["30-DEC-26", "27-JAN-27"]},
    "search_symbols": {
        "status": "success",
        "data": [{"symbol": "RELIANCE", "exchange": "NSE", "name": "RELIANCE INDUSTRIES"}],
    },
    "get_option_chain": {
        "status": "success",
        "underlying": "NIFTY",
        "underlying_ltp": 24000,
        "expiry_date": "30DEC26",
        "atm_strike": 24000,
        "chain": [
            {
                "strike": 24000,
                "ce": {"symbol": "NIFTY30DEC2624000CE", "ltp": 1, "oi": 10},
                "pe": {"symbol": "NIFTY30DEC2624000PE", "ltp": 2, "oi": 20},
            }
        ],
    },
    "get_option_greeks": {
        "status": "success",
        "symbol": "NIFTY30DEC2624000CE",
        "implied_volatility": 12.5,
        "greeks": {"delta": 0.5, "gamma": 0.001, "theta": -5, "vega": 10},
    },
    "get_straddle_chart_data": {
        "status": "success",
        "data": {
            "series": [
                {
                    "time": _epoch(SESSION),
                    "atm_strike": 24000,
                    "straddle": 300.0,
                    "ce_price": 150.0,
                    "pe_price": 150.0,
                    "spot": 24010.0,
                }
            ]
        },
    },
    "get_symbol_info": {
        "status": "success",
        "data": {
            "symbol": "NIFTY30DEC2624000CE",
            "exchange": "NFO",
            "lotsize": 75,
            "strike": 24000,
            "expiry": "30-DEC-26",
            "instrumenttype": "CE",
            "name": "NIFTY",
        },
    },
    "calculate_synthetic_future": {"status": "success", "synthetic_future_price": 24020.0},
    "get_available_strikes": [23900.0, 24000.0, 24100.0],
    "get_timings": {"status": "success", "data": []},
    "check_holiday": {"status": "success", "data": {"is_holiday": False}},
}

INFY = {"symbol": "INFY", "exchange": "NSE"}
LEG = {"symbol": "NIFTY30DEC2624000CE", "exchange": "NFO", "action": "SELL", "quantity": 75}
ARGS: dict[str, dict[str, Any]] = {
    "quotes": INFY,
    "multi_quotes": {"symbols": [INFY]},
    "depth": INFY,
    "history": {**INFY, "interval": "D"},
    "intervals": {},
    "expiries": {"symbol": "NIFTY", "exchange": "NFO", "instrument_type": "options"},
    "symbol_search": {"query": "RELIANCE"},
    "option_chain": {"underlying": "NIFTY", "exchange": "NSE_INDEX", "expiry_date": "30-DEC-26"},
    "option_greeks": {"symbol": "NIFTY30DEC2624000CE", "exchange": "NFO"},
    "oi_by_strike": {"underlying": "NIFTY", "exchange": "NSE_INDEX", "expiry_date": "30-DEC-26"},
    "combined_premium": {
        "underlying": "NIFTY",
        "exchange": "NSE_INDEX",
        "expiry_date": "30-DEC-26",
    },
    "positions": {},
    "holdings": {},
    "order_book": {},
    "trade_book": {},
    "funds": {},
}


@pytest.fixture
def broker(monkeypatch):
    """Every service a read reaches answers from :data:`ANSWERS`, and is counted."""
    from database import settings_db
    from services.agent.tools import live, market, option_viz
    from services.agent.tools.base import OpenAlgoToolkit
    from services.agent.tools.price_reference import forget_previous_closes

    state = SimpleNamespace(calls=[], answers=dict(ANSWERS), analyze=False)

    def service_call(_kit, function, *_args, **kwargs):
        name = getattr(function, "__name__", "")
        state.calls.append((name, kwargs))
        answer = state.answers[name]
        return answer(**kwargs) if callable(answer) else answer

    monkeypatch.setattr(OpenAlgoToolkit, "service_call", service_call)
    for module in (market, live, option_viz):
        monkeypatch.setattr(module, "is_listed", lambda _symbol, _exchange: True)
    monkeypatch.setattr(settings_db, "get_analyze_mode", lambda: state.analyze)
    view_reads.clear_cache()
    forget_previous_closes()
    yield state
    view_reads.clear_cache()
    forget_previous_closes()


def _context() -> ToolContext:
    return ToolContext(api_key="k", surface=SURFACE_CHAT, user_id="alice", trading_enabled=False)


def _called(state: SimpleNamespace, name: str) -> list[dict[str, Any]]:
    return [kwargs for called, kwargs in state.calls if called == name]


_JSON_TYPES: dict[str, type | tuple[type, ...]] = {
    "array": list,
    "object": dict,
    "string": str,
    "integer": int,
    "number": (int, float),
    "boolean": bool,
}


class TestEveryServerReadAnswersItsOutline:
    """The outline in the model's guide is what the route really sends."""

    def test_every_server_read_is_covered_here(self):
        served = {name for name, view in views.VIEWS.items() if view.served == "server"}
        assert set(ARGS) == served

    @pytest.mark.parametrize("name", sorted(ARGS))
    def test_the_answer_has_every_outlined_field_of_its_type(self, broker, name):
        view = views.VIEWS[name]
        data = view_reads._run(_context(), view, ARGS[name])

        assert isinstance(data, dict)
        for field, schema in view.output["properties"].items():
            assert field in data, f"{name} answers no {field}; it answers {sorted(data)}"
            kind = _JSON_TYPES[schema["type"]]
            assert isinstance(data[field], kind) and not (
                isinstance(data[field], bool) and schema["type"] != "boolean"
            ), f"{name}.{field} is {data[field]!r}, not {schema['type']}"


class TestAMarketCardComesBackThroughARead:
    """A market component reads the card its tool draws, through the viz sink."""

    @pytest.mark.parametrize(
        ("name", "args", "fields"),
        [
            ("candles", {**INFY, "interval": "D"}, {"bars", "reference_close", "summary"}),
            ("payoff", {"legs": [LEG]}, {"legs", "spot", "underlying"}),
            ("live_combo", {"legs": [LEG]}, {"legs", "formula", "market"}),
            ("live_quotes", {"symbols": [INFY]}, {"instruments", "subscribe", "market"}),
        ],
    )
    def test_the_card_spec_comes_back(self, broker, name, args, fields):
        answer = view_reads.read(_context(), bots.BUILTIN, name, args)

        assert answer.data["kind"] == name
        assert fields <= set(answer.data["spec"])
        assert answer.data["title"] and answer.data["source"]
        assert answer.source == views.subject_of(views.VIEWS[name], args)

    def test_a_tool_that_draws_no_card_is_a_read_with_no_data(self, broker):
        broker.answers["get_multiquotes"] = {"status": "success", "results": []}
        broker.answers["get_symbol_info"] = {"status": "success", "data": {}}
        with pytest.raises(views.ViewRefused) as refused:
            view_reads.read(_context(), bots.BUILTIN, "payoff", {"legs": [LEG]})
        assert refused.value.status == 422


class TestTheHistoryRead:
    """The candles carry the price their line is coloured against, as the chart's do."""

    def _read(self, **args: Any) -> Any:
        asked = {**INFY, "interval": "5m", "start_date": "2026-12-07", "end_date": "2026-12-11"}
        return view_reads.read(_context(), bots.BUILTIN, "history", {**asked, **args}).data

    def test_intraday_candles_are_measured_against_the_previous_session_close(self, broker):
        data = self._read()

        assert (data["reference_close"], data["reference_source"]) == (1300.0, "previous_close")
        (daily,) = [
            kwargs for kwargs in _called(broker, "get_history") if kwargs["interval"] == "D"
        ]
        assert daily["end_date"] == "2026-12-10"

    def test_daily_candles_are_measured_against_their_first_close(self, broker):
        data = self._read(interval="D")
        assert (data["reference_close"], data["reference_source"]) == (1296.0, "first_bar")

    def test_no_candles_answer_no_reference(self, broker):
        broker.answers["get_history"] = {"status": "success", "data": []}
        data = self._read()
        assert (data["reference_close"], data["reference_source"]) == (None, None)

    def test_one_session_is_the_last_session_that_traded(self, broker):
        data = self._read(sessions=1)

        assert [candle["timestamp"][:10] for candle in data["candles"]] == ["2026-12-11"] * 3
        assert data["rows_total"] == 3
        assert data["summary"]["first_open"] == 1304.5
        assert data["reference_close"] == 1300.0

    def test_the_previous_close_is_read_once_for_a_page_of_reads(self, broker):
        self._read()
        self._read(sessions=1)
        self._read(start_date="2026-12-09")

        daily = [kwargs for kwargs in _called(broker, "get_history") if kwargs["interval"] == "D"]
        assert len(daily) == 1

    @pytest.mark.parametrize("sessions", [0, 61, 1.5])
    def test_sessions_outside_one_to_sixty_are_refused(self, broker, sessions):
        with pytest.raises(views.ViewRefused) as refused:
            self._read(sessions=sessions)
        assert refused.value.status == 422


class TestAKeptAnswer:
    def test_it_is_never_served_across_a_mode(self, broker):
        first = view_reads.read(_context(), bots.BUILTIN, "funds", {})
        broker.analyze = True
        analyzer = view_reads.read(_context(), bots.BUILTIN, "funds", {})
        broker.analyze = False
        again = view_reads.read(_context(), bots.BUILTIN, "funds", {})

        assert [first.cached, analyzer.cached, again.cached] == [False, False, True]
        assert len(_called(broker, "get_funds")) == 2

    def test_a_paper_bot_never_gets_the_live_answer(self, broker):
        view_reads.read(_context(), bots.BUILTIN, "funds", {})
        paper = view_reads.read(_context(), replace(bots.BUILTIN, paper=True), "funds", {})

        assert paper.cached is False
        assert len(_called(broker, "get_funds")) == 2

    def test_a_read_whose_mode_cannot_be_read_is_not_kept(self, broker, monkeypatch):
        from database import settings_db

        def unreadable() -> bool:
            raise OperationalError("SELECT", {}, Exception("locked"))

        monkeypatch.setattr(settings_db, "get_analyze_mode", unreadable)
        answers = [view_reads.read(_context(), bots.BUILTIN, "funds", {}) for _ in range(2)]

        assert [answer.cached for answer in answers] == [False, False]
        assert len(_called(broker, "get_funds")) == 2


class TestOneReadAtATime:
    def _waiting(self) -> int:
        return sum(entry.refs for entry in view_reads._flights._entries.values())

    def test_two_reads_of_one_view_at_once_reach_the_broker_once(self, broker):
        entered = threading.Event()
        release = threading.Event()

        def slow_funds(**_: Any) -> dict[str, Any]:
            entered.set()
            assert release.wait(10)
            return ANSWERS["get_funds"]

        broker.answers["get_funds"] = slow_funds
        answers: list[Any] = []

        def read() -> None:
            answers.append(view_reads.read(_context(), bots.BUILTIN, "funds", {}))

        first = threading.Thread(target=read)
        second = threading.Thread(target=read)
        first.start()
        assert entered.wait(10)
        second.start()
        try:
            assert wait_until(lambda: self._waiting() == 2, 10)
        finally:
            release.set()
            first.join(10)
            second.join(10)

        assert len(_called(broker, "get_funds")) == 1
        assert sorted(answer.cached for answer in answers) == [False, True]
        assert answers[0].data == answers[1].data


NO_ACCOUNT = replace(bots.BUILTIN, toolkits=frozenset({"option_viz", "market", "options"}))


class TestThePositionBookNeedsTheAccountSwitch:
    @pytest.mark.parametrize(
        "args", [{}, {"legs": [LEG], "include_open_positions": True}], ids=["no legs", "added"]
    )
    def test_a_payoff_read_on_the_position_book_is_refused(self, broker, args):
        with pytest.raises(views.ViewRefused) as refused:
            view_reads.read(_context(), NO_ACCOUNT, "payoff", args)

        assert (refused.value.status, refused.value.state) == (403, "off")
        assert "account tools off" in refused.value.message
        assert _called(broker, "get_positionbook") == []

    def test_a_payoff_of_named_legs_is_drawn(self, broker):
        answer = view_reads.read(_context(), NO_ACCOUNT, "payoff", {"legs": [LEG]})
        assert answer.data["kind"] == "payoff"
        assert _called(broker, "get_positionbook") == []

    @pytest.mark.parametrize(
        "args", [{}, {"legs": [LEG], "include_open_positions": True}], ids=["no legs", "added"]
    )
    def test_the_model_tool_reads_no_position_book_either(self, broker, args):
        from agno.exceptions import RetryAgentRun

        from services.agent import viz_sink
        from services.agent.tools.option_viz import OptionVizToolkit

        context = ToolContext(
            api_key="k",
            surface=SURFACE_CHAT,
            toolkits=NO_ACCOUNT.toolkits,
            extras={viz_sink.SINK_KEY: viz_sink.new_sink()},
        )
        with pytest.raises(RetryAgentRun) as refused:
            OptionVizToolkit(context).plot_payoff(**args)

        assert "account tools off" in str(refused.value)
        assert _called(broker, "get_positionbook") == []

    def test_with_the_account_switch_on_the_model_tool_reads_it(self, broker):
        from services.agent import viz_sink
        from services.agent.tools.option_viz import OptionVizToolkit

        context = ToolContext(
            api_key="k", surface=SURFACE_CHAT, extras={viz_sink.SINK_KEY: viz_sink.new_sink()}
        )
        OptionVizToolkit(context).plot_payoff()
        assert len(_called(broker, "get_positionbook")) == 1
