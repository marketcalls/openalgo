"""scripts/ci_part.py: every test file runs in exactly one part, the same part every time."""

from __future__ import annotations

import json
import shlex
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from scripts import ci_part

ROOT = Path(__file__).resolve().parents[1]
CI = ROOT / ".github" / "workflows" / "ci.yml"
SECONDS = {
    "test/a.py": 300.0,
    "test/b.py": 200.0,
    "test/c.py": 100.0,
    "test/d.py": 50.0,
    "test/e.py": 10.0,
}


def _parts_by_runner(matrix: dict) -> dict[str, list[str]]:
    """The parts each runner of a matrix runs, from its ``part`` list or its ``include``."""
    if "include" not in matrix:
        return {str(runner): list(matrix["part"]) for runner in matrix.get("runner", ["any"])}
    parts: dict[str, list[str]] = {}
    for cell in matrix["include"]:
        parts.setdefault(str(cell.get("runner", "any")), []).append(cell["part"])
    return parts


def _split_jobs() -> dict[str, tuple[dict[str, list[str]], list[str]]]:
    """Each CI job that runs a part: the parts of each runner and the test files its command names."""
    jobs = yaml.safe_load(CI.read_text(encoding="utf-8"))["jobs"]
    found = {}
    for name, job in jobs.items():
        for step in job["steps"]:
            run = str(step.get("run", ""))
            if "scripts/ci_part.py" not in run:
                continue
            assert 'scripts/ci_part.py "${{ matrix.part }}"' in run, name
            args = shlex.split(run.replace("\\\n", " "))
            files: list[str] = []
            for arg in args:
                if ci_part.is_test_file(arg) and arg != "scripts/ci_part.py":
                    files.extend(
                        sorted(p.relative_to(ROOT).as_posix() for p in ROOT.glob(arg)) or [arg]
                    )
            found[name] = (_parts_by_runner(job["strategy"]["matrix"]), files)
    return found


def _must_not_run(command, check):
    pytest.fail(f"ran {command}")


def test_every_file_lands_in_exactly_one_part():
    files = [*SECONDS, "test/new.py"]
    for n in range(1, 8):
        parts = ci_part.split(files, SECONDS, n)
        assert len(parts) == n
        placed = [path for part in parts for path in part]
        assert sorted(placed) == sorted(files), n


def test_the_split_is_the_same_whatever_the_order_of_the_list():
    files = list(SECONDS)
    first = ci_part.split(files, SECONDS, 3)
    assert ci_part.split(files, SECONDS, 3) == first
    reordered = ci_part.split(list(reversed(files)), SECONDS, 3)
    assert [set(part) for part in reordered] == [set(part) for part in first]


def test_a_part_keeps_the_order_the_command_gives():
    files = ["test/e.py", "test/a.py", "test/d.py", "test/b.py", "test/c.py"]
    for part in ci_part.split(files, SECONDS, 2):
        assert part == [path for path in files if path in part]


def test_the_longest_files_are_spread_first():
    assert ci_part.split(list(SECONDS), SECONDS, 2) == [
        ["test/a.py", "test/d.py"],
        ["test/b.py", "test/c.py", "test/e.py"],
    ]


def test_an_unknown_file_counts_as_the_median():
    assert ci_part.expected_seconds("test/new.py", SECONDS) == 100.0
    assert ci_part.expected_seconds("test\\b.py", SECONDS) == 200.0
    assert ci_part.expected_seconds("test/new.py", {}) == 1.0
    parts = ci_part.split([*SECONDS, "test/new.py"], SECONDS, 2)
    assert sum(path == "test/new.py" for part in parts for path in part) == 1


def test_a_listed_file_twice_runs_once():
    parts = ci_part.split(["test/a.py", "test/b.py", "test/a.py"], SECONDS, 2)
    assert parts == [["test/a.py"], ["test/b.py"]]


@pytest.mark.parametrize("text", ["0/3", "4/3", "3", "a/b", "1/0", "-1/2", ""])
def test_a_part_that_is_not_k_of_n_is_refused(text):
    with pytest.raises(ValueError, match="expected a part"):
        ci_part.parse_part(text)


def test_the_command_runs_with_only_its_part_and_every_other_argument(monkeypatch):
    monkeypatch.setattr(ci_part, "platform_seconds", lambda: SECONDS)
    ran: list[list[str]] = []

    def fake_run(command, check):
        ran.append(command)
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(ci_part.subprocess, "run", fake_run)
    command = ["uv", "run", "pytest", *SECONDS, "-o", "addopts=", "--timeout=120", "-rs"]
    for k in (1, 2):
        assert ci_part.main([f"{k}/2", *command]) == 0
    assert ran == [
        ["uv", "run", "pytest", "test/a.py", "test/d.py", "-o", "addopts=", "--timeout=120", "-rs"],
        [
            "uv",
            "run",
            "pytest",
            "test/b.py",
            "test/c.py",
            "test/e.py",
            "-o",
            "addopts=",
            "--timeout=120",
            "-rs",
        ],
    ]


def test_a_failing_part_fails_the_step(monkeypatch):
    monkeypatch.setattr(ci_part, "platform_seconds", lambda: SECONDS)
    monkeypatch.setattr(
        ci_part.subprocess, "run", lambda command, check: subprocess.CompletedProcess(command, 1)
    )
    assert ci_part.main(["1/2", "pytest", "test/a.py", "test/b.py"]) == 1


def test_the_exit_code_comes_from_the_real_command(tmp_path):
    failing = tmp_path / "test_fails.py"
    failing.write_text("import sys\nsys.exit(3)\n", encoding="utf-8")
    script = ROOT / "scripts" / "ci_part.py"
    result = subprocess.run(
        [sys.executable, str(script), "1/1", sys.executable, str(failing)], check=False
    )
    assert result.returncode == 3


def test_a_part_with_no_files_runs_nothing(monkeypatch):
    monkeypatch.setattr(ci_part, "platform_seconds", lambda: SECONDS)
    monkeypatch.setattr(ci_part.subprocess, "run", _must_not_run)
    assert ci_part.main(["3/3", "pytest", "test/a.py", "test/b.py"]) == 0


def test_a_command_without_test_files_or_a_part_is_refused(monkeypatch):
    monkeypatch.setattr(ci_part.subprocess, "run", _must_not_run)
    assert ci_part.main(["1/2", "pytest", "-rs"]) == 2
    assert ci_part.main(["1/2"]) == 2
    assert ci_part.main(["5/2", "pytest", "test/a.py"]) == 2


def test_every_split_job_runs_every_part_of_its_list():
    jobs = _split_jobs()
    assert {"backend-test", "gthread-migration", "gthread-platforms"} <= set(jobs)
    for name, (by_runner, files) in jobs.items():
        assert files, name
        for runner, parts in by_runner.items():
            n = len(parts)
            assert parts == [f"{k}/{n}" for k in range(1, n + 1)], (name, runner)
            for platform in ("linux", "darwin", "win32"):
                split = ci_part.split(files, ci_part.platform_seconds(platform), n)
                placed = [path for part in split for path in part]
                assert sorted(placed) == sorted(set(files)), (name, runner, platform)
                assert all(split), (name, runner, platform)


def test_the_recorded_durations_are_seconds_per_test_file():
    for platform in ("linux", "darwin", "win32"):
        seconds = ci_part.platform_seconds(platform)
        assert seconds, platform
        for path, spent in seconds.items():
            assert path.startswith("test/") and path.endswith(".py"), path
            assert spent >= 0, path


LOG_VERBOSE = """\
2026-12-10T09:09:13.8497697Z ============================= test session starts ==============================
2026-12-10T09:09:54.1475474Z collecting ... collected 3 items / 1 skipped
2026-12-10T09:09:54.1475474Z
2026-12-10T09:09:56.1475474Z test/test_a.py::test_one PASSED                      [ 33%]
2026-12-10T09:09:57.1475474Z some captured line
2026-12-10T09:09:59.1475474Z test/test_a.py::test_two PASSED                      [ 66%]
2026-12-10T09:10:09.6475474Z test/test_b.py::TestX::test_three[a b] SKIPPED (no) [100%]
2026-12-10T09:10:10.0000000Z
2026-12-10T09:10:10.0000000Z ========== 2 passed, 1 skipped in 16.00s ==========
2026-12-10T09:20:10.0000000Z test/test_c.py::late PASSED [100%]
"""

LOG_PROGRESS = """\
\ufeff2026-12-10T09:13:26.5366244Z collected 40 items
2026-12-10T09:13:26.5366300Z
2026-12-10T09:13:30.5366244Z test\\test_a.py ......................................................... [ 50%]
2026-12-10T09:13:31.5366244Z ...............                                                   [ 60%]
2026-12-10T09:13:41.0366244Z test\\test_b.py ....s..                                            [100%]
2026-12-10T09:13:41.0366300Z
2026-12-10T09:13:41.0366400Z ============================== warnings summary ===============================
"""


def test_a_verbose_log_gives_each_file_its_seconds():
    assert ci_part.file_seconds(LOG_VERBOSE) == pytest.approx(
        {"test/test_a.py": 5.0, "test/test_b.py": 10.5}, abs=1e-3
    )


def test_a_progress_log_gives_each_file_its_seconds():
    assert ci_part.file_seconds(LOG_PROGRESS) == pytest.approx(
        {"test/test_a.py": 5.0, "test/test_b.py": 9.5}, abs=1e-3
    )


def test_a_log_without_a_pytest_session_gives_nothing():
    assert ci_part.file_seconds("2026-12-10T09:13:26.5366244Z npm ci\n") == {}


@pytest.mark.parametrize(
    ("labels", "platform"),
    [
        (["windows-latest"], "win32"),
        (["macos-latest"], "darwin"),
        (["ubuntu-24.04-arm"], "linux"),
        (["ubuntu-latest"], "linux"),
    ],
)
def test_a_runner_label_names_its_platform(labels, platform):
    assert ci_part.platform_of(labels) == platform


def test_a_job_that_keeps_no_log_is_left_out_of_the_refresh(monkeypatch, tmp_path):
    durations = tmp_path / "ci_part_durations.json"
    monkeypatch.setattr(ci_part, "DURATIONS", durations)

    def gh_api(*args):
        if "--jq" in args:
            return "11 windows-latest\n12 windows-latest\n"
        if args[0].endswith("/jobs/12/logs"):
            raise subprocess.CalledProcessError(1, ["gh", "api", *args])
        return LOG_VERBOSE

    monkeypatch.setattr(ci_part, "_gh_api", gh_api)

    assert ci_part.main(["--refresh", "7"]) == 0
    assert json.loads(durations.read_text(encoding="utf-8")) == {
        "win32": {"test/test_a.py": 5.0, "test/test_b.py": 10.5}
    }


def test_a_split_job_names_each_test_file_once():
    for name, (_, files) in _split_jobs().items():
        named_twice = sorted(path for path in set(files) if files.count(path) > 1)
        assert not named_twice, (name, named_twice)
