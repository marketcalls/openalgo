"""The evals framework: registry, thresholds, baselines, scorecard, redaction, timing, SQL and Node readers."""

from __future__ import annotations

import base64
import importlib
import json
import os
import socket
import subprocess
import sys
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
import pytest

from evals.common import baseline as baselines
from evals.common import case_where, cli, fake_wars, offline, registry, scorecard, thresholds, world
from evals.common.issues import bug_classes
from evals.common.node import playwright_cases, vitest_cases
from evals.common.redact import find, forms, marker, scrub
from evals.common.results import CaseResult, Measurement, SuiteResult, Total, suite_from_dict
from evals.common.timing import measure, percentile

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "evals" / "fixtures" / "cases.json"
MACHINE = "linux-0123456789"


def suite(*cases: CaseResult, metrics=(), notes=()) -> SuiteResult:
    return SuiteResult("demo", "agent", "hermetic", list(cases), list(metrics), notes=list(notes))


def case(case_id: str, passed: bool = True, measurements=(), issues=()) -> CaseResult:
    return CaseResult(
        case_id,
        passed,
        misses=[] if passed else ["it missed"],
        measurements=list(measurements),
        issues=list(issues),
    )


def rules(**raw) -> thresholds.Thresholds:
    return thresholds.parse({"suite": "demo", **raw}, "demo")


def base(**measurements) -> thresholds.Baseline:
    return thresholds.Baseline("demo", MACHINE, "3.12", "2026-12-01", "first", {}, measurements)


def evaluate(result, rule, before=None, profile="local", today=date(2026, 12, 9)):
    return thresholds.evaluate(result, rule, before, profile=profile, machine=MACHINE, today=today)


def failing(outcomes) -> list[str]:
    return [o.subject for o in thresholds.failed(outcomes)]


REASON = {"reason": "a written reason"}


def update(result, rule, before, reason="a long enough reason", **flags):
    return baselines.updated(result, rule, before, baselines.Update(reason, "abc", "ci", **flags))


def violations(**counts) -> SuiteResult:
    return suite(
        *(case(name, measurements=[Measurement("violations", n, "")]) for name, n in counts.items())
    )


EACH_CASE = rules(ratchet=[{"measurement": "*.violations", "target": 0, **REASON}])
P95 = rules(regression=[{"measurement": "p95", "max_percent": 10, "direction": "lower", **REASON}])


class TestRegistry:
    def test_the_trading_suites_are_registered_with_their_area_and_tier(self):
        found = {spec.name: spec for spec in registry.discover()}
        assert (found["trading"].area, found["trading"].tier) == ("agent", "hermetic")
        assert found["trading-live"].tier == "live"

    def test_a_manifest_without_a_why_or_with_an_unknown_area_is_refused(self, tmp_path):
        folder = tmp_path / "x"
        folder.mkdir()
        entry = {"name": "x", "area": "agent", "tier": "hermetic", "entry": "evals.x.suite:run"}
        (folder / "suite.json").write_text(json.dumps({"suites": [entry]}), encoding="utf-8")
        with pytest.raises(registry.RegistryError, match="why"):
            registry.discover(tmp_path)
        entry.update(why="because", area="weather")
        (folder / "suite.json").write_text(json.dumps({"suites": [entry]}), encoding="utf-8")
        with pytest.raises(registry.RegistryError, match="area"):
            registry.discover(tmp_path)

    def test_selection_by_area_keeps_the_tier_and_a_named_suite_runs_whatever_its_tier(self):
        specs = registry.discover()
        assert [
            s.name for s in registry.select(specs, areas=["agent"]) if s.name.startswith("trading")
        ] == ["trading"]
        assert [s.name for s in registry.select(specs, names=["trading-live"])] == ["trading-live"]
        with pytest.raises(registry.RegistryError):
            registry.select(specs, areas=["weather"])


class TestThresholds:
    def test_an_entry_without_a_reason_is_refused(self):
        with pytest.raises(thresholds.ThresholdError, match="reason"):
            rules(budget=[{"measurement": "x", "max": 1}])

    def test_the_gate_fails_on_a_failing_case_but_not_on_a_known_failure_still_failing(self):
        rule = rules(gate=REASON, known_failures=[{"id": "b", "issue": "#12", **REASON}])
        outcomes = evaluate(suite(case("a"), case("b", passed=False)), rule)
        assert failing(outcomes) == []
        known = [o for o in outcomes if o.kind == "known_failure"]
        assert [(o.subject, o.counted) for o in known] == [("b", False)]
        assert failing(evaluate(suite(case("a", passed=False), case("b", passed=False)), rule)) == [
            "case a",
            "every case passes",
        ]

    def test_a_known_failure_that_passes_fails_the_run_until_it_leaves_the_list(self):
        rule = rules(gate=REASON, known_failures=[{"id": "b", "issue": "#12", **REASON}])
        outcomes = evaluate(suite(case("a"), case("b")), rule)
        assert failing(outcomes) == ["b"]
        assert "remove it from known_failures" in thresholds.failed(outcomes)[0].note

    def test_a_pass_rate_below_its_floor_fails(self):
        rule = rules(pass_rate={"min": 0.75, **REASON})
        assert (
            failing(evaluate(suite(case("a"), case("b"), case("c"), case("d", False)), rule)) == []
        )
        assert failing(evaluate(suite(case("a"), case("b", False)), rule)) == ["cases passed"]

    def test_a_gate_and_a_pass_rate_may_each_judge_their_own_case_groups(self):
        def grouped(case_id, group, passed):
            found = case(case_id, passed)
            found.group = group
            return found

        rule = rules(
            gate={"groups": ["harness"], "hard": True, **REASON},
            pass_rate={"min": 0.5, "groups": ["model"], **REASON},
        )
        held = suite(
            grouped("h1", "harness", True),
            grouped("m1", "model", False),
            grouped("m2", "model", True),
        )
        assert failing(evaluate(held, rule)) == []
        broken = suite(grouped("h1", "harness", False), grouped("m1", "model", False))
        assert failing(evaluate(broken, rule)) == ["case h1", "every case passes", "cases passed"]

    def test_groups_must_name_case_groups(self):
        with pytest.raises(thresholds.ThresholdError, match="groups"):
            rules(gate={"groups": "harness", **REASON})
        with pytest.raises(thresholds.ThresholdError, match="groups"):
            rules(pass_rate={"min": 0.5, "groups": [], **REASON})

    def test_a_tolerance_takes_its_absolute_and_relative_parts_together(self):
        rule = rules(tolerance=[{"measurement": "*.rsi", "abs": 0.01, "rel": 0.001, **REASON}])
        near = case("x", measurements=[Measurement("rsi", 41.05, "", expected=41.0)])
        far = case("y", measurements=[Measurement("rsi", 41.1, "", expected=41.0)])
        assert failing(evaluate(suite(near), rule)) == []
        assert failing(evaluate(suite(far), rule)) == ["y.rsi"]

    def test_a_known_failures_measurements_are_reported_but_not_counted(self):
        rule = rules(
            gate=REASON,
            tolerance=[{"measurement": "*.iv", "abs": 0.01, **REASON}],
            known_failures=[{"id": "y", "issue": "#7", **REASON}],
        )
        far = Measurement("iv", 6.5, "%", expected=15.0)
        outcomes = evaluate(suite(case("y", passed=False, measurements=[far])), rule)
        assert failing(outcomes) == []
        reported = next(o for o in outcomes if o.kind == "tolerance")
        assert not reported.passed and not reported.counted and "#7" in reported.note
        fixed = Measurement("iv", 15.0, "%", expected=15.0)
        assert failing(evaluate(suite(case("y", measurements=[fixed])), rule)) == ["y"]

    def test_a_budget_checks_its_ceiling_and_its_floor_on_its_profiles_only(self):
        rule = rules(
            budget=[
                {"measurement": "p95", "max": 40, **REASON},
                {"measurement": "ticks", "min": 1000, "profiles": ["local"], **REASON},
            ]
        )
        result = suite(metrics=[Measurement("p95", 41.0, "ms"), Measurement("ticks", 900.0, "/s")])
        assert failing(evaluate(result, rule, profile="local")) == ["p95 max", "ticks min"]
        assert failing(evaluate(result, rule, profile="ci")) == ["p95 max"]

    def test_a_budget_on_a_known_failures_measurement_is_reported_but_not_counted(self):
        rule = rules(
            gate=REASON,
            budget=[{"measurement": "y.statements", "max": 60, **REASON}],
            known_failures=[{"id": "y", "issue": "#9", **REASON}],
        )
        over = Measurement("statements", 61.0, "statements")
        outcomes = evaluate(suite(case("y", passed=False, measurements=[over])), rule)
        assert failing(outcomes) == []
        reported = next(o for o in outcomes if o.kind == "budget")
        assert not reported.passed and not reported.counted and "#9" in reported.note
        assert failing(evaluate(suite(case("y", measurements=[over])), rule)) == [
            "y",
            "y.statements max",
        ]
        within = Measurement("statements", 40.0, "statements")
        assert failing(evaluate(suite(case("y", measurements=[within])), rule)) == ["y"]

    def test_a_ceiling_that_counts_while_known_fails_a_known_failure_that_grew(self):
        rule = rules(
            gate=REASON,
            budget=[
                {"measurement": "y.statements", "max": 60, **REASON},
                {"measurement": "y.statements", "max": 62, "counts_while_known": True, **REASON},
            ],
            known_failures=[{"id": "y", "issue": "#9", **REASON}],
        )

        def run(value: float) -> list[str]:
            measured = Measurement("statements", value, "statements")
            return failing(evaluate(suite(case("y", passed=False, measurements=[measured])), rule))

        assert run(61.0) == []
        assert run(62.0) == []
        assert run(63.0) == ["y.statements max"]
        assert run(600.0) == ["y.statements max"]

    def test_a_ceiling_that_counts_while_known_needs_its_case_among_the_known_failures(self):
        ceiling = {"measurement": "y.statements", "max": 62, "counts_while_known": True, **REASON}
        known = {"id": "y", "issue": "#9", **REASON}

        assert rules(budget=[ceiling], known_failures=[known]).budget
        with pytest.raises(thresholds.ThresholdError, match="y among the known failures"):
            rules(budget=[ceiling])
        with pytest.raises(thresholds.ThresholdError, match="y among the known failures"):
            rules(budget=[ceiling], known_failures=[{**known, "id": "z"}])

    def test_counts_while_known_must_be_true_or_false(self):
        with pytest.raises(thresholds.ThresholdError, match="counts_while_known"):
            rules(budget=[{"measurement": "x", "max": 1, "counts_while_known": "yes", **REASON}])

    def test_a_known_failure_hides_only_its_own_measurement_from_a_shared_budget(self):
        rule = rules(
            gate=REASON,
            budget=[{"measurement": "*.statements", "max": 60, **REASON}],
            known_failures=[{"id": "y", "issue": "#9", **REASON}],
        )
        over = Measurement("statements", 61.0, "statements")
        result = suite(
            case("y", passed=False, measurements=[over]),
            case("z", measurements=[over]),
            metrics=[Measurement("db.statements", 61.0, "statements")],
        )
        outcomes = evaluate(result, rule)
        assert sorted(failing(outcomes)) == ["db.statements max", "z.statements max"]
        hidden = [o for o in outcomes if o.kind == "budget" and not o.counted]
        assert [o.subject for o in hidden] == ["y.statements max"]

    def test_a_budget_on_a_measurement_the_run_did_not_make_fails_unless_cases_were_filtered(self):
        rule = rules(budget=[{"measurement": "p95", "max": 40, **REASON}])
        assert failing(evaluate(suite(), rule)) == ["p95"]
        assert failing(evaluate(suite(notes=["only: a"]), rule)) == []

    @pytest.mark.parametrize(
        ("raw", "subject"),
        [
            ({"gate": REASON}, "every case passes"),
            ({"pass_rate": {"min": 0.5, **REASON}}, "cases passed"),
            ({"known_failures": [{"id": "gone", "issue": "#12", **REASON}]}, "gone"),
            ({"tolerance": [{"measurement": "x.rsi", "abs": 0.1, **REASON}]}, "x.rsi"),
            ({"budget": [{"measurement": "p95", "max": 40, **REASON}]}, "p95"),
            (
                {
                    "regression": [
                        {"measurement": "p95", "max_percent": 10, "direction": "lower", **REASON}
                    ]
                },
                "p95",
            ),
            ({"ratchet": [{"measurement": "violations", "target": 0, **REASON}]}, "violations"),
        ],
        ids=["gate", "pass_rate", "known_failure", "tolerance", "budget", "regression", "ratchet"],
    )
    def test_a_rule_that_finds_nothing_it_checks_fails_unless_cases_were_filtered(
        self, raw, subject
    ):
        rule, before = rules(**raw), base(p95=10.0, violations=3.0)
        assert failing(evaluate(suite(), rule, before)) == [subject]
        assert failing(evaluate(suite(notes=["only: a"]), rule, before)) == []

    def test_a_full_run_fails_each_bound_its_baseline_holds_and_it_no_longer_measures(self):
        each_p95 = rules(
            regression=[{"measurement": "*.p95", "max_percent": 10, "direction": "lower", **REASON}]
        )
        before = base(**{"a.violations": 3.0, "b.violations": 9.0, "a.p95": 10.0, "b.p95": 10.0})
        run = suite(
            case(
                "a", measurements=[Measurement("violations", 3.0, ""), Measurement("p95", 10.0, "")]
            )
        )
        assert failing(evaluate(run, EACH_CASE, before)) == ["b.violations"]
        assert failing(evaluate(run, each_p95, before)) == ["b.p95"]
        partial = suite(*run.cases, notes=["only: a"])
        assert failing(evaluate(partial, EACH_CASE, before)) == []

    def test_a_known_failure_whose_case_was_skipped_is_reported_without_failing(self):
        rule = rules(known_failures=[{"id": "b", "issue": "#12", **REASON}])
        skipped = CaseResult("b", False, skipped="needs a browser")
        outcomes = evaluate(suite(case("a"), skipped), rule)
        assert failing(outcomes) == []
        assert [(o.subject, o.note) for o in outcomes] == [("b", "skipped: needs a browser")]

    def test_a_regression_applies_locally_on_the_baselines_own_machine_only(self):
        rule = rules(
            regression=[{"measurement": "p95", "max_percent": 10, "direction": "lower", **REASON}]
        )
        result = suite(metrics=[Measurement("p95", 12.0, "ms")])
        assert failing(evaluate(result, rule, base(p95=10.0))) == ["p95"]
        assert failing(evaluate(result, rule, base(p95=11.5))) == []
        assert failing(evaluate(result, rule, base(p95=10.0), profile="ci")) == []
        other = thresholds.Baseline("demo", "other", "3.12", "", "", {}, {"p95": 10.0})
        assert failing(evaluate(result, rule, other)) == []

    def test_higher_is_better_regresses_when_the_value_falls(self):
        rule = rules(
            regression=[{"measurement": "ticks", "max_percent": 5, "direction": "higher", **REASON}]
        )
        assert failing(
            evaluate(suite(metrics=[Measurement("ticks", 90.0, "/s")]), rule, base(ticks=100.0))
        ) == ["ticks"]

    def test_a_ratchet_may_fall_but_never_rise_and_says_how_far_it_has_to_go(self):
        rule = rules(
            ratchet=[{"measurement": "violations", "target": 0, "by": "2027-01-08", **REASON}]
        )
        lower = evaluate(
            suite(metrics=[Measurement("violations", 7.0, "")]), rule, base(violations=9.0)
        )
        assert failing(lower) == []
        assert "lowered from 9 to 7" in lower[0].note and "7 to go" in lower[0].note
        assert "30 days left" in lower[0].note
        higher = evaluate(
            suite(metrics=[Measurement("violations", 10.0, "")]), rule, base(violations=9.0)
        )
        assert failing(higher) == ["violations"]
        assert failing(evaluate(suite(metrics=[Measurement("violations", 10.0, "")]), rule)) == []


def calls(*counts: float) -> list[CaseResult]:
    """One case in each repetition of a ``--repeat`` run, each with its own tool call count."""
    return [case("quote", measurements=[Measurement("tool_calls", n, "calls")]) for n in counts]


class TestEveryRepetition:
    def test_a_budget_breached_in_an_earlier_repetition_fails_though_the_last_is_within_it(self):
        rule = rules(budget=[{"measurement": "*.tool_calls", "max": 6, **REASON}])
        assert failing(evaluate(suite(*calls(10, 2)), rule)) == [
            "quote.tool_calls max (repetition 1 of 2)"
        ]
        assert failing(evaluate(suite(*calls(2, 10)), rule)) == [
            "quote.tool_calls max (repetition 2 of 2)"
        ]
        assert failing(evaluate(suite(*calls(2, 3)), rule)) == []

    def test_the_committed_trading_live_budget_holds_each_repetition_to_six_calls(self):
        rule = thresholds.load("trading-live")
        assert "quote.tool_calls max (repetition 1 of 2)" in failing(
            evaluate(suite(*calls(10, 2)), rule, profile="ci")
        )

    def test_a_pass_rate_counts_every_repetition_of_a_case(self):
        rule = rules(pass_rate={"min": 0.75, **REASON})
        assert failing(evaluate(suite(case("a", False), case("a"), case("b")), rule)) == [
            "cases passed"
        ]

    def test_the_gate_names_each_failing_repetition(self):
        outcomes = evaluate(suite(case("a", False), case("a")), rules(gate=REASON))
        assert failing(outcomes) == ["case a (repetition 1 of 2)", "every case passes"]

    def test_a_tolerance_holds_in_every_repetition(self):
        rule = rules(tolerance=[{"measurement": "*.rsi", "abs": 0.01, **REASON}])
        far, near = (
            case("x", measurements=[Measurement("rsi", value, "", expected=41.0)])
            for value in (41.5, 41.0)
        )
        assert failing(evaluate(suite(far, near), rule)) == ["x.rsi (repetition 1 of 2)"]

    def test_a_regression_and_a_ratchet_judge_every_repetition_against_the_baseline(self):
        rule = rules(
            regression=[
                {"measurement": "*.tool_calls", "max_percent": 10, "direction": "lower", **REASON}
            ],
            ratchet=[{"measurement": "*.tool_calls", "target": 0, **REASON}],
        )
        outcomes = evaluate(suite(*calls(10, 2)), rule, base(**{"quote.tool_calls": 3.0}))
        assert failing(outcomes) == [
            "quote.tool_calls (repetition 1 of 2)",
            "quote.tool_calls (repetition 1 of 2)",
        ]
        assert {o.kind for o in thresholds.failed(outcomes)} == {"regression", "ratchet"}

    def test_a_known_failure_that_failed_in_any_repetition_still_counts_as_failing(self):
        rule = rules(gate=REASON, known_failures=[{"id": "b", "issue": "#12", **REASON}])
        outcomes = evaluate(suite(case("b", False), case("b")), rule)
        assert failing(outcomes) == []
        assert failing(evaluate(suite(case("b"), case("b")), rule)) == ["b"]

    def test_a_total_over_the_cases_is_made_for_each_repetition_on_its_own(self):
        result = SuiteResult(
            "demo",
            "agent",
            "hermetic",
            [
                case("a", measurements=[Measurement("calls", c, "calls"), Measurement("s", s, "s")])
                for c, s in ((5, 1.0), (1, 3.0))
            ]
            + [
                case("b", measurements=[Measurement("calls", c, "calls"), Measurement("s", s, "s")])
                for c, s in ((3, 2.0), (9, 5.0))
            ],
            totals=[Total("calls", "calls", "sum", "calls"), Total("s_median", "s", "median", "s")],
        )
        measured = result.measured()
        assert [m.value for m in measured["calls"]] == [8.0, 10.0]
        assert [m.value for m in measured["s_median"]] == [1.5, 4.0]
        rule = rules(budget=[{"measurement": "calls", "max": 9, **REASON}])
        assert failing(evaluate(result, rule)) == ["calls max (repetition 2 of 2)"]
        once = SuiteResult("demo", "agent", "hermetic", result.cases[::2], totals=result.totals)
        assert [m.value for m in once.measured()["calls"]] == [8.0]
        assert failing(evaluate(once, rule)) == []
        assert suite_from_dict(json.loads(json.dumps(result.to_dict()))) == result

    def test_a_baseline_is_never_set_from_a_run_with_repeated_cases(self):
        with pytest.raises(baselines.BaselineRefused, match="more than once"):
            update(suite(*calls(10, 2)), rules(gate=REASON), None)


class TestBaselines:
    @pytest.fixture
    def cli_update(self, tmp_path, monkeypatch):
        """``--update-baseline`` as the CLI runs it, with the suite's baseline kept in ``tmp_path``."""
        load, write = baselines.load, baselines.write
        monkeypatch.setattr(cli, "REPO", tmp_path)
        monkeypatch.setattr(baselines, "load", lambda name, folder=tmp_path: load(name, folder))
        monkeypatch.setattr(baselines, "write", lambda data, folder=tmp_path: write(data, folder))

        def run(results, rule, *flags):
            monkeypatch.setattr(thresholds, "load", lambda name: rule)
            args = cli._parser().parse_args(
                ["--update-baseline", "--reason", "a long enough reason", "--profile", "ci", *flags]
            )
            return cli._update_baselines(results, args, "abc")

        return run

    def test_a_baseline_moves_only_with_a_reason_and_from_a_whole_run(self):
        rule = rules(gate=REASON)
        with pytest.raises(baselines.BaselineRefused, match="reason"):
            update(suite(case("a")), rule, None, reason="")
        with pytest.raises(baselines.BaselineRefused, match="some of its cases"):
            update(suite(case("a"), notes=["only: a"]), rule, None)

    def test_a_ratchet_is_raised_only_when_asked_and_the_update_says_so(self):
        rule = rules(ratchet=[{"measurement": "violations", "target": 0, **REASON}])
        result = suite(metrics=[Measurement("violations", 10.0, "")])
        with pytest.raises(baselines.BaselineRefused, match="raise-ratchet"):
            update(result, rule, base(violations=9.0))
        payload = update(result, rule, base(violations=9.0), raise_ratchet=True)
        assert payload["measurements"] == {"violations": 10.0}
        assert baselines.loosened_in([payload]) == [
            "demo: violations 9 to 10, raised with --raise-ratchet"
        ]
        assert payload["machine"] == baselines.machine_id() and payload["python"]

    def test_an_update_that_stops_measuring_a_ratchet_writes_nothing_and_the_bound_holds(
        self, cli_update, tmp_path
    ):
        rule = rules(ratchet=[{"measurement": "violations", "target": 0, **REASON}])
        baselines.write({"suite": "demo", "measurements": {"violations": 9.0}})
        with pytest.raises(baselines.BaselineRefused, match="violations"):
            cli_update([suite(case("a"))], rule)
        kept = baselines.load("demo")
        assert kept is not None and kept.measurements == {"violations": 9.0}
        later = suite(case("a"), metrics=[Measurement("violations", 10.0, "")])
        assert failing(evaluate(later, rule, kept)) == ["violations"]

    def test_an_update_keeps_every_bound_unless_drop_baseline_names_it(self):
        before = base(**{"a.violations": 3.0, "b.violations": 9.0})
        with pytest.raises(baselines.BaselineRefused, match=r"b\.violations.*--drop-baseline"):
            update(violations(a=3.0), EACH_CASE, before)
        payload = update(violations(a=3.0), EACH_CASE, before, drop={"b.violations"})
        assert payload["measurements"] == {"a.violations": 3.0}
        assert baselines.loosened_in([payload]) == [
            "demo: b.violations 9 dropped with --drop-baseline (no longer measured)"
        ]

    def test_raise_ratchet_raises_a_ratchet_but_lets_none_go(self):
        before = base(**{"a.violations": 3.0, "b.violations": 9.0})
        with pytest.raises(baselines.BaselineRefused, match=r"b\.violations"):
            update(violations(a=4.0), EACH_CASE, before, raise_ratchet=True)

    def test_drop_baseline_names_a_bound_the_update_loses_or_nothing_is_written(self, cli_update):
        baselines.write({"suite": "demo", "measurements": {"a.violations": 3.0}})
        with pytest.raises(baselines.BaselineRefused, match=r"--drop-baseline a\.violation:"):
            cli_update([violations(a=3.0)], EACH_CASE, "--drop-baseline", "a.violation")
        kept = baselines.load("demo")
        assert kept is not None and kept.recorded == ""

    def test_a_run_that_fails_its_thresholds_sets_no_baseline(self):
        with pytest.raises(baselines.BaselineRefused, match="case b"):
            update(suite(case("a"), case("b", False)), rules(gate=REASON), None)
        over = rules(budget=[{"measurement": "calls", "max": 6, **REASON}])
        with pytest.raises(baselines.BaselineRefused, match="calls max"):
            update(suite(case("a"), metrics=[Measurement("calls", 10.0, "")]), over, None)

    def test_an_update_on_another_machine_does_not_carry_off_its_timings(self):
        elsewhere = base(p95=10.0)
        run = suite(case("a"), metrics=[Measurement("p95", 10.0, "ms")])
        with pytest.raises(baselines.BaselineRefused, match=f"p95.*{MACHINE}"):
            update(run, P95, elsewhere)
        payload = update(run, P95, elsewhere, drop={"p95"})
        assert payload["machine"] == baselines.machine_id()
        assert baselines.loosened_in([payload]) == [
            f"demo: p95 10 dropped with --drop-baseline (a timing from machine {MACHINE})"
        ]
        here = replace(elsewhere, machine=baselines.machine_id())
        assert baselines.loosened_in([update(run, P95, here)]) == []

    def test_a_regression_past_its_limit_moves_the_baseline_flagged(self):
        here = replace(base(p95=10.0), machine=baselines.machine_id())
        slower = suite(case("a"), metrics=[Measurement("p95", 14.0, "ms")])
        assert baselines.loosened_in([update(slower, P95, here)]) == [
            "demo: p95 10 to 14, past its 10% regression limit"
        ]

    def test_a_baseline_is_replaced_whole_or_left_as_it_was(self, tmp_path, monkeypatch):
        baselines.write({"suite": "demo", "measurements": {"violations": 9.0}}, tmp_path)

        def interrupted(*_):
            raise OSError("disk full")

        monkeypatch.setattr(os, "replace", interrupted)
        with pytest.raises(OSError, match="disk full"):
            baselines.write({"suite": "demo", "measurements": {}}, tmp_path)
        kept = baselines.load("demo", tmp_path)
        assert kept is not None and kept.measurements == {"violations": 9.0}
        assert [path.name for path in tmp_path.iterdir()] == ["demo.json"]


class TestScorecard:
    def info(self, complete=True) -> scorecard.RunInfo:
        return scorecard.RunInfo(
            "2026-12-09T10:00:00", 1.0, "ci", MACHINE, "3.12", "abc", complete=complete
        )

    def score(self, result, **raw):
        rule = rules(**raw)
        return scorecard.score_suite(result, rule, evaluate(result, rule, profile="ci"), "why")

    def test_a_known_failure_in_a_hard_gate_passes_the_run_but_not_production_grade(self):
        known = [{"id": "b", "issue": "#12", **REASON}]
        hard = self.score(
            suite(case("a"), case("b", False)), gate={"hard": True, **REASON}, known_failures=known
        )
        card = scorecard.build([hard], self.info())
        assert card["verdict"] == "pass" and card["production_grade"] is False
        assert card["production_gaps"] == ["demo carries 1 known failure(s)"]
        assert scorecard.build([hard], self.info(), strict=True)["verdict"] == "fail"
        assert scorecard.build([hard], self.info(complete=False))["production_grade"] is None

    def test_the_markdown_names_each_threshold_and_each_failing_case_with_its_issue(self):
        result = suite(case("a", False, issues=[1591]))
        card = scorecard.build([self.score(result, gate={"hard": True, **REASON})], self.info())
        text = scorecard.markdown(card)
        assert "**Result: FAIL.**" in text and "### demo (hard gate): FAIL" in text
        assert "[#1591](https://github.com/marketcalls/openalgo/issues/1591)" in text
        assert card["issues_covered"] == {"agent": {"issues": 1, "passing": 0}}

    def test_compare_shows_the_cases_and_measurements_that_moved(self):
        first = scorecard.build(
            [
                self.score(
                    suite(case("a", False), metrics=[Measurement("p95", 10.0, "ms")]), gate=REASON
                )
            ],
            self.info(),
        )
        second = scorecard.build(
            [self.score(suite(case("a"), metrics=[Measurement("p95", 12.0, "ms")]), gate=REASON)],
            self.info(),
        )
        text = scorecard.compare(first, second)
        assert "- a: fail to pass" in text and "| p95 | 10 ms | 12 ms | +20.0% |" in text

    def test_compare_shows_a_measurement_that_one_side_lacks(self):
        first, second = (
            scorecard.build(
                [self.score(suite(case("a"), metrics=[metric]), gate=REASON)], self.info()
            )
            for metric in (Measurement("violations", 9.0, ""), Measurement("rows", 3.0, ""))
        )
        text = scorecard.compare(first, second)
        assert "| violations | 9 | - | gone |" in text and "| rows | - | 3 | new |" in text

    def test_the_scorecard_flags_each_bound_an_update_loosened(self):
        loosened = ("demo: b.violations 9 dropped with --drop-baseline",)
        info = replace(self.info(), loosened=loosened)
        text = scorecard.markdown(
            scorecard.build([self.score(suite(case("a")), gate=REASON)], info)
        )
        assert "> - demo: b.violations 9 dropped with --drop-baseline" in text

    def test_compare_keeps_each_repetition_of_a_repeated_case_apart(self):
        first, second = (
            scorecard.build([self.score(suite(*calls(*counts)), gate=REASON)], self.info())
            for counts in ((10, 2), (2, 2))
        )
        text = scorecard.compare(first, second)
        assert "| quote.tool_calls (repetition 1 of 2) | 10 calls | 2 calls | -80.0% |" in text
        assert "| quote.tool_calls (repetition 2 of 2) | 2 calls | 2 calls | +0.0% |" in text

    def test_bug_classes_count_a_guard_an_eval_case_and_neither(self):
        records = [
            {"number": 1, "bug_class": "race", "guard": "lock test"},
            {"number": 2, "bug_class": "race"},
            {"number": 3, "bug_class": "race"},
        ]
        assert bug_classes(records, linked=[3]) == [
            {"bug_class": "race", "issues": 3, "guarded": 1, "evaluated": 1, "neither": 1}
        ]

    def test_a_suite_result_survives_its_json_form(self):
        result = suite(
            case("a", measurements=[Measurement("x", 1.5, "ms", expected=1.0)], issues=[7])
        )
        assert suite_from_dict(json.loads(json.dumps(result.to_dict()))) == result


class TestRedaction:
    def test_a_secret_is_found_and_scrubbed_in_each_of_its_encodings(self):
        secret = "canary-Zx81+/kQ=secret"
        text = f"raw {secret} url canary-Zx81%2B%2FkQ%3Dsecret b64 {base64.b64encode(secret.encode()).decode()}"
        assert [f.secret for f in find(text, {"vault": secret}, "logs")] == ["vault"]
        assert scrub(text, {"vault": secret}).count(marker("vault")) == 3

    def test_the_marker_survives_the_apps_own_log_redaction(self):
        from utils.logging import redact_text

        assert redact_text(f"refused {marker('ANTHROPIC_API_KEY')}") == (
            "refused [secret ANTHROPIC_API_KEY]"
        )

    def test_a_credential_shape_is_scrubbed_with_no_value_known(self):
        assert "sk-" not in scrub("key sk-abcdefghijklmnopqrstu end", {})


class TestCaseWhere:
    def test_where_names_each_file_with_its_functions_and_drops_notes(self):
        where = "a/b.py Kit.one, two and three (a note); c.py"
        assert case_where.places(where) == [("a/b.py", ["Kit.one", "two", "three"]), ("c.py", [])]

    def test_a_missing_file_or_function_is_named(self, tmp_path):
        (tmp_path / "m.py").write_text("class Kit:\n    async def run(self):\n        pass\n")
        assert case_where.problems("m.py Kit.run and Kit", tmp_path) == []
        assert case_where.problems("m.py gone; n.py", tmp_path) == [
            "m.py has no gone",
            "n.py does not exist",
        ]

    def test_only_a_failing_case_ends_with_where_to_look(self):
        case = {"where": "m.py run"}
        assert case_where.with_where(case, []) == []
        assert case_where.with_where(case, ["sent twice"]) == [
            "sent twice",
            "where to look: m.py run",
        ]

    def test_the_failure_report_lists_failing_cases_and_thresholds_not_known_ones(self, tmp_path):
        card = {
            "suites": [
                {
                    "suite": "demo",
                    "outcomes": [
                        {"kind": "gate", "subject": "case a", "passed": False, "reason": "r"},
                        {
                            "kind": "budget",
                            "subject": "x max",
                            "passed": False,
                            "reason": "slow",
                            "note": "",
                            "counted": True,
                        },
                        {
                            "kind": "known_failure",
                            "subject": "k",
                            "passed": False,
                            "reason": "bug",
                            "counted": False,
                        },
                    ],
                    "result": {
                        "cases": [
                            {
                                "id": "a",
                                "passed": False,
                                "misses": ["sent twice", "where to look: m.py run"],
                                "why": "once",
                            },
                            {"id": "k", "passed": False, "misses": ["known"], "why": "w"},
                        ]
                    },
                }
            ]
        }
        path = tmp_path / "scorecard.json"
        path.write_text(json.dumps(card))
        assert case_where.failure_report(path, "printed").splitlines() == [
            "demo: budget x max",
            "  rule: slow",
            "demo: case a failed",
            "  sent twice",
            "  where to look: m.py run",
            "  rule: once",
        ]
        assert case_where.failure_report(tmp_path / "none.json", "printed") == "printed"


class TestOffline:
    def test_the_whatsapp_client_cannot_be_imported_and_the_fake_leaves_it_blocked(
        self, monkeypatch
    ):
        monkeypatch.delitem(sys.modules, "wars", raising=False)
        offline.without_native_network_clients()
        with pytest.raises(ImportError):
            importlib.import_module("wars")
        with fake_wars.served_by(fake_wars.WhatsAppServer()) as served:
            assert importlib.import_module("wars").WhatsApp is served
        assert sys.modules["wars"] is None

    def test_a_broker_call_is_answered_503_and_loopback_reaches_the_apps_transport(
        self, monkeypatch
    ):
        from utils import httpx_client
        from utils.lazy import LazyInit

        def app_client():
            return httpx.Client(
                transport=httpx.MockTransport(lambda _: httpx.Response(200, text="app"))
            )

        monkeypatch.setattr(httpx_client, "_build_client", app_client)
        monkeypatch.setattr(httpx_client, "_client", LazyInit(app_client, name="httpx-client"))
        offline.broker_calls_answered_here()
        offline.broker_calls_answered_here()
        client = httpx_client.get_httpx_client()
        broker = client.get("https://broker.invalid/funds")
        assert broker.status_code == 503
        assert broker.json() == offline.NO_BROKER_ANSWER
        for url in ("http://127.0.0.1:9/mcp", "http://localhost:9/mcp", "http://[::1]:9/mcp"):
            assert client.post(url).text == "app"
        httpx_client.cleanup_httpx_client()


class TestNetworkGuard:
    def test_a_lookup_of_another_host_is_refused_and_recorded(self):
        guard = world.NetworkGuard()
        lookup = world._guarded_lookup(lambda host, *args, **kwargs: [host], guard)
        with pytest.raises(socket.gaierror):
            lookup("example.com", None)
        assert guard.blocked == ["lookup example.com"]

    def test_loopback_and_this_computers_own_name_stay_open(self):
        guard = world.NetworkGuard()
        lookup = world._guarded_lookup(lambda host, *args, **kwargs: [host], guard)
        for host in ("localhost", "127.0.0.1", socket.gethostname(), socket.gethostname().upper()):
            assert lookup(host, None) == [host]
        assert guard.blocked == []


class TestTiming:
    def test_percentiles_interpolate_between_ranks(self):
        assert percentile([1, 2, 3, 4], 50) == 2.5
        assert percentile([10.0], 99) == 10.0
        assert percentile(list(range(1, 101)), 95) == pytest.approx(95.05)

    def test_a_measurement_discards_its_warm_up_and_takes_the_median_across_runs(self):
        runs = iter([[1000.0], [1.0, 2.0, 3.0], [10.0, 20.0, 30.0], [2.0, 4.0, 6.0]])
        stats = measure(lambda: next(runs), warmup=1, repeats=3)
        assert len(stats.runs) == 3
        assert {m.name: m.value for m in stats.measurements("turn", "ms")}["turn.p50"] == 4.0


class TestSqlCounter:
    def test_statements_are_counted_per_scope_and_slow_ones_kept_without_parameters(self):
        from sqlalchemy import create_engine, text

        from evals.common.sql import QueryCounter

        engine = create_engine("sqlite://")
        with QueryCounter(slow_ms=0.0) as counter:
            with counter.scope("turn"), engine.connect() as conn:
                conn.execute(text("select :secret"), {"secret": "canary-value"})
                conn.execute(text("select 2"))
        assert counter.total("turn") == 2
        assert counter.slow and all("canary-value" not in q.statement for q in counter.slow)


class _Source:
    """A value store and a read-through cache over it, with and without a fill generation."""

    def __init__(self) -> None:
        self.value = "old"
        self.cache: dict[str, str] = {}
        self.generation = 0

    def load(self) -> str:
        return self.value

    def read_naive(self) -> str:
        if "k" in self.cache:
            return self.cache["k"]
        value = self.load()
        self.cache["k"] = value
        return value

    def read_guarded(self) -> str:
        if "k" in self.cache:
            return self.cache["k"]
        generation = self.generation
        value = self.load()
        if generation == self.generation:
            self.cache["k"] = value
        return value

    def write(self, value: str) -> None:
        self.value = value
        self.cache.clear()
        self.generation += 1


class TestStaging:
    def test_a_write_staged_between_load_and_fill_shows_a_naive_cache_stale(self):
        from evals.common.staging import stage_call

        source = _Source()
        with stage_call(source, "load") as stage:
            stage.start(source.read_naive)
            source.write("new")
            assert stage.finish() == "old"
        assert source.read_naive() == "old"

    def test_a_generation_refuses_the_staged_fill(self):
        from evals.common.staging import stage_call

        source = _Source()
        with stage_call(source, "load") as stage:
            stage.start(source.read_guarded)
            source.write("new")
            assert stage.finish() == "old"
        assert source.read_guarded() == "new"

    def test_only_the_reader_is_held_and_the_seam_is_put_back(self):
        from evals.common.staging import stage_call

        source = _Source()
        original = source.load
        with stage_call(source, "load") as stage:
            stage.start(source.read_naive)
            assert source.load() == "old"
            stage.finish()
        assert source.load == original

    def test_a_read_that_never_loads_is_reported(self):
        from evals.common.staging import StagingError, stage_call

        source = _Source()
        source.cache["k"] = "cached"
        with stage_call(source, "load") as stage, pytest.raises(StagingError):
            stage.start(source.read_naive)

    def test_a_staged_query_holds_after_its_statement_and_others_read_through(self):
        from sqlalchemy import Column, Integer, String, create_engine
        from sqlalchemy.orm import declarative_base, scoped_session, sessionmaker
        from sqlalchemy.pool import StaticPool

        from evals.common.staging import stage_query

        engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
        )
        session = scoped_session(sessionmaker(bind=engine))
        base: Any = declarative_base()
        base.query = session.query_property()

        class Row(base):
            __tablename__ = "rows"
            id = Column(Integer, primary_key=True)
            mode = Column(String)

        base.metadata.create_all(engine)
        session.add(Row(id=1, mode="auto"))
        session.commit()
        with stage_query(Row, copy=lambda row: row.mode) as stage:
            stage.start(lambda: Row.query.filter_by(id=1).first())
            Row.query.filter_by(id=1).first().mode = "semi_auto"
            session.commit()
            assert stage.finish() == "auto"
        assert "query" not in vars(Row)
        assert Row.query.filter_by(id=1).first().mode == "semi_auto"
        session.remove()


class TestChildWorld:
    def test_a_child_keeps_the_parents_ports_and_reads_no_env_file(self, tmp_path):
        script = (
            "import json, os, sys\n"
            "from pathlib import Path\n"
            "from evals.common.world import enter_child_world\n"
            "guard = enter_child_world(Path(sys.argv[1]))\n"
            "import dotenv\n"
            "print(json.dumps({'port': os.environ['ZMQ_PORT'], 'dotenv': dotenv.load_dotenv(),"
            " 'guarded': guard is not None}))\n"
        )
        env = {**os.environ, "ZMQ_PORT": "41234"}
        finished = subprocess.run(
            [sys.executable, "-c", script, str(tmp_path)],
            cwd=Path(__file__).resolve().parents[1],
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
            check=True,
        )
        seen = json.loads(finished.stdout.strip().splitlines()[-1])
        assert seen == {"port": "41234", "dotenv": False, "guarded": True}


class TestNodeReports:
    def test_a_playwright_report_becomes_cases_with_measurements_and_artifacts(self):
        report = {
            "suites": [
                {
                    "title": "dashboard.spec.ts",
                    "specs": [
                        {
                            "title": "loads fast",
                            "tests": [
                                {
                                    "projectName": "chromium",
                                    "status": "unexpected",
                                    "annotations": [
                                        {
                                            "type": "measurement",
                                            "description": '{"name": "lcp", "value": 2100, "unit": "ms"}',
                                        }
                                    ],
                                    "results": [
                                        {
                                            "duration": 1500,
                                            "errors": [{"message": "LCP over budget"}],
                                            "attachments": [
                                                {"name": "shot", "path": "shots/dash.png"}
                                            ],
                                        }
                                    ],
                                }
                            ],
                        }
                    ],
                }
            ]
        }
        (found,) = playwright_cases(report)
        assert found.id == "dashboard.spec.ts > loads fast [chromium]" and not found.passed
        assert found.measurements == [Measurement("lcp", 2100.0, "ms")]
        assert found.artifacts == ["shots/dash.png"] and found.misses == ["LCP over budget"]

    def test_a_vitest_report_becomes_cases(self):
        report = {
            "testResults": [
                {
                    "assertionResults": [
                        {"fullName": "copy has no dashes", "status": "passed", "duration": 5},
                        {"fullName": "todo", "status": "todo"},
                    ]
                }
            ]
        }
        cases = vitest_cases(report)
        assert [(c.id, c.passed, c.skipped) for c in cases] == [
            ("copy has no dashes", True, None),
            ("todo", False, "todo"),
        ]


FIXTURES = "evals.fixtures.suites"


def _stdlib_test_package(tmp_path) -> Path:
    """A folder holding a regular ``test`` package, as CPython's own on CI's Python 3.14."""
    folder = tmp_path / "stdlib"
    (folder / "test").mkdir(parents=True, exist_ok=True)
    (folder / "test" / "__init__.py").write_text("", encoding="utf-8")
    return folder


def _start_worker(
    tmp_path, entry, tier="hermetic", *, env=None, cases=None, only=(), issue=None
) -> subprocess.Popen:
    """Start one suite in a worker process, on a Python whose ``test`` is the standard library's."""
    spec = {
        "suite": "demo",
        "area": "agent",
        "tier": tier,
        "entry": entry,
        "profile": "ci",
        "root": str(tmp_path / "root"),
        "evidence_dir": str(tmp_path / "run" / "evidence" / "demo"),
        "only": list(only),
        "issue": issue,
        "cases": str(cases) if cases else None,
        "out": str(tmp_path / "result.json"),
    }
    (tmp_path / "spec.json").write_text(json.dumps(spec), encoding="utf-8")
    child_env = {k: v for k, v in os.environ.items() if k != "OPENALGO_EVAL_LIVE"}
    child_env["PYTHONPATH"] = str(_stdlib_test_package(tmp_path))
    child_env.update(env or {})
    with (tmp_path / "worker-output.txt").open("wb") as output:
        return subprocess.Popen(
            [sys.executable, "-m", "evals.common.worker", str(tmp_path / "spec.json")],
            cwd=ROOT,
            env=child_env,
            stdout=output,
            stderr=subprocess.STDOUT,
        )


def _result_of(tmp_path, worker: subprocess.Popen) -> dict:
    worker.wait(timeout=120)
    output = (tmp_path / "worker-output.txt").read_text(encoding="utf-8", errors="replace")
    assert worker.returncode == 0, output[-3000:]
    return json.loads((tmp_path / "result.json").read_text(encoding="utf-8"))


def _worker(tmp_path, entry, tier="hermetic", **options) -> dict:
    return _result_of(tmp_path, _start_worker(tmp_path, entry, tier, **options))


class TestWorker:
    def test_a_suite_that_raises_comes_back_with_its_error_and_where(self, tmp_path):
        result = _worker(tmp_path, f"{FIXTURES}:raising_suite")
        assert result["error"].startswith("RuntimeError: the fixture broke")
        assert "raising_suite" in result["error"]

    def test_a_live_suite_is_skipped_without_the_live_switch(self, tmp_path):
        result = _worker(tmp_path, f"{FIXTURES}:raising_suite", tier="live")
        assert result["skipped"].startswith("set OPENALGO_EVAL_LIVE=1")
        assert result["error"] is None

    def test_a_suite_that_adds_its_repetitions_into_one_metric_comes_back_with_an_error(
        self, tmp_path
    ):
        result = _worker(tmp_path, f"{FIXTURES}:summed_repetitions_suite", cases=CASES)
        assert result["error"].startswith(
            "reported tool_calls over every repetition at once; a figure made from the cases "
            "is a Total"
        )

    def test_a_suite_total_comes_back_for_each_repetition(self, tmp_path):
        result = _worker(tmp_path, f"{FIXTURES}:totalled_repetitions_suite", cases=CASES)
        assert result["error"] is None
        calls = suite_from_dict(result).measured()["tool_calls"]
        assert [metric.value for metric in calls] == [8.0, 6.0]

    def test_a_hermetic_suite_is_imported_with_the_network_already_closed(self, tmp_path):
        result = _worker(tmp_path, "evals.fixtures.network_suite:run")
        assert result["error"] is None
        guarded = "_guarded_connect.<locals>.connect"
        assert result["notes"] == [f"at import: {guarded}", f"at run: {guarded}"]

    def test_a_live_suite_keeps_the_network_it_was_asked_for(self, tmp_path):
        result = _worker(
            tmp_path,
            "evals.fixtures.network_suite:run",
            tier="live",
            env={"OPENALGO_EVAL_LIVE": "1"},
        )
        assert result["error"] is None
        assert not any("_guarded_connect" in note for note in result["notes"])


class TestSecretsInLogs:
    def test_a_secret_registered_mid_run_and_raised_reaches_no_log_stderr_or_result(self, tmp_path):
        from evals.fixtures.suites import CANARY

        result = _worker(tmp_path, f"{FIXTURES}:leaking_suite", env={"LOG_TO_FILE": "True"})
        log_dir = tmp_path / "root" / "log"
        written = {
            "stdout and stderr": (tmp_path / "worker-output.txt").read_text(encoding="utf-8"),
            "errors.jsonl": (log_dir / "errors.jsonl").read_text(encoding="utf-8"),
            "log file": "".join(p.read_text(encoding="utf-8") for p in log_dir.glob("*.log")),
            "result": (tmp_path / "result.json").read_text(encoding="utf-8"),
        }
        assert forms(CANARY) >= {CANARY, quote(CANARY, safe=""), json.dumps(CANARY)[1:-1]}
        leaked = {where: [f for f in forms(CANARY) if f in text] for where, text in written.items()}
        assert leaked == {where: [] for where in written}
        assert "refused [secret canary]" in written["stdout and stderr"]
        assert "thread refused [secret canary]" in written["stdout and stderr"]
        assert written["errors.jsonl"].count("[secret canary]") == 4
        assert "in a body" in written["log file"]
        assert result["error"].startswith("RuntimeError: refused [secret canary]")


class TestCaseFilter:
    def test_an_issue_runs_only_the_cases_linked_to_it(self, tmp_path):
        result = _worker(tmp_path, f"{FIXTURES}:selected_cases_suite", cases=CASES, issue=1591)
        assert [case["id"] for case in result["cases"]] == ["linked"]
        assert result["error"] is None

    def test_a_filter_that_leaves_no_case_does_not_start_the_suite(self, tmp_path):
        result = _worker(tmp_path, f"{FIXTURES}:raising_suite", cases=CASES, issue=424242)
        assert result["skipped"] == "nothing to run: none of its cases matches --issue 424242"
        assert result["error"] is None and result["cases"] == []

    def test_a_suite_that_runs_a_case_the_filter_left_out_fails(self, tmp_path):
        result = _worker(tmp_path, f"{FIXTURES}:every_case_suite", cases=CASES, only=["linked"])
        assert result["error"].startswith("ran unlinked, which --only linked left out")

    def test_without_a_filter_a_suite_gets_every_case(self, tmp_path):
        result = _worker(tmp_path, f"{FIXTURES}:selected_cases_suite", cases=CASES)
        assert [case["id"] for case in result["cases"]] == ["linked", "unlinked"]

    def test_a_manifest_names_a_case_file_that_must_be_there(self, tmp_path):
        folder = tmp_path / "x"
        folder.mkdir()
        entry = {
            "name": "x",
            "area": "agent",
            "tier": "hermetic",
            "entry": "evals.x.suite:run",
            "why": "because",
            "cases": "cases.json",
        }
        (folder / "suite.json").write_text(json.dumps({"suites": [entry]}), encoding="utf-8")
        with pytest.raises(registry.RegistryError, match="case file"):
            registry.discover(tmp_path)
        (folder / "cases.json").write_text("[]", encoding="utf-8")
        (spec,) = registry.discover(tmp_path)
        assert spec.cases == folder / "cases.json"

    def test_the_trading_suites_name_their_case_file(self):
        found = {spec.name: spec for spec in registry.discover()}
        assert (
            found["trading"].cases
            == found["trading-live"].cases
            == (ROOT / "evals" / "trading" / "cases.json")
        )


class TestStaleResults:
    def test_a_worker_that_exits_without_a_result_fails_its_suite_over_an_older_one(self, tmp_path):
        stale = tmp_path / "suites" / "demo.json"
        stale.parent.mkdir(parents=True)
        stale.write_text(json.dumps(suite(case("old", True)).to_dict()), encoding="utf-8")
        spec = registry.SuiteSpec(
            "demo", "agent", "hermetic", f"{FIXTURES}:exiting_suite", "why", 120, tmp_path
        )
        result = cli._run_worker(spec, tmp_path, cli._parser().parse_args([]), "ci")
        assert result.error == "the worker exited 3"
        assert result.cases == []
        assert not stale.exists()


ADDRESS_DEFAULTS = {
    "ZMQ_PORT": "5555",
    "WEBSOCKET_PORT": "8765",
    "FLATTRADE_ORDER_RELAY_PORT": "5655",
    "FLASK_PORT": "5000",
    "ZMQ_HOST": "0.0.0.0",
    "WEBSOCKET_HOST": "0.0.0.0",
    "FLASK_HOST_IP": "0.0.0.0",
    "HOST_SERVER": "http://127.0.0.1:5000",
    "OPENALGO_HOST": "http://127.0.0.1:5000",
    "WEBSOCKET_URL": "ws://127.0.0.1:8765",
    "MCP_LOOPBACK_URL": "http://127.0.0.1:5000",
}
PORT_NAMES = ("ZMQ_PORT", "WEBSOCKET_PORT", "FLATTRADE_ORDER_RELAY_PORT", "FLASK_PORT")


@pytest.fixture
def restored_environ():
    saved = dict(os.environ)
    yield
    os.environ.clear()
    os.environ.update(saved)


class TestPortIsolation:
    def test_a_world_and_its_children_use_fresh_loopback_ports_whatever_it_inherited(
        self, tmp_path
    ):
        result = _worker(tmp_path, f"{FIXTURES}:addresses_suite", env=ADDRESS_DEFAULTS)
        assert result["error"] is None, result["error"]
        seen = json.loads(result["cases"][0]["evidence"])
        world = seen["worker"]
        assert seen["child"] == world
        ports = [int(world[name]) for name in PORT_NAMES]
        assert len(set(ports)) == len(PORT_NAMES)
        assert not set(ports) & {5555, 8765, 5655, 5000}
        assert world["ZMQ_HOST"] == world["WEBSOCKET_HOST"] == world["FLASK_HOST_IP"] == "127.0.0.1"
        assert (
            world["HOST_SERVER"]
            == world["OPENALGO_HOST"]
            == f"http://127.0.0.1:{world['FLASK_PORT']}"
        )
        assert world["WEBSOCKET_URL"] == f"ws://127.0.0.1:{world['WEBSOCKET_PORT']}"
        assert world["MCP_LOOPBACK_URL"] is None

    def test_a_world_drops_inherited_broker_keys_and_keeps_the_order_feed_off(
        self, tmp_path, restored_environ
    ):
        from evals.common.world import BROKER_KEYS, scratch_environment

        for name in BROKER_KEYS:
            os.environ[name] = "left-by-another-test"
        os.environ["ORDER_UPDATES_ENABLED"] = "TRUE"
        scratch_environment(tmp_path)
        assert [name for name in BROKER_KEYS if name in os.environ] == []
        assert os.environ["ORDER_UPDATES_ENABLED"] == "FALSE"

    def test_two_worlds_never_share_a_port(self, tmp_path, restored_environ):
        from evals.common.world import scratch_environment

        first = scratch_environment(tmp_path / "a")
        second = scratch_environment(tmp_path / "b")
        first_ports = {first[name] for name in PORT_NAMES}
        second_ports = {second[name] for name in PORT_NAMES}
        assert len(first_ports) == len(second_ports) == len(PORT_NAMES)
        assert not first_ports & second_ports
        assert {name: os.environ[name] for name in PORT_NAMES} == {
            name: second[name] for name in PORT_NAMES
        }

    def test_a_publish_from_a_world_never_reaches_the_bus_its_environment_named(self, tmp_path):
        import zmq

        from utils.isolated_ports import free_ports

        (live_port,) = free_ports(1)
        context = zmq.Context()
        live_bus = context.socket(zmq.SUB)
        live_bus.setsockopt(zmq.LINGER, 0)
        live_bus.setsockopt(zmq.SUBSCRIBE, b"")
        live_bus.bind(f"tcp://127.0.0.1:{live_port}")
        stray = []
        try:
            worker = _start_worker(
                tmp_path,
                f"{FIXTURES}:publishing_suite",
                env={"ZMQ_HOST": "127.0.0.1", "ZMQ_PORT": str(live_port)},
            )
            while worker.poll() is None or live_bus.poll(200):
                if live_bus.poll(100):
                    stray.append(live_bus.recv_multipart())
            result = _result_of(tmp_path, worker)
        finally:
            live_bus.close()
            context.term()
        assert stray == [], "a publish from the world reached the bus its environment named"
        (heard,) = result["cases"]
        assert heard["passed"], f"the world's own bus heard nothing: {heard['evidence']}"
        assert json.loads(heard["evidence"])["zmq_port"] != live_port


def test_the_runner_runs_the_trading_suite_and_writes_a_passing_scorecard(tmp_path):
    finished = subprocess.run(
        [
            sys.executable,
            "-m",
            "evals",
            "--suite",
            "trading",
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
    assert finished.returncode == 0, finished.stdout[-3000:] + finished.stderr[-3000:]
    card = json.loads((tmp_path / "scorecard.json").read_text(encoding="utf-8"))
    (trading,) = card["suites"]
    assert (
        trading["verdict"] == "pass" and trading["cases"]["passed"] == trading["cases"]["total"] > 0
    )
    assert card["production_grade"] is None
    assert (tmp_path / "scorecard.md").read_text(encoding="utf-8").startswith("# Evals scorecard")
    assert (tmp_path / "evidence" / "trading" / "report.json").exists()


class TestScratchWorldFolders:
    def test_the_oauth_signing_keys_are_kept_in_the_world(self, tmp_path):
        world = tmp_path / "world"
        code = (
            "import os, sys; from pathlib import Path; "
            "from evals.common.world import scratch_environment; "
            "scratch_environment(Path(sys.argv[1])); "
            "from utils import oauth_keys; print(Path(oauth_keys.KEYS_DIR).resolve())"
        )
        finished = subprocess.run(
            [sys.executable, "-c", code, str(world)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=120,
            check=True,
        )
        assert Path(finished.stdout.strip().splitlines()[-1]) == (world / "oauth-keys").resolve()


def _free_port() -> int:
    import socket

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


class TestChildWorld:
    def test_a_child_shares_the_world_and_has_no_network_or_dotenv(self, tmp_path, monkeypatch):
        from evals.common.child import child_world

        monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'shared.db').as_posix()}")
        monkeypatch.setenv("API_KEY_PEPPER", "p" * 64)
        out, port = tmp_path / "facts.json", _free_port()
        target = "evals.fixtures.child_world:world_facts"
        with child_world(
            target, tmp_path, name="facts", args=(str(out), str(port)), port=port
        ) as child:
            assert child.running()
            facts = json.loads(out.read_text(encoding="utf-8"))
        assert not child.running()
        assert facts["database"].endswith("shared.db") and facts["pepper"] == "p" * 64
        assert "the network is closed" in facts["outside"]
        assert facts["dotenv_loads"] is False

    def test_a_child_that_exits_before_its_port_opens_is_a_failure_with_its_output(self, tmp_path):
        from evals.common.child import ChildFailed, child_world

        with pytest.raises(ChildFailed, match="No module named"):
            with child_world(
                "evals.no_such_module:run", tmp_path, name="broken", port=_free_port()
            ):
                pass


class TestLiftedCreateApp:
    def test_the_named_hooks_run_in_app_py_order_with_its_cookie_and_secret_settings(
        self, monkeypatch
    ):
        from flask import Flask

        from evals.common.app_hooks import lift_create_app

        monkeypatch.setenv("APP_KEY", "k" * 64)
        monkeypatch.setenv("HOST_SERVER", "https://openalgo.example")
        app = Flask("lifted")
        names = lift_create_app(app, hook_names=["check_session_expiry", "drop_ended_sessions"])
        assert names == ["drop_ended_sessions", "check_session_expiry"]
        assert [hook.__name__ for hook in app.before_request_funcs[None]] == names
        assert app.secret_key == "k" * 64
        assert app.config["SESSION_COOKIE_SECURE"] is True
        assert app.config["SESSION_COOKIE_NAME"] == "__Secure-session"
        assert app.config["SESSION_COOKIE_SAMESITE"] == "Lax"

    def test_create_apps_own_refusal_of_a_short_app_key_is_kept(self, monkeypatch):
        from flask import Flask

        from evals.common.app_hooks import lift_create_app

        monkeypatch.setenv("APP_KEY", "short")
        with pytest.raises(RuntimeError, match="APP_KEY must be at least 32 characters"):
            lift_create_app(Flask("short-key"))

    def test_a_hook_app_py_does_not_have_is_refused(self, monkeypatch):
        from flask import Flask

        from evals.common.app_hooks import LiftError, lift_create_app

        monkeypatch.setenv("APP_KEY", "k" * 64)
        with pytest.raises(LiftError, match="no_such_hook"):
            lift_create_app(Flask("missing"), hook_names=["no_such_hook"])
