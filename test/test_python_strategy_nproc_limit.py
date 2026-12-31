"""Regression tests for hosted Python strategy NPROC/NOFILE resource limits."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from blueprints import python_strategy as ps


def test_default_nproc_limit_leaves_headroom_for_threads() -> None:
    """Default STRATEGY_NPROC_LIMIT must exceed the old 256 per-UID thread cap."""
    assert ps.STRATEGY_NPROC_LIMIT >= 4096


def test_set_resource_limits_clamps_to_hard_limit_and_honors_zero(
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

    calls.clear()
    monkeypatch.setattr(ps, "STRATEGY_NOFILE_LIMIT", 0)
    monkeypatch.setattr(ps, "STRATEGY_NPROC_LIMIT", 0)
    with patch.dict("sys.modules", {"resource": fake_resource}):
        ps.set_resource_limits()

    assert all(
        which not in (fake_resource.RLIMIT_NOFILE, fake_resource.RLIMIT_NPROC)
        for which, _limits in calls
    )
