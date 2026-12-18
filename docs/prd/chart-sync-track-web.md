# Chart Sync track: web

One of three chart sync tracks built at the same time
([chart-sync-plan.md](chart-sync-plan.md)). This track makes `/trading` save its
chart setup to the server: the terminal's change signal and listings, the pure
builder that touches only what changed, the save hook with its first run and
its bookkeeping, and the wiring on the trading page. It needs nothing from
device sign-in and shares no file with the
[server store](chart-sync-track-server-store.md) or
[server modules](chart-sync-track-server-modules.md) tracks. It talks to the
server only through the HTTP contract the design fixes; its tests mock `fetch`.

Read first: [chart-sync.md](chart-sync.md) sections "What the web keeps today"
(especially "Named workspaces, in IndexedDB", "What tells the page something
changed" and "Custom indicators and OpenScript"), "Contexts", "The document",
"Limits", "Merge rules" (the reply), "Several browsers" and "Web write path"
in full; the second review's table in "Review resolution"; the plan's "Before
starting", "Shared interfaces" and "Test conventions"; CLAUDE.md in full,
especially "/trading is a full-screen terminal", "Custom chart indicators" and
the frontend build rules.

## Setup

- Branch `feat/chart-sync-web`, worktree
  `/Users/openalgo/openmobile/openalgo-chartsync-web` (it exists),
  `frontend/node_modules` and `.venv` linked from
  `/Users/openalgo/openmobile/openalgo-chartsync` (never run `npm install` or
  `npm ci` through the link).
- **First, `git merge feat/chart-sync`** into the track branch: it brings this
  revision of the docs and `test/fixtures/chart_sync/versions.json`, and
  touches no track file. The uncommitted C2 work in the worktree stays as it is
  through the merge; bring it to this revision before committing it.
- Never touch `/Users/openalgo/openmobile/openalgo` or any `openalgo-deviceauth*`
  worktree; never start anything on ports 5000 or 8765 (a Vite dev server, if
  needed, on another port); never stage `frontend/dist/`; never push.
- Commits: Conventional Commits, no emojis, last line
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Changes to a
  committed task are new commits on the branch, never a rewrite of history.

## Binding rule

A trader with no device reading charts sees **no behaviour change** in
`/trading` except that their state is also saved to the server: no new toast,
no new menu entry, no wait, **no slower chart**, no lost drawing, nothing on
screen. Every chart sync message and the "Send this browser's charts to your
devices" entry are shown only while the server reports `devices_reading:
true`, which it does not until the deferred task D3; until then they never
render. Chart sync never takes the `localStorage` space the terminal's own
saves need. The four pinned toolbar names (`Trading.test.tsx`) stay unchanged.
No brand or product names in code, comments, class names or copy.

## Already on the branch, and what this revision changes

| Task | State | Changes (plan task "Changes in this revision") |
|---|---|---|
| C1 listings and signal | `05dcaab31` | The signal carries what changed (`SetupChange`: `stored` with its key, `layout`, `loaded`) and `ChartPane`/`WorkspaceGrid` forward `onSetupChange(paneId, change)`; `storedDrawingEntry(instrument)`; `captureWorkspacePane(id, { drawings: false })`; `customIndicatorIds()` and `subscribeCustomIndicatorIds()` in `customIndicators.ts` |
| C2 builder | uncommitted in the worktree | Build to this revision: `workspaceContext(onDetachedMaps, activeWorkspaceId)`; the context inside the workspace fingerprint; dirty parts only against the browser's own settled fingerprints; `checkEntry` with the server's rules; `custom_ids`; FNV-1a 64 over two 32-bit halves, no `BigInt`; a per-key fingerprint cache; split at 768 KiB **and** 1,000 entries, each body serialised once; the version pin test |

C3 to C5 are to build, to this revision.

## Requirements

1. **The change signal and listings** (plan C1). The terminal reports what
   changed; the pointer-up, wheel and key-up handlers (`ChartPane.tsx:1077-1085`)
   keep calling only `onWorkspaceChange`; captures for chart sync skip
   drawings; the page can read one stored entry and the custom id map.
2. **The builder** (C2), pure, and bounded by what changed: contexts from the
   storage the on-screen terminals use (`grid` right after Save As); the
   workspace captured only when dirty, each pane's `chart` through `stripView`,
   `drawings` and `alerts` removed, `parseWorkspacePayload`; only dirty entries
   read, parsed and fingerprinted; every entry checked with the server's rules
   (patterns, `migrateDrawings`, versions from `versions.json`, depth, size)
   before it is sent; a part sent only when it differs from this browser's
   settled fingerprint; `null` for a settled entry no longer stored; requests
   split at 768 KiB and 1,000 entries with the workspace, context, preferences
   and `custom_ids` first.
3. **The hook** (C3): `useChartSync({ account, sources, paused })` returning
   `{ changed, mirror, devicesReading }`, following "What counts as a change"
   (an alert and a history load mark nothing), "Where the bookkeeping lives"
   (IndexedDB for the settled map and skips; three small `localStorage` keys),
   "When it saves" (debounce 2 s, one in flight, the visible-and-input gate with
   the held `replace` sent on the first input, the summary once per load for
   replacement, `pruned_contexts` and pending), "First-run upload" (idle chunks,
   in parts, `:ack` after the last, every answered part settled, `acked_at`
   after a replacement) and "Failures" (413 halves both targets, a 400 is final
   except `csrf`, capped retries, `removed` applied, every promise caught, no
   toast while `devices_reading` is false, the design's four sentences once per
   page when it is true). CSRF via `fetchCSRFToken()`; no API key and no
   `Authorization` header on any request.
4. **Wiring** (C4): `Trading.tsx` per the plan, including the context from
   `visibleGrid.current`, one `noteWorkspaceChanged()` at every direct
   `autosave.changed()` site (`:941, 1124, 1145, 1217, 1381`),
   `onSetupChange={sync.changed}` beside `onWorkspaceChange={autosave.changed}`
   (`:1595, 1654`), the timeframes and custom id subscriptions, the context
   signal on open, Save As and remove, `onRemoved` queueing the removed
   workspace's context, and the hidden-until-`devicesReading` layout menu entry
   "Send this browser's charts to your devices".
5. **Integration tests** (C5) as the plan lists, including Save As then
   reload and removing the active workspace.

## Files this track owns

Created: `frontend/src/lib/trading/chartSync.ts`,
`frontend/src/lib/trading/chartSync.test.ts`,
`frontend/src/lib/trading/chartSync.versions.test.ts`,
`frontend/src/lib/trading/chartSync.bench.ts`,
`frontend/src/lib/trading/chartSyncStore.ts`,
`frontend/src/lib/trading/chartSyncStore.test.ts`,
`frontend/src/api/chartSync.ts`, `frontend/src/hooks/useChartSync.ts`,
`frontend/src/hooks/useChartSync.test.tsx`,
`frontend/src/lib/trading/terminalStoredDrawings.test.ts`,
`frontend/src/lib/trading/paneFromPreferences.test.ts`,
`frontend/src/lib/trading/customIndicatorIds.test.ts`,
`frontend/src/components/trading/ChartPane.setupSignal.test.tsx`.

Edited: `frontend/src/lib/trading/terminal.ts`,
`frontend/src/lib/trading/workspaceState.ts`,
`frontend/src/lib/trading/preparedGrid.ts`,
`frontend/src/lib/trading/customIndicators.ts`,
`frontend/src/components/trading/ChartPane.tsx`,
`frontend/src/components/trading/WorkspaceGrid.tsx`,
`frontend/src/pages/Trading.tsx`, `frontend/src/pages/Trading.test.tsx`.

Read only: `test/fixtures/chart_sync/put_first_run.json`, `put_replace.json`
and `versions.json` (read with `node:fs`; fixed by the design, if one looks
wrong stop and ask), `frontend/node_modules/openalgo-charts`.

Not touched: anything outside `frontend/src/` except reading the fixtures;
`frontend/package.json` and the lock file (no new dependency: FNV-1a is a few
lines, IndexedDB is the browser's, and `stripView`, `parseWorkspacePayload`,
`migrateDrawings`, `instrumentDrawingsKey`, `CHART_STATE_VERSION` and
`DRAWING_STATE_VERSION` come from the pinned openalgo-charts 2.7.5; tests may
use a small in-memory IndexedDB fake written in the test, not a new package);
the generated `drawingToolMetadata.ts` and `chromeIcons.ts`.

## Interfaces

Consumes (fixed by the design; the server tracks build them):

```
PUT /chart-sync/api/state     (session cookie + X-CSRFToken), at most 768 KiB and 1,000 entries per request
  body  {mode, store_id, base_revision, writer, library, workspace_context?, workspace?,
         preferences?, custom_ids?: {id: file},
         drawings?: {ctx: {pane: {instrument: DrawingsDocument | null}}},
         acked_at?: {ctx: {pane: {instrument: ISO}}}       (first_run after a replacement only),
         present?: {ctx: {pane: string[]}}                 (mirror only),
         delete_contexts?: string[]}
  200   {"status":"success","data":{store_id, revision, saved_at,
         workspace, preferences, custom_ids: "taken"|"same"|"kept"|"too_large"|"invalid"|"absent",
         taken: [ctx,pane,instrument][], kept: [...],
         skipped: [{context,pane,instrument,reason: too_large|invalid|unsupported_version|over_budget}],
         removed: [{context,pane?,instrument?,reason: evicted|pruned_empty|pruned_context|dropped_context|deleted_context|mirror}],
         removed_more, removed_private, removed_credentials, devices_reading}}
  413   JSON {"status":"error","reason":"request_too_large",...} or nginx's HTML page
  400   JSON reason "malformed" (final for that body) or "csrf" (fresh token, resend once)
  503   JSON reason "check_unavailable" or "unavailable" (capped retries)
  409, 429, 401, 500   JSON {"status":"error","message":...}
GET /chart-sync/api/summary
  200   {"status":"success","data":{store_id, revision, saved_at, writer_id, devices_reading,
         pruned_contexts: {ctx: ISO}}}
```

Produces (used only inside this track and by the deferred task D3, which only
changes what the server reports):

```ts
// lib/trading/terminal.ts
type SetupChange; storedDrawingEntries(); storedDrawingEntry(instrument); storedWorkspacePane(id)
captureWorkspacePane(id, { drawings?: boolean })
// lib/trading/customIndicators.ts
customIndicatorIds(): Record<string, string>; subscribeCustomIndicatorIds(listener): () => void
// lib/trading/chartSync.ts
workspaceContext, gridEntries, checkEntry, buildChanges, splitRequests, fingerprint, FingerprintCache
// lib/trading/chartSyncStore.ts
the settled map and skips per account in IndexedDB; :writer, :ack, :pending in localStorage
// hooks/useChartSync.ts
useChartSync({ account, sources, paused }): { changed(signal): void; mirror(): Promise<void>; devicesReading: boolean }
// components/trading/ChartPane.tsx, WorkspaceGrid.tsx
onSetupChange?(paneId: string, change: SetupChange): void
```

## Tests that prove it

The plan's "Tests that prove it" for C1 to C5, in full. The ones that pin the
reviews' findings and must not be weakened:

Second review:

- Save As from the preset grid stays `grid`; the reload that opens the saved
  workspace sends `ws:…`; removing the active workspace sends `draft` with its
  `delete_contexts` in the same body; a context change alone sends a body
  (finding 4);
- a first run whose reply keeps an entry, followed by an alert and a history
  load, sends no PUT; a later unrelated change does not carry the kept entry;
  a dropped pending change is not carried by the next save (findings 5, 18);
- the custom id map is sent as `custom_ids`, including an id that replaces a
  built-in (finding 6);
- `versions.json` equals the installed library's versions (finding 17);
- an entry the server would skip is checked and not sent; a 400 is not
  retried; a 400 `csrf` resends once with a fresh token; retries are capped;
  no unhandled rejection (findings 8, 17, 21);
- a `replace` held only by the input gate goes on the first input (finding 9);
- with `localStorage` at its quota the terminal still saves a drawing, and
  chart sync keeps only its three small keys there (finding 10);
- pruned contexts from the summary go up again when on screen; an evicted
  entry is not resent until it changes (finding 12);
- 3 MiB stored and one entry changed: one parse and one fingerprint, under the
  ceiling; the FNV vectors and no `BigInt`; bodies at most 768 KiB and 1,000
  entries, one serialisation each; captures for chart sync skip drawings
  (findings 14, 19, 20).

First review:

- a wheel zoom, a pan and a pane focus send **no** PUT; a change of only
  `activePaneId` sends none (finding 23);
- the built workspace has no `viewport`, `barSpacing` or pinned price range and
  equals the fixture's for the same capture (finding 7);
- with a named workspace on screen, its entries go under `ws:…` and the `grid`
  entries are never replaced by them; the first run uploads every
  `oa-trading-p<N>-draw:` key whatever is on screen (findings 8, 29);
- a pane that cannot be captured does not block the save or the first run
  (findings 9, 25);
- dragging the grid divider, a layout preset change, a link toggle and an
  interval favourite each send one PUT (finding 13);
- a different `store_id` or a lower revision re-runs the first run
  (findings 10, 19);
- a first run over 768 KiB goes in several requests, and an HTML 413 splits
  further with no toast (findings 5, 16, 24);
- with `devices_reading: false`, no toast and no new menu entry ever render,
  and the pinned toolbar names are unchanged (findings 14, 22, 25).

Before the last commit: `cd frontend && npx vitest run` on every changed and
new test file and on `src/pages/Trading.test.tsx`, `npx biome check` on the
changed files, `npx tsc --noEmit -p .` (or the repository's type-check script),
and `npm run build` with `frontend/dist/` restored afterwards
(`git checkout -- frontend/dist`) and never staged. Run the benchmark once and
put its number in the note to the controller.

## Done

The revision commit for C1 and the commits of C2 to C5 on
`feat/chart-sync-web`, every test above passing, nothing pushed, and a short
note to the controller with the branch, the commits, the benchmark result and
anything in the design that turned out wrong.
