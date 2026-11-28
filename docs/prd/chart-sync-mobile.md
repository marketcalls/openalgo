# Chart Sync: the mobile app

This is the app half of [chart-sync.md](chart-sync.md) (the server and web
design; read its "The server format" and "Device read API" first). It is written
in the OpenAlgo worktree so both halves are reviewed together; the controller
copies it into the `openalgo-mobile` repository as that repository's design,
where file references below are relative to its root. Line numbers there are as
of branch `phase1/v0.2.0` on 28 November 2026.

Target: app 0.2.0 with OpenAlgo 2.0.3.7.

## What the trader sees

- The phone's chart opens with the studies, chart type, chart settings,
  interval and drawings set on OpenAlgo web, and with the trader's own
  JavaScript indicators and OpenScript studies available.
- A quiet line under the chart header says **"Chart setup comes from OpenAlgo
  web"**. Tapping it explains: "Studies, drawings and chart settings come from
  OpenAlgo web each time the app opens. Changes made here last until the app is
  opened again."
- The trader may still add a study or draw a line. Right after such a change
  the line reads "Changes made here last until the app is opened again" for a
  few seconds, then goes back.
- The next open puts the web's setup back.

## What the app has today

- The chart page builds the widget once per `chart.init` push with
  `createBridgedStorage(client, safeLocalStorage())`, reads the saved interval,
  then `createWidget` (`src/dom/chart/ChartDom.tsx:152-161, 200-206`). Options:
  `persist: 'chart'`, `drawingScope: 'instrument'`, `rail`, `indicators`
  (`src/dom/chart/widgetOptions.ts:17, 51-75`). The widget opens on the tapped
  instrument with the interval its saved state holds (`:54-56, 80-90`).
- The widget reads its namespace once through `entries(prefix)` and writes
  behind (`openalgo-charts dist/widget/index.d.ts:13-49`); the bridged store has
  no `subscribe` (`src/dom/web/storage.ts:33-51`), so a native write after the
  widget loaded is not seen and may be overwritten.
- Its keys are `oac-widget:chart:state` and `oac-widget:chart:drawings:<EX>:<SYM>`
  (`test/fixtures/chartKeys.ts:8, 10`). Native files them as `chartPrefs:<key>`
  and `chartDrawings:<EX>:<SYM>` (`src/dom/gateway/chartStorage.ts:13-28`), with
  a bulk writer `writeChartRecords` (`:51-63`), bounded at 1,500,000 bytes and
  2,000 records (`src/dom/gateway/domStorage.ts:14-16`) and 1,000,000 per value
  (`src/dom/bridge/schemas.ts:19-20`). Both are `USER_CONTENT`, kept by "clear
  data" and carried in the backup (`src/core/config/storage.ts:14-19`).
- A saved layout naming an unregistered study is refused whole, and the widget
  then stops saving over it (`openalgo-charts@2.7.5 src/widget/widget-persist.ts:179-183, 194-219`).
- Every DOM page runs under `default-src 'none'; script-src 'self'; … connect-src 'none'; … worker-src 'none'`
  (`src/dom/web/csp.ts:6-9`), installed by the prelude before any other module
  (`src/dom/web/prelude.ts:20`). The page reaches no network: its fetch accepts
  only `https://native.invalid` (`src/dom/web/fetch.ts:57-61`), the chart's
  routes are `/api/v1/history` and `/api/v1/search` (`src/dom/gateway/chartRoutes.ts:48-60`),
  and the key is the placeholder `__native__` (`src/dom/bridge/protocol.ts:20`).
- Native HTTP adds the API key to every request (`src/core/http/client.ts:259, 287`),
  sends `credentials: 'omit'` (`:157`), reads only `content-type` and `date`
  (`:159, 167`), and has no ETag, 304 or Bearer support yet.
- App open: `coldStart()` and `lifecycle.appState` (`src/core/services/services.tsx:422-454`,
  wired in `src/app/(app)/_layout.tsx:265-277`). Server capabilities come from
  `probeServer` and `VERSION_GATES` (`src/core/capabilities/probe.ts:35-40, 95-118`,
  `src/core/capabilities/gates.ts:7-16`).
- Chart intents: with one-tap on, a `trade` intent places a MARKET order
  directly (`src/features/chart/hooks/useChartIntents.ts:147-152`); `cancel`
  and `close` act on fresh books (`:207-228`).
- Custom JS indicators were a phase 1 non-goal because they sat behind session
  routes (`docs/superpowers/specs/2026-11-23-openalgo-mobile-phase1-design.md:74, 173, 660`).

Dependency: the app's device sign-in client (token store, `Authorization:
Bearer`, single-flight refresh, discovery), from the device-auth app work. Chart
sync adds no sign-in code of its own.

## When it syncs

**An open** is: a cold start; the first moments after device sign-in (the
"first sign-in imports it"); and a return to the foreground after at least two
minutes in the background (an open point in the server design). At most one
sync runs at a time; a return within two minutes still checks the server
(conditional, so it costs a 304) and applies only if the web's setup changed.

On every open:

1. **Fetch** `chart_sync.state_endpoint` from discovery with the device's
   Bearer token and `If-None-Match: <stored ETag>`; 10 s timeout.
   - `200`: check the envelope (`format`, `version: 1`, the field types; the
     library checks the chart parts in the chart page), write it to the local
     copy, store the ETag.
   - `304`: keep the local copy.
   - Anything else: keep the local copy and remember why (see
     [States](#states)).
2. **Modules:** for each manifest hash not in the module cache, fetch
   `module_endpoint + sha256` (four at a time), hash the bytes with
   `expo-crypto`, keep them only if the hash equals the name. Delete cached
   hashes the manifest no longer lists.
3. **Apply** (cold start, sign-in, a long background, or a new revision): reset
   the phone's chart storage to the local copy, below. Applying needs no
   network, so a phone that is offline still discards its temporary changes
   from its last copy.

Endpoints come from discovery only, and only when their origin equals the
server address the trader entered; anything else is ignored and chart sync is
off for that server.

## Storing the setup and the modules

- The document is a file per profile, `<documentDirectory>/chart-sync/<pid>/state.json`
  (`expo-file-system`), not AsyncStorage: a setup can pass the roughly 2 MB per
  value Android's AsyncStorage can hold. The ETag, revision, `saved_at`, the
  last result and the time of the last apply are a small preferences record.
- Module bytes are files named by hash under `chart-sync/<pid>/modules/`, read
  back and hashed again before each use (at most 256 KiB each).
- Signing out, switching profile or removing the server deletes the profile's
  folder.

## Which pane and which drawings

The phone shows one chart; the web may show up to eight. Projection is a pure
function (`src/features/chartsync/project.ts`) from the document to widget
records:

- **The setup pane** is `workspace.panes[0]`, the first chart of the web's
  layout (an open point in the server design).
- **State** (`oac-widget:chart:state`), as the library's `restorePane` builds it
  (`openalgo-charts@2.7.5 src/widget/layouts-target.ts:84-97`):
  `{version: 1, symbol, exchange, interval, chartType, chart, rail}` from the
  setup pane, with `chart.drawings` and `chart.alerts` absent, the phone's own
  `theme` kept (the app keeps its palette), and `rail` the phone's existing rail
  preferences with the pane's `magnet` and `stay` on top. `settings`, `volume`
  and `comparisons` are not used (the widget has no use for them).
- **Drawings** (`oac-widget:chart:drawings:<EX>:<SYM>`): the key is rebuilt from
  the decoded exchange and symbol with the symbol in capitals, as the widget
  keys it (`src/widget/widget.ts:767`). For each instrument:
  - every drawing of the setup pane's entry;
  - from the other panes on the web's layout, only drawings on the price pane
    (`paneIndex` 0) that are not fixed to the screen (`space` not
    `'viewport'`): their study panes differ from the setup pane's;
  - an exact duplicate (same id, same content) is dropped; the same id with
    different content gets the suffix `-p<N>`;
  - `groups` only from the setup pane, members limited to drawings kept;
  - an instrument whose result is empty gets no record.
- **Interval favourites** (`oac-widget:chart:timeframes`): `preferences.timeframes`
  as is (the same library format on both sides).
- **Budget:** drawings are written in order of `drawings_changed`, newest first,
  until 1,200,000 bytes or 1,800 records, leaving room for the session's own
  changes; an entry over 1,000,000 bytes is never written. The instrument a
  chart opens on is always written, evicting the oldest written one if needed
  (done by the chart screen before `chart.init`). The note's sheet says how many
  instruments' drawings stayed on the web.

## Resetting the chart's storage

The phone owns only its rail pins and last tools (`rail` inside the state, the
`rail` key) and its shortcuts (`keymap`). Everything else in the chart areas is
the web's and is replaced at each apply:

1. **Epoch:** native bumps a chart-storage epoch first. Storage messages from a
   chart page opened before the bump are dropped, so the write-behind of a page
   being replaced (flushed on `pagehide`) can never land on the new setup.
2. Remove every `chartDrawings:` record and the `state` and `timeframes`
   preferences; write the projected records with `writeChartRecords`.
3. If a chart is on screen, wait for the open's fetch for up to 3 s, then
   remount its page once (its `DomHost` keyed by epoch). A newer revision that
   arrives later is applied at the next chart open, and the line reads "Chart
   setup changed on OpenAlgo web. Reopen the chart to see it."
4. **The first apply on a phone that already has a chart setup** (from 0.1.x)
   copies the existing chart records to `chart-sync/<pid>/before-sync.json`
   first. The Backup screen exports it as "Chart setup from before OpenAlgo web
   sync"; nothing else uses it.

The chart screen already waits up to `SOURCE_WAIT_MS = 3_000` for its sources
before posting `chart.init` (`src/features/chart/screens/ChartScreen.tsx:70, 322-341`);
it also waits, within that window, for an open's apply in progress.

## Studies the phone cannot run

Because the widget refuses a whole layout over one unknown study, the chart
page checks before it builds the widget (`src/dom/chart/setup.ts`):

1. Register the trader's modules (next two sections) after the built-ins.
2. Read `state` through the bridged storage; remove each study whose
   `indicatorId` is not registered, and change an unknown chart type to
   candlestick; write `state` back if anything changed.
3. Report what was removed to native in the `ready` event (`dropped: [{id,
   reason}]`), which the note's sheet lists: "Not available on this phone:
   vwap_bands (the indicator could not be loaded)", "rsi_div (needs a newer
   app)".
4. Then `createWidget` as today.

## OpenScript studies on the phone

- The chart page bundles `openalgo-script` 0.9.0 (the web's version) and its
  `adapters/charts`, statically, like the chart's other tiers
  (`src/dom/chart/eagerChunks.ts`: a DOM export cannot hold async chunks).
- For each OpenScript entry of the manifest the page asks native for the source
  by hash, compiles it as the web does (`lex`, `parseTokens`, `check`, `emit`;
  web `frontend/src/lib/trading/openscriptStudies.ts:113-129`) and registers
  `openscript:<stem>` with `descriptorFor`, category "OpenScript", strategies
  with simulated orders only, as the web does (`:579-673`). A compile error drops
  that study with "needs a newer app" when the language version is newer,
  otherwise "could not be compiled".
- Instrument facts come from `chart_sync.instrument_endpoint`, forwarded by the
  native gateway with the token (a new chart route), cached per instrument for
  the page's life.
- OpenScript is interpreted; `openalgo-script` has no `eval`, so studies need no
  policy change.

## Loading custom indicators safely

### The policy

The chart page alone gets a policy with `blob:` added to `script-src`:

```
default-src 'none'; script-src 'self' blob:; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:;
font-src 'self' data:; connect-src 'none'; media-src 'none'; object-src 'none'; frame-src 'none';
worker-src 'none'; form-action 'none'; base-uri 'none'
```

`src/dom/web/csp.ts` exports `DOM_CSP_CHART`; the prelude takes the page's
policy from the page that imports it (`src/dom/chart/ChartDom.tsx` asks for the
chart policy, every tool page keeps `DOM_CSP`); `scripts/check-dom-export.mjs` checks each exported page holds
its own policy literal. No `'unsafe-eval'`, no `data:` in `script-src` (markup
could carry a `data:` script; a `blob:` URL exists only if page code made it),
no network origin.

### The bytes

- The page never fetches a module. It asks native through the existing
  `request` bridge kind for `GET /native/chart-module/<sha256>` (a path on the
  page's placeholder origin), which the gateway
  answers from the module cache after hashing the file again, and never
  forwards to the network.
- The page makes a `Blob` of type `text/javascript` from the bytes,
  `import()`s its object URL, and revokes the URL right after. When
  `crypto.subtle` is available in the page it checks the hash once more.
- The module's default export is called with `{...core, ...indicators}` and a
  `registerIndicator` wrapper ported from the web's checks
  (`frontend/src/lib/trading/customIndicators.ts:118-161, 216-243, 365-418`):
  descriptor errors, the first result's column lengths, "module has no
  default-exported function", "module never called registerIndicator". One
  module failing does not stop the others; each failure is a dropped-study
  reason.
- At most 64 modules and 4 MiB per page, the server's own limits.

### What the code can and cannot reach

The server design's table ([Indicator code on a device](chart-sync.md#indicator-code-on-a-device))
is the contract. On the app side that means:

- The key stays native (`__native__` in the page), the access and refresh
  tokens stay in the native secure store and are attached in the gateway, and
  the page has no cookie.
- `connect-src 'none'` and the image, font and style rules leave no direct
  network path; the gateway's chart routes are the only requests.
- The page cannot tell its own code from the indicator's, so the indicator can
  press the chart's buttons. While any custom module is loaded on the page:
  - a `trade` intent opens the ticket even when one-tap is on (an open point in
    the server design); the chart's buy and sell buttons still work, through the
    ticket;
  - a link from the page opens only after a confirm that shows its host;
  - `cancel` and `close` keep their fresh-book checks and native confirmations.
  The page reports `customCode: true` in its `ready` event and native keeps the
  flag per page epoch.
- Storage it writes is the chart's temporary setup, reset at the next open.

### If `blob:` modules do not load on a platform

Task M2 tests this first on release builds of both platforms (a file-URL page,
the meta policy, a dynamic `import()` of a blob). If one platform refuses, that
platform ships without custom JavaScript indicators: each is dropped with "not
supported on this phone yet", and built-ins, OpenScript studies, settings and
drawings still sync. No looser policy is used as a fallback.

## States

| Situation | Chart | The line says |
|---|---|---|
| Signed in with a code, setup fetched | The web's setup | "Chart setup comes from OpenAlgo web" |
| Offline at open, with a local copy | The local copy, reset | "Chart setup comes from OpenAlgo web, as fetched on 28 Nov at 4:42 pm" |
| Offline, never fetched (first run) | The phone's own chart, as today | "Chart setup from OpenAlgo web will appear when OpenAlgo can be reached" |
| Nothing saved on the web yet (revision 0) | The phone's own chart; the trader's indicators are available | "Open the chart on OpenAlgo web once to bring its setup here" |
| Device without Charts (403 `insufficient_scope`) | The phone's own chart | The server's sentence: "This device was not allowed to read charts. Sign it out and sign it in again with Charts ticked." |
| Signed out by the server (401) | As device sign-in handles it | As device sign-in handles it |
| Signed in with the API key, server offers chart sync | The phone's own chart, as today | "Sign in with a code to use your chart setup from OpenAlgo web" (tap opens sign-in; hidden for 30 days when dismissed) |
| Older server (no discovery, or no `chart_sync`) | The phone's own chart, as today | Nothing |
| Envelope version the app does not know | The last copy it could read, or the phone's own | "Update the app to use your chart setup from OpenAlgo web" |
| Not signed in | No chart | |

While the phone shows its own chart (rows 3, 4, 5, 7, 8), its changes persist
as they do today: there is no web setup to go back to.

## Tests

Jest 30, the `dom` project in jsdom for the chart page, as `src/dom/chart/chart.test.ts`
does today.

- **Projection (pure):** the setup pane is `panes[0]`; the state matches
  `restorePane`'s shape with the phone's theme and rail pins kept; alerts and
  drawings absent from the state's chart; the drawings union rules (other panes'
  study-pane and screen-fixed drawings left out, duplicates dropped, id clashes
  suffixed, groups filtered); keys with capitals and encoded parts
  (`NSE:M%26M`); budget order by `drawings_changed`, the 1,000,000-byte entry
  skipped, the opened instrument always written; empty results write nothing.
- **Fetch:** 200 stores the copy and the ETag; the next request sends
  `If-None-Match`; 304 keeps the copy; 403 with `scope="read:charts"` gives the
  no-Charts state; a timeout keeps the copy; an unknown `version` is refused; a
  discovery endpoint on another origin turns chart sync off; no request carries
  an `apikey`; the token is sent only as `Authorization`.
- **Modules:** a hash mismatch is discarded; a cached file changed on disk is
  refused on read; hashes not in the manifest are deleted; four downloads at a
  time; per-profile folders; sign-out deletes them.
- **When:** cold start applies; foreground after 119 s fetches but does not
  apply when unchanged; after 120 s applies; a new revision applies at once;
  one sync at a time; sign-in imports; API-key mode and an older server send
  nothing.
- **Reset:** the epoch drops a stale page's writes (a write sent after the bump
  is not stored); the reset removes drawings and state and keeps `keymap` and
  rail pins; the first apply writes `before-sync.json` once.
- **Chart page:** an unregistered study is removed from `state` before
  `createWidget` and reported; an unknown chart type becomes candlestick; the
  widget then restores the remaining studies and the drawings of `NSE:INFY`
  (extending the persistence round-trip at `chart.test.ts:879-941`, which still
  fails on any unexpected key); OpenScript compiles and registers
  `openscript:<stem>`, a compile error is reported; the module loader imports a
  blob and registers its indicator, and refuses a module without a default
  export, one that throws and one that never registers, each reported without
  stopping the others.
- **Policy:** the chart page's policy string exactly; every tool page's string
  unchanged; the export check finds each.
- **Guards:** with `customCode`, a `trade` intent opens the ticket although
  one-tap is on, and a link asks first; without it both behave as today.
- **Device test** (release builds, Android and iOS): a blob module loads under
  the policy and `probeCsp` reports true; module code calling `fetch` to any
  host is blocked with a policy violation; a custom indicator and an OpenScript
  study draw; an app open after a web change shows it, and a phone drawing is
  gone after the next open.

## Tasks

### M1: openalgo-charts 2.7.5 and openalgo-script 0.9.0

**Files:** `package.json`, `src/dom/chart/eagerChunks.ts`,
`test/fixtures/chartKeys.ts`, `src/dom/chart/chart.test.ts`.
Move to the web's library version so both sides parse the same documents; add
`openalgo-script` 0.9.0. Update the eager chunk names for 2.7.5.
**Tests:** the existing chart suite passes; the registry count is the 2.7.5
built-ins'; the export check passes.

### M2: Blob module spike (gate)

**Files:** a throwaway page and a note in this design.
Release builds on one Android and one iPhone: the prelude with the chart policy,
an `import()` of a blob module that registers an indicator, and a module that
tries `fetch`, an `<img>` to a remote host and a `new Function`.
**Result recorded here** before M9 starts; a failing platform follows
[If `blob:` modules do not load](#if-blob-modules-do-not-load-on-a-platform).

### M3: Conditional reads with the device token

**Files:** `src/core/http/client.ts` (or a sibling `conditional.ts`),
`src/core/http/client.test.ts`.
A GET with `Authorization: Bearer` from the device sign-in client, an optional
`If-None-Match`, returning `{status: 200, body, etag}` or `{status: 304}`;
reads `etag` from the response; never adds `apikey`; a 401 refreshes once
through the sign-in client's single flight; the same-origin rule for discovery
URLs.
**Tests:** the fetch cases above.

### M4: The local copy and the module cache

**Files:** `src/features/chartsync/schemas.ts`, `store.ts`, `modules.ts`, tests.
zod envelope (shape only), per-profile files, hashed module files verified on
write and read, eviction, deletion on sign-out and profile switch.
**Tests:** the module cases above.

### M5: Projection

**Files:** `src/features/chartsync/project.ts`, `project.test.ts`.
The document and the phone's current rail preferences in, widget records and a
report (kept, skipped for budget) out.
**Tests:** the projection cases above.

### M6: When it syncs, and the reset

**Files:** `src/features/chartsync/controller.ts`, `src/core/services/services.tsx`,
`src/dom/gateway/chartStorage.ts` (epoch), `src/features/chart/screens/ChartScreen.tsx`,
tests.
Open detection, sign-in import, single flight, the states, the epoch, the reset,
`before-sync.json`, the chart screen's wait and remount.
**Tests:** the "When" and "Reset" cases above.

### M7: Bridge and gateway

**Files:** `src/dom/bridge/protocol.ts`, `src/dom/bridge/schemas.ts`,
`src/dom/gateway/chartRoutes.ts`, tests.
`ChartInit.setup: {revision, modules: {indicators: [{sha256, file}], openscript:
[{sha256, file, id}]}} | null`; the local `GET /native/chart-module/<sha256>`
route (cache only); the forwarded instrument-facts route; `ready` gains
`customCode` and `dropped`.
**Tests:** schema cases (a hash that is not 64 hex characters, an id not
`openscript:` plus a stem, oversize lists) are refused; the module route never
calls the network; the facts route sends the token and no key.

### M8: OpenScript on the chart page

**Files:** `src/dom/chart/openscript.ts`, `src/dom/chart/eagerChunks.ts`, tests.
**Tests:** the OpenScript chart-page cases above.

### M9: Custom indicators on the chart page

**Files:** `src/dom/web/csp.ts`, `src/dom/web/prelude.ts`,
`src/dom/chart/ChartDom.tsx`, `scripts/check-dom-export.mjs`,
`src/dom/chart/customModules.ts`, tests.
The chart policy, the loader and the `registerIndicator` wrapper.
**Tests:** the policy and loader cases above.

### M10: Check the setup before the widget

**Files:** `src/dom/chart/setup.ts`, `src/dom/chart/ChartDom.tsx`, tests.
Register, filter, report, then build.
**Tests:** the unregistered-study and chart-type cases above, and the extended
persistence round-trip.

### M11: Guards while custom code is loaded

**Files:** `src/features/chart/hooks/useChartIntents.ts`,
`src/dom/bridge/DomHost.tsx`, tests.
**Tests:** the guard cases above; `src/features/chart/intents.test.tsx` passes
unchanged without custom code.

### M12: The line and its sheet

**Files:** `src/features/chart/components/ChartHeader.tsx` (or a sibling
`ChartSetupNote.tsx`), `src/features/chartsync/useChartSetupNote.ts`, tests.
The line, the sheet with its explanation, dropped studies and instruments left
on the web, the states' sentences, the "Changes made here" hint on a `layout`
change.
**Tests:** each state renders its sentence; the hint shows after a change and
returns to the line; the API-key prompt hides for 30 days when dismissed.

### M13: Device test and documents

Release builds on Android and iOS against a scratch OpenAlgo 2.0.3.7 (never the
owner's running server): the device test list above, with a phone and a browser
side by side. Update this design with the spike result and anything learned;
release notes for 0.2.0.

### Order

```
M1 -> M8, M9, M10
M2 -> M9
M3 -> M4 -> M5 -> M6
M7 (needs M1) -> M8, M9, M10
M6, M10 -> M11, M12
M13 last
```

M1, M2 and M3 can start at once; M3 and M6 need the device sign-in client, and
M6 onwards needs the server's tasks 8 and 9 on a scratch instance.

## Open points

The owner questions are in [chart-sync.md](chart-sync.md#open-points-for-the-owner)
(which web chart, one-tap with custom code, what "opens" means, several
browsers). One more for the app: the API-key prompt ("Sign in with a code to
use your chart setup from OpenAlgo web") is proposed on the chart line; it could
live only in Settings instead.
