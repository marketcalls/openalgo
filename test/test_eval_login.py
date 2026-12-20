"""The login suites score what they should, and the login gate runs end to end on a scratch install."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from evals.login.checks import load_all
from evals.login.checks.credentials import plugins_splitting_credentials
from evals.login.measure import checked_guesses, median_ratio, per_hour, per_second, percentile
from evals.login.suite import load_cases
from evals.login.world import sample_settings, state_in

ROOT = Path(__file__).resolve().parents[1]
THRESHOLDS = ROOT / "evals" / "thresholds"


class TestMeasure:
    def test_a_ratio_of_medians_ignores_one_slow_sample(self):
        assert median_ratio([10.0, 11.0, 500.0], [50.0, 40.0, 60.0]) == pytest.approx(0.22)

    def test_a_ratio_needs_samples_and_a_positive_denominator(self):
        with pytest.raises(ValueError):
            median_ratio([], [1.0])
        with pytest.raises(ValueError):
            median_ratio([1.0], [0.0, 0.0])

    def test_rates(self):
        assert per_hour(25, 1.0) == 1500.0
        assert per_second("100 per second") == 100.0
        assert per_second("5 per minute") == pytest.approx(1 / 12)
        with pytest.raises(ValueError):
            per_second("5/minute")
        with pytest.raises(ValueError):
            per_hour(1, 0)

    def test_only_a_rate_limit_refusal_is_a_guess_not_checked(self):
        assert checked_guesses([401, 401, 429, 200, 400, 429]) == 4

    def test_nearest_rank_percentiles(self):
        samples = [float(value) for value in range(1, 21)]
        assert percentile(samples, 0.5) == 10.0
        assert percentile(samples, 0.95) == 19.0
        assert percentile([7.0], 0.95) == 7.0
        with pytest.raises(ValueError):
            percentile([], 0.5)
        with pytest.raises(ValueError):
            percentile([1.0], 0.0)


class TestCredentialScan:
    def test_counts_a_plugin_that_reads_a_credential_and_splits_it(self):
        sources = [
            ("shoonya", 'key = os.getenv("BROKER_API_KEY")\nuser, client = key.split(":::")'),
            ("shoonya", 'other = "x".split(":::")'),
            ("kotak", 'token, sid = auth_token.split(":::")[:2]'),
            ("zebu", "api_key = os.getenv('BROKER_API_KEY')\nparts = api_key.split(':::')"),
            ("zerodha", 'key = os.getenv("BROKER_API_KEY")'),
        ]
        assert plugins_splitting_credentials(sources) == ["shoonya", "zebu"]


class TestWorldHelpers:
    def test_the_state_on_a_zerodha_address(self):
        url = (
            "https://kite.zerodha.com/connect/login?v=3&api_key=k"
            "&redirect_params=state%3Dabc_123-XYZ"
        )
        assert state_in(url) == "abc_123-XYZ"

    def test_the_state_on_an_xts_return_address(self):
        url = (
            "https://xts.example/interactive/thirdparty?appKey=k&returnURL="
            "http%3A%2F%2F127.0.0.1%3A5000%2Frmoney%2Fcallback%3Fstate%3Dq1w2e3"
        )
        assert state_in(url) == "q1w2e3"

    def test_no_state(self):
        assert state_in("/dhan/initiate-oauth") == ""

    def test_the_sample_settings_are_the_rate_limits_only(self, tmp_path):
        sample = tmp_path / ".sample.env"
        sample.write_text(
            "LOGIN_RATE_LIMIT_MIN = '5 per minute'\n"
            'API_RATE_LIMIT="100 per second"\n'
            "BROKER_API_KEY = 'never read'\n",
            encoding="utf-8",
        )
        assert sample_settings(sample) == {
            "LOGIN_RATE_LIMIT_MIN": "5 per minute",
            "API_RATE_LIMIT": "100 per second",
        }

    def test_the_repository_sample_still_sets_every_limit_the_suite_reads(self):
        assert set(sample_settings()) == {
            "LOGIN_RATE_LIMIT_MIN",
            "LOGIN_RATE_LIMIT_HOUR",
            "RESET_RATE_LIMIT",
            "API_RATE_LIMIT",
        }


class TestRolloverClock:
    def test_every_rollover_variant_falls_on_the_date_at_midday(self):
        from evals.login.checks.sessions import at_midday, rollover_minutes_from_now

        case = next(
            case
            for case in load_cases("cases.json")
            if case["id"] == "rollover-stale-cookie-spares-a-fresher-device"
        )
        offsets = case["given"]["rollover_minutes_from_now"].values()
        with at_midday():
            assert sorted(rollover_minutes_from_now(int(m)) for m in offsets) == ["10:30", "13:30"]

    def test_the_session_code_reads_midday_in_the_block_and_the_real_clock_after(self):
        from datetime import datetime

        import utils.session
        from database import auth_db
        from evals.login.checks.sessions import IST, at_midday

        with at_midday():
            assert utils.session.datetime.now(IST).strftime("%H:%M") == "12:00"
            assert auth_db._now_ist().strftime("%H:%M") == "12:00"
        assert utils.session.datetime is datetime
        assert abs((auth_db._now_ist() - datetime.now(IST)).total_seconds()) < 60

    def test_a_rollover_on_another_date_is_refused(self):
        from evals.login.checks.sessions import at_midday, rollover_minutes_from_now

        with at_midday(), pytest.raises(ValueError, match="another date"):
            rollover_minutes_from_now(13 * 60)


class TestCaseFiles:
    @pytest.mark.parametrize("name", ["cases.json", "performance.json"])
    def test_every_case_has_one_check(self, name):
        ids = [case["id"] for case in load_cases(name)]
        assert len(ids) == len(set(ids))
        assert set(ids) <= set(load_all())

    def test_every_check_belongs_to_a_case(self):
        ids = {
            case["id"] for name in ("cases.json", "performance.json") for case in load_cases(name)
        }
        assert set(load_all()) == ids

    def test_the_issue_brief_cases_list_their_issues(self):
        issues = {case["id"]: set(case.get("issues", [])) for case in load_cases("cases.json")}
        assert issues["session-rollover"] >= {707, 1400, 1756, 1858, 2564}
        assert issues["credential-schema"] >= {119, 173, 183, 293, 2373, 2673, 270, 2672}
        assert issues["host-mismatch"] == {284, 654}

    def test_known_failures_name_cases_of_the_suite(self):
        ids = {case["id"] for case in load_cases("cases.json")}
        thresholds = json.loads((THRESHOLDS / "login.json").read_text(encoding="utf-8"))
        known = [item["id"] for item in thresholds["known_failures"]]
        assert len(known) == len(set(known))
        assert set(known) <= ids


def _outside_known(result: dict[str, Any] | None, known: set[str]) -> str:
    """The cases a failed run got wrong beyond its known failures, each with what it missed.

    The scorecard stays on the runner, so without this a failure in CI names
    only the count of cases that passed.
    """
    if result is None:
        return "the run wrote no result\n"
    failed = {case["id"] for case in result["cases"] if not case["passed"]}
    lines = [
        f"failed: {case['id']}: {'; '.join(case['misses'])}"
        for case in result["cases"]
        if case["id"] in failed - known
    ]
    lines += [f"known failure that passed: {case_id}" for case_id in sorted(known - failed)]
    return "\n".join(lines) + "\n"


@pytest.mark.timeout(600)
def test_the_login_gate_runs_green_apart_from_its_known_failures(tmp_path):
    out = tmp_path / "report"
    finished = subprocess.run(
        [sys.executable, "-m", "evals", "--suite", "login", "--profile", "ci", "--out", str(out)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=540,
        check=False,
    )
    written = out / "suites" / "login.json"
    result = json.loads(written.read_text(encoding="utf-8")) if written.exists() else None
    known = {
        item["id"]
        for item in json.loads((THRESHOLDS / "login.json").read_text(encoding="utf-8"))[
            "known_failures"
        ]
    }
    assert finished.returncode == 0, (
        _outside_known(result, known) + finished.stdout[-3000:] + finished.stderr[-3000:]
    )
    assert result is not None
    assert result["error"] is None
    failed = {case["id"] for case in result["cases"] if not case["passed"]}
    assert failed == known
    assert {case["id"] for case in result["cases"]} == {
        case["id"] for case in load_cases("cases.json")
    }
    assert result["metrics"][0] == {
        "name": "outside_connections_refused",
        "value": 0.0,
        "unit": "connections",
        "expected": None,
    }
