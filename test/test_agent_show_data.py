"""``show_data``: a read's result is kept and labelled, and drawn by name as the view its shape calls for."""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any

import pytest
from test_agent_data_shapes import option_chain
from test_agent_flagship_parity import MODEL_KINDS, ApiChat, EngineChat, chat  # noqa: F401

from services.agent import chat_bridge, data_results, data_shapes, data_text, prompts, viz_sink
from services.agent.data_table import IST
from services.agent.frames import Viz
from services.agent.tools import ToolContext, agno_available

pytestmark = pytest.mark.skipif(not agno_available(), reason="the agno package is not installed")

GAINERS = {
    "status": "success",
    "data": [
        {"symbol": "SBIN", "ltp": 812.5, "change_pct": 2.4},
        {"symbol": "TCS", "ltp": 4100.0, "change_pct": -1.1},
        {"symbol": "INFY", "ltp": 1890.0, "change_pct": 0.6},
    ],
}
QUOTED = [{"symbol": "SBIN", "ltp": 812.5}, {"symbol": "TCS", "ltp": 4100.0}]
CHAIN = [
    {"strike": 24000, "ce": {"ltp": 120.5}, "pe": {"ltp": 80.25}},
    {"strike": 24100, "ce": {"ltp": 70.0}, "pe": {"ltp": 130.0}},
]
#: A connector's records as a page or a query sends them: names once, then rows.
COLUMNS_ROWS = {"columns": ["symbol", "ltp"], "rows": [["SBIN", 812.5], ["TCS", 4100.0]]}
CONNECTOR = {"ok": True, "server": "exdata", "tool": "movers"}
LABEL = re.compile(r'<tool_result result="(r\d+-[a-z]{3})"')

TAG = "kqd"
R1, R2 = f"r1-{TAG}", f"r2-{TAG}"


def block(payload: Any, tool: str = "top_movers", failed: bool = False) -> str:
    return prompts.wrap_tool_result(tool, json.dumps(payload), failed=failed)


def connector_block(content: Any) -> str:
    """A connector read's block as the MCP toolkit answers: the server's answer inside its page."""
    page = {"ok": True, "server": "exdata", "tool": "holders", "page": 1, "pages": 1}
    return block({**page, "content": content}, tool="call_mcp_tool")


def turn() -> tuple[ToolContext, list[Any], data_results.TurnResults]:
    sink = viz_sink.new_sink()
    results = data_results.TurnResults(TAG)
    context = ToolContext(
        api_key="k",
        user_id="u",
        extras={viz_sink.SINK_KEY: sink, data_results.KEY: results},
    )
    return context, sink, results


def drawn(sink: list[Any]) -> Viz:
    """The one view frame a call queued."""
    (frame,) = viz_sink.drain(sink)
    assert isinstance(frame, Viz)
    return frame


def show(context: ToolContext, *args: Any, **kwargs: Any) -> str:
    from services.agent.tools.show_data import ShowDataToolkit

    return ShowDataToolkit(context).show_data(*args, **kwargs)


class TestKeepingResults:
    def test_each_read_is_kept_and_labelled_in_order_with_the_turn_s_letters(self) -> None:
        results = data_results.TurnResults(TAG)

        first = results.stamp("top_movers", block(GAINERS), {"exchange": "NSE"})
        second = results.stamp(
            "get_funds", block({"data": {"availablecash": 1000.0}}, tool="get_funds")
        )

        assert first.startswith(f'<tool_result result="{R1}" tool="top_movers">')
        assert second.startswith(f'<tool_result result="{R2}" tool="get_funds">')
        kept = results.get(R1)
        assert kept is not None and kept.payload == GAINERS and kept.tool == "top_movers"
        assert results.labels() == [R1, R2]

    def test_each_turn_draws_its_own_three_letters(self) -> None:
        tags = {data_results.TurnResults().tag for _ in range(40)}

        assert all(re.fullmatch(r"[bcdfghjkmnpqrstvwxz]{3}", tag) for tag in tags)
        assert len(tags) > 1
        with pytest.raises(ValueError, match="three lowercase letters"):
            data_results.TurnResults("R1")

    def test_the_line_a_read_adds_after_its_card_is_left_as_it_is(self) -> None:
        results = data_results.TurnResults(TAG)

        stamped = results.stamp("get_quotes", block(GAINERS) + "\nA card shows these figures.")

        assert stamped.endswith("</tool_result>\nA card shows these figures.")
        assert results.get(R1) is not None

    @pytest.mark.parametrize(
        ("result", "payload"),
        [
            (
                block({"status": "success", "message": "no figures here"}),
                {"status": "success", "message": "no figures here"},
            ),
            (prompts.wrap_tool_result("t", "not json"), None),
        ],
    )
    def test_a_read_with_no_table_of_figures_is_labelled_too(
        self, result: str, payload: Any
    ) -> None:
        results = data_results.TurnResults(TAG)

        stamped = results.stamp("t", result)

        assert LABEL.match(stamped)
        kept = results.get(R1)
        assert kept is not None and kept.payload == payload and kept.cut is None

    @pytest.mark.parametrize(
        ("tool", "payload", "cut"),
        [
            ("t", {"ok": True, "truncated": True, "rows": [[1]]}, "the tool cut its answer short"),
            (
                "get_history",
                {"rows_total": 261, "rows_omitted": 172, "candles": [{"close": 1.0}]},
                "the read left 172 rows out",
            ),
            (
                "get_quotes",
                {"results": QUOTED, "results_omitted": 2},
                "the read left 2 results out",
            ),
            (
                "option_chain",
                {"chain": CHAIN, "strikes_omitted": 10},
                "the read left 10 strikes out",
            ),
            (
                "call_mcp_tool",
                {**CONNECTOR, "page": 2, "pages": 3, "content": {"data": COLUMNS_ROWS}},
                "it is page 2 of 3 of the connector's answer",
            ),
            (
                "call_mcp_tool",
                {**CONNECTOR, "query": "over 150 rows of data", **COLUMNS_ROWS, "more": True},
                "more rows matched the query than it returned",
            ),
            (
                "get_history",
                {"rows_total": 52, "rows_omitted": 0, "candles": [{"close": 1.0}]},
                None,
            ),
            ("get_history", {"rows_omitted": True, "candles": [{"close": 1.0}]}, None),
            ("call_mcp_tool", {**CONNECTOR, "page": 1, "pages": 1, "content": {"x": 1}}, None),
        ],
    )
    def test_a_read_that_says_it_left_rows_out_is_kept_with_what_it_left_out(
        self, tool: str, payload: dict[str, Any], cut: str | None
    ) -> None:
        results = data_results.TurnResults(TAG)

        results.stamp(tool, block(payload, tool=tool))

        kept = results.get(R1)
        assert kept is not None and kept.cut == cut

    @pytest.mark.parametrize(
        "result",
        [
            block(GAINERS, failed=True),
            prompts.wrap_web_result("duckduckgo", json.dumps(GAINERS)),
            "plain text",
            {"not": "a string"},
        ],
    )
    def test_a_failure_or_a_web_page_is_not_kept(self, result: Any) -> None:
        results = data_results.TurnResults(TAG)

        assert results.stamp("t", result) == result
        assert results.labels() == []

    def test_show_data_s_own_answer_is_never_kept(self) -> None:
        results = data_results.TurnResults(TAG)

        results.stamp("show_data", block(GAINERS))

        assert results.labels() == []

    def test_a_turn_keeps_at_most_its_cap(self) -> None:
        results = data_results.TurnResults(TAG)
        for _ in range(data_results.MAX_RESULTS + 2):
            results.stamp("t", block(GAINERS))

        assert len(results.labels()) == data_results.MAX_RESULTS

    @pytest.mark.parametrize(
        "label",
        ["r0-kqd", "R1-kqd", "r1-kqd ", "r99999-kqd", "r1", "r1-kq", "r1-xyz", "1", "", None, 3],
    )
    def test_only_this_turn_s_exact_label_finds_a_result(self, label: Any) -> None:
        results = data_results.TurnResults(TAG)
        results.stamp("t", block(GAINERS))

        assert results.get(label) is None
        assert results.get(R1) is not None

    def test_a_label_of_another_turn_reads_as_from_elsewhere(self) -> None:
        results = data_results.TurnResults(TAG)

        assert results.from_elsewhere("r1-xyz")
        assert not results.from_elsewhere(R1)
        assert not results.from_elsewhere("web_search")

    def test_the_recorder_keeps_what_the_tool_answered_and_names_it_by_its_symbol(self) -> None:
        results = data_results.TurnResults(TAG)
        hook = data_results.recorder(results)

        answered = hook("get_history", lambda **_: block(GAINERS), {"symbol": "SBIN", "days": 5})

        assert LABEL.match(answered)
        kept = results.get(R1)
        assert kept is not None and kept.name == "SBIN"
        assert kept.arguments == {"symbol": "SBIN", "days": 5}

    def test_the_recorder_reads_a_call_through_the_directory_as_the_tool_it_runs(self) -> None:
        results = data_results.TurnResults(TAG)
        hook = data_results.recorder(results)

        hook(
            "call_tool",
            lambda **_: block(GAINERS),
            {"name": "get_history", "arguments": {"symbol": "TCS"}},
        )

        kept = results.get(R1)
        assert kept is not None and (kept.tool, kept.name) == ("get_history", "TCS")

    def test_a_connector_read_keeps_the_shape_its_manifest_names(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from services.agent.mcp import modules

        class Server:
            def shape_of(self, tool: str) -> str | None:
                return {"holders": "ranking"}.get(tool)

        servers = {"exdata": (None, Server())}
        monkeypatch.setattr(modules, "module_server", servers.get)
        results = data_results.TurnResults(TAG)
        hook = data_results.recorder(results)
        holders = {"data": [{"category": "Promoters", "share_pct": 50.3}]}
        reads = [
            ("call_mcp_tool", {"server": "ExData", "tool": "holders"}),
            ("call_mcp_tool", {"server": "exdata", "tool": "unnamed"}),
            ("call_mcp_tool", {"server": "custom", "tool": "holders"}),
            ("holders", {}),
        ]

        for function, arguments in reads:
            hook(function, lambda **_: block(holders), arguments)

        assert [kept.hint for label in results.labels() if (kept := results.get(label))] == [
            "ranking",
            None,
            None,
            None,
        ]

    def test_the_recorder_never_keeps_a_tool_that_changes_something(self) -> None:
        results = data_results.TurnResults(TAG)
        hook = data_results.recorder(results, changing={"place_order"})

        answered = hook("place_order", lambda **_: block({"data": {"orderid": 1, "qty": 5}}), {})

        assert not LABEL.match(answered) and results.labels() == []


class TestShowData:
    def test_a_kept_result_is_drawn_from_its_stored_figures(self) -> None:
        context, sink, results = turn()
        results.stamp("top_movers", block(GAINERS))

        answer = show(context, "ranking", R1, {"value": "ltp"}, title="By price")

        frame = drawn(sink)
        assert frame.kind == data_shapes.VIEW_KIND
        assert frame.title == "By price"
        assert frame.spec["view"] == "rank_bars"
        assert frame.spec["chart"]["values"] == [4100.0, 1890.0, 812.5]
        assert frame.spec["sources"] == [{"label": R1, "tool": "top_movers", "name": "top_movers"}]
        assert "4100" not in answer and "rank_bars" in answer

    def test_the_description_says_when_values_are_drawn_rather_than_ranked(self) -> None:
        from services.agent.tools.show_data import SHOW_DESCRIPTION

        assert "values (one figure across categories in the order read" in SHOW_DESCRIPTION

    def test_a_platform_read_s_money_is_in_rupees(self) -> None:
        context, sink, results = turn()
        rows = [{"symbol": "SBIN", "pnl": 120.0}, {"symbol": "TCS", "pnl": 80.0}]
        results.stamp("get_holdings", block({"data": rows}, tool="get_holdings"))

        show(context, "ranking", R1, {"value": "pnl"})

        spec = drawn(sink).spec
        assert spec["chart"]["currency"] == "INR"
        assert spec["table"]["columns"][1]["currency"] == "INR"

    def test_a_read_s_exchange_sets_the_session_it_is_in_progress_for(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from services.agent import data_shapes

        today = 1_797_489_000.0
        monkeypatch.setattr(data_shapes, "_now", lambda: today + 8 * 3600)
        monkeypatch.setattr(
            data_shapes,
            "_session_window",
            lambda day, exchange: (
                (datetime(2026, 12, 17, 9, tzinfo=IST), datetime(2026, 12, 17, 23, 55, tzinfo=IST))
                if exchange == "MCX"
                else None
            ),
            raising=False,
        )
        context, sink, results = turn()
        bars = [
            {"timestamp": today - (2 - i) * 86400 - 12 * 3600 + 9 * 3600, "volume": 5.0 + i}
            for i in range(3)
        ]
        results.stamp(
            "get_history",
            block({"status": "success", "data": bars}, tool="get_history"),
            {"symbol": "CRUDEOIL", "exchange": "MCX"},
        )

        show(context, "series", R1)

        assert drawn(sink).spec["chart"]["forecast_from"] == "2026-12-17"

    def test_a_connector_s_money_that_names_no_currency_carries_none(self) -> None:
        context, sink, results = turn()
        rows = [{"symbol": "AAPL", "pnl": 120.0}, {"symbol": "MSFT", "pnl": 80.0}]
        results.stamp("call_mcp_tool", connector_block({"data": rows}), {"tool": "pnl"})

        show(context, "ranking", R1, {"value": "pnl"})

        assert drawn(sink).spec["chart"]["currency"] is None

    def test_a_result_that_does_not_fit_is_a_table_that_says_why(self) -> None:
        context, sink, results = turn()
        results.stamp("top_movers", block(GAINERS))

        answer = show(context, "composition", R1)

        frame = drawn(sink)
        assert frame.spec["view"] == "table" and frame.spec["asked"] == "composition"
        assert frame.spec["reason"].startswith("it does not fit parts of a whole")
        assert "table_because" in answer

    def test_a_connector_s_prose_is_never_drawn_and_its_page_is_no_figure(self) -> None:
        from agno.exceptions import RetryAgentRun

        context, sink, results = turn()
        results.stamp("call_mcp_tool", connector_block("Margins should hold."), {"tool": "note"})
        results.stamp("call_mcp_tool", connector_block({"pe": 22.41}), {"tool": "pe"})

        with pytest.raises(RetryAgentRun, match="holds no rows to draw"):
            show(context, "auto", R1)
        show(context, "auto", R2)

        frame = drawn(sink)
        assert frame.spec["view"] == "hero"
        assert [column["key"] for column in frame.spec["table"]["columns"]] == ["pe"]

    def test_a_view_has_room_of_its_own_after_the_reads_drew_their_charts(self) -> None:
        context, sink, results = turn()
        results.stamp("top_movers", block(GAINERS))
        assert isinstance(sink, viz_sink.VizSink)
        while sink.claim_chart():
            pass

        drawn_now = [show(context, "ranking", R1, {"value": "ltp"}) for _ in range(5)]

        assert data_shapes.VIEW_KIND == viz_sink.DATA_VIEW_KIND
        assert len(viz_sink.drain(sink)) == viz_sink.MAX_TURN_VIEWS
        assert drawn_now[-1].count("left out: an answer shows at most 4 views") == 1
        assert "The the" not in drawn_now[-1]

    def test_auto_draws_the_shape_the_connector_names(self) -> None:
        context, sink, results = turn()
        holders = {
            "data": [{"category": "FII", "share_pct": 40.0}, {"category": "DII", "share_pct": 60.0}]
        }
        read = connector_block(holders)
        results.stamp("call_mcp_tool", read, {"tool": "holders"}, hint="ranking")
        results.stamp("call_mcp_tool", read, {"tool": "holders"})

        show(context, "auto", R1)
        hinted = drawn(sink)
        show(context, "auto", R2)
        detected = drawn(sink)

        assert (hinted.spec["shape"], hinted.spec["view"]) == ("ranking", "rank_bars")
        assert hinted.spec["chart"]["values"] == [60.0, 40.0]
        assert (detected.spec["shape"], detected.spec["view"]) == ("composition", "donut")

    def test_two_results_are_drawn_together(self) -> None:
        context, sink, results = turn()
        day = 86_400
        for symbol, closes in (("SBIN", [800.0, 840.0]), ("TCS", [4000.0, 3800.0])):
            rows = [
                {"timestamp": 1_735_689_600 + i * day, "close": c} for i, c in enumerate(closes)
            ]
            hook = data_results.recorder(results)
            hook("get_history", lambda rows=rows, **_: block({"data": rows}), {"symbol": symbol})

        show(context, "series", [R1, R2])

        frame = drawn(sink)
        chart = frame.spec["chart"]
        assert [line["name"] for line in chart["series"]] == ["SBIN", "TCS"]
        assert [line["values"] for line in chart["series"]] == [[100.0, 105.0], [100.0, 95.0]]

    @pytest.mark.parametrize(
        ("arguments", "says"),
        [
            (
                {"shape": "ranking", "source": "r9-kqd"},
                f"This turn's results: {R1} (top_movers top_movers).",
            ),
            (
                {"shape": "ranking", "source": "r1-xyz"},
                "r1-xyz is a result of an earlier turn or another chat, and only what this "
                "turn read is drawn.",
            ),
            (
                {"shape": "ranking", "source": "web_search"},
                "Figures from a web page, the operator or your own working are drawn with "
                "read_ui_guide then render_ui, citing the page in WebSources",
            ),
            ({"shape": "pie", "source": R1}, "is not a shape"),
            ({"shape": "ranking", "source": [R1] * 6}, "a list of 1 to 5"),
            (
                {"shape": "ranking", "source": R1, "options": {"values_typed": [1, 2]}},
                "never figures",
            ),
            ({"shape": "ranking", "source": R1, "options": {"value": 5}}, "name one column"),
            ({"shape": "ranking", "source": R1, "options": {"limit": 99}}, "from 1 to 25"),
            ({"shape": "ranking", "source": R1, "options": {"sort": "up"}}, "desc or asc"),
        ],
    )
    def test_a_call_it_cannot_draw_is_refused_with_what_to_send(
        self, arguments: dict[str, Any], says: str
    ) -> None:
        from agno.exceptions import RetryAgentRun

        context, sink, results = turn()
        results.stamp("top_movers", block(GAINERS))

        with pytest.raises(RetryAgentRun, match=re.escape(says)):
            show(context, **arguments)
        assert viz_sink.drain(sink) == []

    def test_with_nothing_read_yet_it_says_to_read_first(self) -> None:
        from agno.exceptions import RetryAgentRun

        context, _sink, _results = turn()

        with pytest.raises(RetryAgentRun, match="read the figures with a data tool first"):
            show(context, "auto", R1)

    @pytest.mark.parametrize(
        ("result", "says"),
        [
            (
                prompts.wrap_tool_result("fetch_page", "SBIN closed at 812.5"),
                "holds no rows to draw",
            ),
        ],
    )
    def test_a_kept_read_it_cannot_draw_whole_is_refused(self, result: str, says: str) -> None:
        from agno.exceptions import RetryAgentRun

        context, sink, results = turn()
        results.stamp("fetch_page", result)

        with pytest.raises(RetryAgentRun, match=says):
            show(context, "auto", R1)
        assert viz_sink.drain(sink) == []

    @pytest.mark.parametrize(
        ("tool", "payload", "value", "says"),
        [
            (
                "get_history",
                {"rows_total": 261, "rows_omitted": 172, "data": QUOTED},
                "ltp",
                "the read left 172 rows out",
            ),
            ("get_quotes", {"results": QUOTED, "results_omitted": 2}, "ltp", "left 2 results out"),
            ("option_chain", {"chain": CHAIN, "strikes_omitted": 10}, "ce_ltp", "left 10 strikes"),
            ("top_movers", {"truncated": True, "data": QUOTED}, "ltp", "cut its answer short"),
            (
                "call_mcp_tool",
                {**CONNECTOR, "page": 1, "pages": 3, "content": {"data": COLUMNS_ROWS}},
                "ltp",
                "page 1 of 3",
            ),
            (
                "call_mcp_tool",
                {**CONNECTOR, "query": "over 150 rows of data", **COLUMNS_ROWS, "more": True},
                "ltp",
                "more rows matched",
            ),
        ],
    )
    def test_a_read_that_left_rows_out_is_a_table_that_says_so(
        self, tool: str, payload: dict[str, Any], value: str, says: str
    ) -> None:
        context, sink, results = turn()
        results.stamp(tool, block(payload, tool=tool))

        answer = show(context, "ranking", R1, {"value": value})

        frame = drawn(sink)
        assert frame.spec["view"] == "table"
        assert says in frame.spec["reason"] and "table_because" in answer
        assert frame.spec["table"]["rows"]

    @pytest.mark.parametrize(
        "payload",
        [
            {**CONNECTOR, "query": "over 2 rows of data", **COLUMNS_ROWS},
            {
                **CONNECTOR,
                "page": 1,
                "pages": 1,
                "rows": "rows 1-2 of 2",
                "content": {"data": COLUMNS_ROWS},
            },
        ],
    )
    def test_a_connector_s_columns_and_rows_are_drawn(self, payload: dict[str, Any]) -> None:
        context, sink, results = turn()
        results.stamp("call_mcp_tool", block(payload, tool="call_mcp_tool"))

        show(context, "ranking", R1, {"value": "ltp"})

        frame = drawn(sink)
        assert frame.spec["view"] == "rank_bars"
        assert frame.spec["chart"]["values"] == [4100.0, 812.5]

    @pytest.mark.parametrize("greeks", [False, True])
    def test_a_chain_s_put_open_interest_is_ranked_by_strike(self, greeks: bool) -> None:
        context, sink, results = turn()
        results.stamp("get_option_chain", block(option_chain(greeks), tool="get_option_chain"))

        show(context, "ranking", R1, {"value": "pe_oi"})

        frame = drawn(sink)
        assert frame.spec["view"] == "rank_bars"
        assert frame.spec["chart"]["labels"] == ["24000", "23900", "24100"]
        assert frame.spec["chart"]["values"] == [120_000, 98_000, 52_000]

    def test_a_column_named_past_the_reader_s_cap_is_still_drawn(self) -> None:
        wide = [
            {"symbol": name, **{f"m{i:02}": float(i + row) for i in range(60)}}
            for row, name in enumerate(("SBIN", "TCS", "INFY"))
        ]
        context, sink, results = turn()
        results.stamp("top_movers", block({"data": wide}))

        show(context, "ranking", R1, {"value": "m59"})

        frame = drawn(sink)
        assert frame.spec["view"] == "rank_bars"
        assert frame.spec["chart"]["values"] == [61.0, 60.0, 59.0]

    def test_a_list_of_labels_sent_as_text_is_read_as_that_list(self) -> None:
        context, sink, results = turn()
        results.stamp("top_movers", block(GAINERS))

        show(context, "ranking", json.dumps([R1]), {"value": "ltp"})

        assert drawn(sink).spec["view"] == "rank_bars"

    def test_its_description_sends_web_figures_to_render_ui_and_takes_none(self) -> None:
        from services.agent.tools.show_data import SHOW_DESCRIPTION

        described = " ".join(SHOW_DESCRIPTION.split())

        assert "never drawn" not in described
        assert "render_ui" in described and "WebSources" in described
        assert "never figures" in described

    def test_a_run_with_market_reads_alone_is_still_taught_when_to_draw(self) -> None:
        prompt = prompts.build_system_prompt(toolkits={"market"})

        assert "WHEN TO DRAW SOMETHING" in prompt

    def test_rows_with_no_figure_are_drawn_as_a_table_of_the_stored_cells(self) -> None:
        context, sink, results = turn()
        symbols = {
            "data": [{"symbol": "SBIN", "exchange": "NSE"}, {"symbol": "TCS", "exchange": "NSE"}]
        }
        results.stamp("search_symbols", block(symbols, tool="search_symbols"))

        show(context, "ranking", R1)

        frame = drawn(sink)
        assert frame.spec["view"] == "table" and frame.spec["chart"] is None
        assert frame.spec["table"]["rows"] == [["SBIN", "NSE"], ["TCS", "NSE"]]

    def test_past_the_turn_s_charts_it_says_the_view_was_left_out(self) -> None:
        context, sink, results = turn()
        results.stamp("top_movers", block(GAINERS))
        for _ in range(viz_sink.MAX_TURN_CHARTS):
            show(context, "ranking", R1, {"value": "ltp"})

        answer = show(context, "ranking", R1, {"value": "ltp"})

        assert len(viz_sink.drain(sink)) == viz_sink.MAX_TURN_CHARTS
        assert "is left out: an answer shows at most" in answer

    def test_a_chat_app_gets_the_view_s_table_as_text(self) -> None:
        context, sink, results = turn()
        results.stamp("top_movers", block(GAINERS))
        show(context, "ranking", R1, {"value": "ltp"}, title="By price")
        frame = drawn(sink)
        wire = frame.to_dict()

        reading = chat_bridge.read([wire, {"type": "done"}], messenger=None, turn=None)  # type: ignore[arg-type]

        assert reading.answer() == (
            "By price\nSymbol | LTP | Change %\nSBIN | 812.5 | 2.4\n"
            "TCS | 4,100 | -1.1\nINFY | 1,890 | 0.6"
        )


@pytest.mark.parametrize("kind", MODEL_KINDS)
def test_every_model_kind_reads_then_draws_by_label(chat: int, kind: str) -> None:  # noqa: F811
    model = ApiChat(chat) if kind == "api" else EngineChat(chat, kind)
    quotes = {
        "symbols": [{"symbol": "SBIN", "exchange": "NSE"}, {"symbol": "TCS", "exchange": "NSE"}]
    }

    ran, said, _frames = model.said("get_quotes", {**quotes, "display": False})
    assert ran, said
    found = re.search(r'result="(r\d+-[a-z]{3})"', said)
    assert found is not None, said

    drew, answer, frames = model.said(
        "show_data", {"shape": "ranking", "source": found.group(1), "options": {"value": "ltp"}}
    )

    assert drew, answer
    views = [frame for frame in frames if isinstance(frame, Viz) and frame.kind == "data_view"]
    assert len(views) == 1
    assert views[0].spec["view"] == "rank_bars"
    assert views[0].spec["chart"]["values"] == [800.0, 800.0]


@pytest.mark.parametrize("kind", MODEL_KINDS)
def test_every_model_kind_labels_each_read_and_refuses_another_turn_s_label(
    chat: int,  # noqa: F811
    kind: str,
) -> None:
    model = ApiChat(chat) if kind == "api" else EngineChat(chat, kind)
    reads = [
        ("get_funds", {"display": False}),
        ("get_depth", {"symbol": "SBIN", "exchange": "NSE", "display": False}),
        ("get_intervals", {}),
    ]
    labels = []
    for tool, arguments in reads:
        ran, said, _frames = model.said(tool, arguments)
        assert ran, said
        found = LABEL.search(said)
        assert found is not None, (tool, said)
        labels.append(found.group(1))
    assert [label.split("-")[0] for label in labels] == ["r1", "r2", "r3"]
    tag = labels[0].split("-")[1]
    elsewhere = "r1-" + ("zzz" if tag != "zzz" else "bbb")

    drew, answer, frames = model.said("show_data", {"shape": "auto", "source": elsewhere})

    assert not drew
    assert "earlier turn or another chat" in answer
    assert not [frame for frame in frames if isinstance(frame, Viz)]


@pytest.mark.parametrize("kind", MODEL_KINDS)
def test_a_telegram_top_gainers_turn_sends_the_stored_figures_once(
    chat: int,  # noqa: F811
    kind: str,
) -> None:
    """A chat app's reader gets the table of the stored figures, and the model is told it
    is sent, so it types no second one."""
    model = ApiChat(chat, cards=False) if kind == "api" else EngineChat(chat, kind, cards=False)
    gainers = {
        "symbols": [{"symbol": "SBIN", "exchange": "NSE"}, {"symbol": "TCS", "exchange": "NSE"}]
    }
    ran, said, _frames = model.said("get_quotes", {**gainers, "display": False})
    assert ran, said
    found = LABEL.search(said)
    assert found is not None, said

    drew, answer, frames = model.said(
        "show_data",
        {
            "shape": "ranking",
            "source": found.group(1),
            "options": {"value": "ltp"},
            "title": "Top gainers",
        },
    )
    assert drew, answer
    (view,) = [frame for frame in frames if isinstance(frame, Viz) and frame.kind == "data_view"]
    table = data_text.as_text(view.spec, "Top gainers")
    wire = [{"type": "token", "delta": "SBIN and TCS lead."}, view.to_dict(), {"type": "done"}]

    sent = chat_bridge.read(wire, messenger=None, turn=None).answer()  # type: ignore[arg-type]

    assert sent is not None and sent.count(table) == 1
    assert chat_bridge.DRAWN not in sent
    prompt = " ".join(model.prompt().split())
    assert "sent for you" in prompt and "never type that table again" in prompt
