# Deep audit of this fork, and the fix plan

Date: 2026-12-08
Scope: the working tree at `C:\Users\himan\OneDrive\Documents\Projects\OpenAlgo`, version
2.0.3.3, 260 commits behind `origin/main` (2.0.4.1), with the uncommitted Nifty Two
Options feature.

Method: read the code, ran the custom test suites, reproduced the runtime failures found
in `log/errors.jsonl`, and checked each claim against the repository's own invariants in
`CLAUDE.md`. Nothing here is a guess; where a probe did not reproduce a hazard, the
finding says so.

Test baseline at the time of this audit:

- `test/test_nifty_options_api.py`, `test/test_nifty_options_runner.py`,
  `test/test_seconds_recorder_and_aggregation.py`: 15 passed.
- Frontend `backtestStress`, `backtestSweep`, `backtestMetrics`, `homework/parser`:
  30 passed, 8 failed in `BacktestResultTabs.test.tsx` (see F14, an environment fault,
  not a product fault).
- `ruff` on all custom modules: one `E741` in `blueprints/homework.py:568`.

---

## P0 - money at risk in live trading

### F1. An order that is sent but whose fill is not confirmed is forgotten

`openscript_host/nifty_options_runner.py:289` (`_wait_order_fill`) polls `orderstatus`
for 20 seconds and returns `False` on timeout. Both callers treat that as "nothing
happened":

- entry (`:454`): returns `False` before writing `active_leg`, so an accepted BUY that
  fills after the poll window leaves a real long option position that the runner does not
  know exists. Nothing manages it: no stop, no target, no EOD square-off.
- exit (`:347`): returns `False` while keeping `active_leg`, so a SELL that did fill is
  retried on the next risk tick. The retry sells again and opens a short.

A status poll can time out for reasons that have nothing to do with the order - broker
rate limiting, a slow `orderstatus`, a disconnected session. Market orders fill in
milliseconds, so the window is short but the consequence is unbounded.

This is the exact failure `CLAUDE.md` names: *"a stop whose exit orders were refused must
leave the run open and managed"*. Here the run reports failure and keeps no record.

Fix:

- Model the in-between state explicitly: `pending_entry` and `pending_exit`, each holding
  the order id, the symbol, the quantity and the intent.
- Resolve a pending order on every loop tick before doing anything else: `orderstatus`
  until `complete` / `rejected` / `cancelled`, and `positionbook` as the authority when
  the order status cannot be read. A filled entry becomes `active_leg`; a filled exit
  clears it; a rejected one releases it.
- Never write `last_signal` or advance `prev_stance` while an order is unresolved.
- Add a test that patches `orderstatus` to raise for the whole window and asserts the leg
  is still managed afterwards (`test/test_nifty_options_runner.py` has the harness).

### F2. A square-off against an unknown leg reports success

`exit_active_leg` (`:340`) returns `True` immediately when `active_leg` is empty. The EOD
path (`:521`) then stamps `eod_squared_off_date`, so the trader sees "squared off" while a
broker position created by F1 is still open, and no further attempt is made that day.

Fix: before stamping the day, reconcile `positionbook` for any NIFTY option quantity with
this run's strategy tag. Adopt it as `active_leg` (with the broker's average price) and
exit it, or refuse to stamp and say why.

### F3. Flipping the platform to Analyze mid-run sends the exits to the sandbox

The runner reaches the platform through the Python SDK, whose `placeorder` has no
`force_live` (`services/place_order_service.py:128` is the only place the flag exists, and
no REST schema carries it). So when the operator switches to Analyze while a live leg is
open, the next SELL is executed in `sandbox.db`, reports success, and the real position is
left unmanaged. `_check_mode` (`:311`) only learns the mode *from the order response*,
after the fact.

Fix, in order of preference:

1. Give the v1 order API a `force_live` field bound to the run's own recorded mode, and
   have the runner send it (the strategy module already does this internally).
2. Until then, the runner must read the platform mode at start and refuse to run if it
   does not match the mode the trader asked for, and must check the mode before *sending*
   an exit rather than after.
3. The UI must stop the runner when the mode is switched, and say that a live leg is open.

### F4. Sub-minute intervals execute one-minute bars, and the feed is never read

- `fetch_history_candles` (`:582`) requests `1m` whenever the configured interval ends in
  `s`, so with `interval="5s"` every bar handed to the engine is a 1-minute bar.
- `LiveBars` is built and started at `:627`, and `feed.closed()` is never called. The
  comment at `:685` says "closed bars from LiveBars or history"; the code reads history
  only, every `poll_seconds` (2 s in the saved config).

Consequences: a 5-second strategy actually trades 1-minute bars, its indicator windows are
counted in the wrong units, and the broker's history endpoint is polled about 30 times a
minute forever (2 days of bars each time), which is also a rate-limit and latency problem.
Everything `openscript_host/live_bars.py` was written for - a bar closed on the feed
instead of 30 s late on history - is discarded.

Fix:

- Drain `feed.closed(now_ms)` each tick and step the engine on those bars.
- Use history only to warm up, at the *same* interval the run trades. If Historify holds
  no 5 s data for NIFTY, either refuse sub-minute intervals with a sentence that says so,
  or warm up on 1 m bars and mark them as warmup so indicator state is not mixed.
- Poll history on a slow cadence (30-60 s) for gap repair only.

### F5. A failed signal exit is never retried

In `main` (`:685-695`) `prev_stance = new_stance` is assigned regardless of what
`handle_stance_transition` did. If `exit_active_leg("SIGNAL_CLOSE")` fails (order rejected,
timeout, mode change), the engine state has already moved to flat and the signal path will
never ask again. With `option_sl_pct` null, as in the saved config, the only remaining
backstop is EOD.

Fix: advance `prev_stance` only after the exit is confirmed, or keep the exit as pending
(F1) and retry it every tick until it resolves.

### F6. Risk rules are reimplemented outside `services/risk/`

`check_risk_and_eod` (`:515`) implements stop loss, target, trailing stop and daily max
loss inline, in percent, against `highest_ltp`. `CLAUDE.md` is explicit: *"Adding a rule
means changing the core, not adding a second evaluator beside it"*, and
`test/risk/vectors.json` is the contract between the Python core and
`frontend/src/hooks/useTrailingSL.ts`.

The practical cost: this evaluator has no vector coverage, its trailing stop is a
percentage retracement rather than the core's step, and a fix to the core never reaches
this run.

Fix: map the option leg onto `PositionRisk`, call the core, and write the decision back -
`services/strategy_module/risk_adapter.py` is the pattern to copy.

### F7. The backtest cannot run a parameterised strategy at all (reproduced)

The compiled program stores an input default as a tagged pair:

```json
{"key": "useZones", "kind": "bool", "default": ["b", true], ...}
```

`list_oscript_strategies` (`services/nifty_options_service.py:118`) serves `inputs`
verbatim. `NiftyOptions.tsx` tests `typeof inp.default === 'boolean'` and `inp.type`, so a
tagged pair fails both tests, renders as a text box showing `b,false`, and that string is
saved into `script_inputs`. The engine refuses it:

```
$ python -c "OpenScriptSignalEngine('WaveTrend_2-MAFilter.oscript', {'useZones': 'b,false'}, '5m')"
OpenScript load diagnostic OS6019
```

This is the error in `log/errors.jsonl` at 2026-12-08 22:15:06, and the saved
`strategies/nifty_options_config.json` still contains
`"useZones": "b,false", "useMaFilter": "b,false"`. A numerical input typed into the same
box is saved as a string, which is refused the same way.

Fix, all three layers:

1. Normalise in `list_oscript_strategies`: unwrap `["b", true]` / `["n", 100]` to
   `default`, expose `type: "bool" | "number" | "string"`, and drop the slot.
2. `NiftyOptions.tsx` uses `kind`/`type` rather than the runtime type of the default, and
   never stringifies an array.
3. `validate_config` checks `script_inputs` against the compiled program's declarations
   (type and min/max) and refuses at save time with a sentence naming the field, instead of
   accepting a config that can never start.

---

## P1 - reliability, resource handling, architecture

### F8. No single-instance guard; a crashed server leaves the runner trading

`_PROCESS` (`services/nifty_options_service.py:49` area) lives in memory only, and the
child is started with `CREATE_NEW_PROCESS_GROUP` on Windows, so it survives its parent. A
hard crash or a `Ctrl+C` on the dev server leaves a runner placing orders while
`/api/status` says "not running" and the Start button spawns a second one.

Fix: a pid file plus an OS-level exclusive lock (`msvcrt.locking` on Windows, `fcntl.flock`
elsewhere) claimed by the runner and probed by `start`; on boot, adopt the pid if it is
alive and refuse to start a second. `utils/shutdown.py` already gives you the graceful
path.

### F9. The backtest blocks the request and can be started twice

`run_backtest` (`services/nifty_options_backtest.py:51`) runs inline in the Flask request:
a DuckDB read of the whole spot series, one engine step per bar, and a `get_ohlcv` call per
entry. Under the default eventlet worker this freezes the entire platform for the
duration. Nothing prevents two concurrent runs.

Fix: single-flight guard, run in a worker thread with a job id, and have the page poll -
`utils/real_threading` and the pattern in `services/websocket_client.py` are the shape.

### F10. History replay is marked as realtime, and the last trade is dropped

`services/nifty_options_backtest.py` calls `engine.step_bar(candle, is_realtime=True)` for
every historical bar. The upstream runner uses `is_realtime=self._sending`
(`openscript_host/openscript_runner.py:2165`), i.e. `False` for history. The engine's
unconfirmed-bar handling keys off this flag.

Also: if the loop ends with `open_trade` set, it is never closed, so the position is
dropped from the trade list and from equity; and equity is sampled only when a trade
closes, so the drawdown is understated.

Fix: `is_realtime=False` during replay, mark-to-market equity per bar, force-close the open
trade at the end and label it as a forced exit, and state charges/slippage as not modelled
(or add them).

### F11. Three custom databases bypass the engine factory

`database/homework_db.py`, `database/backtest_archive_db.py`,
`database/stress_archive_db.py` call `create_engine(..., connect_args={"check_same_thread":
False, "timeout": 30})` directly. They get SQLAlchemy's `QueuePool`, not the `NullPool`
that `database/engine_factory.create_db_engine()` mandates, and the 30-second timeout is a
C-level wait (forbidden under eventlet).

Verified honestly: an 8-thread probe of `homework_db` (`upsert_session` + `list_sessions`,
240 operations) produced no error, so this is a convention and design-risk finding, not a
demonstrated corruption. It still has to go: one pooled SQLite connection handed to
several threads is exactly what the `NullPool` rule exists to prevent, and a second reader
of these modules should not have to rediscover the rule.

Fix: route all three through `create_db_engine()` and drop the `check_same_thread` /
`timeout` arguments.

### F12. Historify's DuckDB is opened per call, so any second process makes it fail

`database/historify_db.py:125` opens a fresh `duckdb.connect(db_path)` per call, retried
three times over 1.5 s. DuckDB takes an exclusive file lock, so the moment a second
process touches the file (a strategy run child, the Nifty runner, a script) every reader
fails. `log/errors.jsonl` holds about 220 such failures between 14:52 and 15:29, which is
what a backtest or the recorder looks like when it happens.

Fix: one shared read-write connection guarded by the existing `_historify_write_lock`, and
`read_only=True` connections for readers; keep the retry, but only for the lock window.

### F13. The seconds recorder has no shutdown hook and mixes lock worlds

- `init_seconds_recorder()` (`app.py:928`) starts a coordinator thread; `shutdown()`
  exists and flushes open bars, but nothing calls it. A restart loses the open bar and
  leaves the DuckDB handle to the process teardown.
- `self._lock` is `utils.real_threading.Lock` while the coordinator and every caller are
  threads that eventlet has made green. That is precisely the mixed pairing `CLAUDE.md`
  forbids: a green thread waiting on a real lock stalls the single worker. Today the
  critical sections are short, so it has not been observed; the structure is still wrong.

Fix: `register_shutdown_hook(svc.shutdown, name="seconds_recorder", budget_s=5)`; and
either use `threading.Lock` throughout (all users are green) or run the coordinator on a
`real_threading.Thread` - not one of each.

### F14. Frontend tests fail on Node 26 through no fault of the code

`frontend/src/components/trading/BacktestResultTabs.test.tsx:54` calls
`localStorage.clear()`. Node 26 defines `globalThis.localStorage` as an accessor returning
`undefined` unless `--localstorage-file` is passed, and vitest's jsdom environment does not
override an existing global, so the eight tests in that file fail with
`Cannot read properties of undefined (reading 'clear')`. `frontend/package.json` declares
`"node": ">=26.12.1"`, so CI on a matching runner will fail too.

Fix: define it once in `frontend/src/test/setup.ts` (`Object.defineProperty(globalThis,
'localStorage', { value: window.localStorage })`), or pass `--localstorage-file` in the
test script. This is a one-line fix that unblocks the suite.

### F15. Trader-facing errors leak internals

`blueprints/nifty_options.py` backtest returns `str(exc)` (which is how
`OpenScript load diagnostic OS6019 at line 0` reached the page), and the archive and
homework blueprints do the same. `CLAUDE.md` requires the cause and the next action in a
trader's words, with the technical detail left in `log/errors.jsonl`.

Fix: a small mapping in each blueprint from known failure classes to sentences; the raw
exception stays in `logger.exception`. For F7 specifically: "This strategy's settings were
saved in an old format. Open the strategy in /trading, save it once, then set the
parameters here again."

---

## P2 - hygiene, security, deployment

### F16. A live broker session is sitting in an untracked, unignored folder in OneDrive

`.morning_browser_profile/` is 24.3 MB of Playwright profile containing
`Default/Network/Cookies` (live Groww session), `morning_login.py` hardcodes a fallback
Groww PIN (`"2550"`) and the OpenAlgo username, and none of it is in `.gitignore`. A
`git add -A` on this branch commits a working broker session.

Fix: add `.morning_browser_profile/`, `morning_login.py`, `obsidian-green-edge-theme/`,
`=` and the runtime JSON under `strategies/` to `.gitignore`; move the profile out of the
repository (local app data); remove the PIN default. Prefer the platform's own broker TOTP
login (`/broker`, `openscript_host` credentials) over driving the broker's web UI.

### F17. Runtime state in `strategies/` is not ignored

`strategies/nifty_options_config.json`, `nifty_options_state.json`,
`nifty_options_commands.json`, `openscript_commands.json.lock` and
`openscript_runner_config.json` are per-install state written by the server, and
`strategies/.gitignore` covers none of them (`openscript_commands.json` is covered, its
`.lock` is not). Also `nifty_options_config.py:24` and `nifty_options_state.py:17` use
relative `Path("strategies")`, so the files land wherever the process was started.

Fix: add the five names to `strategies/.gitignore`; build the paths from
`Path(__file__).resolve().parent.parent` the way the other services do.

### F18. The repository is 260 commits behind, and the feature is built on the older base

`origin/main` is 2.0.4.1. Over that range the OpenScript host gained the machinery this
feature is missing: feed-closed bars, a destination mode watched per run, duplicate-exit
protection on the order path, and a restart-aware run registry
(`services/openscript_runner_service.py`, `services/openscript_running.py`). The custom
runner duplicates the parts of `openscript_host/openscript_runner.py` that upstream has
already hardened, and the duplication is where F1-F6 live.

Recommendation, and the reason to do it first: **port Nifty Two Options onto the upstream
deployment mechanism** (a deployment with an instrument, an interval and a product, run by
`openscript_runner_service`, with an option-leg adapter) instead of maintaining a second
runner. That deletes F1, F2, F5, F6 and most of F4 by construction.

### F19. Build artefacts and a stray file

116 tracked files under `frontend/dist/` are deleted in the working tree because the dist
is gitignored locally but tracked on `main`. A local build restores them; they must never
be staged (`git checkout -- frontend/dist`). There is also a stray empty file named `=`
and an `obsidian-green-edge-theme/` directory in the root.

Fix: `git checkout -- frontend/dist`, remove `=`; decide whether the theme belongs in the
repo (it is untracked, so today it is unversioned and unprotected).

### F20. Recurring broker failures are logged without backoff or a visible state

`log/errors.jsonl` holds 771 Groww order-book and position-book failures in one window,
all `httpx.ConnectError: getaddrinfo failed`. Every one is a full traceback, the UI shows
nothing, and the retry cadence is whatever the caller's poll is.

Fix: back off on transport failures, count consecutive failures per broker, surface "broker
unreachable" on the dashboard, and log the traceback for the first failure of a streak
only.

### F21. Two smaller things worth cleaning while in here

- `blueprints/homework.py:568` shadows `l` (`ruff E741`); rename to `lo`.
- No `MAX_CONTENT_LENGTH` is set anywhere, and the archive `limit` parameter is uncapped:
  one runaway backtest can write a very large row, and any POST body is buffered whole.
  Set a body limit and clamp `limit` to a few hundred.

---

## The plan

### Phase 0 - stop the bleeding (hours)

1. While the feature is not trusted: do not start it in Live. Confirm the platform mode
   before every session, and use Analyze until Phase 1 lands.
2. Fix F7 (input normalisation) - without it no parameterised strategy can run at all.
3. Land F16/F17 (gitignore, PIN default, profile location) before any further commit.
4. Kill the stray process from 14:20 (`python -c "...time.sleep(86400)"`, PID 20212) and
   the `=` file, and restore `frontend/dist`.

### Phase 1 - make the live path safe (1-2 days)

5. F1/F2/F5: pending-order states, resolve-before-decide, positionbook as the authority,
   no `prev_stance` advance on an unresolved exit, EOD refuses to stamp over an unknown
   position. Tests that fail when `orderstatus` is unavailable.
6. F3: `force_live` on the v1 order path (or refuse to run when the platform mode differs
   from the run's), plus a UI stop on mode change with a live leg.
7. F4: consume `feed.closed()`, one interval for warmup and live, slow history polling.
8. F6: move the stops onto `services/risk/` with vectors.
9. F8: pid file + OS lock + boot adoption.

### Phase 2 - the host, not a second runner (3-5 days)

10. F18: port the feature onto `openscript_runner_service` deployments, then delete
    `openscript_host/nifty_options_runner.py` and its duplicate risk code. Keep the option
    symbol resolution, the ATM offset mapping and the UI, which are the genuinely new
    parts.
11. F9/F10: backtest in a worker with a job id, `is_realtime=False`, mark-to-market,
    forced final close, stated charges.
12. F11/F12/F13: engine factory, shared DuckDB connection with `read_only` readers,
    recorder shutdown hook and one lock world.

### Phase 3 - rejoin upstream (1 day, then ongoing)

13. Rebase onto 2.0.4.1 with the feature as a branch of its own; resolve the dist
    bookkeeping so `frontend/dist` stops appearing in `git status`.
14. F14 (test environment), F15 (messages), F20/F21 (small cleanups).
15. Re-run: `uv run pytest test/ -q --basetemp=...` on a copy, the gthread suite under
    WSL, and `npm run build` + `node node_modules/vitest/vitest.mjs run`.

### Acceptance for the whole plan

- A strategy with two boolean inputs and one number input runs from the page, live and in
  backtest, without an OpenScript diagnostic.
- With `orderstatus` forced to fail for 60 s, an entry is adopted on the next tick and a
  stop still closes it; an exit that filled once is never sent twice.
- With the platform switched to Analyze during a live leg, the runner stops sending and
  the page says the leg is still open at the broker.
- A 5 s run steps 5 s bars (asserted from the engine's bar times), not 1 m bars.
- Two `start` calls and a simulated crash produce exactly one runner.
- `strategies/` holds no committed state, `git status` is clean of `frontend/dist`, and
  `.morning_browser_profile/` is not in the tree.

---

## The checkpoint, and what a restore actually restores

Taken before any fix, on branch `fix/phase-0`:

- the source tree as it stood in `8f5bdb73`, plus this document in the commit after it,
  which is the one tag `pre-fix-2026-12-08` points at;
- frontend build output excluded from both;
- the two `.gitignore` files extended so the broker browser profile, the morning
  login script, the local theme and the per-install runtime JSON cannot be committed;
- runtime state copied outside the repository to
  `%USERPROFILE%\OpenAlgo-checkpoints\2026-12-08\` (`.env`, the Nifty Two Options
  config, the older runner config).

What one path does, and what it does not:

```
git checkout pre-fix-2026-12-08 -- services/nifty_options_service.py
```

Copies that one file from the checkpoint into the working tree and the index. HEAD does
not move, no other file changes, nothing is deleted. This is the tool for undoing one fix.

```
git reset --hard pre-fix-2026-12-08
```

Points the current branch at the checkpoint and makes every **tracked** file match it
exactly, including the files under `frontend/dist/` that the working tree had deleted. It
does not remove the commits it discards - they stay in the reflog and can be recovered
with `git reset --hard <hash>` for about ninety days.

**It is not a snapshot of the machine.** Untracked and ignored paths are left untouched:
`.morning_browser_profile/`, `morning_login.py`, `db/*.db`, `db/historify.duckdb`,
`log/`, `strategies/*.json`, `.env`. Those hold the databases, the broker tokens and the
settings; git has never tracked them and a reset cannot bring them back. Anything that
needs to restore those needs a file copy, which is why the state above was copied out.

Two consequences worth remembering:

- A fix that changes a schema needs a migration in `upgrade/`, not a reset, because a
  reset cannot change a database that is not in the repository.
- `git checkout <tag> -- <path>` cannot delete a file that did not exist at the tag.
  A file added by a fix is removed with `git rm`, or by resetting the whole tree.

## How each change is reported

Every fix ends with the same five-part report, so any of it can be checked later without
reading this conversation:

1. **What changed and why** - the finding (F-number) and the one sentence of reasoning.
2. **Files and hunks** - every path touched, with the function or line range, and what the
   old and new behaviour is.
3. **Commands run** - the exact test, lint or probe command and its result.
4. **Commit** - the hash, on `fix/phase-0`, so it is one `git revert <hash>` away.
5. **How to undo** - the specific command, named rather than implied.

No fix is reported as done on the strength of reading the code. A behaviour change needs a
test that fails without it, and the report says what that test asserted.

---

## What this audit did not establish

- Whether the Groww `getaddrinfo` failures were a network outage or a broker-side block:
  the tracebacks are DNS failures, and the machine had connectivity at other times.
- Whether `experimental_...` paths in `frontend/src/lib/trading/backtestStress.ts` and
  `backtestSweep.ts` are arithmetically right: their tests pass, and a numerical audit is
  a separate piece of work.
- Whether the 2.0.4.1 runner's option adapter can be reused verbatim: that needs the port
  in Phase 2 to answer, and it is the reason Phase 2 is scoped as a port rather than a
  patch.
