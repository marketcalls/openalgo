# Chart Sync track: server store

One of three chart sync tracks built at the same time
([chart-sync-plan.md](chart-sync-plan.md)). This track builds the server's
store, the strict reader of the credentials the server holds, the web's save
and summary routes and the device view's reply logic. It needs nothing from
device sign-in and shares no file with the
[server modules](chart-sync-track-server-modules.md) or
[web](chart-sync-track-web.md) tracks.

Read first: [chart-sync.md](chart-sync.md) sections "The server format" (with
"Limits", "Secrets never reach the store", "Credentials the server holds" and
"Versioning and compatibility"), "Store and data model" (with "Merge rules"
and "The write"), "Device read API", "Runtime constraints" and "Migration and
backwards compatibility"; the second review's table in "Review resolution";
the plan's "Before starting", "Shared interfaces" and "Test conventions";
CLAUDE.md in full (eventlet and gthread rules, NullPool, the cooperative
SQLite retry, migrations, fd-audit, messages for traders, flaky tests).

## Setup

- Branch `feat/chart-sync-server-store`, worktree
  `/Users/openalgo/openmobile/openalgo-chartsync-server-store` (it exists),
  `.venv` and `frontend/node_modules` linked from
  `/Users/openalgo/openmobile/openalgo-chartsync`.
- **First, `git merge feat/chart-sync`** into the track branch: it brings this
  revision of the docs and `test/fixtures/chart_sync/versions.json`, and
  touches no track file.
- Never touch `/Users/openalgo/openmobile/openalgo` or any `openalgo-deviceauth*`
  worktree; never start anything on ports 5000 or 8765; never push.
- Commits: Conventional Commits, no emojis, last line
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Changes to a
  committed task are new commits on the branch, never a rewrite of history.

## Already on the branch, and what this revision changes

| Task | Commit | Changes (plan task "Changes in this revision") |
|---|---|---|
| A1 document checks | `f5481fc2d` | The wider name rule; credentials as values and names (`removed_credentials`); only the envelope is a 400, every part inside is skipped with a reason (`invalid`, `unsupported_version`, `too_large`); 413 over 1,000 entries or 250,000 nodes; the context inside `workspace_sha`; `custom_ids` and `acked_at`; constants pinned to `versions.json`; `scrub()` exported |
| A2 database | `e56426fe1` | `save_transaction` with `BEGIN IMMEDIATE`; one executemany upsert; `read_entry_meta` by keys with `bytes` and `empty`; `non_empty_bytes`; `drawings_bytes` from a `SUM`; new columns `scrub_version`, `custom_ids`, `custom_ids_sha`, `contexts_pruned`; index `(username, empty, bytes)`; `rescrub_rows` |
| A3 migration | `13e6b0b9c` | Out of `REQUIRED_MIGRATIONS`; `("Chart Sync DB", …)` in `app.py`'s `db_init_functions`; adds the new columns and index to a table the earlier build created |

A4 to A9 are to build, to this revision.

## Requirements

1. **Parse a save safely, and refuse only the envelope** (A1). One request is
   at most 1 MiB (a JSON 413 `request_too_large` before parsing) and 1,000
   entries; `NaN`/`Infinity` refused; a `RecursionError` from `json.loads` is
   a 400 with a sentence; the tree is walked iteratively (250,000 nodes; depth
   64 per part). Everything inside a valid envelope is decided per part: a bad
   entry, an unknown drawings version, an oversize or too-deep part is skipped
   with its reason and the rest of the save goes on. Canonical JSON is
   `sort_keys`, compact separators, `ensure_ascii=True`, `allow_nan=False`.
2. **Never store a secret** (A1, A9). Remove members whose normalised name is
   in the library's list, contains `token`, `secret`, `password`, `passwd`,
   `passphrase`, `apikey`, `privatekey`, `credential` or `webhook`, or equals
   `pin`, `mpin`, `totp`, `otp`, `jwt` or `bearer`; remove every credential the
   server holds as a value (becomes `""`) and as a member name (member removed);
   count both, log the counts once per save at WARNING, never a value.
3. **Read credentials strictly** (A9). `utils/chart_sync/credentials.py`:
   every kind in the design's table, read on each call with no cache, by
   selecting ciphertexts itself; any database error or value that does not
   decrypt raises `CredentialsUnavailable`; "no row" is no pattern; values
   split on `:::`, parts under 8 characters dropped; nothing ever logs, reprs or
   raises a value. It edits none of the database modules it reads.
4. **Two tables, created at startup and by the migration** (A2, A3), exactly as
   "Store and data model" says; NullPool engine; session registered in
   `utils/db_sessions`; reads that need only hashes never select a text column;
   the migration idempotent with `--status`, in `MIGRATIONS` last and **not** in
   `REQUIRED_MIGRATIONS`; `init_db()` in `db_init_functions`.
5. **Save per part under the write lock** (A4, A5). `BEGIN IMMEDIATE` before
   the read (head row `FOR UPDATE` on other dialects), the compare-and-set as
   the guard, three attempts then 409; the merge rules with the body's context
   applied first; `first_run` with `taken`/`kept` and the `acked_at` rule;
   `mirror` with `present`; budgets from `SUM(bytes)` read in the transaction;
   eviction and `over_budget`; pruning that never touches `grid`; contexts seen
   when on screen or carrying entries; `contexts_pruned` for the summary;
   `removed` in the reply; one executemany upsert; nothing changed stores
   nothing and keeps the revision; missing tables are `ChartSyncUnavailable`,
   logged once. `devices_reading()` returns `False` (D3 wires it later).
6. **The device view's reply** (A6), as a plain function: version negotiation;
   entries chosen by budget in the design's order from `workspace_panes`
   without parsing the workspace; rows below `SCRUB_VERSION` rescrubbed before
   the ETag (on the 304 path too); a content-addressed ETag with the version
   and `custom_ids_sha`; 304 from metadata only; 200 joined from stored texts
   without parsing, with `custom_ids`; the outgoing search for every
   credential, raw and JSON-escaped, with one rescrub and then 503; gzip once
   per ETag in a `LockedTTLCache`; headers as listed. It takes the manifest and
   the credentials as parameters and imports nothing from
   `services/chart_sync_modules.py`.
7. **Web routes** (A7): `PUT /chart-sync/api/state` and
   `GET /chart-sync/api/summary`, session plus global CSRF, `Authorization`
   ignored (never read, never refused), credentials read first (503
   `check_unavailable`), rate limits, error handlers for 400, 404, 405, 413,
   429, 500 and 503 in `{"status": "error", "message", "reason"}` shape, a
   `CSRFError` answered with `reason: "csrf"` (the blueprint's 400 handler is
   found before the app's, so it must do this itself), 500 after
   `logger.exception`, JSON 404s returned and never `abort()`;
   `/chart-sync/api/` added to the JSON namespaces of `app.py`'s 404 handler;
   the blueprint registered in `app.py`.
8. **Remote MCP unchanged** (A8): file pins against the merge base and MCP's
   authorization-server metadata unchanged.
9. **Runtime:** no `asyncio`, no threads or executors in request code; correct
   under eventlet, gthread and the development server; every message a trader
   can read is a sentence with no status code, field path or exception name.

## Files this track owns

Created: `utils/chart_sync/__init__.py`, `utils/chart_sync/document.py`,
`utils/chart_sync/credentials.py`, `database/chart_sync_db.py`,
`upgrade/migrate_chart_sync.py`, `services/chart_sync_service.py`,
`blueprints/chart_sync.py`, `test/test_chart_sync_document.py`,
`test/test_chart_sync_credentials.py`, `test/test_chart_sync_db.py`,
`test/test_migrate_chart_sync.py`, `test/test_chart_sync_service.py`,
`test/test_gthread_chart_sync.py`, `test/test_chart_sync_state_reply.py`,
`test/test_chart_sync_web_routes.py`, `test/test_chart_sync_mcp_unchanged.py`.

Edited: `utils/db_sessions.py`, `upgrade/migrate_all.py`, `app.py` (only: the
blueprint import and registration, the 404 handler's namespace tuple, and the
`("Chart Sync DB", …)` entry with its import in `db_init_functions`).

Read only: `test/fixtures/chart_sync/*.json` (fixed by the design; if one looks
wrong, stop and ask), `database/auth_db.py`, `database/broker_keys_db.py`,
`database/telegram_db.py`, `database/alert_channels_db.py`,
`database/__init__.py`, `limiter.py`, `utils/thread_safe_cache.py`,
`utils/session.py`, `blueprints/custom_indicators.py` (its `_SAFE_NAME`, read
as text by a test).

Not touched: anything under `frontend/`, `services/chart_sync_modules.py`,
`docs/`, `utils/device_auth/` (it does not exist on this branch), MCP files,
the database modules above.

## Interfaces

Produces (other tracks and the deferred tasks rely on these exactly):

```python
# utils/chart_sync/document.py
parse_save_request(raw: bytes, *, secrets: Sequence[str] = ()) -> SaveRequest
scrub(value, secrets: Sequence[str]) -> tuple[object, int, int]
canonical_json(value) -> str; sha256_hex(text: str) -> str
instrument_key(exchange: str, symbol: str) -> str
class ChartSetupError(Exception): status: int; reason: str; message: str
SCRUB_VERSION: int; ACCEPTED_VERSIONS: dict[str, tuple[int, ...]]

# utils/chart_sync/credentials.py
KINDS; class CredentialsUnavailable(Exception)
@dataclass(frozen=True) class Credentials: patterns: tuple[tuple[str, str], ...]; def values(self) -> tuple[str, ...]
account_credentials(username: str) -> Credentials

# services/chart_sync_service.py
save(username, request, *, openalgo_version, now=None) -> SaveResult
summary(username) -> dict   # store_id, revision, saved_at, writer_id, devices_reading, pruned_contexts
devices_reading(username) -> bool   # False until D3
class ChartSyncUnavailable(Exception)
negotiate_version(v: str | None) -> int
state_reply(username, *, manifest: dict, manifest_digest: str, credentials: Sequence[str],
            version: int, budget: int | None, if_none_match: str | None,
            accept_encoding: str | None) -> tuple[int, dict[str, str], bytes]
etag_matches(header: str | None, current: str) -> bool

# HTTP
PUT /chart-sync/api/state     body and reply as chart-sync.md "What a save contains" and "Merge rules"
GET /chart-sync/api/summary   {"status": "success", "data": {store_id, revision, saved_at, writer_id,
                               devices_reading, pruned_contexts}}
errors                         {"status": "error", "message", "reason"?}: 400 malformed|csrf, 413 request_too_large,
                               503 check_unavailable|unavailable, 409, 429, 401, 500
```

Consumes: the ciphertext columns and Fernet objects of `database.auth_db`,
`database.broker_keys_db`, `database.telegram_db` and
`database.alert_channels_db` (read only), `database.engine_factory.create_db_engine`,
`utils.session.check_session_validity`, the app's `CSRFProtect` and `limiter`,
`utils.thread_safe_cache.LockedTTLCache`, the fixtures.

## Tests that prove it

The plan's "Tests that prove it" for A1 to A9, in full. The ones that pin the
reviews' findings and must not be weakened:

Second review:

- `botToken`, `apiToken`, `brokerApiKey`, `x-api-key`, `telegram_bot_token`,
  `apiKeyValue`, `webhookUrl`, `totp` and `pin` are removed at every depth; a
  credential as a value and as a member name is removed and counted; a row at
  `scrub_version` 1 is rescrubbed before it is served, on the 304 path too; a
  credential that reaches an assembled reply is removed or answered 503
  (findings 1, 2);
- the credential reader raises for a database error and for a value that does
  not decrypt, and then the PUT is a 503 `check_unavailable` that stores nothing
  (findings 2, 16, 23);
- a context change alone is a stored change; `delete_contexts` naming the
  stored on-screen context is honoured when the body's context differs
  (finding 4);
- one bad entry, a version 4 entry and a too-deep entry are skipped while the
  rest of the body stores; only the envelope is a 400 (findings 8, 17, 21);
- `ACCEPTED_VERSIONS` and `SCRUB_VERSION` equal `versions.json` (finding 17);
- `grid` is never pruned or dropped; a context carrying entries counts as seen;
  the reply lists `removed` and the summary `pruned_contexts` (finding 12);
- `drawings_bytes` equals `SUM(bytes)` after every mode, prune and eviction
  (finding 13);
- 1,000 entries run one upsert statement, under a 500 ms ceiling; 1,001 are a
  413 (finding 14);
- eight concurrent saves under real threads lose nothing and none answers 409,
  in twenty repetitions (finding 15);
- `first_run` with `acked_at` restores the newer acknowledged copy in either
  order (finding 18);
- a missing CSRF token is a JSON 400 `reason: "csrf"` (finding 21);
- the migration is not in `REQUIRED_MIGRATIONS`, `db_init_functions` names
  `Chart Sync DB`, and missing tables are a quiet 503 logged once
  (findings 11, 22).

First review:

- the lone surrogate of `put_replace.json` stores and round-trips; 100,000
  nested `[` is a 400, not a 500 (finding 6);
- a body of 1 MiB plus one byte is a JSON 413 without reading the stream
  (findings 5, 16, 24);
- `viewport` and `barSpacing` are gone and two bodies differing only in
  `activePaneId` store nothing the second time and keep the revision
  (findings 7, 23);
- a write that loses the compare-and-set changes no row in either table, and
  reads that need only hashes select no text column (findings 18, 26);
- `first_run` onto a stored setup lists the differing entries in `kept`
  (finding 12); `null` deletes, empty documents do not count, pruning and
  eviction never refuse a workspace (findings 11, 17);
- the `store_id` is minted on insert and every ETag changes with it and with
  content at the same revision (findings 10, 19);
- the 304 path reads no text column; gzip decompresses to the plain body
  (finding 21);
- the PUT with an added `Authorization: Bearer` header still saves (finding 27);
- 404, 413, 429, 500 and 503 are JSON, nothing redirects, and a view's own 404
  is not counted by `Error404Tracker` (finding 20);
- MCP files unchanged and MCP metadata without `read:charts` (finding 28).

Before the last commit: `uv run ruff check` and `uv run ruff format` on the
changed files, `uv run pytest test/test_chart_sync_*.py test/test_migrate_chart_sync.py -v`,
the gthread suite command from CLAUDE.md with `-rfs` on Linux or WSL (or state
plainly that it could not run here), and the `fd-audit` skill on the database
and credential-reader changes.

## Done

The three revision commits for A1 to A3 and the commits of A4 to A9 on
`feat/chart-sync-server-store`, every test above passing, nothing pushed, and a
short note to the controller with the branch, the commits and anything in the
design that turned out wrong.
