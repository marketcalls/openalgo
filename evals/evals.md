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
| cache | Caches return fresh, correct values and stay bounded | no |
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
| `app_hooks.py` | `lift_create_app`: `create_app`'s own settings and named request hooks on a blueprint app, read from `app.py` |
| `child.py` | `child_world`: a module's entry point in a child process on the same scratch world, network closed, waited for on its port |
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

What it proves: only the owner signs in, with each factor once; a session,
an API key or a device ends when it should and everywhere it should; a broker
login completes only for a login this browser started, for the account the
keys name; and each of those stays cheap.

| suite | tier | what it checks |
|---|---|---|
| `login` | hermetic | 42 cases: password sign-in, guessing, the second factor, sessions and the daily rollover, API keys, broker login, device sign-in, and the issue brief's three bug classes |
| `login-performance` | hermetic | what a sign-in, a wrong key, a right key and a session check cost |

The world (`evals/login/world.py`) is a scratch install with one owner (a
password, a TOTP secret, an API key) and saved keys for fake Zerodha, Dhan and
RMoney logins (`fakes.py`: only the broker's side is fake, every check of its
answer is OpenAlgo's). The app holds the sign-in blueprints with `create_app`'s
own cookie and CSRF settings and request hooks, read from `app.py`
(`evals/common/app_hooks.py`), so no scheduler or strategy folder starts. Each
device is a `Browser` (`browser.py`) with its own cookies and address; one
behind a proxy arrives as nginx from `install.sh` sends it. The feed cases
start OpenAlgo's real WebSocket proxy in a child process on the same world
(`evals/common/child.py`). A lapse is reached by moving a module's clock
(`clock.py`) or the stored instants of a login, never by waiting. Every case
starts from `LoginWorld.fresh()`.

| group | cases | issues |
|---|---|---|
| password sign-in | `unknown-user-costs-what-a-known-user-costs`, `password-rehashed-when-the-parameters-change`, `reset-grant-is-single-use`, `reset-grant-lapses`, `reset-link-ignores-the-host-header` | |
| brute force | `rate-limit-keeps-clients-apart-behind-a-proxy`, `rate-limit-ignores-forged-client-headers`, `guesses-at-one-account-are-bounded`, `password-change-is-rate-limited` | |
| second factor | `totp-code-works-once`, `totp-window-is-bounded`, `totp-secret-is-sealed-at-rest`, `totp-step-cannot-be-skipped` | |
| sessions | `rollover-ends-a-browser-session`, `rollover-stale-cookie-spares-a-fresher-device`, `sessions-capped-at-five`, `logout-ends-every-device`, `logout-refuses-another-site`, `sign-in-starts-a-fresh-session`, `password-change-ends-every-session`, `old-password-refused-after-change`, `logout-clears-a-partial-login` | #1419, #1756 |
| API keys | `rotated-key-refused`, `rotated-key-refused-by-feed-proxy`, `invalid-key-refused-and-counted`, `wrong-api-key-flood-is-bounded` | #765 |
| broker login | `broker-state-is-single-use`, `broker-state-lapses-after-ten-minutes`, `pending-broker-logins-are-capped`, `logout-voids-a-started-broker-login`, `dhan-login-for-another-account-refused`, `xts-login-for-another-account-refused`, `xts-post-without-cookie-needs-its-state` | |
| device sign-in | `device-code-is-single-use`, `device-refresh-reuse-ends-the-device`, `device-grant-survives-the-daily-logout`, `device-sign-out-closes-its-feed-socket` | |
| broker-session-state-wrong | `session-rollover`, `rollover-offers-broker-relogin` | #77, #146, #583, #693, #707, #711, #1400, #1669, #1756, #1858, #2205, #2386, #2484, #2564 |
| broker-credential-schema-undeclared | `credential-schema`, `credential-split-by-plugins` | #119, #173, #183, #270, #293, #2373, #2672, #2673 |
| host-session-config-mismatch | `host-mismatch` | #284, #654 |

| threshold | suite | kind | value | reason |
|---|---|---|---|---|
| every case passes but the known failures | login | gate | 100 percent | who can trade on the account rests on these |
| outside connections refused | login | budget | 0 | the world talks to fake brokers only |
| plugins splitting a credential themselves | login | ratchet | 7 now, target 0 by 2027-06-30 | each parses a layout nobody checks at entry |
| sign-in p50 | login-performance | budget | ci 400 ms, local 150 ms | one Argon2 check and a few writes |
| wrong key with one key row p50 | login-performance | budget | ci 400 ms, local 150 ms | one Argon2 check |
| right key p50 | login-performance | budget | ci 25 ms, local 10 ms | answered from the key cache |
| session status p50 | login-performance | budget | ci 25 ms, local 10 ms | the pages poll it |
| every p50 | login-performance | regression | at most 50 percent over the local baseline | a slower sign-in is worth a look |

Known failures on main (each with its file and line in `evals/thresholds/login.json`):

| case | cause |
|---|---|
| `unknown-user-costs-what-a-known-user-costs` | no Argon2 for a name with no account: the timing lists usernames |
| `rate-limit-keeps-clients-apart-behind-a-proxy` | the limiter keys by the socket address, 127.0.0.1 for every client behind nginx |
| `guesses-at-one-account-are-bounded` | no limit per account |
| `password-change-is-rate-limited` | the two password change routes have no limit |
| `totp-code-works-once` | a used code is not recorded |
| `rollover-stale-cookie-spares-a-fresher-device` | between midnight and the rollover a stale cookie revokes a fresh device's broker token |
| `sessions-capped-at-five` | a device dropped from Active Sessions stays signed in |
| `old-password-refused-after-change` | the 30-second password hash cache survives a change |
| `rotated-key-refused-by-feed-proxy` | the proxy is never told a key changed (#765) |
| `wrong-api-key-flood-is-bounded` | each wrong key costs an Argon2 check per stored key, with no ban by default |
| `session-rollover` | /api/ calls after the rollover use the dead token, then answer "Invalid openalgo apikey" (#707, #1858) |
| `credential-schema` | Shoonya, TradeSmart and Zebu keys are not checked at entry (#173) |
| `host-mismatch` | an https HOST_SERVER reached over http fails CSRF with no word of the mismatch (#654) |

Run it:

```bash
python -m evals --area login --profile ci
python -m evals --suite login --only totp-code-works-once,session-rollover
python -m evals --issue 707
```

Not covered here: pollers stopping after the rollover and a session-scoped
base URL (#2386, #2205: the order feed is stubbed), the `/broker` form for
another broker (#2673: a browser case for the ui area), every plugin's
expired-token answer (#146: needs a fake per plugin), the device feed when its
publisher has just connected, and a live broker.

## Area: cache

Intended targets:

- Hit rate and freshness after invalidation.
- Bounded size and memory over a long run.
- No stale broker token after a switch.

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
