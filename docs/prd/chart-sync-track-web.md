# Chart Sync track: web

One of three chart sync tracks built at the same time
([chart-sync-plan.md](chart-sync-plan.md)). This track makes `/trading` save its
chart setup to the server: the terminal's listings and setup signal, the pure
builder, the save hook with its first run, and the wiring on the trading page.
It needs nothing from device sign-in and shares no file with the
[server store](chart-sync-track-server-store.md) or
[server modules](chart-sync-track-server-modules.md) tracks. It talks to the
server only through the HTTP contract the design fixes; its tests mock `fetch`.

Read first: [chart-sync.md](chart-sync.md) sections "What the web keeps today"
(especially "Named workspaces, in IndexedDB" and "What tells the page
something changed"), "Contexts", "The document", "Limits", "Merge rules"
(the reply) and "Web write path" in full; the plan's "Before starting", "Shared
interfaces" and "Test conventions"; CLAUDE.md in full, especially "/trading is a
full-screen terminal" and the frontend build rules.

## Setup

- Branch `feat/chart-sync-web` from `feat/chart-sync`, worktree
  `/Users/openalgo/openmobile/openalgo-chartsync-web`, `frontend/node_modules`
  and `.venv` linked from `/Users/openalgo/openmobile/openalgo-chartsync`
  (never run `npm install` or `npm ci` through the link).
- Never touch `/Users/openalgo/openmobile/openalgo` or any `openalgo-deviceauth*`
  worktree; never start anything on ports 5000 or 8765 (a Vite dev server, if
  needed, on another port); never stage `frontend/dist/`; never push.
- Commits: Conventional Commits, no emojis, last line
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Binding rule

A trader with no device reading charts sees **no behaviour change** in
`/trading` except that their state is also saved to the server: no new toast,
no new menu entry, no wait, no slower chart, nothing on screen. Every chart
sync message and the "Send this browser's charts to your devices" entry are
shown only while the server reports `devices_reading: true`, which it does not
until the deferred task D3; until then they never render. The four pinned
toolbar names (`Trading.test.tsx`) stay unchanged. No brand or product names in
code, comments, class names or copy.

## Requirements

1. **Listings and the setup signal** (plan C1). `TradingTerminal.storedDrawingEntries()`;
   `createWorkspacePanePreferences` gains `keys()`; `paneFromPreferences` (the
   inverse mapping, through `parseWorkspacePayload`); `PreparedChartGrid.captureEach`
   (one pane failing keeps its snapshot pane); a new `onSetupChange` prop on
   `ChartPane` fired from the terminal's change callback (`ChartPane.tsx:519`)
   and **not** from the pointer-up, wheel and key-up handlers
   (`ChartPane.tsx:1077-1085`, which keep calling `onWorkspaceChange`);
   `WorkspaceGrid` forwards it with the same visibility and lock guard, and its
   divider calls both.
2. **The builder** (C2), pure: contexts (`grid`, `draft`, `ws:` plus FNV-1a 64
   of the workspace id); `gridEntries(localStorage)` reading every
   `oa-trading-p<N>-draw:<key>` whatever is on screen; each pane's `chart`
   through `stripView` (`openalgo-charts/widget`), `drawings` and `alerts`
   removed, `parseWorkspacePayload`; 1.9.x arrays migrated; unparseable entries
   left out; entries over 512 KiB skipped; fingerprints (FNV-1a 64; the
   workspace's without `activePaneId`); `null` for an entry sent before and now
   gone; requests split at 768 KiB with the workspace and preferences first.
3. **The hook** (C3): `useChartSync({ account, sources, paused })` returning
   `{ changed, mirror, devicesReading }`; debounce 2 s, one in flight; a
   `replace` only from a visible page with input since load; first run on mount
   with no input, in parts, `:ack` after the last part; `:sent` records only
   `taken` entries; a different `store_id` or a revision below `:ack` re-runs
   the first run; pending at close keyed by `{store_id, revision}`; any 413
   (HTML or JSON) halves the request size and resends, never a toast; 409, 429,
   backoff and 401 as the design says; capture refusals are not failures; no
   toast while `devices_reading` is false; with it true, the design's four
   sentences once per page (instrument named for a skipped entry); CSRF via
   `fetchCSRFToken()`; no API key and no `Authorization` header on any request.
4. **Wiring** (C4): `Trading.tsx` per the plan, including one
   `noteWorkspaceChanged()` at every direct `autosave.changed()` site
   (`:941, 1124, 1145, 1217, 1381`), `onSetupChange={sync.changed}` beside
   `onWorkspaceChange={autosave.changed}` (`:1595, 1654`),
   `chartTimeframePreferences().subscribe(sync.changed)`, `onRemoved` queueing
   the removed workspace's context, and the hidden-until-`devicesReading`
   layout menu entry "Send this browser's charts to your devices".
5. **Integration tests** (C5) as the plan lists.

## Files this track owns

Created: `frontend/src/lib/trading/chartSync.ts`,
`frontend/src/lib/trading/chartSync.test.ts`, `frontend/src/api/chartSync.ts`,
`frontend/src/hooks/useChartSync.ts`, `frontend/src/hooks/useChartSync.test.tsx`,
`frontend/src/lib/trading/terminalStoredDrawings.test.ts`,
`frontend/src/lib/trading/paneFromPreferences.test.ts`,
`frontend/src/components/trading/ChartPane.setupSignal.test.tsx`.

Edited: `frontend/src/lib/trading/terminal.ts`,
`frontend/src/lib/trading/workspaceState.ts`,
`frontend/src/lib/trading/preparedGrid.ts`,
`frontend/src/components/trading/ChartPane.tsx`,
`frontend/src/components/trading/WorkspaceGrid.tsx`,
`frontend/src/pages/Trading.tsx`, `frontend/src/pages/Trading.test.tsx`.

Read only: `test/fixtures/chart_sync/put_first_run.json` and `put_replace.json`
(read with `node:fs`; fixed by the design, if one looks wrong stop and ask),
`frontend/node_modules/openalgo-charts`.

Not touched: anything outside `frontend/src/` except reading the fixtures;
`frontend/package.json` and the lock file (no new dependency: FNV-1a is a few
lines; `stripView`, `parseWorkspacePayload`, `migrateDrawings` and
`instrumentDrawingsKey` come from the pinned openalgo-charts 2.7.5); the
generated `drawingToolMetadata.ts` and `chromeIcons.ts`.

## Interfaces

Consumes (fixed by the design; the server tracks build them):

```
PUT /chart-sync/api/state     (session cookie + X-CSRFToken)
  body  {mode, store_id, base_revision, writer, library, workspace_context?, workspace?,
         preferences?, drawings?: {ctx: {pane: {instrument: DrawingsDocument | null}}},
         present?: {ctx: {pane: string[]}}, delete_contexts?: string[]}
  200   {"status":"success","data":{store_id, revision, saved_at,
         workspace: "taken"|"same"|"kept"|"too_large"|"absent",
         taken: [ctx,pane,instrument][], kept: [...], skipped: [{context,pane,instrument,reason}],
         evicted, removed_private, removed_api_key, devices_reading}}
  413   JSON {"status":"error","reason":"request_too_large",...} or nginx's HTML page
  409, 429, 400, 401, 500   JSON {"status":"error","message":...}
GET /chart-sync/api/summary
  200   {"status":"success","data":{store_id, revision, saved_at, writer_id, devices_reading}}
```

Produces (used only inside this track and by the deferred task D3, which only
changes what the server reports):

```ts
// lib/trading/chartSync.ts
workspaceContext, gridEntries, buildChartSync, changes, splitRequests, fingerprint
// hooks/useChartSync.ts
useChartSync({ account, sources, paused }): { changed(): void; mirror(): Promise<void>; devicesReading: boolean }
// lib/trading/terminal.ts, workspaceState.ts, preparedGrid.ts
storedDrawingEntries(), keys(), paneFromPreferences(), captureEach()
// components/trading/ChartPane.tsx, WorkspaceGrid.tsx
onSetupChange?(): void
```

Local storage keys: `oa-chart-sync:<account>:writer`, `:ack`, `:sent`,
`:skipped`, `:pending`.

## Tests that prove it

The plan's "Tests that prove it" for C1 to C5, in full. The ones that pin the
review's findings and must not be weakened:

- a wheel zoom, a pan and a pane focus send **no** PUT; a history load that
  changed nothing sends none; a change of only `activePaneId` sends none
  (finding 23);
- the built workspace has no `viewport`, `barSpacing` or pinned price range and
  equals the fixture's for the same capture (finding 7);
- with a named workspace on screen, its entries go under `ws:…` and the `grid`
  entries are never replaced by them; the first run uploads every
  `oa-trading-p<N>-draw:` key whatever is on screen (findings 8, 29);
- a pane that cannot be captured does not block the save or the first run
  (findings 9, 25);
- dragging the grid divider, a layout preset change, a link toggle and an
  interval favourite each send one PUT (finding 13);
- `kept` entries are not recorded as sent (finding 12);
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
(`git checkout -- frontend/dist`) and never staged.

## Done

The five commits of C1 to C5 on `feat/chart-sync-web`, every test above
passing, nothing pushed, and a short note to the controller with the branch,
the commits and anything in the design that turned out wrong.
