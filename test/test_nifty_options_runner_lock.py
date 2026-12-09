"""The runner can outlive its server; the lock is what remembers it.

The service used to know a runner only through the Popen object in memory, so a
runner left behind by a crash was invisible while it kept trading, and Start
spawned a second copy. These tests hold the lock from another process, which is
exactly what such a runner does, and check that the service sees it, refuses a
second, and can still stop it.
"""

from __future__ import annotations

import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture
def runner_lock(tmp_path, monkeypatch):
    from services import nifty_options_lock as lock

    monkeypatch.setattr(lock, "LOCK_FILE", tmp_path / "runner.lock")
    return lock


def _hold_the_lock(lock_file: Path) -> subprocess.Popen:
    """A process that claims the runner lock and sits on it, as a runner does."""
    code = (
        "import sys, time\n"
        f"sys.path.insert(0, {str(REPO)!r})\n"
        "from pathlib import Path\n"
        "from services import nifty_options_lock as lock\n"
        f"lock.LOCK_FILE = Path({str(lock_file)!r})\n"
        "assert lock.claim() is not None\n"
        "time.sleep(120)\n"
    )
    proc = subprocess.Popen(  # noqa: S603 - the test's own interpreter
        [sys.executable, "-c", code],
        cwd=str(REPO),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    from services import nifty_options_lock as lock

    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if lock.probe()[0]:
            return proc
        time.sleep(0.05)
    proc.kill()
    proc.wait(timeout=10)
    raise AssertionError("the helper process did not take the lock")


@pytest.fixture
def orphan(runner_lock):
    proc = _hold_the_lock(runner_lock.LOCK_FILE)
    yield proc
    if proc.poll() is None:
        proc.kill()
    proc.wait(timeout=10)


@pytest.fixture
def service(orphan, runner_lock, monkeypatch):
    from services import nifty_options_service as svc

    monkeypatch.setattr(svc, "_PROCESS", None)
    monkeypatch.setattr(svc, "_STARTED_AT", None)
    monkeypatch.setattr(svc, "_LOG_FILE", None)
    monkeypatch.setattr(svc, "_STARTING", False)
    monkeypatch.setattr(svc, "_STOPPING", False)
    monkeypatch.setattr(svc, "_CLOSING", False)
    monkeypatch.setattr(svc, "_SHUTTING_DOWN", threading.Event())
    monkeypatch.setattr(svc, "RUNNER_LOCK_FILE", runner_lock.LOCK_FILE, raising=False)
    monkeypatch.setattr(svc, "get_analyze_mode", lambda: False)
    monkeypatch.setattr(svc, "read_config", lambda: {})
    monkeypatch.setattr(svc, "read_state", lambda: {})
    monkeypatch.setattr(svc, "list_logs", lambda *_: [])
    return svc


def test_status_sees_a_runner_started_before_this_server(service, orphan, runner_lock):
    st = service.status()
    held, recorded = runner_lock.probe()

    assert held is True
    assert st["running"] is True
    assert st["adopted"] is True
    assert st["pid"] == recorded


def test_start_refuses_a_second_runner(service, orphan, monkeypatch):
    def never(*_args, **_kwargs):
        raise AssertionError("a second runner was spawned")

    monkeypatch.setattr(service.subprocess, "Popen", never)

    ok, body, code = service.start("someone")

    assert ok is False
    assert code == 409
    assert "already running" in body["message"]


def test_pause_stops_a_runner_started_before_this_server(service, orphan, runner_lock):
    ok, body, code = service.pause()

    assert ok is True
    assert code == 200
    assert "before this server" in body["message"]
    assert runner_lock.probe()[0] is False
    assert orphan.poll() is not None


def test_a_stale_pid_in_the_file_does_not_count_as_running(runner_lock):
    """Liveness is the lock, never the number left in the file."""
    runner_lock.LOCK_FILE.write_text("\n999999", encoding="ascii")

    assert runner_lock.probe() == (False, None)


def test_the_runner_claims_the_lock_before_it_does_anything():
    runner = (REPO / "openscript_host" / "nifty_options_runner.py").read_text(encoding="utf-8")
    wrapper = runner.split("def main()", 1)[1].split("def run()", 1)[0]

    assert "claim_runner_lock()" in wrapper
    assert "return run()" in wrapper
