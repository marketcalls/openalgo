"""A figure a dashboard wrote is refused where only a read may stand, and drawn elsewhere.

``fixtures/agent_views/typed_figures.json`` is shared with the browser's tests
(``frontend/src/lib/agent/writtenFigures.test.ts``,
``writtenFigures.library.test.tsx`` and ``OpenUiViz.test.tsx``): the server
refuses its market cases, and the browser labels every written figure of it,
refused or not. What its ``loops`` draw is what the library itself draws.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from services.agent import openui_lang, viz_sink, web_sources
from services.agent.dashboard_text import read_dashboard
from services.agent.market_labels import names_market_figure, names_market_figures
from services.agent.openui_library import DASHBOARD, library
from services.agent.tools import SURFACE_CHAT, ToolContext, agno_available
from services.agent.written_figures import Figures, is_figure_text

requires_agno = pytest.mark.skipif(not agno_available(), reason="the agno package is not installed")

CASES = json.loads(
    (Path(__file__).parent / "fixtures" / "agent_views" / "typed_figures.json").read_text(
        encoding="utf-8"
    )
)
ROOTS = CASES["roots"]
#: The loops of a dashboard that draw written figures alone, which a report writes out.
WRITTEN_LOOPS = [
    case
    for case in CASES["loops"]
    if case["typed"]
    and case["markup"].startswith("root = Dashboard")
    and "Query(" not in case["markup"]
]


def _render(markup: str) -> list:
    from services.agent.tools.openui import OpenUiToolkit

    sink = viz_sink.new_sink()
    opened = web_sources.WebPageLog()
    opened.note(web_sources.urls_in(markup))
    extras = {viz_sink.SINK_KEY: sink, web_sources.KEY: opened}
    OpenUiToolkit(ToolContext(api_key="k", surface=SURFACE_CHAT, extras=extras)).render_ui(markup)
    return viz_sink.drain(sink)


def _refusal(markup: str) -> str:
    from agno.exceptions import RetryAgentRun

    with pytest.raises(RetryAgentRun) as caught:
        _render(markup)
    return str(caught.value)


def _card(content: str, title: str = "Now", *more: str) -> str:
    return "\n".join(
        [
            "root = Dashboard([lead])",
            'lead = Section("", [Row([c])])',
            f'c = Card("{title}", [{content}])',
            *more,
        ]
    )


def _kpi(label: str) -> str:
    return (
        'root = Dashboard([lead])\nlead = Section("", [Kpis([Kpi('
        f"{json.dumps(label, ensure_ascii=False)}, 24500)])])"
    )


@requires_agno
class TestTheSharedCases:
    @pytest.mark.parametrize("label", CASES["labels"]["refused"])
    def test_a_written_figure_under_a_market_label_is_refused(self, label):
        assert "Query" in _refusal(_kpi(label))

    @pytest.mark.parametrize("label", CASES["labels"]["drawn"])
    def test_a_written_figure_under_an_ordinary_label_is_drawn(self, label):
        assert len(_render(_kpi(label))) == 1

    @pytest.mark.parametrize("case", CASES["programs"], ids=lambda case: case["name"])
    def test_a_program_is_refused_or_drawn_as_the_table_says(self, case):
        if case["refused"]:
            said = _refusal(case["markup"])
            assert "typed figures" in said or "$variable" in said
        else:
            assert len(_render(case["markup"])) == 1

    @pytest.mark.parametrize("case", ROOTS, ids=lambda case: case["name"])
    def test_a_program_is_drawn_by_the_library_its_entry_names(self, case):
        from services.agent.tools.openui import _entry_component, _parse

        assert (_entry_component(_parse(case["markup"], library())) == "Dashboard") == (
            case["root"] == "Dashboard"
        )


class TestLoopsThatShareAVariable:
    @requires_agno
    @pytest.mark.parametrize("case", CASES["loops"], ids=lambda case: case["name"])
    def test_a_loop_inside_another_of_its_name_is_refused_and_no_other(self, case):
        if case["reuses"]:
            said = _refusal(case["markup"])
            assert "@Each" in said and "its own name" in said
        else:
            assert len(_render(case["markup"])) == 1

    @pytest.mark.parametrize("case", WRITTEN_LOOPS, ids=lambda case: case["name"])
    def test_the_report_of_a_saved_view_says_what_the_library_draws(self, case):
        text = read_dashboard(openui_lang.parse(case["markup"]))

        cells = [cell for table in text.tables for row in table["rows"] for cell in row[1:]]
        assert sorted(int(cell) for cell in cells) == case["typed"]
        assert text.only_in_view == []

    def test_a_price_only_an_outer_loop_of_the_name_holds_is_refused_as_written(self):
        markup = (
            'root = Dashboard([lead])\nlead = Section("", [Kpis(@Each([{ltp: 24500}], "r", '
            'Kpi("LTP", @Max(@Each(m.results, "r", r.ltp)))))])\n'
            'm = Query("multi_quotes", {symbols: []}, {results: []})'
        )
        figures = Figures(openui_lang.parse(markup), library(DASHBOARD)["parameters"])

        reason, _fix = figures.refusal() or ("", "")
        assert "typed figures" in reason


class TestAFigureInText:
    @pytest.mark.parametrize("text", CASES["texts"]["figure"])
    def test_a_number_written_as_text_is_a_figure(self, text):
        assert is_figure_text(text)

    @pytest.mark.parametrize(
        "text",
        [
            *CASES["texts"]["notFigure"],
            "360 ONE",
            "52-week high",
            "50 day average",
            "24000 CE",
            "5PAISA",
        ],
    )
    def test_a_date_a_time_or_a_name_is_not(self, text):
        assert not is_figure_text(text)


class TestAListOfLabels:
    def test_open_high_low_close_is_a_candle(self):
        assert names_market_figures(["Open", "High", "Low", "Close"]) == [True] * 4

    def test_ticket_states_and_risk_levels_are_not(self):
        assert names_market_figures(["Open", "Closed"]) == [False, False]
        assert names_market_figures(["High", "Medium", "Low"]) == [False] * 3

    def test_a_market_label_beside_ordinary_ones_is_the_only_one_named(self):
        assert names_market_figures(["Revenue", "LTP", "High"]) == [False, True, False]


@requires_agno
class TestLabelsAndPartsByName:
    @pytest.mark.parametrize(
        "markup",
        [
            _card(
                "Bars(names, [s])",
                "SBIN",
                'names = ["22 Dec"]',
                "s = Series(n, v)",
                'n = "Close"',
                "v = [812]",
            ),
            _card(
                "t",
                "SBIN",
                "t = Table(cols)",
                "cols = [a, b]",
                'a = Column("Day", ["22 Dec"])',
                'b = Column("LTP", [812.5])',
            ),
            _card("KeyValues(rows)", "SBIN", "rows = [r]", 'r = KeyValue("VWAP", 812.4)'),
            'root = Dashboard(parts)\nparts = [s]\ns = Section(t, rows)\nt = "Top gainers"\n'
            'rows = [Row([c])]\nc = Card("Today", [Leaderboard(["SBIN"], [3.2])])',
        ],
        ids=["series", "column", "pair", "section"],
    )
    def test_a_label_or_part_passed_by_name_is_still_read(self, markup):
        assert "typed figures" in _refusal(markup)

    @pytest.mark.parametrize(
        "content",
        [
            'Goal("LTP", q.quote.ltp, 25000)',
            'Kpis([Kpi("LTP", q.quote.ltp, "number", 24000)])',
            'TimeSeries(["a"], [Series("Close", q.quote.ltp, null, "line", [1])])',
            'TimeSeries(["a"], [Series("Close", q.quote.ltp, null, "line", null, [2])])',
            'TimeSeries(["a"], [Series("Close", q.quote.ltp, [3])])',
        ],
        ids=["target", "previous", "lows", "highs", "series-previous"],
    )
    def test_every_figure_beside_a_read_one_is_checked(self, content):
        read = 'q = Query("quotes", {symbol: "NIFTY", exchange: "NSE_INDEX"}, {quote: {}})'

        assert "typed figures" in _refusal(_card(content, "NIFTY", read))

    def test_true_and_false_are_not_figures(self):
        assert len(_render(_card('Table([Column("Close", [true, false])])'))) == 1

    def test_a_web_figure_beside_a_read_price_is_drawn(self):
        read = 'q = Query("quotes", {symbol: "SBIN", exchange: "NSE"}, {quote: {}})'
        rows = 'KeyValues([KeyValue("LTP", q.quote.ltp), KeyValue("Price-to-book", 1.4)])'

        assert len(_render(_card(rows, "SBIN price and ratios", read))) == 1

    def test_a_picked_filter_value_is_not_a_figure(self):
        markup = (
            'root = Dashboard([FilterBar([PeriodPicker($p, ["30", "90"])]), s])\n$p = "30"\n'
            's = Section("", [Row([Card("Funds", [Bars(["A"], [Series("AUM", [5])])])])])'
        )

        assert len(_render(markup)) == 1


@requires_agno
class TestTheChooserLimits:
    def _lines(self, second: float, kind: str = "line", shown: str = '"percent"') -> str:
        return _card(
            'TimeSeries(["Jun", "Sep"], [Series("Promoters", [50, 50]), '
            f'Series("Public", [{second}, {second}])], "{kind}", {shown})',
            "Holders",
        )

    @pytest.mark.parametrize("second", [49, 51])
    def test_shares_within_a_point_of_100_are_a_whole(self, second):
        assert 'stacked "percent"' in _refusal(self._lines(second))

    @pytest.mark.parametrize("second", [48.5, 51.5])
    def test_shares_further_from_100_are_not(self, second):
        assert len(_render(self._lines(second))) == 1

    def test_shares_drawn_as_grouped_bars_are_drawn(self):
        assert len(_render(self._lines(50, "bar"))) == 1

    def test_one_series_that_adds_up_to_100_without_the_percent_format_is_drawn(self):
        content = 'TimeSeries(["Bank", "IT"], [Series("Orders", [60, 40])], "line")'

        assert len(_render(_card(content, "Orders"))) == 1

    @pytest.mark.parametrize("values", ["[4, -2]", "v"])
    def test_a_point_map_of_a_loss_is_refused_naming_what_draws_it(self, values):
        content = f'PointMap("world", ["A", "B"], [1, 2], [3, 4], {values})'

        assert "GeoMap" in _refusal(_card(content, "Growth", "v = [4, -2]"))

    @pytest.mark.parametrize("value", ["null", "v"])
    def test_a_stat_of_nothing_is_refused(self, value):
        assert "has no value" in _refusal(_card(f"Stat({value})", "Staff", "v = null"))

    @pytest.mark.parametrize(
        ("kind", "named"), [("k", 'k = "link"'), ("k.page.kind", 'k = {page: {kind: "link"}}')]
    )
    def test_a_link_column_named_elsewhere_is_refused(self, kind, named):
        said = _refusal(_card(f'Table([Column("Page", ["a"], {kind})])', "Pages", named))

        assert "opens no page" in said


class TestReadingAProgram:
    def _held(self, markup: str) -> list:
        program = openui_lang.parse(markup)
        return [part.value for part in Figures(program, {}).held(program.statements["v"].value)]

    @requires_agno
    @pytest.mark.timeout(20)
    @pytest.mark.parametrize(
        ("markup", "too_large"),
        [
            (
                "root = Dashboard(all)\nk = [" + ", ".join(['Kpi("LTP", q.a)'] * 400) + "]\n"
                "all = [" + ", ".join(['Section("LTP", [Kpis(k)])'] * 300) + "]",
                False,
            ),
            (
                'root = Dashboard([Section("", [Row([Card("x", [Table(['
                + ", ".join(['Column("LTP", l)'] * 400)
                + "])])])])])\nl = ["
                + ", ".join(['"LTP"'] * 900)
                + "]",
                True,
            ),
            (
                "root = Dashboard(all)\nl = [" + ", ".join(["1"] * 4000) + "]\n"
                "all = [" + ", ".join(['Section("", [Kpis([Kpi("a", l + 1)])])'] * 180) + "]",
                True,
            ),
            (
                'root = Dashboard([Section("", [Kpis([Kpi("a", $n0)])])])\n'
                + "\n".join(f"$n{at} = $n{at + 1}" for at in range(900)),
                True,
            ),
        ],
        ids=["shared-parts", "shared-labels", "shared-list", "long-chain"],
    )
    def test_a_program_made_to_be_slow_is_answered_quickly(self, markup, too_large):
        from agno.exceptions import RetryAgentRun

        from services.agent.tools.openui import MAX_MARKUP_CHARS

        assert len(markup) <= MAX_MARKUP_CHARS
        said = ""
        started = time.perf_counter()
        try:
            _render(markup + '\nq = Query("positions", {}, {positions: []})')
        except RetryAgentRun as refused:
            said = str(refused)
        assert time.perf_counter() - started < 5
        assert ("too many places to check" in said) == too_large

    def test_variables_in_a_loop_end(self):
        assert self._held("v = $a\n$a = $b\n$b = $a") == []

    @pytest.mark.timeout(10)
    def test_names_that_double_at_each_step_are_read_once(self):
        steps = [f"n{at} = [n{at + 1}, n{at + 1}]" for at in range(60)]

        assert self._held("\n".join(["v = n0", *steps, "n60 = 5"])) == [5]

    @requires_agno
    def test_a_price_in_a_loop_too_long_to_write_out_is_refused(self):
        prices = ",".join(["245"] * 4_000)
        markup = (
            'root = Dashboard([lead])\nlead = Section("", [Kpis(@Each([' + prices + '], "v", '
            'Kpi("LTP", v, null, null, null, "Read", null, null)))])'
        )

        assert "LTP" in _refusal(markup)

    def test_a_field_of_written_rows_is_written(self):
        assert self._held('v = rows.ltp\nrows = [{s: "A", ltp: 24500}]') == [24500]

    def test_a_loop_over_written_rows_is_written_only_when_it_draws_them(self):
        assert self._held('v = @Each([24500], "n", n)') == [24500]
        assert self._held('v = @Each([1, 2], "n", q.rows)\nq = Query("positions", {}, {})') == []


def test_a_label_is_read_without_a_list():
    assert names_market_figure("LTP") and not names_market_figure("Revenue")
