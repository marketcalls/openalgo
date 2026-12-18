"""The math evals judge what they should, and the Python suites run end to end."""

from __future__ import annotations

import json
import math
import subprocess
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path
from statistics import median

import pytest

from evals.common import thresholds
from evals.common.results import CaseResult, Measurement
from evals.math import forward_data, reference, vectors
from evals.math.cases import Check, Tolerances, load
from evals.math.expiry_data import STOCK_AFTER_CUTOFF, STOCK_EXPIRY_DAY, STOCK_TRADING_CLOSE
from evals.math.frontend import FrontendCase, judge
from evals.math.options import chain_forward, hold_chain_forward
from evals.math.orders import HISTORIC_GUESS, unit_guesses
from evals.math.pnl import unguarded_divisions

ROOT = Path(__file__).resolve().parents[1]
PYTHON_SUITES = ("math-options", "math-orders", "math-pnl", "math-portfolio", "math-indicators")
TOLERANCES = Tolerances(
    [
        {"measurement": "case.*", "abs": 0.1, "reason": "wide"},
        {"measurement": "case.tight", "abs": 0.001, "reason": "narrow"},
    ]
)


class TestCheck:
    def test_the_strictest_matching_tolerance_applies(self):
        check = Check("case", TOLERANCES)
        assert check.near("loose", 1.05, 1.0)
        assert not check.near("tight", 1.05, 1.0)
        assert check.misses == ["tight 1.05, expected 1 (off by 0.05, allowed 0.001)"]

    def test_a_measurement_no_tolerance_covers_fails(self):
        check = Check("other", TOLERANCES)
        assert not check.near("x", 1.0, 1.0)
        assert check.misses == ["x: no tolerance in the thresholds file covers it"]

    def test_a_missing_or_infinite_value_fails_without_a_measurement(self):
        check = Check("case", TOLERANCES)
        assert not check.near("gone", None, 1.0)
        assert not check.near("inf", math.inf, 1.0)
        assert check.measurements == []

    def test_a_count_is_recorded_for_a_ratchet_with_no_expected_value(self):
        check = Check("case", TOLERANCES)
        check.count("violations", 3, "files")
        assert check.measurements == [Measurement("violations", 3.0, "files")]
        assert check.misses == []


class TestReference:
    def test_the_normal_cdf_matches_printed_tables(self):
        assert reference.norm_cdf(1.96) == pytest.approx(0.9750021048517795, abs=1e-16)

    def test_black76_matches_haug(self):
        option = reference.Option("c", 19.0, 19.0, 0.75, 0.10, 0.28)
        assert reference.black76(option)["price"] == pytest.approx(1.7011, abs=5e-5)

    def test_xirr_matches_excel(self):
        flows = [
            (date.fromisoformat(day), amount)
            for day, amount in vectors.portfolio_data.EXCEL_XIRR_FLOWS
        ]
        assert reference.xirr(flows) == pytest.approx(0.373362535, abs=5e-9)

    def test_a_partial_exit_keeps_the_open_half_marked(self):
        fills = [reference.Fill("BUY", 100, 100.0), reference.Fill("SELL", 50, 110.0)]
        assert reference.cash_flow_pnl(fills, 120.0) == 1500.0
        assert reference.average_cost(fills) == (50.0, 100.0, 500.0)

    def test_a_flip_reopens_at_the_fill_price(self):
        fills = [reference.Fill("BUY", 150, 200.0), reference.Fill("SELL", 225, 210.0)]
        assert reference.average_cost(fills) == (-75.0, 210.0, 1500.0)

    def test_a_loss_on_every_day_is_a_drawdown(self):
        assert reference.max_drawdown([-0.01, -0.02]) == pytest.approx(-0.0298)

    def test_an_exact_tie_has_two_nearest_ticks(self):
        assert [float(t) for t in reference.nearest_tick(24000.025, 0.05)] == [24000.0, 24000.05]

    @pytest.mark.parametrize("expiry", ["28JUL26", "29SEP26", "29DEC26"])
    def test_time_value_ends_at_1530_in_every_window_of_the_trading_close(self, expiry):
        cutoff = reference.expiry_instant(expiry)
        assert cutoff.timetz() == time(15, 30, tzinfo=reference.IST)
        assert cutoff.date() == datetime.strptime(expiry, "%d%b%y").date()

    def test_a_leg_after_the_cutoff_has_no_days_left(self):
        assert STOCK_AFTER_CUTOFF.cutoff < STOCK_AFTER_CUTOFF.at < STOCK_TRADING_CLOSE
        assert STOCK_AFTER_CUTOFF.days == 0.0
        assert STOCK_EXPIRY_DAY.days == pytest.approx(90 / 1440)


def _pair_forwards(rows):
    return [
        row["strike"] + row["ce"]["ltp"] - row["pe"]["ltp"]
        for row in rows
        if row["ce"]["ltp"] > 0 and row["pe"]["ltp"] > 0
    ]


def _atm_pair_alone(rows, atm_strike, underlying):
    return _pair_forwards([row for row in rows if row["strike"] == atm_strike])[0]


def _underlying_for_want_of_pairs(rows, atm_strike, underlying):
    forwards = _pair_forwards(rows)
    return median(forwards) if len(forwards) >= 3 else underlying


def _underlying_outside_two_percent(rows, atm_strike, underlying):
    forward = _atm_pair_alone(rows, atm_strike, underlying)
    return forward if abs(forward - underlying) <= 0.02 * underlying else underlying


def _vote_of_the_priced_pairs(rows, atm_strike, underlying):
    forwards = _pair_forwards(rows)
    return median(forwards) if len(forwards) >= 3 else _atm_pair_alone(rows, atm_strike, underlying)


class TestChainForward:
    @staticmethod
    def _missed(read):
        check = Check("forward-checked-against-underlying", Tolerances.of("math-options"))
        hold_chain_forward(check, read)
        return [miss.split()[0] for miss in check.misses]

    @pytest.mark.parametrize("scenario", forward_data.SCENARIOS, ids=lambda scenario: scenario.id)
    def test_every_honest_pair_implies_the_forward_by_parity(self, scenario):
        rows = forward_data.rows(scenario)
        stale = scenario.stale_atm_forward
        honest = [row for row in rows if stale is None or row["strike"] != scenario.atm_strike]
        assert _pair_forwards(honest) == pytest.approx(
            [scenario.forward] * len(scenario.priced or honest), abs=1e-9
        )
        if stale is not None:
            assert _atm_pair_alone(rows, scenario.atm_strike, 0.0) == pytest.approx(stale, abs=1e-9)

    def test_the_atm_pair_alone_fails_only_where_it_is_stale(self):
        assert self._missed(_atm_pair_alone) == ["forward_stale_atm_pair"]

    def test_the_underlying_for_want_of_pairs_fails_the_thin_far_expiry(self):
        assert self._missed(_underlying_for_want_of_pairs) == [
            "forward_far_two_pairs",
            "forward_far_lone_atm_pair",
        ]

    def test_a_band_around_the_underlying_fails_every_chain(self):
        assert len(self._missed(_underlying_outside_two_percent)) == len(forward_data.SCENARIOS)

    def test_a_vote_of_the_priced_pairs_passes(self):
        assert self._missed(_vote_of_the_priced_pairs) == []

    def test_a_reader_that_asks_for_the_expiry_is_handed_it(self):
        handed = []

        def read(rows, atm_strike, underlying, expiry_dt=None):
            handed.append(expiry_dt)
            return 0.0

        chain_forward(read, forward_data.FAR_FORWARD)
        left = handed[0] - datetime.now(reference.IST)
        assert handed[0].utcoffset() == timedelta(hours=5, minutes=30)
        assert left.total_seconds() == pytest.approx(365 * 86400, abs=60)


def test_the_committed_tables_are_what_the_reference_writes():
    for name, payload in vectors.tables().items():
        assert load(name) == payload, name


class TestScans:
    def test_the_unit_guess_scan_finds_the_historic_pattern(self):
        assert unit_guesses([("x.py", HISTORIC_GUESS)]) == ["x.py:2"]

    def test_a_fixed_conversion_is_not_a_guess(self):
        assert unit_guesses([("x.py", "def f(paise):\n    return paise / 100\n")]) == []

    def test_a_division_is_guarded_by_a_test_or_a_handler(self):
        source = (
            "def f(a, b):\n    return a / b if b else 0\n\n\n"
            "def g(a, b):\n    try:\n        return a / b\n    except ZeroDivisionError:\n        return 0\n\n\n"
            "def h(a, b):\n    return a / b\n"
        )
        assert unguarded_divisions([("x.py", source)]) == ["x.py:13"]


class TestFrontendJudge:
    CASE = FrontendCase("case", "why", "formula", (1631,))

    def test_a_case_missing_from_the_report_fails(self):
        result = judge(self.CASE, None, TOLERANCES)
        assert not result.passed and result.misses == ["not in the vitest report"]
        assert result.issues == [1631]

    def test_measurements_are_held_to_the_thresholds(self):
        found = CaseResult("case", True, measurements=[Measurement("tight", 1.05, "", 1.0)])
        result = judge(self.CASE, found, TOLERANCES)
        assert not result.passed
        assert result.misses == ["tight 1.05, expected 1 (off by 0.05, allowed 0.001)"]

    def test_a_vitest_failure_keeps_its_first_line(self):
        found = CaseResult("case", False, misses=["AssertionError: x\n    at file.ts:1"])
        assert judge(self.CASE, found, TOLERANCES).misses == ["AssertionError: x"]


@pytest.mark.parametrize("suite", (*PYTHON_SUITES, "math-frontend"))
def test_every_math_threshold_loads_with_its_reasons(suite):
    loaded = thresholds.load(suite)
    assert loaded.tolerance or loaded.ratchet


def test_the_python_math_suites_pass_apart_from_their_known_failures(tmp_path):
    out = tmp_path / "report"
    suites = [arg for suite in PYTHON_SUITES for arg in ("--suite", suite)]
    finished = subprocess.run(
        [sys.executable, "-m", "evals", *suites, "--profile", "ci", "--out", str(out)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=900,
        check=False,
    )
    assert finished.returncode == 0, finished.stdout[-3000:] + finished.stderr[-3000:]
    scorecard = json.loads((out / "scorecard.json").read_text(encoding="utf-8"))
    assert sorted(suite["suite"] for suite in scorecard["suites"]) == sorted(PYTHON_SUITES)
    assert {suite["verdict"] for suite in scorecard["suites"]} == {"pass"}
