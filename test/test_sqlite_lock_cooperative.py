"""Waiting for the SQLite write lock must not freeze the worker.

``PRAGMA busy_timeout`` is served inside SQLite by C code that sleeps without
handing control back to eventlet. Under gunicorn+eventlet a greenlet waiting
that way freezes the entire worker, and because the greenlet holding the write
lock then cannot be scheduled to commit, the wait can only ever end in
"database is locked". A holder that needs the lock for half a second produces a
fifteen second failure, and every other request on the worker is stopped for
the duration.

So the in-SQLite wait is short and the real waiting happens in Python, with a
sleep between attempts that eventlet turns into a yield.

`test_a_blocked_write_still_gives_up_eventually` is the one that keeps this
honest: the budget has to stay real, or this file would pass just as well with
the retry loop spinning forever.

Each case runs in a subprocess, because ``eventlet.monkey_patch()`` is global
and cannot be undone.
"""

import subprocess
import sys
import textwrap

import pytest

pytest.importorskip(
    "eventlet",
    reason="eventlet is installed by the production installer, not by pyproject",
)

PREAMBLE = '''
import eventlet
eventlet.monkey_patch()

import os, sqlite3, sys, tempfile, time

sys.path.insert(0, os.getcwd())
import database          # installs the cooperative connection factory
from database import BUSY_TIMEOUT_MS, LOCK_RETRY_BUDGET_S

DB = os.path.join(tempfile.mkdtemp(), "t.db")
_s = sqlite3.connect(DB)
_s.execute("PRAGMA journal_mode=WAL")
_s.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)")
_s.commit()
_s.close()

ticks = []
committed = []

def _beat():
    while True:
        ticks.append(time.monotonic())
        eventlet.sleep(0.02)

def connect():
    c = sqlite3.connect(DB)
    c.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
    return c

def hold_then_commit(seconds):
    """Take the write lock, yield once, commit. What any handler does."""
    c = connect()
    c.execute("BEGIN IMMEDIATE")
    c.execute("INSERT INTO t (v) VALUES ('holder')")
    eventlet.sleep(seconds)
    c.commit()
    committed.append(time.monotonic())
    c.close()

def write_while_locked(hold_s):
    """Returns (outcome, seconds, pickup, longest_freeze) for a write made while locked.

    pickup is how long after the holder's commit the waiter had the lock (None
    if it never did); longest_freeze is the longest the hub went without a tick
    while the waiter waited.
    """
    del ticks[:], committed[:]
    beat = eventlet.spawn(_beat)
    holder = eventlet.spawn(hold_then_commit, hold_s)
    eventlet.sleep(0.1)
    t0 = time.monotonic()
    acquired = None
    c = connect()
    try:
        c.execute("BEGIN IMMEDIATE")
        acquired = time.monotonic()
        c.execute("INSERT INTO t (v) VALUES ('waiter')")
        c.commit()
        outcome = "ok"
    except sqlite3.OperationalError as exc:
        outcome = str(exc)
    finally:
        c.close()
    end = time.monotonic()
    beats = [t0, *(t for t in ticks if t0 < t < end), end]
    longest_freeze = max(b - a for a, b in zip(beats, beats[1:]))
    holder.wait()
    beat.kill()
    pickup = acquired - committed[0] if acquired is not None and committed else None
    return outcome, end - t0, pickup, longest_freeze
'''


def run(body: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-c", PREAMBLE + textwrap.dedent(body)],
        capture_output=True,
        text=True,
        timeout=180,
    )


def test_the_in_sqlite_wait_is_short():
    """The C-level wait is the one that cannot be interrupted, so it bounds how
    long a single attempt can freeze the hub."""
    result = run(
        """
        assert BUSY_TIMEOUT_MS <= 500, (
            f"busy_timeout is {BUSY_TIMEOUT_MS}ms; that is how long one attempt "
            f"can freeze every other request on the worker"
        )
        assert LOCK_RETRY_BUDGET_S >= 10, (
            "the total budget shrank; a write that legitimately has to queue "
            "will now fail where it used to succeed"
        )
        print("OK")
        """
    )
    assert "OK" in result.stdout, result.stderr


def test_a_write_blocked_by_a_yielding_holder_succeeds_and_keeps_the_hub_alive():
    result = run(
        """
        HOLD = 0.5
        outcome, took, pickup, longest_freeze = write_while_locked(HOLD)

        assert outcome == "ok", f"blocked write failed: {outcome}"
        assert pickup < 0.5, (
            f"had the lock {pickup:.2f}s after the holder committed; it is not "
            f"picking the lock up promptly"
        )
        assert longest_freeze < 0.5, (
            f"the hub went {longest_freeze:.2f}s without a tick during a "
            f"{took:.2f}s wait: the worker was frozen, which is the defect this guards"
        )
        print("OK")
        """
    )
    assert "OK" in result.stdout, result.stderr


def test_a_blocked_write_still_gives_up_eventually():
    """The budget must stay finite, or a stuck holder hangs the caller forever
    instead of surfacing an error."""
    result = run(
        """
        import database

        database.LOCK_RETRY_BUDGET_S = 0.5
        outcome, took, _, _ = write_while_locked(30.0)

        assert "locked" in outcome.lower(), f"expected a lock error, got {outcome}"
        assert took < 5, f"gave up only after {took:.2f}s"
        print("OK")
        """
    )
    assert "OK" in result.stdout, result.stderr


def test_an_error_that_is_not_a_lock_is_raised_at_once():
    """Retrying a genuine failure would turn a fast error into a slow one."""
    result = run(
        """
        c = connect()
        t0 = time.monotonic()
        try:
            c.execute("SELECT * FROM no_such_table")
            raise AssertionError("expected an error")
        except sqlite3.OperationalError as exc:
            assert "no such table" in str(exc), exc
        took = time.monotonic() - t0
        assert took < 0.5, f"a non-lock error took {took:.2f}s; it was retried"
        c.close()
        print("OK")
        """
    )
    assert "OK" in result.stdout, result.stderr


def test_a_scheduler_keeps_firing_while_the_lock_outlasts_the_budget():
    """The budget running out used to end the Flow scheduler for good.

    A write that gives up is right for a request, which can report it. The
    scheduler's own write, saving a job's next run time, has nobody to report
    to: the error left APScheduler's loop, its green thread ended, and no
    scheduled workflow ran again until the application was restarted (issues
    #2355 and #2326). Here a handler keeps the write lock well past the budget,
    across several fire times of a one-second job. The job has to go on running
    while the lock is held, the hub has to keep running, and the row has to be
    written once the lock goes. See utils/resilient_scheduler.py.

    The lock is held for six seconds and two runs are asked for in five. That
    is deliberately loose: the second run is due after 1.5 seconds, and a
    tighter window failed about one time in twenty on a loaded machine, when
    the whole process was not scheduled for a second, without anything being
    wrong.
    """
    result = run(
        """
        from datetime import datetime, timedelta

        from apscheduler.triggers.interval import IntervalTrigger

        import database
        from database.apscheduler_jobstore_db import ensure_jobstore_table
        from database.engine_factory import create_db_engine
        from utils.resilient_scheduler import (
            LockTolerantJobStore,
            ResilientBackgroundScheduler,
        )

        database.LOCK_RETRY_BUDGET_S = 0.3
        url = "sqlite:///" + DB
        ensure_jobstore_table("jobs", database_url=url)
        store = LockTolerantJobStore(engine=create_db_engine(url), tablename="jobs")
        sched = ResilientBackgroundScheduler(
            jobstores={"default": store},
            job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 60},
        )
        sched.start()

        runs = []

        def job():
            runs.append(time.monotonic())

        def wait_for(condition, timeout):
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline and not condition():
                eventlet.sleep(0.05)
            return condition()

        HOLD = 6.0
        # The job goes in first: adding one is a caller's write, and that is
        # still refused while the database is locked.
        first = datetime.now().astimezone() + timedelta(seconds=0.5)
        sched.add_job(job, IntervalTrigger(seconds=1, start_date=first), id="tick")
        del ticks[:]
        beat = eventlet.spawn(_beat)
        holder = eventlet.spawn(hold_then_commit, HOLD)
        eventlet.sleep(0.1)
        t0, wall0 = time.monotonic(), time.time()

        assert wait_for(lambda: len(runs) >= 2, HOLD - 1.0), (
            f"{len(runs)} run(s) while the database was locked: the scheduler stopped. "
            f"Runs at {[round(r - t0, 2) for r in runs]}s, first due at "
            f"{first.timestamp() - wall0:.2f}s, held {list(store._held)}, "
            f"loop alive {sched.loop_alive()}"
        )
        took, during = time.monotonic() - t0, len(ticks)
        assert took < HOLD, f"the second run came only after the lock went ({took:.2f}s)"
        assert "tick" in store._held, "the refused save was not kept"
        assert sched.loop_alive(), "the scheduler's thread ended"
        assert during > took / 0.02 / 3, (
            f"only {during} hub ticks in {took:.2f}s: the worker was frozen"
        )

        holder.wait()
        assert wait_for(lambda: not store._held, 5), "the schedule was never saved"
        before = len(runs)
        assert wait_for(lambda: len(runs) >= before + 2, 5), "runs stopped after the lock went"
        due = int((datetime.now().astimezone() - first).total_seconds()) + 1
        assert len(runs) <= due, f"{len(runs)} runs for {due} ticks: a tick was run twice"

        beat.kill()
        sched.shutdown(wait=False)
        print("OK")
        """
    )
    assert "OK" in result.stdout, result.stderr
