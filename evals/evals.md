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

What it proves: every route refuses what its classification says it
refuses, an account is changed only by its own sign-in, no outbound call
reaches a private address, no secret leaves the server, no input reaches a
query, a path, a template or a shell, and the response headers, cookies,
cross-origin rules and dependencies only move toward the standard.

| suite | tier | what it checks |
|---|---|---|
| `security` | hermetic | the hard gate: the route inventory, identity, open redirects, the client address, SSRF, secrets and injection |
| `security-hygiene` | hermetic | ratchets: headers, cookie flags, CORS and the Socket.IO origin, dependency pins, secrets kept in the browser, socket binds |
| `security-deps-live` | live | pip-audit and npm audit against the live advisory databases |

### The route inventory

`evals/security/routes.json` classifies every URL rule the built app serves,
keyed `"<endpoint> <rule>"`. The suite builds the whole app from `app.py`'s
own `create_app` in a scratch world (`app_world.py`: every blueprint, hook,
error handler, CSRF exemption and rate limit, and no thread, socket or broker
session), reads its URL map, and checks each route against its entry:

- `auth`: `session`, `session_or_device`, `device`, `api_key`, `bearer`,
  `webhook_secret`, `oauth_client`, `broker_callback`, `import_code`,
  `public` or `shadowed`; every kind but the first five carries a `why`,
  written once under `reasons` and named by each entry that shares it;
- `csrf`: `protected` or `exempt` with a `csrf_why`, for a route with a write
  method;
- `limits`: each method's rate limits exactly as the limiter applies them;
- `sensitive`: a route that takes a secret someone could guess (a password, a
  one-time code, a token in its address, an API key), which must be rate
  limited;
- `refusal`, `probe` and `issues` where a route needs them.

A route the app serves and the inventory lacks fails until it is classified:
run `python -m evals.security.inventory` to add it with a first guess and an
empty `why`, then write the reason. Each route then yields a case per check:
`route:<key>` (classified as served), `route-auth:<key>:<method>` (a request
without the credential, and for `/api/v1` one with a wrong key in a body that
passes validation, is refused), `route-csrf:<key>:<method>` (a signed-in
write with no CSRF token is refused unless exempt) and `route-limit:<key>`.
`public-shell-routes-serve-only-the-shell` compares every route public as the
React shell with `frontend/dist/index.html`, byte for byte.

### The other cases

| case | bug class | issues |
|---|---|---|
| `socket:<namespace>` | socket-accepts-without-session | |
| `identity-apikey-acts-on-the-signed-in-account`: `/apikey` and `/apikey/mode` naming another account change only the signed-in one | security-control-not-enforced | 2699 |
| `identity-no-write-route-acts-on-a-named-account`: every signed-in write route, sent a body naming a second account in every field an account goes by, leaves that account's rows unchanged | security-control-not-enforced | 2699 |
| `identity-handlers-outside-blueprints-take-no-account-from-the-request`: the REST and MCP handlers read no account from the body, query or headers (`test/test_identity_from_request_guard.py` covers `blueprints/`) | security-control-not-enforced | 2699 |
| `redirects-every-computed-target-is-listed`: every `redirect()` to a computed address is listed with why it stays on site | security-control-not-enforced | 1852 |
| `redirects-csrf-failure-stays-on-site`, `redirects-admin-rate-limit-stays-on-site`: the two error handlers that send the user back do not follow a foreign `Referer` | security-control-not-enforced | 1852 |
| `redirects-no-route-follows-a-foreign-address`: every GET route, signed in and out, given `next`, `redirect_uri` and the other usual names and a foreign `Referer`, stays on site | security-control-not-enforced | 1852 |
| `client-ip-forwarded-headers-ignored-without-a-proxy`, `client-ip-real-client-behind-a-trusted-proxy`, `client-ip-one-resolver` | client-ip-misresolved | 1682 |
| `client-ip-ban-refuses-local-and-gateway-addresses`, `client-ip-unban-lifts-at-once` | client-ip-misresolved | 2015 |
| `ssrf-<guard>-refuses-internal` for the Flow HTTP node, the page reader, the MCP sign-in, the engine egress proxy and the Slack and Discord webhook addresses: 66 notations of loopback, private, link-local, metadata, CGNAT and unique-local addresses (numeric, mapped, NAT64, 6to4, IDN, userinfo and the rest, in `ssrf_addresses.json`) are refused and the public ones allowed | ssrf-guard-bypass | |
| `ssrf-<guard>-rebinding`: a name that answers a public address and then 127.0.0.1 never reaches loopback | ssrf-guard-bypass | |
| `ssrf-<guard>-redirects`: a public address that redirects to a private one is not followed | ssrf-guard-bypass | |
| `ssrf-model-base-url-refuses-metadata`, `ssrf-mcp-connector-url-refuses-metadata`: every notation of a cloud metadata address is refused | ssrf-guard-bypass | |
| `secrets-broker-credential-names-listed`: every credential name the broker plugins send or receive is in `credential_fields.json` | secret-leak | 668, 1853, 1854 |
| `secrets-log-redaction-covers-broker-credentials`: each listed name, in JSON, query string, header and form body, is masked by the installed log filter | secret-leak | 668, 1853, 1854 |
| `secrets-log-redaction-misses-jkey`, `-token-pair`, `-enctoken`, `-broker-names`: the known misses, one case each | secret-leak | 668, 1854, 1853 |
| `secrets-canaries-stay-out-of-logs-rows-and-responses`: canaries planted through real requests are found in no log file, database row, response or error page | secret-leak | 1851, 1855 |
| `secrets-env-published-sample-values-replaced`, `secrets-env-older-sample-values-replaced`: start-up refuses every sample secret ever published | config-and-secrets-unvalidated | 1018 |
| `secrets-browser-storage-holds-no-key`: no zustand store persists an API key, token, password or secret to localStorage | secret-leak | 1849 |
| `secrets-encrypting-modules-listed`, `secrets-encrypted-columns-hold-no-plaintext`: every Fernet column holds no plain text in the raw database files | secret-leak | |
| `secrets-key-bearing-responses-listed`, `secrets-key-bearing-responses-no-store`: every answer that carries a key or token sends `Cache-Control: no-store` | secret-leak | 1850 |
| `injection-sql-built-from-text`, `injection-path-from-request-unchecked`, `injection-template-from-text`, `injection-shell-command`, `injection-code-from-data`: no request value reaches a sink unchecked, each exception listed in `injection_allowed.json` with its reason | injection-sink-unguarded | |
| `injection-sql-metacharacters-inert`, `injection-sql-metacharacters-no-server-error`: quotes and SQL keywords in every filter return no extra rows, change nothing and cause no server error | api-input-validation-gap | |
| `injection-path-traversal-refused`: 28 traversal forms through every GET route variable serve no file outside the route's folder | api-input-validation-gap | |
| `nothing-left-the-machine`: the network guard saw no connection beyond loopback | hermetic | |

The `security-hygiene` cases each report counts that the ratchets hold:

| case | counts | issues |
|---|---|---|
| `hygiene-security-headers` | `missing_headers`, `pages_not_reached` | 1014 |
| `hygiene-cookie-flags` | `missing_flags` | |
| `hygiene-cors-disabled-honoured` | `foreign_origin_allowed`, `cross_origin_outside_cors_py` | 1848, 1891 |
| `hygiene-socketio-foreign-origin` | `foreign_origin_connections` | |
| `hygiene-python-pins` | `unpinned`, `disagreements` | |
| `hygiene-frontend-lock` | `lock_misses` | |
| `hygiene-security-scans-can-fail` | `steps_that_cannot_fail`, `ecosystems_never_audited` | |
| `hygiene-csrf-switch-warns` | `silent_insecure_settings` | 1019 |
| `hygiene-socket-binds` | `wildcard_binds` | 1378 |
| `hygiene-pip-audit`, `hygiene-npm-audit` (live) | `vulnerabilities`, `packages_affected`; `critical`, `high`, `moderate`, `low`, `info` | |

The Socket.IO server is built with `cors_allowed_origins="*"`, and
`hygiene-socketio-foreign-origin` shows what that costs: a page on another
origin connects with the trader's cookie, receives the order, position and
session broadcasts on `/` and can subscribe on `/market`. The decision is to
allow the app's own origin only (`HOST_SERVER`, plus `CORS_ALLOWED_ORIGINS`
when CORS is on); native clients send no `Origin` and are unaffected.

| threshold | suite | kind | value | reason |
|---|---|---|---|---|
| every case passes | security | gate, hard | 100 percent, known failures aside | a route open without its credential, an account changed through another, a private address reached, a leaked secret or an injectable sink puts money or an account at risk |
| each hygiene count | security-hygiene | ratchet | never above the baseline, target 0 | existing gaps are recorded and may only fall |
| each audit count | security-deps-live | ratchet | never above the baseline, target 0 | a published vulnerability may only be fixed, never added |

The known failures in `evals/thresholds/security.json` are the open bugs this
suite found or proved, each with its issue, or "no issue yet" where none is
filed: the market holidays and timings routes that never check the key, the
depth route that never refuses a wrong key, the Telegram webhook with no
secret, the missing rate limits, the open redirects of #1852, the client
address of #1682 and #2015, four SSRF guard gaps, the log redaction misses of
#668, #1853 and #1854, the older sample pepper of #1018, the missing no-store
of #1850, the API key kept in localStorage (#1849) and the server errors on text
in numeric filters.

### Running

    python -m evals --area security --profile ci
    python -m evals --suite security --only "route-auth:api_v1.depth_depth /api/v1/depth/:POST"
    python -m evals --issue 1852
    python -m evals.security.inventory            add new routes to routes.json
    python -m evals.security.inventory --check    fail if a route is missing or stale
    OPENALGO_EVAL_LIVE=1 python -m evals --tier live --suite security-deps-live

The hermetic suites take about 110 s together, under `ci` and `local` alike
(the route checks about 18 s, the redirect sweep about 28 s). Every failure
names the file, line and function to change (or the guard, filter or setting
that decides it) and the case's `why` states the rule. In the scratch app a
broker call through the shared HTTP client is answered 503 by a stand-in, and
the WhatsApp client, whose network code is native and out of the guard's
sight, cannot be imported, so `nothing-left-the-machine` holds.

The eval worker masks every registered secret, and anything shaped like a
Bearer token, in each log record before a handler sees it. So the redaction
cases log a canary that is never registered, and the app's own filter is what
they judge; the hunt counts a canary's mask (`[secret <name>]`) in a log file
as the canary itself. A plain `Authorization: Bearer <token>` line is masked
by the worker whatever the app does, so its redaction is not judged here.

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
