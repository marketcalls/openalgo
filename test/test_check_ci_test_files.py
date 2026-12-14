"""scripts/check_ci_test_files.py: a test file runs in a CI job or is listed, with its reason, as not run."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts import check_ci_test_files as guard

LIST = "scripts/ci_test_files_not_run.txt"


def _tree(root: Path, files: list[str], workflow: str, listed: str = "") -> Path:
    """A repo with these test files, this workflow and this not-run list; returns the list."""
    for file in files:
        path = root / file
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("def test_it():\n    pass\n", encoding="utf-8")
    workflows = root / ".github" / "workflows"
    workflows.mkdir(parents=True)
    (workflows / "ci.yml").write_text(workflow, encoding="utf-8")
    not_run = root / LIST
    not_run.parent.mkdir(parents=True, exist_ok=True)
    not_run.write_text(listed, encoding="utf-8")
    return not_run


def _workflow(run: str) -> str:
    body = "".join(f"          {line}\n" for line in run.splitlines())
    return f"jobs:\n  tests:\n    steps:\n      - run: |\n{body}"


def test_a_test_file_no_job_names_fails_until_a_job_runs_it_or_it_is_listed(tmp_path):
    files = ["test/test_run.py", "test/test_new.py"]
    not_run = _tree(tmp_path, files, _workflow("uv run pytest test/test_run.py -v"))

    report = guard.check(tmp_path, not_run)

    assert report.problems == [
        "test/test_new.py runs in no CI job. Name it in a pytest command in "
        f".github/workflows/ci.yml, or list it in {LIST} with the reason it runs nowhere."
    ]
    not_run.write_text("test/test_new.py  # unreviewed\n", encoding="utf-8")
    assert guard.check(tmp_path, not_run).problems == []


def test_the_command_forms_ci_uses_are_all_read(tmp_path):
    files = [
        "test/test_continued.py",
        "test/test_folded.py",
        "test/test_dotted.py",
        "test/test_node.py",
        "test/test_gthread_a.py",
        "test/test_gthread_b.py",
        "test/sandbox/test_charges.py",
    ]
    workflow = (
        "jobs:\n"
        "  backend:\n"
        "    steps:\n"
        "      - run: |\n"
        '          uv run python scripts/ci_part.py "1/2" \\\n'
        "          uv run pytest test/test_continued.py \\\n"
        "            ./test/test_dotted.py test/test_node.py::TestIt::test_it \\\n"
        "            test/sandbox/test_charges.py -v --timeout=60\n"
        "  platforms:\n"
        "    steps:\n"
        "      - run: >-\n"
        "          uv run --no-sync python -m pytest\n"
        "          test/test_folded.py\n"
        "          -o addopts=''\n"
        "  migration:\n"
        "    steps:\n"
        "      - run: .venv/bin/python -m pytest test/test_gthread_*.py -rs\n"
    )
    not_run = _tree(tmp_path, files, workflow)

    report = guard.check(tmp_path, not_run)

    assert report.problems == []
    assert (report.test_files, report.run, report.not_run) == (7, 7, 0)


def test_only_a_step_that_runs_pytest_counts_and_a_shell_comment_names_nothing(tmp_path):
    workflow = (
        "jobs:\n"
        "  tests:\n"
        "    steps:\n"
        "      - run: cat test/test_read.py\n"
        "      - run: |\n"
        "          # test/test_commented.py is not run here\n"
        "          uv run pytest test/test_run.py\n"
    )
    files = ["test/test_run.py", "test/test_read.py", "test/test_commented.py"]
    not_run = _tree(tmp_path, files, workflow)

    unnamed = [problem.split()[0] for problem in guard.check(tmp_path, not_run).problems]

    assert unnamed == ["test/test_commented.py", "test/test_read.py"]


def test_a_test_file_in_a_subfolder_must_run_or_be_listed_too(tmp_path):
    not_run = _tree(
        tmp_path,
        ["test/test_run.py", "test/sandbox/test_fund.py"],
        _workflow("pytest test/test_run.py"),
    )

    assert [problem.split()[0] for problem in guard.check(tmp_path, not_run).problems] == [
        "test/sandbox/test_fund.py"
    ]


def test_a_listed_file_that_ci_now_runs_must_come_off_the_list(tmp_path):
    not_run = _tree(
        tmp_path,
        ["test/test_run.py"],
        _workflow("pytest test/test_run.py"),
        "test/test_run.py  # unreviewed\n",
    )

    assert guard.check(tmp_path, not_run).problems == [
        f"test/test_run.py runs in CI now: take it off {LIST}."
    ]


def test_a_listed_file_that_is_gone_must_come_off_the_list(tmp_path):
    not_run = _tree(
        tmp_path,
        ["test/test_run.py"],
        _workflow("pytest test/test_run.py"),
        "test/test_gone.py  # manual\n",
    )

    assert guard.check(tmp_path, not_run).problems == [
        f"test/test_gone.py no longer exists: take it off {LIST}."
    ]


@pytest.mark.parametrize(
    ("entry", "problem"),
    [
        ("test/test_new.py", "needs one of the reasons manual, script, unreviewed, not ''"),
        (
            "test/test_new.py  # flaky",
            "needs one of the reasons manual, script, unreviewed, not 'flaky'",
        ),
        ("test/test_new.py  # script\ntest/test_new.py  # script", "is listed twice"),
    ],
)
def test_a_listed_file_needs_one_known_reason_and_one_line(tmp_path, entry, problem):
    not_run = _tree(
        tmp_path,
        ["test/test_run.py", "test/test_new.py"],
        _workflow("pytest test/test_run.py"),
        entry,
    )

    problems = guard.check(tmp_path, not_run).problems

    assert len(problems) == 1
    assert problem in problems[0]


def test_a_file_ci_names_that_does_not_exist_fails(tmp_path):
    not_run = _tree(
        tmp_path, ["test/test_run.py"], _workflow("pytest test/test_run.py test/test_renamed.py")
    )

    assert guard.check(tmp_path, not_run).problems == [
        "CI names test/test_renamed.py, which does not exist."
    ]


def test_main_reports_the_counts_and_fails_on_a_problem(tmp_path, monkeypatch, capsys):
    not_run = _tree(
        tmp_path,
        ["test/test_run.py", "test/test_manual.py", "test/test_new.py"],
        _workflow("pytest test/test_run.py"),
        "test/test_manual.py  # manual\n",
    )
    monkeypatch.setattr(guard, "ROOT", tmp_path)
    monkeypatch.setattr(guard, "NOT_RUN", not_run)

    assert guard.main() == 1
    shown = capsys.readouterr()
    assert shown.out == "3 test files: 1 run in CI, 1 listed as not run.\n"
    assert shown.err.startswith("test/test_new.py runs in no CI job.")

    not_run.write_text(
        "test/test_manual.py  # manual\ntest/test_new.py  # unreviewed\n", encoding="utf-8"
    )
    assert guard.main() == 0
