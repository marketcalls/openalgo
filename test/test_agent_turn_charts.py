"""One answer draws at most ``MAX_TURN_CHARTS`` charts, live as in the stored turn.

A ``get_history`` scan of six symbols used to draw six charts on screen while the
stored turn kept four, so a reload lost two. The turn's sink now counts its
charts against the same constant the stored turn keeps, and the tool whose
chart is left out says so in one line rather than claiming a chart.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from services.agent import viz_sink
from services.agent.frames import Viz
from services.agent.tools import SURFACE_CHAT, ToolContext, agno_available, snapshot_cards

pytestmark = pytest.mark.skipif(not agno_available(), reason="the agno package is not installed")

SYMBOLS = ("INFY", "SBIN", "TCS", "WIPRO", "HDFCBANK", "ITC")


def _candles(**_: Any) -> dict[str, Any]:
    start = int(datetime(2026, 12, 11, 9, 15, tzinfo=ZoneInfo("Asia/Kolkata")).timestamp())
    bars = [
        {"timestamp": start + 900 * i, "open": 10.0, "high": 11.0, "low": 9.0, "close": 10.5}
        for i in range(3)
    ]
    return {"status": "success", "data": bars}


ANSWERS: dict[str, Any] = {
    "get_history": _candles,
    "get_intervals": {"status": "success", "data": {"minutes": ["15m"], "days": ["D"]}},
    "get_quotes": {"status": "success", "data": {"ltp": 10.5, "prev_close": 10.0}},
}


@pytest.fixture
def broker(monkeypatch):
    """Every symbol is listed and the services answer from :data:`ANSWERS`."""
    from services.agent.tools import market
    from services.agent.tools.base import OpenAlgoToolkit
    from services.agent.tools.price_reference import forget_previous_closes

    state = SimpleNamespace(calls=[])

    def service_call(_kit, function, *_args, **kwargs):
        name = getattr(function, "__name__", "")
        state.calls.append((name, kwargs))
        answer = ANSWERS[name]
        return answer(**kwargs) if callable(answer) else answer

    monkeypatch.setattr(OpenAlgoToolkit, "service_call", service_call)
    monkeypatch.setattr(market, "is_listed", lambda _symbol, _exchange: True)
    forget_previous_closes()
    yield state
    forget_previous_closes()


class Turn:
    """One chat turn's context, its tools run as the bridge runs them, its frames drained."""

    def __init__(self) -> None:
        self.sink = viz_sink.new_sink()
        context = ToolContext(api_key="k", surface=SURFACE_CHAT, user_id="alice")
        extras = {viz_sink.SINK_KEY: self.sink, snapshot_cards.KEY: snapshot_cards.SnapshotCards()}
        self.context = replace(context, extras=extras)
        self.frames: list[Any] = []

    def said(self, toolkit: str, tool: str, arguments: dict[str, Any]) -> str:
        from services.agent import tools as agent_tools
        from services.agent.engines import bridge_tools

        (kit,) = agent_tools.build_toolkits(self.context, only={toolkit})
        function = bridge_tools.prepare(kit.get_functions()[tool])
        outcome = bridge_tools.run_function(function, dict(arguments))
        self.frames.extend(viz_sink.drain(self.sink))
        assert not outcome.is_error, outcome.text
        return outcome.text

    def history(self, symbol: str) -> str:
        return self.said(
            "market", "get_history", {"symbol": symbol, "exchange": "NSE", "interval": "15m"}
        )

    def charts(self) -> list[Viz]:
        return [frame for frame in self.frames if isinstance(frame, Viz)]


def _left_out(symbol: str) -> str:
    return (
        f"The chart for {symbol} is left out: an answer shows at most "
        f"{viz_sink.MAX_TURN_CHARTS} charts."
    )


class TestAnAnswerDrawsAtMostFourCharts:
    def test_a_history_scan_of_six_draws_four_and_names_the_two_left_out(self, broker):
        turn = Turn()

        said = [turn.history(symbol) for symbol in SYMBOLS]

        assert [chart.spec["symbol"] for chart in turn.charts()] == list(SYMBOLS[:4])
        assert viz_sink.MAX_TURN_CHARTS == 4
        for text in said[:4]:
            assert text.rstrip().endswith(snapshot_cards.CHART_SHOWN)
        for symbol, text in zip(SYMBOLS[4:], said[4:], strict=True):
            assert _left_out(symbol) in text
            assert snapshot_cards.CHART_SHOWN not in text

    def test_plot_price_chart_past_the_cap_is_left_out_before_reading_candles(self, broker):
        turn = Turn()
        for symbol in SYMBOLS[:4]:
            turn.history(symbol)
        read_before = len(broker.calls)

        said = turn.said(
            "viz", "plot_price_chart", {"symbol": "ITC", "exchange": "NSE", "interval": "15m"}
        )

        assert len(turn.charts()) == 4
        assert [name for name, _ in broker.calls[read_before:]] == []
        assert _left_out("ITC") in said

    def test_an_instrument_card_past_the_cap_says_it_is_left_out(self, broker):
        turn = Turn()
        for symbol in SYMBOLS[:4]:
            turn.history(symbol)

        said = turn.said(
            "instrument",
            "show_instrument",
            {"symbol": "ITC", "exchange": "NSE", "interval": "15m"},
        )

        assert len(turn.charts()) == 4
        assert (
            "The instrument card for ITC is left out: an answer shows at most "
            f"{viz_sink.MAX_TURN_CHARTS} charts." in said
        )
        assert "could not be delivered to this surface" not in said

    def test_data_cards_and_sign_in_cards_are_not_counted_as_charts(self):
        sink = viz_sink.new_sink()

        def drew(kind: str) -> bool:
            return viz_sink.emit(sink, tool="t", kind=kind, spec={}, title="", source="")

        assert all(drew("candles") for _ in range(viz_sink.MAX_TURN_CHARTS))
        assert drew(viz_sink.SNAPSHOT_KIND)
        assert drew(viz_sink.CONNECTOR_CARD)
        assert not drew("candles")


class TestAnEngineTurnDrawsAtMostFourCharts:
    """Claude Code and Codex run the tools through a bridge session, whose sink is
    shared by its workers; it counts the turn's charts as a chat turn's sink does."""

    def test_six_history_calls_draw_four_and_name_the_two_left_out(self, broker):
        from services.agent.engines import bridge_host

        context = ToolContext(api_key="k", conversation_id=7, surface=SURFACE_CHAT, user_id="alice")
        context = replace(context, extras={snapshot_cards.KEY: snapshot_cards.SnapshotCards()})
        bridge_host.stop()
        session = bridge_host.open_session(context)
        said: list[str] = []
        charts: list[Viz] = []
        try:
            for seq, symbol in enumerate(SYMBOLS, start=1):
                arguments = {"symbol": symbol, "exchange": "NSE", "interval": "15m"}
                outcome = session.run_call(bridge_host.BridgeCall(seq, "get_history", arguments))
                assert not outcome.is_error, outcome.text
                said.append(outcome.text)
                frames = session.take_frames("get_history", arguments)
                charts.extend(frame for frame in frames if isinstance(frame, Viz))
        finally:
            session.close()
            bridge_host.stop()

        assert [chart.spec["symbol"] for chart in charts] == list(SYMBOLS[:4])
        for symbol, text in zip(SYMBOLS[4:], said[4:], strict=True):
            assert _left_out(symbol) in text
            assert snapshot_cards.CHART_SHOWN not in text

    def test_workers_racing_for_the_last_chart_draw_exactly_four(self):
        import threading
        import time

        from services.agent.engines.bridge_host import _SharedSink

        class _SlowCount(_SharedSink):
            """Each read of the count lets the other workers run before it answers."""

            @property
            def charts(self) -> int:
                time.sleep(0.005)
                return self._count

            @charts.setter
            def charts(self, value: int) -> None:
                self._count = value

        sink = _SlowCount()
        start = threading.Barrier(8)
        drawn: list[bool] = []

        def draw() -> None:
            start.wait()
            drawn.append(viz_sink.emit(sink, tool="t", kind="candles", spec={}))

        workers = [threading.Thread(target=draw) for _ in range(8)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()

        assert drawn.count(True) == viz_sink.MAX_TURN_CHARTS
        assert sink.charts == viz_sink.MAX_TURN_CHARTS


class TestTheStoredTurnKeepsWhatTheTurnDrew:
    def test_the_stored_cap_is_the_live_cap(self):
        from blueprints.agent import MAX_STORED_VIZ

        assert MAX_STORED_VIZ == viz_sink.MAX_TURN_CHARTS

    def test_a_sign_in_card_after_four_charts_is_kept(self):
        from blueprints.agent import _TurnRecorder

        recorder = _TurnRecorder()
        for _ in range(viz_sink.MAX_TURN_CHARTS):
            recorder.observe(
                {"type": "viz", "kind": "candles", "spec": {}, "title": "", "source": ""}
            )
        card = {
            "type": "viz",
            "kind": viz_sink.CONNECTOR_CARD,
            "spec": {},
            "title": "",
            "source": "",
        }
        recorder.observe(card)

        kept = recorder.sidecar()
        assert card in kept
        assert sum(entry.get("kind") == "candles" for entry in kept) == viz_sink.MAX_TURN_CHARTS
