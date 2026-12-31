"""The CI runner retry workflow holds a write token, so it stays inert.

workflow_run runs from the default branch with a token that can re-run
workflows. These assertions keep it from running code from the triggering
branch, from putting event text into a shell line and from gaining permissions.
"""

from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
RETRY = ROOT / ".github" / "workflows" / "ci-runner-retry.yml"


def _workflow() -> dict:
    return yaml.safe_load(RETRY.read_text(encoding="utf-8"))


def _job() -> dict:
    (job,) = _workflow()["jobs"].values()
    return job


def test_it_runs_only_when_a_ci_run_failed_before_its_third_attempt():
    workflow = _workflow()
    # YAML 1.1, which PyYAML follows, reads the key `on` as the boolean true.
    assert workflow[True] == {"workflow_run": {"workflows": ["CI"], "types": ["completed"]}}
    condition = _job()["if"]
    assert "github.event.workflow_run.conclusion == 'failure'" in condition
    assert "github.event.workflow_run.run_attempt < 3" in condition


def test_its_token_can_only_rerun_workflows_and_read_checks():
    assert _workflow()["permissions"] == {}
    assert _job()["permissions"] == {"actions": "write", "checks": "read"}


def test_it_checks_out_and_runs_nothing_from_the_triggering_branch():
    steps = _job()["steps"]
    assert steps
    assert not any("uses" in step for step in steps)


def test_event_values_reach_the_shell_only_as_numeric_ids_through_env():
    assert _job()["env"] == {
        "GH_TOKEN": "${{ github.token }}",
        "RUN_ID": "${{ github.event.workflow_run.id }}",
        "ATTEMPT": "${{ github.event.workflow_run.run_attempt }}",
        "WORKFLOW_ID": "${{ github.event.workflow_run.workflow_id }}",
    }
    for step in _job()["steps"]:
        assert "${{" not in step["run"]
        assert "env" not in step
