"""The Agent performance suite measures what it says, refuses a turn that went wrong, and runs end to end."""

from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from evals.agent_performance import metrics
from evals.agent_performance.suite import (
    MEMORY_TURNS_CASE,
    QUOTE_TURNS,
    STATEMENTS_CASE,
    asked_cases,
    statements_budget,
)
from evals.agent_performance.workload import TurnSample
from evals.common.case_where import failure_report
from evals.common.context import SuiteContext

ROOT = Path(__file__).resolve().parents[1]
GOOD = TurnSample(
    status=200,
    frames=("start", "tool_start", "tool_end", "token", "done"),
    tools=("get_quote",),
    wall_ms=300.0,
    model_ms=20.0,
    first_frame_ms=100.0,
    before_model_ms=90.0,
    after_model_ms=80.0,
    statements=39,
    model_requests=2,
    tool_bytes=54000,
    system_bytes=30000,
)


def by_name(found):
    return {m.name: m.value for m in found}


class TestTurnMisses:
    def test_whole_quote_turns_pass(self):
        assert metrics.turn_misses([GOOD, GOOD]) == []

    def test_a_failed_request_an_error_frame_no_quote_or_no_end_is_named(self):
        turns = [
            replace(GOOD, status=500),
            replace(GOOD, frames=("start", "error", "done")),
            replace(GOOD, tools=("get_history",)),
            replace(GOOD, frames=("start", "tool_start")),
        ]
        assert metrics.turn_misses(turns) == [
            "turn 1 answered 500",
            "turn 2 sent an error frame",
            "turn 3 never called get_quote",
            "turn 4 never finished",
        ]

    def test_at_most_five_misses_are_listed(self):
        assert len(metrics.turn_misses([replace(GOOD, status=500)] * 9)) == 5


class TestMeasurements:
    def test_overhead_is_wall_time_less_the_model_s_own(self):
        assert GOOD.overhead_ms == 280.0

    def test_sizes_take_the_largest_request_and_the_median_request_count(self):
        found = by_name(
            metrics.sizes([GOOD, replace(GOOD, tool_bytes=60000, model_requests=3), GOOD], 34)
        )
        assert found == {
            "tool_definition_bytes": 60000.0,
            "system_prompt_bytes": 30000.0,
            "tools_offered": 34.0,
            "model_requests_per_turn": 2.0,
        }

    def test_statements_are_the_median_and_the_most_in_one_turn(self):
        found = by_name(metrics.database([GOOD, replace(GOOD, statements=45), GOOD], 1))
        assert found == {
            "db.statements_per_turn": 39.0,
            "db.statements_per_turn_max": 45.0,
            "db.slow_statements": 1.0,
        }

    def test_memory_growth_is_after_less_before(self):
        assert by_name(metrics.memory(500.0, 517.25)) == {
            "memory.rss_growth_mb": 17.25,
            "memory.rss_mb": 517.2,
        }

    def test_timing_reports_percentiles_for_each_part(self):
        names = set(by_name(metrics.timing([[GOOD, GOOD], [GOOD, GOOD]])))
        assert {"turn_overhead_ms.p95", "first_frame_ms.p95", "model_ms.p50"} <= names

    def test_a_part_missing_from_a_run_is_not_reported(self):
        names = set(by_name(metrics.timing([[replace(GOOD, first_frame_ms=None)]])))
        assert "first_frame_ms.p95" not in names and "turn_overhead_ms.p95" in names


def test_only_the_asked_for_case_comes_back(tmp_path):
    def asked(only):
        ctx = SuiteContext(
            suite="agent-performance",
            area="agent",
            tier="hermetic",
            profile="ci",
            root=tmp_path,
            evidence_dir=tmp_path / "evidence",
            only=frozenset(only),
        )
        return [case.id for case in asked_cases(ctx, [GOOD], [GOOD], "turns.json")]

    assert asked(()) == [QUOTE_TURNS, MEMORY_TURNS_CASE, STATEMENTS_CASE]
    assert asked({QUOTE_TURNS}) == [QUOTE_TURNS]
    assert asked({MEMORY_TURNS_CASE}) == [MEMORY_TURNS_CASE]
    assert asked({STATEMENTS_CASE}) == [STATEMENTS_CASE]


def test_a_turn_over_the_statement_budget_fails_its_case(tmp_path):
    ctx = SuiteContext(
        suite="agent-performance",
        area="agent",
        tier="hermetic",
        profile="ci",
        root=tmp_path,
        evidence_dir=tmp_path / "evidence",
        only=frozenset({STATEMENTS_CASE}),
    )
    budget = int(statements_budget("agent-performance"))
    within = replace(GOOD, statements=budget)
    over = replace(GOOD, statements=budget + 1)
    (held,) = asked_cases(ctx, [within, within], [], "turns.json")
    (broken,) = asked_cases(ctx, [within, over], [], "turns.json")
    assert held.passed and held.measurements[0].value == budget
    assert not broken.passed and broken.measurements[0].value == budget + 1


@pytest.mark.timeout(600)
def test_the_suite_runs_whole_quote_turns_within_its_ci_budgets(tmp_path):
    out = tmp_path / "report"
    finished = subprocess.run(
        [
            sys.executable,
            "-m",
            "evals",
            "--suite",
            "agent-performance",
            "--profile",
            "ci",
            "--out",
            str(out),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )
    assert finished.returncode == 0, failure_report(
        out / "scorecard.json", finished.stdout[-3000:] + finished.stderr[-3000:]
    )
    result = json.loads((out / "suites" / "agent-performance.json").read_text(encoding="utf-8"))
    measured = {metric["name"] for metric in result["metrics"]}
    assert {"turn_overhead_ms.p95", "tool_definition_bytes", "memory.rss_growth_mb"} <= measured
