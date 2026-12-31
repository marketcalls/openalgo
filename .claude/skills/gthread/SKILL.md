---
name: gthread
description: Write and review OpenAlgo server code so it is correct under eventlet (the default), gthread and the dev server, and write tests that pass on Windows, macOS and Linux CI. Use for any change to Python under blueprints/, services/, database/, utils/, restx_api/, broker/ or sandbox/ (also app.py, extensions.py, events/, subscribers/, mcp/), and for any test that starts threads, sockets, subprocesses, servers or waits on time. Also use when gthread-gates, gthread-migration, gthread-platforms, eventlet-fallback or gunicorn-boot fails in CI, or a test passes locally and fails on another OS.
---

# Server code under eventlet, gthread and the dev server

Production runs one gunicorn worker. **eventlet is the default** and every change
must leave it behaving exactly as before. **gthread is opt-in**: 64 real threads,
so two requests really do run at once and the interpreter can switch threads
between any two bytecodes. The dev server is the third runtime. CLAUDE.md
rules 7 to 10, "Runtime Constraints" and the eventlet boundary invariant hold
the reasons.

Server code in this repo is written and reviewed with this skill. Follow it
while writing, not after CI fails.

## The rules

1. **eventlet stays the default and behaviour-neutral.** A race fix (a lock, a
   compare-and-set claim, a single flight) may apply in every mode. Anything a
   trader could notice (refusing or timing out a request, capping streams,
   bounding a broker queue wait) is gated on `utils.runtime.gthread_active()`.
2. **No asyncio in request code.** eventlet cannot run `asyncio.run()` or async
   views. Async work runs on a real OS thread with its own loop.
3. **Use the shared helper for the shape**, never a hand-rolled one. The table is
   in [references/helpers.md](references/helpers.md):
   `LazyInit` for a module-level client, `KeyedLocks` for per-key work,
   `LockedTTLCache` for a read-through cache, a compare-and-set for a claim or a
   debit, `real_threading.wait_for`/`run_on_hub` across the eventlet boundary,
   `stream_registry` for long responses, `register_shutdown_hook` for anything
   that must stop, `session_cleanup` for database work off a request.
4. **A check and the write it guards sit under one lock**, or are one
   conditional `UPDATE ... WHERE` whose row count you check. The GIL does not
   make them atomic.
5. **No sleep under a lock, no long or looping sleep on a request thread.**
   Wait on something that wakes you (`wait_for(event, timeout)`,
   `stream_registry.wait_stop()`).
6. **The clock is not an identity.** Two calls can read the same
   `time.monotonic()` or `datetime.now()`: on Windows the clock moves about
   every 15.6 ms. A claim is a unique object compared with `is`; a row that must
   be unique per time gets a real unique key, not "now".

## The two gates

`scripts/gthread_check_then_act.py` (lazy-global, container, guard-augassign)
and `scripts/gthread_sleep_gate.py` (under-lock, eventlet-outside-branch, long,
loop) read the code request threads run. Each shape, with wrong and right code
from the real findings, and how to review a site honestly, is in
[references/gate-shapes.md](references/gate-shapes.md).

A failure prints why the shape is a problem, the fix, and the exact
reviewed-list line to add if the site is safe as written. Fix it first. Add the
line only with a reason a reviewer can check (the thread, the lock or the bound
that makes it safe). Never "rare", "one user" or "the GIL". Anything that gates
money, an order, a slot, a claim or a count is fixed, not reviewed. A sleep
under a lock is never benign.

Stale entries (a site that was fixed, renamed or moved) fail too: remove or move
the entry in the same change.

## Tests that pass on every runner

The full guide, with the fixtures to reuse, is
[references/portable-tests.md](references/portable-tests.md). In short:

- **Wait on a condition, never on elapsed time.** Assert *how* a wait ended
  (it saw the data, the thread finished), not that it took under N seconds.
  A deadline in a wait is only a safety net for a hang, sized for the slowest
  runner (macOS, Windows under load), never the thing under test.
- **A product deadline the test is not about is lifted out of the way.**
  `isolate()` in `test/agent_engines_harness.py` sets the engine version, status
  and model-list deadlines to `DEADLINE_NOT_UNDER_TEST_S`; a test about a
  deadline sets its own small one and uses a fake that hangs.
- **Give answers, not delays.** To test which result wins, fake the function
  that returns it; do not race a short timeout against a fake that sleeps.
- **Own everything you start, and end it before the test ends.** A thread,
  subprocess, server or stream the test starts is joined, closed or read to the
  end in the test or its fixture teardown. A thread left running acts on the
  next test's state.
- **Patch what the module under test uses, not a shared module.**
  `monkeypatch.setattr(module_under_test, "sleep", ...)`, not `time.sleep`.
- **Count only what you own.** A thread-leak check records the pools or names the
  code under test created; APScheduler and other tests start threads too.
- **Read a file another process writes as possibly cut off.** Count complete
  lines only; one process appends whole lines under a lock.
- **Sign-ins stamped with the real clock use `rollover_half_a_day_away`**, or a
  run at 21:30 UTC (03:00 IST) clears the session mid-test.
- **Ports, temp dirs and env are per test**: bind port 0, use `tmp_path`, set
  env with `monkeypatch`. No test reaches the network (agno telemetry is off for
  the session in `test/conftest.py`).

## Tests for a race land the competing writer at the write

A race lives between the last check and the write. A test that changes the
state before the check only proves that the check refuses, which is how a suite
of 150 tests on the broker-keys work missed four races. Stage it at the write:

- **Patch the function that writes** (`utils.auth_utils.upsert_auth`, a
  plugin's HTTP client) to run the competing action first and then the
  original. A test that interleaves anywhere earlier proves only the check.
- **Run a competing request in a context of its own:**
  `contextvars.Context().run(lambda: client.get(...))`. The Flask test client
  runs a request made inside a request on the outer one's app context, so the
  two share `g` and every `ContextVar`; production requests never do, and the
  inner request's teardown then undoes the outer one's state.
- **Assert what reached the transport**: the endpoint and the header, not only
  that the token and keys agree, because a coherent pair sent to the wrong
  broker's endpoint passes the weaker check.
- **Clear module-level caches between tests** (`auth_db.auth_cache` and the
  like), because a token cached by one test answers the next one's read and the
  race under test never happens.
- **Read repository files with `encoding="utf-8"`**, because the Windows CI
  runner decodes in cp1252 and the installers hold UTF-8. Mode-bit checks skip
  on Windows, which only simulates them.

New shared mutable state (a registry, a cache, a claim, a reconnect) ships such
a test, barrier-synchronised where the race needs two threads, and it fails on
the old code.

## What has failed in CI, and why

Every gthread-related CI failure GitHub still had logs for (102 failed jobs and
46 cancelled ones, 2026-09-20 to 2026-12-11) is grouped by cause in
[references/ci-failure-patterns.md](references/ci-failure-patterns.md), each
with its fix. Most were real bugs the jobs caught; the flaky ones were timing,
shared state between tests and slow process starts on macOS and Windows. Read
it when a gthread job fails before re-running anything: a flaky test is fixed,
never re-run into green.

## Before you push

Run these from the repo root, in this order. The first two are seconds.

```bash
# The gates on what you changed, plus the reviewed-list check. lint_changed
# and the pre-commit hook run exactly this on your changed Python files.
uv run python scripts/gthread_gates.py path/to/changed.py ...
uv run python scripts/lint_changed.py --base origin/main

# The gthread-platforms job's own list and options (portable files; runs on
# Windows and macOS too). --part 1/3 runs one CI part; --list prints the files.
uv run python scripts/gthread_portable.py

# The gthread-migration job's command, on Linux or WSL (most files skip on
# Windows, so a Windows run proves nothing about them). In WSL, run it in a
# copy on the Linux filesystem, not under /mnt/c.
uv sync
uv pip install "gunicorn>=25.0,<26" "eventlet==0.41.2"
.venv/bin/python -m pytest test/test_gthread_*.py -o addopts="" --timeout=120 -rs
```

`-rs` lists skips only, so no `FAILED` line is printed and a grep for failures
compares two empty lists; add `-rf` (`-rfs`) to list the failing tests by name,
or read the `____ test_name ____` headers.

Main stays green: check `gh run list --workflow CI --branch main` before
starting. A red `gthread-migration` on main is fixed first, in its own pull
request, before new work lands on top of it.

Install the hook once with `pre-commit install`; it runs the gates on staged
Python files and on edits to the reviewed lists. In CI a finding fails
`gthread-gates` (the whole tree, `scripts/gthread_gates.py --tree`) and
`backend-lint-changed` (the files the branch changes); a stale entry fails both.
No test reads the real reviewed lists, so no test job fails on either.

When a change touches files, sockets, threads, subprocesses or caches, also run
the `fd-audit` skill. Before saying a race is fixed, use the `verify` skill:
break the fix and watch the test fail.
