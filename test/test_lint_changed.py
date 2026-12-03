"""scripts/lint_changed.py: which files and lines it checks, and what the strict rules catch."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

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
    )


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
    return {item["code"] for item in json.loads(result.stdout or "[]")}


def test_strict_config_catches_what_the_base_config_allows(tmp_path):
    source = (
        "import os\n"
        "import traceback\n"
        "\n"
        "\n"
        "def load(path):\n"
        "    try:\n"
        "        return open(path).read()\n"
        "    except Exception:\n"
        "        traceback.print_exc()\n"
        "        print('failed')\n"
    )

    codes = _strict_codes(tmp_path, source)

    assert {"F401", "T201", "BLE001", "ANN001", "ANN201", "TID251"} <= codes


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
