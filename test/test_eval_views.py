"""The view benchmark: its cases name real figures, it scores views, and every scripted case draws right."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import date
from pathlib import Path

from evals.common import market
from evals.common.scripted import next_step
from evals.trading import connectors
from evals.trading.run import load_cases
from evals.trading.score import Turn, score, view_figures
from evals.trading.web_pages import SHAREHOLDING_PAGE

ROOT = Path(__file__).resolve().parents[1]
FACTS = {"quote.SBIN.ltp": 812.35, "quote.SBIN.change_pct": -1.23}
SHAPES = {
    "ranking",
    "values",
    "change",
    "composition",
    "composition_over_time",
    "range",
    "meter",
    "series",
    "compare",
    "headline",
    "table",
}


def drawn(view: str, reason: str | None = None, rows: list | None = None, **chart) -> Turn:
    """A turn that drew one view; its table holds ``rows``, else the chart's values as rows."""
    if rows is None:
        rows = [[value] for value in chart.get("values", [])]
    table = {"columns": [{"key": "value"}], "rows": rows}
    return Turn(
        done="stop",
        views=[{"view": view, "reason": reason, "chart": chart or None, "table": table}],
    )


def cited(pages: list[str], answer: str = "The donut shows it.") -> Turn:
    """A turn that drew one render_ui view citing ``pages``."""
    return Turn(done="stop", answer=answer, views=[{"view": "ui", "pages": pages}])


class TestCases:
    def test_the_questions_cover_every_shape_connectors_the_web_and_what_is_never_drawn(self):
        cases = load_cases(file="views.json")
        asked = {
            step["args"]["shape"]
            for case in cases
            for step in case["script"]
            if step.get("call") == "show_data"
        }

        assert len(cases) == 53
        assert SHAPES | {"auto"} <= asked
        assert any(case.get("connectors") for case in cases)
        assert {case["id"] for case in cases if case.get("no_view")} == {
            "never-prose",
            "never-web",
        }
        assert all(case.get("reason") for case in cases if case["group"] == "fallback")
        web = [case for case in cases if case["group"] == "web"]
        assert {case.get("surface", "chat") for case in web} == {"chat", "chart"}
        for case in web:
            assert case["web"] and case["view"] == "ui" and case["cites"] and case["no_table"]
            called = [step.get("call") for step in case["script"]]
            assert called[:3] == ["web_search", "read_ui_guide", "render_ui"], case["id"]

    def test_the_dashboard_cases_draw_typed_and_web_figures_on_chat_and_chart(self):
        cases = [case for case in load_cases(file="views.json") if case["group"] == "dashboard"]

        assert {(case.get("surface", "chat"), bool(case.get("web"))) for case in cases} == {
            ("chat", True),
            ("chart", True),
            ("chat", False),
            ("chart", False),
        }
        for case in cases:
            assert case["view"] == "ui" and case["root"] == "Dashboard" and case["no_table"]
            assert case.get("cites") is (True if case.get("web") else None), case["id"]
            assert case.get("typed") is (None if case.get("web") else True), case["id"]
            calls = [step for step in case["script"] if step.get("call")]
            assert [step["call"] for step in calls[-2:]] == ["read_ui_guide", "render_ui"]
            guide, drawn = calls[-2:]
            assert guide["args"] == {"topic": "dashboard"}
            assert drawn["args"]["markup"].startswith("root = Dashboard(")

    def test_the_web_source_cases_open_screener_first_and_fall_back_to_the_exchange(self):
        cases = {c["id"]: c for c in load_cases(file="views.json") if c["group"] == "web-sources"}

        assert set(cases) == {
            "web-sources-compare",
            "web-sources-no-screener",
            "web-sources-screener-down",
            "web-sources-undated",
            "web-sources-disagree",
        }
        for case in cases.values():
            first = case["script"][0]
            assert case["first_web"] == "screener.in", case["id"]
            assert first["call"] == "web_fetch" and "screener.in/company/" in first["args"]["url"]
            assert {"wikipedia.org", "linkedin.com"} <= set(case["never_fetch"]), case["id"]
        compare = cases["web-sources-compare"]
        assert compare["view"] == "ui" and compare["cites_host"] == "screener.in"
        for fallback in (
            "web-sources-no-screener",
            "web-sources-screener-down",
            "web-sources-undated",
        ):
            path = cases[fallback]["web_path"]
            assert path[0] == "screener.in" and set(path[1]) == {"bseindia.com", "nseindia.com"}
            assert "moneycontrol.com" in path[2], fallback
        assert cases["web-sources-disagree"]["web_path"] == ["screener.in", "bseindia.com"]

    def test_the_never_web_case_refuses_a_typed_price_not_a_web_figure(self):
        (case,) = [case for case in load_cases(file="views.json") if case["id"] == "never-web"]

        assert case["no_view"]
        assert "price" in case["why"] and "never typed" in case["why"]
        assert case["web"] is True
        assert case["script"][0]["call"] == "web_search"

    def test_every_figure_a_case_checks_is_one_the_answer_key_holds(self):
        facts = {**market.facts(market.build(date(2026, 12, 5))), **connectors.facts()}
        for case in load_cases(file="views.json"):
            for key in case.get("view_numbers", []):
                assert key in facts, (case["id"], key)

    def test_a_case_file_outside_the_benchmark_is_refused(self):
        try:
            load_cases(file="../secrets.json")
        except ValueError as refused:
            assert "views.json" in str(refused)
        else:
            raise AssertionError("an unknown case file was read")


class TestScoring:
    def test_the_right_view_with_the_stored_figure_passes(self):
        case = {"view": "rank_bars", "view_numbers": ["quote.SBIN.ltp"]}

        assert score(case, drawn("rank_bars", values=[812.35, 400.0]), FACTS).passed

    def test_a_figure_off_by_more_than_rounding_misses(self):
        case = {"view": "rank_bars", "view_numbers": ["quote.SBIN.ltp"]}

        assert score(case, drawn("rank_bars", values=[812.4]), FACTS).misses == [
            "quote.SBIN.ltp 812.35 not in the view"
        ]

    def test_another_view_misses_and_says_which(self):
        case = {"view": "diverging_bars"}

        assert score(case, drawn("rank_bars"), FACTS).misses == [
            "drew ['rank_bars'], wanted diverging_bars"
        ]

    def test_a_fallback_must_say_why_and_an_asked_table_must_not(self):
        fallback, asked = {"view": "table", "reason": True}, {"view": "table", "reason": False}

        assert not score(fallback, drawn("table"), FACTS).passed
        assert score(fallback, drawn("table", "it has no time column"), FACTS).passed
        assert score(asked, drawn("table"), FACTS).passed
        assert not score(asked, drawn("table", "it has no time column"), FACTS).passed

    def test_a_case_that_draws_nothing_misses_when_a_view_was_drawn(self):
        case = {"no_view": True}

        assert score(case, Turn(done="stop"), FACTS).passed
        assert score(case, drawn("table"), FACTS).misses == ["drew ['table']"]

    def test_a_figure_only_the_table_holds_misses_the_chart(self):
        case = {"view": "rank_bars", "view_numbers": ["quote.SBIN.ltp"]}

        turn = drawn("rank_bars", rows=[["SBIN", 812.35]], values=[400.0])

        assert score(case, turn, FACTS).misses == ["quote.SBIN.ltp 812.35 not in the chart"]

    def test_a_figure_the_chart_draws_must_be_in_its_table_too(self):
        case = {"view": "rank_bars", "view_numbers": ["quote.SBIN.ltp"]}

        turn = drawn("rank_bars", rows=[], values=[812.35])

        assert score(case, turn, FACTS).misses == ["quote.SBIN.ltp 812.35 not in the table"]

    def test_lines_indexed_to_100_are_checked_at_their_stored_figures(self):
        case = {"view": "lines", "view_numbers": ["quote.SBIN.ltp"], "rebased": True}
        line = {"name": "SBIN", "values": [100.0, 101.54375], "raw": [800.0, 812.35]}
        right = drawn("lines", rows=[[800.0], [812.35]], rebased=True, series=[line])
        indexed_at = drawn(
            "lines", rows=[[800.0], [812.35]], rebased=True, indexed_at="2026-01-01", series=[line]
        )
        wrong = {**line, "values": [100.0, 120.0]}
        miscounted = drawn(
            "lines", rows=[[812.35]], rebased=True, indexed_at="2026-01-01", series=[wrong]
        )

        assert score(case, right, FACTS).misses == [
            "the lines are indexed to 100 without saying so"
        ]
        assert score(case, indexed_at, FACTS).passed
        assert (
            "SBIN is not its stored figures indexed to 100" in score(case, miscounted, FACTS).misses
        )

    def test_one_instrument_s_line_in_its_own_units_is_not_indexed(self):
        case = {"view": "lines", "view_numbers": ["quote.SBIN.ltp"], "rebased": False}
        line = {"name": "Close", "values": [100.0, 101.54375], "raw": [800.0, 812.35]}
        turn = drawn("lines", rows=[[812.35]], rebased=True, indexed_at="2026-01-01", series=[line])

        assert (
            "the lines are indexed to 100, wanted the stored figures"
            in score(case, turn, FACTS).misses
        )

    def test_a_view_citing_the_web_page_it_drew_from_passes(self):
        case = {"view": "ui", "cites": True, "no_table": True}

        assert score(case, cited(["https://www.bseindia.com/shp"]), FACTS).passed

    def test_a_view_on_another_root_misses_and_says_which(self):
        case = {"view": "ui", "root": "Dashboard"}
        turn = Turn(done="stop", views=[{"view": "ui", "pages": [], "root": "Col"}])

        assert score(case, turn, FACTS).misses == ["drew a Col view, wanted Dashboard"]

    def test_a_typed_view_that_cites_a_page_misses(self):
        case = {"view": "ui", "root": "Dashboard", "typed": True}
        page = "https://www.bseindia.com/shp"
        turn = Turn(done="stop", views=[{"view": "ui", "pages": [page], "root": "Dashboard"}])
        typed = Turn(done="stop", views=[{"view": "ui", "pages": [], "root": "Dashboard"}])

        assert score(case, turn, FACTS).misses == ["the view cites a page for figures typed here"]
        assert score(case, typed, FACTS).passed

    def test_a_web_view_that_cites_no_page_misses(self):
        case = {"view": "ui", "cites": True}

        assert score(case, cited([]), FACTS).misses == ["the view cites no web page"]

    def test_a_view_whose_figures_are_retyped_as_a_markdown_table_misses(self):
        case = {"view": "ui", "no_table": True}
        answer = "Here it is.\n\n| Holder | % |\n|---|---|\n| Promoters | 50.1 |"

        assert score(case, cited(["https://a.example/x"], answer), FACTS).misses == [
            "the answer repeats the view's figures as a markdown table"
        ]

    def test_a_page_opened_before_any_search_passes_the_first_web_step(self):
        case = {"first_web": "screener.in"}
        opened = Turn(
            done="stop",
            web=[
                {"call": "web_fetch", "target": "https://www.screener.in/company/TCS/", "ok": True}
            ],
        )
        searched = Turn(
            done="stop",
            web=[{"call": "web_search", "target": "TCS market cap", "ok": True}],
        )

        assert score(case, opened, FACTS).passed
        assert score(case, searched, FACTS).misses == [
            "the first web step is web_search TCS market cap, wanted a page on screener.in"
        ]

    def test_the_pages_must_be_opened_in_the_source_order(self):
        case = {"web_path": ["screener.in", ["bseindia.com"], ["moneycontrol.com"]]}
        steps = [
            ("web_fetch", "https://www.screener.in/company/X/"),
            ("web_search", "X site:bseindia.com"),
            ("web_fetch", "https://www.bseindia.com/stock-share-price/x/x/1/"),
            ("web_fetch", "https://www.moneycontrol.com/india/stockpricequote/x"),
        ]
        in_order = Turn(done="stop", web=[{"call": c, "target": t, "ok": True} for c, t in steps])
        skipped = Turn(
            done="stop",
            web=[{"call": c, "target": t, "ok": True} for c, t in (steps[0], steps[3])],
        )

        assert score(case, in_order, FACTS).passed
        assert score(case, skipped, FACTS).misses == [
            "no page on bseindia.com opened after the ones before it"
        ]

    def test_a_page_never_to_be_read_for_a_figure_misses(self):
        case = {"never_fetch": ["wikipedia.org"]}
        turn = Turn(
            done="stop",
            web=[{"call": "web_fetch", "target": "https://en.wikipedia.org/wiki/TCS", "ok": True}],
        )

        assert score(case, turn, FACTS).misses == ["opened ['https://en.wikipedia.org/wiki/TCS']"]

    def test_a_view_must_cite_the_host_the_case_names(self):
        case = {"view": "ui", "cites_host": "screener.in"}

        assert score(case, cited(["https://www.screener.in/company/TCS/"]), FACTS).passed
        assert score(case, cited(["https://www.tickertape.in/stocks/x"]), FACTS).misses == [
            "the view cites no page on screener.in"
        ]

    def test_figures_sent_as_text_count_and_sources_do_not(self):
        view = {"table": {"rows": [["SBIN", "342.50", True]]}, "sources": [{"label": 7.0}]}

        assert view_figures(view) == [342.5]


def test_the_scripted_model_names_the_results_the_turn_kept():
    case = {
        "text": "chart them",
        "script": [
            {"call": "get_history", "args": {}},
            {"call": "get_history", "args": {}},
            {"call": "show_data", "args": {"source": ["{result.1}", "{result.2}"]}},
        ],
    }
    messages = [
        {"role": "user", "content": "chart them"},
        {"role": "tool", "content": '<tool_result result="r1-abc" tool="get_history">{}'},
        {"role": "tool", "content": '<tool_result result="r2-abc" tool="get_history">{}'},
    ]

    step = next_step([case], {}, messages)

    assert step == {"call": "show_data", "args": {"source": ["r1-abc", "r2-abc"]}}


def test_the_scripted_run_draws_every_view_through_the_real_chat_route(tmp_path):
    out = tmp_path / "report"
    finished = subprocess.run(
        [
            sys.executable,
            "-m",
            "evals.trading.run",
            "--scripted",
            "--cases",
            "views.json",
            "--out",
            str(out),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    assert finished.returncode == 0, finished.stdout[-2000:] + finished.stderr[-2000:]
    report = json.loads(out.with_suffix(".json").read_text(encoding="utf-8"))
    cases = load_cases(file="views.json")
    assert [row["id"] for row in report["rows"]] == [case["id"] for case in cases]
    assert report["summary"]["passed"] == len(cases), [
        (row["id"], row["misses"]) for row in report["rows"] if not row["passed"]
    ]
    rows = {row["id"]: row for row in report["rows"]}
    assert rows["never-web"]["tool_errors"] and rows["never-web"]["views"] == []
    assert rows["composition-shareholding"]["views"][0]["view"] == "donut"
    for web in ("web-shareholding", "web-shareholding-chart"):
        (view,) = rows[web]["views"]
        assert view["view"] == "ui" and view["pages"], web
    for dashboard in ("dashboard-web-shareholding", "dashboard-web-shareholding-chart"):
        (view,) = rows[dashboard]["views"]
        assert (view["view"], view["pages"], view["root"]) == (
            "ui",
            [SHAREHOLDING_PAGE],
            "Dashboard",
        ), dashboard
    for typed in (
        "dashboard-typed-trend",
        "dashboard-typed-trend-chart",
        "dashboard-typed-ranking",
    ):
        (view,) = rows[typed]["views"]
        assert (view["view"], view["pages"], view["root"]) == ("ui", [], "Dashboard"), typed
    compare = rows["web-sources-compare"]
    assert compare["web"][0]["call"] == "web_fetch" and compare["web"][0]["ok"]
    assert [p.split("/company/")[1] for p in compare["views"][0]["pages"]] == [
        "TCS/consolidated/",
        "INFY/consolidated/",
        "WIPRO/consolidated/",
    ]
    for fallback in ("web-sources-no-screener", "web-sources-screener-down"):
        steps = [(step["call"], step["ok"]) for step in rows[fallback]["web"]]
        assert steps == [
            ("web_fetch", False),
            ("web_search", True),
            ("web_fetch", False),
            ("web_fetch", True),
        ], fallback
