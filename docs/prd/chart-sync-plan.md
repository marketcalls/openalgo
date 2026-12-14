# Chart Sync Implementation Plan (server and web)

The design is [chart-sync.md](chart-sync.md); read it first. The app side has
its own plan in [chart-sync-mobile.md](chart-sync-mobile.md#tasks). This plan
builds the server and web side in three tracks that run at the same time, in
separate worktrees, with no file in common:

| Track | Brief | Tasks | Needs device sign-in |
|---|---|---|---|
| `server-store` | [chart-sync-track-server-store.md](chart-sync-track-server-store.md) | A1 to A9 | No |
| `server-modules` | [chart-sync-track-server-modules.md](chart-sync-track-server-modules.md) | B1 to B4 | No |
| `web` | [chart-sync-track-web.md](chart-sync-track-web.md) | C1 to C5 | No |
| Deferred | this file, [Deferred](#deferred-until-device-sign-in-merges) | D1 to D4 | Yes |
| After all | this file, [After the tracks](#after-the-tracks) | V1, V2 | |

Each task is reviewable on its own and ends in its own commit.

**This is the second revision of the plan.** The tracks started from
`7d5e0e62a`, and some tasks are already committed on their branches
(server-store A1 to A3, server-modules B1 to B4, web C1, with C2 under way).
The second design review changed several of them; each task below says
**Status** (built, or to build) and, for a built task, **Changes in this
revision**, which land as their own commits on the same branch
(`fix(chart-sync): …` or `feat(chart-sync): …`), never by rewriting history.

## Before starting

- Each track works on its own branch cut from `feat/chart-sync`, in its own
  worktree (`git -C /Users/openalgo/openmobile/openalgo-chartsync worktree add -b feat/chart-sync-<track> /Users/openalgo/openmobile/openalgo-chartsync-<track> feat/chart-sync`),
  with `frontend/node_modules` and `.venv` linked from
  `/Users/openalgo/openmobile/openalgo-chartsync` (never copied from, or
  written into, any other checkout). The three track worktrees already exist:
  **merge `feat/chart-sync` into the track branch first** (`git merge
  feat/chart-sync`; it brings only `docs/prd/` changes and the new fixture
  `test/fixtures/chart_sync/versions.json`, so it does not conflict with track
  code). Tracks merge back into `feat/chart-sync` in any order; they share no
  file.
- `feat/chart-sync` does not contain device sign-in's code (it branches from
  `c17a4c263`, which `feat/device-auth` builds on). The deferred tasks D1 to D4
  start once `feat/device-auth` is merged into it; do not edit device-auth
  files on `feat/device-auth` itself, and never touch the
  `openalgo-deviceauth*` worktrees.
- Never touch `/Users/openalgo/openmobile/openalgo` (the owner's running
  OpenAlgo on ports 5000 and 8765), never stop or call that server, never start
  anything on 5000 or 8765. A scratch instance (V2) uses its own `.env` with
  `FLASK_PORT=5200`, `WEBSOCKET_PORT=8965`, `ZMQ_PORT=5755` and its own
  `DATABASE_URL`.
- `gh run list --workflow CI --branch main`: main must be green before the
  first commit (CLAUDE.md).
- `uv sync`; always `uv run …`. `cd frontend && npm ci` only in a worktree whose
  `node_modules` is its own; with a linked one, never install.
- Commit messages are Conventional Commits, no emojis, and end with the line
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Never push.

## Shared interfaces, fixed by the design

The tracks meet only through what [chart-sync.md](chart-sync.md) fixes. A
track that needs one of these changed stops and asks for a design change; it
does not change it alone.

- **The PUT body** ([What a save contains](chart-sync.md#what-a-save-contains)):
  `mode`, `store_id`, `base_revision`, `writer`, `library`,
  `workspace_context`, `workspace`, `preferences`, `custom_ids`,
  `drawings[context][pane][instrument]` (a document or `null`), `acked_at`
  (first run only, same shape, ISO times), `present` (mirror only),
  `delete_contexts`. At most 1 MiB and 1,000 entries.
- **The PUT reply** ([Merge rules](chart-sync.md#merge-rules)): `store_id`,
  `revision`, `saved_at`, `workspace`, `preferences`, `custom_ids` (each
  `taken | same | kept | too_large | invalid | absent`), `taken`, `kept`,
  `skipped` (`{context, pane, instrument, reason}`, reason `too_large |
  invalid | unsupported_version | over_budget`), `removed` (`{context, pane?,
  instrument?, reason}`, reason `evicted | pruned_empty | pruned_context |
  dropped_context | deleted_context | mirror`), `removed_more`,
  `removed_private`, `removed_credentials`, `devices_reading`.
- **Errors** ([Errors in the API's shape](chart-sync.md#errors-in-the-apis-shape)):
  `{"status": "error", "message", "reason"?}`; 400 `malformed` (envelope
  only) or `csrf`; 413 `request_too_large`; 503 `check_unavailable` or
  `unavailable`; 409, 429, 401, 500.
- **The summary** `{store_id, revision, saved_at, writer_id, devices_reading,
  pruned_contexts: {context: ISO}}`.
- **The limits** ([Limits](chart-sync.md#limits)): request 1 MiB and 1,000
  entries (server) and 768 KiB and 1,000 entries (web), workspace 512 KiB,
  document 512 KiB, preferences 64 KiB, `custom_ids` 512, the context, pane,
  instrument, id and file patterns, nodes 250,000, depth 64 per part.
- **The secrets rule** ([Secrets](chart-sync.md#secrets-never-reach-the-store)),
  version 2: the library's names, the wider contains and equals lists, every
  credential as a value and as a name, `scrub_version` per row.
- **The credentials** ([Credentials](chart-sync.md#credentials-the-server-holds)):
  `utils.chart_sync.credentials.account_credentials(username) -> Credentials`
  with `Credentials.patterns: tuple[tuple[str, str], ...]` (`(kind, value)`,
  kinds `api_key | broker_key | broker_token | telegram | alert_channel |
  server_secret`, each value at least 8 characters) and `Credentials.values()
  -> tuple[str, ...]`; raises `CredentialsUnavailable`. Built by
  `server-store` (A9). **The modules track never imports it**: its functions
  take the pairs as an argument, and D1 joins the two.
- **The fixtures** `test/fixtures/chart_sync/put_first_run.json`,
  `put_replace.json` and `versions.json`, committed with the design. The PUT
  bodies were produced by the library's own `parseWorkspacePayload`,
  `stripView`, `migrateDrawings` and `instrumentDrawingsKey` (openalgo-charts
  2.7.5); `put_replace.json` holds a lone surrogate in a text drawing
  (`"Breakout \ud83d"`), a `null` entry, a named-workspace context and a
  `delete_contexts`. `versions.json` lists the accepted envelope, chart state,
  drawings, timeframes and scrub versions and the library version. Every track
  reads them; no track edits them.
- **The manifest** `services.chart_sync_modules.manifest(username, *,
  credentials: Sequence[tuple[str, str]]) -> Manifest` with `Manifest.as_json()
  -> dict` (`{"indicators", "openscript", "skipped"}`, a skip `{"file",
  "reason", "credential"?}`) and `Manifest.digest -> str` (64 hex);
  `module_reply(username: str, sha256: str, *, credentials) -> tuple[int,
  dict[str, str], bytes]`. Track `server-store` never imports it; D1 joins the
  two.
- **The state reply** `services.chart_sync_service.state_reply(username, *,
  manifest: dict, manifest_digest: str, credentials: Sequence[str], version:
  int, budget: int | None, if_none_match: str | None, accept_encoding: str |
  None) -> tuple[int, dict[str, str], bytes]`.
- **The devices seam** `services.chart_sync_service.devices_reading(username)
  -> bool`, returning `False` until D3.

## Test conventions used throughout

The same as [device-auth-plan.md](device-auth-plan.md#test-conventions-used-throughout):
flat `test/test_*.py`, minimal Flask apps registering only the blueprint under
test, sessions through `client.session_transaction()`, CSRF tests with
`WTF_CSRF_ENABLED` on and `CSRFProtect`, database tests on a `tmp_path` SQLite
file with the module's `engine` and `db_session` monkeypatched, module caches
cleared in an autouse fixture, races staged at the write or with a
`threading.Barrier` in a `test/test_gthread_*.py` file, repository files read
with `encoding="utf-8"`. Frontend: Vitest files next to the code, `npx vitest
run <file>`, `npx biome check <files>`; never stage `frontend/dist/`
(`git add -A -- . ':!frontend/dist'`). Python lint: `uv run ruff check` and
`uv run ruff format`. `fd-audit` after any task touching the database or files.

**Cost tests are deterministic first.** Where the design bounds a cost, the
gate is a count (statements executed, entries parsed, fingerprints computed);
a wall-clock assertion is added only with a ceiling many times the measured
value, so it catches a quadratic or row-by-row regression and never flakes
(CLAUDE.md: a flaky test is fixed, never re-run into green). Benchmarks that
record the target itself live outside the default test run.

---

## Track server-store

### A1: Document checks and canonical JSON

**Status:** built (`f5481fc2d` on `feat/chart-sync-server-store`).

**Files:** `utils/chart_sync/__init__.py`, `utils/chart_sync/document.py`,
`test/test_chart_sync_document.py`.

**Interface (as built, with this revision's changes marked):**

```python
FORMAT = "openalgo.chart-setup"; VERSION = 1
LIMITS: dict[str, int]  # request 1_048_576, entries 1_000 (new), workspace 524_288,
                        # document 524_288, preferences 65_536, custom_ids 512 (new),
                        # nodes 250_000, depth 64, contexts 16, panes 16,
                        # instruments 2_000, stored_drawings 8_388_608
PRIVATE_NAMES: frozenset[str]          # openalgo-charts@2.7.5 src/workspace/json.ts:22-27, verbatim
PRIVATE_CONTAINS: tuple[str, ...]      # new: token secret password passwd passphrase apikey privatekey credential webhook
PRIVATE_EQUALS: frozenset[str]         # new: pin mpin totp otp jwt bearer
SCRUB_VERSION = 2                      # new
ACCEPTED_VERSIONS: dict[str, tuple[int, ...]]   # new: envelope, chart_state, drawings, timeframes (versions.json)
CONTEXT_RE, PANE_RE, INSTRUMENT_RE, WRITER_RE, LIBRARY_RE, STORE_ID_RE
CUSTOM_ID_RE   # new: ^[A-Za-z0-9_.:-]{1,128}$
CUSTOM_FILE_RE # new: ^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\.js$ (blueprints/custom_indicators.py:39, pinned equal by a test)

class ChartSetupError(Exception): status: int; reason: str; message: str

@dataclass(frozen=True)
class Entry:
    context: str; pane: str; instrument: str
    text: str | None; sha256: str | None; bytes: int; empty: bool
    acked_at: datetime | None          # new: first_run after a replacement only

@dataclass(frozen=True)
class SaveRequest:
    mode: Literal["replace", "first_run", "mirror"]
    store_id: str | None; base_revision: int | None
    writer: str; library: str
    workspace: str | None; workspace_sha: str | None   # changed: sha over {context, workspace without activePaneId}
    workspace_context: str | None                      # changed: kept even when the workspace is skipped
    workspace_panes: list[dict]
    workspace_status: Literal["present", "too_large", "invalid", "absent"]     # replaces workspace_too_large
    preferences: str | None; preferences_sha: str | None
    preferences_status: Literal["present", "too_large", "invalid", "absent"]   # new
    custom_ids: str | None; custom_ids_sha: str | None                          # new
    custom_ids_status: Literal["present", "invalid", "absent"]                  # new
    entries: list[Entry]
    skipped: list[dict]                # {"context","pane","instrument","reason"}: too_large | invalid | unsupported_version
    present: dict[str, dict[str, list[str]]]
    delete_contexts: list[str]
    removed_private: int; removed_credentials: int     # renamed from removed_api_key

def parse_save_request(raw: bytes, *, secrets: Sequence[str] = ()) -> SaveRequest
def scrub(value, secrets: Sequence[str]) -> tuple[object, int, int]   # new: (value, removed_private, removed_credentials); used by the rescrub
def canonical_json(value) -> str; def sha256_hex(text: str) -> str
def instrument_key(exchange: str, symbol: str) -> str
```

**Changes in this revision:**

1. **The wider name rule** (finding 1): a member is removed when its
   normalised name is in `PRIVATE_NAMES`, contains any of `PRIVATE_CONTAINS`,
   or equals one of `PRIVATE_EQUALS`; memoised as before.
2. **Credentials as values and names** (finding 1): `secrets` are matched in
   every string value (becomes `""`) and every member name (member removed),
   counted in `removed_credentials`. Values shorter than 8 characters are
   ignored, as built.
3. **Per-part refusals** (findings 8, 17, 21): only the envelope raises a 400
   (`malformed`): a non-object body or root, an unknown `mode`, a `writer`,
   `library`, `store_id`, `base_revision` or `workspace_context` of the wrong
   form, `drawings`, `present` or `acked_at` not an object of objects,
   `delete_contexts` not a list of `CONTEXT_RE` names, `present` outside
   `mirror`, `acked_at` outside `first_run`, `NaN` or
   `Infinity` anywhere, a `RecursionError`. Over 250,000 nodes or 1,000 entries
   is a 413 `request_too_large`. Everything else is a skip: an entry with a bad
   context, pane or instrument key, a non-object document, `drawings` not a
   list, deeper than 64 → `invalid`; a `version` outside
   `ACCEPTED_VERSIONS["drawings"]` → `unsupported_version`; over 512 KiB →
   `too_large`. A workspace of the wrong shape (panes not 1 to 16 objects with
   unique `PANE_RE` ids, `activePaneId` naming none, `layout` or `sync` not
   objects, deeper than 64) → `workspace_status = "invalid"`; preferences of
   another shape → `"invalid"`, over 64 KiB → `"too_large"`; `custom_ids` that
   is not an object of `CUSTOM_ID_RE` to `CUSTOM_FILE_RE` strings, or over 512
   → `"invalid"`.
4. **The context in the fingerprint** (finding 4): `workspace_sha` is the
   SHA-256 of `canonical_json({"context": workspace_context, "workspace":
   <workspace without activePaneId>})`; `workspace_context` is required with a
   workspace and accepted alone.
5. **`custom_ids`** (finding 6) and **`acked_at`** (finding 18) parsed as above;
   `acked_at` values are ISO 8601 UTC times, a bad one makes that entry's
   `acked_at` `None`.
6. **Pinned versions** (finding 17): `ACCEPTED_VERSIONS` and `SCRUB_VERSION`
   equal `test/fixtures/chart_sync/versions.json`.

**Tests that prove it:** the built tests, adjusted where a refusal became a
skip, plus: `botToken`, `apiToken`, `brokerApiKey`, `x-api-key`,
`telegram_bot_token`, `apiKeyValue`, `webhookUrl`, `totp` and `pin` are
removed at depth 1, inside an indicator's settings, inside a drawing's `props`
and inside an array, and `removed_private` counts them; `tokenCount`-style
names are removed too (pinned so a future relaxation is deliberate), while
every member name in both PUT fixtures survives; a member named with the API
key is removed and a value holding a broker token becomes `""`, both counted
in `removed_credentials`; a body with one entry at drawings version 4, one with
an instrument key holding a space, one with a pane id `p 1`, one context
`ws:XYZ` and one entry nested 70 deep stores its other entries, and lists
those as `unsupported_version` and `invalid`; a workspace with a duplicate pane
id is `workspace_status = "invalid"` while the drawings in the same body parse;
1,001 entries and 250,001 nodes are 413; `NaN`, a non-object root, `present`
outside `mirror` and `acked_at` outside `first_run` are 400; two bodies that
differ only in `activePaneId` have the same `workspace_sha` and two that differ
only in `workspace_context` do not; `ACCEPTED_VERSIONS`, `SCRUB_VERSION` and
`LIMITS` match `versions.json` and the design; `CUSTOM_FILE_RE` equals
`blueprints/custom_indicators._SAFE_NAME` (read as text, no import of the
blueprint); no message contains a status code, a field path or an exception
name.

**Commit:** `fix(chart-sync): skip what a save cannot store instead of refusing it, and remove every credential`

### A2: Database module

**Status:** built (`e56426fe1`).

**Files:** `database/chart_sync_db.py`, `utils/db_sessions.py`,
`test/test_chart_sync_db.py`.

**Interface (as built, with this revision's changes):**

```python
class ChartSyncState(Base): ...     # + custom_ids, custom_ids_sha, scrub_version, contexts_pruned
class ChartSyncDrawing(Base): ...   # + scrub_version; indexes (username, changed_at), (username, empty, bytes)
def init_db() -> None
def read_head(username, *, with_texts=False) -> Head | None   # hashes, versions, contexts only unless asked
def read_entry_meta(username, *, keys=None, contexts=None, panes=None) -> list[EntryMeta]
    # changed: by named keys too; EntryMeta has sha256, bytes, empty, changed_at, scrub_version; never the document
def read_entry_texts(username, keys) -> dict[Key, str]
def non_empty_bytes(session, username) -> int                  # new: SELECT COALESCE(SUM(bytes), 0) … AND NOT empty
@contextmanager
def save_transaction(username) -> Iterator[Session]            # new: BEGIN IMMEDIATE (SQLite) / head FOR UPDATE; commit or roll back
def write_save(session, username, expected_revision, *, head, upserts, deletes,
               delete_contexts, prunes) -> bool                # changed: inside save_transaction; one executemany upsert
def rescrub_rows(username, rows: list[RescrubWrite], head: HeadRescrub | None) -> None   # new: short transaction, keeps the revision
def touch_context(username, revision, contexts_seen) -> bool
```

**Changes in this revision:**

1. **Lock before reading** (finding 15): `save_transaction` opens a
   connection with the driver's own transaction handling off and emits
   `BEGIN IMMEDIATE` from the engine's `begin` event (the SQLAlchemy recipe for
   pysqlite), so the read, the decision and the write run under the write
   lock; the wait goes through the cooperative retry. Other dialects lock the
   head row `FOR UPDATE`. The compare-and-set stays inside as the guard.
2. **One executemany upsert** (finding 14): the entries are written with a
   Core `insert(...).on_conflict_do_update(...)` chosen by dialect, one
   statement per request, never ORM `merge` per row.
3. **Exact bytes** (finding 13): `read_entry_meta` by named keys returns
   `bytes` and `empty` (it replaces `read_entry_shas`); `non_empty_bytes` is the
   in-transaction `SUM`; `write_save` writes `drawings_bytes` from a `SUM`
   taken after its deletes and upserts. The index `(username, empty, bytes)`
   serves the `SUM`.
4. **New columns** (findings 1, 6, 12): `scrub_version` on both tables,
   `custom_ids`, `custom_ids_sha`, `contexts_pruned` on the head.
5. **Rescrub** (finding 1): `rescrub_rows` rewrites texts, hashes, bytes and
   `scrub_version` of the given rows in its own short transaction, keeping the
   revision.

**Tests that prove it:** the built tests, plus: a save inside
`save_transaction` blocks a second `save_transaction` on another connection
until it commits (the second's `BEGIN IMMEDIATE` waits, then proceeds), and a
plain reader on a third connection is not blocked (WAL); upserting 1,000
entries executes exactly one `INSERT … ON CONFLICT` statement (count with a
`before_cursor_execute` listener) and finishes under 500 ms (measured about
18 ms); `drawings_bytes` equals `non_empty_bytes` after an insert, an update
that empties a document, a delete, a context delete and a prune; `read_head`,
`read_entry_meta` and `non_empty_bytes` select no `workspace`, `preferences`,
`custom_ids` or `document` column (compiled SQL); `rescrub_rows` changes the
text, hash and version and not the revision; the new columns round-trip.

**Commit:** `fix(chart-sync): take the write lock before reading, upsert in one statement, count bytes exactly`

### A3: Migration and startup creation

**Status:** built (`13e6b0b9c`), registered in `REQUIRED_MIGRATIONS`.

**Files:** `upgrade/migrate_chart_sync.py`, `upgrade/migrate_all.py`, `app.py`
(the `db_init_functions` entry only), `test/test_migrate_chart_sync.py`.

**Changes in this revision:**

1. **Not required** (finding 22): remove `migrate_chart_sync.py` from
   `REQUIRED_MIGRATIONS`; it stays in `MIGRATIONS`, last.
2. **Created at startup** (findings 11, 22): add
   `("Chart Sync DB", ensure_chart_sync_tables_exists)` to `app.py`'s
   `db_init_functions`, imported like `ensure_alert_channel_tables_exists`
   (`app.py:124, 797`).
3. **New columns and index** on an existing table: `PRAGMA table_info` checks
   and `ALTER TABLE … ADD COLUMN` with a default (`scrub_version` 1, so a row
   written by an earlier build is rescrubbed on its next read;
   `contexts_pruned` `'{}'`), the new index if missing.

**Tests that prove it:** the built tests, plus: `migrate_chart_sync.py` is in
`MIGRATIONS` and not in `REQUIRED_MIGRATIONS`; a table created by the A3 of
`13e6b0b9c` (forced back to that schema on a copy of a populated
`openalgo.db`) gains the columns with their defaults and the index, and a
second run changes nothing; `--status` reports each; `app.py`'s
`db_init_functions` names `Chart Sync DB` once (read the source as text, as
other startup-list tests do); no other table is touched (row counts before and
after).

**Commit:** `fix(chart-sync): create the tables at startup and never block an upgrade on them`

### A4: Store service: save, merge, prune, identity

**Status:** to build.

**Files:** `services/chart_sync_service.py`, `test/test_chart_sync_service.py`.

**Interface:**

```python
@dataclass(frozen=True)
class SaveResult:
    store_id: str; revision: int; saved_at: datetime
    workspace: Status; preferences: Status; custom_ids: Status   # taken|same|kept|too_large|invalid|absent
    taken: list[Key]; kept: list[Key]; skipped: list[dict]
    removed: list[dict]; removed_more: int
    removed_private: int; removed_credentials: int
def save(username: str, request: SaveRequest, *, openalgo_version: str, now=None) -> SaveResult
def summary(username: str) -> dict   # store_id, revision, saved_at, writer_id, devices_reading, pruned_contexts
def devices_reading(username: str) -> bool  # False; D3 wires it
class ChartSyncUnavailable(Exception)       # tables missing: the route answers 503 "unavailable"
```

`save` follows [The write](chart-sync.md#the-write): inside
`save_transaction`, read the head and the named entries' metadata, decide
every part per [Merge rules](chart-sync.md#merge-rules) with the body's
`workspace_context` applied first, then budgets and pruning, then
`write_save`; nothing written when nothing changed (with `touch_context` at
most once a day); a lost compare-and-set decides again, three attempts, then a
409 `ChartSetupError`. Rules to implement exactly:

- the context: stored from the body whenever present, also with a skipped
  workspace; `delete_contexts` checked against the body's context; seen
  (`contexts_seen`) when it is the body's context or the body carries entries
  for it;
- `first_run` with `acked_at`: an entry with `acked_at` replaces a stored one
  whose `changed_at` is older, and an entry added or replaced that way stores
  `changed_at = acked_at`;
- budgets from `non_empty_bytes` read in the transaction, adjusted by the
  decided rows' old and new `bytes`; eviction oldest `changed_at` first, never
  an entry of this request, never the current instrument of a pane in
  `workspace_panes`; entries of this request that still do not fit are skipped
  `over_budget`; the 2,001st instrument of a `(context, pane)` likewise;
- pruning: empty documents 30 days after they became empty; contexts not seen
  for 90 days; the 17th context drops the least recently seen; **`grid` is
  never pruned or dropped**, nor the context on screen; a pruned or dropped
  context is recorded in `contexts_pruned` (90 days, at most 64);
- `removed` lists evictions, prunes, drops, context deletes and mirror deletes
  of this save, at most 1,000 with `removed_more`;
- the tables missing (`OperationalError` naming a missing table) raise
  `ChartSyncUnavailable`, logged once per process at WARNING.

**Tests that prove it (fixtures from `test/fixtures/chart_sync/`):** the
first-run fixture on an empty store stores three entries, `workspace: "taken"`,
a new `store_id`, revision 1; the same body again is revision 1, `"same"`,
every entry `taken`, nothing written (patch `write_save` to fail the test);
another `activePaneId` is `"same"`, another `workspace_context` alone is
`"taken"` with the new context stored; after it, `put_replace.json` updates
`NSE:INFY`, deletes a stored `NSE:SBIN` (its `store_id` and `base_revision`
differ from the store's and are not refused), adds the `ws:` entry, deletes
every entry of the listed context and keeps `NSE_INDEX:NIFTY`; a body whose
context is `draft` and whose `delete_contexts` names the stored on-screen
`ws:W` deletes `ws:W`; an unchanged entry keeps its `changed_at`, a changed one
moves it; `first_run` onto a stored setup keeps the workspace, preferences and
`custom_ids` (`"kept"`), adds a missing instrument, counts an identical one as
`taken` and lists a different one in `kept`; `first_run` with `acked_at` newer
than a stored entry replaces it and stores that time, with `acked_at` older
keeps it, and two browsers restoring in either order end with the newer
acknowledged copy; `mirror` with `present` deletes the stored entries of that
`(context, pane)` it does not list and none elsewhere, listed in `removed`; the
2,001st instrument evicts the oldest non-empty one and an empty document does
not count; past 8 MiB the oldest are evicted, never the current instrument of a
pane on screen, the workspace in the same request is still `taken`, and with
nothing evictable the new entries are `over_budget`; an empty document 31 days
old is pruned (`pruned_empty`), one 29 days old is not; a `ws:` context last
seen 91 days ago is pruned (`pruned_context`) and appears in the summary's
`pruned_contexts`, while `grid` last seen 400 days ago is not; a context that
only carries entries in a save counts as seen; the 17th context drops the
oldest non-`grid` one; `drawings_bytes` equals `SUM(bytes)` of non-empty rows
after every mode, prune and eviction; a request of 1,000 entries runs one
upsert statement; revision grows by exactly one per stored change; **the
guard:** with the head read patched to report a stale revision once, the
compare-and-set fails, the save decides again and succeeds; three stale reads
in a row raise 409; missing tables raise `ChartSyncUnavailable`, logged once
for two calls; `summary` on no row is `{store_id: None, revision: 0, …,
devices_reading: False, pruned_contexts: {}}`.

**Commit:** `feat(chart-sync): save per entry under a revision, with pruning`

### A5: Saves under real threads

**Status:** to build.

**Files:** `test/test_gthread_chart_sync.py`.

**Tests that prove it:** eight threads behind a `threading.Barrier` each save a
different instrument for the same user; every instrument is stored, the
revision is the start plus eight, and **no save answered 409**; eight
`first_run` saves of different workspaces on an empty store leave exactly one
workspace and every instrument, seven of them report `workspace: "kept"`, one
`store_id` results and none answered 409; twenty repetitions in one test run
all hold (the reviewer's model of the old read-then-CAS failed 4 of 20); the
test names only threads it started. Run with the gthread suite command from
CLAUDE.md, with `-rfs`.

**Commit:** `test(chart-sync): concurrent saves under real threads`

### A6: The state reply: version, view, ETag, 304, rescrub, outgoing check, gzip

**Status:** to build.

**Files:** `services/chart_sync_service.py`, `test/test_chart_sync_state_reply.py`.

**Interface:** `state_reply(username, *, manifest, manifest_digest,
credentials, version, budget, if_none_match, accept_encoding) -> (status,
headers, body)`, `etag_matches(header, current) -> bool` and
`negotiate_version(v: str | None) -> int` (raises a 400 `ChartSetupError` for
a non-integer or non-positive `v`).

Chooses entries as [`GET /chart-sync/api/state`](chart-sync.md#get-chart-syncapistate)
says from `workspace_panes` and `read_entry_meta`; rescrubs (A1's `scrub`,
A2's `rescrub_rows`) the head's texts and any chosen row whose
`scrub_version` is below `SCRUB_VERSION`, before computing the ETag, on the
304 path too; computes the ETag from the version, the head's hashes (with
`custom_ids_sha`), the budget, the manifest digest and the chosen entries'
keys, hashes and `changed_at`; answers 304 from metadata alone; otherwise
reads the chosen texts and joins the document as text, with `custom_ids`;
searches the joined body for every credential, raw and JSON-escaped, and on a
hit rescrubs every row of the reply and joins again, answering 503
`check_unavailable` (logged once at ERROR, never the value) if it still holds
one; then gzip (level 5) with `gzip` in `Accept-Encoding` and 1 KiB or more,
cached per `(username, etag)` in a `LockedTTLCache(maxsize=8, ttl=600)`;
headers as the design lists.

**Tests that prove it:** after the first-run fixture, a reply is 200 with
`format`, `version: 1`, `store_id`, `custom_ids`, both panes' entries,
`drawings_omitted: 0`, and the `modules` dict passed in; the stored texts appear
in the body byte for byte (patch `json.loads` to fail the test, rows at the
current scrub version); the same `If-None-Match` is 304 with no body and the
ETag, and neither `read_head(with_texts=True)` nor `read_entry_texts` is called
(patched to fail); `negotiate_version` gives 1 for none, `"1"` and `"7"`, and
400 for `"x"` and `"0"`; a row stored with `scrub_version` 1 holding a member
named `botToken` is served without it, rewritten at version 2 with the same
revision and a new ETag, also when the request carried the old ETag; a row
holding a credential passed in `credentials` (stored directly, bypassing the
save) is served with it removed, and a credential that survives the rescrub
(patch `scrub` to do nothing) gives 503; weak `W/"…"`, a comma list with
spaces and `*` match, a mismatch and a missing header do not; a budget of 200
bytes keeps each pane's current instrument first and counts the rest in
`drawings_omitted`; an entry of a pane not on screen and one of another context
are never sent; with a `ws:` context on screen, its entry for the current
instrument comes first and the `grid` one for the same instrument second; a
changed manifest digest, a new store id with the same revision, and the same
revision with different content each change the ETag; `Accept-Encoding: gzip`
returns a body that `gzip.decompress`es to the plain one, with
`Content-Encoding: gzip`, and a second call does not compress again; revision 0
has `workspace: null`, `store_id: null` and the manifest; headers carry
`private, no-cache`, `Vary: Authorization, Cookie, Accept-Encoding` and
`nosniff`.

**Commit:** `feat(chart-sync): a device's view of the chart setup, checked for credentials`

### A7: Web routes: save and summary, errors in the API's shape

**Status:** to build.

**Files:** `blueprints/chart_sync.py`, `app.py` (register the blueprint; add
`/chart-sync/api/` to the 404 handler's JSON namespaces at `:658`),
`test/test_chart_sync_web_routes.py`.

**Interface:** `chart_sync_bp` with `PUT /chart-sync/api/state` and
`GET /chart-sync/api/summary`, both `@check_session_validity`, CSRF from the
global protection, the design's limits through Flask-Limiter keyed on the
session user. A `Content-Length` over 1 MiB is refused before the body is read;
a body without one is read to at most 1 MiB plus one byte. `Authorization` is
never read. The PUT reads `account_credentials(username)` (A9) first; on
`CredentialsUnavailable` it answers 503 `check_unavailable` with the design's
sentence and logs one WARNING per hour; otherwise it passes
`credentials.values()` to `parse_save_request`. `ChartSyncUnavailable` is a
503 `unavailable`. Blueprint error handlers for 400, 404, 405, 413, 429, 500
and 503 answer `{"status": "error", "message": …, "reason": …}`; the 400
handler answers a `flask_wtf.csrf.CSRFError` with `reason: "csrf"` and its
own sentence, every other 400 with `malformed`; the 500 one logs with
`logger.exception`. One WARNING line when private names or credentials were
removed, with the counts and never a value.

**Tests that prove it:** a signed-in PUT of `put_first_run.json` stores and
returns revision 1 with `store_id`, `taken`, `devices_reading: false`; without
the CSRF token (CSRF on) it is a JSON 400 with `reason: "csrf"`, not
`malformed`, and not the app handler's shape; without a session 401 JSON; the
same PUT with an `Authorization: Bearer junk` header added **still succeeds**
(the header is ignored) and `InvalidAPIKeyTracker` is not called; a Bearer
header with no session is refused by the session check and nothing is stored;
a 1 MiB plus one byte `Content-Length` is a JSON 413 `request_too_large`
without reading the body (a stream that fails when read); 1,001 entries is a
JSON 413; a malformed envelope is a JSON 400 `malformed` with a sentence; a
body with one bad entry is 200 and lists it in `skipped`; with the credential
reader raising (a database error, and separately a value that does not
decrypt) the PUT is a JSON 503 `check_unavailable` and nothing is stored; with
the tables dropped it is a JSON 503 `unavailable`, logged once; the summary
returns the stored store id, revision, writer id and `pruned_contexts`; the
61st PUT in a minute is a JSON 429 (no redirect); a service that raises is a
JSON 500 with the sentence (no redirect) and a logged exception; an unknown
path under `/chart-sync/api/` is a JSON 404 from the app's handler; a 404 the
views return themselves does not call `Error404Tracker.track_404` (patched to
fail); responses set no cookie other than the session's; the log line names
the counts and not the value.

**Commit:** `feat(chart-sync): the web saves its chart setup to the server`

### A8: Remote MCP stays as it is

**Status:** to build (unchanged by this revision).

**Files:** `test/test_chart_sync_mcp_unchanged.py`.

**Tests that prove it:** `git diff --quiet <merge base with main> -- utils/oauth_codes.py utils/oauth_keys.py utils/oauth_tokens.py database/oauth_db.py blueprints/mcp_http.py blueprints/mcp_oauth.py`
(the device-auth pattern; skipped with a reason outside a git checkout); MCP's
`/.well-known/oauth-authorization-server` on a minimal app has exactly the
`scopes_supported` it has on `main` and no `read:charts`; `chart_sync_bp`
registers no route under `/mcp` or `/.well-known/`.

**Commit:** `test(chart-sync): remote MCP is untouched by chart sync`

### A9: Credentials the server holds

**Status:** to build; before A7.

**Files:** `utils/chart_sync/credentials.py`, `test/test_chart_sync_credentials.py`.

**Interface:**

```python
KINDS = ("api_key", "broker_key", "broker_token", "telegram", "alert_channel", "server_secret")
class CredentialsUnavailable(Exception): ...   # message is a sentence; never a value
@dataclass(frozen=True)
class Credentials:
    patterns: tuple[tuple[str, str], ...]      # (kind, value), deduplicated, each value >= 8 characters
    def values(self) -> tuple[str, ...]
    def __repr__(self) -> str                  # kinds and counts only
def account_credentials(username: str) -> Credentials
```

Reads, each call and with no cache, the sources the design lists
([Credentials](chart-sync.md#credentials-the-server-holds)) by selecting the
ciphertext columns itself through each module's model and session
(`auth_db.ApiKeys`, `auth_db.Auth`, `broker_keys_db.BrokerKey`,
`telegram_db.BotConfig`, `alert_channels_db.AlertChannelRow`) and decrypting
with that module's Fernet (`auth_db.fernet`, `telegram_db.fernet`); for a
broker key the binding prefix (`broker_keys_db._bound_prefix`, pinned by a
test) is removed and a value whose prefix does not match is still a pattern
(its plaintext is still the trader's secret). It edits none of those modules.
Any SQLAlchemy or driver error, and any stored value that does not decrypt
(`InvalidToken`), raises `CredentialsUnavailable`; a missing row or column
value is no pattern; a Telegram value that is not Fernet-shaped is the
pre-encryption plain value and is a pattern. Each value is split on `:::` and
parts under 8 characters are dropped. Every session is removed in a `finally`.

**Tests that prove it:** each kind is found from its table or the environment
on a `tmp_path` database; an API key row whose ciphertext was made with
another pepper raises, and so does an `auth` row whose feed token does not
decrypt, a broker key row likewise, and a database error (the session's
`query` patched to raise `OperationalError`); no rows and no environment give
no patterns and no error; `client:::abcdef1234567890` gives the long part only;
a 6-character value is dropped; `repr`, `str` and the exception's message hold
no value (assert every planted value is absent); every session is removed
(the fd-audit helper or a count before and after).

**Commit:** `feat(chart-sync): read every credential the server holds, failing closed`

---

## Track server-modules

### B1: Module manifest

**Status:** built (`c1eb305b9`, with `4531c1c6c`). Unchanged by this revision
except the signature in B2.

**Files:** `services/chart_sync_modules.py`, `test/test_chart_sync_modules.py`.

**Interface:**

```python
@dataclass(frozen=True)
class ModuleEntry: kind: Literal["indicator", "openscript"]; file: str; sha256: str; bytes: int; id: str | None
@dataclass(frozen=True)
class Manifest:
    indicators: tuple[ModuleEntry, ...]; openscript: tuple[ModuleEntry, ...]
    skipped: tuple[dict, ...]           # {"file", "reason", "credential"?}
    digest: str                         # sha256 of the sorted (kind, file, sha256) list
    def as_json(self) -> dict
def manifest(username: str, *, credentials: Sequence[tuple[str, str]]) -> Manifest
```

### B2: No module carries a credential

**Status:** built (`d82b84332`) for the API key alone, read through
`database.auth_db.get_api_key_for_tradingview`.

**Files:** `services/chart_sync_modules.py`, `test/test_chart_sync_modules_api_key.py`
(renamed `test/test_chart_sync_modules_credentials.py`).

**Changes in this revision (findings 1, 2, 16, 23):**

1. The service reads no credential: `manifest`, `read_module` and
   `module_reply` take `credentials: Sequence[tuple[str, str]]`, the `(kind,
   value)` pairs D1 reads with A9's `account_credentials`. Remove
   `_read_account_key`, `_AccountKey` and every call into `database.auth_db`;
   a test pins that the module imports nothing from `database`.
2. Every file's bytes are searched for every value; a match is skipped as
   `{"file", "reason": "contains_credential", "credential": <kind of the
   first match>}` (the reason `contains_api_key` goes).
3. The check cache key is `(file sha256, first 16 hex of sha256 of the sorted
   values joined by NUL)`.

**Tests that prove it:** the built tests, moved to the argument; an indicator
holding the API key, one holding a broker token, one holding a Telegram bot
token and an OpenScript source holding an alert channel address are each
skipped with their kind and absent from `indicators`; a file holding another
64-hex string is listed; a changed credential set re-checks (a new key's match
is found, the old one's file listed again); an unchanged file with an unchanged
set is not searched twice (count the searches); an empty set lists everything;
no value appears in the log output, an exception or `as_json()`; the module
imports nothing from `database`.

**Commit:** `fix(chart-sync): check modules for every credential the caller passes`

### B3: Module bytes by hash

**Status:** built (`cf5e7f991`, `4531c1c6c`).

**Files:** `services/chart_sync_modules.py`, `test/test_chart_sync_module_reply.py`.

**Interface:** `read_module(username, sha256, *, credentials) -> tuple[bytes,
str] | None` and `module_reply(username, sha256, *, credentials) ->
tuple[int, dict[str, str], bytes]`.

**Changes in this revision:** the `credentials` argument; the bytes read for
serving are searched again and a match is the JSON 404 "This indicator is not
on OpenAlgo." (never served), whatever the manifest cache said.

**Tests that prove it:** the built tests with the argument, plus: a file
listed under one credential set and then served under a set that matches its
bytes is a 404 and no bytes are returned.

**Commit:** `fix(chart-sync): re-check a module's bytes for credentials when serving them`

### B4: Module documentation for devices

**Status:** built (`0efdf07e6`).

**Files:** `docs/custom-indicators.md`, `docs/openscript.md`.

**Changes in this revision:** the warning names every credential, not only the
API key ("never write your API key, a broker token, a bot token or a webhook
address into an indicator: a module holding one is not sent to devices, and
devices that read charts get every other module's bytes"); a setting whose
name looks like a key or token (the design's list) reaches devices with its
default value; on a phone, an indicator runs in a worker with no page and no
network, and one that needs the page is not loaded there; an indicator that
replaces a built-in id is dropped on a phone that does not run it, rather than
computed by the built-in.

**Tests that prove it:** the docs link check, if present, or a grep in review;
the example at `:471` sits next to the warning.

**Commit:** `docs(chart-sync): every credential, settings named like one, and indicators on phones`

---

## Track web

### C1: Stored drawings, pane fallbacks, the change signal and custom ids

**Status:** built (`05dcaab31` on `feat/chart-sync-web`): `storedDrawingEntries`,
`storedWorkspacePane`, `keys()`, `paneFromPreferences`, `captureEach`, and an
`onSetupChange()` with no argument.

**Files:** `frontend/src/lib/trading/terminal.ts`,
`frontend/src/lib/trading/workspaceState.ts`,
`frontend/src/lib/trading/preparedGrid.ts`,
`frontend/src/lib/trading/customIndicators.ts`,
`frontend/src/components/trading/ChartPane.tsx`,
`frontend/src/components/trading/WorkspaceGrid.tsx`,
`frontend/src/lib/trading/terminalStoredDrawings.test.ts`,
`frontend/src/lib/trading/paneFromPreferences.test.ts`,
`frontend/src/lib/trading/customIndicatorIds.test.ts`,
`frontend/src/components/trading/ChartPane.setupSignal.test.tsx`.

**Interface (this revision's changes marked):**

```ts
// terminal.ts
export type SetupChange =
  | { kind: 'stored'; key: string }     // from lsSet when the value changed: "draw:NSE:INFY", "indicators", …
  | { kind: 'layout' }                  // a study pane moved or folded, undo
  | { kind: 'loaded' }                  // a history load
// TerminalCallbacks.onWorkspaceChange?(change?: SetupChange)   changed: carries what changed
storedDrawingEntries(): Array<{ instrument: string; text: string }>
storedDrawingEntry(instrument: string): string | null            // new: one read, no listing
storedWorkspacePane(id: string): WorkspacePane | null
captureWorkspacePane(id: string, options?: { drawings?: boolean }): WorkspacePane   // changed: drawings: false skips them
// customIndicators.ts
export function customIndicatorIds(): Record<string, string>     // new: id -> file, from learned, else the stored manifest
export function subscribeCustomIndicatorIds(listener: () => void): () => void   // new: a module finished loading
// ChartPane props
onSetupChange?(paneId: string, change: SetupChange): void        // changed
// WorkspaceGrid props
onSetupChange?(paneId: string, change: SetupChange): void        // changed; its divider sends { kind: 'layout' }
```

**Changes in this revision (findings 5, 6, 19, 20):**

1. `lsSet` passes `{ kind: 'stored', key }` (the key after `${sk}-`) to
   `onWorkspaceChange`; the study pane move, fold and undo sites pass
   `{ kind: 'layout' }`; the history load passes `{ kind: 'loaded' }`.
   Autosave keeps calling `autosave.changed()` for every one of them, as today.
2. `ChartPane` forwards `onSetupChange(paneId, change)`; its pointer-up, wheel
   and key-up handlers still never call it.
3. `storedDrawingEntry(instrument)` reads one entry from the pane's own store.
4. `captureWorkspacePane(id, { drawings: false })` leaves `chart.drawings` out
   (so it does not serialise them, `terminal.ts:5088-5092`); the default stays
   as today for named-workspace autosave.
5. `customIndicatorIds()` and `subscribeCustomIndicatorIds()` from the
   `learned` map (`customIndicators.ts:301, 420`).

**Tests that prove it:** the built tests, plus: a drawing change reports
`{kind: 'stored', key: 'draw:NSE:INFY'}`, an indicator change `{kind: 'stored',
key: 'indicators'}`, an alert that triggers `{kind: 'stored', key: 'alerts'}`,
a study pane move `{kind: 'layout'}` and a history load `{kind: 'loaded'}`; a
`product` write reports nothing (as today); `storedDrawingEntry` returns one
entry's text and null for a missing one, from `localStorage` for a preset pane
and from the map for a named-workspace pane; `captureWorkspacePane(id,
{drawings: false})` has no `chart.drawings` and calls the drawing
controller's `toJSON` zero times; `customIndicatorIds()` maps a module's ids
(one replacing the built-in `ema`) to its file after it loads, falls back to
the stored manifest before, and its listener fires once per loaded module; a
pointer-up, a wheel and a key-up over a pane call only `onWorkspaceChange`.

**Commit:** `feat(trading): the change signal says what changed, and panes capture without drawings`

### C2: The chart setup builder

**Status:** under way (uncommitted `chartSync.ts` in the web worktree);
build it to this revision.

**Files:** `frontend/src/lib/trading/chartSync.ts`,
`frontend/src/lib/trading/chartSync.test.ts`,
`frontend/src/lib/trading/chartSync.versions.test.ts`,
`frontend/src/lib/trading/chartSync.bench.ts`.

**Interface:**

```ts
export type ChartSyncContext = 'grid' | 'draft' | `ws:${string}`
export function workspaceContext(onDetachedMaps: boolean, activeWorkspaceId: string | null): ChartSyncContext
export type EntryKey = string                        // `${context}|${pane}|${instrument}`
export type SkipReason = 'too_large' | 'invalid' | 'unsupported_version' | 'over_budget'
export interface ChartSyncEntry { context: ChartSyncContext; pane: string; instrument: string; text: string }
export function gridEntries(storage: Pick<Storage, 'length' | 'key' | 'getItem'>): ChartSyncEntry[]   // full scan only
export function checkEntry(entry: ChartSyncEntry):
  { ok: true; document: DrawingsDocument; bytes: number } | { ok: false; reason: SkipReason }
export interface Settled {                            // per account, kept by the hook
  workspace?: string; preferences?: string; customIds?: string
  entries: Record<EntryKey, { fp: string; at?: string; state: 'taken' | 'kept' | 'skipped' | 'refused' | 'dropped' }>
}
export interface Dirty { workspace: boolean; preferences: boolean; customIds: boolean; entries: Set<EntryKey> }
export interface ChartSyncInput {
  context: ChartSyncContext
  workspace: () => WorkspacePayload                   // captured only when the workspace is dirty
  entry: (key: EntryKey) => string | null             // one stored text
  timeframes: () => TimeframePreferencesDocument
  customIds: () => Record<string, string>
  deleteContexts: string[]
}
export function buildChanges(input: ChartSyncInput, dirty: Dirty, settled: Settled,
                             cache: FingerprintCache, mode: 'replace' | 'first_run' | 'mirror'): ChartSyncChanges
export function splitRequests(changes: ChartSyncChanges, head: RequestHead,
                              limits: { bytes: number; entries: number }): ChartSyncBody[]
export function fingerprint(text: string): string   // FNV-1a 64 over UTF-8, two 32-bit halves, 16 hex
export class FingerprintCache { get(key: EntryKey, text: string): string }   // (text, fp) per key, === before hashing
```

`buildChanges` captures the workspace only when it is dirty (each pane's
`chart` through `stripView`, `drawings` and `alerts` deleted,
`parseWorkspacePayload`), fingerprints `{context, workspace without
activePaneId}`, reads only the dirty entries, runs `checkEntry` on each (the
server's patterns, `migrateDrawings` for a 1.9.x array, a version in
`versions.json`, depth 64, 512 KiB), and emits a part only when its fingerprint
differs from `settled`; an entry settled and no longer stored is `null`;
entries failing `checkEntry` are returned as local skips, never sent.
`splitRequests` keeps every body at or under both limits, the workspace,
context, preferences and `custom_ids` in the first, a `present` list of one
`(context, pane)` never split; it sizes each entry once and serialises each
body once. `library` is the installed openalgo-charts version.

**Tests that prove it:** a two-pane capture with `viewport`, `barSpacing` and a
pinned price range produces panes with none of them and no `drawings` or
`alerts` in any `chart`; the result's workspace equals `put_first_run.json`'s
(read with `node:fs` from `../../../../test/fixtures/chart_sync/`) for the same
capture; `workspaceContext(false, 'W')` is `grid` (the Save As state),
`(true, 'W')` is `ws:<fnv>`, `(true, null)` is `draft`; the workspace
fingerprint changes with the context alone and not with `activePaneId` alone;
`gridEntries` over a `localStorage` holding `oa-trading-p0-draw:NSE:INFY`,
`oa-trading-p1-draw:NSE%3AX:Y`, `oa-trading-p0-draw` and
`oa-trading-p0-draw-scoped` returns the first two only; `checkEntry` migrates a
legacy array to version 2, refuses broken JSON, a version 4 document, an
instrument key with a space and a 600 KiB entry with their reasons; an
indicator setting named `token` is absent; with `settled` up to date nothing is
sent; with one entry dirty and changed only it is sent; a dirty entry equal to
its settled fingerprint (a kept first-run entry) is not sent; an entry settled
and gone from storage is `null`; **with 3 MiB stored and one entry dirty,
exactly one entry is parsed and one fingerprint computed** (spy on
`JSON.parse` and `fingerprint`), and the build finishes under 100 ms;
`fingerprint` gives the design's three vectors and no `BigInt` appears in the
module (a source check); `splitRequests` of 3 MiB of entries returns bodies
each at most 768 KiB and 1,000 entries, the first with the workspace,
together holding every entry once, calling `JSON.stringify` once per body;
`chartSync.versions.test.ts` pins `versions.json` to the installed library
(`CHART_STATE_VERSION` in `chart_state`, `DRAWING_STATE_VERSION` and
`migrateDrawings`' output in `drawings`, `VERSION` equal to `library`).

**Commit:** `feat(trading): build only what changed in the chart setup the server keeps for devices`

### C3: The save client and hook

**Status:** to build.

**Files:** `frontend/src/api/chartSync.ts`, `frontend/src/lib/trading/chartSyncStore.ts`,
`frontend/src/hooks/useChartSync.ts`, `frontend/src/hooks/useChartSync.test.tsx`,
`frontend/src/lib/trading/chartSyncStore.test.ts`.

**Interface:** `useChartSync({ account, sources, paused })` returning
`{ changed(signal: ChartSyncSignal): void; mirror(): Promise<void>;
devicesReading: boolean }`, where a signal is `{ pane, change: SetupChange }`,
`{ page: 'workspace' | 'preferences' | 'context' }` or `{ removed: string }`
(a context to delete), and `sources()` returns a `ChartSyncInput` or null.
`chartSyncStore.ts` keeps `Settled` and the local skips per account in
IndexedDB (`oa-chart-sync`, store `accounts`) with an in-memory copy, and the
three small `localStorage` keys `oa-chart-sync:<account>:writer`, `:ack`
(`{store_id, revision}`, or `{replaced: true}` until the first run over a
replaced copy is acknowledged) and `:pending` (`{store_id, revision, keys}` up to
8 KiB, else `keys: "all"`). Writes use `fetchCSRFToken()` from `@/api/client`.

Rules ([Web write path](chart-sync.md#web-write-path)): the signal table of
[What counts as a change](chart-sync.md#what-counts-as-a-change); debounce 2 s,
one in flight; a `replace` only from a visible page with input since load, and
sent on the first input when only the gate held it; the summary once per load
when `:ack` exists (replacement, `pruned_contexts`, pending); the first run in
idle chunks, in parts, `:ack` after the last part, with `acked_at` after a
replacement; every answered part settled (taken, kept, skipped, refused,
dropped), and `removed` applied as the design says; any 413 halves both
targets; a 400 is final for its body, except `reason: "csrf"`, resent once
with a fresh token; 409 three times, 429 a minute, 503 and other failures 5 s,
15 s, 60 s and 5 minutes then stop until the next change or load; 401 stops
until load; every promise caught; no toast while `devices_reading` is false.

**Tests that prove it (fake timers, mocked fetch, fake IndexedDB):** one change
sends one PUT 2 s later and three quick changes still one; a change during a
save sends one more after it; a `changed()` with an unchanged body sends
nothing; a hidden page sends nothing until visible; no input since load sends
no `replace`, and the first pointer input then sends it; the first open with no
`:ack` sends `first_run` with every `grid` entry in `localStorage` once panes
are mounted, with no input, even when one pane cannot be captured, reading in
idle chunks; a first run larger than 768 KiB or 1,000 entries goes in several
requests, each chained on the previous reply's revision, and `:ack` is
written only after the last; **a first run whose reply keeps `NSE:NIFTY`,
followed by an alert signal and a history load, sends no PUT; and a later
interval change sends the workspace and not `NSE:NIFTY`**; a pending change
dropped because another browser saved is settled and not carried by the next
unrelated save; a reply's `store_id` other than `:ack`'s, or a summary revision
below it, clears `:ack` and runs `first_run` again with `acked_at` for entries
still equal to what the old store took, and none for kept ones; a summary
listing a pruned `ws:` context makes that context's entries go up the next time
it is on screen; a reply's `evicted` entry is not sent again until its text
changes, and a `pruned_empty` one is not sent again; a pending flag whose
`{store_id, revision}` equals the summary's sends on load; an HTML 413 halves
the request size and sends again, never toasting; a 400 `malformed` is not
retried and its parts are not sent again until changed; a 400 `csrf` fetches a
token and resends once; a 503 is retried four times and then not until the next
change; no `unhandledrejection` is raised in any of these (listener asserts);
with `devices_reading: false` in every reply, two minutes of failures, a
skipped entry and a removed credential show **no toast**; with it true they
show the design's sentences once per page; **with `localStorage` filled to its
quota, the terminal's drawing write still succeeds and chart sync writes
nothing to `localStorage` beyond its three keys**; without IndexedDB the hook
works from memory; an account change uses the new account's records and never
sends the old account's body; no request carries an API key or an
`Authorization` header.

**Commit:** `feat(trading): save the chart setup for devices a moment after a change`

### C4: Wiring on the trading page

**Status:** to build.

**Files:** `frontend/src/pages/Trading.tsx`.

`Trading.tsx` calls `useChartSync` next to `useWorkspaceAutosave`; `sources`
assembles the workspace per pane (live `captureWorkspacePane(id, {drawings:
false})`, this page's last good capture, `storedWorkspacePane`, or
`captureEach`'s snapshot panes for a prepared grid), the context
`workspaceContext(visibleGrid.current !== null, activeWorkspaceId)`, one entry
by key (`localStorage` for `grid`, the on-screen terminal's
`storedDrawingEntry` otherwise), `chartTimeframePreferences()`'s document,
`customIndicatorIds()` and the queued `delete_contexts`; one
`noteWorkspaceChanged()` replaces every direct `autosave.changed()` call
(`:941, 1124, 1145, 1217, 1381`) and also signals chart sync; `ChartPane` and
`WorkspaceGrid` get `onSetupChange={sync.changed}` beside
`onWorkspaceChange={autosave.changed}` (`:1595, 1654`);
`chartTimeframePreferences().subscribe(…)` and
`subscribeCustomIndicatorIds(…)` in effects; a change of the context (open,
Save As, remove) signals `{ page: 'context' }`; `onRemoved` signals the
removed workspace's context; the layout menu gains "Send this browser's charts
to your devices", rendered only while `sync.devicesReading` is true, which
calls `sync.mirror()`.

**Tests that prove it:** covered by C5; `npx biome check` and the type check
pass.

**Commit:** `feat(trading): send chart setup changes from every place they happen`

### C5: Integration on the trading page

**Status:** to build.

**Files:** `frontend/src/pages/Trading.test.tsx`.

**Tests that prove it:** with the existing page harness, adding a study in pane
`p0` leads to one PUT whose workspace holds the study and whose drawings hold
nothing; a wheel zoom, a pan (pointer down, move, up) and a click that only
focuses another pane send **no** PUT; drawing on `NSE:INFY` then switching
symbol sends the INFY entry once and the workspace once; dragging the grid
divider, changing the layout preset, toggling a link setting and adding an
interval favourite each send one PUT; **Save As from the preset grid keeps
`workspace_context: "grid"` (or sends nothing), and after a reload that opens
the saved workspace the next save carries `ws:…` with the workspace's entries
under it, never touching the `grid` entries; removing the active workspace
while its grid stays sends `draft` with `delete_contexts: ["ws:…"]` in the same
body, and the server-side refusal "the one on screen" cannot apply**; an alert
that triggers sends nothing; toggling one-click (`oa-trading-armed`) sends
nothing; with `devices_reading` false no toast and no "Send this browser's
charts to your devices" entry appear, and the four pinned accessible names of
the toolbar are unchanged; with it true the entry appears in the layout menu.

**Commit:** `test(trading): chart setup saves follow configuration changes only`

---

## Deferred until device sign-in merges

Start these after `feat/device-auth` is merged into `feat/chart-sync` and the
three tracks are merged. Each only wires finished pieces together.

**Status: built** on `feat/chart-sync-device` and merged into
`feat/chart-sync` at `e9f32216e`: D1 `ff3e4c6a4`, D2 `22e859a9b` (committed
first), D3 `e3c387a74`, D4 `91a5e9270`, and `c2ba40454` for what a device's
manifest says when custom JavaScript indicators are not sent (owner decision:
none reach a device in 0.2.0).

### D1: Device read routes

**Files:** `blueprints/chart_sync.py`, `test/test_chart_sync_read_routes.py`.

`GET /chart-sync/api/state` and `GET /chart-sync/api/modules/<sha256>`, both
`@session_or_device("read:charts")` with `current_username()`. Each first
calls `account_credentials(username)`; `CredentialsUnavailable` is a 503
`check_unavailable`. The state route then calls `state_reply(username,
manifest=m.as_json(), manifest_digest=m.digest, credentials=c.values(),
version=negotiate_version(request.args.get("v")), budget=…, if_none_match=…,
accept_encoding=…)` with `m = chart_sync_modules.manifest(username,
credentials=c.patterns)`; the module route calls `module_reply(username,
sha256, credentials=c.patterns)`.

**Tests that prove it:** a session GET returns the document and an ETag; the
same request with that `If-None-Match` is 304; `?v=1` and no `v` give version
1, `?v=x` is a JSON 400; a device token with `read:charts` gets 200 and
`check_session_validity` and every `flask.session` read are patched to fail the
test; a token without `read:charts` is 403 with `scope="read:charts"` in
`WWW-Authenticate` and the sentence; a revoked grant is 401; an **MCP access
token** (signed with the same keys, `aud` `MCP_PUBLIC_URL/mcp`) is 401 on both
routes; an API key in the query or body gets nothing (401); with the
credential reader raising, both routes are a JSON 503 `check_unavailable` and
serve no bytes; a module by its hash returns its bytes; a stale hash is a JSON
404 not counted by `Error404Tracker`; the 61st state GET of one grant in a
minute is a JSON 429 while another grant still gets 200.

**Commit:** `feat(chart-sync): devices read the chart setup and modules with read:charts`

### D2: Charts becomes a permission devices can be given

**Files:** `utils/device_auth/scopes.py`, `utils/device_auth/clients.py`,
`blueprints/device_oauth.py`, `blueprints/chart_sync.py` (the instrument view),
`test/test_device_auth_catalogue.py`, `test/test_device_oauth_endpoints.py`,
`test/test_chart_sync_instrument_route.py`.

`read:charts` `grantable=True`, `default_ticked=True`, label "Charts"; both
clients' default scopes gain it; discovery's `scopes_supported` includes it,
`scopes_reserved` is `["write:charts"]`, and the `chart_sync` block is built
from the request's address with the existing link helper, with
`instrument_endpoint` `/chart-sync/api/instrument`; `GET
/chart-sync/api/instrument` is device-only (`authenticate_device_request("read:charts")`,
a request with no Bearer header is 401) and calls `get_instrument_facts`.

**Tests that prove it:** the catalogue test sees `read:charts` grantable and
ticked, `write:charts` still reserved and refused by `/oauth/device/code` with
`invalid_scope`; a device code requested with no scope gets the new defaults;
refresh cannot add `read:charts` to a grant approved without it; discovery
lists the block with URLs on the request's host for a LAN and a domain address,
and still has `Cache-Control: no-store` and `Vary: Host`; with device sign-in
off the block is absent; the instrument route answers a device token with
`read:charts`, refuses one without, refuses an MCP token and a session cookie
alone; `/openscript/instrument` is unchanged (its existing tests pass
untouched); MCP's `/.well-known/oauth-authorization-server` still lacks
`read:charts`; a device token with `read:charts` is refused on `/mcp`.

**Commit:** `feat(device-auth): Charts becomes a permission devices can be given`

### D3: devices_reading

**Files:** `services/chart_sync_service.py`, `test/test_chart_sync_devices_reading.py`.

`devices_reading(username)` is true when any live grant of the user (not
revoked, within its lifetime, through the device-auth service's grant reader)
holds `read:charts`; cached for 30 s in a `LockedTTLCache` invalidated by
device-auth's sign-out invalidation.

**Tests that prove it:** no grant: false; a live grant without `read:charts`:
false; with it: true; after its sign-out: false at once; the summary and the
PUT reply carry it.

**Commit:** `feat(chart-sync): the web knows when a device reads its charts`

### D4: Device sign-in documents

**Files:** `docs/prd/device-auth.md` (follow-up section points to
`chart-sync.md`; the scope table's status for `read:charts` becomes Grantable;
the token-auth section names `/chart-sync/api/*` as its first users and says
`/openscript/instrument` stays session only).

**Commit:** `docs(device-auth): read:charts is grantable for chart sync`

## After the tracks

### V1: Documentation and changelog

**Files:** `docs/userguide` page for the trading terminal (one paragraph:
devices get the chart setup; the "Send this browser's charts to your devices"
entry), `docs/CHANGELOG.md` stanza for 2.0.3.7 (the new permission, the two
tables, created at startup and by their migration, which does not block an
upgrade; the routes; the 1 MiB request size that fits every install; what is
not synced; settings named like a key or token and every credential the
server holds are removed; chart sync pauses while a saved credential cannot be
read; custom indicators holding a credential not sent), `docs/INDEX.md`
(status of the chart sync row), `CLAUDE.md` ("Bumping openalgo-charts": update
`test/fixtures/chart_sync/versions.json` and the server's accepted versions in
the same change), and the affected diagrams in `openalgo-docs` (CLAUDE.md,
"Architecture changes also update the docs diagrams").

**Commit:** `docs(chart-sync): devices, permissions and the changelog`

### V2: Verification before review

- `uv run pytest test/test_chart_sync_*.py test/test_migrate_chart_sync.py
  test/test_device_auth_catalogue.py test/test_device_oauth_endpoints.py -v`;
  every existing MCP test file unchanged; the full suite; the gthread suite on
  Linux or WSL with `-rfs`.
- `cd frontend && npx vitest run` on the changed files and the trading page;
  `npx biome check`; `npm run build` (do not stage `dist/`).
- `fd-audit` on the change (database, files).
- Scratch instance on the ports above, behind an nginx with the default
  `client_max_body_size`: a browser with 3 MiB of drawings completes its first
  run; sign a test device in through the device-auth flow with Charts ticked;
  `curl` the state with the Bearer token, `?v=1` and `--compressed`, then again
  with its ETag (304); fetch one module by hash and check `sha256sum`; a module
  holding the API key is not listed; save from a browser and see the revision
  move; a pan, a zoom and an alert firing do not; a second browser opened once
  and left alone sends nothing after its first run; a token without Charts gets
  403; with the API key row's ciphertext made unreadable (a copy of the
  database with another pepper), saves and reads answer 503 and nothing is
  served.
- The two folders on the scratch instance hold only test files.

**Commit:** none (fixes found here get their own commits).

## Order and dependencies

```
Track server-store:   A1 -> A2 -> A3
                      A1 -> A9
                      A1, A2 -> A4 -> A5
                      A4 -> A6
                      A1, A4, A9 -> A7
                      A8 (needs nothing earlier)
Track server-modules: B1 -> B2 -> B3; B4 any time
Track web:            C1 -> C2 -> C3 -> C4 -> C5
Deferred:             device-auth merged, A6, A9, B3 -> D1
                      device-auth merged -> D2
                      device-auth merged, A4 -> D3
                      D2 -> D4
After:                everything -> V1 -> V2
```

The three tracks continue now and share no file. The mobile tasks M4 and later
need D1 and D2 on a reachable scratch server.
