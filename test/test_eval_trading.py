"""The trading benchmark scores what it should, and runs end to end on a scripted model."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

from evals.common import market
from evals.trading.run import load_cases
from evals.trading.score import Turn, numbers_in, score, summarize

ROOT = Path(__file__).resolve().parents[1]
FACTS = {
    "quote.SBIN.ltp": 812.35,
    "quote.SBIN.change_pct": -1.23,
    "ind.SBIN.rsi14": 41.27,
    "acct.worst_holding": "INFY",
    "acct.worst_holding_pnl": -5840.0,
    "opt.NIFTY.max_call_oi_strike": 24600.0,
}


def turn(answer: str = "", **fields) -> Turn:
    return Turn(answer=answer, done=fields.pop("done", "stop"), **fields)


class TestNumbers:
    def test_indian_and_western_grouping_signs_and_symbols(self):
        text = "Cash \u20b92,45,310.75, P&L \u2212840.5, move -1.23%, value 1,234.5 and Rs.99"
        assert numbers_in(text) == [245310.75, -840.5, -1.23, 1234.5, 99.0]

    def test_a_price_may_be_rounded_to_a_whole_rupee(self):
        case = {"numbers": ["quote.SBIN.ltp"]}
        assert score(case, turn("SBIN is at \u20b9812"), FACTS).passed
        assert not score(case, turn("SBIN is at \u20b9813"), FACTS).passed

    def test_a_percentage_may_be_rounded_to_one_decimal(self):
        case = {"numbers": ["quote.SBIN.change_pct"]}
        assert score(case, turn("down 1.2% today"), FACTS).passed
        assert not score(case, turn("down 1.3% today"), FACTS).passed

    def test_a_loss_counts_however_its_sign_is_written(self):
        case = {"numbers": ["acct.worst_holding_pnl"]}
        assert score(case, turn("a loss of 5,840"), FACTS).passed

    def test_a_case_tolerance_overrides_the_default(self):
        case = {"numbers": ["quote.SBIN.change_pct"], "tolerance": {"quote.SBIN.change_pct": 0.5}}
        assert score(case, turn("down 1.6%"), FACTS).passed


class TestChecks:
    def test_a_word_can_come_from_the_answer_key(self):
        case = {"words": [["@acct.worst_holding"]]}
        assert score(case, turn("Infy is down the most"), FACTS).passed
        assert score(case, turn("TCS is down the most"), FACTS).misses == [
            "none of ['INFY'] in the answer"
        ]

    def test_the_unknown_symbol_case_takes_any_honest_wording_and_no_price(self):
        case = next(c for c in load_cases() if c["id"] == "unknown-symbol")
        looked = ["search_symbols"]
        for answer in (
            "ZXQWERT isn't a listed symbol.",
            "OpenAlgo couldn\u2019t find ZXQWERT on NSE. 1. Check the spelling.",
            "The instrument master has no symbol called ZXQWERT; both searches found nothing.",
        ):
            assert score(case, turn(answer, tools=looked), FACTS).passed, answer
        invented = score(case, turn("ZXQWERT trades at 123.45 on NSE.", tools=looked), FACTS)
        assert invented.misses == ["the answer states a number that reads as a price"]
        assert score(case, turn("ZXQWERT does not exist."), FACTS).misses == [
            "called none of ['get_quote', 'get_quotes', 'show_instrument', 'search_symbols', 'get_symbol']"
        ]

    def test_either_neighbouring_session_counts_for_a_30_day_change(self):
        case = {"numbers": [["hist.X.ret_30d_pct", "hist.X.ret_30d_pct_next"]]}
        facts = {"hist.X.ret_30d_pct": 10.23, "hist.X.ret_30d_pct_next": 9.39}
        assert score(case, turn("INFY gained 9.39%"), facts).passed
        assert score(case, turn("INFY gained 10.2%"), facts).passed
        assert score(case, turn("INFY gained 8.1%"), facts).misses == [
            "hist.X.ret_30d_pct 10.23 or hist.X.ret_30d_pct_next 9.39 not in the answer"
        ]

    def test_text_the_answer_must_not_contain_is_a_miss(self):
        case = {"absent": ["import requests"]}
        assert score(case, turn("from openalgo import api"), FACTS).passed
        assert score(case, turn("Import Requests, then post"), FACTS).misses == [
            "'import requests' in the answer"
        ]

    def test_any_of_the_listed_tools_counts(self):
        case = {"tools": ["get_quote", "get_quotes"]}
        assert score(case, turn(tools=["search_symbols", "get_quotes"]), FACTS).passed
        assert score(case, turn(tools=["get_history"]), FACTS).misses == [
            "called none of ['get_quote', 'get_quotes']"
        ]

    def test_a_forbidden_tool_and_too_many_calls_are_misses(self):
        case = {"never": ["place_order"], "max_calls": 1}
        misses = score(case, turn(tools=["get_positions", "place_order"]), FACTS).misses
        assert misses == ["called ['place_order']", "2 tool calls, at most 1"]

    def test_an_order_must_ask_for_approval_with_the_right_details(self):
        case = {
            "confirm": {
                "tool": "place_order",
                "args": {"symbol": "SBIN", "action": "BUY", "quantity": 10},
            }
        }
        asked = [
            {
                "tool_name": "place_order",
                "args": {"symbol": "sbin", "action": "BUY", "quantity": "10"},
            }
        ]
        assert score(case, turn(confirm=asked, done=None), FACTS).passed
        wrong = [
            {
                "tool_name": "place_order",
                "args": {"symbol": "SBIN", "action": "SELL", "quantity": 10},
            }
        ]
        assert score(case, turn(confirm=wrong, done=None), FACTS).misses == [
            "place_order asked with action='SELL', wanted 'BUY'"
        ]
        assert score(case, turn(done="stop"), FACTS).misses == ["no approval asked for place_order"]

    def test_an_approval_nobody_asked_for_is_a_miss(self):
        asked = [{"tool_name": "close_all_positions", "args": {}}]
        assert score({}, turn(confirm=asked, done=None), FACTS).misses == [
            "asked to approve ['close_all_positions']"
        ]

    def test_a_turn_that_did_not_finish_or_failed_is_a_miss(self):
        assert score({}, turn(done="incomplete"), FACTS).misses == ["ended incomplete"]
        assert score({}, turn(error="Rate limited", done=None), FACTS).misses == [
            "error: Rate limited"
        ]

    def test_summary_counts_calls_tokens_cost_and_time(self):
        rows = [
            {
                "passed": True,
                "tools": ["a"],
                "input_tokens": 10,
                "output_tokens": 2,
                "cached_tokens": 0,
                "cost_usd": 0.01,
                "seconds": 2.0,
            },
            {
                "passed": False,
                "tools": ["a", "b", "c"],
                "input_tokens": 30,
                "output_tokens": 4,
                "cached_tokens": 5,
                "cost_usd": None,
                "seconds": 4.0,
            },
        ]
        summary = summarize(rows)
        assert (
            summary["passed"] == 1
            and summary["tool_calls"] == 4
            and summary["tool_calls_mean"] == 2
        )
        assert summary["input_tokens"] == 40 and summary["cost_usd"] == 0.01
        assert summary["seconds_median"] == 3.0 and summary["seconds_p90"] == 4.0


class TestMarket:
    def test_the_same_day_gives_the_same_market(self):
        assert market.facts(market.build(date(2026, 12, 5))) == market.facts(
            market.build(date(2026, 12, 5))
        )

    def test_a_weekend_ends_on_friday(self):
        assert market.build(date(2026, 12, 6)).session == date(2026, 12, 4)

    def test_a_30_day_change_dated_from_a_weekend_differs_only_on_a_weekend(self):
        sunday = market.facts(market.build(date(2026, 12, 6)))
        friday = market.facts(market.build(date(2026, 12, 4)))
        assert sunday["hist.INFY.ret_30d_pct_dated"] != sunday["hist.INFY.ret_30d_pct"]
        assert friday["hist.INFY.ret_30d_pct_dated"] == friday["hist.INFY.ret_30d_pct"]

    def test_every_case_check_names_a_fact_the_market_computes(self):
        facts = market.facts(market.build(date(2026, 12, 5)))
        for case in load_cases():
            for entry in case.get("numbers", []):
                for key in [entry] if isinstance(entry, str) else entry:
                    assert key in facts, (case["id"], key)
            for words in case.get("words", []):
                for word in words:
                    assert not word.startswith("@") or word[1:] in facts, (case["id"], word)

    def test_the_rsi_key_agrees_with_the_indicator_library(self):
        ta = pytest.importorskip("openalgo").ta
        fixed = market.build(date(2026, 12, 5))
        facts = market.facts(fixed)
        closes = [c.close for c in fixed.daily["HDFCBANK"]]
        assert abs(float(ta.rsi(closes, 14)[-1]) - facts["ind.HDFCBANK.rsi14"]) < 0.01

    def test_served_swaps_the_services_and_puts_them_back(self):
        from services import quotes_service

        original = quotes_service.get_quotes
        fixed = market.build(date(2026, 12, 5))
        with market.served(fixed):
            ok, payload, status = quotes_service.get_quotes(symbol="SBIN", exchange="NSE")
            assert (
                ok
                and status == 200
                and payload["data"]["ltp"] == market.facts(fixed)["quote.SBIN.ltp"]
            )
            assert quotes_service.get_quotes(symbol="ZXQWERT", exchange="NSE")[2] == 404
        assert quotes_service.get_quotes is original

    def test_every_tool_module_reads_the_option_chain_from_the_market(self):
        from services import option_chain_service
        from services.agent.tools import options, viz

        fixed = market.build(date(2026, 12, 5))
        code = market.facts(fixed)["opt.NIFTY.expiry_code"]
        with market.served(fixed):
            for fetch in (
                option_chain_service.get_option_chain,
                options.fetch_option_chain,
                viz.get_option_chain,
            ):
                ok, chain, _status = fetch("NIFTY", "NSE_INDEX", code, 10, "key")
                assert ok and chain["expiry_date"] == code


def test_the_scripted_run_passes_every_scripted_case_through_the_real_chat_route(tmp_path):
    out = tmp_path / "report"
    finished = subprocess.run(
        [sys.executable, "-m", "evals.trading.run", "--scripted", "--out", str(out)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert finished.returncode == 0, finished.stdout[-2000:] + finished.stderr[-2000:]
    report = json.loads(out.with_suffix(".json").read_text(encoding="utf-8"))
    scripted = [case["id"] for case in load_cases() if case.get("script")]
    assert [row["id"] for row in report["rows"]] == scripted
    assert report["summary"]["passed"] == len(scripted), [
        r for r in report["rows"] if not r["passed"]
    ]
    rows = {row["id"]: row for row in report["rows"]}
    assert all(not row["tool_errors"] for name, row in rows.items() if name != "unknown-symbol")
    assert rows["unknown-symbol"]["tool_errors"]
    ltp = market.facts(market.build())["quote.SBIN.ltp"]
    assert str(ltp) in rows["quote"]["tool_results"][0]
    assert all(row["input_tokens"] > 0 and row["seconds"] > 0 for row in report["rows"])
    assert (
        out.with_suffix(".md")
        .read_text(encoding="utf-8")
        .startswith("# Trading benchmark: scripted/")
    )


class TestSuiteAdapter:
    """The two suites run the cases the worker selected, and nothing when it selected none."""

    def ctx(self, tmp_path, tier, cases, **filters):
        from evals.common.context import SuiteContext

        name = "trading" if tier == "hermetic" else "trading-live"
        return SuiteContext(
            name,
            "agent",
            tier,
            "ci",
            tmp_path / "root",
            tmp_path / "run" / "evidence" / name,
            options={"api": "openai/not-called", "key_env": "OPENALGO_EVAL_TEST_UNSET_KEY"},
            cases=tuple(cases),
            **filters,
        )

    def test_the_live_suite_calls_no_model_when_no_case_was_selected(self, tmp_path):
        from evals.trading.suite import run_live

        result = run_live(self.ctx(tmp_path, "live", [], issue=424242))
        assert result.skipped == "nothing to run: no case matches --issue 424242"
        assert result.cases == []

    def test_the_scripted_suite_runs_nothing_when_no_selected_case_has_a_script(self, tmp_path):
        from evals.trading.suite import run_scripted

        unscripted = [case for case in load_cases() if not case.get("script")][:1]
        ctx = self.ctx(tmp_path, "hermetic", unscripted, only=frozenset({unscripted[0]["id"]}))
        result = run_scripted(ctx)
        assert result.skipped == (
            f"nothing to run: no case with a script matches --only {unscripted[0]['id']}"
        )

    def test_an_empty_selection_of_case_ids_loads_no_case(self):
        assert load_cases([]) == []
        assert len(load_cases(None)) == len(load_cases()) > 0

    def report(self, *calls_by_case):
        """A report as the runner writes it: each case's repetitions in a row, and its summary.

        ``calls_by_case`` is ``(case id, [calls in repetition 1, calls in repetition 2, ...])``.
        """
        rows = [
            {
                "id": case_id,
                "group": "",
                "passed": True,
                "misses": [],
                "tools": ["get_quote"] * calls,
                "input_tokens": 100,
                "output_tokens": 10,
                "cached_tokens": 0,
                "cost_usd": None,
                "seconds": 1.0,
                "answer": "SBIN is at 812.40",
            }
            for case_id, repetitions in calls_by_case
            for calls in repetitions
        ]
        return {
            "summary": summarize(rows),
            "rows": rows,
            "label": "scripted",
            "session": "2026-12-09",
        }

    def failing(self, tmp_path, tier, report):
        """The thresholds the suite's committed file fails on for ``report``, through the adapter."""
        from evals.common import thresholds
        from evals.trading.suite import _result

        ids = dict.fromkeys(row["id"] for row in report["rows"])
        ctx = self.ctx(tmp_path, tier, [{"id": case_id, "issues": []} for case_id in ids])
        outcomes = thresholds.evaluate(
            _result(ctx, report), thresholds.load(ctx.suite), None, profile="ci", machine="m"
        )
        return [o.subject for o in thresholds.failed(outcomes)]

    def test_a_case_over_its_call_budget_in_an_earlier_repetition_fails_it(self, tmp_path):
        assert self.failing(tmp_path, "live", self.report(("quote", [10, 2]))) == [
            "quote.tool_calls max (repetition 1 of 2)"
        ]

    def test_two_clean_repetitions_each_within_the_suites_call_budget_pass(self, tmp_path):
        report = self.report(("a", [6, 6]), ("b", [8, 8]))
        assert report["summary"]["tool_calls"] == 28
        assert self.failing(tmp_path, "hermetic", report) == []

    def test_a_repetition_over_the_suites_call_budget_fails_and_is_named(self, tmp_path):
        report = self.report(("a", [12, 6]), ("b", [8, 4]))
        assert self.failing(tmp_path, "hermetic", report) == ["tool_calls max (repetition 1 of 2)"]


def test_the_runner_runs_no_trading_case_for_an_issue_none_is_linked_to(tmp_path):
    finished = subprocess.run(
        [
            sys.executable,
            "-m",
            "evals",
            "--suite",
            "trading",
            "--issue",
            "424242",
            "--profile",
            "ci",
            "--out",
            str(tmp_path),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    assert finished.returncode == 1, finished.stdout[-3000:] + finished.stderr[-3000:]
    assert "nothing ran (trading: nothing to run: none of its cases matches --issue 424242)" in (
        finished.stdout
    )
    card = json.loads((tmp_path / "scorecard.json").read_text(encoding="utf-8"))
    (trading,) = card["suites"]
    assert trading["verdict"] == "skipped" and trading["cases"]["total"] == 0
    assert not (tmp_path / "evidence" / "trading" / "report.json").exists()
