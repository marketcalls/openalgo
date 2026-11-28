# Chart Sync Implementation Plan (server and web)

The design is [chart-sync.md](chart-sync.md); read it first. The app side has
its own plan in [chart-sync-mobile.md](chart-sync-mobile.md#tasks). This plan
builds the server and web side in three tracks that run at the same time, in
separate worktrees, with no file in common:

| Track | Brief | Tasks | Needs device sign-in |
|---|---|---|---|
| `server-store` | [chart-sync-track-server-store.md](chart-sync-track-server-store.md) | A1 to A8 | No |
| `server-modules` | [chart-sync-track-server-modules.md](chart-sync-track-server-modules.md) | B1 to B4 | No |
| `web` | [chart-sync-track-web.md](chart-sync-track-web.md) | C1 to C5 | No |
| Deferred | this file, [Deferred](#deferred-until-device-sign-in-merges) | D1 to D4 | Yes |
| After all | this file, [After the tracks](#after-the-tracks) | V1, V2 | |

Each task is reviewable on its own and ends in its own commit.

## Before starting

- Each track works on its own branch cut from `feat/chart-sync` at the commit
  that added these briefs, in its own worktree
  (`git -C /Users/openalgo/openmobile/openalgo-chartsync worktree add -b feat/chart-sync-<track> /Users/openalgo/openmobile/openalgo-chartsync-<track> feat/chart-sync`),
  with `frontend/node_modules` and `.venv` linked from
  `/Users/openalgo/openmobile/openalgo-chartsync` (never copied from, or
  written into, any other checkout). Tracks merge back into `feat/chart-sync`
  in any order; they share no file.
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

- **The PUT body and reply** ([What a save contains](chart-sync.md#what-a-save-contains),
  [Merge rules](chart-sync.md#merge-rules)): `mode`, `store_id`,
  `base_revision`, `writer`, `library`, `workspace_context`, `workspace`,
  `preferences`, `drawings[context][pane][instrument]` (a document or `null`),
  `present`, `delete_contexts`; the reply's `store_id`, `revision`, `saved_at`,
  `workspace`, `taken`, `kept`, `skipped`, `evicted`, `removed_private`,
  `removed_api_key`, `devices_reading`.
- **The summary** `{store_id, revision, saved_at, writer_id, devices_reading}`.
- **The limits** ([Limits](chart-sync.md#limits)): request 1 MiB (server) and
  768 KiB (web), workspace 512 KiB, document 512 KiB, preferences 64 KiB, the
  context, pane and instrument patterns.
- **The fixtures** `test/fixtures/chart_sync/put_first_run.json` and
  `put_replace.json`, committed with the design. They were produced by the
  library's own `parseWorkspacePayload`, `stripView`, `migrateDrawings` and
  `instrumentDrawingsKey` (openalgo-charts 2.7.5); `put_replace.json` holds a
  lone surrogate in a text drawing (`"Breakout \ud83d"`), a `null` entry, a
  named-workspace context and a `delete_contexts`. Both tracks read them; no
  track edits them.
- **The manifest** `services.chart_sync_modules.manifest(username) -> Manifest`
  with `Manifest.as_json() -> dict` (`{"indicators", "openscript", "skipped"}`)
  and `Manifest.digest -> str` (64 hex); `module_reply(username: str,
  sha256: str) -> tuple[int, dict[str, str], bytes]`. Track `server-store` never imports it;
  D1 joins the two.
- **The state reply** `services.chart_sync_service.state_reply(username, *,
  manifest: dict, manifest_digest: str, budget: int | None, if_none_match: str
  | None, accept_encoding: str | None) -> tuple[int, dict[str, str], bytes]`.
- **The devices seam** `services.chart_sync_service.devices_reading(username)
  -> bool`, returning `False` until D3.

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
`uv run ruff format`. `fd-audit` after any task touching the database or files.

---

## Track server-store

### A1: Document checks and canonical JSON

**Files:** `utils/chart_sync/__init__.py`, `utils/chart_sync/document.py`,
`test/test_chart_sync_document.py`.

**Interface:**

```python
FORMAT = "openalgo.chart-setup"; VERSION = 1
LIMITS: dict[str, int]  # request 1_048_576, workspace 524_288, document 524_288,
                        # preferences 65_536, nodes 250_000, depth 64, contexts 16,
                        # panes 16, instruments 2_000, stored_drawings 8_388_608
PRIVATE_NAMES: frozenset[str]  # openalgo-charts@2.7.5 src/workspace/json.ts:22-27, verbatim
CONTEXT_RE  # ^(grid|draft|ws:[0-9a-f]{16})$
PANE_RE     # ^[A-Za-z0-9_-]{1,32}$
INSTRUMENT_RE  # ^(?:[A-Za-z0-9\-_.!~*'()%]{1,100}:)?[A-Za-z0-9\-_.!~*'()%]{1,100}$, total <= 200

class ChartSetupError(Exception):
    status: int      # 400 or 413
    reason: str      # "malformed", "request_too_large"
    message: str     # a sentence for a trader

@dataclass(frozen=True)
class Entry:
    context: str; pane: str; instrument: str
    text: str | None          # canonical JSON (ASCII) of the document, None for a delete
    sha256: str | None; bytes: int; empty: bool

@dataclass(frozen=True)
class SaveRequest:
    mode: Literal["replace", "first_run", "mirror"]
    store_id: str | None; base_revision: int | None
    writer: str; library: str
    workspace: str | None              # canonical text, view removed; None when absent
    workspace_sha: str | None          # of the canonical text without activePaneId
    workspace_context: str | None
    workspace_panes: list[dict]        # [{"id", "instrument"}]
    workspace_too_large: bool
    preferences: str | None; preferences_sha: str | None
    entries: list[Entry]
    skipped: list[dict]                # {"context","pane","instrument","reason":"too_large"}
    present: dict[str, dict[str, list[str]]]
    delete_contexts: list[str]
    removed_private: int; removed_api_key: int

def parse_save_request(raw: bytes, *, secrets: Sequence[str] = ()) -> SaveRequest
def canonical_json(value) -> str      # sort_keys, separators=(",", ":"), ensure_ascii=True, allow_nan=False
def sha256_hex(text: str) -> str
def instrument_key(exchange: str, symbol: str) -> str   # encodeURIComponent rule, as the library
```

`parse_save_request` refuses a body over 1 MiB (413 `request_too_large`),
decodes with `json.loads(parse_constant=…)` refusing `NaN`/`Infinity`, turns a
`RecursionError` or `ValueError` into a 400, walks the tree **iteratively**
(an explicit stack) once, counting nodes and depth, removing private names
(lower case, `[^a-z0-9_]` and `_` removed, as the library does, the
normaliser memoised with `functools.lru_cache(maxsize=4096)`) and replacing any
string value containing one of `secrets` with `""`. It deletes `chart.alerts`,
`chart.drawings`, `chart.viewport` and `chart.barSpacing` from every pane,
checks the workspace shape (object; `panes` 1 to 16 objects with unique string
`id` matching `PANE_RE`; `activePaneId` names one; `layout` and `sync`
objects), `workspace_context` (required with a workspace), each drawings
document (`version` 2 or 3, `drawings` a list) or `null`, the context, pane and
instrument patterns, `preferences` (only `timeframes`, a `{version: 1,
favorites, custom}` object, at most 64 KiB), `present` (only with `mirror`),
`delete_contexts` (pattern, never the body's own `workspace_context`), `writer`
(`^[A-Za-z0-9_-]{8,32}$`), `library` (`^\d+\.\d+\.\d+$`) and `store_id`
(`^[0-9a-f]{16}$` or null). A workspace over 512 KiB sets
`workspace_too_large` and drops the workspace; a document over 512 KiB goes to
`skipped` with `too_large`; neither refuses the request.

**Tests that prove it:** both fixtures parse, and `put_first_run.json` yields
three entries, `workspace_context` `grid` and `workspace_panes`
`[{"id": "p0", "instrument": "NSE_INDEX:NIFTY"}, {"id": "p1", "instrument": "NSE:M%26M"}]`;
`put_replace.json` yields a delete for `NSE:SBIN`, an entry in
`ws:0c4e7d21a9b3f655` and its text drawing's lone surrogate **stores**:
`canonical_json` and `sha256_hex` succeed and the text decodes back to
`"Breakout \ud83d"`; 100,000 nested `[` is a 400 `malformed` with a sentence,
not a 500; a 1 MiB plus one byte body is 413 `request_too_large`; one past each
other limit behaves as the design says (workspace and document skipped and
reported, nodes and depth 400), one under passes; `NaN`, `Infinity`, a
non-object root, a duplicate pane id, an `activePaneId` naming no pane, a pane
id with a space, drawings version 1, a context `ws:XYZ`, an instrument key with
a space or two colons and `present` outside `mirror` are 400; `apikey`,
`API_KEY`, `access-token`, `armed` and `oneClick` are removed at depth 1, inside
an indicator's settings, inside a drawing's `props` and inside an array, and
`removed_private` counts them; with `secrets=["abc…64 hex"]`, a drawing label
and an indicator setting holding the key become `""` and `removed_api_key`
counts them; `alerts`, `drawings`, `viewport` and `barSpacing` inside a pane's
`chart` are gone; `workspace_sha` is the same for two bodies differing only in
`activePaneId`; `canonical_json` of two orderings of the same object is
identical and ASCII only; `instrument_key("NSE", "M&M") == "NSE:M%26M"`; no
message contains a status code, a field path or an exception name.

**Commit:** `feat(chart-sync): validate and normalise a chart setup save`

### A2: Database module

**Files:** `database/chart_sync_db.py`, `utils/db_sessions.py` (register the
session), `test/test_chart_sync_db.py`.

**Interface:**

```python
class ChartSyncState(Base): ...     # the design's head table
class ChartSyncDrawing(Base): ...   # the design's drawings table, index (username, changed_at)
def init_db() -> None
def read_head(username: str, *, with_texts: bool = False) -> Head | None   # hashes only unless asked
def read_entry_shas(username: str, keys: Iterable[tuple[str, str, str]]) -> dict[tuple, str]
def read_entry_meta(username: str, *, contexts: Iterable[str] | None = None,
                    panes: Iterable[str] | None = None) -> list[EntryMeta]   # no document column
def read_entry_texts(username: str, keys: Iterable[tuple[str, str, str]]) -> dict[tuple, str]
def write_save(username: str, expected_revision: int, *, head: HeadWrite,
               upserts: list[EntryWrite], deletes: list[tuple[str, str, str]],
               delete_contexts: list[str]) -> bool   # one transaction; False when the CAS lost
def touch_context(username: str, revision: int, contexts_seen: str) -> None  # keeps the revision
```

`write_save` runs, in one transaction, the head's compare-and-set first (an
`INSERT` with `store_id = secrets.token_hex(8)` when `expected_revision == 0`
and no row exists, whose `IntegrityError` is a lost race; otherwise `UPDATE …
SET revision = revision + 1 … WHERE username = :u AND revision = :expected`),
then the upserts (ORM `merge` or a dialect upsert on the composite key), the
deletes and the context deletes, then commits; a compare-and-set that changed
no row rolls back and returns False. Engine from `create_db_engine()`
(NullPool).

**Tests that prove it:** insert then read, with a 16-hex `store_id`; a second
insert at revision 0 returns False; an update at the stored revision returns
True, the revision grows by one and the upserts landed; an update at a stale
revision returns False and changes **no** row in either table (the upserts
rolled back); `read_head` and `read_entry_meta` issue queries that select no
`workspace`, `preferences` or `document` column (inspect the compiled SQL); a
context delete removes every row of that context and no other; a non-ASCII-free
canonical text round-trips byte for byte; the session is in
`utils/db_sessions` and released by the teardown.

**Commit:** `feat(chart-sync): head and drawings tables with compare-and-set saves`

### A3: Migration

**Files:** `upgrade/migrate_chart_sync.py`, `upgrade/migrate_all.py`
(`MIGRATIONS` and `REQUIRED_MIGRATIONS`), `test/test_migrate_chart_sync.py`.

**Tests that prove it:** on a copy of a populated `openalgo.db` without the
tables the script creates both and the index; a second run changes nothing and
exits 0; `--status` reports present or missing for each; `migrate_all.py` lists
the script once, last; no other table is touched (row counts before and
after).

**Commit:** `feat(chart-sync): migration for the chart setup tables`

### A4: Store service: save, merge, prune, identity

**Files:** `services/chart_sync_service.py`, `test/test_chart_sync_service.py`.

**Interface:**

```python
@dataclass(frozen=True)
class SaveResult:
    store_id: str; revision: int; saved_at: datetime
    workspace: Literal["taken", "same", "kept", "too_large", "absent"]
    taken: list[tuple[str, str, str]]; kept: list[tuple[str, str, str]]
    skipped: list[dict]; evicted: int; removed_private: int; removed_api_key: int
def save(username: str, request: SaveRequest, *, openalgo_version: str, now=None) -> SaveResult
def summary(username: str) -> dict          # store_id, revision, saved_at, writer_id, devices_reading
def devices_reading(username: str) -> bool  # False; D3 wires it
```

`save` follows [The write](chart-sync.md#the-write): read phase (head hashes,
the named entries' shas), decisions per [Merge rules](chart-sync.md#merge-rules)
(`replace`, `first_run` with `taken`/`kept`, `mirror` with `present`; `null`
deletes; a workspace equal by `workspace_sha` is `same`), budgets and pruning
(empty documents older than 30 days, contexts not on screen for 90 days,
contexts beyond 16 by `contexts_seen`, instruments beyond 2,000 per
`(context, pane)` and non-empty bytes beyond 8 MiB by oldest `changed_at`,
never an entry of this request and never the current instrument of a pane in
`workspace_panes`), nothing written when nothing changed (with
`touch_context` at most once a day), then `write_save`; a lost write re-reads
and decides again, three attempts, then a 409 `ChartSetupError` with the
design's sentence.

**Tests that prove it (fixtures from `test/fixtures/chart_sync/`):**
`put_first_run.json` on an empty store stores three entries, `workspace:
"taken"`, a new `store_id`, revision 1; the same body again is revision 1,
`workspace: "same"`, every entry `taken`, nothing written (patch `write_save`
to fail the test); the same workspace with another `activePaneId` is `same`;
after it, `put_replace.json` updates `NSE:INFY`, deletes a stored `NSE:SBIN`
(its `store_id` and `base_revision` differ from the store's and are not
refused), adds the `ws:` entry, deletes every entry of the listed context and
keeps `NSE_INDEX:NIFTY`; an
unchanged entry keeps its `changed_at`; a changed one moves it; `first_run`
onto a stored setup keeps the workspace and preferences (`workspace: "kept"`),
adds a missing instrument, counts an identical one as `taken` and lists a
different one in `kept`; `mirror` with `present` deletes the stored entries of
that `(context, pane)` it does not list and none elsewhere; the 2,001st
instrument evicts the oldest non-empty one and an empty document does not
count; past 8 MiB the oldest are evicted, never the current instrument of a
pane on screen, and the workspace in the same request is still `taken`; an
empty document 31 days old is pruned at the next save, one 29 days old is not;
a context last on screen 91 days ago is pruned; revision grows by exactly one
per stored change; **race at the write:** `write_save` patched to run a
competing `save` first, then the original, and both changes are present with
the revision two higher; three lost writes in a row raise 409; `summary` on no
row is `{store_id: None, revision: 0, …, devices_reading: False}`.

**Commit:** `feat(chart-sync): save per entry under a revision, with pruning`

### A5: Race tests under real threads

**Files:** `test/test_gthread_chart_sync.py`.

**Tests that prove it:** eight threads behind a `threading.Barrier` each save a
different instrument for the same user; every instrument is stored and the
revision is the start plus eight; eight `first_run` saves of different
workspaces on an empty store leave exactly one workspace and every instrument,
and seven of them report `workspace: "kept"`; one `store_id` results; the test
names only threads it started. Run with the gthread suite command from
CLAUDE.md, with `-rfs`.

**Commit:** `test(chart-sync): concurrent saves under real threads`

### A6: The state reply: view, ETag, 304, gzip

**Files:** `services/chart_sync_service.py`, `test/test_chart_sync_state_reply.py`.

**Interface:** `state_reply(username, *, manifest, manifest_digest, budget,
if_none_match, accept_encoding) -> (status, headers, body)` and
`etag_matches(header: str | None, current: str) -> bool`.

Chooses entries as [`GET /chart-sync/api/state`](chart-sync.md#get-chart-syncapistate)
says from `workspace_panes` and `read_entry_meta`, computes the ETag from the
head's hashes, the budget, the manifest digest and the chosen entries' keys,
hashes and `changed_at`, answers 304 from metadata alone, otherwise reads the
chosen texts and joins the document as text; gzip (level 5) with `gzip` in
`Accept-Encoding` and 1 KiB or more, cached per `(username, etag)` in a
`LockedTTLCache(maxsize=8, ttl=600)`; headers as the design lists.

**Tests that prove it:** after the first-run fixture, a reply is 200 with
`format`, `version`, `store_id`, both panes' entries, `drawings_omitted: 0`,
and the `modules` dict passed in; the stored texts appear in the body byte for
byte (patch `json.loads` to fail the test); the same `If-None-Match` is 304 with
no body and the ETag, and neither `read_head(with_texts=True)` nor
`read_entry_texts` is called (patched to fail); weak `W/"…"`, a comma list with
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

**Commit:** `feat(chart-sync): a device's view of the chart setup, with an ETag`

### A7: Web routes: save and summary, errors in the API's shape

**Files:** `blueprints/chart_sync.py`, `app.py` (register the blueprint; add
`/chart-sync/api/` to the 404 handler's JSON namespaces at `:658`),
`test/test_chart_sync_web_routes.py`.

**Interface:** `chart_sync_bp` with `PUT /chart-sync/api/state` and
`GET /chart-sync/api/summary`, both `@check_session_validity`, CSRF from the
global protection, the design's limits through Flask-Limiter keyed on the
session user. A `Content-Length` over 1 MiB is refused before the body is read;
a body without one is read to at most 1 MiB plus one byte. `Authorization` is
never read. The secrets passed to `parse_save_request` are the account's API
key from `get_api_key_for_tradingview(username)` when one exists. Blueprint
error handlers for 400, 404, 405, 413, 429 and 500 answer
`{"status": "error", "message": …}` (plus `reason` on 413); the 500 one logs
with `logger.exception`. One WARNING line when private names or the key were
removed, with the counts and never a value.

**Tests that prove it:** a signed-in PUT of `put_first_run.json` stores and
returns revision 1 with `store_id`, `taken`, `devices_reading: false`; without
the CSRF token it is refused with JSON (CSRF on); without a session 401 JSON;
the same PUT with an `Authorization: Bearer junk` header added **still
succeeds** (the header is ignored) and `InvalidAPIKeyTracker` is not called; a
Bearer header with no session is refused by the session check and nothing is
stored; a 1 MiB plus one byte `Content-Length` is a JSON 413
`request_too_large` without reading the body (a stream that fails when read);
malformed JSON is a JSON 400 with a sentence; the summary returns the stored
store id, revision and writer id; the 61st PUT in a minute is a JSON 429 (no
redirect); a service that raises is a JSON 500 with the sentence (no redirect)
and a logged exception; an unknown path under `/chart-sync/api/` is a JSON 404
from the app's handler; a 404 the views return themselves does not call
`Error404Tracker.track_404` (patched to fail); responses set no cookie other
than the session's; the log line names the counts and not the value.

**Commit:** `feat(chart-sync): the web saves its chart setup to the server`

### A8: Remote MCP stays as it is

**Files:** `test/test_chart_sync_mcp_unchanged.py`.

**Tests that prove it:** `git diff --quiet <merge base with main> -- utils/oauth_codes.py utils/oauth_keys.py utils/oauth_tokens.py database/oauth_db.py blueprints/mcp_http.py blueprints/mcp_oauth.py`
(the device-auth pattern; skipped with a reason outside a git checkout); MCP's
`/.well-known/oauth-authorization-server` on a minimal app has exactly the
`scopes_supported` it has on `main` and no `read:charts`; `chart_sync_bp`
registers no route under `/mcp` or `/.well-known/`.

**Commit:** `test(chart-sync): remote MCP is untouched by chart sync`

---

## Track server-modules

### B1: Module manifest

**Files:** `services/chart_sync_modules.py`, `test/test_chart_sync_modules.py`.

**Interface:**

```python
@dataclass(frozen=True)
class ModuleEntry: kind: Literal["indicator", "openscript"]; file: str; sha256: str; bytes: int; id: str | None
@dataclass(frozen=True)
class Manifest:
    indicators: tuple[ModuleEntry, ...]; openscript: tuple[ModuleEntry, ...]
    skipped: tuple[dict, ...]           # {"file", "reason"}
    digest: str                         # sha256 of the sorted (kind, file, sha256) list
    def as_json(self) -> dict
def manifest(username: str) -> Manifest
```

Copies the name patterns of `blueprints/custom_indicators.py:39` and
`services/openscript_store.py:44` (a test pins them equal; the service imports
no blueprint); hashes through a `LockedTTLCache` (`get_or_load`, key `(path,
size, mtime_ns, ctime_ns)`, a day, 512 entries); skips links and resolved paths
outside the folder (`outside_folder`); applies 64 files per kind, 256 KiB per
file and 4 MiB in all, by name order, listing the rest in `skipped`
(`too_many`, `too_large`).

**Tests that prove it:** a folder of three indicators and two scripts lists
each with the right hash and `openscript:<stem>` id; a name the pattern refuses,
a `.oscript.program.json`, a `.bak` and a directory are not listed; a symbolic
link inside the folder pointing outside it is skipped as `outside_folder`; a
257 KiB file is `too_large`; the 65th file is `too_many`; a second listing with
nothing changed hashes nothing (patch `hashlib.sha256` and count); an edit that
keeps the size changes the hash (bump `mtime_ns`); the digest changes with a
file's content and not with the order of the listing; a missing folder lists
nothing; every file handle is closed (the fd-audit helper or a
`resource`-based count before and after); the cache is a `LockedTTLCache` (the
repository's bare-cache test passes).

**Commit:** `feat(chart-sync): module manifest with a content hash per file`

### B2: No module carries the API key

**Files:** `services/chart_sync_modules.py`, `test/test_chart_sync_modules_api_key.py`.

The account's key comes from `database.auth_db.get_api_key_for_tradingview(username)`
(no key: no check). Each listed file's bytes are searched for it; a match is
moved to `skipped` with `contains_api_key`. Results are cached in a
`LockedTTLCache` keyed `(sha256 of the file, first 16 hex of sha256(key))`.
Nothing logs the key or any part of it.

**Tests that prove it:** an indicator holding the key is skipped with
`contains_api_key` and is absent from `indicators`; an OpenScript source
holding it likewise; a file holding another 64-hex string is listed; a
regenerated key re-checks (the new key's match is found, the old one's file is
listed again); an unchanged file with an unchanged key is not searched twice
(count the searches); no key on the account lists everything; the key never
appears in the log output or in `as_json()`.

**Commit:** `feat(chart-sync): never list a module whose bytes hold the API key`

### B3: Module bytes by hash

**Files:** `services/chart_sync_modules.py`, `test/test_chart_sync_module_reply.py`.

**Interface:** `read_module(username: str, sha256: str) -> tuple[bytes, str] | None`
and `module_reply(username: str, sha256: str) -> tuple[int, dict[str, str], bytes]`.

`read_module` refuses anything but 64 lower-case hex, finds the current
manifest entry with that hash, reads the file once with `with`, hashes what it
read and returns `(bytes, content type)` only when it still matches.
`module_reply` returns 200 with the design's headers, or a JSON 404 body with
the design's sentence; it never raises for a bad hash.

**Tests that prove it:** a listed indicator by its hash returns its bytes with
`text/javascript; charset=utf-8`, an OpenScript source with `text/plain;
charset=utf-8`, `Cache-Control: private, max-age=31536000, immutable`, ETag
`"<sha256>"` and `nosniff`; the bytes hash to the requested name; **edit
race:** the file rewritten between the listing and the read returns the 404
sentence; an unknown hash, an upper-case hash and a 63-character hash are JSON
404s; a skipped file (`contains_api_key`, `too_large`) is a 404; a
`.oscript.program.json` is never returned; the file handle is closed before the
function returns.

**Commit:** `feat(chart-sync): serve a module's bytes by content hash`

### B4: Module documentation for devices

**Files:** `docs/custom-indicators.md` (a "On a phone or TV" section: fetched by
hash; what a module can and cannot reach there, from the design's table; one-tap
opens the ticket and links are refused while one is loaded; a phone that has
not passed the navigation lock does not load them; **never write your API key
into an indicator**, a module holding it is not sent to devices; the `fetch`
example at `:471` gains that warning), `docs/openscript.md` (studies on devices,
compiled on the device with the same compiler version).

**Tests that prove it:** the docs link check, if present, or a grep in review;
the example at `:471` sits next to the warning.

**Commit:** `docs(chart-sync): custom indicators and OpenScript on devices`

---

## Track web

### C1: Stored drawings, pane fallbacks and the setup signal

**Files:** `frontend/src/lib/trading/terminal.ts`,
`frontend/src/lib/trading/workspaceState.ts`,
`frontend/src/lib/trading/preparedGrid.ts`,
`frontend/src/components/trading/ChartPane.tsx`,
`frontend/src/components/trading/WorkspaceGrid.tsx`,
`frontend/src/lib/trading/terminalStoredDrawings.test.ts`,
`frontend/src/lib/trading/paneFromPreferences.test.ts`,
`frontend/src/components/trading/ChartPane.setupSignal.test.tsx`.

**Interface:**

```ts
// TradingTerminal
storedDrawingEntries(): Array<{ instrument: string; text: string }>  // "<EX>:<SYM>" without "draw:"
// workspaceState.ts
createWorkspacePanePreferences(...): Pick<Storage, 'getItem' | 'setItem'> & { keys(): string[] }
paneFromPreferences(read: (key: string) => string | null, namespace: string, id: string): WorkspacePane | null
// preparedGrid.ts
captureEach(activePaneId: string, sync: WorkspacePayload['sync']):
  { payload: WorkspacePayload; failed: string[] }   // failed panes keep their snapshot pane
// ChartPane props
onSetupChange?(): void   // fired from the terminal's onWorkspaceChange callback (ChartPane.tsx:519),
                         // never from the pointer-up, wheel or key-up handlers (:1077-1085)
// WorkspaceGrid props
onSetupChange?(): void   // forwarded to its panes with the same visibility and lock guard as
                         // onWorkspaceChange (WorkspaceGrid.tsx:107-108); its divider (`keep`, :68-74)
                         // calls both
```

`storedDrawingEntries` lists the pane's own `draw:` entries of its preference
store (the detached map for a named workspace, `localStorage` under
`${storageKey}-draw:` otherwise); the unscoped `draw` and the `draw-scoped`
marker are not listed. `paneFromPreferences` is the inverse of
`createWorkspacePanePreferences` through `parseWorkspacePayload`, and returns
null when the pane has no stored symbol.

**Tests that prove it:** a pane with three instruments in `localStorage` lists
three with their text; another pane's keys and the page-level keys are not
listed; a named-workspace pane lists its map's entries and writes nothing to
`localStorage`; a `localStorage` that throws lists nothing and does not toast
twice; `paneFromPreferences` round-trips `createWorkspacePanePreferences` for a
pane with studies, settings, grid, volume, magnet and comparisons, and returns
null for an empty namespace; `captureEach` with one pane whose capture throws
returns the others captured and that pane's snapshot pane, with its id in
`failed`; a `ChartPane` whose terminal reports a change calls both
`onWorkspaceChange` and `onSetupChange`, while a pointer-up, a wheel and a
key-up over it call only `onWorkspaceChange`; a hidden or locked
`WorkspaceGrid` forwards neither, and its divider drag calls both.

**Commit:** `feat(trading): panes list their drawings and report setup changes`

### C2: The chart setup builder

**Files:** `frontend/src/lib/trading/chartSync.ts`,
`frontend/src/lib/trading/chartSync.test.ts`.

**Interface:**

```ts
export type ChartSyncContext = 'grid' | 'draft' | `ws:${string}`
export function workspaceContext(workspaceId: string | null, preparedGrid: boolean): ChartSyncContext
export interface ChartSyncEntry { context: ChartSyncContext; pane: string; instrument: string; text: string }
export function gridEntries(storage: Pick<Storage, 'length' | 'key' | 'getItem'>): ChartSyncEntry[]
export interface ChartSyncInput {
  context: ChartSyncContext
  workspace: WorkspacePayload          // per-pane capture with fallbacks, assembled by the caller
  entries: ChartSyncEntry[]            // gridEntries() plus the on-screen named workspace's
  timeframes: TimeframePreferencesDocument
  deleteContexts: string[]
}
export interface ChartSyncState { workspace: string; preferences: string; entries: Record<string, string> }  // fingerprints
export function buildChartSync(input: ChartSyncInput): BuiltChartSync     // stripView, alerts and drawings out, parse
export function changes(built: BuiltChartSync, sent: ChartSyncState, mode: 'replace' | 'first_run' | 'mirror'): ChartSyncChanges
export function splitRequests(changes: ChartSyncChanges, head: RequestHead, limitBytes: number): ChartSyncBody[]
export function fingerprint(text: string): string   // FNV-1a 64, 16 hex
```

`buildChartSync` runs each pane's `chart` through `stripView`
(`openalgo-charts/widget`), deletes `chart.drawings` and `chart.alerts`, runs
`parseWorkspacePayload`, migrates a 1.9.x array with `migrateDrawings`
(imported from `openalgo-charts/draw` only when one is present), drops an
unparseable entry, and leaves out (as skipped) an entry over 512 KiB.
`changes` compares fingerprints (the workspace's without `activePaneId`) and
emits `null` for an entry in `sent` that is gone. `splitRequests` keeps every
body at or under `limitBytes` (UTF-8 length of `JSON.stringify`), the
workspace and preferences in the first, a `present` list of one `(context,
pane)` never split. `library` is the installed openalgo-charts version.
`workspaceContext` is `ws:` plus the FNV-1a 64 of the workspace id, `draft` for
a prepared grid without one, `grid` otherwise.

**Tests that prove it:** a two-pane capture with `viewport`, `barSpacing` and a
pinned price range produces panes with none of them and no `drawings` or
`alerts` in any `chart`; the result's workspace equals `put_first_run.json`'s
(read with `node:fs` from `../../../../test/fixtures/chart_sync/`) for the same
capture; `gridEntries` over a `localStorage` holding `oa-trading-p0-draw:NSE:INFY`,
`oa-trading-p1-draw:NSE%3AX:Y`, `oa-trading-p0-draw` and
`oa-trading-p0-draw-scoped` returns the first two only; a legacy array becomes
a version 2 document; a broken JSON entry is skipped; an indicator setting named
`token` is absent; a 600 KiB entry is skipped, not sent; `changes` with an
up-to-date `sent` returns nothing to send, with one changed entry returns that
one, with only `activePaneId` changed returns nothing, with an entry gone from
storage returns `null` for it; `splitRequests` of 3 MiB of entries returns
bodies each at most 768 KiB, the first with the workspace, together holding
every entry once; `workspaceContext` matches the design's patterns; `library`
equals `package.json`'s pinned version.

**Commit:** `feat(trading): build the chart setup the server keeps for devices`

### C3: The save client and hook

**Files:** `frontend/src/api/chartSync.ts`, `frontend/src/hooks/useChartSync.ts`,
`frontend/src/hooks/useChartSync.test.tsx`.

**Interface:** `useChartSync({ account, sources, paused })` returning
`{ changed(): void; mirror(): Promise<void>; devicesReading: boolean }`, where
`sources()` returns a `ChartSyncInput` or null. Local keys
`oa-chart-sync:<account>:writer`, `:ack` (`{store_id, revision}`), `:sent` (a
`ChartSyncState`), `:skipped` and `:pending`. Writes use `fetchCSRFToken()`
from `@/api/client`.

**Tests that prove it (fake timers, mocked fetch):** one change sends one PUT
2 s later and three quick changes still one; a change during a save sends one
more after it; a `changed()` with an unchanged body sends nothing; a hidden
page sends nothing until visible; no input since load sends no `replace`; the
first open with no `:ack` sends `first_run` with every `grid` entry in
`localStorage` once panes are mounted, with no input, even when one pane cannot
be captured; a first run larger than 768 KiB goes in several requests, each
chained on the previous reply's revision, and `:ack` is written only after the
last; a reply's `kept` entries are not recorded in `:sent` and go up with the
next `replace`; a reply's `store_id` other than `:ack`'s, or a summary revision
below it, clears `:ack` and `:sent` and runs `first_run` again; a pending flag
whose `{store_id, revision}` equals the summary's sends on load, a different one
clears the flag and sends nothing; an HTML 413 halves the request size and
sends again, never toasting; a 409 retries; a 429 waits a minute; with
`devices_reading: false` in every reply, two minutes of failures, a skipped
entry and a removed key show **no toast**; with `devices_reading: true` they
show the design's sentences once per page; an account change uses the new
account's keys and never sends the old account's body; no request carries an
API key or an `Authorization` header.

**Commit:** `feat(trading): save the chart setup for devices a moment after a change`

### C4: Wiring on the trading page

**Files:** `frontend/src/pages/Trading.tsx`.

`Trading.tsx` calls `useChartSync` next to `useWorkspaceAutosave`; `sources`
assembles the workspace per pane (live capture, this page's last good capture,
`paneFromPreferences`, or `captureEach`'s snapshot panes for a prepared grid),
`gridEntries(localStorage)` plus the on-screen named workspace's
`storedDrawingEntries()`, `chartTimeframePreferences()`'s document and the
queued `delete_contexts`; one `noteWorkspaceChanged()` replaces every direct
`autosave.changed()` call (`:941, 1124, 1145, 1217, 1381`); `ChartPane` and
`WorkspaceGrid` get `onSetupChange={sync.changed}` beside
`onWorkspaceChange={autosave.changed}` (`:1595, 1654`);
`chartTimeframePreferences().subscribe(sync.changed)` in an effect;
`onRemoved` queues the removed workspace's context; the layout menu gains "Send
this browser's charts to your devices", rendered only while
`sync.devicesReading` is true, which calls `sync.mirror()`.

**Tests that prove it:** covered by C5; `npx biome check` and the type check
pass.

**Commit:** `feat(trading): send chart setup changes from every place they happen`

### C5: Integration on the trading page

**Files:** `frontend/src/pages/Trading.test.tsx`.

**Tests that prove it:** with the existing page harness, adding a study in pane
`p0` leads to one PUT whose workspace holds the study and whose drawings hold
nothing new; a wheel zoom, a pan (pointer down, move, up) and a click that only
focuses another pane send **no** PUT; drawing on `NSE:INFY` then switching
symbol sends the INFY entry once; dragging the grid divider, changing the
layout preset, toggling a link setting and adding an interval favourite each
send one PUT; opening a saved named workspace sends a `replace` only after an
input, with `workspace_context` `ws:…`, and never touches the `grid` entries;
removing the active named workspace queues its context in `delete_contexts`;
toggling one-click (`oa-trading-armed`) sends nothing; with `devices_reading`
false no toast and no "Send this browser's charts to your devices" entry
appear, and the four pinned accessible names of the toolbar are unchanged; with
it true the entry appears in the layout menu.

**Commit:** `test(trading): chart setup saves follow configuration changes only`

---

## Deferred until device sign-in merges

Start these after `feat/device-auth` is merged into `feat/chart-sync` and the
three tracks are merged. Each only wires finished pieces together.

### D1: Device read routes

**Files:** `blueprints/chart_sync.py`, `test/test_chart_sync_read_routes.py`.

`GET /chart-sync/api/state` and `GET /chart-sync/api/modules/<sha256>`, both
`@session_or_device("read:charts")` with `current_username()`, calling
`state_reply(username, manifest=m.as_json(), manifest_digest=m.digest,
budget=…, if_none_match=…, accept_encoding=…)` with `m =
chart_sync_modules.manifest(username)`, and `module_reply(username, sha256)`.

**Tests that prove it:** a session GET returns the document and an ETag; the
same request with that `If-None-Match` is 304; a device token with
`read:charts` gets 200 and `check_session_validity` and every `flask.session`
read are patched to fail the test; a token without `read:charts` is 403 with
`scope="read:charts"` in `WWW-Authenticate` and the sentence; a revoked grant is
401; an **MCP access token** (signed with the same keys, `aud`
`MCP_PUBLIC_URL/mcp`) is 401 on both routes; an API key in the query or body
gets nothing (401); a module by its hash returns its bytes; a stale hash is a
JSON 404 not counted by `Error404Tracker`; the 61st state GET of one grant in a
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
tables and their migration, the routes, the 1 MiB request size that fits every
install, what is not synced, custom indicators holding the API key not sent),
`docs/INDEX.md` (status of the chart sync row), and the affected diagrams in
`openalgo-docs` (CLAUDE.md, "Architecture changes also update the docs
diagrams").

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
  `curl` the state with the Bearer token and `--compressed`, then again with its
  ETag (304); fetch one module by hash and check `sha256sum`; a module holding
  the API key is not listed; save from a browser and see the revision move; a
  pan and a zoom do not; a token without Charts gets 403.
- The two folders on the scratch instance hold only test files.

**Commit:** none (fixes found here get their own commits).

## Order and dependencies

```
Track server-store:   A1 -> A2 -> A3
                      A1, A2 -> A4 -> A5
                      A4 -> A6
                      A1, A4 -> A7
                      A8 (needs nothing earlier)
Track server-modules: B1 -> B2 -> B3; B4 any time
Track web:            C1 -> C2 -> C3 -> C4 -> C5
Deferred:             device-auth merged, A6, B3 -> D1
                      device-auth merged -> D2
                      device-auth merged, A4 -> D3
                      D2 -> D4
After:                everything -> V1 -> V2
```

The three tracks start now and share no file. The mobile tasks M4 and later
need D1 and D2 on a reachable scratch server.
