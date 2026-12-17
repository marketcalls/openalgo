"""Run one part of a CI test command, so one long test step can run as parallel jobs.

Usage::

    python scripts/ci_part.py K/N COMMAND [ARG ...]
    uv run python scripts/ci_part.py --refresh RUN_ID [RUN_ID ...]

The first form runs COMMAND with only the test files that belong to part K of
N. A test file is an argument ending in ``.py`` that is not an option. Every
other argument is kept, and the files keep the order the command gives them,
so the lists in ``.github/workflows/ci.yml`` stay as they are.

Files go to parts longest first, each to the part expected to finish first, by
the seconds ``ci_part_durations.json`` records for this platform. A file it
does not list counts as the median. The same files and N always give the same
parts, and every file lands in exactly one part.

The second form rewrites ``ci_part_durations.json`` from the job logs of
finished CI runs, read with ``gh``: the mean seconds of each test file on each
platform. GitHub keeps no log for some cancelled jobs; those are left out. GitHub stamps the time on every log line, and pytest ends a progress
line when a test or a file ends, so the time between two progress lines
belongs to the file the later line names.
"""

from __future__ import annotations

import json
import re
import statistics
import subprocess
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

DURATIONS = Path(__file__).with_name("ci_part_durations.json")

_STAMP = re.compile(r"^\ufeff?(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{1,6})\d*Z (.*)$")
_COLLECTED = re.compile(r"collected \d+ items?")
_PROGRESS = re.compile(r"\[\s*\d+%\]\s*$")
_FILE = re.compile(r"^(\S+?\.py)(?:::|\s)")


def parse_part(text: str) -> tuple[int, int]:
    """Read ``K/N`` as part K of N parts, refusing anything else."""
    k, sep, n = text.partition("/")
    if not (sep and k.isdigit() and n.isdigit() and 1 <= int(k) <= int(n)):
        raise ValueError(f"expected a part such as 1/3, not {text!r}")
    return int(k), int(n)


def is_test_file(arg: str) -> bool:
    return arg.endswith(".py") and not arg.startswith("-")


def duration_key(path: str) -> str:
    return path.replace("\\", "/").removeprefix("./")


def platform_seconds(platform: str = sys.platform) -> dict[str, float]:
    """The recorded seconds per test file on ``platform``, empty when none are recorded."""
    recorded: dict[str, dict[str, float]] = json.loads(DURATIONS.read_text(encoding="utf-8"))
    return recorded.get(platform, {})


def expected_seconds(path: str, seconds: dict[str, float]) -> float:
    """The recorded seconds for ``path``, or the median of all recorded files."""
    default = statistics.median(seconds.values()) if seconds else 1.0
    return seconds.get(duration_key(path), default)


def split(files: list[str], seconds: dict[str, float], n: int) -> list[list[str]]:
    """Spread ``files`` over ``n`` parts, each part keeping the order of ``files``."""
    unique = list(dict.fromkeys(files))
    cost = {path: expected_seconds(path, seconds) for path in unique}
    loads = [0.0] * n
    part_of: dict[str, int] = {}
    for path in sorted(unique, key=lambda p: (-cost[p], duration_key(p))):
        part = min(range(n), key=lambda i: (loads[i], i))
        loads[part] += cost[path]
        part_of[path] = part
    return [[path for path in unique if part_of[path] == part] for part in range(n)]


def run_part(part: str, command: list[str]) -> int:
    """Run ``command`` with only the test files of ``part``; its exit code."""
    try:
        k, n = parse_part(part)
    except ValueError as error:
        print(f"ci_part: {error}", file=sys.stderr)
        return 2
    files = [arg for arg in command if is_test_file(arg)]
    if not files:
        print("ci_part: the command names no test files to split", file=sys.stderr)
        return 2
    seconds = platform_seconds()
    mine = split(files, seconds, n)[k - 1]
    expected = sum(expected_seconds(path, seconds) for path in mine)
    total = len(dict.fromkeys(files))
    print(f"Part {k}/{n}: {len(mine)} of {total} test files, about {expected:.0f} s", flush=True)
    if not mine:
        return 0
    chosen = set(mine)
    return subprocess.run(
        [arg for arg in command if not is_test_file(arg) or arg in chosen], check=False
    ).returncode


def file_seconds(log: str) -> dict[str, float]:
    """Seconds per test file in one job's log, empty when it ran no pytest session."""
    seconds: dict[str, float] = defaultdict(float)
    previous: datetime | None = None
    current: str | None = None
    for line in log.splitlines():
        match = _STAMP.match(line)
        if not match:
            continue
        stamp = datetime.fromisoformat(match.group(1))
        text = match.group(2)
        if previous is None:
            if _COLLECTED.search(text):
                previous = stamp
            continue
        if text.startswith("="):
            break
        if not _PROGRESS.search(text):
            continue
        named = _FILE.match(text)
        if named:
            current = duration_key(named.group(1))
        if current is not None:
            seconds[current] += (stamp - previous).total_seconds()
        previous = stamp
    return dict(seconds)


def platform_of(labels: list[str]) -> str:
    """The ``sys.platform`` a job ran on, from its runner labels."""
    label = " ".join(labels).lower()
    if "windows" in label:
        return "win32"
    if "macos" in label:
        return "darwin"
    return "linux"


def _gh_api(*args: str) -> str:
    return subprocess.run(
        ["gh", "api", *args], check=True, capture_output=True, text=True, encoding="utf-8"
    ).stdout


def refresh(run_ids: list[str]) -> int:
    """Rewrite the durations file from the job logs of ``run_ids``."""
    if not run_ids:
        print(__doc__, file=sys.stderr)
        return 2
    samples: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    for run_id in run_ids:
        jobs = _gh_api(
            "--paginate",
            f"repos/{{owner}}/{{repo}}/actions/runs/{run_id}/jobs?per_page=100",
            "--jq",
            '.jobs[] | select(.conclusion != "skipped") | "\\(.id) \\(.labels | join(","))"',
        )
        for job in jobs.splitlines():
            job_id, _, labels = job.partition(" ")
            try:
                log = _gh_api(f"repos/{{owner}}/{{repo}}/actions/jobs/{job_id}/logs")
            except subprocess.CalledProcessError:
                print(f"Job {job_id} of run {run_id} keeps no log; left out", file=sys.stderr)
                continue
            for path, spent in file_seconds(log).items():
                samples[platform_of(labels.split(","))][path].append(spent)
    recorded = {
        platform: {path: round(statistics.fmean(spent), 1) for path, spent in sorted(files.items())}
        for platform, files in sorted(samples.items())
    }
    DURATIONS.write_text(json.dumps(recorded, indent=1) + "\n", encoding="utf-8")
    counts = ", ".join(f"{platform} {len(files)}" for platform, files in recorded.items())
    print(f"Wrote {DURATIONS.name}, test files per platform: {counts}")
    return 0


def main(argv: list[str]) -> int:
    if argv[:1] == ["--refresh"]:
        return refresh(argv[1:])
    if len(argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    return run_part(argv[0], argv[1:])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
