"""The evals framework: registry, thresholds, baselines, scorecard, redaction, timing, SQL and Node readers."""

from __future__ import annotations

import base64
import json
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

from evals.common import baseline as baselines
from evals.common import registry, scorecard, thresholds
from evals.common.issues import bug_classes
from evals.common.node import playwright_cases, vitest_cases
from evals.common.redact import find, scrub
from evals.common.results import CaseResult, Measurement, SuiteResult, suite_from_dict
from evals.common.timing import measure, percentile

ROOT = Path(__file__).resolve().parents[1]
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


def raising_suite(ctx):
    raise RuntimeError("the fixture broke")


def _worker(tmp_path, entry, tier="hermetic") -> dict:
    out = tmp_path / "result.json"
    spec = {
        "suite": "demo",
        "area": "agent",
        "tier": tier,
        "entry": entry,
        "profile": "ci",
        "root": str(tmp_path / "root"),
        "evidence_dir": str(tmp_path / "run" / "evidence" / "demo"),
        "out": str(out),
    }
    (tmp_path / "spec.json").write_text(json.dumps(spec), encoding="utf-8")
    env = {k: v for k, v in __import__("os").environ.items() if k != "OPENALGO_EVAL_LIVE"}
    subprocess.run(
        [sys.executable, "-m", "evals.common.worker", str(tmp_path / "spec.json")],
        cwd=ROOT,
        env=env,
        capture_output=True,
        timeout=120,
        check=True,
    )
    return json.loads(out.read_text(encoding="utf-8"))


class TestWorker:
    def test_a_suite_that_raises_comes_back_with_its_error_and_where(self, tmp_path):
        result = _worker(tmp_path, "test.test_evals_framework:raising_suite")
        assert result["error"].startswith("RuntimeError: the fixture broke")
        assert "raising_suite" in result["error"]

    def test_a_live_suite_is_skipped_without_the_live_switch(self, tmp_path):
        result = _worker(tmp_path, "test.test_evals_framework:raising_suite", tier="live")
        assert result["skipped"].startswith("set OPENALGO_EVAL_LIVE=1")
        assert result["error"] is None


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


def _world_facts(out: str, port: str) -> None:
    """A child's target: what it sees of the world, then a port held until it is stopped."""
    import os
    import socket
    import time

    try:
        socket.create_connection(("203.0.113.9", 80), timeout=1).close()
        outside = "open"
    except OSError as exc:
        outside = str(exc)
    import dotenv

    facts = {
        "database": os.environ.get("DATABASE_URL"),
        "pepper": os.environ.get("API_KEY_PEPPER"),
        "outside": outside,
        "dotenv_loads": bool(dotenv.load_dotenv()),
    }
    Path(out).write_text(json.dumps(facts), encoding="utf-8")
    listener = socket.socket()
    listener.bind(("127.0.0.1", int(port)))
    listener.listen()
    while True:
        time.sleep(0.2)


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
        target = "test.test_evals_framework:_world_facts"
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
