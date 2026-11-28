# Chart Sync track: server store

One of three chart sync tracks built at the same time
([chart-sync-plan.md](chart-sync-plan.md)). This track builds the server's
store, the web's save and summary routes and the device view's reply logic.
It needs nothing from device sign-in and shares no file with the
[server modules](chart-sync-track-server-modules.md) or
[web](chart-sync-track-web.md) tracks.

Read first: [chart-sync.md](chart-sync.md) sections "The server format", "Store
and data model", "Device read API" and "Runtime constraints"; the plan's
"Before starting", "Shared interfaces" and "Test conventions"; CLAUDE.md in
full (eventlet and gthread rules, NullPool, migrations, fd-audit, messages for
traders).

## Setup

- Branch `feat/chart-sync-server-store` from `feat/chart-sync`, worktree
  `/Users/openalgo/openmobile/openalgo-chartsync-server-store`, `.venv` and
  `frontend/node_modules` linked from `/Users/openalgo/openmobile/openalgo-chartsync`.
- Never touch `/Users/openalgo/openmobile/openalgo` or any `openalgo-deviceauth*`
  worktree; never start anything on ports 5000 or 8765; never push.
- Commits: Conventional Commits, no emojis, last line
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Requirements

1. **Parse a save safely** (plan A1). One request is at most 1 MiB, refused
   with a JSON 413 `request_too_large` before parsing. `NaN`/`Infinity`
   refused; a `RecursionError` or `ValueError` from `json.loads` is a 400 with a
   sentence; the tree is walked iteratively (250,000 nodes, depth 64). Private
   names are removed at any depth with the library's list and normalisation
   (memoised); any string value containing the account's API key becomes `""`.
   `chart.alerts`, `chart.drawings`, `chart.viewport` and `chart.barSpacing`
   are removed from every pane. Contexts `grid | draft | ws:<16 hex>`, pane ids
   `^[A-Za-z0-9_-]{1,32}$`, instrument keys as the design says. Canonical JSON
   is `sort_keys`, compact separators, **`ensure_ascii=True`**, `allow_nan=False`,
   so a lone surrogate stores. A workspace over 512 KiB and a drawings document
   over 512 KiB are skipped and reported, never refusing the request.
   `workspace_sha` is computed without `activePaneId`.
2. **Two tables** (A2, A3): `chart_sync_state` (head, with `store_id` minted on
   insert) and `chart_sync_drawings` (one row per document), exactly as the
   design's "Store and data model"; NullPool engine; session registered in
   `utils/db_sessions`; reads that need only hashes never select a text column;
   one transaction per save with the head's compare-and-set first. Migration
   `upgrade/migrate_chart_sync.py` (idempotent, `--status`), registered last in
   `MIGRATIONS` and in `REQUIRED_MIGRATIONS`; `init_db()` creates the tables
   too.
3. **Save per entry under a revision** (A4, A5): the design's merge rules
   (`replace`, `first_run` with `taken`/`kept`, `mirror` with `present`, `null`
   deletes, `delete_contexts`), "nothing changed stores nothing and keeps the
   revision", budgets and pruning (non-empty only; 2,000 per `(context, pane)`,
   8 MiB per user, 16 contexts; empty documents after 30 days; contexts not on
   screen for 90 days; eviction oldest first, never an entry of the request or
   a current instrument on screen; a drawings budget never refuses a
   workspace), three compare-and-set attempts then 409. `devices_reading()`
   returns `False` (D3 wires it later).
4. **The device view's reply** (A6), as a plain function: entries chosen by
   budget in the design's order from `workspace_panes` without parsing the
   workspace; a content-addressed ETag; 304 from metadata only; 200 joined from
   stored texts without parsing; gzip once per ETag in a `LockedTTLCache`;
   headers as listed. It takes the manifest as a parameter and imports nothing
   from `services/chart_sync_modules.py`.
5. **Web routes** (A7): `PUT /chart-sync/api/state` and
   `GET /chart-sync/api/summary`, session plus global CSRF, `Authorization`
   ignored (never read, never refused), rate limits, error handlers for 400,
   404, 405, 413, 429 and 500 in `{"status": "error", "message"}` shape (500
   after `logger.exception`), JSON 404s returned and never `abort()`;
   `/chart-sync/api/` added to the JSON namespaces of `app.py`'s 404 handler;
   the blueprint registered in `app.py`. The API key passed as a secret comes
   from `database.auth_db.get_api_key_for_tradingview(username)`.
6. **Remote MCP unchanged** (A8): file pins against the merge base and MCP's
   authorization-server metadata unchanged.
7. **Runtime:** no `asyncio`, no threads or executors in request code; correct
   under eventlet, gthread and the development server; every message a trader
   can read is a sentence with no status code, field path or exception name.

## Files this track owns

Created: `utils/chart_sync/__init__.py`, `utils/chart_sync/document.py`,
`database/chart_sync_db.py`, `upgrade/migrate_chart_sync.py`,
`services/chart_sync_service.py`, `blueprints/chart_sync.py`,
`test/test_chart_sync_document.py`, `test/test_chart_sync_db.py`,
`test/test_migrate_chart_sync.py`, `test/test_chart_sync_service.py`,
`test/test_gthread_chart_sync.py`, `test/test_chart_sync_state_reply.py`,
`test/test_chart_sync_web_routes.py`, `test/test_chart_sync_mcp_unchanged.py`.

Edited: `utils/db_sessions.py`, `upgrade/migrate_all.py`, `app.py` (blueprint
registration and the 404 handler's namespace tuple only).

Read only: `test/fixtures/chart_sync/*.json` (fixed by the design; if one looks
wrong, stop and ask), `database/auth_db.py`, `limiter.py`,
`utils/thread_safe_cache.py`, `utils/session.py`.

Not touched: anything under `frontend/`, `services/chart_sync_modules.py`,
`docs/`, `utils/device_auth/` (it does not exist on this branch), MCP files.

## Interfaces

Produces (other tracks and the deferred tasks rely on these exactly):

```python
# utils/chart_sync/document.py
parse_save_request(raw: bytes, *, secrets: Sequence[str] = ()) -> SaveRequest
canonical_json(value) -> str; sha256_hex(text: str) -> str
instrument_key(exchange: str, symbol: str) -> str
class ChartSetupError(Exception): status: int; reason: str; message: str

# services/chart_sync_service.py
save(username, request, *, openalgo_version, now=None) -> SaveResult
summary(username) -> dict        # store_id, revision, saved_at, writer_id, devices_reading
devices_reading(username) -> bool   # False until D3
state_reply(username, *, manifest: dict, manifest_digest: str, budget: int | None,
            if_none_match: str | None, accept_encoding: str | None
            ) -> tuple[int, dict[str, str], bytes]
etag_matches(header: str | None, current: str) -> bool

# HTTP
PUT /chart-sync/api/state     body and reply as chart-sync.md "What a save contains" and "Merge rules"
GET /chart-sync/api/summary   {"status": "success", "data": {store_id, revision, saved_at, writer_id, devices_reading}}
```

Consumes: `database.auth_db.get_api_key_for_tradingview`, `database.engine_factory.create_db_engine`,
`utils.session.check_session_validity`, the app's `CSRFProtect` and `limiter`,
`utils.thread_safe_cache.LockedTTLCache`, the fixtures.

## Tests that prove it

The plan's "Tests that prove it" for A1 to A8, in full. The ones that pin the
review's findings and must not be weakened:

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
- 404, 413, 429 and 500 are JSON, nothing redirects, and a view's own 404 is not
  counted by `Error404Tracker` (finding 20);
- MCP files unchanged and MCP metadata without `read:charts` (finding 28);
- the API key in a setting is removed and counted, never logged (finding 3).

Before the last commit: `uv run ruff check` and `uv run ruff format` on the
changed files, `uv run pytest test/test_chart_sync_*.py test/test_migrate_chart_sync.py -v`,
the gthread suite command from CLAUDE.md with `-rfs` on Linux or WSL (or state
plainly that it could not run here), and the `fd-audit` skill on the database
change.

## Done

All eight commits of A1 to A8 on `feat/chart-sync-server-store`, every test
above passing, nothing pushed, and a short note to the controller with the
branch, the commits and anything in the design that turned out wrong.
