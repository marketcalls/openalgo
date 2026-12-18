"""Fail when a test file runs in no CI job and is not listed as deliberately not run.

CI names its test files one by one, so a new test file runs nowhere until a
job names it, and nothing says so. This check reads every pytest command in
``.github/workflows/*.yml``, expands the globs they use, and compares what
they name with ``test/test_*.py``. A file no command names must be listed in
``scripts/ci_test_files_not_run.txt`` with its reason. A listed file that a
command now names, or that no longer exists, fails too, so the list only
shrinks.

Usage::

    python scripts/check_ci_test_files.py
"""

from __future__ import annotations

import re
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
NOT_RUN = Path(__file__).with_name("ci_test_files_not_run.txt")

REASONS = frozenset({"manual", "script", "unreviewed"})

_NAMED = re.compile(r"(?<![\w.-])(?:\./)?(test/[\w*?\[\]/.-]+?\.py)(?![\w.])")


@dataclass(frozen=True)
class Report:
    test_files: int
    run: int
    not_run: int
    problems: list[str]


def pytest_commands(workflows: Path) -> Iterator[str]:
    """The ``run`` text of every workflow step that runs pytest, shell comment lines left out."""
    for workflow in sorted(workflows.glob("*.y*ml")):
        jobs = (yaml.safe_load(workflow.read_text(encoding="utf-8")) or {}).get("jobs") or {}
        for job in jobs.values():
            for step in job.get("steps") or []:
                run = step.get("run")
                if isinstance(run, str) and "pytest" in run:
                    yield "\n".join(
                        line for line in run.splitlines() if not line.lstrip().startswith("#")
                    )


def named_files(command: str, root: Path) -> set[str]:
    """The test files a command names, its globs expanded against ``root``."""
    named: set[str] = set()
    for token in _NAMED.findall(command):
        if any(char in token for char in "*?["):
            named.update(path.relative_to(root).as_posix() for path in root.glob(token))
        else:
            named.add(token)
    return named


def read_not_run(path: Path) -> tuple[dict[str, str], list[str]]:
    """The listed files with their reasons, and what is wrong with the list."""
    listed: dict[str, str] = {}
    problems: list[str] = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        entry = line.strip()
        if not entry or entry.startswith("#"):
            continue
        file, _, reason = (part.strip() for part in entry.partition("#"))
        where = f"{path.name}:{number}"
        if reason not in REASONS:
            problems.append(
                f"{where}: {file} needs one of the reasons {', '.join(sorted(REASONS))}, "
                f"not {reason!r}."
            )
        if file in listed:
            problems.append(f"{where}: {file} is listed twice.")
        listed[file] = reason
    return listed, problems


def check(root: Path, not_run: Path) -> Report:
    """Compare the test files under ``root`` with what its workflows run and its list says."""
    files = {path.relative_to(root).as_posix() for path in (root / "test").rglob("test_*.py")}
    run: set[str] = set()
    for command in pytest_commands(root / ".github" / "workflows"):
        run |= named_files(command, root)
    listed, problems = read_not_run(not_run)
    list_name = not_run.relative_to(root).as_posix()
    for file in sorted(files - run - set(listed)):
        problems.append(
            f"{file} runs in no CI job. Name it in a pytest command in .github/workflows/ci.yml, "
            f"or list it in {list_name} with the reason it runs nowhere."
        )
    for file in sorted(set(listed) & run):
        problems.append(f"{file} runs in CI now: take it off {list_name}.")
    for file in sorted(set(listed) - files):
        problems.append(f"{file} no longer exists: take it off {list_name}.")
    for file in sorted(run - files):
        if not (root / file).is_file():
            problems.append(f"CI names {file}, which does not exist.")
    return Report(len(files), len(files & run), len(files & set(listed)), problems)


def main() -> int:
    report = check(ROOT, NOT_RUN)
    for problem in report.problems:
        sys.stderr.write(f"{problem}\n")
    sys.stdout.write(
        f"{report.test_files} test files: {report.run} run in CI, "
        f"{report.not_run} listed as not run.\n"
    )
    return 1 if report.problems else 0


if __name__ == "__main__":
    sys.exit(main())
