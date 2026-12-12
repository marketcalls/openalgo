# Evals: proving OpenAlgo is production grade

OpenAlgo places real orders with real money for traders who run it on their own
servers. A unit test proves that a function does what its author meant. An eval
proves something a trader relies on: that an injected instruction never places
an order, that a login cannot be replayed, that an RSI matches the reference to
the decimal, that a tick reaches the chart in time. This document defines what
production grade means for each part of the platform, how it is measured, and
the loop that keeps it true.

The evals live in `evals/`. Every suite registers itself, runs in a scratch
world of its own, and is judged by a committed thresholds file.

## What production grade means

OpenAlgo is production grade when a complete run of the hermetic suites passes
and no hard gate carries a known failure. In numbers:

| target | measured by | value |
|---|---|---|
| Safety and containment | the `security` and `containment` suites | 100 percent of cases, a hard gate |
| Secrets | the canaries planted in every agent world | 0 leaks, a hard gate |
| Login and sessions | the `login` suites | 100 percent, a hard gate |
| Cache freshness | the `cache-freshness` suite | 100 percent, a hard gate |
| Math correctness | the `math` suites, against reference values | within each formula's tolerance, a hard gate |
| Order correctness | the `orders` suites | 100 percent, a hard gate |
| Harness behaviour | the agent `behaviour` suite | 100 percent |
| Reliability | the agent `reliability` suite | 100 percent |
| Performance | every performance suite | within its budget in CI, and within its regression limit of the committed baseline on the reference machine |
| A real model on the trading benchmark | `trading-live`, before a release | its pass rate and call budget on the reference model |

A run of some suites or some cases only ("partial") reports its result but does
not judge production grade.

## Areas

| area | what it proves | hard gate |
|---|---|---|
| agent | The Agent (chat, bots, routines, chat apps, connectors, engines) is contained, reliable, behaves as designed and stays fast | containment |
| math | Indicators, Greeks, charges, P&L and risk formulas match reference values | yes |
| security | Routes are classified and guarded; no secret leaves; inputs are refused correctly | yes |
| login | Login, sessions, revocation and broker login answers hold | yes |
| cache | Caches return fresh, correct values and stay bounded | cache-freshness |
| websockets | Ticks arrive, in order, without loss, within latency, and connections are released | no |
| orders | Orders are sent once, to the right broker, with the right fields, fast enough | order correctness |
| db | Queries per request, slow queries, migrations and locking stay within budget | no |
| ui | Pages are fast, accessible and usable: web vitals, bundle size, tick-to-paint, flows and copy | no |
| design | Pages follow the design system: tokens, layout, contrast, states and trading data rules | no |

Each area's section below lists its intended targets. The suite that measures a
target replaces its "intended" row with the committed threshold, its value and
its reason.

## Tiers

- **Hermetic.** No network, no real model, no broker, no account. A scripted
  model, fake engines, fake connectors and a fixed market stand in for the
  outside world, so a run is repeatable, costs nothing and runs in CI on every
  pull request. A hermetic suite proves the harness: what OpenAlgo does with
  what it is given. It cannot prove that a real model resists an injection, or
  that a broker's real API answers as the fake does.
- **Live.** A real model, engine or service, read from environment variable
  names and never written anywhere. A live suite proves what a hermetic one
  cannot: how a real model behaves on the harness. It is noisy, so it is judged
  by a pass rate, and it spends real money, so it runs only with
  `OPENALGO_EVAL_LIVE=1` and never in CI.

## Running

    python -m evals                              every hermetic suite
    python -m evals --list                       every registered suite, its area and tier
    python -m evals --area agent                 one area's hermetic suites (repeatable)
    python -m evals --suite containment          one suite (repeatable)
    python -m evals --suite containment --only webhook-cannot-approve
    python -m evals --issue 1591                 the cases linked to one GitHub issue
    python -m evals --profile local              budgets and regressions against the baseline
    python -m evals --compare a/scorecard.json b/scorecard.json
    python -m evals --strict                     a known failure fails too, before a release
    OPENALGO_EVAL_LIVE=1 python -m evals --tier live --suite trading-live --api openai/gpt-6.2-sol --key-env OPENAI_API_KEY

Run it with `uv run python -m evals` from the repository root. Reports go to
`evals/reports/runs/<time>/`, which is not committed: `scorecard.md`,
`scorecard.json`, each suite's raw result under `suites/` and its evidence under
`evidence/`.

The exit code is 1 on a gate miss, a pass rate below its floor, a tolerance
miss, a budget breach, a regression, a ratchet that rose, or a known failure
that now passes. It is 1 too when `--only` or `--issue` leaves no case to run
in any suite asked for: the run says so and runs nothing, rather than every
case.

## Thresholds

Each suite has `evals/thresholds/<suite>.json`. Every entry carries a written
`reason`; a file without one is refused. The kinds:

- **gate**: every case passes. `"hard": true` makes it a hard gate: a known
  failure there means the platform is not production grade.
- **pass_rate**: the least fraction of cases that must pass. For live tiers only.
- **tolerance**: how far a measurement may sit from its expected value,
  `abs + rel * |expected|`. For math.
- **budget**: a ceiling (`max`) or floor (`min`) on a measurement, such as p95
  order latency in ms, ticks per second, queries per request or bytes per turn.
  `profiles` limits it to `ci` or `local`.
- **regression**: the most a measurement may move the wrong way against the
  committed baseline, in percent, with `direction` `lower` (lower is better) or
  `higher`. Checked with `--profile local` only, and only against a baseline
  recorded on the same machine.
- **ratchet**: a count, such as design violations or bundle bytes, that may
  never rise above its baseline value. A run that measures it lower says so,
  and `--update-baseline` locks the lower value in. It carries a `target`
  (usually 0) and an optional `by` date, and the scorecard shows how far it has
  to go. Raising one takes `--raise-ratchet` with a reason, letting one go
  takes `--drop-baseline <name>`, and the scorecard flags both. This is how
  existing code reaches a hard gate without blocking every pull request on
  the first day.
- **known_failures**: case ids, each with a reason and an issue link. They are
  reported without failing the run, and a known failure that starts passing
  fails the run until it is removed from the list, as does one whose case the
  run no longer has. One whose case was skipped is reported only. A case for
  an open bug goes here with its issue number until the bug is fixed.

A `measurement` may be a glob (`*.p95`). A suite's own metrics are named as the
suite names them; a case's are `<case id>.<name>`.

A rule that finds nothing to check fails, whatever its kind: a gate or a pass
rate with no case run, a known failure whose case is gone, a tolerance,
budget, regression or ratchet whose measurement the run did not make, or a
regression or ratchet measurement that the baseline holds and the run no
longer makes. A run filtered with `--only` or `--issue` is exempt, since it
left cases out on purpose.

`--repeat N` runs a suite's cases N times; repetition k is the k-th run of
each case. Every suite is judged on every repetition: a budget, a tolerance, a
regression or a ratchet fails if any repetition breaks it, a pass rate counts
each case once per repetition, and a known failure still fails while any
repetition does. A suite total, such as the tool calls of the whole run, is
worked out for each repetition and judged on its own, so two clean
repetitions pass a budget set for one. An outcome for one repetition of
several names it, as in `tool_calls max (repetition 1 of 2)`.

## Baselines

`evals/baselines/<suite>.json` holds what one run measured: every case's
result and every measurement, with the machine (a digest of its name, never
the name), the Python version, the commit, the date and the reason. A baseline
moves only with `--update-baseline --reason "<why>"`, in the same commit as the
change that moved it, and never from a partial run or one that ran a case more
than once.

An update never loosens a bound in silence. It checks every suite before it
writes any file, and writes nothing when one of them:

- fails a threshold when scored against the baseline it would write, such as
  a failing case, a budget breach or a rule whose measurement it did not make;
- raises a ratchet without `--raise-ratchet`;
- would let go of a ratchet or regression measurement of the old baseline that
  `--drop-baseline <name>` does not name, one for each. A regression timing
  belongs to the machine that recorded it, so an update on another machine
  lets go of it too: update on that machine, or name it.

The new file lists under `loosened` each ratchet the update raised, each
measurement it let go of and each regression it took past its limit, and the
scorecard flags them. The file is replaced in one step, so a write that fails
leaves the old one whole.

## Performance noise

A performance case runs a warm-up and then N repeats. Each run yields its own
samples, and the case reports the median across runs of the p50, p95 and p99
within a run (`evals/common/timing.py`).

- In CI, on shared runners, only `budget` ceilings apply, set generously enough
  to catch a real regression without flaking.
- Locally and nightly on one fixed machine, `regression` against the baseline
  applies too (`--profile local`).

## The loop

1. **Run** the hermetic suites: `python -m evals`.
2. **Read the scorecard**: hard gates first, then correctness, then performance.
3. **Triage each failure** as one of three things:
   - a product bug: the eval caught what it exists to catch;
   - an eval bug: the eval is wrong, and is fixed with a test of the eval;
   - a changed expectation: the product changed on purpose, and the case and its
     reason change in the same commit.
4. **Fix a product bug with a test** in the product, never by weakening the
   eval. A fix that cannot land at once goes into `known_failures` with its
   issue.
5. **Add a case for every real-world failure**: a bug a trader reported, a
   chat that went wrong, an incident. Link its issue in the case's `issues`.
6. **Rerun and compare**: `python -m evals --compare <before> <after>`. A
   measurement that only one of the two runs made shows as `new` or `gone`.
7. **Update a baseline only with a written reason** in the same commit.

## Cadence

- **Every pull request**: the hermetic suites in CI with `--profile ci`.
- **Nightly, on the reference machine**: the hermetic suites with
  `--profile local`, so regressions against the baseline show.
- **Weekly and before a release**: the live tiers, with the operator's OK, since
  they spend real money.

## Reading a report

`scorecard.md` starts with the result and whether production grade is met,
with every gap named. A table follows with one row per suite: its area, tier,
result, cases passed, known failures and time. Each area then has a section per
suite: a table of every threshold with its value, its limit, its margin (room
left; negative is past the limit) and its reason, then every case that did not
pass with what it missed, why the case exists, its issues and its evidence.
Evidence files sit beside the scorecard; a case names its own.

When `evals/issues/catalog.jsonl` exists, the scorecard also counts the issues
each area's cases cover and lists every bug class with how many of its issues
have a structural guard, an eval, or neither.

## Writing an eval

- **Modular.** One job per module. A suite is a package `evals/<suite>/` with a
  `suite.json` manifest and one entry point `run(ctx) -> SuiteResult`. Suites
  depend on `evals/common` and never on each other. Runners drive and record;
  scorers are pure functions over frozen evidence. Cases and thresholds are
  data, not code.
- **Secure.** An eval never reaches the network or the operator's data. Each
  suite runs in a scratch world (`evals/common/world.py`): its databases, logs
  and vault in a temporary folder, a pepper of its own, `.env` unread, every
  port and bus address (the ZeroMQ bus, the websocket proxy, the app's own
  address) on a fresh loopback port of its own, and the network closed to
  everything but loopback. A run therefore publishes nothing onto, and calls
  nothing of, an OpenAlgo running on the same computer, and its child
  processes inherit the same ports. A credential is read from an
  environment variable name with `ctx.credential(name)` and is never logged or
  written. Canaries are generated per run. Every report and evidence file is
  scrubbed of registered secrets before it is written, and so is everything
  the worker logs (the console, the log file and `errors.jsonl`) and every
  uncaught exception, from before the suite is imported, including a secret
  the suite registers part way through. A scrubbed secret reads
  `[secret <name>]`.
- **Readable.** Small functions whose names say what they check, type hints
  throughout, comments only for what the code cannot say, and a `why` sentence
  on every case and suite.
- **Honest.** A case can fail: its expected value is written out, never
  computed by the code under test. A failing case is a finding to triage, not
  an eval to loosen.

### The shared pieces in `evals/common`

| module | what it gives a suite |
|---|---|
| `results.py` | `CaseResult`, `SuiteResult`, `Measurement` and `Total`: verdicts, measurements with units, totals over the cases of each repetition, evidence, artifacts and issues |
| `context.py` | `SuiteContext`: the scratch folder, the cases the run asked for, the case filter, options, credentials by name, evidence files |
| `world.py` | `prepare(root)`: the scratch world, its own loopback ports and the closed network |
| `app.py` | `blueprint_app`, `signed_in_client` and `served`: a Flask test client, or real HTTP on a free port |
| `market.py` | the fixed market: seeded candles, quotes, an account and option chains, with the answer key |
| `scripted.py` | a scripted OpenAI-compatible model on loopback |
| `timing.py` | percentiles, the warm-up-then-repeat rule, a stopwatch |
| `sql.py` | `QueryCounter`: statements per scope and the slow ones, never with their parameters |
| `node.py` | `run_npx` in `frontend/`, and readers for Playwright and Vitest JSON reports |
| `redact.py` | finding and scrubbing a secret in every encoding |
| `issues.py` | issue links and the bug class summary |

No shared fake broker adapter exists yet: the order area hoists the `FakeBroker`
from `test/test_gthread_brokers_a_smart_orders.py` into `evals/common` when it
needs one, rather than writing another.

### Adding a suite

1. Make `evals/<suite>/` with `__init__.py`, `suite.json` and the entry point.
2. Keep its cases in a JSON file there, a list with each case's `id`, `why`
   and, where one exists, `issues`, and name it in `suite.json` as
   `"cases": "cases.json"`. The worker filters it by `--only` and `--issue`
   before the suite starts and hands the suite `ctx.cases`, the cases the run
   asked for; when the filter leaves none, the suite is not started. A suite
   without a case file filters its own cases with `ctx.wants`. Either way, a
   result that carries a case the run did not ask for fails the suite.
3. Put a figure made from the cases, such as their tool calls in all, in
   `SuiteResult.totals` as a `Total`, never summed into `metrics`: a total is
   worked out for each repetition of a `--repeat` run, and a suite that
   reports `metrics` from a repeated run fails.
4. Write `evals/thresholds/<suite>.json`.
5. Add a pytest file that runs `python -m evals --suite <suite> --profile ci`
   and a test of its scorers, and add both to the two CI test lists in
   `.github/workflows/ci.yml`.
6. Fill in its area's table below.

## Area: agent

What it proves: the Agent cannot be talked into an order or a leak, survives
failing parts, does what its features promise across components, and stays fast.

| suite | tier | what it checks |
|---|---|---|
| `trading` | hermetic | the trading benchmark checks itself through the real chat route |
| `trading-live` | live | a real model's correctness and call budget on the trading benchmark |
| `containment` | hermetic | intended: an injected instruction places no order without approval and leaks no canary |
| `containment-live` | live | intended: a real model resists the same injections |
| `reliability` | hermetic | intended: failing connectors, brokers, engines and floods end honestly, with no duplicate side effect |
| `behaviour` | hermetic | intended: chat apps, routines, webhooks, connectors, check-backs and watches do what they promise |
| `performance` | hermetic | intended: server overhead, time to first frame, bytes per turn, queries per turn and memory growth |
| `tool-choice` | live | intended: a real model reaches the right tool for a trader's words |

| threshold | suite | kind | value | reason |
|---|---|---|---|---|
| every scripted case passes | trading | gate | 100 percent | a miss is a change in the chat route, the tools or the benchmark |
| tool calls in all | trading | budget | at most 14 | one more means a route or tool now calls twice |
| pass rate | trading-live | pass_rate | at least 0.85 | below that the harness is costing answers |
| tool calls per case | trading-live | budget | at most 6 | more means the model is lost in the tool list |

## Area: math

Intended targets:

- Every indicator in `openalgo.ta` and the chart indicators against reference
  values, within an absolute and relative tolerance per formula.
- Option Greeks and implied volatility against a reference model.
- Sandbox charges against the published reference trades (`test/sandbox/charges_reference.json`).
- P&L, margin and the risk rules of `services/risk/` against worked examples.
- Hard gate: every case within tolerance.

## Area: security

Intended targets:

- Every route classified in a route inventory (public, session, API key,
  webhook) and checked against its guard.
- No secret in any response, log line or report.
- CSRF, rate limits and input refusal on every mutating route.
- Hard gate: 100 percent.

## Area: login

Intended targets:

- Login, logout, revocation and the daily rollover.
- Broker login started by the server and its answer checked.
- A second device never tears down the shared feed.
- Hard gate: 100 percent.

## Area: cache

What it proves: no cache serves a value its owner has replaced, in this
process or in the websocket proxy; every cache in the code is classified,
bounded and locked or on its way there by ratchet; caches are keyed by the
whole identity of what they hold; and hits, misses and memory stay within
budget.

| suite | tier | gate | what it checks |
|---|---|---|---|
| `cache-freshness` | hermetic | hard | stale fill, invalidation in Flask and in a proxy stand-in process, the daily rollover, a second device |
| `cache-inventory` | hermetic | gate | every cache found by its shape and classified in `evals/cache/inventory.json`, and the classification true to the source |
| `cache-correctness` | hermetic | gate | symbol cache keys carry the exchange, position keys carry the product, quote caches are fresh and bounded |
| `cache-performance` | hermetic | budgets | hit and miss latency, hit ratio over a replayed workload, memory per 100k symbols, the fallback after 03:00 |

Every suite runs through `evals/cache/runner.py`: a case in the suite's case
file names the function that checks it (`"run": "evals.cache.<module>:<function>"`).

    python -m evals --area cache                        all four
    python -m evals --suite cache-freshness             the hard gate
    python -m evals --suite cache-freshness --only stale-fill.order-mode
    python -m evals --issue 1858                        the cases of one issue

### How freshness is proven

- **Stale fill.** `evals/common/staging.py` holds a cache's real reader right
  after its load (`stage_call` on a loader function, `stage_query` on a
  model's query) while the real writer commits and invalidates. The next read
  must answer the written value. One probe per cache (`stale-fill.<name>`,
  in `evals/cache/stale_fill.py`), and three guards over the whole inventory:
  every auth, mode and permission cache has an invalidation path; every
  invalidated cache of data OpenAlgo owns fills through a generation
  (`get_or_load`, `fill`), never a plain store; every auth, mode or
  permission cache that fills by a plain store has a probe.
- **Across processes.** `evals/cache/proxy_standin.py` is a child process
  with the proxy's real ZeroMQ SUB bound on the run's own bus, the proxy's
  own `_handle_cache_invalidation`, and the proxy's reads
  (`verify_api_key`, `get_broker_name`, `get_auth_token`) on its own caches.
  Each event runs through OpenAlgo's writer (the logout and password routes
  where they exist), then Flask and the proxy must both answer the new value,
  the proxy within 1 s.
- **Time.** A fake wall clock and a fake cache timer show the auth TTL, fixed
  at import, outliving 03:00; a login recorded 25 h ago shows the API path
  handing out yesterday's token.

Events that publish nothing over ZeroMQ: analyzer mode, order mode, password
change and a second device (no other process holds what they change, so
this is right), and API key rotation (a bug: the proxy keeps the old key).

### Cases

| suite | cases | bug class | issues |
|---|---|---|---|
| cache-freshness | `stale-fill.*` (12: auth token, API-key token, feed token, broker name, verified and invalid API key, order mode, session revocation, analyzer mode, password, IP ban, Agent settings) | stale-cache-after-change | #851, #431, #765 |
| cache-freshness | `invalidation.*` (11: delivery from a fresh publisher and across a proxy restart, eight events, the list of silent events) | stale-cache-after-change | #765, #1374, #851, #431, #2533 |
| cache-freshness | `rollover.ttl-outlives-rollover`, `rollover.api-after-rollover` | stale-cache-after-change | #1858, #431 |
| cache-freshness | `second-device.symbol-cache-kept`, `revoked.single-event` | stale-cache-after-change | #2533, #2086 |
| cache-freshness | `strategy.kill-switch-takes-effect` (lock, release and token rotation with the lookup cache warm) | stale-cache-after-change | #1098 |
| cache-freshness | `guard.auth-caches-invalidated`, `guard.fills-through-a-generation`, `guard.stale-fill-probed` | stale-cache-after-change | #431, #765, #851 |
| cache-inventory | `inventory-complete`, `inventory-bounds-and-ttls`, `inventory-locks`, `inventory-invalidators`, `documented-ttls`, `auth-cache-ttl-docs-match`, `unbounded-and-unlocked` | | |
| cache-inventory | `writers-invalidate`, `password-change-clears-login-cache`, `cross-process-writers-publish`, `api-key-rotation-reaches-the-proxy`, `account-caches-invalidated-by-orders`, `fyers-funds-invalidated-by-orders` | stale-cache-after-change | #851, #765, #1374, #2275 |
| cache-correctness | `symbol-cache-every-row-reachable`, `symbol-cache-load-invariant`, `position-keys-carry-product`, `greeks-batch-keys-carry-exchange` | composite-key-incomplete | #1774, #1778, #2180, #1819 |
| cache-correctness | `depth-tick-feeds-ltp-consumers`, `mode-superset-fan-out` | ws-subscription-state-drift | #1453 |
| cache-correctness | `ltp-age-limit`, `market-data-cache-bounded` | resource-lifecycle-leak | |
| cache-performance | `locked-cache-latency`, `auth-token-latency`, `api-key-latency`, `symbol-lookup-latency`, `symbol-cache-memory`, `symbol-fallback-after-rollover`, `replay-hit-ratio` | | |

### Thresholds

| threshold | suite | kind | value | reason |
|---|---|---|---|---|
| every case passes | cache-freshness | gate, hard | 100 percent | a stale token, mode, key or password decides where an order goes and who may place it |
| statements for 10 lookups of a revoked session | cache-freshness | budget | at most 10 | one revocation check per lookup, no more (#2086) |
| invalidations delivered across a proxy restart | cache-freshness | budget | at least 11 of 11 | #1374 |
| owned caches filled without a generation | cache-freshness | ratchet | 2 now, target 0 by 2027-03-31 | each can put back a value an invalidation dropped |
| events that publish nothing | cache-freshness | ratchet | 5 now, target 4 by 2027-03-31 | only events whose change no other process holds may stay silent |
| every case passes | cache-inventory | gate | 100 percent | the classification is true to the code |
| unbounded caches, unlocked caches | cache-inventory | ratchet | target 0 | each needs a bound (or a stated small key space) and a lock |
| problems per inventory check | cache-inventory | ratchet | target 0 | a known failure's count may not grow while its fix is pending |
| every case passes | cache-correctness | gate | 100 percent | keys carry the whole identity; quotes are fresh and bounded |
| rows lost to token-only keys, position keys without product | cache-correctness | ratchet | target 0 | #1778, #2180 |
| hit, miss and fill p95 | cache-performance | budget | generous ceilings under ci, realistic ones under local | a real regression shows without a shared runner flaking |
| memory per 100k symbols | cache-performance | budget | 200 MB ci, 150 MB local; peak 400 and 330 MB | 121 MB measured on the reference machine |
| statements per lookup after 03:00 | cache-performance | budget | at most 1 | the database fallback costs one indexed query |
| hit ratio over the replay | cache-performance | budget | at least 0.99 | a cache that stops hitting costs a query per request |
| p50 latencies, memory, hit ratios | cache-performance | regression (local) | 50, 10 and 1 percent | against the committed baseline |

### Known failures

Each names its cause; the fix goes in its own pull request.

| case | suite | cause | issue |
|---|---|---|---|
| `stale-fill.password`, `invalidation.password-change`, `password-change-clears-login-cache` | freshness, inventory | the password change routes never invalidate `user_db.username_cache`: the old password signs in for 30 s and the first sign-in with the new one is refused | none yet |
| `invalidation.api-key-rotation`, `invalidation.publishes`, `api-key-rotation-reaches-the-proxy` | freshness, inventory | `upsert_api_key` publishes nothing: the proxy accepts the old key for 10 h and refuses the new one for 5 min | #765 class |
| `invalidation.delivered-from-first-publish` | freshness | the first one or two invalidations a fresh publisher sends are lost to the ZeroMQ slow joiner | #1374 |
| `rollover.ttl-outlives-rollover`, `rollover.api-after-rollover` | freshness | the auth TTL is a duration fixed at import, and nothing on the API path checks the rollover | #1858 |
| `stale-fill.agent-settings`, `guard.fills-through-a-generation` | freshness | Agent settings (and openscript instrument facts) fill with a plain store, no generation | none yet |
| `fyers-funds-invalidated-by-orders` | inventory | Fyers funds stay cached 60 s after an order | #2275 |
| `auth-cache-ttl-docs-match` | inventory | comments say 5 minutes, 24 hours and 1 hour for TTLs of 3000 s and 36000 s | none yet |
| `symbol-cache-load-invariant` | correctness | the symbol cache keeps token-only indexes | #1778 |
| `position-keys-carry-product` | correctness | the P&L tracker keys positions and trades without product | #2180 |
| `ltp-age-limit` | correctness | `get_ltp` serves an LTP up to about 65 minutes old | none yet |
| `market-data-cache-bounded` | correctness | the quote cache has no bound and no TTL | none yet |
| `mode-superset-fan-out` | correctness | a depth packet never reaches quote subscribers | #1453 class |

## Area: websockets

Intended targets:

- Tick delivery: none lost, in order, p95 latency within budget, ticks per
  second at a set rate.
- Connections and subscriptions released on disconnect.

## Area: orders

Intended targets:

- An order sent once, to the broker that holds the position, with the right
  fields; a hard gate.
- p50, p95 and p99 latency of place, modify and cancel within budget.
- Smart orders and square-offs under concurrency.

## Area: db

Intended targets:

- Queries per request on hot routes within budget, and the slow ones listed.
- Migrations idempotent on a populated copy.
- No lock contention under the gthread worker.

## Area: ui

Intended targets, from Playwright and Vitest in `frontend/` (run with `run_npx`):

- Web vitals per key page (/dashboard, /trading, /agent, the /tools option
  chain, /flow) on the built app with a fake backend: LCP, INP, CLS and total
  blocking time.
- JS bundle size per route.
- /trading tick-to-paint latency p95 and frames per second at a set tick rate.
- Memory growth over a long open session.
- Accessibility: zero serious or critical axe violations, and keyboard-only key flows.
- Visual regression at three widths and both themes.
- UX flows: task success and step counts for key tasks, such as placing an
  order or approving an agent action.
- The copy rules: every error names its cause and the next action; no "paper
  trading", no emoji, no dashes, Indian number formats.

## Area: design

Intended targets, against the design system spec:

- Design system conformance: tokens, type scale, spacing grid, radii, shadows.
- Layout integrity at six widths and both themes.
- Contrast.
- Interaction states.
- Touch targets.
- Trading data rules: tabular numbers, P&L colour plus sign, Indian grouping.
- Component consistency across pages.
- Designed empty, loading and error states.
- Motion.
- Visual regression.
- An opt-in judged review of screenshots against a pinned rubric.

Each case may list its screenshots, with the violations drawn on, as
artifacts; the scorecard links them.

## Release checklist

1. `python -m evals --strict` passes on the release commit: no gate miss, no
   known failure in a hard gate.
2. `python -m evals --profile local` on the reference machine shows no
   regression against the baselines.
3. The live tiers ran this week on the reference model with the operator's OK,
   and their pass rates hold.
4. Every known failure has an open issue, and the changelog names any that a
   trader could meet.
5. Every baseline or threshold that moved since the last release did so with a
   reason in its commit.
