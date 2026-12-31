"""scripts/lint_changed.py: which files and lines it checks, and what the strict rules catch."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import lint_changed
from scripts.lint_changed import (
    STRICT_CONFIG,
    Finding,
    Targets,
    changed_rows,
    classify,
    on_changed_rows,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_classify_splits_added_from_modified_python_files():
    name_status = [
        "M\tservices/a.py",
        "A\tservices/b.py",
        "D\tservices/gone.py",
        "R087\tservices/old.py\tservices/renamed.py",
        "A\tdocs/readme.md",
        "M\tfrontend/src/x.ts",
    ]

    targets = classify(name_status, untracked=["scripts/new_tool.py", "notes.txt"])

    assert targets == Targets(
        added=("scripts/new_tool.py", "services/b.py"),
        modified=("services/a.py", "services/renamed.py"),
        renamed_from=(("services/renamed.py", "services/old.py"),),
    )


def test_classify_records_the_old_path_of_a_renamed_or_copied_file():
    name_status = [
        "R100\tservices/old.py\tservices/new.py",
        "C075\tservices/template.py\tservices/copy.py",
        "R090\tdocs/notes.txt\tdocs/notes.md",
    ]

    targets = classify(name_status, untracked=[])

    assert targets.modified == ("services/copy.py", "services/new.py")
    assert targets.renamed_from == (
        ("services/copy.py", "services/template.py"),
        ("services/new.py", "services/old.py"),
    )


def test_classify_treats_a_rename_or_copy_into_python_as_a_new_file():
    name_status = [
        "R100\tnotes.txt\tnotes.py",
        "C080\tscripts/run.sh\tscripts/run.py",
    ]

    targets = classify(name_status, untracked=[])

    assert targets == Targets(added=("notes.py", "scripts/run.py"), modified=())


def test_classify_with_nothing_changed():
    assert classify([], []) == Targets(added=(), modified=())


def test_changed_rows_reads_new_side_of_each_hunk():
    diff = "\n".join(
        [
            "diff --git a/x.py b/x.py",
            "@@ -3 +3 @@",
            "-old",
            "+new",
            "@@ -10,0 +11,3 @@",
            "+a",
            "+b",
            "+c",
            "@@ -20,2 +23,0 @@",
            "-gone",
            "-gone",
        ]
    )

    assert changed_rows(diff) == {3, 11, 12, 13}


def test_only_findings_on_changed_rows_are_kept():
    findings = [
        Finding("services/a.py", 4, "services/a.py:4:1: F841 unused"),
        Finding("services/a.py", 90, "services/a.py:90:1: B006 legacy"),
        Finding("services/c.py", 4, "services/c.py:4:1: E711 other file"),
    ]

    kept = on_changed_rows(findings, {"services/a.py": {3, 4, 5}})

    assert kept == [findings[0]]


def _strict_codes(tmp_path: Path, source: str) -> set[str]:
    module = tmp_path / "sample.py"
    module.write_text(source, encoding="utf-8")
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "ruff",
            "check",
            "--config",
            str(STRICT_CONFIG),
            "--output-format",
            "json",
            "--no-cache",
            str(module),
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode in (0, 1), result.stderr
    return {item["code"] for item in json.loads(result.stdout)}


def test_strict_config_catches_what_the_base_config_allows(tmp_path):
    source = (
        "import datetime\n"
        "import os\n"
        "import traceback\n"
        "\n"
        "\n"
        "def load(path, at=datetime.datetime.now()):\n"
        "    try:\n"
        "        return open(path).read()\n"
        "    except Exception:\n"
        "        traceback.print_exc()\n"
        "        print('failed')\n"
    )

    codes = _strict_codes(tmp_path, source)

    assert {"F401", "T201", "BLE001", "ANN001", "ANN201", "TID251", "B008"} <= codes


def test_strict_config_passes_clean_code(tmp_path):
    source = (
        "from pathlib import Path\n"
        "\n"
        "\n"
        "def load(path: Path) -> str:\n"
        '    """Read a file."""\n'
        "    return path.read_text(encoding='utf-8')\n"
    )

    assert _strict_codes(tmp_path, source) == set()


def _mypy_errors(tmp_path: Path, source: str) -> str:
    module = tmp_path / "typed_sample.py"
    module.write_text(source, encoding="utf-8")
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "mypy",
            "--config-file",
            str(REPO_ROOT / "pyproject.toml"),
            "--cache-dir",
            str(tmp_path / ".mypy_cache"),
            str(module),
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout


def test_type_check_catches_a_wrong_return_and_a_missing_annotation(tmp_path):
    source = (
        "def label(count: int) -> str:\n"
        "    return count\n"
        "\n"
        "\n"
        "def untyped(value):\n"
        "    return value\n"
    )

    errors = _mypy_errors(tmp_path, source)

    assert "[return-value]" in errors
    assert "[no-untyped-def]" in errors


def test_type_check_passes_typed_code(tmp_path):
    source = "def label(count: int) -> str:\n    return str(count)\n"

    assert "Success" in _mypy_errors(tmp_path, source)


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args], cwd=repo, capture_output=True, text=True, encoding="utf-8", check=True
    )
    return result.stdout.strip()


def _write(repo: Path, path: str, source: str) -> None:
    target = repo / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(source, encoding="utf-8", newline="\n")


def _commit(repo: Path) -> str:
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "change")
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A throwaway git repository with this project's Ruff settings."""
    root = tmp_path.resolve()
    _git(root, "init", "-q")
    for key, value in (
        ("user.name", "lint test"),
        ("user.email", "lint-test@example.com"),
        ("commit.gpgsign", "false"),
        ("core.autocrlf", "false"),
    ):
        _git(root, "config", key, value)
    shutil.copy(REPO_ROOT / "pyproject.toml", root / "pyproject.toml")
    monkeypatch.setattr(lint_changed, "REPO_ROOT", root)
    return root


def test_a_renamed_file_is_checked_against_its_old_path(repo, capfd):
    before = (
        "def first(value):\n"
        "    return value == None\n"
        "\n"
        "\n"
        "def second(value):\n"
        "    return value\n"
        "\n"
        "\n"
        "def third(value):\n"
        "    return value\n"
    )
    _write(repo, "services/old_name.py", before)
    base = _commit(repo)
    _git(repo, "mv", "services/old_name.py", "services/new_name.py")
    after = before.replace(
        "    return value\n\n\ndef third", "    return value==None\n\n\ndef third"
    )
    _write(repo, "services/new_name.py", after)
    _commit(repo)

    code = lint_changed.main(["--base", base])

    out = capfd.readouterr().out
    assert "services/new_name.py:6:" in out
    assert "services/new_name.py:2:" not in out
    assert "1 file would be reformatted" in out
    assert "1 modified file(s): 1 finding(s) on changed lines, 1 kept formatted." in out
    assert code == 1


def test_a_ruff_error_stops_the_run_instead_of_reading_as_clean(repo):
    _write(repo, "services/a.py", "x = 1\n")
    _write(repo, "ruff.toml", '[lint]\nselect = ["NOPE999"]\n')

    with pytest.raises(SystemExit, match=r"(?s)ruff check --show-files failed: .*NOPE999"):
        lint_changed._ruff_includes(["services/a.py"])
    with pytest.raises(SystemExit, match=r"(?s)ruff check failed: .*NOPE999"):
        lint_changed._base_findings(["services/a.py"])


def test_files_in_a_folder_ruff_excludes_are_named_as_not_checked(repo, capfd):
    _write(repo, "strategies/examples/old.py", "x = 1\n")
    base = _commit(repo)
    _write(repo, "strategies/examples/old.py", "x  =  2\n")
    _write(repo, "strategies/examples/new.py", "print('not checked')\n")

    code = lint_changed.main(["--base", base])

    out = capfd.readouterr().out
    assert (
        "1 new file(s) not checked: in a folder Ruff excludes (strategies/examples/new.py)" in out
    )
    assert (
        "1 modified file(s) not checked: in a folder Ruff excludes (strategies/examples/old.py)"
        in out
    )
    assert code == 0


def test_a_changed_file_goes_through_the_gthread_gates_with_their_advice(repo, capfd):
    _write(repo, "services/feed.py", "x = 1\n")
    base = _commit(repo)
    _write(
        repo,
        "services/feed.py",
        "_client = None\n"
        "\n"
        "\n"
        "def get_client() -> object:\n"
        "    global _client\n"
        "    if _client is None:\n"
        "        _client = object()\n"
        "    return _client\n",
    )
    _commit(repo)

    code = lint_changed.main(["--base", base])

    out = capfd.readouterr().out
    assert "lazy-global _client" in out
    assert "utils.lazy.LazyInit" in out
    assert "services/feed.py::get_client::_client  # benign:" in out
    assert code == 1


def test_the_gthread_gates_pass_a_change_with_no_shared_state(repo, capfd):
    _write(repo, "services/feed.py", "x = 1\n")
    base = _commit(repo)
    _write(repo, "services/feed.py", "x = 2\n")
    _commit(repo)

    code = lint_changed.main(["--base", base])

    out = capfd.readouterr().out
    assert "check-then-act: 1 files, 0 sites" in out
    assert "sleep gate: 1 files, 0 sites, 0 failing" in out
    assert "reviewed list:" in out
    assert code == 0
