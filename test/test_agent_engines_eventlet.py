"""Engine discovery must never stop the eventlet hub, however slowly a CLI answers.

A version or status probe is a child process waited on with the unpatched
``subprocess``; that wait blocks its OS thread. Production runs one eventlet
worker, so a probe waited on from a greenlet freezes every request until the
CLI answers (8 s at worst per probe, several probes per refresh). Discovery
therefore probes only on the ``engine-probe`` real thread, and request code
only reads the cached snapshot or waits with ``real_threading.wait_for``.

Each case runs in a subprocess, because ``eventlet.monkey_patch()`` cannot be
undone, and asserts on elapsed time and hub ticks rather than return values,
which are the same either way. The first case shows the defect itself, so the
others cannot pass vacuously. The CLIs are the offline fakes, slowed by their
``slow`` knob.

Run with ``uv run --with eventlet==0.41.2 pytest test/test_agent_engines_eventlet.py``;
eventlet is installed by the production installer, not by pyproject.
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from agent_engines_harness import isolate, launcher, set_knobs

pytest.importorskip(
    "eventlet",
    reason="eventlet is installed by the production installer, not by pyproject",
)

REPO = Path(__file__).resolve().parent.parent

PREAMBLE = """
import eventlet
eventlet.monkey_patch()

import os
import sys
import time
from pathlib import Path

sys.path[:0] = [os.environ["OA_TEST_REPO"], os.environ["OA_TEST_DIR"]]

from services.agent.engines import discovery, procs
from services.agent.engines.spec import get_spec

procs.SCRATCH_BASE = Path(os.environ["OA_TEST_SCRATCH"])
discovery.SYSTEM_FOLDERS = ()

TICK = 0.02


def hub_ticker():
    ticks = []

    def loop():
        while True:
            ticks.append(time.monotonic())
            eventlet.sleep(TICK)

    return eventlet.spawn(loop), ticks


def longest_gap(ticks, start, end):
    inside = [start] + [t for t in ticks if start <= t <= end] + [end]
    return max(b - a for a, b in zip(inside, inside[1:]))
"""


def run_case(engines, body: str) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env.update(
        OA_TEST_REPO=str(REPO),
        OA_TEST_DIR=str(REPO / "test"),
        OA_TEST_SCRATCH=str(engines.scratch),
        LOG_TO_FILE="False",
        LOG_DIR=str(engines.root / "log"),
    )
    return subprocess.run(
        [sys.executable, "-c", PREAMBLE + textwrap.dedent(body)],
        capture_output=True,
        text=True,
        timeout=180,
        env=env,
        cwd=str(engines.root),
    )


def assert_ok(result):
    assert "OK" in result.stdout, result.stdout[-3000:] + result.stderr[-3000:]


@pytest.fixture
def engines(monkeypatch, tmp_path):
    return isolate(monkeypatch, tmp_path)


def test_probing_on_the_greenlet_freezes_the_hub(engines):
    """The defect: the obvious inline probe stops every other greenlet."""
    set_knobs(engines.home, "claude", version_mode="slow", sleep=2)
    result = run_case(
        engines,
        """
        g, ticks = hub_ticker()
        eventlet.sleep(0.1)

        dirs = discovery.build_search_path(login_shell=False)
        start = time.monotonic()
        state = discovery.probe_engine(get_spec("claude_code"), dirs=dirs)
        end = time.monotonic()
        g.kill()

        assert state.version == "2.1.300", state
        assert end - start >= 2, end - start
        gap = longest_gap(ticks, start, end)
        assert gap >= 1.9, (
            f"expected the inline probe to freeze the hub, longest gap {gap:.2f}s; "
            "eventlet may no longer patch time.sleep, which makes this file moot"
        )
        print("OK")
        """,
    )
    assert_ok(result)


def test_a_five_second_version_probe_leaves_the_hub_ticking(engines):
    """The panel's read returns at once and the hub keeps running while the
    ``engine-probe`` thread waits on a CLI that takes 5 s to answer."""
    set_knobs(engines.home, "claude", version_mode="slow", sleep=5)
    result = run_case(
        engines,
        """
        g, ticks = hub_ticker()
        eventlet.sleep(0.1)

        start = time.monotonic()
        first = discovery.engine_rows()
        returned = time.monotonic() - start
        assert first["refreshing"] is True, first
        assert returned < 0.5, returned

        while discovery.engine_rows()["refreshing"]:
            assert time.monotonic() - start < 60, "the refresh never finished"
            eventlet.sleep(0.05)
        end = time.monotonic()
        g.kill()

        rows = {row["kind"]: row for row in discovery.engine_rows()["engines"]}
        assert rows["claude_code"]["version"] == "2.1.300", rows["claude_code"]
        assert end - start >= 5, end - start
        gap = longest_gap(ticks, start, end)
        assert gap < 0.5, f"the hub stalled for {gap:.2f}s during the refresh"
        print("OK")
        """,
    )
    assert_ok(result)


def test_validating_a_saved_path_from_a_request_leaves_the_hub_ticking(engines):
    set_knobs(engines.home, "codex", version_mode="slow", sleep=3)
    path = launcher(engines.bin, "codex")
    result = run_case(
        engines,
        f"""
        g, ticks = hub_ticker()
        eventlet.sleep(0.1)

        start = time.monotonic()
        check = discovery.validate_cli_path("codex", {str(path)!r})
        end = time.monotonic()
        g.kill()

        assert check.ok and check.version == "0.167.0", check
        assert end - start >= 3, end - start
        gap = longest_gap(ticks, start, end)
        assert gap < 0.5, f"the hub stalled for {{gap:.2f}}s while the path was checked"
        print("OK")
        """,
    )
    assert_ok(result)
