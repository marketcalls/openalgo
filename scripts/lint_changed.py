"""Lint what a branch changes, holding new files to the strict rules.

- A file the branch adds is formatted, passes ``ruff-strict.toml`` in full, and
  passes mypy with the ``[tool.mypy]`` settings in ``pyproject.toml``.
- A file the branch modifies passes the base rules in ``pyproject.toml`` on the
  lines it changed, and stays formatted if it was formatted before.

So a one-line fix in an old file is not turned into a reformat of that file,
and the tree improves one file at a time.

Usage::

    uv run python scripts/lint_changed.py              # compare with origin/main
    uv run python scripts/lint_changed.py --base HEAD~1
    uv run python scripts/lint_changed.py --fix        # format and fix new files first
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
STRICT_CONFIG = REPO_ROOT / "ruff-strict.toml"
_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


@dataclass(frozen=True)
class Targets:
    """The Python files to check, split by how strictly.

    Attributes:
        added: Files the branch created, checked in full against the strict rules.
        modified: Files that existed before, checked on their changed lines.
    """

    added: tuple[str, ...]
    modified: tuple[str, ...]


@dataclass(frozen=True)
class Finding:
    """One Ruff diagnostic.

    Attributes:
        path: Repository-relative path with forward slashes.
        row: One-based line number.
        text: The line to print, ``path:row:col: CODE message``.
    """

    path: str
    row: int
    text: str


def classify(name_status: list[str], untracked: list[str]) -> Targets:
    """Pick the Python files out of ``git diff --name-status`` lines.

    Args:
        name_status: Lines such as ``M\\tpath``, ``A\\tpath`` or
            ``R100\\told\\tnew``. A rename or copy counts as a modification of
            its new path.
        untracked: Paths git does not track yet, all treated as added.

    Returns:
        The added and modified Python files, each sorted and without duplicates.
    """
    added: set[str] = set()
    modified: set[str] = set()
    for line in name_status:
        fields = line.split("\t")
        status, path = fields[0][:1], fields[-1]
        if status in {"D", "U"} or not path.endswith(".py"):
            continue
        (added if status == "A" else modified).add(path)
    added.update(path for path in untracked if path.endswith(".py"))
    return Targets(added=tuple(sorted(added)), modified=tuple(sorted(modified - added)))


def changed_rows(unified_zero_diff: str) -> set[int]:
    """The new-side line numbers a ``git diff -U0`` touches.

    Args:
        unified_zero_diff: The diff of one file with no context lines.

    Returns:
        The one-based line numbers added or changed. A pure deletion adds none.
    """
    rows: set[int] = set()
    for line in unified_zero_diff.splitlines():
        match = _HUNK.match(line)
        if match:
            start = int(match.group(1))
            count = 1 if match.group(2) is None else int(match.group(2))
            rows.update(range(start, start + count))
    return rows


def on_changed_rows(findings: list[Finding], rows_by_path: dict[str, set[int]]) -> list[Finding]:
    """Keep the findings that fall on lines the branch changed.

    Args:
        findings: Ruff diagnostics for the modified files.
        rows_by_path: Changed line numbers per path.

    Returns:
        The findings a branch is answerable for.
    """
    return [f for f in findings if f.row in rows_by_path.get(f.path, set())]


def _git(*args: str, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=REPO_ROOT,
        input=stdin,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def _git_lines(*args: str) -> list[str]:
    result = _git(*args)
    if result.returncode != 0:
        raise SystemExit(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def _ruff(
    *args: str, stdin: str | None = None, quiet: bool = False
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "ruff", *args],
        cwd=REPO_ROOT,
        input=stdin,
        capture_output=quiet,
        text=True,
        encoding="utf-8",
        check=False,
    )


def find_targets(merge_base: str) -> Targets:
    """Collect the Python files that differ from the merge base.

    Args:
        merge_base: The commit this branch left its base at.

    Returns:
        The files to check. Deleted files are not included.
    """
    name_status = _git_lines("diff", "--name-status", "--find-renames", merge_base)
    untracked = _git_lines("ls-files", "--others", "--exclude-standard")
    targets = classify(name_status, untracked)
    return Targets(
        added=tuple(p for p in targets.added if (REPO_ROOT / p).is_file()),
        modified=tuple(p for p in targets.modified if (REPO_ROOT / p).is_file()),
    )


def _was_formatted(merge_base: str, path: str) -> bool:
    before = _git("show", f"{merge_base}:{path}")
    if before.returncode != 0:
        return False
    check = _ruff(
        "format", "--check", "--stdin-filename", path, "-", stdin=before.stdout, quiet=True
    )
    return check.returncode == 0


def _base_findings(paths: list[str]) -> list[Finding]:
    result = _ruff("check", "--output-format", "json", "--force-exclude", *paths, quiet=True)
    findings = []
    for item in json.loads(result.stdout or "[]"):
        path = Path(item["filename"]).resolve().relative_to(REPO_ROOT).as_posix()
        row, col = item["location"]["row"], item["location"]["column"]
        findings.append(Finding(path, row, f"{path}:{row}:{col}: {item['code']} {item['message']}"))
    return findings


def check_modified(merge_base: str, modified: list[str]) -> bool:
    """Check modified files on their changed lines, and their formatting if it was clean.

    Args:
        merge_base: The commit this branch left its base at.
        modified: The modified Python files.

    Returns:
        True when nothing the branch changed breaks a base rule.
    """
    rows = {
        path: changed_rows(_git("diff", "-U0", merge_base, "--", path).stdout) for path in modified
    }
    findings = on_changed_rows(_base_findings(modified), rows)
    for finding in findings:
        print(finding.text)
    formatted = [path for path in modified if _was_formatted(merge_base, path)]
    format_ok = (
        not formatted or _ruff("format", "--check", "--force-exclude", *formatted).returncode == 0
    )
    print(
        f"{len(modified)} modified file(s): {len(findings)} finding(s) on changed lines, "
        f"{len(formatted)} kept formatted."
    )
    return not findings and format_ok


def check_added(added: list[str], fix: bool) -> bool:
    """Check new files in full: formatting and the strict rules.

    Args:
        added: The new Python files.
        fix: Format them and apply Ruff's safe fixes first.

    Returns:
        True when every new file passes.
    """
    strict = ("--config", str(STRICT_CONFIG), "--force-exclude")
    if fix:
        _ruff("format", "--force-exclude", *added)
        _ruff("check", "--fix", *strict, *added)
    format_ok = _ruff("format", "--check", "--force-exclude", *added).returncode == 0
    lint_ok = _ruff("check", *strict, *added).returncode == 0
    print(f"{len(added)} new file(s) held to ruff-strict.toml.")
    return format_ok and lint_ok


def _ruff_includes(paths: list[str]) -> list[str]:
    listed = _ruff("check", "--show-files", "--force-exclude", *paths, quiet=True).stdout
    shown = {Path(line.strip()).resolve() for line in listed.splitlines() if line.strip()}
    return [path for path in paths if (REPO_ROOT / path).resolve() in shown]


def check_types(added: list[str]) -> bool:
    """Type-check new files with mypy.

    Files Ruff excludes (``strategies/``, ``db/`` and the rest of its list) are
    skipped here too.

    Args:
        added: The new Python files.

    Returns:
        True when mypy finds nothing, or there is nothing it should check.
    """
    files = _ruff_includes(added)
    if not files:
        return True
    if importlib.util.find_spec("mypy") is None:
        print("mypy is not installed in this environment. Run `uv sync` and try again.")
        return False
    result = subprocess.run([sys.executable, "-m", "mypy", *files], cwd=REPO_ROOT, check=False)
    print(f"{len(files)} new file(s) type-checked with mypy.")
    return result.returncode == 0


def main(argv: list[str] | None = None) -> int:
    """Lint the branch.

    Args:
        argv: Command-line arguments without the program name.

    Returns:
        0 when everything passed, 1 otherwise.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", default="origin/main", help="ref the branch merges into")
    parser.add_argument("--fix", action="store_true", help="format and fix new files first")
    options = parser.parse_args(argv)
    merge_base = _git_lines("merge-base", "HEAD", options.base)[0]
    targets = find_targets(merge_base)
    if not targets.added and not targets.modified:
        print("No changed Python files.")
        return 0
    ok = True
    if targets.added:
        ok = check_added(list(targets.added), options.fix) and ok
        ok = check_types(list(targets.added)) and ok
    if targets.modified:
        ok = check_modified(merge_base, list(targets.modified)) and ok
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
