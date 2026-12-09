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
  to go. Raising one takes `--raise-ratchet` with a reason, and the scorecard
  flags it. This is how existing code reaches a hard gate without blocking
  every pull request on the first day.
- **known_failures**: case ids, each with a reason and an issue link. They are
  reported without failing the run, and a known failure that starts passing
  fails the run until it is removed from the list, as does one whose case the
  run no longer has. One whose case was skipped is reported only. A case for
  an open bug goes here with its issue number until the bug is fixed.

A `measurement` may be a glob (`*.p95`). A suite's own metrics are named as the
suite names them; a case's are `<case id>.<name>`.

A rule that finds nothing to check fails, whatever its kind: a gate or a pass
rate with no case run, a known failure whose case is gone, or a tolerance,
budget, regression or ratchet whose measurement the run did not make. A run
filtered with `--only` or `--issue` is exempt, since it left cases out on
purpose.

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
6. **Rerun and compare**: `python -m evals --compare <before> <after>`.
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

What it proves: every page follows [DESIGN.md](../DESIGN.md) in both themes
at six widths (360, 390, 768, 1024, 1440 and 1920px), its key pages show each
data state as designed, and a pull request cannot add a design gap that main
does not already have.

| suite | tier | what it checks |
|---|---|---|
| `design` | hermetic | the built app, every route against a fake backend, measured in Chromium against each DESIGN.md rule |
| `design-review` | live | opt-in: a model scores the key pages' screenshots against the pinned rubric, 3 runs per page and theme |

How it runs: `evals/design/suite.py` builds the frontend into
`frontend/design-eval/.build` (unminified, so components keep their names),
serves it on a free loopback port and renders every route through Playwright
(`frontend/design-eval/run/`). Every request goes to the fake backend in
`frontend/design-eval/fixtures/` or is refused: no other host, no live
OpenAlgo, no broker. Pages are laid out in pinned DejaVu faces, so a count
means the same on Windows and on the Linux CI runner. Each element is charged
to the React components that rendered it and their source files, read from
the fiber React keeps on every DOM node; DOM a library builds outside React
is charged to the component that hosts it. The rules themselves are pure
functions in `frontend/design-eval/measure/` with their own unit tests
(`npm run design:test`).

Before a page is read, running animations are finished or held at their
first frame, so a spinner is measured the same way on every run. Reduced
motion is read twice: once with every data read held, so skeletons and
spinners stay up, and once loaded. Chart internals are not measured: Plotly's
and the openalgo-charts widget's (`.oac-widget`), which set their own text
in the system UI font, so their layout differs by OS and a frontend change
cannot fix it.

Two runs of main on Windows gave the same gaps list. The same pass on Ubuntu
24.04 (WSL, Chromium 1228, the same build) found 3558 gaps to Windows' 3557,
none from the OS: one page read before its lazy chunk arrived from the slower
WSL disk, and a toast still up during one focus walk (toasts are now left
out of it). Raw violation counts still differ slightly by OS (for example
`target.touch` 450 on Windows, 470 on Linux, from wrapped button labels),
which is why the ratchets count gaps.

### Cases

| case | kind | bug class | issues |
|---|---|---|---|
| one per DESIGN.md rule: `layout.scroll`, `layout.overflow`, `layout.overlap`, `layout.align`, `contrast.text`, `contrast.non-text`, `focus.visible`, `target.min`, `target.touch`, `number.tabular`, `number.align`, `pnl.sign`, `motion.reduced`, `motion.duration`, `colour.token`, `radius.scale`, `shadow.scale`, `layer.scale`, `type.family`, `type.min`, `type.scale`, `type.sizes-per-view`, `type.weight`, `type.leading`, `type.measure`, `space.scale`, `icon.size`, `component.signature`, `action.primary` | gate, every page | design-consistency-gap | #427 #874 #1275 #1480 #1507 #1908 #2327 #2432 |
| `state.designed`, `density.rows`, `a11y.axe`, `optionchain.mirror` | gate, key pages | design-consistency-gap | #888 #891 #1005 #2532 |
| `new-gaps` | gate on the gaps list | design-consistency-gap | all nine of the class |
| `render.crash` | gate | | |
| `suite.coverage` | coverage | | |
| `visual-regression` | budget per baseline | design-consistency-gap | all nine of the class |
| `static-audit` | counts | design-consistency-gap | #874 #891 #1908 |

A rule case fails at its first violation. Its message counts the violations
and pages, quotes the rule from DESIGN.md and names the worst places, as a
reviewer would write them: `Change /positions: Badge
(src/components/ui/badge.tsx) in Positions (src/pages/Positions.tsx), 65 times
(dark, light, loaded, at 360 to 1920px): "NFO" 2.62:1, needs 4.5:1`.

The key pages are /login, /dashboard, /positions, /orderbook, /tradebook,
/holdings, /optionchain, /trading, /agent, /tools and /flow; the six that read
account data also render empty, loading and error.
The visual baselines are /login, /dashboard, /positions, /orderbook and
/optionchain at 1440, 768 and 390px in both themes
(`frontend/design-eval/baselines/`), compared as 4px block means so font
smoothing on another system does not count.

### Known failures and gaps

Every rule broken on main today is a known failure in
`evals/thresholds/design.json`, its reason naming the worst pages, the
components and the rule, with a date to fix it by. A known failure cannot see
a new break of its own rule, so two more checks hold the line:

- **`new-gaps`** fails when a component breaks a rule on a page where
  `evals/design/gaps.json` does not list it, and names the component, its
  file and the rule. The list is recorded from a full run with
  `python -m evals.design.gaps` and only shrinks.
- **The `*.gaps` ratchets** hold each rule's count of gaps (a component
  breaking it on a page) at the baseline. They count gaps, not violations,
  because the gap list comes out the same on every run, while a raw count
  can move by one when a page is read a frame earlier or later.

### Thresholds

| threshold | kind | value | reason |
|---|---|---|---|
| every case passes, known failures aside | gate (not hard) | 100 percent | a design gap costs a trader time and trust, not money |
| accessibility, trading data and layout `*.gaps` | ratchet | target 0 by 2027-03-31 | contrast, focus, targets, axe, motion, numbers, P&L, states and layout first |
| token, type, spacing, icon and component `*.gaps` | ratchet | target 0 by 2027-06-30 | the rest of DESIGN.md |
| `new-gaps.open_gaps` | ratchet | target 0 by 2027-06-30 | the gaps list only shrinks |
| `static-audit.*` | ratchet | target 0 by 2027-06-30 | the source counts of docs/design/ui-audit.md |
| `suite.coverage.unmocked_endpoints` | ratchet | target 0 | a page reading an endpoint with no fixture is measured half empty |
| `suite.coverage.measured` | budget | at least 260 renders | every route renders and is measured in both themes; a route that stops rendering drops it |
| `visual-regression.*.pixel_diff` | budget | at most 0.05 under ci, 0.005 under local | a moved, resized or recoloured element on a key page |

### Running it

```bash
uv run python -m evals --area design --profile ci     # what CI runs
cd frontend && npm run design:test                    # the rules' unit tests
DESIGN_EVAL_ONLY=positions npm run design:eval        # a few pages, from frontend/
npm run design:eval -- --shard=1/4                    # one shard, as CI runs it
npm run design:merge -- <run folder>                  # fold the shards' renders together
```

### When CI runs it

Rendering every page takes minutes, so CI runs the suite only when a change
can move what it measures: anything under `frontend/`, `evals/design/` or
`evals/common/` (the framework it runs on), `evals/thresholds/design.json`,
`evals/baselines/design.json`, `DESIGN.md`, or `.github/workflows/ci.yml`.
`design-eval-changes` decides, by diffing against the pull request's base
(or, on a push to main, the previous head). A backend-only change cannot
alter a rendered page, so it skips the suite.

When it runs, four `design-eval-shard` jobs on ubuntu-24.04 each build the
frontend and render a quarter of the pages with Playwright's `--shard`. The
first shard also saves the static audit. The `design-eval` job then merges
the shards' renders with `npm run design:merge` (Node alone, no install),
scores them with `python -m evals --area design --profile ci --option
run_dir=<folder>`, and uploads the report. `design-eval` is the required
check: it always reports, passes at once when nothing relevant changed, and
fails when the suite fails or any shard did not finish.

Expected wall time when it runs is about 6 to 7 minutes: about 2.5 minutes
of setup and 2.5 minutes of rendering per shard (66 renders each at three
workers), then a minute to merge and score. One job doing all 264 renders
would take about 12 to 13 minutes. The judged review never runs in CI.

If the gaps list or the baseline ever has to be recorded again, record it
from the CI report's `evidence/design/` folder, so it matches the machine
that judges pull requests. The `design-loop` skill
(`.claude/skills/design-loop/SKILL.md`) is the fix loop that uses it.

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
