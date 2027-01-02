"""Regression tests for hosted Python strategy NPROC/NOFILE resource limits."""

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from blueprints import python_strategy as ps


def test_default_nproc_limit_leaves_headroom_for_threads() -> None:
    """Default STRATEGY_NPROC_LIMIT is 4096 when unset in the environment."""
    env = {k: v for k, v in os.environ.items() if k != "STRATEGY_NPROC_LIMIT"}
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "from blueprints import python_strategy as ps; print(ps.STRATEGY_NPROC_LIMIT)",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == "4096"


def test_set_resource_limits_clamps_to_hard_limit_and_honors_nonpositive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """set_resource_limits uses module constants, clamps to hard limit, and skips <= 0."""
    calls: list[tuple[int, tuple[int, int]]] = []
    fake_resource = SimpleNamespace(
        RLIMIT_AS=1,
        RLIMIT_DATA=2,
        RLIMIT_CPU=3,
        RLIMIT_NOFILE=4,
        RLIMIT_NPROC=5,
        RLIM_INFINITY=-1,
        getrlimit=lambda which: (512, 1024) if which == 5 else (128, 200),
        setrlimit=lambda which, limits: calls.append((which, limits)),
    )

    monkeypatch.setattr(ps, "IS_WINDOWS", False)
    monkeypatch.setattr(ps, "STRATEGY_NOFILE_LIMIT", 256)
    monkeypatch.setattr(ps, "STRATEGY_NPROC_LIMIT", 4096)
    with patch.dict("sys.modules", {"resource": fake_resource}):
        ps.set_resource_limits()

    assert (fake_resource.RLIMIT_NOFILE, (200, 200)) in calls
    assert (fake_resource.RLIMIT_NPROC, (1024, 1024)) in calls

    for disabled in (0, -1):
        calls.clear()
        monkeypatch.setattr(ps, "STRATEGY_NOFILE_LIMIT", disabled)
        monkeypatch.setattr(ps, "STRATEGY_NPROC_LIMIT", disabled)
        with patch.dict("sys.modules", {"resource": fake_resource}):
            ps.set_resource_limits()

        assert all(
            which not in (fake_resource.RLIMIT_NOFILE, fake_resource.RLIMIT_NPROC)
            for which, _limits in calls
        )


@pytest.mark.skipif(ps.IS_WINDOWS, reason="resource limits are POSIX only")
def test_bootstrap_skips_nonpositive_nofile_and_nproc(tmp_path: Path) -> None:
    """_RLIMIT_BOOTSTRAP must leave RLIMIT_NOFILE and RLIMIT_NPROC unchanged for <= 0."""
    import resource

    script = tmp_path / "print_limits.py"
    script.write_text(
        "import resource\n"
        "for name in ('RLIMIT_NOFILE', 'RLIMIT_NPROC'):\n"
        "    print(name, resource.getrlimit(getattr(resource, name))[0])\n",
        encoding="utf-8",
    )
    expected_nofile = resource.getrlimit(resource.RLIMIT_NOFILE)[0]
    expected_nproc = resource.getrlimit(resource.RLIMIT_NPROC)[0]

    for disabled in ("0", "-1"):
        env = dict(os.environ)
        env["OPENALGO_STRATEGY_MEM_MB"] = "0"
        env["OPENALGO_STRATEGY_CPU_SEC"] = "0"
        env["OPENALGO_STRATEGY_NOFILE"] = disabled
        env["OPENALGO_STRATEGY_NPROC"] = disabled
        result = subprocess.run(
            [sys.executable, "-u", "-c", ps._RLIMIT_BOOTSTRAP, str(script)],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        limits = dict(line.split(" ") for line in result.stdout.splitlines())
        assert int(limits["RLIMIT_NOFILE"]) == expected_nofile
        assert int(limits["RLIMIT_NPROC"]) == expected_nproc
