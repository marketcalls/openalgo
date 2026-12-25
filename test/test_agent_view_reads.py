"""Reading a view: what each registry read answers, and when a kept answer is served.

Every server read is run through its real tool with the broker's services
replaced, so the outline the model's guide teaches is checked against what the
route really sends, and every market card comes back through the same path the
browser uses. A data tool's own card holds what its read answers. Nothing here
reaches a broker or the symbol database.
"""

from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from agent_engines_harness import wait_until
from events import AlertRaisedEvent, OrderEvent
from events.order_events import OrderPlacedEvent
from sqlalchemy.exc import OperationalError

from services.agent import bots, data_text, view_reads, views, viz_sink
from services.agent.frames import Viz
from services.agent.tools import SURFACE_CHAT, ToolContext, agno_available, snapshot_cards
from services.agent.tools.market import IST
from utils.event_bus import bus

pytestmark = pytest.mark.skipif(not agno_available(), reason="the agno package is not installed")

#: The built-in bot on a new install: every toolkit and connector.
BUILTIN = bots.Bot(id=None, name=bots.BUILTIN_NAME)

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
    "null": type(None),
}


def _is_a(value: Any, kind: str) -> bool:
    """Whether a value is of one JSON type; a boolean is not a number."""
    if isinstance(value, bool):
        return kind == "boolean"
    return isinstance(value, _JSON_TYPES[kind])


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
            kinds = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
            assert any(_is_a(data[field], kind) for kind in kinds), (
                f"{name}.{field} is {data[field]!r}, not {schema['type']}"
            )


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
        answer = view_reads.read(_context(), BUILTIN, name, args)

        assert answer.data["kind"] == name
        assert fields <= set(answer.data["spec"])
        assert answer.data["title"] and answer.data["source"]
        assert answer.source == views.subject_of(views.VIEWS[name], args)

    def test_a_tool_that_draws_no_card_is_a_read_with_no_data(self, broker):
        broker.answers["get_multiquotes"] = {"status": "success", "results": []}
        broker.answers["get_symbol_info"] = {"status": "success", "data": {}}
        with pytest.raises(views.ViewRefused) as refused:
            view_reads.read(_context(), BUILTIN, "payoff", {"legs": [LEG]})
        assert refused.value.status == 422


class TestTheHistoryRead:
    """The candles carry the price their line is coloured against, as the chart's do."""

    def _read(self, **args: Any) -> Any:
        asked = {**INFY, "interval": "5m", "start_date": "2026-12-07", "end_date": "2026-12-11"}
        return view_reads.read(_context(), BUILTIN, "history", {**asked, **args}).data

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
        first = view_reads.read(_context(), BUILTIN, "funds", {})
        broker.analyze = True
        analyzer = view_reads.read(_context(), BUILTIN, "funds", {})
        broker.analyze = False
        again = view_reads.read(_context(), BUILTIN, "funds", {})

        assert [first.cached, analyzer.cached, again.cached] == [False, False, True]
        assert len(_called(broker, "get_funds")) == 2

    def test_a_paper_bot_never_gets_the_live_answer(self, broker):
        view_reads.read(_context(), BUILTIN, "funds", {})
        paper = view_reads.read(_context(), replace(BUILTIN, paper=True), "funds", {})

        assert paper.cached is False
        assert len(_called(broker, "get_funds")) == 2

    def test_a_read_whose_mode_cannot_be_read_is_not_kept(self, broker, monkeypatch):
        from database import settings_db

        def unreadable() -> bool:
            raise OperationalError("SELECT", {}, Exception("locked"))

        monkeypatch.setattr(settings_db, "get_analyze_mode", unreadable)
        answers = [view_reads.read(_context(), BUILTIN, "funds", {}) for _ in range(2)]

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
            answers.append(view_reads.read(_context(), BUILTIN, "funds", {}))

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


def _order_events() -> list[type[OrderEvent]]:
    found: list[type[OrderEvent]] = []
    kinds: list[type[OrderEvent]] = [OrderEvent]
    while kinds:
        for kind in kinds.pop().__subclasses__():
            if kind is not AlertRaisedEvent:
                found.append(kind)
                kinds.append(kind)
    return sorted(found, key=lambda kind: kind.topic)


@pytest.fixture
def clock(monkeypatch):
    """The time view reads see; it moves only when a test moves it."""
    now = SimpleNamespace(at=1_000_000.0)
    monkeypatch.setattr(
        view_reads, "time", SimpleNamespace(time=lambda: now.at, monotonic=lambda: now.at)
    )
    return now


@pytest.fixture
def unheard(monkeypatch):
    """No order event heard yet, as at app start before the subscribers are wired."""
    topics = sorted(view_reads._order_topics())
    was_heard = view_reads._hearing_orders.is_set()

    def deaf() -> None:
        for topic in topics:
            bus.unsubscribe(topic, view_reads._on_order)

    deaf()
    monkeypatch.setattr(view_reads, "_hearing_orders", threading.Event())
    yield
    deaf()
    if was_heard:
        for topic in topics:
            bus.subscribe(topic, view_reads._on_order, name="AgentViewReads", critical=True)


def _fresh(name: str, args: dict[str, Any] | None = None) -> bool:
    return not view_reads.read(_context(), BUILTIN, name, args or {}).cached


class TestAnOrderMakesTheAccountReadsFresh:
    """Positions, funds and the books change with every order, so a kept read of
    them ends with the next order event; a market read is kept on."""

    def test_the_walk_finds_every_order_event_a_trader_meets(self):
        topics = {kind.topic for kind in _order_events()}
        assert {
            "order.placed",
            "order.modified",
            "order.cancelled",
            "orders.all_cancelled",
            "position.closed",
            "basket.completed",
            "split.completed",
            "options.completed",
            "multiorder.completed",
            "order.update",
            "sandbox.order_filled",
            "sandbox.auto_squareoff",
            "gtt.triggered",
        } <= topics

    @pytest.mark.parametrize("kind", _order_events(), ids=lambda kind: kind.topic)
    def test_every_order_event_ends_the_kept_positions(self, broker, clock, kind):
        view_reads.read(_context(), BUILTIN, "positions", {})
        assert not _fresh("positions")

        bus.publish(kind())

        assert wait_until(lambda: _fresh("positions"), 5)

    def test_every_account_read_ends_and_market_reads_stay(self, broker, clock):
        account = ["positions", "holdings", "order_book", "trade_book", "funds"]
        with_positions = {"legs": [LEG], "include_open_positions": True}
        for name in account:
            view_reads.read(_context(), BUILTIN, name, {})
        view_reads.read(_context(), BUILTIN, "payoff", with_positions)
        view_reads.read(_context(), BUILTIN, "payoff", {"legs": [LEG]})
        view_reads.read(_context(), BUILTIN, "quotes", INFY)

        bus.publish(OrderPlacedEvent(symbol="SBIN", exchange="NSE", orderid="1001"))

        assert wait_until(lambda: _fresh("positions"), 5)
        assert [_fresh(name) for name in account[1:]] == [True] * 4
        assert _fresh("payoff", with_positions)
        assert not _fresh("payoff", {"legs": [LEG]})
        assert not _fresh("quotes", INFY)

    def test_a_read_just_after_an_order_is_not_kept_until_the_fill_settles(self, broker, clock):
        view_reads.forget_account()
        clock.at += view_reads.ORDER_SETTLE_S - 1

        assert [_fresh("positions"), _fresh("positions")] == [True, True]

        clock.at += 1
        assert [_fresh("positions"), _fresh("positions")] == [True, False]

    def test_a_read_that_waited_on_another_while_an_order_landed_is_not_kept(
        self, broker, clock, monkeypatch
    ):
        held = view_reads._flights.try_hold

        @contextmanager
        def order_lands_while_waiting(key: str, timeout: float):
            view_reads.forget_account()
            with held(key, timeout=timeout) as first:
                yield first

        monkeypatch.setattr(view_reads._flights, "try_hold", order_lands_while_waiting)
        assert _fresh("holdings")
        monkeypatch.setattr(view_reads._flights, "try_hold", held)

        clock.at += view_reads.ORDER_SETTLE_S
        assert [_fresh("holdings"), _fresh("holdings")] == [True, False]

    def test_the_app_hears_orders_from_its_start(self, monkeypatch):
        import subscribers

        heard: list[bool] = []
        monkeypatch.setattr(bus, "subscribe", lambda *_args, **_kwargs: None)
        monkeypatch.setattr(view_reads, "hear_orders", lambda: heard.append(True))

        subscribers.register_all()

        assert heard == [True]

    def test_an_order_before_the_first_account_read_is_heard(self, broker, clock, unheard):
        view_reads.hear_orders()

        bus.publish(OrderPlacedEvent(symbol="SBIN", exchange="NSE", orderid="1001"))

        assert wait_until(lambda: view_reads._last_order_at == clock.at, 5)
        assert [_fresh("holdings"), _fresh("holdings")] == [True, True]

    @pytest.mark.parametrize("forget", ["forget_account", "clear_cache"])
    def test_a_read_running_when_the_account_changed_is_not_kept(self, broker, clock, forget):
        entered = threading.Event()
        release = threading.Event()
        answers: list[Any] = []

        def slow_funds(**_: Any) -> dict[str, Any]:
            entered.set()
            assert release.wait(10)
            return ANSWERS["get_funds"]

        broker.answers["get_funds"] = slow_funds
        running = threading.Thread(
            target=lambda: answers.append(view_reads.read(_context(), BUILTIN, "funds", {}))
        )
        running.start()
        try:
            assert entered.wait(10)
            getattr(view_reads, forget)()
            clock.at += view_reads.ORDER_SETTLE_S
        finally:
            release.set()
            running.join(10)

        assert not running.is_alive()
        assert [answer.cached for answer in answers] == [False]
        broker.answers["get_funds"] = ANSWERS["get_funds"]
        assert _fresh("funds")
        assert len(_called(broker, "get_funds")) == 2


NO_ACCOUNT = replace(BUILTIN, toolkits=frozenset({"option_viz", "market", "options"}))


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
        "args",
        [{"include_open_positions": True}, {"legs": [LEG], "include_open_positions": True}],
        ids=["open positions", "added"],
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
        OptionVizToolkit(context).plot_payoff(include_open_positions=True)
        assert len(_called(broker, "get_positionbook")) == 1


SBIN = {"symbol": "SBIN", "exchange": "NSE"}
#: Each data tool that draws its card: its toolkit, its arguments, its read and the read's.
SNAPSHOT_TOOLS: dict[str, tuple[str, dict[str, Any], str, dict[str, Any]]] = {
    "get_quote": ("market", INFY, "quotes", INFY),
    "get_quotes": (
        "market",
        {"symbols": "NSE:INFY, NSE:SBIN"},
        "multi_quotes",
        {"symbols": [INFY, SBIN]},
    ),
    "get_depth": ("market", INFY, "depth", INFY),
    "get_funds": ("account", {}, "funds", {}),
    "get_positions": ("account", {}, "positions", {}),
    "get_holdings": ("account", {}, "holdings", {}),
    "get_orderbook": ("account", {}, "order_book", {}),
}


def _drawing(cards: bool = True, sink: bool = True) -> tuple[ToolContext, list[Any]]:
    """A page turn's context: a viz sink and, unless a chat app started it, the card record."""
    drawn: list[Any] = viz_sink.new_sink()
    extras: dict[str, Any] = {}
    if sink:
        extras[viz_sink.SINK_KEY] = drawn
    if cards:
        extras[snapshot_cards.KEY] = snapshot_cards.SnapshotCards()
    return replace(_context(), extras=extras), drawn


def _said(context: ToolContext, tool: str, arguments: dict[str, Any]) -> str:
    from services.agent import tools as agent_tools
    from services.agent.engines import bridge_tools

    toolkit = SNAPSHOT_TOOLS[tool][0]
    (kit,) = agent_tools.build_toolkits(context, only={toolkit})
    function = kit.get_functions()[tool]
    outcome = bridge_tools.run_function(bridge_tools.prepare(function), dict(arguments))
    assert not outcome.is_error, outcome.text
    return outcome.text


def _cards(drawn: list[Any]) -> list[Viz]:
    frames = viz_sink.drain(drawn)
    assert all(isinstance(frame, Viz) for frame in frames)
    return [frame for frame in frames if isinstance(frame, Viz)]


class TestADataToolDrawsItsCard:
    """Each data tool draws one card of what its registry read answers, and says so."""

    @pytest.mark.parametrize("tool", sorted(SNAPSHOT_TOOLS))
    def test_its_card_holds_what_the_read_answers_and_its_answer_says_so(self, broker, tool):
        _toolkit, arguments, read, read_args = SNAPSHOT_TOOLS[tool]
        context, drawn = _drawing()
        before = time.time()

        said = _said(context, tool, arguments)

        (card,) = _cards(drawn)
        answer = view_reads.read(_context(), BUILTIN, read, read_args)
        assert card.kind == snapshot_cards.SNAPSHOT_KIND
        assert card.spec["read"] == read and card.spec["args"] == read_args
        assert card.spec["data"] == answer.data
        assert card.spec["mode"] == "live"
        assert before <= card.spec["as_of"] <= time.time()
        assert card.title == card.source == answer.source
        assert said.endswith("\n" + snapshot_cards.CARD_SHOWN)
        assert view_reads.unwrap(said.removesuffix(snapshot_cards.CARD_SHOWN)) == answer.data

    @pytest.mark.parametrize("tool", sorted(SNAPSHOT_TOOLS))
    def test_its_display_argument_is_documented(self, broker, tool):
        from services.agent import tools as agent_tools
        from services.agent.engines import bridge_tools

        (kit,) = agent_tools.build_toolkits(_context(), only={SNAPSHOT_TOOLS[tool][0]})
        parameters = bridge_tools.prepare(kit.get_functions()[tool]).parameters
        display = parameters["properties"]["display"]

        assert "card" in display.get("description", "")
        assert "display" not in parameters.get("required", [])

    def test_the_same_read_draws_one_card_per_answer(self, broker):
        context, drawn = _drawing()

        first = _said(context, "get_quote", INFY)
        again = _said(context, "get_quote", INFY)
        other = _said(context, "get_quote", SBIN)

        cards = _cards(drawn)
        assert [card.spec["args"] for card in cards] == [INFY, SBIN]
        for said in (first, again, other):
            assert said.endswith(snapshot_cards.CARD_SHOWN)

    @pytest.mark.parametrize("display", [False, "false", "no"])
    def test_display_false_draws_no_card_and_adds_nothing(self, broker, display):
        context, drawn = _drawing()

        said = _said(context, "get_quote", {**INFY, "display": display})

        assert _cards(drawn) == []
        assert snapshot_cards.CARD_SHOWN not in said
        assert view_reads.unwrap(said)["quote"]["ltp"] == 1520.5

    @pytest.mark.parametrize(
        ("cards", "sink"),
        [(False, True), (True, False), (False, False)],
        ids=["chat app", "no sink", "neither"],
    )
    def test_a_turn_that_shows_no_card_is_not_told_of_one(self, broker, cards, sink):
        context, drawn = _drawing(cards=cards, sink=sink)

        said = _said(context, "get_funds", {})

        assert _cards(drawn) == []
        assert snapshot_cards.CARD_SHOWN not in said

    def test_a_quote_that_came_back_empty_draws_no_card(self, broker):
        broker.answers["get_quotes"] = {"status": "success", "data": {}}
        context, drawn = _drawing()

        said = _said(context, "get_quote", INFY)

        assert _cards(drawn) == []
        assert snapshot_cards.CARD_SHOWN not in said

    def test_an_empty_position_book_is_still_drawn(self, broker):
        broker.answers["get_positionbook"] = {"status": "success", "data": []}
        context, drawn = _drawing()

        said = _said(context, "get_positions", {})

        (card,) = _cards(drawn)
        assert card.spec["data"]["count"] == 0
        assert said.endswith(snapshot_cards.CARD_SHOWN)

    def test_the_card_says_when_it_shows_the_sandbox(self, broker):
        broker.analyze = True
        context, drawn = _drawing()

        _said(context, "get_funds", {})

        (card,) = _cards(drawn)
        assert card.spec["mode"] == "analyze"
        assert card.spec["data"]["mode"] == "analyze"

    def test_a_view_read_draws_no_card_and_its_answer_is_bare(self, broker):
        context, drawn = _drawing()
        record = context.extras[snapshot_cards.KEY]

        answer = view_reads.read(context, BUILTIN, "quotes", INFY)

        assert answer.data["quote"]["ltp"] == 1520.5
        assert _cards(drawn) == []
        assert record.claim("quotes", INFY)


def _ran(context: ToolContext, toolkit: str, tool: str, arguments: dict[str, Any]) -> str:
    from services.agent import tools as agent_tools
    from services.agent.engines import bridge_tools

    (kit,) = agent_tools.build_toolkits(context, only={toolkit})
    function = kit.get_functions()[tool]
    outcome = bridge_tools.run_function(bridge_tools.prepare(function), dict(arguments))
    assert not outcome.is_error, outcome.text
    return outcome.text


#: A range of intraday candles, as both chart tools are asked for it.
RANGE = {**INFY, "interval": "5m", "start_date": "2026-12-07", "end_date": "2026-12-11"}


def _daily_reads(state: SimpleNamespace) -> list[dict[str, Any]]:
    return [kwargs for kwargs in _called(state, "get_history") if kwargs["interval"] == "D"]


class TestGetHistoryChartsItsRange:
    """``get_history`` draws its range as the chart ``plot_price_chart`` draws, once an answer."""

    def test_its_chart_is_the_price_charts_and_its_answer_says_so(self, broker):
        charted, by_chart = _drawing()
        read, by_history = _drawing()

        _ran(charted, "viz", "plot_price_chart", RANGE)
        said = _ran(read, "market", "get_history", RANGE)

        (expected,) = _cards(by_chart)
        (card,) = _cards(by_history)
        assert card.kind == "candles"
        assert card.spec == expected.spec
        assert (card.title, card.source) == (expected.title, expected.source)
        assert card.spec["bar_count"] == 5
        assert card.spec["reference_source"] == "previous_close"
        assert said.endswith("\n" + snapshot_cards.CHART_SHOWN)
        assert view_reads.unwrap(said.removesuffix(snapshot_cards.CHART_SHOWN))["rows_total"] == 5

    def test_its_display_argument_is_documented(self, broker):
        from services.agent import tools as agent_tools
        from services.agent.engines import bridge_tools

        (kit,) = agent_tools.build_toolkits(_context(), only={"market"})
        parameters = bridge_tools.prepare(kit.get_functions()["get_history"]).parameters

        assert "chart" in parameters["properties"]["display"].get("description", "")
        assert "display" not in parameters.get("required", [])

    def test_the_same_range_is_charted_once_per_answer(self, broker):
        context, drawn = _drawing()

        first = _ran(context, "market", "get_history", RANGE)
        again = _ran(context, "market", "get_history", RANGE)
        daily = _ran(context, "market", "get_history", {**RANGE, "interval": "D"})

        cards = _cards(drawn)
        assert [card.spec["interval"] for card in cards] == ["5m", "D"]
        for said in (first, again, daily):
            assert said.endswith(snapshot_cards.CHART_SHOWN)

    def test_a_range_the_price_chart_drew_is_not_charted_again(self, broker):
        context, drawn = _drawing()

        _ran(context, "viz", "plot_price_chart", {**RANGE, "chart_type": "line"})
        said = _ran(context, "market", "get_history", RANGE)

        (card,) = _cards(drawn)
        assert card.spec["chart_type"] == "line"
        assert said.endswith(snapshot_cards.CHART_SHOWN)

    def test_display_false_charts_nothing_and_reads_no_previous_close(self, broker):
        context, drawn = _drawing()

        said = _ran(context, "market", "get_history", {**RANGE, "display": False})

        assert _cards(drawn) == []
        assert snapshot_cards.CHART_SHOWN not in said
        assert _daily_reads(broker) == []
        assert view_reads.unwrap(said)["rows_total"] == 5

    def test_a_range_with_no_candles_charts_nothing(self, broker):
        broker.answers["get_history"] = {"status": "success", "data": []}
        context, drawn = _drawing()

        said = _ran(context, "market", "get_history", RANGE)

        assert _cards(drawn) == []
        assert snapshot_cards.CHART_SHOWN not in said

    @pytest.mark.parametrize(
        ("cards", "sink"),
        [(False, True), (True, False)],
        ids=["chat app", "no sink"],
    )
    def test_a_turn_that_shows_no_card_charts_nothing(self, broker, cards, sink):
        context, drawn = _drawing(cards=cards, sink=sink)

        said = _ran(context, "market", "get_history", RANGE)

        assert _cards(drawn) == []
        assert snapshot_cards.CHART_SHOWN not in said
        assert _daily_reads(broker) == []

    def test_a_view_read_of_the_range_charts_nothing(self, broker):
        context, drawn = _drawing()

        answer = view_reads.read(context, BUILTIN, "history", RANGE)

        assert answer.data["rows_total"] == 5
        assert _cards(drawn) == []
        assert _ran(context, "market", "get_history", RANGE).endswith(snapshot_cards.CHART_SHOWN)
        assert len(_cards(drawn)) == 1


#: Tonight's MCX instruments: the nearest listed future of each, as the contract
#: lookup tools name it.
CRUDEOIL = {"symbol": "CRUDEOIL19DEC26FUT", "exchange": "MCX"}
NATURALGAS = {"symbol": "NATURALGAS26DEC26FUT", "exchange": "MCX"}
GOLDM = {"symbol": "GOLDM05JAN27FUT", "exchange": "MCX"}
SILVERM = {"symbol": "SILVERM27FEB27FUT", "exchange": "MCX"}


class TestAnMcxFutureDrawsItsCard:
    """The cards on MCX futures, whose session runs to 23:30 IST."""

    def test_a_quote_of_crudeoil_is_a_quote_card_on_mcx(self, broker):
        context, drawn = _drawing()

        said = _said(context, "get_quote", CRUDEOIL)

        (card,) = _cards(drawn)
        assert card.spec["read"] == "quotes" and card.spec["args"] == CRUDEOIL
        assert (card.spec["data"]["symbol"], card.spec["data"]["exchange"]) == (
            "CRUDEOIL19DEC26FUT",
            "MCX",
        )
        assert card.title == "Quote CRUDEOIL19DEC26FUT"
        assert said.endswith(snapshot_cards.CARD_SHOWN)

    def test_depth_of_naturalgas_is_a_depth_card_on_mcx(self, broker):
        context, drawn = _drawing()

        _said(context, "get_depth", NATURALGAS)

        (card,) = _cards(drawn)
        assert card.spec["read"] == "depth" and card.spec["args"] == NATURALGAS
        assert card.spec["data"]["depth"]["bids"] == [{"price": 1520, "quantity": 5}]

    def test_a_depth_card_sent_as_text_carries_its_price_totals_and_both_sides(self, broker):
        context, drawn = _drawing()

        _said(context, "get_depth", NATURALGAS)

        (card,) = _cards(drawn)
        (text,) = data_text.tables_drawn([card.to_dict()])
        assert "LTP 1,520.5; total buy quantity 5; total sell quantity 7" in text
        assert "**Bids**\n\n| Price | Quantity |\n|---|---|\n| 1,520 | 5 |" in text
        assert "**Asks**\n\n| Price | Quantity |\n|---|---|\n| 1,521 | 7 |" in text

    def test_quotes_of_three_commodities_are_one_watchlist_card(self, broker):
        context, drawn = _drawing()

        _said(
            context,
            "get_quotes",
            {"symbols": "MCX:CRUDEOIL19DEC26FUT, MCX:GOLDM05JAN27FUT, MCX:SILVERM27FEB27FUT"},
        )

        (card,) = _cards(drawn)
        assert card.spec["read"] == "multi_quotes"
        assert card.spec["args"] == {"symbols": [CRUDEOIL, GOLDM, SILVERM]}
        assert [(row["symbol"], row["exchange"]) for row in card.spec["data"]["results"]] == [
            (pair["symbol"], pair["exchange"]) for pair in (CRUDEOIL, GOLDM, SILVERM)
        ]

    def test_a_15_minute_goldm_history_is_a_candles_chart(self, broker):
        broker.answers["get_intervals"] = {
            "status": "success",
            "data": {"minutes": ["1m", "5m", "15m"], "hours": ["1h"], "days": ["D"]},
        }
        context, drawn = _drawing()

        said = _ran(context, "market", "get_history", {**GOLDM, "interval": "15m"})

        (card,) = _cards(drawn)
        assert card.kind == "candles" and card.title == "GOLDM05JAN27FUT MCX 15m"
        assert (card.spec["symbol"], card.spec["exchange"], card.spec["interval"]) == (
            "GOLDM05JAN27FUT",
            "MCX",
            "15m",
        )
        assert said.endswith(snapshot_cards.CHART_SHOWN)

    def test_a_bare_commodity_name_is_read_as_its_near_month_future(self, broker, monkeypatch):
        from services import option_symbol_service
        from services.agent.tools import market

        due = datetime(2026, 12, 19).date()
        monkeypatch.setattr(market, "is_listed", lambda symbol, _exchange: symbol.endswith("FUT"))
        monkeypatch.setattr(
            option_symbol_service,
            "upcoming_futures",
            lambda name, _exchange, _today: (
                [{**CRUDEOIL, "expiry": "19-DEC-26", "expiry_date": due}]
                if name == "CRUDEOIL"
                else []
            ),
        )
        context, drawn = _drawing()

        _said(context, "get_quote", {"symbol": "CRUDEOIL", "exchange": "MCX"})

        (asked,) = _called(broker, "get_quotes")
        assert (asked["symbol"], asked["exchange"]) == (CRUDEOIL["symbol"], "MCX")
        (card,) = _cards(drawn)
        assert card.spec["args"] == CRUDEOIL

    def test_a_read_the_service_refuses_draws_no_card(self, broker):
        from agno.exceptions import RetryAgentRun

        from services.agent import tools as agent_tools
        from services.agent.engines import bridge_tools

        def refused(**_: Any) -> Any:
            raise RetryAgentRun("Symbol CRUDEOIL not found on MCX.")

        broker.answers["get_quotes"] = refused
        context, drawn = _drawing()
        (kit,) = agent_tools.build_toolkits(context, only={"market"})

        outcome = bridge_tools.run_function(
            bridge_tools.prepare(kit.get_functions()["get_quote"]),
            {"symbol": "CRUDEOIL", "exchange": "MCX"},
        )

        assert outcome.is_error
        assert _cards(drawn) == []
        assert snapshot_cards.CARD_SHOWN not in outcome.text
