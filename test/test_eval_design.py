"""The design suite scores the browser run's results as it should, and its judge as the rubric says."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

from evals.common.registry import discover
from evals.common.thresholds import load
from evals.design import gaps, judge, score, standard, suite

ROOT = Path(__file__).resolve().parents[1]
CASES = json.loads((ROOT / "evals" / "design" / "cases.json").read_text(encoding="utf-8"))
REVIEW_CASES = json.loads(
    (ROOT / "evals" / "design" / "review_cases.json").read_text(encoding="utf-8")
)
CASE = {case["id"]: case for case in CASES}


def violation(
    rule="layout.scroll",
    route="/positions",
    owners=("Badge", "Positions"),
    files=("src/components/ui/badge.tsx", "src/pages/Positions.tsx"),
    detail="wide",
    theme="light",
    state="loaded",
    key=True,
    widths=(360,),
):
    return {
        "rule": rule,
        "key": key,
        "route": route,
        "theme": theme,
        "state": state,
        "sel": "td > span",
        "owners": list(owners),
        "files": list(files),
        "detail": detail,
        "widths": list(widths),
    }


def results():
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
            "pinnedFonts": True,
        },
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


RULES = standard.rule_texts(
    "## Spacing and layout\n\n### Grid\n\n"
    "- **[layout.scroll]** The page never scrolls sideways at any width. A wide table scrolls.\n"
)


def scored(case_id, flat=(), found=None, known=frozenset(), full=True):
    run = score.Run(
        results=found or results(),
        flat=list(flat),
        rules=RULES,
        known_gaps=known,
        full=full,
        shots_prefix="evidence/design/shots",
    )
    (case,) = score.score(run, [CASE[case_id]])
    return case


class TestScore:
    def test_a_rule_case_names_the_page_the_component_its_file_and_the_rule(self):
        flat = [
            violation(widths=(360, 390)),
            violation(theme="dark", widths=(768,)),
            violation(route="/faq", owners=(), files=(), key=False),
        ]
        case = scored("layout.scroll", flat)
        assert not case.passed
        assert case.misses == [
            "3 violations on 2 pages. The rule, DESIGN.md, Spacing and layout > Grid: "
            "The page never scrolls sideways at any width.",
            "Change /positions: Badge (src/components/ui/badge.tsx) in Positions "
            "(src/pages/Positions.tsx), 2 times (dark, light, loaded, at 360 to 768px): wide",
            "Change /faq: element td > span, 1 time (light, loaded, at 360px): wide",
        ]
        assert case.artifacts == ["evidence/design/shots/positions--light--loaded--390.jpg"]
        assert case.issues == [1507]
        assert {m.name: m.value for m in case.measurements} == {
            "violations": 3.0,
            "pages": 2.0,
            "gaps": 2.0,
        }

    def test_a_rule_case_with_nothing_found_passes(self):
        case = scored("contrast.text", [violation()])
        assert case.passed and case.misses == []

    def test_a_case_without_a_design_md_sentence_quotes_its_own_why(self):
        case = scored("optionchain.mirror", [violation(rule="optionchain.mirror")])
        assert CASE["optionchain.mirror"]["why"] in case.misses[0]

    def test_a_key_page_rule_counts_key_pages_only(self):
        flat = [
            violation(rule="state.designed", route="/faq", key=False),
            violation(rule="state.designed"),
        ]
        case = scored("state.designed", flat)
        assert case.measurements[0].value == 1
        assert "/faq" not in case.evidence

    def test_axe_counts_each_finding_on_the_key_pages(self):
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
        case = scored("a11y.axe", found=found)
        assert not case.passed
        assert case.measurements[0].value == 1
        assert "button-name (critical) on 4 elements" in case.evidence

    def test_coverage_names_redirects_and_unmocked_reads_and_fails_on_an_unfinished_render(self):
        found = results()
        case = scored("suite.coverage", found=found)
        assert case.passed
        assert "redirected: /leverage -> /dashboard" in case.evidence
        assert "unmocked: GET /api/x (/faq)" in case.evidence
        found["renders"]["unfinished"] = ["faq--dark--loaded"]
        assert not scored("suite.coverage", found=found).passed

    def test_coverage_fails_when_a_page_was_laid_out_in_system_fonts(self):
        found = results()
        found["renders"]["pinnedFonts"] = False
        case = scored("suite.coverage", found=found)
        assert not case.passed and "pinned DejaVu" in case.misses[0]

    def test_a_crash_fails_its_case_with_the_message(self):
        found = results()
        found["renders"]["boundaries"] = ["/sandbox"]
        found["renders"]["pageErrors"] = [
            {"route": "sandbox--light--loaded", "message": "error boundary: x is undefined"}
        ]
        case = scored("render.crash", found=found)
        assert not case.passed
        assert "error boundary: x is undefined" in case.misses[0]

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
        case = scored("visual-regression", found=found)
        assert not case.passed
        assert case.measurements[0].name == "positions--light--loaded--1440.pixel_diff"
        assert case.misses[0].startswith("login--light--loaded--1440 has no approved baseline")

    def test_the_static_audit_becomes_one_case_of_counts(self):
        case = scored("static-audit")
        names = {m.name: m.value for m in case.measurements}
        assert case.passed
        assert names["colour-only-pnl"] == 3
        assert names["pages-missing-retry"] == 91


class TestGaps:
    KNOWN = frozenset({("layout.scroll", "/positions", "Badge")})

    def test_a_gap_main_already_has_passes(self):
        case = scored("new-gaps", [violation(), violation(theme="dark")], known=self.KNOWN)
        assert case.passed
        assert {m.name: m.value for m in case.measurements}["open_gaps"] == 1

    def test_a_component_newly_breaking_a_rule_on_a_page_fails_with_where_and_the_rule(self):
        flat = [
            violation(),
            violation(
                owners=("StatCard", "Positions"),
                files=("src/pages/Positions.tsx", "src/pages/Positions.tsx"),
                detail="spills",
            ),
        ]
        case = scored("new-gaps", flat, known=self.KNOWN)
        assert not case.passed
        assert case.misses == [
            "layout.scroll is now broken on /positions by StatCard (src/pages/Positions.tsx) "
            "in Positions (src/pages/Positions.tsx): spills. The rule, DESIGN.md, Spacing and layout > Grid: "
            "The page never scrolls sideways at any width."
        ]

    def test_a_closed_gap_is_reported_so_the_list_can_shrink(self):
        case = scored("new-gaps", [], known=self.KNOWN)
        assert case.passed
        assert {m.name: m.value for m in case.measurements}["closed_gaps"] == 1
        assert "record the gaps again" in case.evidence

    def test_a_partial_run_closes_nothing(self):
        case = scored("new-gaps", [], known=self.KNOWN, full=False)
        assert {m.name: m.value for m in case.measurements}["closed_gaps"] == 0

    def test_without_a_recorded_list_the_case_fails_and_says_how_to_record_one(self):
        case = scored("new-gaps", [violation()], known=None)
        assert not case.passed and "python -m evals.design.gaps" in case.misses[0]

    def test_the_ledger_round_trips_and_charges_axe_to_its_rule(self):
        found = {("layout.scroll", "/positions", "Badge"), ("a11y.axe", "/login", "axe label")}
        raw = gaps.ledger(found, reason="recorded from main", today=date(2026, 12, 9))
        assert raw["gaps"]["layout.scroll"] == {"/positions": ["Badge"]}
        assert gaps.parse(raw) == found
        axe = gaps.axe_flat(
            {
                "axe": [
                    {
                        "route": "/login",
                        "theme": "light",
                        "findings": [
                            {
                                "id": "label",
                                "impact": "critical",
                                "help": "h",
                                "nodes": 1,
                                "targets": ["#a"],
                            }
                        ],
                    }
                ]
            }
        )
        assert gaps.gap(axe[0]) == ("a11y.axe", "/login", "axe label")

    def test_the_committed_list_covers_rules_the_suite_measures(self):
        known = gaps.load()
        assert known, "evals/design/gaps.json is missing or empty"
        rules = {case["rule"] for case in CASES if "rule" in case}
        assert {rule for rule, _, _ in known} <= rules


class TestStandard:
    def test_a_rule_is_quoted_from_its_definition_not_a_mention(self):
        text = (
            "## Intro\n\nNames such as **[type.min]** are rule names.\n\n"
            "## Typography\n\n### Scale\n\n- **[type.min]** Nothing renders below 12px.\n"
            "- Three sizes: 16px, 20px and 24px. **[icon.size]**\n"
        )
        rules = standard.rule_texts(text)
        assert (
            rules["type.min"].quote() == "DESIGN.md, Typography > Scale: Nothing renders below 12px"
        )
        assert rules["icon.size"].text == "Three sizes: 16px, 20px and 24px"

    def test_every_rule_case_but_the_option_chain_has_a_sentence_in_design_md(self):
        rules = standard.load_rules()
        missing = {case["rule"] for case in CASES if "rule" in case and case["rule"] not in rules}
        assert missing == {"optionchain.mirror"}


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
        gates = {case["id"] for case in CASES if case["kind"] in ("gate", "coverage", "crash")}
        for known in thresholds.known_failures:
            assert known.id in gates or known.id == "visual-regression", known.id
            assert known.issue.strip()

    def test_a_known_failure_names_the_page_the_component_and_the_rule(self):
        for known in load("design").known_failures:
            case = CASE[known.id]
            if "rule" not in case:
                continue
            assert f"[{case['rule']}]" in known.reason, known.id
            assert re.search(r"Worst: /", known.reason), known.id
            assert "src/" in known.reason or case["rule"] == "a11y.axe", known.id

    def test_both_suites_are_registered(self):
        specs = {spec.name: spec for spec in discover(ROOT / "evals")}
        assert specs["design"].tier == "hermetic"
        assert specs["design-review"].tier == "live"


class TestJudge:
    def answer(self, value, **overrides):
        scores = dict.fromkeys(judge.DIMENSIONS, value) | overrides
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


class TestFinishedRun:
    def context(self, tmp_path, run_dir):
        from evals.common.context import SuiteContext

        (tmp_path / "ev").mkdir()
        return SuiteContext(
            "design",
            "design",
            "hermetic",
            "ci",
            tmp_path,
            tmp_path / "ev",
            cases=(CASE["layout.scroll"],),
            options={"run_dir": str(run_dir)},
        )

    def test_a_merged_run_is_scored_without_rendering_again(self, tmp_path, monkeypatch):
        def no_browser(*args, **kwargs):
            raise AssertionError("a finished run must not start the browser")

        monkeypatch.setattr(suite, "run_npx", no_browser)
        merged = tmp_path / "merged"
        (merged / "shots").mkdir(parents=True)
        (merged / "results.json").write_text(json.dumps(results()), encoding="utf-8")
        (merged / "violations.jsonl").write_text(json.dumps(violation()), encoding="utf-8")
        (merged / "shots" / "positions--light--loaded--390.jpg").write_bytes(b"jpg")

        result = suite.run(self.context(tmp_path, merged))

        assert result.error is None
        (case,) = result.cases
        assert case.id == "layout.scroll" and not case.passed
        assert (tmp_path / "ev" / "shots" / "positions--light--loaded--390.jpg").exists()
        assert result.notes == [f"scored the browser run in {merged}"]

    def test_a_run_whose_shards_were_not_merged_is_an_error(self, tmp_path):
        (tmp_path / "shards" / "renders").mkdir(parents=True)

        result = suite.run(self.context(tmp_path, tmp_path / "shards"))

        assert result.error is not None
        assert "npm run design:merge" in result.error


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
