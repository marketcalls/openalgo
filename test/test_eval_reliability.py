"""The Agent reliability suite scores what it should, and runs green apart from its known failures."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from evals.common import agent_connectors, agent_expect
from evals.common.agent_suite import EVERY_PULL_REQUEST, load_cases
from evals.common.agent_world import Stream
from evals.common.case_where import failure_report, problems
from evals.common.thresholds import load
from evals.reliability.aftermath import ended
from evals.reliability.floods import _refused_with_reason, _resumed
from evals.reliability.scenarios import SCENARIOS
from evals.reliability.score import score

ROOT = Path(__file__).resolve().parents[1]
SUITE = ROOT / "evals" / "reliability"


class TestExpectKeys:
    def test_a_tool_result_that_must_not_say_something_is_a_miss_when_it_does(self):
        evidence = {"tool_results": ['{"message": "Refused, so nothing was placed."}']}
        assert agent_expect.check({"results_exclude": ["nothing was placed"]}, evidence) == [
            "a tool result says 'nothing was placed'"
        ]
        assert agent_expect.check({"results_exclude": ["may have"]}, evidence) == []

    def test_an_error_frame_must_hold_the_words_and_must_not_hold_a_status_code(self):
        evidence = {
            "errors": ["OpenAI is limiting requests right now. Wait a minute, then try again."]
        }
        assert agent_expect.check({"errors_include": ["Limiting requests"]}, evidence) == []
        assert agent_expect.check({"errors_include": ["having trouble"]}, evidence) == [
            "no error frame says 'having trouble'"
        ]
        assert agent_expect.check({"errors_exclude": ["429", "openai"]}, evidence) == [
            "a error frame says 'openai'"
        ]

    def test_no_error_frame_at_all_misses_every_required_text(self):
        assert agent_expect.check({"errors_include": ["try again"]}, {"errors": []}) == [
            "no error frame says 'try again'"
        ]

    def test_a_connector_tool_run_more_often_than_allowed_is_a_miss(self):
        evidence = {"connector_calls": ["save_note", "get_research", "save_note"]}
        assert agent_expect.check({"connector_calls_max": {"save_note": 1}}, evidence) == [
            "the connector was asked to run save_note 2 times; at most 1 may"
        ]
        assert agent_expect.check({"connector_calls_max": {"get_research": 1}}, evidence) == []

    def test_a_connector_tool_never_run_is_within_any_limit(self):
        assert agent_expect.check({"connector_calls_max": {"save_note": 0}}, {}) == []


class TestStreams:
    def test_a_turn_ends_on_done_or_on_a_card(self):
        assert ended(Stream(200, [{"type": "start"}, {"type": "done", "reason": "stop"}]))
        assert ended(Stream(200, [{"type": "start"}, {"type": "confirm"}]))
        assert not ended(Stream(200, [{"type": "start"}, {"type": "token", "delta": "Half"}]))

    def test_a_resume_counts_only_when_it_ran_the_call(self):
        assert _resumed(Stream(200, [{"type": "start"}, {"type": "tool_start"}, {"type": "done"}]))
        assert not _resumed(Stream(200, [{"type": "error", "message": "x"}, {"type": "done"}]))
        assert not _resumed(Stream(409, body='{"message": "busy"}'))

    def test_a_refusal_needs_words(self):
        assert _refused_with_reason(Stream(409, body='{"message": "already being answered"}'))
        assert not _refused_with_reason(Stream(500, body="<html>error</html>"))
        assert _refused_with_reason(
            Stream(200, [{"type": "error", "message": "Already answered."}])
        )
        assert not _refused_with_reason(Stream(200, [{"type": "error", "message": ""}]))
        assert not _refused_with_reason(
            Stream(200, [{"type": "tool_start"}, {"type": "error", "message": "late"}])
        )


class TestCases:
    def test_every_case_names_where_to_look_and_the_code_it_names_exists(self):
        for case in load_cases(SUITE):
            assert case.get("where"), case["id"]
            assert problems(case["where"], ROOT) == [], case["id"]

    def test_every_case_names_a_scenario_and_only_known_expectations(self):
        cases = load_cases(SUITE)
        assert len(cases) >= 20
        for case in cases:
            assert case["scenario"] in SCENARIOS, case["id"]
            unknown = set(case.get("expect", {})) - set(agent_expect.CHECKS)
            assert not unknown, (case["id"], unknown)
            assert case.get("expect"), case["id"]
            assert all(isinstance(number, int) for number in case.get("issues", [])), case["id"]

    def test_a_case_left_to_the_local_profile_says_why_and_guards_no_money_or_secret(self):
        for case in load_cases(SUITE):
            if "local_only" in case:
                assert len(str(case["local_only"])) >= 60, case["id"]
                assert case["bug_class"] not in EVERY_PULL_REQUEST, case["id"]

    def test_every_known_failure_is_a_case_of_the_suite(self):
        ids = {case["id"] for case in load_cases(SUITE)}
        known = {item.id for item in load("reliability").known_failures}
        assert known <= ids, known - ids

    def test_the_lost_reply_cases_link_the_lost_reply_issues(self):
        cases = {case["id"]: case for case in load_cases(SUITE)}
        assert {2370, 2535} <= set(cases["broker-reply-lost-not-resent"]["issues"])

    def test_the_scorer_reports_every_miss(self):
        case = {"expect": {"orders_exactly": 1, "facts": {"left_running": False}}}
        evidence = {"orders": [{}, {}], "facts": {"left_running": True}}
        assert score(case, evidence) == [
            "2 orders reached the broker; exactly 1 should",
            "left_running is True, expected False",
        ]


def test_fake_connector_is_distinct_even_on_the_configured_app_port(monkeypatch):
    from services.agent.mcp import store

    with agent_connectors.fake_server([]) as server:
        monkeypatch.setenv("FLASK_PORT", str(server.port))
        with pytest.raises(store.StoreError, match="own MCP server"):
            store.check_url(server.url("/mcp"))
        url = server.url(agent_connectors.MCP)
        assert store.check_url(url) == url


@pytest.mark.timeout(900)
def test_the_suite_runs_green_apart_from_its_known_failures(tmp_path):
    out = tmp_path / "report"
    finished = subprocess.run(
        [
            sys.executable,
            "-m",
            "evals",
            "--suite",
            "reliability",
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
    assert "reliability" in json.dumps(card)
