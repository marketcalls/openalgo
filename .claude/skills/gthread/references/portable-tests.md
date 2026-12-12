# Tests that pass on Windows, macOS and Linux

The `gthread-platforms` jobs run the portable test files on `windows-latest`,
`macos-latest` and `ubuntu-24.04-arm`, three parts each; `gthread-migration`
runs every `test/test_gthread_*.py` on Linux under a real gunicorn;
`eventlet-fallback` runs the eventlet cases. A test that passes on a fast idle
laptop can fail on each of them for a different reason. Run the platform list
locally with `uv run python scripts/gthread_portable.py` (it reads the job's own
file list and options from `.github/workflows/ci.yml`).

## What is different on each runner

- **Windows**: the clock moves about every 15.6 ms, so two calls can read the same
  `time.monotonic()`, and a timed `join` or `wait` can wake a few ms early.
  Starting a fake CLI goes through PowerShell and then Python, which a loaded
  runner has taken more than 8 s to do. Several processes appending to one
  file can interleave partial lines. Sockets with a timeout are non-blocking
  underneath, so a socket shared across threads can surface `WinError 10035`.
- **macOS**: process start is slow and the runner is often the slowest of the
  three. The process limit (`RLIMIT_NPROC`) counts every process of the user,
  not the process tree. BSD `sed -i` needs a suffix argument.
- **Linux arm64**: eventlet is installed, so the default-worker cases run.
- **All**: one interpreter runs the whole part, so a thread, patch or stream one
  test leaves behind acts on the next. APScheduler starts an unnamed pool when
  `blueprints.python_strategy` is imported.

## Wait on a condition, never on elapsed time

Wrong: the book arrives from `threading.Timer` threads and the test asserts the
wait was short. On a loaded runner the timers fire late and the test fails
though the code is right (2026-12-07, `test_gthread_feed_waits_return_early.py`).

```python
socket = _NubraSocket(delay=0.05)            # Timer threads deliver the packets
depth, elapsed = timed(lambda: broker._get_depth_via_websocket(...))
assert elapsed < 0.4
```

Right: deliver the data between reads, and assert how the wait ended.

```python
socket = _NubraBookOnReads([None, _nubra_book(), {**_nubra_book(), "oi": 4500}])
ended = _record_waits(monkeypatch)           # wraps nubra._wait_for_feed
depth = broker._get_depth_via_websocket("NIFTY26SEP25000CE", "NFO")
assert ended == [True], "the wait ran out instead of ending on the complete book"
```

When a test must measure time (a hub that keeps ticking, a lock picked up
promptly), measure the interval that matters, not the whole span. The
cooperative SQLite test measured the holder's sleep plus the pickup and failed
at 1.10 s; it now measures from the holder's commit to the waiter's lock, and
the longest gap between hub ticks instead of a tick count.

A wait helper (`wait_until(predicate, timeout)` in
`test/agent_engines_harness.py` and several test modules) polls a condition.
Its timeout is a safety net for a hang. When it can also end because the thing
it waits for died, wait on that too, and fail with what you know:

```python
wait_until(lambda: approvals.pending() or not thread.is_alive(), timeout)
```

`_waiting_request` in `test_agent_engines_confinement.py` then prints the turn's
own result if it ended, or its stack (`sys._current_frames()`) if it is stuck,
so the next failure names the frame.

## Product deadlines a test is not about

A product timeout (an 8 s version probe, a status check) is right for a trader
and wrong for a CI runner that is starting a fake through PowerShell. If the
test is not about that deadline, lift it:

```python
monkeypatch.setattr(discovery, "VERSION_TIMEOUT_S", DEADLINE_NOT_UNDER_TEST_S)
```

`isolate()` in `test/agent_engines_harness.py` does this for the engine version,
status and model-list deadlines. A test about a deadline sets its own small one
after `isolate()` and uses a fake that hangs (`version_mode="slow"`), so the
deadline is the only way the call can end.

## Give answers, not delays

To test which of two results wins, fake the function that produces them.

Wrong (raced a 5 s deadline against a fake that sleeps 20 s; flaky on Windows):

```python
slow = claude_at(tmp_path / "slow", "2.1.300", version_mode="slow", sleep="20")
monkeypatch.setattr(discovery, "VERSION_TIMEOUT_S", 5.0)
```

Right:

```python
answers = {
    norm(old): discovery.VersionCheck("ok", version="1.0.62"),
    norm(slow): discovery.VersionCheck("timeout", reason="took longer than allowed"),
}
monkeypatch.setattr(discovery, "probe_version", lambda spec, argv, *, env, cwd, path: answers[norm(path)])
```

## Own everything you start

A fixture that starts a thread waits for it in teardown. The
`blocking_download` fixture in `test_gthread_foundation_db.py` released its fake
download and returned; the download thread then released its claim from the
*next* test's set, and that test's second start went through. Now:

```python
yield types.SimpleNamespace(started=started, release=release, runs=runs)
release.set()
for broker in set(runs):
    assert _wait_until_idle(broker), f"the fake {broker} download outlived its test"
```

The same goes for:

- **Streams**: read a streaming response to the end or close it. An unread
  generator closed by garbage collection inside the next test's request popped
  the wrong Flask request context.
- **Subprocesses**: `communicate()` or `wait()` with a timeout, then kill; close
  every pipe.
- **Servers and sockets**: bind port 0 and read the port back; close in
  `finally`. Never a fixed port.
- **Settings a child reads once at start**: wait until the child has read them
  (it prints or does something observable) before changing them.

## Patch narrowly

- `module_sleep(module, fake)` in `test/conftest.py` fakes `time.sleep` for one
  module. Patching `time.sleep` itself made an unrelated test sleep for real
  and hang past `--timeout=120`.
- A patch on a shared class (`httpx.HTTPTransport.handle_request`) sees every
  thread's requests, including background threads other tests left. Patch the
  one instance, and pass every other caller to the original.
- Background network: agno telemetry is off for the whole session
  (`AGNO_TELEMETRY=false` in `test/conftest.py`); no test reaches the internet.

## Count only what you own

A thread-leak check records the pools the code under test built, or matches a
`thread_name_prefix` only that code uses. Counting every
`ThreadPoolExecutor-` thread, or every thread in the interpreter, fails when
APScheduler or another test starts one.

## Files another process writes

A marker, pid or log file can exist and be empty or end mid-line (a SIGKILL
between create and write; two processes appending on Windows). Count complete
lines only, treat an empty file as "not reached", and have one writer append
whole lines under a lock.

## Clocks and the daily rollover

- A sign-in stamped with the real clock is cleared at the daily rollover (03:00
  IST, 21:30 UTC). Use the `rollover_half_a_day_away` fixture
  (`pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")`), or
  freeze `utils.session`'s clock as `test_websocket_session_expiry.py` does.
- Never test uniqueness or ordering with two `now()` readings: on Windows they
  can be equal.

## Running the suites locally

```bash
uv run python scripts/gthread_portable.py              # the platform jobs' list
uv run python scripts/gthread_portable.py --part 2/3   # one CI part
uv run python scripts/gthread_portable.py -- -k nubra  # more pytest arguments after --
```

The full `test/test_gthread_*.py` suite needs Linux or WSL (see SKILL.md). Run
one pytest process at a time: several at once make every timing test slower and
share the test databases.
