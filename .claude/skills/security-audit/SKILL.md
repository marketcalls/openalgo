---
name: security-audit
description: Run OpenAlgo's periodic security audit across backend, frontend, database, cache, routes and dependencies, producing a dated xlsx report. Use for the monthly or twice-monthly review, before a release, after a dependency bump, or when the user asks for a security check, vulnerability scan, or audit report.
---

# OpenAlgo security audit

Run monthly (or twice monthly), and additionally before any release and after
any dependency bump.

```bash
uv run --with openpyxl python .claude/skills/security-audit/audit.py
```

Writes `tmp/security-audits/<YYYY-MM>/security_audit_<date>_<time>.xlsx`.
`tmp/` is gitignored and holds reports only — the script keeps its own scratch
files in the OS temp dir. Exit code is 0 when no CRITICAL/HIGH check is failing,
1 otherwise, so it drops into CI unchanged.

The script is **read-only**. It never rotates a key, edits config, or touches
the database, and the report never contains a secret value — only pass/fail, a
`sha256:` fingerprint, and a remediation pointer. That means the xlsx is safe to
share with someone helping you triage.

## What it covers

| Area | Checks |
| --- | --- |
| **Secrets** | `APP_KEY`/`API_KEY_PEPPER` present, full-entropy, and not a placeholder or a value once published in `.sample.env` (the list in `utils/env_check.py`); `FERNET_SALT` present, not the placeholder, and 32+ characters that decode as hex bytes (the test `database/auth_db.py` applies before it falls back to the public legacy salt); no credentials tracked in git or ever committed to its history; `detect-secrets` sweep against `.secrets.baseline` |
| **Runtime posture** | `FLASK_DEBUG` off; remote MCP never with debug; CSRF on; CSP enforcing (not report-only); CORS not wildcard-with-credentials; HTTPS; ngrok off; rate limits set |
| **Routes** | Every blueprint route checked for an authentication decorator (`@check_session_validity`, `@check_signed_in`, `@session_or_device` or `@device_only`; a rate limit alone does not count) against an allowlist of intentionally-public paths; state-changing routes reported separately; test/debug surfaces flagged; each `csrf.exempt` in `app.py` listed for review |
| **Auth** | Argon2 password hashing, API keys hashed with the pepper, session cleared on logout, login and reset rate limited |
| **Headers** | X-Frame-Options, X-Content-Type-Options, Referrer-Policy and Permissions-Policy in `csp.py`; HSTS in the `install/` nginx templates |
| **Strategy host** | `/python` strategies run in a subprocess started with `sys.executable`, no `shell=True`, no unread `PIPE`, filenames passed through `secure_filename` |
| **WebSocket proxy** | API-key verification before streaming; unauthenticated connections timed out |
| **Container** | Non-root `USER`, no secret `ENV`/`ARG`, `.env` never copied into the image |
| **Logging** | Log files not world-readable; the redaction filter covers keys, tokens, secrets and passwords |
| **Database** | File permissions; Fernet encryption of broker tokens; peppered API keys; NullPool (never StaticPool); engines created via `engine_factory`; backup presence |
| **Cache** | Every `LockedTTLCache` or `TTLCache` whose name suggests auth material, listed with its TTL, and none without a finite one; auth-change invalidation available; every module that creates a ZMQ `PUB` socket must `connect()` it, never `bind()` |
| **App invariants** | Session cookie flags, CSRF, security and CSP middleware, 404 tracking, session teardown and the log filter registered; one gunicorn worker and a loopback ZMQ host in `start.sh` |
| **Backend code** | eval/exec, `shell=True`, pickle/yaml deserialization, raw-SQL f-strings, path traversal, SSRF, open redirect, weak hashes, `verify=False`, missing HTTP timeouts |
| **Frontend** | `dangerouslySetInnerHTML`, `innerHTML`, `eval`/`new Function`, credentials in browser storage, hardcoded key literals, plain-http endpoints, source maps in `dist/`, `npm audit` |
| **Dependencies** | `uv.lock` present, no alternate package index, floating constraints counted; `pip-audit` (Python) and `npm audit` (JS), two separate ecosystems, both required |
| **Static analysis** | `bandit`, triaged rather than dumped |

## Reading the report

Seven sheets: **Summary**, **Findings** (colour-coded by status), **Code
patterns**, **Frontend patterns**, **Routes (unprotected)**, **Bandit
(triaged)**, **Manual review**.

Statuses mean different things and should be worked in this order:

- **FAIL** — a control is objectively wrong. Fix it.
- **ERROR** — a check could not run (usually a missing tool). Fix the tooling; an unrun check is not a pass.
- **REVIEW** — a pattern that is *often* fine and sometimes catastrophic. A human must look. This is where the real findings live.
- **WARN** — weaker posture, defensible depending on deployment.
- **PASS / SKIP** — no action.

**Do not treat counts as scores.** Bandit produces ~930 raw findings on this
repo and roughly 5 matter; the rest are asserts and `try/except/pass`. The
script does that triage for you and reports all three numbers so you can see the
ratio. Same for the route check: the report prints how many routes there are and
how many have no authentication decorator. Each one not on the allowlist is
drift until someone triages it: public by design goes on the allowlist with a
reason, anything else gets a decorator.

## Triage guidance for the recurring REVIEW items

**Raw SQL f-strings.** Most hits interpolate *table and column names* (SQLite
cannot parameterize those) from module-level literals in migration code, e.g.
`_migrate_mode_unique(ScalpingSLState, "scalping_sl_state")`, or build DuckDB
sequence statements in `database/historify_db.py`. The exception is the agent's
MCP query tool (`services/agent/tools/mcp_query.py`), which takes column names
from an MCP server's answer: each passes through `quoted()`, which doubles any
embedded quote, and the values travel as parameters. The check exists to catch
the day someone interpolates a request value. Trace each new hit to its source;
if it is neither a developer-controlled constant nor quoted as an identifier, it
is a real injection.

**Direct `create_engine` calls.** All in core `database/*.py` modules, which build
their SQLite engine with `poolclass=NullPool` directly and a pooled engine for
other databases. They bypass `engine_factory`, an FD-hygiene and availability
issue rather than a breach. Worth converging over time; see the `fd-audit`
skill.

**Credential caches.** The check lists each cache whose name suggests auth
material with its TTL as written (a TTL computed by a call, such as
`get_session_based_cache_ttl()` in `database/auth_db.py`, is shown as the call).
Broker tokens roll over at ~3 AM IST, so confirm no auth cache outlives that
boundary and that logout or revoke invalidates it.

**Unprotected routes.** Genuinely public ones (React SPA shells, `/login`,
`.well-known`, broker callbacks, token-authenticated webhooks and postbacks) are
on `PUBLIC_ROUTE_ALLOWLIST` in the script. When you add a legitimately public
route, add it there **with a reason** — that keeps the check meaningful instead
of noisy.

**detect-secrets candidates.** High false-positive rate on this repo. The
repository commits `.secrets.baseline` (the pre-commit hook reads it too), and
the audit reports only candidates absent from it. Add a false positive with
`detect-secrets scan --baseline .secrets.baseline`, label it with
`detect-secrets audit .secrets.baseline`, and commit the file; a candidate
labelled as a real secret stays reported until it is removed and rotated.

**Credentials in browser storage.** The check resolves a `setItem` key through
the named constant it is usually passed as, reads the stored value too, and
counts the credential fields of a zustand store wrapped in `persist()`, which is
written to localStorage whole. The current hit is
`frontend/src/stores/authStore.ts`: it persists the auth store, `apiKey`
included, under `openalgo-auth`. Any script on the page can read localStorage,
so an API key or auth token there is exposed to an XSS; keep it in memory or
leave it out with `partialize`. An OAuth state value is a fine use.

## Manual checks the script cannot do

The **Manual review** sheet lists twelve items that need a human and an
authenticated session — they are part of the audit, not optional extras. The
ones most specific to this platform:

- **Static IP whitelisting.** Confirm the broker portal still lists only this server's IP. Under the SEBI mandate stolen keys are unusable off-IP, but anything routed *through* this server still works — so server compromise, not key theft, is the threat that matters.
- **API keys.** Revoke keys for integrations no longer in use. TradingView/Chartink send keys in the body or query string and cannot set headers, so a stale key is a standing grant.
- **Network exposure.** Ports 5000/8765/**5555** must not be internet-reachable. ZMQ 5555 carries the raw tick feed with no authentication.
- **Webhook tokens.** Flow and strategy webhook URLs are bearer credentials — anyone holding the URL can trigger the strategy.
- **Pepper discipline.** Never hand-edit `API_KEY_PEPPER` on a populated database; it invalidates every password hash and encrypted token. Use `upgrade/rotate_pepper.py`.

## What the reviews keep finding

- **No key in a committed file.** Bruno collections, tests, examples and docs
  carry an empty `apikey` or read `OPENALGO_API_KEY`. A key that was ever
  committed stays in git history: it is revoked, not just deleted.
- **Mask a secret on the full text before truncating or excerpting it**, in a
  report, a log line or an error.
- **Compare addresses parsed**, with `ipaddress`, every embedded IPv4 included
  (`ipv4_mapped`, 6to4, NAT64), before any allow or deny decision.
- **A token never rides in a query string**, where it reaches access logs,
  browser history and `Referer`.
- **Owner-only permissions are applied after migrations run**, so a database a
  migration creates is not left world-readable.
- **An exception's text never goes into a response body**; the trader reads a
  sentence with the cause and the next action, and the log keeps the detail.

## Threat model this is calibrated to

OpenAlgo is **single-user and self-hosted**: one user, one broker session per
instance, no privilege escalation and no SaaS component. Server access equals
full control, which is why filesystem permissions, secret hygiene and network
exposure carry more weight here than classic multi-tenant concerns like IDOR or
role bypass. Weight your triage accordingly.

## Maintaining the script

Add a check by writing one function that calls
`add(check, severity, status, detail, remediation, evidence)` and wiring it into
`main()`. Keep three properties:

1. **Never print a secret** — use `fingerprint()`.
2. **Never write outside `tmp/security-audits/`** — scratch goes to `tempfile`.
3. **Give every finding a remediation**, not just a description. A finding
   nobody knows how to fix gets skipped next month.

When a REVIEW item is confirmed benign and will stay benign, encode that as an
allowlist entry or a narrowed pattern rather than re-triaging it every month.
