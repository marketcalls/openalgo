"""Security scans run weekly in security.yml, not on every push.

Their findings never failed a run, so the per-push job only cost runner time.
These assertions keep the scans in the weekly workflow and out of CI.
"""

from __future__ import annotations

from pathlib import Path

import yaml

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"


def _load(name: str) -> dict:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def _commands(job: dict) -> str:
    return "\n".join(str(step.get("run", "")) for step in job["steps"])


def test_ci_runs_no_security_scan_job():
    ci = _load("ci.yml")
    assert "security-scan" not in ci["jobs"]
    for name, job in ci["jobs"].items():
        assert "security-scan" not in (job.get("needs") or []), name
        commands = _commands(job)
        for scanner in ("bandit", "pip-audit", "npm audit"):
            assert scanner not in commands, (name, scanner)


def test_the_weekly_workflow_runs_every_scanner():
    security = _load("security.yml")
    # YAML 1.1, which PyYAML follows, reads the key `on` as the boolean true.
    triggers = security[True]
    assert triggers["schedule"] == [{"cron": "0 2 * * 1"}]
    assert "workflow_dispatch" in triggers
    (job,) = security["jobs"].values()
    commands = _commands(job)
    assert "uv run bandit -r ." in commands
    assert "uv run pip-audit" in commands
    assert "npm audit --package-lock-only" in commands
    npm = next(step for step in job["steps"] if "npm audit" in str(step.get("run", "")))
    assert npm["working-directory"] == "frontend"


def test_an_audit_that_wrote_no_report_warns():
    (job,) = _load("security.yml")["jobs"].values()
    commands = _commands(job)
    assert "grep -qs '\"dependencies\"' pip-audit.json" in commands
    assert "grep -qs '\"auditReportVersion\"' ../npm-audit.json" in commands
    assert commands.count("::warning::") >= 3


def test_the_weekly_reports_are_kept():
    (job,) = _load("security.yml")["jobs"].values()
    upload = next(
        step for step in job["steps"] if step.get("uses", "").startswith("actions/upload-artifact")
    )
    paths = upload["with"]["path"].split()
    assert {"bandit.sarif", "bandit.json", "pip-audit.json", "npm-audit.json"} <= set(paths)
