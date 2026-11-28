# Chart Sync Implementation Plan (server and web)

The design is [chart-sync.md](chart-sync.md); read it first. The app side has
its own plan in [chart-sync-mobile.md](chart-sync-mobile.md#tasks). This plan
builds the server and web side in 15 tasks, each reviewable on its own and each
ending in its own commit.

## Before starting

- Branch `feat/chart-sync`, in its own worktree, based on `feat/device-auth`.
  Tasks 1 to 7 and 10 to 13 need nothing from device sign-in. Tasks 8 and 9 use
  `utils/device_auth/guard.py`, `scopes.py`, `clients.py` and
  `blueprints/device_oauth.py`, which device-auth tasks 1, 13 and 14 create:
  rebase onto the implemented `feat/device-auth` before starting them, and do
  not edit those files on `feat/device-auth` itself.
- Never touch a checkout that serves a live OpenAlgo, never stop or call that
  server, never run a second instance on its ports. A scratch instance (task 15)
  uses its own `.env` with `FLASK_PORT=5200`, `WEBSOCKET_PORT=8965`,
  `ZMQ_PORT=5755` and its own `DATABASE_URL`.
- `gh run list --workflow CI --branch main`: main must be green before the
  first commit (CLAUDE.md).
- `uv sync`; always `uv run …`. `cd frontend && npm ci` for the web tasks.

## Test conventions used throughout

The same as [device-auth-plan.md](device-auth-plan.md#test-conventions-used-throughout):
flat `test/test_*.py`, minimal Flask apps registering only the blueprint under
test, sessions through `client.session_transaction()`, CSRF tests with
`WTF_CSRF_ENABLED` on and `CSRFProtect`, database tests on a `tmp_path` SQLite
file with the module's `engine` and `db_session` monkeypatched, module caches
cleared in an autouse fixture, races staged at the write (patch the function
that runs the `UPDATE` to run the competitor first) or with a
`threading.Barrier` in a `test/test_gthread_*.py` file, repository files read
with `encoding="utf-8"`. Frontend: Vitest files next to the code, `npx vitest
run <file>`, `npx biome check <files>`; never stage `frontend/dist/`
(`git add -A -- . ':!frontend/dist'`). Python lint: `uv run ruff check` and
`uv run ruff format`. Conventional Commits, no emojis.

---

## Task 1: Document checks and canonical JSON

**Files:** `utils/chart_sync/__init__.py`, `utils/chart_sync/document.py`,
`test/test_chart_sync_document.py`.

**Interface:**

```python
FORMAT = "openalgo.chart-setup"; VERSION = 1
LIMITS: dict[str, int]       # body 8 MiB, workspace 5 MiB, nodes, depth, panes 16,
                             # instruments 2000, drawings doc 1_000_000, stored 32 MiB, prefs 64 KiB
PRIVATE_NAMES: frozenset[str]  # openalgo-charts@2.7.5 src/workspace/json.ts:22-27, verbatim

class ChartSetupError(Exception):
    status: int          # 400 or 413
    message: str         # a sentence for a trader

@dataclass(frozen=True)
class SaveRequest:
    mode: Literal["replace", "first_run"]
    base_revision: int | None
    writer: str
    library: str
    workspace: dict
    drawings: dict[str, dict[str, dict]]
    preferences: dict
    removed_private: int     # how many private names were stripped

def parse_save_request(raw: bytes) -> SaveRequest
def canonical_json(value) -> str     # sort_keys, separators=(",", ":"), ensure_ascii=False, allow_nan=False
def sha256_hex(text: str) -> str
def instrument_key_ok(key: str) -> bool
```

`parse_save_request` decodes with `json.loads(parse_constant=…)` refusing
`NaN`/`Infinity`, walks the tree once counting nodes and depth and stripping
private names (lower case, `[^a-z0-9_]` and `_` removed, as the library does),
deletes `chart.alerts` and `chart.drawings` from every pane, checks the
workspace shape (object; `panes` 1 to 16 objects with unique string `id` of 1
to 100 characters; `activePaneId` names one; `layout` and `sync` objects),
each drawings document (`version` 2 or 3, `drawings` a list), instrument keys
(`^(?:[A-Za-z0-9\-_.!~*'()%]{1,100}:)?[A-Za-z0-9\-_.!~*'()%]{1,100}$`, total
at most 200), `preferences` (only `timeframes`, a `{version: 1, favorites,
custom}` object), `writer` (`^[A-Za-z0-9_-]{8,32}$`) and `library`
(`^\d+\.\d+\.\d+$`).

**Tests that prove it:** a full valid body parses; each limit one past its
value refuses with 413 and the sentence naming the limit, one under passes;
`NaN`, `Infinity`, a non-object root, a duplicate pane id, an
`activePaneId` naming no pane, drawings version 1 and an instrument key with a
space or two colons are 400; `apikey`, `API_KEY`, `access-token`, `armed` and
`oneClick` are removed at depth 1, inside an indicator's settings, inside a
drawing's `props` and inside an array, and `removed_private` counts them;
`alerts` and `drawings` inside a pane's `chart` are gone; `canonical_json` of
two orderings of the same object is identical; no message contains a status
code, a field path or an exception name.

**Commit:** `feat(chart-sync): validate and normalise a chart setup document`

## Task 2: Database module

**Files:** `database/chart_sync_db.py`, `utils/db_sessions.py` (register the
session), `test/test_chart_sync_db.py`.

**Interface:**

```python
class ChartSyncState(Base): ...   # the design's table
def init_db() -> None
def read_state(username: str) -> StoredState | None        # every column
def read_revision(username: str) -> int                    # 0 when no row; never loads `document`
def write_state(username: str, expected_revision: int, *, document: str,
                drawings_index: str, writer_id: str, writer_library: str,
                writer_openalgo: str) -> bool               # compare-and-set; False when it lost
```

`write_state` inserts when `expected_revision == 0` (an `IntegrityError` is a
lost race, returns False) and otherwise runs `UPDATE … SET revision =
revision + 1 … WHERE username = :u AND revision = :expected`, True only when
one row changed. Engine from `create_db_engine()` (NullPool).

**Tests that prove it:** insert then read; a second insert at revision 0
returns False; an update at the stored revision returns True and the revision
grows by one; an update at a stale revision returns False and changes nothing;
`read_revision` issues a query that does not select `document` (inspect the
compiled SQL); the session is in `utils/db_sessions` and released by the
teardown.

**Commit:** `feat(chart-sync): chart setup table with compare-and-set writes`

## Task 3: Migration

**Files:** `upgrade/migrate_chart_sync.py`, `upgrade/migrate_all.py`
(`MIGRATIONS` and `REQUIRED_MIGRATIONS`), `test/test_migrate_chart_sync.py`.

**Tests that prove it:** on a copy of a populated `openalgo.db` without the
table the script creates it; a second run changes nothing and exits 0;
`--status` reports present or missing; `migrate_all.py` lists the script once,
after the device-auth migration; no other table is touched (row counts before
and after).

**Commit:** `feat(chart-sync): migration for the chart setup table`

## Task 4: Store service: merge, revision, ETag

**Files:** `services/chart_sync_service.py`, `test/test_chart_sync_service.py`.

**Interface:**

```python
@dataclass(frozen=True)
class SaveResult: revision: int; saved_at: datetime; applied: Literal["all", "drawings_only"]
def save(username: str, request: SaveRequest, *, openalgo_version: str, now=None) -> SaveResult
def state_etag(revision: int, manifest_digest: str) -> str          # '"cs1-<rev>-<16 hex>"'
def etag_matches(header: str | None, current: str) -> bool          # RFC 9110 weak comparison, lists, *
def state_body(username: str, manifest: dict) -> tuple[str, str]    # (JSON text, etag); stored JSON spliced in
def summary(username: str) -> dict                                  # revision, saved_at, writer_id
```

`save` reads, merges per the design's rules (replace; first_run when empty;
first_run onto an existing setup adds only missing entries and keeps workspace
and preferences), refuses a merged document over 32 MiB, updates
`drawings_index` (`sha256` per entry, `changed_at` set only when the hash
changed), and writes with `write_state`; on a lost write it re-reads and merges
again, three attempts, then raises a 409 `ChartSetupError` with the design's
sentence.

**Tests that prove it:** replace keeps an entry the body does not mention;
replace with an emptied entry stores the empty document and moves its
`changed_at`; an unchanged entry keeps its `changed_at`; first_run on an empty
store stores everything with `applied="all"`; first_run on a stored setup keeps
the workspace and preferences, adds a new instrument, does not replace an
existing one, `applied="drawings_only"`; revision grows by exactly one per save;
**race at the write:** `write_state` patched to run a competing `save` first,
then the original, and both changes are present afterwards with the revision
two higher; three lost writes in a row raise 409; `etag_matches` for exact,
weak `W/"…"`, a comma list with spaces, `*`, a mismatch and a missing header;
`state_body` for revision 0 has `workspace: null`; the stored JSON appears
in the body byte for byte (patch `json.loads` on the stored column to fail the
test).

**Commit:** `feat(chart-sync): merge saves per instrument under a revision`

## Task 5: Race tests under real threads

**Files:** `test/test_gthread_chart_sync.py`.

**Tests that prove it:** eight threads behind a `threading.Barrier` each save a
different instrument for the same user; every instrument is stored and the
revision is the start plus eight; eight first_run saves on an empty store leave
exactly one workspace and every instrument; the test names only threads it
started. Run with the gthread suite command from CLAUDE.md.

**Commit:** `test(chart-sync): concurrent saves under real threads`

## Task 6: Module manifest and bytes

**Files:** `services/chart_sync_modules.py`, `test/test_chart_sync_modules.py`.

**Interface:**

```python
@dataclass(frozen=True)
class ModuleEntry: kind: Literal["indicator", "openscript"]; file: str; sha256: str; bytes: int; id: str | None
def manifest() -> dict          # {"indicators": [...], "openscript": [...], "skipped": [...]}
def manifest_digest(m: dict) -> str
def read_module(sha256: str) -> tuple[bytes, str] | None   # (bytes, content type) when the hash still matches
```

Reuses the name patterns of `blueprints/custom_indicators.py:39` and
`services/openscript_store.py:44`; hashes through a `LockedTTLCache`
(`get_or_load`, key `(path, size, mtime_ns, ctime_ns)`, a day, 512 entries);
skips links and resolved paths outside the folder; applies 64 files per kind,
256 KiB per file and 4 MiB in all, by name order, listing the rest in
`skipped`.

**Tests that prove it:** a folder of three indicators and two scripts lists
each with the right hash and `openscript:<stem>` id; a name the pattern refuses,
a `.oscript.program.json`, a `.bak` and a directory are not listed; a symbolic
link inside the folder pointing outside it is skipped as `outside_folder`; a
257 KiB file is `too_large`; the 65th file is `too_many`; a second listing with
nothing changed hashes nothing (patch `hashlib.sha256` and count); an edit that
keeps the size changes the hash (bump `mtime_ns`); **edit race:**
`read_module` with the file rewritten between the listing and the read
returns None; an unknown hash, an upper-case hash and a 63-character hash
return None; a missing folder lists nothing; every file handle is closed (the
fd-audit helper or `resource`-based count before and after); the cache is a
`LockedTTLCache` (the repository's bare-cache test passes).

**Commit:** `feat(chart-sync): module manifest with a content hash per file`

## Task 7: Web routes: save and summary

**Files:** `blueprints/chart_sync.py`, `app.py` (register the blueprint),
`test/test_chart_sync_web_routes.py`.

**Interface:** `chart_sync_bp` with `PUT /chart-sync/api/state` and
`GET /chart-sync/api/summary`, both `@check_session_validity`, CSRF from the
global protection, the design's limits through Flask-Limiter keyed on the
session user; a request whose `Content-Length` passes 8 MiB is refused before
the body is read; a Bearer header on either is 403 with the design's sentence;
`ChartSetupError` maps to its status and sentence in `{"status": "error",
"message": …}`; the reply carries `revision`, `saved_at`, `applied`; one
WARNING line when private names were removed, with the count and never a value.

**Tests that prove it:** a signed-in PUT stores and returns revision 1; without
the CSRF token it is refused (CSRF on); without a session 401 JSON; a Bearer
header with a valid-looking token and no session is refused (by the CSRF check
with CSRF on, 403 with the sentence with it off) and nothing is stored; a
9 MiB `Content-Length` is 413 without reading the body (a stream that fails
when read); malformed JSON is 400 with a sentence; the summary returns the
stored revision and writer id; the 61st PUT in a minute is 429; responses set
no cookie other than the session's; the log line on removal names the count and
not the field's value.

**Commit:** `feat(chart-sync): the web saves its chart setup to the server`

## Task 8: Device read routes: state with ETag, modules by hash

Needs the device-auth guard (rebase first).

**Files:** `blueprints/chart_sync.py`, `test/test_chart_sync_read_routes.py`.

**Interface:** `GET /chart-sync/api/state` and
`GET /chart-sync/api/modules/<sha256>`, both
`@session_or_device("read:charts")` with `current_username()`; headers as in
the design (`private, no-cache`, `Vary: Authorization, Cookie`, `nosniff`; for
modules `private, max-age=31536000, immutable` and ETag `"<sha256>"`); 304 path
that reads only `read_revision` and the manifest.

**Tests that prove it:** a session GET returns the document and an ETag; the
same request with that `If-None-Match` is 304 with no body and the ETag, and
`read_state` is never called (patched to fail); after a save the old ETag gives
200; editing an indicator file changes the ETag with no save; a device token
with `read:charts` gets 200 and `check_session_validity` and every
`flask.session` read are patched to fail the test; a token without
`read:charts` is 403 with `scope="read:charts"` in `WWW-Authenticate` and the
sentence; a revoked grant is 401; an API key in the query or body gets nothing
(401); revision 0 returns `workspace: null` and the manifest; a module by its
hash returns the bytes with the JavaScript or text type; a file edited after the
listing is 404 with the sentence; the bytes in the reply hash to the requested
name; neither route ever returns a `.oscript.program.json`; the 61st state GET
of one grant in a minute is 429 while another grant still gets 200.

**Commit:** `feat(chart-sync): devices read the chart setup and modules with read:charts`

## Task 9: Turn on read:charts, discovery and instrument facts

Needs device-auth tasks 1, 13 and 14 (rebase first).

**Files:** `utils/device_auth/scopes.py`, `utils/device_auth/clients.py`,
`blueprints/device_oauth.py`, `blueprints/openscript.py` (the instrument view
only), `test/test_device_auth_catalogue.py`,
`test/test_device_oauth_endpoints.py`, `test/test_openscript_instrument_device.py`.

**Interface:** `read:charts` `grantable=True`, `default_ticked=True`, label
"Charts"; both clients' default scopes gain it; discovery's `scopes_supported`
includes it, `scopes_reserved` is `["write:charts"]`, and the `chart_sync`
block is built from the request's address with the existing link helper;
`/openscript/instrument` uses `@session_or_device("read:charts")`.

**Tests that prove it:** the catalogue test sees `read:charts` grantable and
ticked, `write:charts` still reserved and refused by `/oauth/device/code` with
`invalid_scope`; a device code requested with no scope gets the new defaults;
refresh cannot add `read:charts` to a grant approved without it; discovery
lists the block with URLs on the request's host for a LAN and a domain address,
and still has `Cache-Control: no-store` and `Vary: Host`; with device sign-in
off the block is absent; `/openscript/instrument` answers a device token with
`read:charts`, refuses one without, and still answers the web session exactly
as before (the existing instrument tests pass unchanged).

**Commit:** `feat(device-auth): Charts becomes a permission devices can be given`

## Task 10: Terminal lists its stored drawings

**Files:** `frontend/src/lib/trading/terminal.ts`,
`frontend/src/lib/trading/workspaceState.ts`,
`frontend/src/lib/trading/terminalStoredDrawings.test.ts`.

**Interface:**

```ts
// TradingTerminal
storedDrawingEntries(): Array<{ instrument: string; text: string }>  // "<EX>:<SYM>" without "draw:"
// workspaceState.ts: createWorkspacePanePreferences returns Pick<Storage,'getItem'|'setItem'> & { keys(): string[] }
```

Lists the pane's own `draw:` entries: `localStorage` keys under
`${storageKey}-draw:`, or the detached map's keys for a named workspace; the
unscoped `draw` and the `draw-scoped` marker are not listed; the current
instrument's entry is read from `this.draw?.toJSON()` when the draw tier is
attached.

**Tests that prove it:** a pane with three instruments in `localStorage` lists
three with their text; another pane's keys and the page-level keys are not
listed; a named-workspace pane lists its map's entries and writes nothing to
`localStorage`; the instrument on screen with an unsaved edit lists the edit;
a `localStorage` that throws lists nothing and does not toast twice.

**Commit:** `feat(trading): a pane lists the drawings it keeps per instrument`

## Task 11: The chart setup builder

**Files:** `frontend/src/lib/trading/chartSync.ts`,
`frontend/src/lib/trading/chartSync.test.ts`.

**Interface:**

```ts
export interface ChartSyncInput {
  workspace: WorkspacePayload                        // from captureWorkspace()
  stored: Record<string, Array<{ instrument: string; text: string }>>  // by pane id
  timeframes: TimeframePreferencesDocument
}
export interface ChartSyncBody { mode: 'replace' | 'first_run'; base_revision: number | null; writer: string;
  library: string; workspace: WorkspacePayload; drawings: Record<string, Record<string, DrawingsDocument>>;
  preferences: { timeframes: TimeframePreferencesDocument } }
export function buildChartSync(input: ChartSyncInput): Omit<ChartSyncBody, 'mode' | 'base_revision' | 'writer'>
export function entryFingerprints(body): Record<string, Record<string, string>>   // FNV-1a 64 of the text
export function changedOnly(body, sent): typeof body                              // drawings not in `sent` or different
```

Moves each pane's `chart.drawings` into `drawings[pane][<EX>:<SYM>]` (the
library's `instrumentDrawingsKey`), deletes `chart.alerts`, migrates a 1.9.x
array with `migrateDrawings` (imported from `openalgo-charts/draw` only when
one is present), drops an unparseable entry, and runs `parseWorkspacePayload`
on the result. `library` is the installed openalgo-charts version.

**Tests that prove it:** a two-pane capture produces both panes with no
`drawings` and no `alerts` in any `chart`; the instrument on screen appears once,
from the capture; a legacy array becomes a version 2 document; a broken JSON
entry is skipped; an indicator setting named `token` is absent (the library
dropped it); `changedOnly` with an up-to-date `sent` returns no drawings and
with one changed entry returns that one; the body passes the server's limits
fixture (shared JSON fixture also used by task 1's tests, so both sides agree
on one example); `library` equals `package.json`'s pinned version.

**Commit:** `feat(trading): build the chart setup the server keeps for devices`

## Task 12: Saving from /trading

**Files:** `frontend/src/api/chartSync.ts`, `frontend/src/hooks/useChartSync.ts`,
`frontend/src/hooks/useChartSync.test.tsx`, `frontend/src/pages/Trading.tsx`.

**Interface:** `useChartSync({ account, capture, panes, paused })` returning
`{ changed(): void }`; `Trading.tsx` calls it next to
`useWorkspaceAutosave`, passes `captureWorkspace`, the live terminals and the
replay/pending state, and calls both `autosave.changed` and `sync.changed` from
`onWorkspaceChange`. Local keys `oa-chart-sync:<account>:writer`, `:ack`
(`{revision, fingerprint}`), `:sent` (entry fingerprints) and `:pending`.
Writes use `fetchCSRFToken()` from `@/api/client`.

**Tests that prove it (fake timers, mocked fetch):** one change sends one PUT
2 s later and three quick changes still one; a change during a save sends one
more after it; a history-load `changed()` with an unchanged body sends nothing;
a hidden page sends nothing until visible; no input since load sends no
`replace`; the first open with no `:ack` sends `first_run` with every entry
once every pane captures, with no input; capture throwing (replay, loading)
retries every 5 s up to six times and then waits for the next change; a pending
flag with the server's revision equal to `:ack` sends on load, with a newer
server revision clears the flag and sends nothing; a 409 schedules a retry, a
413 toasts its sentence once; two minutes of failures toast the design's
sentence once per page and never again in that page; an account change uses
the new account's keys and never sends the old account's body; no request
carries an API key.

**Commit:** `feat(trading): save the chart setup for devices a moment after a change`

## Task 13: Integration on the trading page

**Files:** `frontend/src/pages/Trading.test.tsx`.

**Tests that prove it:** with the existing page harness, adding a study in pane
`p0` leads to one PUT whose workspace holds the study and whose drawings hold
nothing new; drawing on `NSE:INFY` then switching symbol sends the INFY entry
once; opening a saved named workspace sends a `replace` only after an input;
toggling one-click (`oa-trading-armed`) sends nothing; the four pinned
accessible names of the toolbar are unchanged (no UI was added to `/trading`).

**Commit:** `test(trading): chart setup saves follow trader changes only`

## Task 14: Documentation and changelog

**Files:** `docs/custom-indicators.md` (devices section: by hash, what a module
can reach on a phone, one-tap off), `docs/openscript.md` (studies on devices,
compiled on the device), `docs/prd/device-auth.md` (follow-up section points to
`chart-sync.md`; the scope table's status for `read:charts` becomes Grantable),
`docs/userguide` page for the trading terminal (one paragraph: devices get the
chart setup), `docs/CHANGELOG.md` stanza for 2.0.3.7, `docs/INDEX.md` (status
of the chart sync row).

**Tests that prove it:** `docs/INDEX.md` links resolve (the docs link check, if
present, or a grep in review); the changelog stanza names the new permission,
the table and the routes.

**Commit:** `docs(chart-sync): devices, permissions and the changelog`

## Task 15: Verification before review

- `uv run pytest test/test_chart_sync_*.py test/test_migrate_chart_sync.py
  test/test_device_auth_catalogue.py test/test_device_oauth_endpoints.py -v`;
  the full suite; the gthread suite on Linux or WSL with `-rfs`.
- `cd frontend && npx vitest run` on the changed files and the trading page;
  `npx biome check`; `npm run build` (do not stage `dist/`).
- `fd-audit` on the change (database, files).
- Scratch instance on the ports above: sign a test device in through the
  device-auth flow with Charts ticked; `curl` the state with the Bearer token,
  then again with its ETag (304); fetch one module by hash and check
  `sha256sum`; save from a browser and see the revision move; a token without
  Charts gets 403.
- The two folders on the scratch instance hold only test files.

**Commit:** none (fixes found here get their own commits).

## Order and dependencies

```
1 -> 2 -> 3
1, 2 -> 4 -> 5
6 (needs nothing earlier)
4 -> 7
4, 6, device-auth guard -> 8
device-auth tasks 1, 13, 14 -> 9
10 -> 11 -> 12 -> 13
7 -> 12 (the route the hook calls)
14, 15 last
```

Tasks 1 to 7 and 10 to 11 can start now, in parallel on two tracks (server,
web). Tasks 8 and 9 wait for device-auth's guard and catalogue to be merged
into this branch. The mobile tasks M4 and later need tasks 8 and 9 on a
reachable scratch server.
