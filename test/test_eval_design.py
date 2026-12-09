"""The design suite scores the browser run's results as it should, and its judge as the rubric says."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from evals.common.registry import discover
from evals.common.thresholds import load
from evals.design import judge, score, suite

ROOT = Path(__file__).resolve().parents[1]
CASES = json.loads((ROOT / "evals" / "design" / "cases.json").read_text(encoding="utf-8"))
REVIEW_CASES = json.loads(
    (ROOT / "evals" / "design" / "review_cases.json").read_text(encoding="utf-8")
)
CASE = {case["id"]: case for case in CASES}


def tally(count=0, key_count=0, routes=(), key_routes=(), examples=()):
    return {
        "count": count,
        "keyCount": key_count,
        "routes": list(routes),
        "keyRoutes": list(key_routes),
        "examples": list(examples),
    }


def example(route="/positions", sel="th", detail="wide", theme="light", state="loaded"):
    return {
        "route": route,
        "theme": theme,
        "state": state,
        "sel": sel,
        "detail": detail,
        "widths": [360],
    }


def results(**rules):
    empty = {case["rule"]: tally() for case in CASES if "rule" in case}
    return {
        "renders": {
            "planned": 4,
            "measured": 3,
            "redirected": [{"route": "/leverage", "to": "/dashboard"}],
            "boundaries": [],
            "unfinished": [],
            "pageErrors": [],
            "unmocked": [{"endpoint": "GET /api/x", "routes": ["/faq"]}],
            "blocked": ["ws://127.0.0.1:9"],
            "ms": {"total": 4000, "max": 1500, "mean": 1000},
        },
        "rules": {**empty, **rules},
        "axe": [],
        "visual": [],
        "shots": {"/positions light loaded": ["positions--light--loaded--390.jpg"]},
        "gallery": [],
        "static": {
            "totals": {field: 3 for _, field in score.STATIC_FIELDS},
            "pagesReadingData": 100,
            "missingLoading": 18,
            "missingEmpty": 26,
            "missingError": 33,
            "missingRetry": 91,
            "toastErrorOnly": 0,
        },
    }


class TestScore:
    def test_a_gate_fails_on_any_violation_and_names_one_with_its_screenshot(self):
        found = results(
            **{"layout.scroll": tally(2, 1, ["/positions", "/faq"], ["/positions"], [example()])}
        )
        (case,) = score.score(found, [CASE["layout.scroll"]], shots_prefix="evidence/design/shots")
        assert not case.passed
        assert case.misses == [
            "2 violations on 2 pages, such as /positions light loaded at 360: th: wide"
        ]
        assert case.artifacts == ["evidence/design/shots/positions--light--loaded--390.jpg"]
        assert case.issues == [1507]
        assert {m.name: m.value for m in case.measurements} == {"violations": 2.0, "pages": 2.0}

    def test_a_gate_with_nothing_found_passes(self):
        (case,) = score.score(results(), [CASE["contrast.text"]], shots_prefix="x")
        assert case.passed and case.misses == []

    def test_a_ratchet_passes_and_carries_its_count_for_the_threshold(self):
        found = results(**{"space.scale": tally(40, 3, ["/a"], ["/positions"], [example()])})
        (case,) = score.score(found, [CASE["space.scale"]], shots_prefix="x")
        assert case.passed
        assert case.measurements[0].value == 40

    def test_a_key_page_rule_counts_key_pages_only(self):
        examples = [example(route="/faq"), example(route="/positions")]
        found = results(
            **{"state.designed": tally(5, 2, ["/faq", "/positions"], ["/positions"], examples)}
        )
        (case,) = score.score(found, [CASE["state.designed"]], shots_prefix="x")
        assert case.measurements[0].value == 2
        assert "/faq" not in case.evidence

    def test_axe_counts_every_node_on_the_key_pages(self):
        found = results()
        found["axe"] = [
            {
                "route": "/orderbook",
                "theme": "dark",
                "findings": [
                    {
                        "id": "button-name",
                        "impact": "critical",
                        "help": "Buttons need names",
                        "nodes": 4,
                        "targets": ["#x"],
                    }
                ],
            }
        ]
        (case,) = score.score(found, [CASE["a11y.axe"]], shots_prefix="x")
        assert not case.passed
        assert case.measurements[0].value == 4
        assert "button-name (critical)" in case.evidence

    def test_coverage_names_redirects_and_unmocked_reads_and_fails_on_an_unfinished_render(self):
        found = results()
        (case,) = score.score(found, [CASE["suite.coverage"]], shots_prefix="x")
        assert case.passed
        assert "redirected: /leverage -> /dashboard" in case.evidence
        assert "unmocked: GET /api/x (/faq)" in case.evidence
        found["renders"]["unfinished"] = ["faq--dark--loaded"]
        (case,) = score.score(found, [CASE["suite.coverage"]], shots_prefix="x")
        assert not case.passed

    def test_a_crash_fails_its_case(self):
        found = results()
        found["renders"]["boundaries"] = ["/sandbox"]
        found["renders"]["pageErrors"] = [
            {"route": "sandbox--light--loaded", "message": "error boundary: x is undefined"}
        ]
        (case,) = score.score(found, [CASE["render.crash"]], shots_prefix="x")
        assert not case.passed
        assert "sandbox--light--loaded: error boundary: x is undefined" in case.evidence

    def test_visual_reports_each_page_and_fails_without_a_baseline(self):
        found = results()
        found["visual"] = [
            {
                "route": "/positions",
                "baseline": "positions--light--loaded--1440.png",
                "status": "compared",
                "ratio": 0.0123,
            },
            {"route": "/login", "baseline": "login--light--loaded--1440.png", "status": "missing"},
        ]
        (case,) = score.score(found, [CASE["visual-regression"]], shots_prefix="x")
        assert not case.passed
        assert case.measurements[0].name == "positions--light--loaded--1440.pixel_diff"
        assert case.misses == ["login--light--loaded--1440 has no approved baseline"]

    def test_the_static_audit_becomes_one_case_of_counts(self):
        (case,) = score.score(results(), [CASE["static-audit"]], shots_prefix="x")
        names = {m.name: m.value for m in case.measurements}
        assert case.passed
        assert names["colour-only-pnl"] == 3
        assert names["pages-missing-retry"] == 91


class TestCatalogue:
    def test_every_rule_case_names_a_rule_the_browser_measures(self):
        rules = json.loads(
            (ROOT / "frontend" / "design-eval" / "standard.json").read_text(encoding="utf-8")
        )
        source = (ROOT / "frontend" / "design-eval" / "measure" / "standard.ts").read_text(
            encoding="utf-8"
        )
        for case in CASES:
            if "rule" in case:
                assert f"'{case['rule']}'" in source, case["id"]
        assert rules["widths"] == [360, 390, 768, 1024, 1440, 1920]

    def test_every_design_issue_has_a_case(self):
        issues = {issue for case in CASES for issue in case["issues"]}
        assert {427, 874, 1057, 1275, 1480, 1507, 2327, 2432, 2532} <= issues

    def test_each_gate_failing_today_is_a_known_failure_with_its_issue(self):
        thresholds = load("design")
        gates = {case["id"] for case in CASES if case["kind"] in ("gate", "coverage")}
        for known in thresholds.known_failures:
            assert known.id in gates or known.id == "visual-regression", known.id
            assert known.issue.strip()

    def test_both_suites_are_registered(self):
        specs = {spec.name: spec for spec in discover(ROOT / "evals")}
        assert specs["design"].tier == "hermetic"
        assert specs["design-review"].tier == "live"


class TestJudge:
    def answer(self, value, **overrides):
        scores = {dimension: value for dimension in judge.DIMENSIONS} | overrides
        return json.dumps({"scores": scores, "notes": "fine"})

    def test_the_rubric_and_prompt_are_pinned(self):
        assert judge.fingerprint() == judge.PINNED_SHA256

    def test_a_page_passes_at_a_mean_of_4_2_with_no_dimension_under_3_5(self):
        verdict = judge.judge([self.answer(4.2), self.answer(4.2), self.answer(4.2)])
        assert verdict.passed and verdict.mean == pytest.approx(4.2)

    def test_a_low_mean_fails(self):
        verdict = judge.judge([self.answer(4), self.answer(4), self.answer(4)])
        assert not verdict.passed and verdict.misses == ["mean 4.00, needs 4.2"]

    def test_one_weak_dimension_fails_a_high_mean(self):
        verdict = judge.judge([self.answer(5, density=3)] * 3)
        assert verdict.mean > 4.2
        assert verdict.misses == ["under 3.5: density 3.00"]

    def test_an_answer_that_is_not_the_rubric_json_fails_the_page(self):
        verdict = judge.judge([self.answer(5), "Looks great!", self.answer(5, legibility=9)])
        assert not verdict.passed
        assert verdict.misses[0] == "2 of 3 answers were not the rubric's JSON"

    def test_a_review_case_asks_three_times_per_theme(self):
        asked = []

        def ask(prompt, picture):
            asked.append((prompt.splitlines()[0], picture))
            return "Here: " + self.answer(5)

        case = judge.review_case(REVIEW_CASES[0], {"light": b"L", "dark": b"D"}, ask)
        assert case.passed
        assert len(asked) == 6
        assert asked[0] == (
            f"Review this screenshot of {REVIEW_CASES[0]['route']} in the dark theme.",
            b"D",
        )

    def test_the_review_suite_never_runs_without_the_live_switch(self, tmp_path, monkeypatch):
        from evals.common.context import SuiteContext

        monkeypatch.delenv("OPENALGO_EVAL_LIVE", raising=False)
        ctx = SuiteContext(
            "design-review",
            "design",
            "live",
            "ci",
            tmp_path,
            tmp_path / "ev",
            cases=tuple(REVIEW_CASES),
        )
        assert judge.run_review(ctx).skipped == "a judged review needs OPENALGO_EVAL_LIVE=1"


class TestBuild:
    def test_a_build_older_than_its_sources_is_stale(self, tmp_path):
        frontend = tmp_path / "frontend"
        (frontend / "src").mkdir(parents=True)
        build = frontend / "design-eval" / ".build"
        assert suite.build_is_stale(frontend, build)
        build.mkdir(parents=True)
        (build / "index.html").write_text("built", encoding="utf-8")
        source = frontend / "src" / "App.tsx"
        source.write_text("x", encoding="utf-8")
        os.utime(build / "index.html", (1_000_000, 1_000_000))
        assert suite.build_is_stale(frontend, build)
        os.utime(source, (999_000, 999_000))
        assert not suite.build_is_stale(frontend, build)


@pytest.mark.skipif(
    os.environ.get("OPENALGO_EVAL_DESIGN_E2E") != "1" or shutil.which("npx") is None,
    reason="renders every page in Chromium for about ten minutes; set OPENALGO_EVAL_DESIGN_E2E=1",
)
def test_the_suite_runs_end_to_end_on_the_ci_profile(tmp_path):
    finished = subprocess.run(
        [
            sys.executable,
            "-m",
            "evals",
            "--suite",
            "design",
            "--profile",
            "ci",
            "--out",
            str(tmp_path),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=3600,
        check=False,
    )
    assert finished.returncode == 0, finished.stdout[-3000:] + finished.stderr[-3000:]
    card = json.loads((tmp_path / "scorecard.json").read_text(encoding="utf-8"))
    (design,) = card["suites"]
    assert design["cases"]["total"] == len(CASES)
