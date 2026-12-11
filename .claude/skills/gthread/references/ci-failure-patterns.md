# Every gthread CI failure, by cause

All gthread-related CI jobs (gthread-gates, gthread-migration, gthread-platforms
on every OS and part, eventlet-fallback, gunicorn-boot) that failed or were
cancelled between 2026-09-20 and 2026-12-11, read from their logs, including
attempts that a re-run later turned green. 102 failed jobs and 46 cancelled.

| Pattern | Jobs | Flaky or real |
| --- | ---: | --- |
| Runner or capacity (macOS had no runner, one timeout, one concurrency cancel) | 46 | neither |
| Real breakage the job caught, on a branch or main | 33 | real |
| Follows a backend-test failure (same real bug, also failing there) | 19 | real |
| Shared state between tests (test-order dependence) | 11 | flaky |
| A fixed deadline races a slow process start (Windows PowerShell, macOS) | 9 | flaky |
| Gate finding caught only in CI (4 findings, each failing two jobs) | 8 | real |
| Real race in product code (4 races) | 7 | real |
| Coarse Windows timer in product budget arithmetic | 5 | real |
| A file read while another process writes it (partial lines) | 5 | flaky |
| Elapsed-time assertion on a loaded runner | 3 | flaky |
| Wall clock: the daily session rollover | 2 | flaky |
| Port or socket reuse | 0 | |
| Windows non-blocking socket errors (`WinError 10035`) | 0 real; 1 was a test's own fake error text | |

So most red gthread jobs were right: they caught a real bug. The flaky ones
share three causes: time (a deadline or an elapsed-time assertion on a slow
runner), state one test left for the next, and partial files.

## Gate findings caught only in CI (8 jobs, 4 findings)

| Date | Site | Shape | Outcome |
| --- | --- | --- | --- |
| 2026-12-05 | `database/agent_vault.py::_folder_lock` | under-lock (`with open(LOCK_FILE)` reads as a lock) | poll moved into its own function |
| 2026-12-06 | `services/agent/live_turns.py::LiveTurn.frames_from` | loop | reviewed benign, with every bound named |
| 2026-12-08 | `services/agent/routine_trading.py::Allowance.take` | guard-augassign | compare-and-set under a real lock |
| 2026-12-11 | `blueprints/agent.py::_TurnRecorder.observe` (`self._views`) | guard-augassign | open (PR #2746) |

Each failed both `gthread-gates` and `gthread-migration`, because a test in the
migration suite scanned the tree again. Authors only learned of it from CI.

Fixed: `scripts/gthread_gates.py` runs both gates on the changed files plus the
reviewed-list check in about a second; `scripts/lint_changed.py` and the
pre-commit hook run it; a failure prints the reason, the fix and the review
line. A finding now fails `gthread-gates` and, in a changed file,
`backend-lint-changed`; the migration suite tests the rules on its own lists and
never scans the tree.
Two stale reviewed entries (groww `fix_timestamps` and `get_history`, stale since
2026-10-08) were removed, and a stale entry now fails the gates job.

## Real races in product code (7 jobs)

All fixed on main; the tests that found them stay as regression tests.

- **Sandbox order id** (`test_gthread_sandbox_fills.py`): two orders in the same
  second got the same id, `UNIQUE constraint failed`. Fixed by 103df9fbb (unique
  id) and 0e18e8a7b (margin in the order's own commit).
- **Device sign-out before the sign-in finished** (macOS,
  `test_no_env_key_reaches_a_login_logout_or_status_child`): sign-out is now
  refused until the operation is done (89afebc73).
- **A clock reading as a claim's identity** (Windows,
  `TestTheResumeClaim`): `claim_resume` compared `time.monotonic()` values, so
  two claims in one 15.6 ms tick both won and both could confirm the same pending
  `place_order`. The claim is now a unique object compared with `is` (3a2d7d845).
- **Two deliveries at one clock reading** (Windows, `TestWaitingRuns`): the
  skipped run's row hit the one-run-per-routine-time rule and was silently lost.
  Fixed by 1cb86752a; only the in-process lock guards it, which is enough for one
  gthread worker.

## Coarse Windows timer in product code (5 jobs)

`test_hooks_share_one_overall_budget` (Windows): a timed join woke a few ms
early, a sliver of the shared shutdown budget remained, and the next hook
started after the time was up. `utils/shutdown.py` now counts an overrun budget
as spent (64df9a4a8).

## Shared state between tests (11 jobs)

| Test | What leaked | Fix |
| --- | --- | --- |
| definedge and quote fan-out thread counts | counted every thread, including APScheduler's pool | 782adb740, f69900e3a, 7bdd70e87: count the pools the code built |
| tradesmart executor check | APScheduler's thread | 8c1ce004c |
| `test_gthread_review_brokers.py` hung 120 s (3 jobs) | a fake `time.sleep` patched on the shared `time` module | f34fd9006: the `module_sleep` fixture |
| `test_a_refused_start_leaves_the_running_downloads_status_alone` | the `blocking_download` fixture's thread outlived its test and released the next test's claim | this change: the fixture waits for its downloads |
| `TestCompactRoute.test_it_answers_the_stored_summary` (Windows) | an unread stream closed by garbage collection in the next test's request | 4e69e3cc6: read the stream to the end |
| lost-reply test (Windows, closed PR #2701) | a process-wide httpx patch saw agno's telemetry thread | this change: `AGNO_TELEMETRY=false` for the session; patch one instance |

Backend-only broker tests outside the gthread jobs still patch the shared
`time.sleep` through `module.time` (aliceblue, fivepaisaxts, flattrade, fyers,
groww, hdfcsky, rupeezy, tradejini). Move one to `module_sleep` when you touch it.

## A fixed deadline races a slow process start (9 jobs)

| Test | OS | Fix |
| --- | --- | --- |
| PowerShell parse probe (3 jobs) | Windows | db8dd5595: name the cmdlets' module so autoload is quick |
| `test_every_engine_is_found_versioned_and_asked_for_its_sign_in` | Windows | this change: `isolate()` lifts the 8 s version deadline and the status and model-list deadlines |
| `test_an_outdated_copy_before_a_slow_one_is_still_used` | Windows | this change: the answers are given, no clock |
| `test_a_question_typed_while_a_reply_runs_is_sent_when_it_ends` | macOS | 590e52d37: wait until the fake has read its settings |
| `TestEngineRequests.test_an_approved_order_streams_its_card_then_its_result` (3 jobs) | macOS | this change: the wait also ends when the turn ends and prints where it stopped; the cause is not in the logs yet |

## A file read while another process writes it (5 jobs)

- `test_gthread_deploy_shutdown.py` (2 jobs): the SIGKILL landed between creating
  the marker and writing it; `split()[0]` on the empty file raised `IndexError`.
  Only complete lines count now (7bdd70e87).
- Engine fakes' JSONL (Windows, 3 jobs): several processes appended, and Windows
  interleaved partial lines. Whole lines under a lock (30b5ea221).

## Elapsed-time assertions (3 jobs)

- Order-update worker lost an update to its own timeout (aab56ef9d).
- nubra depth asserted `elapsed < 0.4` against Timer threads: now the book
  arrives between reads and the test asserts the wait ended on it (this change).
- Cooperative SQLite (eventlet-fallback) asserted the whole span under 1.0 s and
  a tick count; it took 1.10 s. Now it measures the pickup after the commit and
  the longest gap between hub ticks (this change).

## The daily rollover (2 jobs)

A sign-in stamped with the real clock crossed 03:00 IST (21:30 UTC) mid-test and
was cleared. `rollover_half_a_day_away` (3f85fd4d3); `test_alerts_api.py` gets it
in this change. Modules outside the gthread jobs that still stamp the real clock
without it: `test_apikey_session_identity`, `test_auth_session_hygiene`,
`test_chart_sync_*` (3), `test_device_auth_settings`, `test_devices_api`,
`test_flattrade_issue_2386`, `test_session_heartbeat`,
`test_socketio_connect_auth`.

## Real breakage the job caught (33 jobs)

Not flaky. A fork PR's pocketful reconnect and an eventlet import outside the
runtime branch (12 jobs); a new scoped-session module not registered for the
sweep (7, one still open in PR #2724); `gunicorn-boot` Socket.IO clients not
signed in after a main change (4, 7c8b13ced); BSD `sed -i` on macOS (2); a flat
`RLIMIT_NPROC` that counts every process of the macOS user (1); `ci.yml` changes
caught by `test_gthread_deploy_ci.py` (2); a first import stalling the eventlet
hub (1); a Windows tiktoken download and open pipes (1); three branch bugs in
`test_gthread_foundation_db.py`, `test_gthread_review_hosts.py` and
`test_gthread_rest_broker_busy.py`.

## Follows a backend-test failure (19 jobs)

The same branch bug failed `backend-test` too (evals, connectors OAuth,
ChildWorld). Fix the backend failure; the gthread jobs follow.

## Runner or capacity (46 cancelled jobs)

44 `gthread-platforms (macos-latest)` jobs were cancelled before any step
because no macOS runner was found; `ci-runner-retry.yml` re-runs those. One
macOS job hit the 30 minute timeout before the platform jobs were split into
three parts; one migration job was cancelled by a newer push.

## When a gthread job fails

1. Read the failure: the test, the assertion, the OS. Find it in this file.
2. A gate finding: run `scripts/gthread_gates.py` on the file and follow its
   advice. Never add a review line to make CI green.
3. A test that passes on re-run is still a bug. Find which pattern it is and fix
   the wait, the isolation or the deadline; never just raise a timeout or add a
   retry.
4. A real race: fix it with the shared helpers and a test that lands the
   competing writer at the write (CLAUDE.md, "Tests for a race").
