# Chart Sync track: server modules

One of three chart sync tracks built at the same time
([chart-sync-plan.md](chart-sync-plan.md)). This track builds the manifest of
the trader's custom indicators and OpenScript sources, the check that keeps
every credential the server holds off devices, the bytes-by-hash reply, and
the documentation a trader reads about indicators on devices. It needs nothing
from device sign-in and shares no file with the
[server store](chart-sync-track-server-store.md) or
[web](chart-sync-track-web.md) tracks.

Read first: [chart-sync.md](chart-sync.md) sections "Custom indicators and
OpenScript", "Credentials the server holds", "Modules for devices",
"Indicator code on a device" and "Runtime constraints"; the second review's
table in "Review resolution" (findings 1, 2, 3, 16, 23); the plan's "Before
starting", "Shared interfaces" and "Test conventions"; CLAUDE.md in full
(custom chart indicators, `LockedTTLCache`, fd hygiene, messages for
traders).

## Setup

- Branch `feat/chart-sync-server-modules`, worktree
  `/Users/openalgo/openmobile/openalgo-chartsync-server-modules` (it exists),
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
| B1 manifest | `c1eb305b9`, `4531c1c6c` | Only the signature: `manifest(username, *, credentials)` |
| B2 API-key check | `d82b84332` | The service reads no credential: every function takes `credentials: Sequence[tuple[str, str]]`; every value is searched, not only the API key; a hit is `{"file", "reason": "contains_credential", "credential": <kind>}`; the cache key is the file hash and a fingerprint of the whole set; `_read_account_key`, `_AccountKey` and every `database` import go |
| B3 bytes by hash | `cf5e7f991`, `4531c1c6c` | `credentials` argument; the bytes read for serving are searched again and a hit is the 404, never the bytes |
| B4 docs | `0efdf07e6` | Every credential in the warning; settings named like a key reach devices with their default; on a phone an indicator runs in a worker, with no page and no network; an indicator replacing a built-in id is dropped on a phone that does not run it |

## Requirements

1. **Manifest** (plan B1, as built). List `strategies/indicators/*.js` and
   `strategies/openscript/*.oscript` (folders resolved against the working
   directory as the existing blueprints do) with the existing name patterns,
   copied into the service and pinned equal to
   `blueprints/custom_indicators.py:_SAFE_NAME` and
   `services/openscript_store.SAFE_NAME` by a test (the service imports no
   blueprint). Per file: name, SHA-256 of its bytes, size; OpenScript entries
   carry `openscript:<stem>`. Programs (`.oscript.program.json`) are never
   listed. Hashes cached in a `LockedTTLCache` (`get_or_load`, key `(path, size,
   mtime_ns, ctime_ns)`, a day, 512 entries). Links and resolved paths outside
   the folder skipped as `outside_folder`; 64 files per kind, 256 KiB per file,
   4 MiB in all, by name order, the rest `too_many` or `too_large`. The digest
   is the SHA-256 of the sorted `(kind, file, sha256)` list.
2. **No module carries a credential** (B2). The caller passes the `(kind,
   value)` pairs (D1 reads them with the store track's `account_credentials`,
   which fails closed; this track never reads or imports a credential source).
   A file whose bytes contain any value is skipped as `contains_credential`
   with the kind of its first match and never served; results cached in a
   `LockedTTLCache` keyed `(file sha256, first 16 hex of sha256 of the sorted
   values joined by NUL)`; an empty set lists everything; no value appears in
   a log line, an exception message, a `repr` or the manifest.
3. **Bytes by hash** (B3). `read_module` accepts exactly 64 lower-case hex,
   finds the current manifest entry, reads the file once with `with`, re-hashes
   and re-checks the bytes for the credentials, and returns bytes only when
   both pass; `module_reply` turns that into a `(status, headers, body)`
   triple: 200 with the design's content types,
   `Cache-Control: private, max-age=31536000, immutable`, ETag `"<sha256>"`,
   `nosniff`; otherwise a JSON 404 body `{"status": "error", "message": "This
   indicator changed on OpenAlgo. Open the chart again to fetch it."}` (a bad
   hash, a skipped file or a credential found at serving time gets the same
   shape with "This indicator is not on OpenAlgo."). It never raises for caller
   input and never calls `abort()`.
4. **Documentation** (B4): `docs/custom-indicators.md` "On a phone or TV" and
   the warning beside its `fetch('/api/v1/...')` example (`:471`) as the plan
   lists; `docs/openscript.md` studies on devices. Written for traders, no
   brand names, no status codes.
5. **Runtime:** no `asyncio`, no threads, no executors; files read as bytes and
   closed before returning (at most 256 KiB); correct under eventlet, gthread
   and the development server.

## Files this track owns

Created: `services/chart_sync_modules.py`, `test/test_chart_sync_modules.py`,
`test/test_chart_sync_modules_credentials.py` (renamed from
`test/test_chart_sync_modules_api_key.py`), `test/test_chart_sync_module_reply.py`.

Edited: `docs/custom-indicators.md`, `docs/openscript.md`.

Read only: `blueprints/custom_indicators.py`, `services/openscript_store.py`,
`utils/thread_safe_cache.py`, `test/fixtures/chart_sync/versions.json`.

Not touched: `blueprints/` (no route here; D1 adds them), `app.py`,
`services/chart_sync_service.py`, `utils/chart_sync/` (the credential reader
lives there and belongs to the store track), `database/`, `frontend/`, the
other fixtures.

## Interfaces

Produces (the deferred task D1 joins this with the store track's
`state_reply` and `account_credentials`):

```python
# services/chart_sync_modules.py
Credential = tuple[str, str]           # (kind, value), kinds as chart-sync.md "Credentials the server holds"
@dataclass(frozen=True)
class ModuleEntry: kind: Literal["indicator", "openscript"]; file: str; sha256: str; bytes: int; id: str | None
@dataclass(frozen=True)
class Manifest:
    indicators: tuple[ModuleEntry, ...]; openscript: tuple[ModuleEntry, ...]
    skipped: tuple[dict, ...]          # {"file", "reason": too_large|too_many|outside_folder|contains_credential, "credential"?: kind}
    digest: str                        # 64 hex
    def as_json(self) -> dict          # {"indicators": [{file, sha256, bytes}], "openscript": [{file, id, sha256, bytes}], "skipped": [...]}
def manifest(username: str, *, credentials: Sequence[Credential]) -> Manifest
def read_module(username: str, sha256: str, *, credentials: Sequence[Credential]) -> tuple[bytes, str] | None
def module_reply(username: str, sha256: str, *, credentials: Sequence[Credential]) -> tuple[int, dict[str, str], bytes]
```

Consumes: `utils.thread_safe_cache.LockedTTLCache`, the two name patterns.
Nothing from `database`.

## Tests that prove it

The plan's "Tests that prove it" for B1 to B3, in full. The ones that pin the
reviews' findings and must not be weakened:

- an indicator holding the API key, one holding a broker token, one holding a
  Telegram bot token and an OpenScript source holding an alert channel address
  are each skipped as `contains_credential` with their kind, absent from the
  listing and a 404 by hash; a changed credential set re-checks; no value is in
  any log line, exception, `repr` or output (first review finding 3, second
  review findings 1, 2, 16, 23);
- the module imports nothing from `database` (a source check), so it cannot
  fall back to a reader that fails open (second review finding 2);
- a file listed under one set and served under a set that matches its bytes is
  the 404 and returns no bytes;
- a module edited between the listing and the read is the JSON 404 sentence,
  never the new bytes;
- every reply of `module_reply` for caller input is a triple, never an
  exception, and a 404 is JSON (first review finding 20);
- no file handle stays open (`fd-audit`).

Before the last commit: `uv run ruff check` and `uv run ruff format` on the
changed files, `uv run pytest test/test_chart_sync_modules*.py test/test_chart_sync_module_reply.py -v`,
the repository's bare-cache test, and the `fd-audit` skill on the file reads.

## Done

The revision commits for B2 to B4 on `feat/chart-sync-server-modules`, every
test above passing, nothing pushed, and a short note to the controller with the
branch, the commits and anything in the design that turned out wrong.
