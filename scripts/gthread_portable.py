"""Run the gthread-platforms CI job's tests here, with the job's own options.

The ``gthread-platforms`` job runs a long list of portable runtime, lifecycle,
session, shutdown, sandbox and agent tests on Windows, macOS and Linux ARM64.
This reads that list and the pytest options from ``.github/workflows/ci.yml``,
so what you run before pushing is what CI will run, and the two cannot drift.

Usage::

    uv run python scripts/gthread_portable.py                 # every file, about 20 minutes
    uv run python scripts/gthread_portable.py --part 2/3      # one part, as one CI cell runs it
    uv run python scripts/gthread_portable.py --list          # print the files
    uv run python scripts/gthread_portable.py -- -x -k engine # extra pytest arguments

It runs one pytest process. Linux-only tests (gunicorn, systemd, Docker) are
in the ``gthread-migration`` job and need Linux or WSL.
"""

from __future__ import annotations

import argparse
import importlib.util
import shlex
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import yaml

ROOT = Path(__file__).resolve().parent.parent
CI = ROOT / ".github" / "workflows" / "ci.yml"
JOB = "gthread-platforms"
STEP = "Portable runtime and concurrency tests"


def _ci_part() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "_ci_part", Path(__file__).with_name("ci_part.py")
    )
    if spec is None or spec.loader is None:
        raise SystemExit("cannot load scripts/ci_part.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def job_command(workflow: Path = CI) -> tuple[list[str], list[str]]:
    """The test files and the other pytest arguments of the job's test step.

    Args:
        workflow: The CI workflow file.

    Returns:
        The test files in the order the job lists them, and every other
        argument the job passes to pytest.
    """
    jobs = yaml.safe_load(workflow.read_text(encoding="utf-8"))["jobs"]
    step = next(step for step in jobs[JOB]["steps"] if step.get("name") == STEP)
    tokens = shlex.split(step["run"])
    pytest_args = tokens[tokens.index("pytest") + 1 :]
    files = [arg for arg in pytest_args if arg.endswith(".py") and not arg.startswith("-")]
    options = [arg for arg in pytest_args if arg not in files]
    return files, options


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--part", help="run only part K of N, such as 2/3, as one CI cell does")
    parser.add_argument("--list", action="store_true", help="print the test files and stop")
    parser.add_argument("extra", nargs="*", help="more pytest arguments, after --")
    args = parser.parse_args(argv)

    files, options = job_command()
    if args.part:
        ci_part = _ci_part()
        k, n = ci_part.parse_part(args.part)
        files = ci_part.split(files, ci_part.platform_seconds(), n)[k - 1]
    if args.list:
        print("\n".join(files))
        return 0
    command = [sys.executable, "-m", "pytest", *files, *options, *args.extra]
    print(f"{len(files)} test files from the {JOB} job", flush=True)
    return subprocess.run(command, cwd=ROOT, check=False).returncode


if __name__ == "__main__":
    sys.exit(main())
