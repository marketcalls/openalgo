"""The evals framework: registry, thresholds, baselines, scorecard, redaction, timing, SQL and Node readers."""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from evals.common import baseline as baselines
from evals.common import cli, registry, scorecard, thresholds
from evals.common.issues import bug_classes
from evals.common.node import playwright_cases, vitest_cases
from evals.common.redact import find, scrub
from evals.common.results import CaseResult, Measurement, SuiteResult, suite_from_dict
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
        assert failing(evaluate(suite(case("a", passed=False)), rule)) == [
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

    def test_a_tolerance_takes_its_absolute_and_relative_parts_together(self):
        rule = rules(tolerance=[{"measurement": "*.rsi", "abs": 0.01, "rel": 0.001, **REASON}])
        near = case("x", measurements=[Measurement("rsi", 41.05, "", expected=41.0)])
        far = case("y", measurements=[Measurement("rsi", 41.1, "", expected=41.0)])
        assert failing(evaluate(suite(near), rule)) == []
        assert failing(evaluate(suite(far), rule)) == ["y.rsi"]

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

    def test_a_budget_on_a_measurement_the_run_did_not_make_fails_unless_cases_were_filtered(self):
        rule = rules(budget=[{"measurement": "p95", "max": 40, **REASON}])
        assert failing(evaluate(suite(), rule)) == ["p95"]
        assert failing(evaluate(suite(notes=["only: a"]), rule)) == []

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


class TestBaselines:
    def test_a_baseline_moves_only_with_a_reason_and_from_a_whole_run(self):
        rule = rules(gate=REASON)
        with pytest.raises(baselines.BaselineRefused, match="reason"):
            baselines.updated(suite(case("a")), rule, None, reason="", commit="abc")
        with pytest.raises(baselines.BaselineRefused, match="some of its cases"):
            baselines.updated(
                suite(case("a"), notes=["only: a"]),
                rule,
                None,
                reason="a long enough reason",
                commit="abc",
            )

    def test_a_ratchet_is_raised_only_when_asked_and_the_update_says_so(self):
        rule = rules(ratchet=[{"measurement": "violations", "target": 0, **REASON}])
        result = suite(metrics=[Measurement("violations", 10.0, "")])
        with pytest.raises(baselines.BaselineRefused, match="raise-ratchet"):
            baselines.updated(
                result, rule, base(violations=9.0), reason="a long enough reason", commit="abc"
            )
        payload = baselines.updated(
            result,
            rule,
            base(violations=9.0),
            reason="a long enough reason",
            commit="abc",
            raise_ratchet=True,
        )
        assert payload["measurements"] == {"violations": 10.0}
        assert baselines.raised_in([payload]) == ["demo: violations 9 to 10"]
        assert payload["machine"] == baselines.machine_id() and payload["python"]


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
        assert scrub(text, {"vault": secret}).count("[secret:vault]") == 3

    def test_a_credential_shape_is_scrubbed_with_no_value_known(self):
        assert "sk-" not in scrub("key sk-abcdefghijklmnopqrstu end", {})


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
