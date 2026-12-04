"""Engine discovery must never stop the eventlet hub, however slowly a CLI answers.

A version or status probe is a child process waited on with the unpatched
``subprocess``; that wait blocks its OS thread. Production runs one eventlet
worker, so a probe waited on from a greenlet freezes every request until the
CLI answers (8 s at worst per probe, several probes per refresh). Discovery
therefore probes only on the ``engine-probe`` real thread, and request code
only reads the cached snapshot or waits with ``real_threading.wait_for``. An
engine turn's CLI is likewise spawned, written to and read on the turn's own
``engine-<kind>-in`` and ``-out`` real threads, and its stream greenlet only
drains a real queue.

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
        OA_TEST_ROOT=str(engines.root),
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


def test_children_are_started_and_read_with_the_unpatched_modules(engines):
    """eventlet patches ``subprocess`` and ``os`` in place: a child started with
    the patched module gets green pipes, and the patched ``os.read`` waits on the
    calling thread's own hub. Every engine child is started and read with the
    unpatched modules instead, so its pipes are plain files on the real thread."""
    result = run_case(
        engines,
        """
        import io
        import subprocess

        from services.agent.engines import device_login

        assert os.read.__module__ == "eventlet.green.os", "eventlet no longer patches os.read"
        green = subprocess.Popen([sys.executable, "-c", "pass"], stdout=subprocess.PIPE)
        # eventlet 0.41.2 green Popen wraps pipes only off Windows
        # (eventlet/green/subprocess.py, "if not mswindows").
        if sys.platform != "win32":
            assert type(green.stdout).__name__ == "GreenFileIO", type(green.stdout)
        green.wait()
        green.stdout.close()

        assert procs._subprocess.Popen is not subprocess.Popen
        assert procs._subprocess.Popen.__module__ == "subprocess"
        assert procs._os.read is not os.read and procs._os.read.__module__ == os.name
        assert device_login.procs.PipeReader is procs.PipeReader

        cwd, tmp = procs.probe_dirs()
        env = procs.child_env(None, "path_probe", search_path="", tmp_dir=tmp)
        proc = procs.spawn(
            [sys.executable, "-c", "print('ready', flush=True)"],
            env=env,
            cwd=cwd,
            purpose="path_probe",
        )
        assert type(proc.stdout) is io.BufferedReader, type(proc.stdout)
        assert type(proc.stdout.raw) is io.FileIO, type(proc.stdout.raw)
        assert procs.wait_exit(proc, 30)
        procs.close_pipes(proc)

        out = procs.run_probe(
            [sys.executable, "-c", "print('answer')"],
            env=env,
            cwd=cwd,
            timeout=30,
            purpose="path_probe",
        )
        assert out.stdout.strip() == "answer" and out.returncode == 0, out
        print("OK")
        """,
    )
    assert_ok(result)


def test_a_flooding_probe_on_the_probe_thread_leaves_the_hub_ticking(engines):
    """A child that writes without end is read on the ``engine-probe`` thread and
    stopped at the cap, while every greenlet keeps running."""
    result = run_case(
        engines,
        """
        g, ticks = hub_ticker()
        eventlet.sleep(0.1)
        flood = "import sys\\nwhile True:\\n    sys.stdout.write('z' * 65536)\\n"

        def job():
            cwd, tmp = procs.probe_dirs()
            env = procs.child_env(None, "path_probe", search_path="", tmp_dir=tmp)
            return procs.run_probe(
                [sys.executable, "-c", flood],
                env=env,
                cwd=cwd,
                timeout=30,
                purpose="path_probe",
                capture=procs.ProbeCapture(cap=4096),
            )

        start = time.monotonic()
        out = procs.probe_worker.call(job, timeout=60)
        end = time.monotonic()
        g.kill()

        assert out.truncated and not out.timed_out, out
        assert len(out.stdout) == 4096
        gap = longest_gap(ticks, start, end)
        assert gap < 0.5, f"the hub stalled for {gap:.2f}s while the flood was read"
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


def test_a_device_sign_in_from_a_request_leaves_the_hub_ticking(engines):
    """``start`` returns at once; the status check, the login child and its
    output are all on the ``engine-login-codex`` real thread, and the sign-out
    the request then waits for is polled, never blocked on."""
    set_knobs(engines.home, "codex", status="out", login="approve")
    approve = engines.home / ".oa-fake" / "codex-approve"
    result = run_case(
        engines,
        f"""
        from services.agent.engines import device_login

        discovery.request_refresh()
        while discovery.engine_rows()["refreshing"]:
            eventlet.sleep(0.05)

        g, ticks = hub_ticker()
        eventlet.sleep(0.1)

        start = time.monotonic()
        first = device_login.start("codex")
        returned = time.monotonic() - start
        assert first.state == "starting", first
        assert returned < 0.5, returned

        while device_login.status("codex").state == "starting":
            assert time.monotonic() - start < 60, "no code arrived"
            eventlet.sleep(0.05)
        shown = device_login.status("codex")
        assert shown.state == "pending" and shown.user_code == "0CSG-0IXIM", shown
        Path({str(approve)!r}).write_text("approved")
        while device_login.status("codex").live:
            assert time.monotonic() - start < 60, "the sign-in never finished"
            eventlet.sleep(0.05)
        assert device_login.status("codex").state == "signed_in", device_login.status("codex")

        signed_out = device_login.sign_out("codex")
        end = time.monotonic()
        g.kill()

        assert signed_out.ok, signed_out
        gap = longest_gap(ticks, start, end)
        assert gap < 0.5, f"the hub stalled for {{gap:.2f}}s during the sign-in"
        print("OK")
        """,
    )
    assert_ok(result)


def test_cancelling_a_device_sign_in_from_a_request_leaves_the_hub_ticking(engines):
    """The tree kill runs on the login thread; the request only polls for it."""
    set_knobs(engines.home, "codex", status="out", login="never-finishes")
    result = run_case(
        engines,
        """
        from services.agent.engines import device_login

        discovery.request_refresh()
        while discovery.engine_rows()["refreshing"]:
            eventlet.sleep(0.05)

        device_login.start("codex")
        began = time.monotonic()
        while device_login.status("codex").state != "pending":
            assert time.monotonic() - began < 60, "no code arrived"
            eventlet.sleep(0.05)

        g, ticks = hub_ticker()
        eventlet.sleep(0.1)
        start = time.monotonic()
        cancelled = device_login.cancel("codex")
        end = time.monotonic()
        g.kill()

        assert cancelled.state == "cancelled", cancelled
        proc = device_login._sign_ins["codex"].proc
        assert proc.returncode is not None, "the login process is still running"
        gap = longest_gap(ticks, start, end)
        assert gap < 0.5, f"the hub stalled for {gap:.2f}s while the sign-in was cancelled"
        print("OK")
        """,
    )
    assert_ok(result)


def test_listing_codex_models_on_the_probe_thread_leaves_the_hub_ticking(engines):
    """Codex's models come from its app-server, written to and read on the
    ``engine-probe`` thread; neither a normal listing nor one that never answers
    stops a greenlet."""
    result = run_case(
        engines,
        """
        import json

        from services.agent.engines import models

        def refreshed():
            discovery.request_refresh()
            while discovery.engine_rows()["refreshing"]:
                eventlet.sleep(0.05)
            return {row["kind"]: row for row in discovery.engine_rows()["engines"]}

        g, ticks = hub_ticker()
        eventlet.sleep(0.1)
        start = time.monotonic()
        rows = refreshed()
        listed = rows["codex"]["models"]
        assert listed["source"] == "cli", listed
        assert [m["id"] for m in listed["options"]] == ["gpt-6-luna", "gpt-5.6-luna"], listed

        knobs = Path(os.environ["HOME"]) / ".oa-fake" / "codex.json"
        knobs.write_text(json.dumps({"models": "hang"}), encoding="utf-8")
        models.MODELS_TIMEOUT_S = 2.0
        rows = refreshed()
        end = time.monotonic()
        g.kill()

        stopped = rows["codex"]["models"]
        assert stopped["source"] is None and "took longer" in stopped["note"], stopped
        gap = longest_gap(ticks, start, end)
        assert gap < 0.5, f"the hub stalled for {gap:.2f}s while Codex listed its models"
        print("OK")
        """,
    )
    assert_ok(result)


TURN_PREAMBLE = """
from services.agent import stream as agent_stream
from services.agent.engines import run as engine_run
from services.agent.engines.turn import TurnRequest

stop_at = os.path.normcase(os.environ["OA_TEST_ROOT"])


def walk(folder):
    for candidate in (folder, *folder.parents):
        yield candidate
        if os.path.normcase(str(candidate)) == stop_at:
            return


procs._ancestor_dirs = walk

discovery.request_refresh()
while discovery.engine_rows()["refreshing"]:
    eventlet.sleep(0.05)


def claim():
    return engine_run.claim_turn(
        TurnRequest(engine_kind="claude_code", conversation_id=1, message="hi", system_prompt="S")
    )
"""


def run_turn_case(engines, body: str) -> subprocess.CompletedProcess:
    return run_case(engines, TURN_PREAMBLE + textwrap.dedent(body))


def test_an_engine_turn_of_2000_deltas_streams_while_the_hub_ticks(engines):
    """The CLI is spawned, written to and read on the turn's own real threads;
    the greenlet only drains the queue, yielding every 64 frames."""
    set_knobs(engines.home, "claude", turn="stream", deltas=2000)
    result = run_turn_case(
        engines,
        """
        g, ticks = hub_ticker()
        eventlet.sleep(0.1)

        start = time.monotonic()
        run = claim()
        chunks = list(agent_stream.stream_engine_turn(run))
        end = time.monotonic()
        g.kill()

        text = "".join(chunks)
        assert text.count('"type":"token"') == 2000, text[-2000:]
        assert '"type":"done","reason":"stop"' in text, text[-2000:]
        assert run.released.is_set()
        gap = longest_gap(ticks, start, end)
        assert gap < 0.5, f"the hub stalled for {gap:.2f}s while the turn streamed"
        print("OK")
        """,
    )
    assert_ok(result)


def test_stopping_an_engine_turn_from_a_greenlet_leaves_the_hub_ticking(engines):
    """Stop only sets a real Event; the tree kill and the reap run on the
    turn's ``-out`` thread."""
    set_knobs(engines.home, "claude", turn="hang")
    result = run_turn_case(
        engines,
        """
        run = claim()
        chunks = []

        def drain():
            for chunk in agent_stream.stream_engine_turn(run):
                chunks.append(chunk)

        reader = eventlet.spawn(drain)
        began = time.monotonic()
        while '"type":"token"' not in "".join(chunks):
            assert time.monotonic() - began < 60, "the turn never answered"
            eventlet.sleep(0.05)

        g, ticks = hub_ticker()
        eventlet.sleep(0.1)
        start = time.monotonic()
        assert engine_run.cancel_run(run.run_id)
        reader.wait()
        end = time.monotonic()
        g.kill()

        assert '"type":"done","reason":"cancelled"' in "".join(chunks), chunks[-3:]
        assert run.released.is_set()
        gap = longest_gap(ticks, start, end)
        assert gap < 0.5, f"the hub stalled for {gap:.2f}s while the turn was stopped"
        print("OK")
        """,
    )
    assert_ok(result)
