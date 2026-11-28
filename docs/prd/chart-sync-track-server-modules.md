# Chart Sync track: server modules

One of three chart sync tracks built at the same time
([chart-sync-plan.md](chart-sync-plan.md)). This track builds the manifest of
the trader's custom indicators and OpenScript sources, the check that keeps the
API key off devices, the bytes-by-hash reply, and the documentation a trader
reads about indicators on devices. It needs nothing from device sign-in and
shares no file with the [server store](chart-sync-track-server-store.md) or
[web](chart-sync-track-web.md) tracks.

Read first: [chart-sync.md](chart-sync.md) sections "Custom indicators and
OpenScript", "Modules for devices", "Indicator code on a device" and "Runtime
constraints"; the plan's "Before starting", "Shared interfaces" and "Test
conventions"; CLAUDE.md in full (custom chart indicators, `LockedTTLCache`,
fd hygiene, messages for traders).

## Setup

- Branch `feat/chart-sync-server-modules` from `feat/chart-sync`, worktree
  `/Users/openalgo/openmobile/openalgo-chartsync-server-modules`, `.venv` and
  `frontend/node_modules` linked from `/Users/openalgo/openmobile/openalgo-chartsync`.
- Never touch `/Users/openalgo/openmobile/openalgo` or any `openalgo-deviceauth*`
  worktree; never start anything on ports 5000 or 8765; never push.
- Commits: Conventional Commits, no emojis, last line
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Requirements

1. **Manifest** (plan B1). List `strategies/indicators/*.js` and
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
2. **No module carries the API key** (B2). The key from
   `database.auth_db.get_api_key_for_tradingview(username)`; a file whose bytes
   contain it is skipped as `contains_api_key` and never served; results cached
   in a `LockedTTLCache` keyed `(file sha256, first 16 hex of sha256(key))`; no
   key, no check; the key never appears in a log line, an exception message or
   the manifest.
3. **Bytes by hash** (B3). `read_module` accepts exactly 64 lower-case hex,
   finds the current manifest entry, reads the file once with `with`, re-hashes
   and returns bytes only on a match; `module_reply` turns that into a
   `(status, headers, body)` triple: 200 with the design's content types,
   `Cache-Control: private, max-age=31536000, immutable`, ETag `"<sha256>"`,
   `nosniff`; otherwise a JSON 404 body `{"status": "error", "message": "This
   indicator changed on OpenAlgo. Open the chart again to fetch it."}` (a bad
   hash gets the same shape with "This indicator is not on OpenAlgo."). It never
   raises for caller input and never calls `abort()`.
4. **Documentation** (B4): `docs/custom-indicators.md` gains "On a phone or
   TV", and its `fetch('/api/v1/...')` example (`:471`) gains the warning never
   to write the API key into an indicator, because a module holding it is not
   sent to devices and devices that read charts get every other module's bytes;
   `docs/openscript.md` gains studies on devices. Written for traders, no brand
   names, no status codes.
5. **Runtime:** no `asyncio`, no threads, no executors; files read as bytes and
   closed before returning (at most 256 KiB); correct under eventlet, gthread
   and the development server.

## Files this track owns

Created: `services/chart_sync_modules.py`, `test/test_chart_sync_modules.py`,
`test/test_chart_sync_modules_api_key.py`, `test/test_chart_sync_module_reply.py`.

Edited: `docs/custom-indicators.md`, `docs/openscript.md`.

Read only: `blueprints/custom_indicators.py`, `services/openscript_store.py`,
`database/auth_db.py`, `utils/thread_safe_cache.py`.

Not touched: `blueprints/` (no route here; D1 adds them), `app.py`,
`services/chart_sync_service.py`, `utils/chart_sync/`, `database/`,
`frontend/`, `test/fixtures/chart_sync/`.

## Interfaces

Produces (the deferred task D1 joins this with the store track's
`state_reply`):

```python
# services/chart_sync_modules.py
@dataclass(frozen=True)
class ModuleEntry: kind: Literal["indicator", "openscript"]; file: str; sha256: str; bytes: int; id: str | None
@dataclass(frozen=True)
class Manifest:
    indicators: tuple[ModuleEntry, ...]; openscript: tuple[ModuleEntry, ...]
    skipped: tuple[dict, ...]          # {"file", "reason": too_large|too_many|outside_folder|contains_api_key}
    digest: str                        # 64 hex
    def as_json(self) -> dict          # {"indicators": [{file, sha256, bytes}], "openscript": [{file, id, sha256, bytes}], "skipped": [...]}
def manifest(username: str) -> Manifest
def read_module(username: str, sha256: str) -> tuple[bytes, str] | None
def module_reply(username: str, sha256: str) -> tuple[int, dict[str, str], bytes]
```

Consumes: `database.auth_db.get_api_key_for_tradingview`,
`utils.thread_safe_cache.LockedTTLCache`, the two name patterns.

## Tests that prove it

The plan's "Tests that prove it" for B1 to B3, in full. The ones that pin the
review's findings and must not be weakened:

- an indicator and an OpenScript source holding the key are skipped as
  `contains_api_key`, absent from the listing and a 404 by hash; a regenerated
  key re-checks; the key is in no log line and no output (finding 3);
- a module edited between the listing and the read is the JSON 404 sentence,
  never the new bytes;
- every reply of `module_reply` for caller input is a triple, never an
  exception, and a 404 is JSON (finding 20);
- no file handle stays open (`fd-audit`).

Before the last commit: `uv run ruff check` and `uv run ruff format` on the
changed files, `uv run pytest test/test_chart_sync_modules*.py test/test_chart_sync_module_reply.py -v`,
the repository's bare-cache test, and the `fd-audit` skill on the file reads.

## Done

The four commits of B1 to B4 on `feat/chart-sync-server-modules`, every test
above passing, nothing pushed, and a short note to the controller with the
branch, the commits and anything in the design that turned out wrong.
