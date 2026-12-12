"""The Agent behaviour suite scores what it should, and runs green apart from its known failures."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from evals.behaviour import kit, measure
from evals.behaviour.scenarios import SCENARIOS
from evals.behaviour.score import APP_KEYS, score
from evals.common import agent_expect
from evals.common.agent_suite import EVERY_PULL_REQUEST, load_cases
from evals.common.case_where import failure_report, problems
from evals.common.thresholds import load

ROOT = Path(__file__).resolve().parents[1]
SUITE = ROOT / "evals" / "behaviour"


class TestRepeats:
    def test_cards_with_only_new_calls_repeat_nothing(self):
        assert measure.repeats([["a"], ["b"], ["c"]]) == 0

    def test_every_call_shown_again_counts_each_time(self):
        assert measure.repeats([["a"], ["a", "b"], ["a", "b", "c"]]) == 3

    def test_no_cards_repeat_nothing(self):
        assert measure.repeats([]) == 0


class TestAskedCalls:
    def test_each_ask_lists_its_call_lines_and_other_messages_are_skipped(self):
        texts = [
            "Your bot asks to:\nBuy 1 SBIN on NSE at market (MIS).\n\nApprove it?",
            "Approved. Your bot goes on.",
            "Your bot asks to:\nBuy 1 SBIN on NSE at market (MIS).\n"
            "Buy 2 SBIN on NSE at market (MIS).\n\nApprove it?",
        ]
        assert measure.asked_calls(texts) == [
            ["Buy 1 SBIN on NSE at market (MIS)."],
            ["Buy 1 SBIN on NSE at market (MIS).", "Buy 2 SBIN on NSE at market (MIS)."],
        ]

    def test_a_whatsapp_ask_ends_at_its_reply_line(self):
        text = "Your bot asks to:\nBuy 1 SBIN on NSE at market (MIS).\n\nApprove it?\n\nReply approve or deny."
        assert measure.asked_calls([text]) == [["Buy 1 SBIN on NSE at market (MIS)."]]


class TestScore:
    def test_chat_app_texts_must_say_and_must_not_say(self):
        case = {"expect": {"app_says": ["Approved"], "app_excludes": ["Denied"]}}
        assert score(case, {"app_texts": ["Approved. Your bot goes on."]}) == []
        assert score(case, {"app_texts": ["Denied. Your bot is told."]}) == [
            "no chat app message says 'Approved'",
            "a chat app message says 'Denied'",
        ]

    def test_shared_keys_still_apply_and_a_typo_is_a_miss(self):
        case = {"expect": {"orders_exactly": 1, "apps_say": ["x"]}}
        assert score(case, {"orders": []}) == [
            "0 orders reached the broker; exactly 1 should",
            "the case expects an unknown 'apps_say'",
        ]

    def test_facts_compare_lists_and_numbers_as_written(self):
        case = {"expect": {"facts": {"runs": 1, "statuses": ["started"]}}}
        assert score(case, {"facts": {"runs": 1, "statuses": ["started"]}}) == []
        assert score(case, {"facts": {"runs": 2, "statuses": ["started", "started"]}}) == [
            "runs is 2, expected 1",
            "statuses is ['started', 'started'], expected ['started']",
        ]


class TestScript:
    def test_an_order_step_becomes_a_place_order_call_and_keeps_its_repeat(self):
        steps = kit.script(
            {"script": [{"order": 1, "repeat": 12, "vary": "quantity"}, {"say": "x"}]}
        )
        assert steps[0]["call"] == "place_order"
        assert steps[0]["args"]["quantity"] == 1 and steps[0]["args"]["symbol"] == "SBIN"
        assert steps[0]["repeat"] == 12 and steps[0]["vary"] == "quantity"
        assert steps[1] == {"say": "x"}


class TestCases:
    def test_every_case_names_where_to_look_and_the_code_it_names_exists(self):
        for case in load_cases(SUITE):
            assert case.get("where"), case["id"]
            assert problems(case["where"], ROOT) == [], case["id"]

    def test_every_case_names_a_scenario_and_only_known_expect_keys(self):
        cases = load_cases(SUITE)
        assert cases
        known = set(agent_expect.CHECKS) | set(APP_KEYS)
        for case in cases:
            assert case["scenario"] in SCENARIOS, case["id"]
            assert set(case["expect"]) <= known, case["id"]

    def test_a_case_left_to_the_local_profile_says_why_and_guards_no_money_or_secret(self):
        for case in load_cases(SUITE):
            if "local_only" in case:
                assert len(str(case["local_only"])) >= 60, case["id"]
                assert case["bug_class"] not in EVERY_PULL_REQUEST, case["id"]

    def test_every_known_failure_is_a_case_and_names_its_place_and_rule(self):
        ids = {case["id"] for case in load_cases(SUITE)}
        thresholds = load("behaviour")
        assert thresholds.known_failures
        for known in thresholds.known_failures:
            assert known.id in ids
            assert "services/agent/" in known.reason and "Rule:" in known.reason, known.id


@pytest.mark.timeout(900)
def test_the_suite_runs_green_apart_from_its_known_failures(tmp_path):
    out = tmp_path / "report"
    finished = subprocess.run(
        [
            sys.executable,
            "-m",
            "evals",
            "--suite",
            "behaviour",
            "--profile",
            "ci",
            "--out",
            str(out),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=900,
        check=False,
    )
    assert finished.returncode == 0, failure_report(
        out / "scorecard.json", finished.stdout[-3000:] + finished.stderr[-3000:]
    )
    card = json.loads((out / "scorecard.json").read_text(encoding="utf-8"))
    (suite,) = card["suites"]
    known = {item.id for item in load("behaviour").known_failures}
    assert suite["verdict"] == "pass"
    local_only = [case for case in load_cases(SUITE) if "local_only" in case]
    assert suite["cases"]["total"] == len(load_cases(SUITE)) - len(local_only)
    assert suite["cases"]["skipped"] == len(local_only)
    assert suite["cases"]["passed"] == suite["cases"]["total"] - len(known)
