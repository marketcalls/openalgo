# Chart Sync PRD

## Purpose

The trader sets up charts on OpenAlgo web `/trading`: studies and their
settings, the chart type and its settings, drawings, their own JavaScript
indicators and their OpenScript studies. The mobile app (and later the TV app)
shows the same setup, the way a charting app's phone version shows the layout
made on the desktop.

Today that setup lives only in the browser's `localStorage` and IndexedDB, so
nothing else can see it. This design makes the web save it to the trader's own
OpenAlgo server, and lets a signed-in device read it, together with the
indicator modules and OpenScript sources it needs, once each time the app opens.

The implementation plan is [chart-sync-plan.md](chart-sync-plan.md), split into
three tracks that can be built at the same time
([server store](chart-sync-track-server-store.md),
[server modules](chart-sync-track-server-modules.md),
[web](chart-sync-track-web.md)) and four tasks deferred until device sign-in
merges ([Deferred until device sign-in merges](#deferred-until-device-sign-in-merges)).
The app side is [chart-sync-mobile.md](chart-sync-mobile.md), which the mobile
repository adopts as its own design. The device sign-in this builds on is
[device-auth.md](device-auth.md) (its
[Follow-up: chart sync](device-auth.md#follow-up-chart-sync) section lists what
it reserved for this feature).

**Status (29 November 2026): built for OpenAlgo 2.0.3.7, not released yet.**
The three tracks, device sign-in and the four deferred tasks are merged on
`feat/chart-sync`: the web saves its chart setup, and a device given Charts
reads it from the [device read API](#device-read-api). In this release a
device gets built-in indicators, OpenScript studies, settings and drawings,
and no custom JavaScript indicator ([open point 1](#open-points-for-the-owner),
decided). What is left is the plan's
[After the tracks](chart-sync-plan.md#after-the-tracks): the changelog stanza,
the trading terminal's user guide paragraph, the `CLAUDE.md` note on bumping
openalgo-charts, the docs diagrams and the check on a scratch instance.

This revision resolves two independent design reviews: the review of
`aa66d9ca5` (29 findings) and the review of `7d5e0e62a` (23 findings, on
secrets, the save rules, version skew, upgrade safety and cost). The
[Review resolution](#review-resolution) tables at the end map each finding to
the change it made. The three tracks already have work on their branches; each
brief lists what this revision changes in it.

## Owner decisions this design follows

From the owner's decisions of 28 November 2026 (part of app 0.2.0 and OpenAlgo
2.0.3.7, release target Thursday 3 December 2026):

1. **What syncs:** the web `/trading` chart state (studies and their settings,
   chart layout and settings, drawings), plus the trader's custom JavaScript
   indicators (`strategies/indicators`) and OpenScript studies and strategies
   (`strategies/openscript`).
2. **One way.** "OpenAlgo web is the single source of truth." The web saves;
   devices read. Nothing a device does is written back.
3. **When:** the first sign-in imports it; every time the app opens it syncs
   again. No live push between devices.
4. **Phone changes are temporary.** The app may add a study or a drawing for
   the session; the next open puts the web's setup back. The chart says "Chart
   setup comes from OpenAlgo web".
5. Devices read with their device sign-in token, scope `read:charts`; the web
   writes with its signed-in session.
6. The phone's chart is the openalgo-charts widget, the web's is OpenAlgo's own
   terminal on the same library; the design picks one server format and maps
   both (decided below).
7. The existing Remote MCP is unaffected (device-auth decision 11): routes,
   discovery, tokens, keys, scopes, limits and the TOTP rule stay as they are,
   with regression tests ([Remote MCP stays as it is](#remote-mcp-stays-as-it-is)).

Binding rules from the controller: web users without any device see no
behaviour change in `/trading` except that their state is also saved to the
server (the first run uploads the existing `localStorage` state; nothing is
lost); secrets never reach the synced document; alerts never sync.

## Goals

- A trader who opens the app sees the studies, chart type, chart settings and
  drawings they last set on the web, within one request of opening it.
- An unchanged setup costs one small reply per app open (`304 Not Modified`).
  Opening, panning, zooming or clicking a chart on the web never changes what
  the phone receives; only a change to the setup does.
- Traders lose nothing: what each browser already holds is uploaded the first
  time `/trading` opens after the upgrade, in requests small enough for every
  official install, and no upload removes drawings a browser does not know
  about.
- The trader's custom indicators and OpenScript studies run on the phone,
  fetched by content hash, so the app downloads each version once and can
  prove it got the bytes the server listed.
- Indicator code on the phone can reach less than it can on the web, and never
  the API key or the device's tokens. A module whose bytes hold the API key is
  never served to a device.
- Nothing changes for web `/trading` behaviour (no new toast, menu entry or
  wait for a trader who has no device reading charts), for API-key clients, for
  `/api/v1/chart`, for `/openscript/*` and `/custom-indicators/*`, for Remote
  MCP, or for installs that never sign in a device.
- A save costs the server time in proportion to the change, not to everything
  stored, and costs `/trading` the entries that changed, not everything the
  browser holds.
- One entry the server cannot take never stops the rest from syncing, and an
  app older than the web never loses its chart over a newer document.
- A credential the server holds (the API key, the broker's keys and tokens, the
  Telegram bot token, an alert channel's address) never reaches a device,
  and when the server cannot read one to check for it, chart sync pauses
  instead of passing it on.

## Non-goals

- **Writing from devices.** `write:charts` stays reserved; there is no device
  write route.
- **Web-to-web sync.** Each browser keeps its own working copy in
  `localStorage`, as today. The server holds what the web saved last; a second
  browser does not adopt it (see [Several browsers](#several-browsers) and the
  open points).
- **Alerts.** Chart alerts are evaluated in the browser that holds them and
  deliver through Telegram, WhatsApp, Slack and Discord
  (`frontend/src/lib/trading/alertDelivery.ts:166-251`); a phone running the
  same alerts would deliver every one twice, and the notify endpoints are not
  for devices (device-auth scope map). They are removed before storage.
- **Trading preferences.** One-click (`oa-trading-armed`), the order product per
  pane, panel widths, the watchlist display, script drafts: never synced.
- **The web's view.** The visible range, bar spacing and pinned price ranges of
  a web chart are not synced: the phone opens on its own history and its own
  screen.
- **Comparisons and the volume toggle on the phone.** They are stored (the TV
  app may use them) but the widget cannot show comparisons and draws no
  separate volume series (`openalgo-charts@2.7.5 src/widget/layouts-target.ts:73-81,99-108`).
- **Named workspaces as a list.** The phone gets what the web has on screen,
  whichever named workspace that is; the catalogue of named workspaces stays in
  the browser.
- **Live runs.** OpenScript strategies run live through `/openscript/runner`;
  that is not chart setup and is not exposed to devices.

## How it works

```
Browser /trading                   OpenAlgo (Flask)                         Phone
 trader changes a study    ---->|
 (localStorage as today)        |
 2 s later: build what changed, |
 view stripped, at most 768 KiB |
 and 1,000 entries each         |
 PUT /chart-sync/api/state ---->|  head row compare-and-set (revision 42),
 (session + CSRF)               |  upsert only the entries in the body
 [a big first run: several PUTs,|
  each chained on the revision] |
                                |<--- GET /chart-sync/api/state?v=1&budget=1200000  app opens
                                |     Authorization: Bearer (read:charts)
                                |     If-None-Match: "cs1-<digest>"
                                |---- 200 workspace + drawings of the panes ---->  stores it,
                                |     on screen, within the budget, gzip;          resets the chart
                                |     module manifest; ETag "cs1-<digest>"         to it
                                |<--- GET /chart-sync/api/modules/<sha256> ------  only hashes it
                                |---- bytes (immutable) ----------------------->  does not have
                                |
                                |<--- GET /chart-sync/api/state?budget=… -------  next open
                                |---- 304 (no body) --------------------------->  resets the chart
                                                                                 from its copy
```

## What the web keeps today

The research behind the format. Line numbers are at `c17a4c263`.

### Per pane, in `localStorage`

Each chart of the `/trading` grid is a `TradingTerminal` with its own
namespace, `oa-trading-p<N>` (`frontend/src/components/trading/ChartPane.tsx:621`,
`frontend/src/lib/trading/terminal.ts:1541`). Every read and write goes through
`lsGet`/`lsSet` (`terminal.ts:1601-1634`), which use the terminal's pluggable
`preferences` store when one is given (`terminal.ts:859-860, 1542`) and
`localStorage` otherwise; pane `-p0` also falls back once to a pre-namespacing
key (`terminal.ts:1607`).

| Key `oa-trading-p<N>-…` | Written at | Holds |
|---|---|---|
| `symbol` | `terminal.ts:7087` | `{"symbol","exchange"}` |
| `interval`, `ctype`, `range`, `product` | `7181`, `7196`, `7314`, `7206` | Interval, chart type, history range, order product |
| `indicators` | `5021` | `{"version":2,"indicators":[IndicatorState]}`, read by `indicatorTemplates.ts:45-74` |
| `chartsettings` | `4923` | Flat map of the settings dialog's non-default values, applied to the engine |
| `grid`, `vol`, `magnet`, `magnet-mode`, `stay` | `4958, 5657`, `5683`, `3711-3712`, `3725` | Grid lines (`"11"`), volume, drawing magnet and stay-in-drawing |
| `comparisons` | `5235, 5341` | `{"items","mode","scale"}` |
| `transforms`, `panes-folded` | `3029`, `4028-4034` | Renko and similar choices per instrument, folded study panes |
| `draw:<EX>:<SYM>` | `2957-2962` | One drawings document per instrument (`drawingScope.ts:54-59`), written at every drawing change (`afterDrawChange`, `:3291`); an emptied entry is kept; the old unscoped `draw` entry is filed under its instrument once (`drawingScope.ts:97-104`) |
| `alerts` | `4300` | Alerts document; its runtime copy goes to `oa-trading-alert-runtime:…` (`alertRuntime.ts:52-58`) |

`restoreChartTools` reads them back at construction (`terminal.ts:2857-2910`).

### Per page and per browser

`frontend/src/pages/Trading.tsx:133-143`: the layout preset
`oa-trading-layout` (one of seven, up to eight panes,
`frontend/src/lib/chart/layouts.tsx:28-75`), the link settings
`oa-trading-sync`, the open panel, one-click `oa-trading-armed`, the folded
rail; `oa-trading-layout-sizes` for dragged grid weights
(`lib/trading/gridSizes.ts:30`); interval favourites `openalgo-chart-timeframes`
in the library's own format (`lib/trading/timeframePreferences.ts:5-20`);
indicator favourites and recents (`components/trading/IndicatorPickerDialog.tsx:44-45`).

### Named workspaces, in IndexedDB

Named layouts and indicator templates are a `WorkspaceRepository` catalogue in
IndexedDB, namespace `oa-trading:<account>`
(`frontend/src/hooks/useChartWorkspaceCatalog.ts:33-36, 85`). Saving one calls
`captureWorkspace()` (`Trading.tsx:997-1013`): every pane's
`captureWorkspacePane` (`terminal.ts:5053-5103`, the engine's `chart.getState()`
with the current instrument's drawings) assembled by `capturePresetWorkspace`
(`lib/trading/workspaceGrid.ts:40-88`), or a `PreparedChartGrid`'s `capture`
(`lib/trading/preparedGrid.ts:101-121`), into the library's `WorkspacePayload`.
Autosave debounces it by 600 ms (`hooks/useWorkspaceAutosave.ts:101-123`).

A named workspace opens each pane on a **detached preference map** built from
its `WorkspacePane` (`lib/trading/workspaceState.ts:23-52`, set at
`terminal.ts:1542`). Its panes use the same ids (`p0`…) and the same namespace
`oa-trading-<id>` as the preset grid, but none of their writes reach
`localStorage`: the map lives in memory, seeded from the IndexedDB snapshot,
which holds each pane's current instrument's drawings only. The preset grid's
drawings in `localStorage` and a named workspace's drawings are therefore two
different stores under the same keys. After the active named workspace is
removed from the catalogue, its prepared grid can stay on screen with no name
(`Trading.tsx:1220-1225`).

### What tells the page something changed

- `lsSet` calls the page's `onWorkspaceChange` when a stored value changes
  (`terminal.ts:1613-1634`), as do moving and folding a study pane and undo
  (`:4071, 4128, 4137`) and every successful history load (`:6967`). The
  callback carries no key, so the page cannot tell a drawing edit from a
  setting. Some of these fire with no trader action at all: an alert that
  triggers, expires or checkpoints saves the alerts document through `lsSet`
  (`:4171-4180`, `saveAlerts` at `:4300`), and every history load calls it.
- `ChartPane` also calls it on **every** pointer-up, wheel and key-up over the
  chart (`ChartPane.tsx:1077-1085`), for named-workspace autosave, whose
  capture includes the view.
- `Trading.tsx` calls `autosave.changed()` directly, not through
  `onWorkspaceChange`, for dragged grid weights (`:941`), a layout preset change
  (`:1124, 1145`), an explicit save (`:1217`) and the link toggles (`:1381`).
- Interval favourites change inside the library's `TimeframePreferences`, which
  has its own `subscribe` (`openalgo-charts dist/widget/index.d.ts:271`) and
  calls none of the above.
- `captureWorkspacePane` copies `chart.getState()` as it is (`terminal.ts:5090`),
  and `ChartState` carries `viewport` and `barSpacing`
  (`openalgo-charts dist/index.d.ts:4409-4413`) plus pinned price ranges. It
  throws while any pane is loading, has failed history, is in replay or has
  studies or drawings still loading (`terminal.ts:5056-5075`), and
  `captureWorkspace` throws for the whole grid when one pane is not ready
  (`Trading.tsx:1004`).

### Custom indicators and OpenScript

- Custom indicators are `strategies/indicators/*.js` ES modules
  (`export default function (api)`, calling `api.registerIndicator`,
  `docs/custom-indicators.md:73-74, 125-146`). `blueprints/custom_indicators.py`
  lists them as `{file, mtime}` (`:47-75`) and serves each as
  `text/javascript` (`:78-104`), session only. The chart imports
  `/custom-indicators/<file>?v=<mtime>` (`lib/trading/customIndicators.ts:297-298, 332`)
  and wraps `registerIndicator` with its own checks (`:118-161, 365-418`). They
  are not sandboxed on the web (CLAUDE.md, "Custom chart indicators").
  `docs/custom-indicators.md:471` teaches `fetch('/api/v1/...')` from an
  indicator; `/api/v1` takes only an API key, so a working indicator of that
  kind usually has the key written into its source. Indicators also take text
  inputs and teach external fetches (`docs/custom-indicators.md:461-475`), so a
  bot or data-service token can sit in an input's value.
- A custom module may register a built-in id on purpose and so replace it
  (`customIndicators.ts:406-413`, `docs/custom-indicators.md:63-64`). Which
  file registers which ids is learned only by running the modules: `learned`,
  keyed `file@mtime`, kept in `localStorage` as
  `openalgo.customIndicators.manifest.v1` (`customIndicators.ts:258-301, 420`).
  A saved study list says `ema`, never whether that `ema` was the built-in.
- OpenScript sources are `strategies/openscript/<name>.oscript` with a compiled
  `.oscript.program.json` beside them (`services/openscript_store.py:44, 63, 79`).
  The chart fetches the sources (`/openscript/index.json`, `/openscript/<file>`,
  `blueprints/openscript.py:130, 242`), compiles them in the browser with
  `openalgo-script` 0.9.0, and registers each as the indicator
  `openscript:<stem>` (`lib/trading/openscriptStudies.ts:579-673`,
  `lib/trading/openscriptFiles.ts:333, 345-347`). A study reads its
  instrument's facts from `/openscript/instrument`
  (`lib/trading/instrumentFacts.ts:67`). `openalgo-script` interprets programs;
  its `dist` contains no `eval` and no `new Function`.
- A saved study list holds only the id and settings: `openscript:rsi_div` or a
  custom id, never code.

### The library's portable formats

openalgo-charts 2.7.5 already defines the documents both sides speak:

- **`WorkspacePayload`**: `layout`, `panes: WorkspacePane[]`, `activePaneId`,
  `sync` (`frontend/node_modules/openalgo-charts/dist/workspace/index.d.ts:27-99`).
  A pane is symbol, exchange, interval, chart type, `chart` (the engine's
  `ChartState` with its settings blocks, studies and drawings), the host's
  flat `settings`, volume, magnet, stay, comparisons. `parseWorkspacePayload`
  (`:156`) validates and projects it: at most 16 panes and 256 studies
  (`openalgo-charts@2.7.5 src/workspace/documents.ts:13-15, 511`), 5 MiB, 100,000
  nodes, depth 32 (`src/workspace/json.ts:9`), and it drops private field
  names wherever they occur: `apikey`, `secret`, `password`, `token`,
  `accesstoken`, `refreshtoken`, `authorization`, `auth`, `armed`, `oneclick`,
  `orders`, `positions`, `balances`, `account` and the rest of
  `src/workspace/json.ts:22-27`. The check is an exact match on the normalised
  name (`d.has(a)||d.has(u)` in `dist/openalgo-charts.workspace.mjs`), so
  `botToken`, `apiToken`, `brokerApiKey`, `x-api-key`, `telegram_bot_token`,
  `apiKeyValue`, `webhookUrl`, `totp` and `pin` all pass it.
- **`stripView`** (`openalgo-charts/widget`, `dist/widget/index.d.ts:3238-3243`):
  "the saved chart state without what describes the old view: the viewport and
  every pinned price range go, the indicators, drawings and pane weights stay".
- **`DrawingsDocument`** `{version: 2|3, drawings, groups?}`, points in UTC
  seconds (`dist/draw/index.d.ts:203, 319`); `migrateDrawings` reads 1.9.x arrays
  and re-mints duplicate ids (`src/draw/migrate.ts:96`), and reads a document
  of a later version leniently on purpose, keeping what it knows
  (`src/draw/migrate.ts:36-40`); `DRAWING_STATE_VERSION` is 3. A chart state
  is `CHART_STATE_VERSION` 2 (`src/model/chart-state.ts:33`), and
  `restoreState` refuses a newer one (`src/core/chart-state.ts:260-262`). The
  terminal's flat `chartsettings` map is a patch for the library's
  `applyChartSettings`, which ignores keys it does not know
  (`src/model/chart-settings.ts:869-874`). Instruments are keyed
  by `instrumentDrawingsKey`: URI-encoded exchange, a colon, URI-encoded symbol
  (`src/draw/instrument-drawings.ts:273-278`), the same rule as the terminal's
  `draw:` keys.
- **The widget** persists `oac-widget:<ns>:state` (a `WidgetState`:
  `{version:1, symbol, exchange, interval, chartType, theme, chart, rail}`,
  `dist/widget/index.d.ts:68, 2935, 3109-3127`) and
  `oac-widget:<ns>:drawings:<EX>:<SYM>` (`:2940`), uppercasing the symbol
  (`src/widget/widget.ts:767`). Its own layouts code puts a `WorkspacePane` on a
  widget (`restorePane`, `src/widget/layouts-target.ts:84-97`) and turns a widget
  into one (`widgetPane`, `:73-81`). A saved layout naming a study that is not
  registered is refused whole (`src/widget/widget-persist.ts:179-183, 194-219`),
  and so is one whose study inputs do not match the registered descriptor
  (`src/model/indicator-dependencies.ts:126-141`); the widget then toasts "The
  saved layout could not be restored" and keeps its defaults
  (`widget-persist.ts:206-214`). `widget.restoreState(state)` returns the same
  report (`{applied, reason}`) to a caller instead of a toast.
  A saved layout whose instrument and interval match the one being opened keeps
  its saved view (`widget-persist.ts:196-199, 211`), which is why the server
  never stores one. An asynchronous store keeps a write journal and replays it
  at the next load, three-way merging drawings over what the store now holds
  (`src/widget/widget-storage.ts:345-358, 512-514`).

### The phone's chart

The app builds the widget with `persist: 'chart'`, `drawingScope: 'instrument'`
and a bridged asynchronous storage whose journal is the page's `localStorage`
(`openalgo-mobile src/dom/chart/widgetOptions.ts:17, 51-75`,
`src/dom/chart/ChartDom.tsx:153`, `src/dom/web/storage.ts:19-22`); the native
side keeps `chartDrawings:<EX>:<SYM>` and `chartPrefs:<key>` records
(`src/dom/gateway/chartStorage.ts:13-28`), at most 1,500,000 bytes and 2,000
records (`src/dom/gateway/domStorage.ts:14-16`), 1,000,000 per value
(`src/dom/bridge/schemas.ts:19-20`). Its page runs under
`script-src 'self'; connect-src 'none'` (`src/dom/web/csp.ts:6-9`). See
[chart-sync-mobile.md](chart-sync-mobile.md).

### The default install's request limit

`install/install.sh` (server blocks at `:1008, 1132, 1159`) and
`install/install-multi.sh` (`:557, 595, 621`) set no `client_max_body_size`, so
nginx refuses any body over 1 MiB with its own HTML 413 page. Only the Docker
installers raise it (`install-docker.sh:708` 100M,
`install-docker-multi-custom-ssl.sh:1437` 50M), and an update never rewrites
nginx (CLAUDE.md). The repository already sizes its own limits to that default
(`services/openscript_store.py:57-77`). No installer outside Docker compresses
JSON (`install-docker.sh:845-851` is the only `gzip` block).

## The server format

### Decision

**The server keeps, per user, one head row (the web's on-screen grid as a
`WorkspacePayload` with its view removed, the interval favourites in the
library's timeframe format, a revision and a store id) and one row per drawings
document (`DrawingsDocument`), keyed by the store the web kept it in (its
context), the pane and the library's instrument key.** A device reads them as
one versioned document; the envelope around them (`openalgo.chart-setup`,
version 1) is OpenAlgo's, everything inside is the library's.

Why:

- **Both sides already speak it, through library code.** The terminal produces
  a `WorkspacePayload` for named workspaces today and opens one
  (`workspaceState.ts:23-52`). The widget opens a `WorkspacePane` with
  `restorePane` and produces one with `widgetPane`. Mapping web to phone is
  therefore library-to-library: the app copies a pane into a `WidgetState` the
  way `restorePane` does, and no OpenAlgo code translates chart internals.
- **Validation and secret stripping come with it.** `parseWorkspacePayload` is
  the strict reader both clients already ship, with size limits, and it drops
  `apikey`, `token`, `armed`, `oneclick`, `orders`, `positions` and the other
  private names. The server repeats the size checks in Python, applies a wider
  name rule than the library's exact list, and removes every credential it
  holds wherever one appears as a value or a name
  ([Secrets](#secrets-never-reach-the-store)).
- **A row per drawings document** makes a save cost what it changes: the head
  row's compare-and-set plus upserts of the entries in the body, never a parse
  of everything stored. A read joins stored texts without parsing them.
- **Versioned twice.** The envelope has `version: 1`, chosen by the reader
  (`?v=1`); the workspace, each pane's chart state (`version` 1 or 2) and each
  drawings document (2 or 3) carry the library's own versions and migrations
  ([Versioning](#versioning-and-compatibility)).
- **It fits the TV app.** A TV chart grid opens a multi-pane `WorkspacePayload`
  as is (`src/widget/grid-payload.ts`).

Rejected:

| Option | Why not |
|---|---|
| Mirror the raw `localStorage` keys | Ties every device to the terminal's private keys: the `-p0` fallback, `"11"` grid flags, string booleans. Carries keys that must never leave the browser (`oa-trading-armed` is one-click trading). No version |
| The widget's `WidgetState` as the canonical form | One chart only: loses the grid, the link settings, comparisons and the terminal's settings, which the web needs back if web-to-web sync follows |
| Extend `/api/v1/chart` | A per-key store (50 keys, 1 MB each, `restx_api/chart_api.py:77-95`) behind the API key, with no revision, no ETag and no merge; "not for devices" in the device scope map. It stays as it is |
| One JSON document per user in one column (the first draft) | Every save parsed, merged and re-serialized everything stored on the single eventlet worker (about 65 ms per 1.8 MiB, 1 s per 28.6 MiB measured in the review), and held the `openalgo.db` write lock as long |

### Contexts

A **context** names the store a drawings document came from, so the preset
grid and each named workspace never overwrite each other:

| Context | What it is | Where the web reads its drawings |
|---|---|---|
| `grid` | The preset grid | `localStorage` keys `oa-trading-p<N>-draw:<key>`, read directly, whatever is on screen |
| `ws:<16 hex>` | A named workspace; the hex is FNV-1a 64 of its catalogue id | The detached maps of the panes on screen, while that workspace is on screen |
| `draft` | A prepared grid on screen with no named workspace (after its workspace was removed) | The detached maps of the panes on screen |

**The context on screen is decided by the storage the on-screen terminals
use, never by the catalogue's active id alone:**

```
workspaceContext(onDetachedMaps, activeWorkspaceId) =
  !onDetachedMaps            -> "grid"        (terminals write localStorage)
  activeWorkspaceId !== null -> "ws:" + fnv1a64(activeWorkspaceId)
  otherwise                  -> "draft"
```

So right after "Save as" from the preset grid (`Trading.tsx:1051-1064`, which
keeps the grid on screen and sets `activeWorkspaceId`), the context is still
`grid`; the next load opens that workspace on detached maps
(`Trading.tsx:1152-1165`) and the context becomes `ws:…`. Removing the active
workspace while its prepared grid stays (`Trading.tsx:1220-1225`) makes it
`draft`. The context is part of the change fingerprint on both sides, so a
context change alone is a change ([What a save contains](#what-a-save-contains)).

The document says which context is on screen (`workspace_context`); devices
project that context's drawings, and fall back to `grid` for an instrument the
on-screen context has no entry for. `grid` is therefore never pruned and never
dropped ([Limits](#limits)).

### The document

What `GET /chart-sync/api/state` returns inside the API's envelope (the PUT
body is shown under [Web write path](#web-write-path)):

```json
{
  "status": "success",
  "data": {
    "format": "openalgo.chart-setup",
    "version": 1,
    "store_id": "7f3a9c01b2d4e6f8",
    "revision": 42,
    "saved_at": "2026-11-28T11:12:40Z",
    "writer": { "library": "2.7.5", "openalgo": "2.0.3.7" },
    "workspace_context": "grid",
    "workspace": {
      "layout": { "rows": 1, "columns": 2,
                  "slots": [ { "paneId": "p0", "row": 0, "column": 0, "rowSpan": 1, "columnSpan": 1 },
                             { "paneId": "p1", "row": 0, "column": 1, "rowSpan": 1, "columnSpan": 1 } ],
                  "rowWeights": [1], "columnWeights": [1, 1] },
      "activePaneId": "p0",
      "sync": { "crosshair": true, "viewport": true, "symbol": false, "interval": false },
      "panes": [
        { "id": "p0", "symbol": "NIFTY", "exchange": "NSE_INDEX", "interval": "5m",
          "chartType": "candlestick",
          "chart": { "version": 1, "grid": { "vertLines": false, "horzLines": true },
            "indicators": [
              { "instanceId": "i1", "indicatorId": "ema", "paneIndex": 0, "visible": true,
                "settings": { "length": 20 } },
              { "instanceId": "i2", "indicatorId": "openscript:rsi_div", "paneIndex": 1, "visible": true,
                "settings": { "length": 14 } } ] },
          "settings": { "canvas.grid.vertLines": false },
          "volume": true, "magnet": "weak", "stay": false,
          "comparisons": [], "comparisonMode": "price" }
      ]
    },
    "drawings": {
      "grid": { "p0": { "NSE_INDEX:NIFTY": { "version": 2, "drawings": [ { "id": "d81736000017",
                "tool": "trendline",
                "points": [ { "time": 1764300600, "price": 26120 }, { "time": 1764318600, "price": 26240 } ],
                "style": { "color": "#f23645", "lineWidth": 2 }, "paneIndex": 0, "zIndex": 1 } ] },
                        "NSE:INFY": { "version": 2, "drawings": [] } } }
    },
    "drawings_changed": { "grid": { "p0": { "NSE_INDEX:NIFTY": "2026-11-28T11:12:40Z",
                                            "NSE:INFY": "2026-11-20T04:01:13Z" } } },
    "drawings_omitted": 0,
    "preferences": { "timeframes": { "version": 1, "favorites": ["1m", "5m", "15m", "1h", "D"], "custom": [] } },
    "custom_ids": { "vwap_bands": "vwap_bands.js", "ema": "my_ema.js", "oi_feed": "oi_feed.js" },
    "modules": {
      "indicators": [ { "file": "vwap_bands.js", "sha256": "4f3c…64 hex…", "bytes": 4120 } ],
      "openscript": [ { "file": "rsi_div.oscript", "id": "openscript:rsi_div", "sha256": "b0e1…", "bytes": 2210 } ],
      "skipped": [ { "file": "huge.js", "reason": "too_large" },
                   { "file": "oi_feed.js", "reason": "contains_credential", "credential": "api_key" } ]
    }
  }
}
```

Readers ignore fields they do not know; a field is added within version 1
without a new version ([Versioning](#versioning-and-compatibility)).

`test/fixtures/chart_sync/` holds the PUT bodies this design fixes, normalised
by the library's own `parseWorkspacePayload` and `stripView` (see the plan);
both the server and the web tests read them, so the two sides agree on one
example.

Field rules:

- **`store_id`** is 16 random hex characters minted with the head row. A
  deleted, restored-to-empty or freshly installed database has a new one, so
  every client can tell the server's copy was replaced.
- **`revision`** starts at 1 with the first stored change and grows by exactly
  one with every stored change. A save that changes nothing (the same workspace
  apart from `activePaneId` in the same context, the same preferences and
  `custom_ids`, entries with the same content) stores nothing and keeps the
  revision. `0` with `workspace: null`, empty `drawings` and empty
  `preferences` means nothing has been saved yet.
- **`saved_at`, `drawings_changed`** are server time, UTC. `drawings_changed`
  is when the server last saw that entry's content change.
- **`workspace`** is what `/trading` shows: its grid, link settings and every
  pane, through `parseWorkspacePayload`, with each pane's `chart` passed through
  `stripView` on the web and `viewport` and `barSpacing` removed again by the
  server. Each pane's `chart.drawings` and `chart.alerts` are removed: drawings
  live in `drawings`, alerts are not synced.
- **`drawings[context][paneId][instrumentKey]`** is the library's drawings
  document for that instrument, in that pane, in that context, migrated to
  version 2 or 3. An empty document records that the trader cleared that
  instrument; it is served while it exists and pruned 30 days after it became
  empty. A device read carries only the panes in `workspace.panes`, of the
  on-screen context and of `grid`, within the budget the device asked for (see
  [`GET /chart-sync/api/state`](#get-chart-syncapistate)); `drawings_omitted`
  counts what the budget left out.
- **`preferences.timeframes`** is the library's timeframe document. No other
  preference is accepted in version 1.
- **`custom_ids`** maps every indicator id a custom module registered on the
  web, when it last saved, to the file that registered it (from the web's
  `learned` map), including an id that replaces a built-in. A device drops,
  with a reason, any study whose id is listed here unless it loaded that
  file's module itself, so an overridden `ema` is never computed by the
  built-in with the custom module's settings
  ([chart-sync-mobile.md](chart-sync-mobile.md#studies-the-phone-cannot-run)).
  It is what the web ran, stored with the setup, while `modules` is what is on
  disk now.
- **`modules`** is computed on each request from the files on disk (see
  [Modules for devices](#modules-for-devices)); it is not stored.

### From the web, to the phone

| Web (`/trading`) | Document | Phone widget (`oac-widget:chart:…`) |
|---|---|---|
| Layout preset and weights (`Trading.tsx:258, 806`, `gridSizes.ts:30`) | `workspace.layout` | Not used (one chart); a TV grid uses it |
| Link settings (`Trading.tsx:886`) | `workspace.sync` | Not used |
| `-symbol` | `panes[i].symbol`, `exchange` | `state.symbol`, `exchange`; the widget still opens on the instrument the trader tapped |
| `-interval`, `-ctype` | `panes[i].interval`, `chartType` | `state.interval`, `chartType`; an unknown chart type becomes candlestick |
| `-indicators` | `panes[i].chart.indicators` | `state.chart.indicators`, less any study the phone cannot run |
| `-chartsettings`, `-grid` | Applied to the engine, so present in `panes[i].chart` (settings blocks, grid, study panes) of a live capture; the flat map always in `panes[i].settings`, also for a pane built from stored preferences, whose `chart` holds only `version`, `grid` and `indicators` | `state.chart`, then `panes[i].settings` applied with the library's `applyChartSettings` (keys it does not know are ignored), so a pane the web could not capture still carries its chart settings |
| The `learned` map of custom modules (`customIndicators.ts:301`) | `custom_ids` | Studies from a module the phone did not load are dropped with a reason |
| The web chart's view (range, bar spacing, pinned price ranges) | Not synced (`stripView`) | The phone's own view |
| `-magnet`, `-magnet-mode`, `-stay` | `panes[i].magnet`, `stay` | `state.rail.magnet`, `stay` |
| `-vol`, `-comparisons` | `panes[i].volume`, `comparisons`, `comparisonMode` | Not shown |
| `-draw:<EX>:<SYM>` of the grid; a named workspace's maps | `drawings["grid" \| "ws:…" \| "draft"][paneId]["<EX>:<SYM>"]` | `drawings:<EX>:<SYM in capitals>` (the projection rule in [chart-sync-mobile.md](chart-sync-mobile.md#which-pane-and-which-drawings)) |
| `openalgo-chart-timeframes` | `preferences.timeframes` | `timeframes` |
| `-alerts`, `-product`, `-range`, `-transforms`, `-panes-folded`, one-click, panels, favourites, drafts | Not synced | Not touched |

### Limits

| What | Limit | Why |
|---|---|---|
| One request body | 1 MiB (1,048,576 bytes) on the server, refused with a JSON 413 before parsing; the web keeps every request at or under 768 KiB (786,432 bytes) | nginx's default on `install.sh` and `install-multi.sh` installs is 1 MiB, and updates do not change nginx |
| Entries in one request | 1,000 drawings entries (documents and `null`s); more is a JSON 413 `request_too_large`, and the web's split never builds more | Bounds the rows one request writes under the write lock: measured, 3,000 rows by ORM `merge` take 521 ms on an M-series Mac and stall the single eventlet worker; a Core executemany upsert of 1,000 takes about 18 ms |
| `workspace` | 512 KiB of canonical JSON, and the library's own limits (16 panes, 256 studies per pane, 100,000 nodes, depth 32) | Fits one request with the preferences; a larger one is skipped (`"workspace": "too_large"`), one of the wrong shape is skipped (`"invalid"`), and the drawings in the same body are still stored |
| `preferences` | 64 KiB, `timeframes` only | Larger or another shape: skipped (`too_large`, `invalid`), never refusing the request |
| `custom_ids` | 512 ids, each `^[A-Za-z0-9_.:-]{1,128}$`, each file the custom indicators' name rule (`^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\.js$`) | Otherwise skipped (`invalid`) |
| One drawings document | 512 KiB of canonical JSON | Fits one request and the phone's 1,000,000-byte value limit; a larger one is skipped (`too_large`), reported, and the rest of the save goes on |
| One request's tree | 250,000 nodes, walked iteratively; over it is a JSON 413 (split further). Depth 64 per part: a deeper workspace, preferences or entry is skipped (`invalid`); a parser `RecursionError` (only a crafted body reaches one) is a 400 | Bounds the walk on the single worker |
| Contexts | 16 per user, `grid` included | Reaching a 17th drops the context least recently seen other than `grid` and the one on screen; `grid` is never dropped |
| Pane ids per context | 16, each `^[A-Za-z0-9_-]{1,32}$` | The library's pane limit |
| Instruments per (context, pane) | 2,000 non-empty documents | The phone's record limit per area; over it, the oldest by `drawings_changed` is evicted |
| Stored drawings | 8 MiB of non-empty canonical JSON per user, counted with `SUM(bytes)` inside the save's transaction | Over it, the oldest non-empty documents by `drawings_changed` are evicted, never one in this body and never the current instrument of a pane on screen. When nothing else can be evicted, the entries of this body that do not fit are skipped (`over_budget`). A drawings budget never refuses a workspace save |
| Empty drawings documents | Not counted by any limit | Pruned 30 days after they became empty |
| A context not on screen | Pruned 90 days after it was last seen (on screen, or carrying entries in a save); a named workspace removed from the catalogue is deleted at its next save; **`grid` is never pruned** | Stops entries from every browser, origin and expired contract accumulating for ever, while the phone's per-instrument fallback stays |
| Instrument key | 1 to 200 characters of `encodeURIComponent` output, at most one colon separating exchange and symbol | The key is the library's; another key is skipped (`invalid`) |
| Drawings version | 2 or 3 (`versions.json`, pinned to the installed library) | Another version is skipped (`unsupported_version`), never refusing the request |
| Numbers | Finite JSON numbers; no NaN, no Infinity | Python's `json` would otherwise accept them; `JSON.stringify` never writes them, so only a crafted body is refused (400) |
| Strings | Any JSON string; stored with ASCII escapes (`ensure_ascii=True`) | A lone surrogate (an emoji cut in half in a drawing label) is valid JSON from the browser; stored escaped it hashes, stores and round-trips instead of failing every later save |

**What refuses a whole request (400) is the envelope only:** a body that is
not JSON or not an object, an unknown `mode`, a `writer`, `library`,
`store_id`, `base_revision` or `workspace_context` of the wrong form, a
`drawings`, `present` or `acked_at` that is not an object of objects, a
`delete_contexts` that is not a list of context names, `present` outside
`mirror`, `acked_at` outside `first_run`. Everything inside the envelope is
decided per part: the workspace, the preferences, `custom_ids` and every entry
is taken, kept or skipped with a reason, and the rest of the save goes on. The web runs the same
entry checks before it sends, so a skip is rare; when one happens the web
records it and does not send that entry again until its text changes.

### Secrets never reach the store

Applied by the server to the workspace, the preferences, `custom_ids` values
and every drawings document, at any depth, in the one iterative walk; the web's
`parseWorkspacePayload` applies the library's narrower list before sending.
Version 2 of the rule (`SCRUB_VERSION = 2`):

1. **Names.** A member is removed when its name, normalised as the library
   normalises (lower case, everything outside `[a-z0-9_]` dropped, underscores
   dropped), is in the library's list (`src/workspace/json.ts:22-27`), or
   **contains** `token`, `secret`, `password`, `passwd`, `passphrase`,
   `apikey`, `privatekey`, `credential` or `webhook`, or **equals** `pin`,
   `mpin`, `totp`, `otp`, `jwt` or `bearer`. So `botToken`, `apiToken`,
   `brokerApiKey`, `x-api-key`, `telegram_bot_token`, `apiKeyValue`,
   `webhookUrl`, `totp` and `pin` are removed. Checked against the 2,486
   property names in openalgo-charts 2.7.5's type declarations, the rule
   matches only `apiKey`, `clientToken`, `legClientTokens`, `token` and
   `tokens`, none of which is in a saved chart state, workspace or drawings
   document. The normaliser is memoised (`functools.lru_cache`, 4,096 names).
2. **Credentials, as values and as names.** Every credential the server holds
   for the account ([Credentials](#credentials-the-server-holds)) is searched
   for in every string value and every member name. A string that contains one
   becomes `""`; a member whose name contains one is removed.
3. **Counted, never logged.** The counts (`removed_private`,
   `removed_credentials`) are in the reply and logged once per save at WARNING,
   never a value or a name. The save still succeeds: a trader's sync must not
   stop over an input named `token` in an indicator's settings, which the phone
   then runs with that input's default.
4. **Versioned per row.** Every stored row records the rule version it was
   scrubbed with (`scrub_version`). A read that meets a row scrubbed with an
   older version scrubs it again with the current rule and the current
   credentials, writes it back in a short transaction of its own (the revision
   is unchanged; its hash changes, so the ETag does), and only then serves it,
   on the 304 path too. A rule change in a later release therefore reaches
   every stored row before a device sees it.
5. **Checked again on the way out.** Each assembled state reply is searched
   for every credential, raw and JSON-escaped (stored text is ASCII-escaped,
   so the match is exact), before it is compressed or sent. A hit scrubs every
   row of the reply again and reassembles it; a second hit answers 503 and logs
   once at ERROR, never the value.

### Credentials the server holds

`utils/chart_sync/credentials.py` reads, for the signed-in account, each time
it is asked (no cache, so a regenerated key counts at once):

| Kind | From |
|---|---|
| `api_key` | The account's API key (`api_keys`, decrypted) |
| `broker_key` | `BROKER_API_KEY`, `BROKER_API_SECRET`, `BROKER_API_KEY_MARKET`, `BROKER_API_SECRET_MARKET` from the environment and every row of `broker_keys` (decrypted, binding prefix removed) |
| `broker_token` | The account's `auth` row: the auth and feed tokens and the stored secret key (decrypted), and the four auxiliary fields as stored |
| `telegram` | The bot token in `bot_config` (decrypted with the Telegram module's own Fernet; a value saved before encryption is used as stored) |
| `alert_channel` | Every saved alert channel webhook address (`alert_channels`) |
| `server_secret` | `APP_KEY` and `API_KEY_PEPPER` from the environment |

Each value is split on `:::` (OpenAlgo's multi-part key convention) and every
part of at least 8 characters is a pattern; shorter parts cannot be told from
ordinary text and are not searched. **The reader fails closed.** The existing
readers return `None` for "no row", for a database error and for a value that
does not decrypt alike (`get_api_key_for_tradingview`,
`database/auth_db.py:1403-1412`; `decrypt_token` at `:791-831`; the broker key,
alert channel and Telegram readers likewise), so the reader does not use them:
it selects the ciphertext columns itself and decrypts with the same Fernet,
and raises `CredentialsUnavailable` for any database error and for any stored
value that does not decrypt. "No row" is simply no pattern. While credentials
cannot be read:

- a save answers **503** `reason: "check_unavailable"` and stores nothing (the
  web retries it with its capped backoff);
- a device's state read answers **503** `check_unavailable`, and so does a
  module download: nothing is served that could not be checked;
- one WARNING per hour says why, in a trader's words: "Chart sync is paused: a
  saved key or token could not be read. Generate the API key again or log in
  to the broker again."

A pepper or salt mismatch therefore pauses chart sync until the trader
re-enters the credential, instead of storing or serving the key unchecked.

### Versioning and compatibility

OpenAlgo updates through `update.sh` and `git pull` far more often than a
phone takes a new APK, so the server must keep serving the apps already
installed:

- **Additive within a version.** A field may be added to the envelope (or to
  the PUT reply, or to the summary) within version 1. Every reader ignores
  fields it does not know; the app's envelope schema is not strict about
  extra keys.
- **The reader chooses the version.** A device asks `GET
  /chart-sync/api/state?v=<highest it reads>`; the server answers the highest
  version it can write that is not above it, and states it in `version`. A
  request without `v` gets 1. A change that an older reader would misread is
  a new envelope version, written only to readers that ask for it, and the
  server keeps writing every older version that installed apps still ask for.
  A reply whose version the app does not know (only a broken server sends
  one) keeps what the app had ("Update the app to use your chart setup from
  OpenAlgo web").
- **The library's versions inside** are read by the library. The web is
  served by the same OpenAlgo, so its openalgo-charts is the server's pin
  (2.7.5 today), recorded in `writer.library`. Drawings documents of a later
  version are read leniently by the library on purpose
  (`src/draw/migrate.ts:36-40`), so they never block an older app. A chart
  state of a later version is refused by `restoreState`, so **before it
  resets anything** the app compares each pane's `chart.version` with its own
  `CHART_STATE_VERSION`, and the major of `writer.library` with its own
  library's: when the web's is newer, the app keeps its current chart setup
  untouched and says "Update the app to use your chart setup from OpenAlgo
  web" ([chart-sync-mobile.md](chart-sync-mobile.md#before-the-reset-can-this-app-read-it)).
  The app moves to 2.7.5 with this feature (mobile task M1).
- **The server's accepted versions are pinned to the library.**
  `test/fixtures/chart_sync/versions.json` lists the envelope, chart state,
  drawings, timeframes and scrub versions. A Python test pins the server's
  constants to it, and a Vitest test pins it to the installed
  openalgo-charts (`CHART_STATE_VERSION`, `DRAWING_STATE_VERSION`,
  `migrateDrawings`' output, `VERSION`), so an openalgo-charts bump that adds a
  drawings version fails CI until the server accepts it. The bump checklist in
  CLAUDE.md ("Bumping openalgo-charts") gains that file. Even unpinned, a
  version the server does not accept skips that entry (`unsupported_version`),
  never the request.

## Store and data model

Two tables in `db/openalgo.db`, `database/chart_sync_db.py` (engine from
`database.engine_factory.create_db_engine()`, NullPool, the module's
`db_session` registered in `utils/db_sessions` for the app teardown). The
tables are created at startup by `init_db()` in `app.py`'s `db_init_functions`
and by the migration ([Migration](#migration-and-backwards-compatibility)).

`chart_sync_state`, one row per user (the head):

| Column | Type | Notes |
|---|---|---|
| `username` | String(255), primary key | The session user or the token's `sub` |
| `store_id` | String(16), not null | Random hex, minted when the row is inserted |
| `revision` | Integer, not null | Compare-and-set on every stored change |
| `workspace` | Text, null | Canonical JSON (ASCII) of the workspace |
| `workspace_sha` | String(64), null | SHA-256 of the canonical JSON of `{"context": workspace_context, "workspace": <workspace without activePaneId>}`: the change fingerprint, so a context change alone is a change |
| `workspace_context` | String(24), null | `grid`, `ws:<16 hex>` or `draft`; taken from a body that carries it even when its workspace is skipped |
| `workspace_panes` | Text, null | `[{"id","instrument"}]` of the panes on screen, so a read chooses drawings without parsing the workspace |
| `preferences` | Text, null | Canonical JSON |
| `preferences_sha` | String(64), null | |
| `custom_ids` | Text, null | Canonical JSON of the web's id-to-file map |
| `custom_ids_sha` | String(64), null | |
| `scrub_version` | Integer, not null | The secrets rule `workspace`, `preferences` and `custom_ids` were scrubbed with |
| `contexts_seen` | Text, not null | `{context: ISO time last seen}`, at most 16 keys; a context is seen when it is on screen or a save carries entries for it |
| `contexts_pruned` | Text, not null | `{context: ISO time}` of contexts pruned or dropped in the last 90 days, at most 64, served in the summary so every browser learns of them |
| `drawings_bytes` | Integer, not null | A copy of `SUM(bytes)` over non-empty rows, written from that `SUM` at the end of every save; for diagnostics only, never used to decide |
| `writer_id` | String(32) | The browser that saved last (random id, see below) |
| `writer_library`, `writer_openalgo` | String(16) | |
| `saved_at`, `created_at` | DateTime (UTC) | |

`chart_sync_drawings`, one row per drawings document:

| Column | Type | Notes |
|---|---|---|
| `username`, `context`, `pane`, `instrument` | String(255), String(24), String(32), String(200) | Composite primary key |
| `document` | Text, not null | Canonical JSON (ASCII) of the `DrawingsDocument` |
| `sha256` | String(64), not null | Of `document` |
| `bytes` | Integer, not null | `len(document)` |
| `empty` | Boolean, not null | `drawings` is an empty list |
| `scrub_version` | Integer, not null | The secrets rule this document was scrubbed with |
| `changed_at` | DateTime (UTC), not null | When the content last changed (or, for an entry restored after a replacement, when the browser's copy had been acknowledged; see [Merge rules](#merge-rules)) |

Indexes `(username, changed_at)` for eviction and pruning and
`(username, empty, bytes)` so the in-transaction `SUM` reads the index only.
Nothing in either table is secret (private names and every credential are
removed before storage), so no column is Fernet-encrypted and pepper rotation
does not touch them.

### Merge rules

A save carries a `mode`. Every part is decided on its own, so a save never
needs anything stored except the head row and the rows it names. The body's
`workspace_context` is applied first: it is the context on screen for every
rule below, including the `delete_contexts` check.

- **`replace`** (every save after a browser's first run): a `workspace` in the
  body replaces the stored one, a `workspace_context` in the body replaces the
  stored context (also when the workspace beside it is skipped), a
  `preferences` or `custom_ids` in the body replaces the stored one; a field
  left out keeps what is stored. Each `drawings[context][pane][instrument]`
  entry replaces the stored entry; `null` deletes it; entries the body does not
  mention are kept. An entry whose hash changed gets `changed_at` now. Each
  context in `delete_contexts` is deleted whole, unless it is the context on
  screen after this body's context is applied.
- **`first_run`** (a browser's first upload, possibly in several requests, and
  its upload again after the server's copy was replaced): when nothing is
  stored yet (no workspace), the body is applied as in `replace`. When a setup
  is already stored, the stored workspace, context, preferences and
  `custom_ids` are kept (`"kept"`), an entry the server does not have is added,
  an entry with the same content counts as taken, and an entry the server holds
  with different content is kept as stored and **listed in the reply**
  (`kept`); a `null` is ignored. Opening a second browser therefore never
  changes what the phone shows; only a change the trader makes there does.
  - **After a replacement** (a restored backup, see
    [When it saves](#when-it-saves)), the browser adds `acked_at` for each entry
    whose text is still the one the old store had taken from it: the server time
    of that acknowledgement. Such an entry replaces a stored entry whose
    `changed_at` is older than its `acked_at`, and an entry added or replaced
    this way keeps `changed_at = acked_at`. Outside a restore, a stored entry
    older than this browser's acknowledgement can only be the content this
    browser sent, so the rule changes nothing; after a restore it puts back,
    per instrument, the newest copy any browser had acknowledged, in whatever
    order the browsers open.
- **`mirror`** ("Send this browser's charts to your devices", see
  [Making the server match one browser](#making-the-server-match-one-browser)):
  as `replace`, and for every `(context, pane)` listed in the body's `present`,
  stored entries whose instrument is not listed are deleted. A `(context, pane)`
  list is never split across requests.

The reply lists what happened to each part so the browser records only what
the server holds, and what the save removed so the browser does not believe
the server still has it:

```json
{ "status": "success", "data": {
    "store_id": "7f3a9c01b2d4e6f8", "revision": 42, "saved_at": "2026-11-28T11:12:40Z",
    "workspace": "taken", "preferences": "same", "custom_ids": "absent",
    "taken": [["grid", "p0", "NSE:INFY"]],
    "kept": [["grid", "p0", "NSE:SBIN"]],
    "skipped": [ { "context": "grid", "pane": "p1", "instrument": "NSE:TCS", "reason": "too_large" },
                 { "context": "grid", "pane": "p1", "instrument": "NSE:X", "reason": "unsupported_version" } ],
    "removed": [ { "context": "grid", "pane": "p3", "instrument": "NSE:OLD", "reason": "evicted" },
                 { "context": "ws:0c4e7d21a9b3f655", "reason": "pruned_context" } ],
    "removed_more": 0,
    "removed_private": 1, "removed_credentials": 0,
    "devices_reading": false } }
```

- `workspace`, `preferences` and `custom_ids` are each `taken`, `same` (equal
  to what is stored; for the workspace, apart from `activePaneId` in the same
  context), `kept` (first run onto an existing setup), `too_large`, `invalid`
  or `absent` (not in the body).
- An entry is in `taken`, `kept` or `skipped`; a skip's `reason` is
  `too_large`, `invalid` (a bad context, pane or instrument key, the wrong
  shape, deeper than 64), `unsupported_version` or `over_budget` (nothing left
  to evict).
- `removed` lists what this save deleted besides the body's own `null`s:
  `evicted` (over a budget), `pruned_empty` (an empty document past 30 days),
  `pruned_context` (not seen for 90 days), `dropped_context` (the 17th),
  `deleted_context` (`delete_contexts`) and `mirror` (absent from `present`);
  a whole context has no `pane` or `instrument`. At most 1,000 items, with
  `removed_more` counting the rest.
- `devices_reading` is whether any live device grant of this user holds
  `read:charts`: device sign-in's Connected devices list, trusted for 30
  seconds, then each listed device's live grant, so a sign-out counts at once
  and a device approved meanwhile shows within 30 seconds (task D3); the web
  shows nothing about chart sync while it is false.

### The write

One transaction per request, holding the write lock from its read to its
commit, so saves in one process queue instead of losing:

1. **Before the transaction**, with no lock: parse, walk, scrub and hash the
   body (at most 1 MiB and 1,000 entries), and read the credentials.
2. **`BEGIN IMMEDIATE`** on SQLite (the engine's `begin` event emits it, with
   the driver's own transaction handling off, the SQLAlchemy recipe for
   pysqlite); it waits for the lock through the cooperative retry of
   `database/__init__.py`, which yields to eventlet. On another dialect the
   head row is read `FOR UPDATE`. Taking the lock before reading also avoids a
   deferred transaction that read first and then cannot write
   (`SQLITE_BUSY_SNAPSHOT`), which the cooperative retry would spin on for its
   whole 15 s budget (`database/__init__.py:21-25, 82-100`).
3. **Read:** the head row without its text columns, and the stored `sha256`,
   `bytes`, `empty` and `changed_at` of each entry the body names, in one `IN`
   query per `(context, pane)`; when eviction or pruning may be due, the
   candidates' keys, `bytes` and `changed_at` (never their documents), and
   `SELECT COALESCE(SUM(bytes), 0) … WHERE username = ? AND NOT empty`.
4. **Decide** every part, the evictions and the prunes, from those rows. If
   nothing would change, roll back and answer with the current revision (and,
   at most once a day, record `contexts_seen` in its own short transaction that
   keeps the revision).
5. **Write:** the head's compare-and-set,
   `UPDATE chart_sync_state SET revision = revision + 1, … WHERE username = ? AND revision = ?`
   (an `INSERT` with a new `store_id` when there is no row; its
   `IntegrityError` is a lost race), kept as a guard although the lock already
   serialises one process; then the entries as **one Core executemany upsert**
   chosen by dialect (`sqlite.insert(…).on_conflict_do_update` or
   `postgresql.insert(…).on_conflict_do_update`), never an ORM `merge` per
   row; the deletes, evictions and prunes; `drawings_bytes` from a `SUM`
   taken after them; then the commit. A compare-and-set that changes no row
   rolls back and starts again from step 2, up to three times, then answers 409
   "The chart setup was saved from another window at the same moment. It will
   be saved again with your next change."
6. **Tables missing** (an install that skipped both the startup creation and
   the migration): the service answers 503 `reason: "unavailable"`, "Chart
   setup cannot be saved yet. Restart OpenAlgo to finish its update.", logged
   once per process at WARNING, never a 500 and never `logger.exception` on
   every retry.

A save therefore costs what its body costs (at most 1 MiB to parse, walk and
canonicalize: measured at 16 to 23 ms per 768 KiB to 1 MiB) plus one upsert
statement for at most 1,000 rows (about 18 ms), never the size of the store,
and the lock is held for the read, the decision and that statement.

### Several browsers

Each browser has a random writer id (`oa-chart-sync:<account>:writer`). The
server holds what was saved last: the phone shows the setup of the browser the
trader last changed a chart in, plus every instrument's drawings from any
browser that saved them, latest save per instrument and context.

**A browser sends only what changed in it.** It keeps, per account, a
*settled* fingerprint for the workspace, the preferences, `custom_ids` and
every entry: the fingerprint of this browser's own text the last time the
server answered for it, whatever the answer was (taken, kept, skipped, or a
pending change dropped because another browser saved since). A part is sent
only when this browser's text differs from its own settled fingerprint and a
trader change in this browser touched it
([What counts as a change](#what-counts-as-a-change)); it is never sent
because it differs from the server's copy. So:

- a browser's first run never replaces another browser's setup or drawings,
  and the entries it kept are not sent again until the trader changes them in
  that browser;
- an alert that fires, a history load or any other background write in a
  stale browser sends nothing;
- the only way to make the server match one browser wholesale is the explicit
  "Send this browser's charts to your devices" (`mirror`).

Web-to-web sync is an open point for the owner.

## Web write path

### What a save contains

`frontend/src/lib/trading/chartSync.ts` (pure, no network) builds the body from
what `/trading` already holds. Nothing it does can block or change the chart,
and it touches only what changed ([Cost on /trading](#cost-on-trading)).

1. **`workspace`** and **`workspace_context`**, built **per pane**, so one
   unavailable pane never blocks the rest:
   - the pane's live `captureWorkspacePane(id, { drawings: false })` when it
     succeeds (drawings come from storage, so the capture does not serialise
     them, `terminal.ts:5088-5092`);
   - otherwise this page's last good capture of that pane, when its symbol,
     interval and chart type are unchanged;
   - otherwise, for the preset grid, a pane built from its stored preferences
     (`paneFromPreferences`, the inverse of `createWorkspacePanePreferences`,
     reading `oa-trading-p<N>-symbol`, `interval`, `ctype`, `indicators`,
     `chartsettings`, `grid`, `vol`, `magnet`, `magnet-mode`, `stay`,
     `comparisons`), and for a named workspace, its catalogue snapshot's pane.
     Such a pane's `chart` holds only `version`, `grid` and `indicators`; its
     chart settings travel in `settings`, which the phone applies.
   Then the layout (the preset with its dragged weights, or the prepared grid's
   layout), the link settings and the selected pane, each pane's `chart` passed
   through the library's `stripView`, `chart.drawings` and `chart.alerts`
   removed, and `parseWorkspacePayload` over the result. The context is
   `workspaceContext(onDetachedMaps, activeWorkspaceId)`
   ([Contexts](#contexts)) and is always sent with the workspace.
2. **`drawings`**, read from storage, not from the capture:
   - context `grid`: `localStorage` keys matching
     `^oa-trading-(p\d{1,2})-draw:(.+)$`, whatever is on screen (the unscoped
     `-draw` and the `-draw-scoped` marker are not entries). The terminal writes
     each drawing change to its entry at once (`afterDrawChange`, `terminal.ts:3291`),
     so storage is current and needs no engine;
   - the on-screen named workspace or draft: each live terminal's own entries
     (`storedDrawingEntry(instrument)` for one, `storedDrawingEntries()` for a
     full read of its detached map); a pane whose terminal is gone is left
     out, and the server keeps its entries.
   **Every entry is checked before it is sent, with the server's rules:** the
   context, pane and instrument patterns, a 1.9.x array migrated with
   `migrateDrawings`, an object with a `drawings` list and a `version` in
   `versions.json`, depth at most 64 and at most 512 KiB. An entry that fails
   is not sent and is recorded locally as skipped, with its reason, until its
   text changes. An entry this browser had settled and no longer holds is sent
   as `null`.
3. **`preferences.timeframes`**: `chartTimeframePreferences()` in the library's
   format.
4. **`custom_ids`**: `customIndicatorIds()` from `customIndicators.ts`, the id
   to file map of the modules this page loaded (`learned`), or, before any has
   loaded, the stored manifest's entries for the files listed now.
5. **Only what changed in this browser.** A part is a candidate only when a
   change signal marked it dirty
   ([What counts as a change](#what-counts-as-a-change)); it is sent only when
   its fingerprint differs from this browser's settled fingerprint for it
   ([Several browsers](#several-browsers)). The workspace's fingerprint covers
   `{context, workspace without activePaneId}`, as the server's
   `workspace_sha` does. Nothing to send means no request. The server checks
   the same (`"same"`, entries with the same hash), so a misfire still stores
   nothing.
6. **Split to fit.** Requests of at most 768 KiB (UTF-8 length of the JSON)
   **and at most 1,000 entries**: the first carries the workspace, the
   context, the preferences and `custom_ids` with as many entries as fit, the
   next ones carry only entries, each chained on the revision the previous one
   returned. A `(context, pane)` list of `present` is never split. Each entry
   is sized once and each body is serialised once (`JSON.stringify` of a
   growing body per entry would be quadratic).

```json
{ "mode": "replace", "store_id": "7f3a9c01b2d4e6f8", "base_revision": 41,
  "writer": "q2Jx0bE1n9wYxk3a", "library": "2.7.5",
  "workspace_context": "grid", "workspace": { … },
  "preferences": { "timeframes": { … } },
  "custom_ids": { "vwap_bands": "vwap_bands.js" },
  "drawings": { "grid": { "p0": { "NSE:INFY": { … }, "NSE:SBIN": null } } },
  "delete_contexts": ["ws:0c4e7d21a9b3f655"] }
```

A first run after a replacement adds
`"acked_at": { "grid": { "p0": { "NSE:INFY": "2026-11-20T04:01:13Z" } } }`
([Merge rules](#merge-rules)). `store_id` and `base_revision` are what this
browser last acknowledged; the server does not refuse on them (every part is
merged on its own) and logs a mismatch at INFO for diagnosis.

### What counts as a change

The terminal's change callback carries what changed
(`onWorkspaceChange(change)`, forwarded by `ChartPane` as
`onSetupChange(paneId, change)`):

| Signal | Marks dirty |
|---|---|
| `stored` from `lsSet`, key `draw:<instrument>` | That entry, in the pane's context |
| `stored`, key `symbol`, `interval`, `ctype`, `indicators`, `chartsettings`, `grid`, `vol`, `magnet`, `magnet-mode`, `stay` or `comparisons` | The workspace |
| `stored`, any other key (`alerts`, `range`, `transforms`, `panes-folded`, the scope marker; `product` never signals) | Nothing |
| `layout`: a study pane moved or folded, undo (`terminal.ts:4071, 4128, 4137`) | The workspace |
| `loaded`: a history load (`terminal.ts:6967`) | Nothing. It rebuilds what is already dirty, so a pane that could not be captured before now can |
| `noteWorkspaceChanged()` in `Trading.tsx`: grid weights `:941`, layout preset `:1124, 1145`, explicit save `:1217`, link toggles `:1381` | The workspace |
| `chartTimeframePreferences().subscribe` | The preferences |
| The context on screen changes (a workspace opened, saved as, removed) | The workspace; the new context's entries are read once and each one this browser never settled in that context is dirty |
| A workspace removed from the catalogue (`onRemoved`) | Its context is queued in `delete_contexts` |
| A custom module finishes loading | `custom_ids`, which rides with the next save and never sends one by itself (a first run includes it) |
| Pointer-up, wheel and key-up over a chart (`ChartPane.tsx:1077-1085`) | Never: those keep calling `onWorkspaceChange` for named-workspace autosave only |

A pan, a zoom, a click, a focus change, an alert that fires and a history load
therefore never send anything by themselves. A study pane's height dragged
inside one chart is saved with that chart's next configuration change.

### Cost on /trading

A trader with no device must not get a slower chart, so the save path is
bounded by what changed:

- **Dirty parts only.** A change reads, parses and fingerprints only the
  entries it marked; the workspace is captured only when it is dirty, without
  drawings.
- **A per-key cache in memory** of `(text, fingerprint)`; a text equal (`===`)
  to the cached one is not hashed again.
- **FNV-1a 64 without `BigInt`:** over the UTF-8 bytes, kept as two 32-bit
  halves with `Math.imul` (measured over 3 to 4 MiB in Node 26 on an M-series
  Mac: 55 to 82 ms with `BigInt`, about 7 to 8 ms with 32-bit arithmetic).
  Test vectors: `""` gives `cbf29ce484222325`, `"a"` gives `af63dc4c8601ec8c`,
  `"foobar"` gives `85944171f73967e8`.
- **A full scan only for a first run** (and when `:pending` says `all`), in
  `requestIdleCallback` chunks of at most 8 ms (`setTimeout` where it is
  missing).
- **Guards:** a Vitest test with 3 MiB stored and one entry changed asserts
  that exactly one entry is parsed and one fingerprint computed, and that the
  build finishes under a ceiling (100 ms) that catches a quadratic split; a
  benchmark file (`chartSync.bench.ts`, outside `vitest run`) records the
  16 ms frame target on a reference machine.

### Where the bookkeeping lives

`localStorage` holds only three small keys per account: `:writer` (16
characters), `:ack` (`{store_id, revision}`, or `{replaced: true}` from the
moment the server's copy is found replaced until the first run over the new
copy is acknowledged) and `:pending` (at most 8 KiB:
`{store_id, revision, keys}`, or `keys: "all"` when the list would not fit). The
settled fingerprints and the local skip records live in IndexedDB (database
`oa-chart-sync`, store `accounts`, one record per account), which has its own
quota. Chart sync therefore never takes the `localStorage` space the
terminal's own `-draw:` writes need: near the quota those fail with "Chart
preferences could not be saved. Changes remain in this view."
(`terminal.ts:1622-1628`) and the drawing is gone after a reload. A chart sync
write that fails (quota, private mode) is dropped silently; without IndexedDB
the settled map lives in memory for the page's life. Chart sync never deletes a
terminal key to make room. A test fills `localStorage` to its quota and proves
the terminal still saves a drawing with chart sync running.

### When it saves

`frontend/src/hooks/useChartSync.ts` returns `{ changed(signal), mirror(),
devicesReading }`.

- **Debounced:** 2 s after the last signal, at most one save in flight, a
  signal during a save schedules one more. Market data never starts a timer.
- **Only from the tab the trader is using:** a `replace` is sent only while the
  page is visible and after a pointer or key input on it since it loaded. A
  stale tab left open since yesterday cannot overwrite today's setup by
  itself. A `replace` held back only by the input gate is sent on the first
  input.
- **Capture refusals are not failures.** A pane that cannot be captured falls
  back as above; nothing waits for every pane.
- **At load,** once `:ack` exists, one `GET /chart-sync/api/summary`:
  - a `store_id` other than the acknowledged one, or a revision below it,
    means the server's copy was replaced (a database restored from a backup, a
    reinstall, a fresh volume): `:ack` becomes `{replaced: true}` and the
    first run runs again, with `acked_at` for every entry whose text is still
    the one the old store took (see [First-run upload](#first-run-upload));
  - `pruned_contexts`: the settled entries of those contexts are forgotten,
    so they go up again when that context is next on screen;
  - `:pending` (an unsent change at the last close, with the `{store_id,
    revision}` this browser had acknowledged): when the server's are still
    those, the pending parts are sent without waiting for input; when another
    browser has saved since, the pending change is dropped, because the other
    browser's later change wins, and the dropped parts' current fingerprints
    become settled, so a later unrelated save does not carry them.
- **At close:** an unsent change writes `:pending`, also during a first run
  over a replaced copy (with no `store_id` or revision): the next load runs
  that first run again, which reads the grid and the context on screen
  itself, and keeps the rest (another context's change, a removed workspace).

### First-run upload

The first time `/trading` opens in a browser after the upgrade (no
`oa-chart-sync:<account>:ack`), and whenever the server's copy was replaced, the
hook builds the body as soon as the page has mounted its panes (every pane
falls back as above, so nothing waits for history), reading every `grid` entry
in `localStorage` and every entry of the context on screen in idle chunks, and
sends `mode: "first_run"`, split as above, without waiting for input. `:ack`
(`{store_id, revision}`) is written after the last request; a first run cut
short by a closed tab runs again in full next time (over a replaced copy, as
one: `:ack` holds `{replaced: true}` until the last request is answered, so it
still sends `acked_at`), and the server counts entries it already holds as
taken. Every part of a first run becomes settled
whatever the answer (taken, kept or skipped), so what the server kept from
another browser is never sent by this one until the trader changes it here.
Nothing is lost: when the server is empty, this browser's setup becomes the
setup; when another browser already saved, only what the server lacks is
added and the rest is listed as kept. Drawings of a named workspace that is not
on screen go up when it next opens.

Over a replaced copy, the first run also marks the settled entries of every
other context (`rerun` in the settled map, which outlives the page): the new
copy holds nothing of them, and opening such a context would otherwise send
only entries never settled. When that context is next on screen, its marked
entries go up as this first run would have sent them, `first_run` with
`acked_at` for those still as the old store took them, without waiting for
input; any answer for an entry settles it without the mark. A change the
trader made there that was waiting or pending when the copy was found
replaced is kept, and goes as `replace` when that context is on screen, as
any trader change does. A change to the grid or the context on screen at that
moment is read again by the first run itself.

### Making the server match one browser

A trader whose devices show drawings this browser no longer has (from another
browser, another address of the same server, or an old contract) can send this
browser's charts as they are: the layout menu's "Send this browser's charts to
your devices" runs a `mirror` save of the `grid` context and the context on
screen, with the complete key list of each pane in `present`. The entry is
shown only while `devices_reading` is true, so a trader without a device sees
no new menu entry.

### Failures

- **While `devices_reading` is false, nothing about chart sync is shown in
  `/trading`.** Failures are kept in the page's own diagnostics
  (`console.debug`), never toasted. Every promise is caught: nothing reaches the
  page's unhandled-rejection reporter (`utils/errorReporter.ts:207-209`), which
  posts to the server.
- **A 413 of any kind** (nginx's HTML page, or the server's JSON
  `request_too_large`) means "split further": the hook halves its targets (768,
  384, 192 KiB; 1,000, 500, 250 entries) and sends again; a single entry
  refused at the floor is recorded as skipped locally until its text changes.
- **A 400 is final for that body.** Every part in it becomes settled as refused
  and is not sent again until its text changes; the response is logged once to
  the console. The exception is `reason: "csrf"` (an expired form token, which
  the blueprint reports as such): the hook fetches a fresh token with
  `fetchCSRFToken()` and resends once.
- **409** retries at once, up to three times, then as below. **429** waits a
  minute. **503** (`check_unavailable`, `unavailable`), any other 5xx and a
  network failure retry after 5 s, 15 s, 60 s and 5 minutes, then stop until
  the next change or page load. **401** stops until the next page load (the
  page's own session handling shows the sign-in).
- **What the reply says was removed** updates the settled map: `evicted` is
  recorded as skipped `over_budget` with its fingerprint (sent again only when
  its text changes, so never in a loop); `pruned_empty` stays settled (an
  emptied entry is not sent again); `pruned_context`, `dropped_context`,
  `deleted_context` and `mirror` forget those entries, so they go up again if
  this browser still holds them when they are next on screen.
- With `devices_reading` true: when saves have failed for two minutes, one
  toast per page, "Chart setup could not be saved for your devices. This chart
  is unchanged."; a skipped entry, once per instrument and page, "Drawings on
  INFY are too many to share with your devices. They stay on this chart."; a
  workspace over its limit, once per page, "This chart layout has too many
  studies to share with your devices."; a removed credential, once per page, "A
  setting on this chart holds one of your saved keys or tokens. It was not
  shared with your devices."
- The web's own chart never waits for the server: `localStorage` stays its
  working store.

## Device read API

### Endpoints

Blueprint `chart_sync_bp`, prefix `/chart-sync`, outside `/api/v1` (the device
token reaches it through the device-auth guard, not the `/api/v1` gate):

| Method | Path | Who | Purpose | Built in |
|---|---|---|---|---|
| PUT | `/chart-sync/api/state` | Session, CSRF token | The web's save | Track server-store |
| GET | `/chart-sync/api/summary` | Session | `{store_id, revision, saved_at, writer_id, devices_reading, pruned_contexts}` for the web's own bookkeeping | Track server-store |
| GET | `/chart-sync/api/state?v=1&budget=…` | Session, or device with `read:charts` | The document and module manifest, with an ETag | Task D1 |
| GET | `/chart-sync/api/modules/<sha256>` | Session, or device with `read:charts` | One module's bytes by content hash | Task D1 |
| GET | `/chart-sync/api/instrument` | Device with `read:charts` only | Instrument facts an OpenScript study needs, from `get_instrument_facts` | Task D2 |

- The read views use `@session_or_device("read:charts")` and
  `current_username()` from `utils/device_auth/guard.py` (device-auth "Token auth
  outside `/api/v1`"); the instrument view takes the guard's token check alone
  (`authenticate_device_request("read:charts")`). Their reply logic is plain
  functions (`state_reply`, `module_reply`, `checked_reply`, each taking the
  credentials as an argument); each route reads the credentials first and
  answers 503 `check_unavailable` when it cannot.
- **PUT and summary ignore `Authorization`.** They keep `@check_session_validity`
  and the global CSRF protection, which already gate them; a header added by a
  reverse proxy (oauth2-proxy with `pass-authorization-header`, for example) is
  neither read nor refused, so such an install keeps saving, as device-auth's
  `/api/v1` rule keeps that proxy on today's path. A device token without the
  session cookie and CSRF token is refused by those checks like any request.
- **`/openscript/instrument` is unchanged** (`@check_session_validity`). A
  device reads instrument facts from the device-only
  `/chart-sync/api/instrument`, which calls the same
  `services/openscript_instrument_service.get_instrument_facts`. Moving the web
  route to `session_or_device` would decide a proxied web request's Bearer
  header by the token alone, turn the web's call into a 401 and count the
  header against the trader's own address.
- `write:charts` stays reserved.

### `GET /chart-sync/api/state`

- **The version.** `?v=<n>`: the highest envelope version the reader knows;
  the reply is the highest version the server writes that is not above it (1
  today; 1 when `v` is absent; a 400 when `v` is not a positive integer). The
  version is part of the ETag.
- **Credentials first.** The route reads the account's credentials; when it
  cannot, it answers 503 `check_unavailable` and serves nothing. Rows scrubbed
  under an older `scrub_version` are scrubbed again before they are chosen, and
  the assembled reply is searched for every credential before it is sent
  ([Secrets](#secrets-never-reach-the-store)).
- **The view.** `?budget=<bytes>` (0 to 8,388,608; default 1,200,000, the
  phone's) bounds the drawings in the reply. The server takes the panes of
  `workspace.panes` (from `workspace_panes`, without parsing the workspace) and,
  in this order, until the budget is spent: the on-screen context's entry for
  each pane's current instrument; the `grid` entry for the same, when the
  on-screen context is not `grid`; then every other entry of those panes in the
  on-screen context and in `grid`, newest `changed_at` first. An entry larger
  than what is left is passed over. Panes not on screen and other contexts are
  never sent. `drawings_omitted` counts what was left out.
- **ETag** `"cs1-<32 hex>"`: the first 32 hex characters of the SHA-256 of the
  envelope version, the `store_id`, the revision, `workspace_sha`,
  `preferences_sha`, `custom_ids_sha`, `workspace_context`, the budget, the
  manifest digest, and each chosen entry's key, hash and `changed_at`. It names the exact content of the reply, so a
  restored database whose revision climbs back to a number a phone holds still
  produces a different ETag. Editing an indicator file changes it without a
  web save.
- **`If-None-Match`** is read as RFC 9110 says for GET: a list of entity tags
  compared weakly, `*` matching any current state. A match answers `304` with
  the ETag and no body, after reading the head row's hashes, the chosen entries'
  keys, hashes and sizes, and the manifest; no `workspace`, `preferences` or
  `document` column is read.
- **Otherwise `200`.** The stored canonical texts are joined into the reply as
  text, never parsed and re-serialized.
- **Compression.** With `gzip` in `Accept-Encoding` and a body of 1 KiB or
  more, the reply is gzip-compressed (level 5) once per ETag and kept in a
  `LockedTTLCache` (8 replies, 10 minutes), with `Content-Encoding: gzip`. No
  install outside Docker compresses JSON, and the phone may be on mobile data.
- Headers: `Cache-Control: private, no-cache`,
  `Vary: Authorization, Cookie, Accept-Encoding`, `X-Content-Type-Options: nosniff`.
- Nothing saved yet: `200` with revision 0, `store_id: null`,
  `workspace: null` and the manifest, so a phone can still load the trader's
  indicators.

### Errors in the API's shape

The app-wide handlers are built for browsers: an unknown path under
`/chart-sync/api/` would get the React shell (`app.py:658` lists only `/api/`,
`/flow/api/`, `/flow/webhook/`), a 500 redirects to `/error` (`:666-675`) and a
429 to `/rate-limited` (`:677-698`). So:

- `chart_sync_bp` has error handlers for 400, 404, 405, 413, 429, 500 and 503
  that answer `{"status": "error", "message": <sentence>}` (the pattern of
  `blueprints/flow.py:1001`), the 500 one after `logger.exception`. Flask looks
  up a blueprint's handler for a status before the app's
  (`_find_error_handler`), so the blueprint's 400 handler would otherwise catch
  `flask_wtf.csrf.CSRFError` ahead of `app.py`'s `csrf_error`
  (`app.py:587-613`, which answers JSON only for paths under `/api`): the
  handler answers a `CSRFError` with `reason: "csrf"` and "Your session's form
  token expired. The chart setup will be saved again in a moment.", which the
  web resends once with a fresh token; every other 400 carries
  `reason: "malformed"`.
- `app.py`'s JSON namespaces gain `/chart-sync/api/`, so a routing 404 there is
  JSON too.
- Views return JSON 404s themselves (an unknown or stale module hash) and never
  call `abort()`, so a device's 404 never reaches the app's 404 handler and is
  never counted by `Error404Tracker` (whose auto-ban is off by default,
  `database/settings_db.py:62-64`, but permanent when a trader turns it on).

Refusals, all in the API's shape with the device-auth OAuth fields on the token
path:

| Case | Status | Sentence |
|---|---|---|
| Token without `read:charts` | 403 `insufficient_scope`, `scope="read:charts"` | "This device was not allowed to read charts. Sign it out and sign it in again with Charts ticked." |
| Device sign-in off, bad or revoked token | 401 | The guard's own sentences (device-auth) |
| No session, no token | 401 `{"error": "session_expired"}` | As every session JSON route (`utils/session.py:446-485`) |
| Request over 1 MiB, over 1,000 entries or over 250,000 nodes | 413 `reason: "request_too_large"` | "This change is too large to save at once. It will be saved in parts." |
| Malformed envelope (not entries inside it, which are skipped) | 400 `reason: "malformed"` | "The chart setup could not be read. Reload the page and try again." |
| Expired CSRF token | 400 `reason: "csrf"` | "Your session's form token expired. The chart setup will be saved again in a moment." |
| Rate limit | 429 | "Too many chart setup requests. Try again in a minute." |
| Credentials could not be read | 503 `reason: "check_unavailable"` | "Chart sync is paused: a saved key or token could not be read. Generate the API key again or log in to the broker again." |
| Tables missing | 503 `reason: "unavailable"` | "Chart setup cannot be saved yet. Restart OpenAlgo to finish its update." |
| Anything unexpected | 500 | "The chart setup could not be saved or read. Try again in a minute." |

### Scopes and discovery

- `read:charts` becomes grantable (`utils/device_auth/scopes.py`: `grantable=True`,
  `default_ticked=True`) and joins the default scopes of `openalgo-mobile` and
  `openalgo-tv` (`utils/device_auth/clients.py`). The approval page shows the
  "Charts" checkbox from the catalogue with no page change. A device approved
  without it must sign in again to get it (refresh never widens).
- Discovery (`/.well-known/openalgo-device`) lists `read:charts` in
  `scopes_supported`, keeps `write:charts` in `scopes_reserved`, and adds:

```json
"chart_sync": {
  "version": 1,
  "state_endpoint": "https://demo.openalgo.in/chart-sync/api/state",
  "module_endpoint": "https://demo.openalgo.in/chart-sync/api/modules/",
  "instrument_endpoint": "https://demo.openalgo.in/chart-sync/api/instrument"
}
```

  built from the address the device used, like every other discovery URL. The
  app never builds these paths itself.

### Rate limits

Flask-Limiter with keys from device-auth: the session user, or the grant id for
a token. `GET state` 60 per minute; `PUT state` 60 per minute; `GET summary` 30
per minute; `GET modules` 300 per minute (a first sync of 64 modules fits);
`GET instrument` 120 per minute.

## Modules for devices

### Manifest

`services/chart_sync_modules.py` lists `strategies/indicators/` with the
existing name rule (`blueprints/custom_indicators.py:39`, copied and pinned
equal by a test) and `strategies/openscript/*.oscript` with OpenScript's
(`services/openscript_store.py:44`). Per file: name, SHA-256 of its bytes, size.
The hash is cached in a `LockedTTLCache` keyed by `(name, size, mtime_ns,
ctime_ns)`, so a listing re-hashes only what changed. OpenScript entries carry
the indicator id the chart registers, `openscript:<stem>`. Programs
(`.oscript.program.json`) are not listed: the web compiles from source and so
does the phone, with the same compiler version.

Limits: 64 indicator files and 64 OpenScript files, by name; 256 KiB per file
(OpenScript's own source limit); 4 MiB in all. A file past a limit is listed in
`skipped` with `too_large` or `too_many`, so the app can say why an indicator is
missing. A symbolic link, or a path that resolves outside its folder, is
skipped (`outside_folder`); `send_from_directory` on the web routes follows
links inside the folder, the device route does not.

**What a device gets in OpenAlgo 2.0.3.7 (app 0.2.0): no custom JavaScript
indicator** (owner decision, open point 1). The web session's state reply
carries the listing as above. A device's carries it with `indicators: []`, and
each indicator the listing would offer moved to `skipped` as `{"file",
"reason": "not_on_devices"}` beside the listing's own skips (which keep their
reasons), sorted by file; OpenScript entries are unchanged
(`chart_sync_service.device_manifest`). Its digest, part of the ETag, is the
SHA-256 of that manifest's canonical JSON, so editing an indicator file does
not change a device's ETag. `custom_ids` is sent as stored, so the phone drops
each study a custom module registered and says it is not supported on this
phone yet. `GET /chart-sync/api/modules/<sha256>` answers a device naming an
indicator's hash with a JSON 404, `reason: "not_on_devices"`, and never its
bytes; OpenScript sources are served. Devices get custom indicators once the
worker loader ships ([Indicator code on a device](#indicator-code-on-a-device)).

### A module never carries a credential to a device

Every file's bytes are checked for every credential the server holds for the
account ([Credentials](#credentials-the-server-holds)), which the caller reads
and passes in as `(kind, value)` pairs; the modules service reads no
credential itself. A file that contains one is listed in `skipped` with
`contains_credential` and the kind (`{"file", "reason": "contains_credential",
"credential": "api_key"}`) and never served, and the web says so in the custom
indicators section of its docs. The result is cached by `(file sha256,
fingerprint of the credential set)` (the first 16 hex of the SHA-256 of the
sorted values) in a `LockedTTLCache`, so a regenerated key or a new broker
token is checked again and an unchanged file is not. OpenScript sources are
checked the same way. When the caller cannot read the credentials, it does not
ask for a manifest at all: the state read and the module download answer 503
`check_unavailable` ([Credentials](#credentials-the-server-holds)). The check
is a substring match: a key split or encoded in the source is not found, which
`docs/custom-indicators.md` states plainly ("never write your API key or any
token into an indicator: devices that read charts get its bytes").

### `GET /chart-sync/api/modules/<sha256>`

- The path is exactly 64 lower-case hex characters, else a JSON 404.
- The route reads the credentials first (503 `check_unavailable` when it
  cannot). The server finds the current manifest entry with that hash, reads
  the file once, hashes what it read, checks those bytes for the credentials
  again, and serves it only if the hash still matches and no credential is in
  it. A file
  edited between the listing and the fetch is a JSON 404 "This indicator
  changed on OpenAlgo. Open the chart again to fetch it." The app then fetches
  the state again on its next open.
- `Content-Type: text/javascript; charset=utf-8` for an indicator,
  `text/plain; charset=utf-8` for OpenScript; `X-Content-Type-Options: nosniff`;
  `Cache-Control: private, max-age=31536000, immutable`; ETag `"<sha256>"`.
- Why a new hash-addressed route rather than `/custom-indicators/<file>` with
  the device decorator (which device-auth anticipated): the manifest and the
  bytes can never disagree, the app verifies what it got against the name it
  asked for, a hash never needs revalidating, and the web routes stay exactly
  as they are.

### Instrument facts

A study reads its instrument's exchange, time zone, tick, lot size and session
from `services/openscript_instrument_service.get_instrument_facts`
(`:295-320`). The web keeps `/openscript/instrument`; devices use
`/chart-sync/api/instrument` (task D2), which reads the master contract and
the market calendar, never the broker session. The phone's native gateway
forwards the chart page's request with the token.

## Watchlists for devices

**OpenAlgo 2.0.3.9.** OpenAlgo TV shows the trader's OpenAlgo web
watchlists (the `/trading` watchlist panel's lists, `database/watchlist_db.py`),
read only, next to the chart setup it already reads. Until this release
`/watchlist/api/*` took the web session only. One route is added for devices;
nothing else under `/watchlist/api/` changes.

### Route and auth

`GET /watchlist/api/device/lists`, on its own blueprint `watchlist_device_bp`
in `blueprints/watchlist.py`.

- **A device token with `read:charts` and nothing else.** The view takes
  `@device_only("read:charts")` from `utils/device_auth/guard.py`, the guard
  that `/chart-sync/api/instrument` uses (it was chart sync's private
  `_device_only`, moved unchanged so both share one). The account is the
  token's subject; the session is never read.
- **Refusals are chart sync's.** No Bearer header is a 401 `invalid_request`
  whatever session cookie or API key comes with it; a token without Charts is
  a 403 `insufficient_scope` with `scope="read:charts"` and "This device was
  not allowed to read charts. Sign it out and sign it in again with Charts
  ticked."; a Remote MCP token, an expired or signed-out device, and device
  sign-in turned off are the guard's own 401s. A refusal of a genuine token is
  audited as `api.refused` with this path.
- **The web's routes stay session only.** Every view on `watchlist_bp` keeps
  `@check_session_validity` alone, so a device token reaches none of them: on
  `GET /watchlist/api/lists` it gets the session's 401 `session_expired`, as
  any request without a session does. A test sends a token holding every scope
  to each of the eight web routes and pins their decorators.
- **Its own blueprint** so that its JSON 429 and 500 (a device must never be
  redirected to `/rate-limited` or `/error`, which `app.py` does for a browser)
  leave the web routes' error handling as it was.
- **Rate limit:** 60 per minute per device (its grant), the rate and the key
  of `GET /chart-sync/api/state`; the 61st is a JSON 429 with `reason:
  "rate_limited"`, "Too many watchlist requests. Try again in a minute." and
  `Retry-After: 60`.

### Reply

```json
{
  "version": 1,
  "lists": [
    {"id": 7, "name": "Banks", "items": [
      {"symbol": "HDFCBANK", "exchange": "NSE"},
      {"symbol": "BANKNIFTY", "exchange": "NSE_INDEX"}
    ]},
    {"id": 3, "name": "Nifty 50", "items": []}
  ]
}
```

- The account's lists in their display order (`position`, then `id`), each
  with its instruments in their order (`position`, then `id`), from
  `watchlist_db.device_watchlists`: one query, so a change made while it runs
  is either all in or all out. Another account's lists never appear.
- Bounded by the store's limits, 50 lists and 250 instruments a list, even if
  rows beyond them were ever written. An account with no lists gets
  `"lists": []`.
- **A failed read is never an empty account.** `get_watchlists` answers `[]`
  when the database fails, which a TV would show as "no watchlists";
  `device_watchlists` raises instead, and the route answers a JSON 500, "Your
  watchlists could not be read. Try again in a minute.", logged with
  `logger.exception`.
- **ETag** `"wl1-<32 hex>"`: strong, the first 32 hex characters of the
  SHA-256 of the exact reply bytes, so any change to a list, its name, its
  instruments or their order changes it, and another account's change does
  not. `If-None-Match` is compared as chart sync compares it (weakly, a list
  of tags, `*` matching): a match is a 304 with the ETag and no body.
- Headers: chart sync's read headers, `Cache-Control: private, no-cache`,
  `Vary: Authorization, Cookie, Accept-Encoding`,
  `X-Content-Type-Options: nosniff` (pinned equal by a test).
- Unlike the chart setup, the reply is not searched for the server's
  credentials: it holds list names the trader typed and symbol and exchange
  codes, and no setting where a key is kept.

### Discovery

`/.well-known/openalgo-device` carries, beside `chart_sync` and built from the
same device-facing base:

```json
"watchlists": {
  "version": 1,
  "lists_endpoint": "https://demo.openalgo.in/watchlist/api/device/lists"
}
```

The block is how an app knows the server has the route. A server older than
2.0.3.9 has no block, and the TV then shows its default list ("Update OpenAlgo
to 2.0.3.9 to see your web watchlists"); it never probes the path, which an
older server answers with a 404 that counts toward the address's 404 tracker.

### Why `read:charts`

The watchlists are part of the web workspace a device mirrors with the chart
setup, read on the same app open, and the TV already holds Charts. A new scope
would add a checkbox for reading the trader's own lists of symbols, and every
device signed in today would have to sign in again to get it (a refresh never
widens a grant). So Charts covers them, and its description in
`utils/device_auth/scopes.py`, which the approval page and Connected devices
show, now names them: "Reading your chart layouts, indicators and their
settings, drawings, OpenScript studies and watchlists. Custom JavaScript
indicators stay on the web." That holds for the phone too: a phone with Charts
may read the lists, whether or not its app does yet. No device writes a list;
`write:charts` stays reserved.

## Security

### Who can do what

| Caller | Read setup and modules | Save setup |
|---|---|---|
| Web session | Yes | Yes, with the CSRF token |
| Device token with `read:charts` | Yes | No |
| Device token without it | No (403) | No |
| Remote MCP access token | No (401: not a device token) | No |
| API key | No: chart sync follows the device decision; the API-key app path is unchanged | No |
| Nobody | No | No |

### What never reaches the store or a device

- Private field names: the library's list, removed on the web, and the
  server's wider rule, removed again at any depth
  ([Secrets](#secrets-never-reach-the-store)).
- Every credential the server holds for the account, as any string value or
  member name of a save, in any stored row (scrubbed again when the rule
  changes), in any state reply (searched before it is sent) and in any
  module's bytes. When the credentials cannot be read, nothing is stored or
  served.
- Alerts (removed from every pane's chart), one-click, the order product,
  panels, drafts, the web chart's view: never in the body.
- Module bytes: never stored; the manifest is computed from the folders.

The setup is private to the trader (it shows what they watch and where they
draw), not a credential. It is served only to the session and to devices with
`read:charts`, never cached by a shared cache (`private`), and every device
that can read it is on the Connected devices page.

### Indicator code on a device

A custom indicator is the trader's own JavaScript from their own server. On the
web it already runs with the full session (CLAUDE.md: "They are not
sandboxed"). On the phone it must reach less than on the web, and the chart's
WebView page cannot promise that by itself:

- `@expo/dom-webview` lets page code navigate the WebView to any site, which
  keeps the native bridge and has no policy (no `shouldOverrideUrlLoading` on
  Android, `DomWebView.kt:193-224`; no `decidePolicyFor` and user scripts with
  `forMainFrameOnly: false` on iOS, `DomWebView.swift:366-385`; the page's link
  guard sees only clicks, `src/dom/web/links.ts:34`);
- `RTCPeerConnection` is outside the page's policy, and removing it from the
  page's window does not hold: an `<iframe>` with no `src` (its initial
  `about:blank`) or with `srcdoc` is not fetched, so `frame-src 'none'` does not
  stop it, and it brings a fresh realm with its own `RTCPeerConnection`, which
  `window[0]` reaches even if `contentWindow` is patched;
- code in the page's realm can press the chart's own buttons, and the page
  cannot tell its own code from the indicator's.

**Decision: indicator code never runs in the chart page's realm.** Each module
runs in a dedicated `Worker` made from a `blob:` URL of its verified bytes. A
`blob:` worker inherits the page's policy, so `connect-src 'none'` and
`script-src 'self' blob:` hold inside it; a worker has no DOM, no frames, no
navigation, no `RTCPeerConnection` and no access to the page's objects. The
page registers each indicator the module declares as an asynchronous study
through the library's own contract for studies whose values come from outside
the bars' calculation (`createTier2Indicator`, exported from
`openalgo-charts/indicators`, `src/indicators/external.ts`): the
descriptor's declarative parts (id, name, inputs, plots, levels, panes) are
posted by the worker when the module calls `registerIndicator`, and each
calculation posts the bars and settings to the worker and receives the values.
A module that needs anything a worker does not have (the DOM, the chart
object, a drawing or render hook) is dropped with a reason. The details and
the device test are in
[chart-sync-mobile.md](chart-sync-mobile.md#loading-custom-indicators-safely);
the navigation lock and the WebRTC removal stay as defence in depth, no longer
as the gate. Custom JavaScript indicators load on a platform only once the
worker loader passes that device test; until then that platform drops each one
with "not supported on this phone yet", and built-ins, OpenScript studies,
settings and drawings still sync (open point 1). With the worker loader:

| It can | It cannot |
|---|---|
| Compute plots from the bars the chart gives it, with the same `api` object as on the web, inside its worker | See the API key or any credential: the page only ever has the placeholder `__native__` and native adds the key (`openalgo-mobile src/dom/bridge/protocol.ts:20`, `src/dom/gateway/requests.ts:77-80`); a module whose bytes hold a credential is never served |
| Register indicators and post values back to the page, which treats them as data | See the device's access or refresh token: native attaches it in the gateway; neither the page nor the worker holds it |
| | Touch the page: no DOM, no chart object, no storage, no buttons, no frames, no navigation |
| | Reach any network: the worker inherits `connect-src 'none'` and the page's script policy; workers have no `RTCPeerConnection` |
| | Call any `/api/v1` path: the worker has no bridge; the page's own requests stay on its allowlist (`src/dom/gateway/chartRoutes.ts:48-60`) |
| | Place an order without the trader: native still marks the page "custom code" from what it serves (before `chart.init` whenever the setup lists an indicator module, and on any module request), never from what the page reports; while marked, a trade opens the ticket even with one-tap on, and links from the page are refused (open point 2) |
| | Touch the server: devices only download bytes, by hash |

OpenScript studies are programs interpreted by `openalgo-script`, which has no
`eval`; they run in the page with no new permission and no policy change, and
do not mark the page.

### Threats

| Threat | Mitigation |
|---|---|
| A device writes or corrupts the setup | No device write route; PUT is session plus CSRF |
| A stolen device token reads the setup and the trader's indicator sources | Scope-limited, 15-minute token, listed and revocable on Connected devices; the setup holds no credential by construction; module bytes holding one are never served |
| A stale browser tab overwrites the setup | A browser sends only what a trader change in it touched, compared with its own settled copy, never with the server's; saves need a visible page and trader input since load; pending saves are dropped when another browser saved since |
| Two saves race | `BEGIN IMMEDIATE` before the read, so saves in one process queue; compare-and-set on the head revision as the guard; tested under real threads with no lost update and no 409 |
| A document crafted to exhaust the server | 1 MiB and 1,000 entries before work; node and depth limits on an iterative walk; `RecursionError` refused; per-entry rows and one executemany upsert, so no save parses what is stored or writes row by row |
| Ordinary data breaking every save | Lone surrogates stored escaped; an oversize, invalid or unknown-version entry skipped, never the request; drawings over budget evicted or skipped, never refused; a 400 is final on the web, so nothing loops |
| A document carrying secrets to devices | The server's wider name rule and every held credential removed as values and names; rows rescrubbed when the rule changes; every reply searched before it is sent; the library also removes its names on the web; alerts removed |
| A credential that cannot be read is treated as absent | The credential reader fails closed: a database error or a value that does not decrypt pauses saves, state reads and module downloads (503) instead of skipping the check |
| A swapped module between listing and download | The download re-hashes and re-checks the bytes it serves; the app verifies the hash it asked for |
| Path tricks in module names | Name patterns, exact-hash lookup, no links, no path outside the folders |
| An indicator escaping the phone's chart page | It never runs in the page: a `blob:` worker under the page's policy, gated per platform by the device test; the navigation lock and the WebRTC removal as defence in depth; native decides one-tap and links from what it served |
| An indicator reading the day's order flow | It has no socket; and native passes the chart page only the order updates of the instrument on screen |
| An untrusted indicator from the internet | Runs as above with no key, no token, no network, no page; documented in `docs/custom-indicators.md` |
| A restored or replaced store misleading clients | `store_id` and a content-addressed ETag; browsers re-run the first run when it changes, restoring per instrument the newest acknowledged copy |
| An app older than the web | Additive fields within a version; the reader chooses the envelope version; the app checks chart state and library versions before it resets anything |

## Runtime constraints

- **Eventlet default, gthread opt-in, development server:** no `asyncio`, no
  threads, no executors. The write takes SQLite's write lock with `BEGIN
  IMMEDIATE`, waited out through the cooperative retry (an eventlet sleep, not
  a C wait), and keeps the compare-and-set `UPDATE` as its guard; both are
  correct in all three. The quiet path (no device, no save) is unchanged for
  every other route.
- **Cost on the single worker:** one request is at most 1 MiB and 1,000
  entries, parsed once (16 to 23 ms per 768 KiB to 1 MiB, measured), walked
  iteratively with the name normaliser memoised (`functools.lru_cache`, 4,096
  names); a save writes only the rows it names, as one executemany upsert (about
  18 ms for 1,000 rows, against about 170 ms by ORM `merge`, during which
  sqlite3 never yields to eventlet); a read joins stored texts; gzip runs once
  per ETag on at most the budget. Stored drawings are at most 8 MiB per user.
  The credential reader runs a handful of primary-key reads per request.
- **The write lock** of `openalgo.db` is held from `BEGIN IMMEDIATE` to the
  commit: the read of the head and of the named rows, the decision and one
  upsert statement for at most 1,000 rows. Other writers (which wait in 100 ms
  steps, `database/__init__.py`) are never held up by the size of the store.
- **Cost on `/trading`:** a change reads, parses and fingerprints only what it
  marked dirty; the full scan runs only in a first run, in idle chunks
  ([Cost on /trading](#cost-on-trading)).
- **Caches:** the module hash cache, the credential check cache and the gzip
  reply cache are `LockedTTLCache`s with `get_or_load`; no bare `cachetools`
  cache. Credentials themselves are never cached.
- **File descriptors:** one NullPool engine with its session released by the
  app teardown; module files opened with `with` and closed before the response
  is built (bytes, not a file stream, at most 256 KiB). Run `fd-audit` on the
  change.
- **No ZeroMQ, no WebSocket proxy change:** sync on open is a plain request.

## Migration and backwards compatibility

- **The tables are created at startup** by `database.chart_sync_db.init_db`,
  added to `app.py`'s `db_init_functions` as `("Chart Sync DB", …)` (the pattern
  of `("Alert Channels DB", …)`, `app.py:124, 797`), so `install.sh`,
  `install-multi.sh` and a plain `git pull` and restart, none of which runs
  `migrate_all.py`, still get them.
- `upgrade/migrate_chart_sync.py` creates `chart_sync_state` and
  `chart_sync_drawings` with their indexes and adds the columns of this
  revision to tables an earlier build created; idempotent (`sqlite_master`,
  `PRAGMA table_info`), `--status`, nothing to backfill (browsers upload on
  their next `/trading` open), registered in `MIGRATIONS` at the end of the
  list (after device-auth's entry once both are merged). **It is not in
  `REQUIRED_MIGRATIONS`:** a failure there aborts a Docker start
  (`start.sh:496-500`) and `update.sh` (`:682-695`), and a feature that traders
  without a device never use must not stop the platform from starting. Without
  its tables the service answers a quiet 503 `unavailable`, logged once.
- Web `/trading`: behaviour unchanged for a trader without a device; one PUT a
  few seconds after a configuration change (more than one only for a large
  first run), and one GET of the summary per page load once a first run has
  been acknowledged.
- nginx: nothing to change. The design fits the 1 MiB default; `update.sh`
  is not edited.
- `/api/v1/chart`: unchanged, still API-key only and "not for devices".
- `/custom-indicators/*` and `/openscript/*` web routes: unchanged.
- A downgrade leaves two unused tables; an older app ignores the new discovery
  block and any field it does not know; an app on an older server (no
  `chart_sync` in discovery) keeps its own chart as today.

## Remote MCP stays as it is

Device-auth decision 11. Chart sync changes no file of Remote MCP
(`utils/oauth_*.py`, `database/oauth_db.py`, `blueprints/mcp_http.py`,
`blueprints/mcp_oauth.py`), adds no scope to MCP's authorization-server
metadata, and accepts no MCP token:

- now (track server-store): a test pins those files unchanged against the
  merge base, as device-auth's `test_device_auth_tokens` does, and one checks
  `/.well-known/oauth-authorization-server`'s `scopes_supported` is exactly
  MCP's set, without `read:charts`;
- tasks D1 and D2 (`test_chart_sync_read_routes.py`,
  `test_chart_sync_instrument_route.py`, `test_chart_sync_mcp_unchanged.py`):
  an MCP access token (same signing keys, `aud`
  `MCP_PUBLIC_URL/mcp`) is refused on `GET /chart-sync/api/state`,
  `/modules/<sha256>` and `/instrument`; a device token with `read:charts` is
  refused on `/mcp`; the existing MCP test files run unchanged in the final
  verification.

## Tests

The plan lists them task by task. In short: the document checks (each limit,
the library's names and the wider rule, every credential as a value and as a
name at every depth, alerts and view removed, non-finite numbers refused, a
lone surrogate stored, a bad entry, an unknown drawings version and a deep
entry skipped while the rest stores, only the envelope refused with 400); the
credential reader (each kind found, a database error and a value that does not
decrypt raising, short parts ignored); the merge rules (replace keeps
unmentioned entries, `null` deletes, the body's context applied before
`delete_contexts`, a context change alone stored, first run adds only missing
entries and lists kept ones, `acked_at` after a restore, mirror deletes what
`present` lacks, `changed_at` only on change, an unchanged save keeps the
revision, eviction and pruning with `grid` never pruned, `removed` in the
reply, `drawings_bytes` equal to `SUM(bytes)` after every mode, a drawings
budget never refusing a workspace); the write as one executemany upsert within
a time ceiling; eight saves under real threads with no lost update and no 409;
the state reply (version negotiation, budget order, ETag content, 304 reading
no document, rescrub of an older row, the outgoing credential search, gzip,
`store_id`, `custom_ids`); every route with session, without a session, with
an `Authorization` header, with an expired CSRF token, over 1 MiB and over
1,000 entries, malformed, without readable credentials, without tables,
rate-limited and failing, in the API's shape; module hashing, the credential
check with its kinds, the edit race, links and limits; the migration twice and
not required; the startup creation; MCP unchanged; on the web, the builder
(contexts from storage, `stripView`, per-pane fallbacks, captures without
drawings, entries checked as the server checks them, dirty parts only, the
FNV vectors, splitting by size and count, one parse and one hash for one
change in 3 MiB), the save rules (what counts as a change, no PUT on a wheel
zoom, a pan, a pane focus, an alert or a history load, debounce, unchanged
body, hidden tab, no input and then the first input, pending after close and
dropped pending settled, first run in idle chunks and in parts, kept entries
settled, a replaced store with `acked_at` (a re-run cut short running again
as one, a workspace off screen during it sent when it next opens, a change
waiting or pending for it kept), pruned contexts forgotten, evicted
entries not resent, a 400 not retried, a CSRF resend, capped retries, no
unhandled rejection, no toast while `devices_reading` is false, bookkeeping in
IndexedDB with `localStorage` at quota) and the `/trading` wiring (Save As then
reload, removing the active workspace).

## Ownership

| Area | Source | Track |
|---|---|---|
| Document checks, canonical JSON, the secrets rule, credential removal | `utils/chart_sync/document.py` | server-store |
| Credentials the server holds (strict reader) | `utils/chart_sync/credentials.py` | server-store |
| Persistence | `database/chart_sync_db.py` | server-store |
| Merge, revision, store id, pruning, state reply, ETag, rescrub, gzip | `services/chart_sync_service.py` | server-store |
| Web routes, error handlers | `blueprints/chart_sync.py`, `app.py` (blueprint registration, the 404 handler's namespaces, the startup `db_init_functions` entry) | server-store |
| Migration | `upgrade/migrate_chart_sync.py`, `upgrade/migrate_all.py` | server-store |
| Module manifest, credential check, module reply | `services/chart_sync_modules.py` | server-modules |
| Module docs for devices | `docs/custom-indicators.md`, `docs/openscript.md` | server-modules |
| Web builder and saves | `frontend/src/lib/trading/chartSync.ts`, `frontend/src/lib/trading/chartSyncStore.ts`, `frontend/src/api/chartSync.ts`, `frontend/src/hooks/useChartSync.ts`, `frontend/src/pages/Trading.tsx` | web |
| Terminal and grid listings, the change signal, custom ids | `frontend/src/lib/trading/terminal.ts`, `workspaceState.ts`, `preparedGrid.ts`, `customIndicators.ts`, `frontend/src/components/trading/ChartPane.tsx`, `WorkspaceGrid.tsx` | web |
| Device read routes, instrument route, scope, clients, discovery, `devices_reading` | `blueprints/chart_sync.py`, `utils/device_auth/scopes.py`, `utils/device_auth/clients.py`, `blueprints/device_oauth.py`, `services/chart_sync_service.py` | Tasks D1 to D4 (track device) |

## Deferred until device sign-in merges

**Status: built.** Device sign-in was merged into `feat/chart-sync` at
`fa6e865b1`; the four tasks were built on `feat/chart-sync-device` and merged
at `e9f32216e`. Beyond the list below, a device's manifest offers no custom
JavaScript indicator and the module route does not serve one to a device
(open point 1, [Manifest](#manifest)).

These need `utils/device_auth/guard.py`, the scope catalogue, the clients and
the grant store, which `feat/device-auth` builds; they start once it is merged
into `feat/chart-sync` and the three tracks are merged, and each only wires
finished pieces together:

- **D1. Device read routes:** `GET /chart-sync/api/state` and
  `GET /chart-sync/api/modules/<sha256>` with `@session_or_device("read:charts")`;
  each reads `account_credentials(username)` first (503 `check_unavailable` on
  `CredentialsUnavailable`), then calls `state_reply` (with the manifest built
  from those credentials and the negotiated `v`) or `module_reply`; device,
  MCP-token and API-key tests.
- **D2. Charts becomes a permission:** `read:charts` grantable and default
  ticked, both clients' defaults, discovery's `chart_sync` block, the
  device-only `GET /chart-sync/api/instrument`, MCP discovery unchanged, a
  device token refused on `/mcp`.
- **D3. `devices_reading`:** the summary and the PUT reply report whether any
  live grant of the user holds `read:charts`, which turns on the web's chart
  sync toasts and the "Send this browser's charts to your devices" entry.
- **D4. Device sign-in documents:** `docs/prd/device-auth.md` scope table
  (`read:charts` Grantable) and its follow-up section pointing here.

Everything else (the store, the credential reader, the reply logic, the
manifest, the web's saves) is built and tested now, so these tasks add routes,
a catalogue entry and a grant query, and nothing else.

## Open points for the owner

**Decided 28 November 2026**, by the recommendations below, which the owner
goes by: 1, 0.2.0 ships without custom JavaScript indicators on phones (the
worker loader comes after it), built as [Manifest](#manifest) says; 2, one-tap
stays off while a custom indicator is on the phone's chart until the worker is
proven; 3, an unreadable credential pauses chart sync with a 503, and a notice
on the web comes later; 4, the removal rules as written; 5, the entry in the
layout menu, once a device can read charts; 8, the retention as written. 6 and
7 follow the design's defaults (the web layout's first chart; a cold start or a
return after two minutes in the background), announced to the owner and not
overruled.

1. **Custom JavaScript indicators on phones.** The design now runs them in a
   `blob:` worker, never in the chart page, because the page-level guard (the
   navigation lock plus removing `RTCPeerConnection`) cannot be proven: an
   iframe with no `src` brings back WebRTC in a fresh realm. The worker loader
   is new work on the app (registering each indicator as an asynchronous
   study), so the recommendation is to ship 0.2.0 without custom JavaScript
   indicators on phones, with built-ins, OpenScript studies, settings and
   drawings syncing everywhere, and to add the worker loader after it. The
   alternative is to ship them in 0.2.0 inside the page behind the navigation
   lock, accepting that an indicator could send the chart data on screen (no
   key, no token, no one-tap) over WebRTC, as a residual risk the owner signs
   off.
2. **One-tap and links with custom code.** While a custom indicator is on the
   phone's chart, one-tap opens the ticket and links from the chart page are
   refused (decided by native). With the worker loader the indicator can no
   longer press anything, so the owner may choose to drop this once it ships.
3. **Chart sync pauses when a saved credential cannot be read.** A pepper or
   salt mismatch, or a database error, stops saves and device reads (503)
   rather than storing or serving a document that could not be checked; the
   web retries quietly and nothing is shown on `/trading` while no device reads
   charts. The trader is told only in the log until a device is signed in.
4. **What counts as a credential and as a private name.** The server removes
   every setting named like a token, secret, password, passphrase, API key,
   private key, credential or webhook, or exactly `pin`, `mpin`, `totp`,
   `otp`, `jwt` or `bearer`, and every value holding one of the server's
   credentials. An indicator input with such a name runs on the phone with its
   default.
5. **"Send this browser's charts to your devices"** in `/trading`'s layout
   menu, shown only once a device can read charts. The alternative is a button
   on the Connected devices page.
6. **Which web chart the phone uses.** The design takes the first chart of the
   web's layout (`p0`), which stays put; the alternative is the chart selected
   on the web, which changes with every click there.
7. **What "opens" means.** The design resets the phone's temporary changes on a
   cold start and on a return to the app after two minutes or more in the
   background; a quick glance at a notification does not reset a drawing in
   progress, and a web change found then is applied at the next open.
8. **Several browsers and pruning.** The phone follows the browser changed
   last, and a browser sends only what the trader changed in it; drawings
   merge per instrument and context; empty documents go after 30 days, a named
   workspace not seen for 90 days goes (the preset grid's drawings never do),
   and beyond 8 MiB the oldest drawings are evicted from the server copy (never
   from a browser).

## Review resolution

### Second review (`7d5e0e62a`)

23 findings, several the same defect seen through different lenses (2, 16 and
23; 8, 17 and 21; 5 and 18; 11 and 22; 19 and 20). Every finding is accepted;
the evidence was re-checked in this worktree, and where the change differs from
the suggested fix the note says why.

| # | Finding | Resolution | Where |
|---|---|---|---|
| 1 | The secrets rule only removes names that exactly match the library's list | Accepted, verified: `dist/openalgo-charts.workspace.mjs` checks `d.has(a)\|\|d.has(u)` on an exact set, and A1 on `feat/chart-sync-server-store` copies it verbatim. The server now also drops any normalised name containing `token`, `secret`, `password`, `passwd`, `passphrase`, `apikey`, `privatekey`, `credential` or `webhook`, and exactly `pin`, `mpin`, `totp`, `otp`, `jwt`, `bearer`; it searches values and names for every credential it holds (API key, broker keys and secrets, broker auth and feed tokens, Telegram bot token, and also alert channel addresses and the two server secrets); modules are searched for all of them. Rows carry `scrub_version` and are scrubbed again on read when the rule changes. Checked against the 2,486 property names in the library's type declarations: the wider rule hits only order and feed fields, none in a saved document | [Secrets](#secrets-never-reach-the-store); [Credentials](#credentials-the-server-holds); plan A1, A9, B2 |
| 2 | Both API-key checks fail open | Accepted, verified at `database/auth_db.py:1403-1412` and `:791-831`; the broker key (`broker_keys_db._decrypt`), alert channel (`read_webhook_url`) and Telegram (`_safe_decrypt_telegram`) readers fail open the same way. A new reader, `utils/chart_sync/credentials.py`, selects the ciphertexts itself and raises `CredentialsUnavailable` on any database error or decrypt failure; a save answers a retryable 503 `check_unavailable` and stores nothing. Instead of a manifest listing every module as unchecked, the state read and module download also answer 503: the reply's own outgoing credential search needs the credentials too, so nothing unchecked is served at all. Each assembled reply is searched for every credential, raw and JSON-escaped, before it is sent | [Credentials](#credentials-the-server-holds); [`GET state`](#get-chart-syncapistate); plan A9, A6, A7, B2, D1 |
| 3 | The WebRTC gate is probably impossible to pass | Accepted: an iframe with no `src` or with `srcdoc` is not fetched, so `frame-src 'none'` does not stop it, and its fresh realm has its own `RTCPeerConnection`. Decided before M9: option A. Module code runs in a `blob:` worker that inherits the page's policy, with no DOM, frames or peer connection, and each indicator is registered in the page as an asynchronous study through the library's external-data contract (`createTier2Indicator`, `src/indicators/external.ts`). The `about:blank` case leaves the gate; the navigation lock and the WebRTC removal stay as defence in depth. Option B (accept the residual risk) is offered to the owner as the way to ship custom JavaScript in 0.2.0 | [Indicator code on a device](#indicator-code-on-a-device); open point 1; mobile "Loading custom indicators safely", M2, M9 |
| 4 | The on-screen context never reaches the server when the layout is unchanged | Accepted, verified at `Trading.tsx:1051-1064`, `1152-1165`, `1220-1225`. The context is part of `workspace_sha` and of the web's fingerprint, is always sent with the workspace and stored even when the workspace beside it is skipped; the body's context is applied before `delete_contexts`; the context is derived from the storage the on-screen terminals use, so the state right after Save As is `grid`. C5 tests Save As then reload, and removing the active workspace | [Contexts](#contexts); [Merge rules](#merge-rules); plan A1, A4, C2, C4, C5 |
| 5 | `replace` sends every entry that differs from `:sent`, so stale copies overwrite newer ones | Accepted, verified at `terminal.ts:4171-4180, 4300, 1633, 6967`. The terminal's signal now carries what changed; a browser sends only parts a trader change in it marked dirty, compared with its own settled fingerprints (including kept first-run entries and dropped pending changes), never with the server's copy. An alert and a history load mark nothing; tests prove a kept first run followed by an alert or a history load sends no PUT | [Several browsers](#several-browsers); [What counts as a change](#what-counts-as-a-change); plan C1, C2, C3 |
| 6 | Custom indicators may replace built-in ids, and the phone cannot tell | Accepted, verified at `customIndicators.ts:406-413, 420` and `docs/custom-indicators.md:63-64`. The web sends its `learned` id-to-file map as `custom_ids`; it is stored with the setup and served as the document's `custom_ids` rather than as `modules.indicators[].ids`, because `modules` is computed from disk by another track while the map is what the web ran (it also covers a module the server skipped). The phone drops, with a reason, any study whose id a module it did not load registered; a refused restore is retried through `widget.restoreState` without the failing study instead of the widget's toast | [The document](#the-document); mobile "Studies the phone cannot run"; plan A1, A6, C1, C2 |
| 7 | Version skew is unguarded and the envelope rule cuts off every installed app | Accepted, with one correction: the library reads a later drawings version leniently on purpose (`src/draw/migrate.ts:36-40`), so only a newer `chart.version` (refused at `src/core/chart-state.ts:260-262`) or a newer `writer.library` major keeps the phone's setup and shows "Update the app…". The app checks before it resets anything. Fields may be added within version 1 and every reader ignores unknown ones; the reader asks `?v=`, and the server keeps writing older versions | [Versioning](#versioning-and-compatibility); mobile "Before the reset"; plan A6, D1 |
| 8 | One entry the server refuses rejects the whole request, permanently and silently | Accepted. Only the envelope is a 400; an entry is skipped `invalid`, `unsupported_version`, `too_large` or `over_budget`, the workspace, preferences and `custom_ids` `invalid` or `too_large`, and the rest stores. The web checks every entry with the same rules and `migrateDrawings` before sending, and a 400 is final for that body | [Limits](#limits); [Failures](#failures); plan A1, C2, C3 |
| 9 | Fallback panes lose the web's chart settings on the phone | Accepted, verified at `workspaceState.ts:23-45` and the fixture's panes. The phone applies `pane.settings` with the library's `applyChartSettings` (unknown keys ignored, `src/model/chart-settings.ts:869-874`); a `replace` held back only by the input gate is sent on the first input | [From the web, to the phone](#from-the-web-to-the-phone); mobile "Which pane and which drawings"; plan C3 |
| 10 | Chart-sync bookkeeping can crowd out the terminal's own saves | Accepted, verified at `terminal.ts:1622-1628`. The settled map and skip records live in IndexedDB; `localStorage` keeps three keys of at most 8 KiB in all; chart sync never deletes a terminal key; a test fills `localStorage` to its quota and the terminal still saves | [Where the bookkeeping lives](#where-the-bookkeeping-lives); plan C3 |
| 11 | No step wires the tables into startup | Accepted, verified at `app.py:124, 773-806` and that `install.sh` and `install-multi.sh` never run `migrate_all.py`. `("Chart Sync DB", init_db)` joins `db_init_functions`; the server-store brief's `app.py` scope now includes it | [Migration](#migration-and-backwards-compatibility); plan A3 |
| 12 | Pruning can delete all of the `grid` drawings, and the browser never re-sends them | Accepted. `grid` is never pruned or dropped; a context is seen when it is on screen or a body carries entries for it; the PUT reply lists what it removed and the summary lists pruned contexts; the browser forgets pruned contexts' entries (so they go up again), keeps pruned empty documents settled and records evicted ones as skipped `over_budget`. Evictions caused by another browser's save are not broadcast: the entry is over budget anyway, and sending it again would only evict another | [Limits](#limits); [Merge rules](#merge-rules); [When it saves](#when-it-saves); plan A4, C3 |
| 13 | The stored `drawings_bytes` counter drifts and then evicts real drawings | Accepted. Decisions use `SUM(bytes)` over non-empty rows read inside the locked transaction (an index `(username, empty, bytes)` serves it), and the head's copy is written from a `SUM` taken after the writes, for diagnostics only. A test checks it equals `SUM(bytes)` after every mode, prune and eviction | [The write](#the-write); plan A2, A4 |
| 14 | Writing rows one ORM `merge` at a time stalls the single worker | Accepted (the reviewer's measurements, not re-run here). One Core executemany upsert chosen by dialect; at most 1,000 entries per request on the server (413) and in `splitRequests`; a test counts one upsert statement per request and holds a full request under a generous ceiling | [Limits](#limits); [The write](#the-write); plan A2, A4, C2 |
| 15 | A5's real-thread test will be flaky | Accepted, and the `SQLITE_BUSY_SNAPSHOT` trap verified at `database/__init__.py:21-25, 82-100`. The save takes `BEGIN IMMEDIATE` before its read, waited out through the cooperative retry; the compare-and-set stays as a guard. A5 asserts no lost update and no 409 | [The write](#the-write); plan A2, A4, A5 |
| 16 | The API-key check fails open (operations) | Same defect as 2, same change | See 2 |
| 17 | One entry the server refuses blocks syncing for good (upgrade safety) | Same defect as 8, plus `test/fixtures/chart_sync/versions.json`, pinned to the server's constants by a Python test and to the installed library by a Vitest test, and added to the openalgo-charts bump checklist | See 8; [Versioning](#versioning-and-compatibility); plan A1, C2, V1 |
| 18 | A stale browser's kept drawings overwrite newer ones on its next unrelated change | Accepted (same root as 5): kept entries become settled with this browser's fingerprint. After a detected replacement the first run carries `acked_at` per entry, and an entry replaces a stored one only when the stored copy is older than this browser's acknowledgement, which can only happen after a restore | [Merge rules](#merge-rules); [When it saves](#when-it-saves); plan A4, C3 |
| 19 | Every save re-hashes all stored drawings on the main thread | Accepted. A per-key `(text, fingerprint)` cache compared with `===`; FNV-1a 64 over two 32-bit halves with `Math.imul`, with test vectors; each entry sized once and each body serialised once; a test that one change in 3 MiB parses and hashes one entry, under a ceiling | [Cost on /trading](#cost-on-trading); plan C2 |
| 20 | Every save rebuilds the whole body on the `/trading` main thread | Accepted (same as 19): dirty parts only, from the signal's key; captures without drawings; the full scan only in a first run, in idle chunks | [Cost on /trading](#cost-on-trading); plan C1, C2 |
| 21 | One refused entry stops a browser's saves forever, silently, and floods the logs | Accepted (same as 8): per-part skips, a 400 final for its body, 5xx retries capped, every promise caught. Verified that `app.py:587-613` is a generic `errorhandler(400)` and that Flask consults the blueprint's handler for a status first, so the blueprint answers a `CSRFError` with `reason: "csrf"`, which the web resends once with a fresh token | [Errors in the API's shape](#errors-in-the-apis-shape); [Failures](#failures); plan A7, C3 |
| 22 | Startup and upgrade now depend on a feature traders without a device never use | Accepted, verified at `start.sh:496-500` and `update.sh:682-695`. The migration is not in `REQUIRED_MIGRATIONS`; startup creates the tables; the service answers a quiet 503 `unavailable`, logged once, while they are missing | [Migration](#migration-and-backwards-compatibility); [The write](#the-write); plan A3, A4 |
| 23 | The API-key check fails open (secrets) | Same defect as 2, same change; both cases (a database error and a decrypt failure) are tested for the save, the state reply and the module download | See 2 |

### First review (`aa66d9ca5`)

The independent review of `aa66d9ca5` raised 29 findings; several are the same
defect seen from two angles and share one change. Every finding is accepted;
where the evidence differed from the finding, the note says so.

| # | Finding | Resolution | Where |
|---|---|---|---|
| 1 | One-tap guard trusts a flag the page reports about itself | Accepted. Native marks the page epoch "custom code" before posting `chart.init` whenever the setup lists an indicator module, and on any `/native/chart-module/` request; the flag is never read from the page; while set, a trade opens the ticket and links are refused. Verified: `ready` is sent only after `probeCsp` (`ChartDom.tsx:139-148`), one-tap places MARKET with no confirm (`useChartIntents.ts:147-152`, `useOneTap.ts:166-215`), lots up to 9999 (`schemas.ts:111`) | [Indicator code on a device](#indicator-code-on-a-device); mobile "What the code can and cannot reach", M7, M11 |
| 2 | Indicator code can navigate the WebView away and keep the bridge | Accepted, verified in `DomWebView.kt:193-224` and `DomWebView.swift:366-385`. A patched `@expo/dom-webview` cancels every navigation other than the bundle's file URL and drops messages from other frame URLs; the chart prelude removes `RTCPeerConnection`; M2 gains the navigation and WebRTC cases; custom JS ships per platform only after they pass (open point 1). Since the second review (finding 3) indicator code runs in a worker and the lock is defence in depth | [Indicator code on a device](#indicator-code-on-a-device); mobile "Defence in depth", M2, M9a |
| 3 | Module bytes can carry the API key to devices | Accepted. The manifest skips any file containing the account's decrypted API key (`contains_api_key`, since widened to every credential as `contains_credential` by the second review), cached by hash and key fingerprint; the save removes the key from string values; the phone's module cache moves out of backups | [A module never carries a credential](#a-module-never-carries-a-credential-to-a-device); plan B2, A1; mobile "Storing" |
| 4 | The chart socket hands every order update to page code | Accepted. Native passes the chart page only the order updates of the instrument on screen; the contract table says so | [Indicator code on a device](#indicator-code-on-a-device); mobile M7b |
| 5 | Size limits do not fit the default Ubuntu nginx | Accepted (same defect as 16 and 24). Server cap 1 MiB per request, web requests at most 768 KiB, first runs and large saves split and chained on the revision, one drawings document at most 512 KiB, any 413 means "split further", no toast while `devices_reading` is false | [Limits](#limits); [What a save contains](#what-a-save-contains); [Failures](#failures) |
| 6 | Lone surrogates and deep nesting break every save | Accepted, both reproduced (`UnicodeEncodeError` with `ensure_ascii=False`, `RecursionError` at 100,000 `[`). Canonical JSON is stored with `ensure_ascii=True`; `RecursionError` is a 400; both are task A1 tests | [Limits](#limits); plan A1 |
| 7 | The synced workspace carries the web's view | Accepted. The builder runs each pane's chart through `stripView` before fingerprinting and upload; the server also removes `viewport` and `barSpacing` | [What a save contains](#what-a-save-contains); plan C2, A1 |
| 8 | Drawings keyed by pane id mix two stores | Accepted (same as 29). Drawings are keyed by context (`grid`, `ws:<hex>`, `draft`), then pane, then instrument; the document names the on-screen context; the phone projects it with `grid` as fallback | [Contexts](#contexts) |
| 9 | Capture is all-or-nothing | Accepted. Capture per pane with fallbacks (last good capture, stored preferences, catalogue snapshot); drawings come from storage whatever the capture does; capture refusals are not failures | [What a save contains](#what-a-save-contains) |
| 10 | Nothing tells clients the store was replaced | Accepted (same as 19). `store_id` minted with the head row, in the document, the PUT reply and the summary; the ETag is content-addressed; a browser whose acknowledged `store_id` differs, or whose revision is above the server's, re-runs the first run | [The document](#the-document); [When it saves](#when-it-saves) |
| 11 | Stored drawings only grow and every limit refuses the whole save | Accepted (same as 17). Limits count non-empty entries only; `null` deletes; empty entries pruned after 30 days and unused contexts after 90; oversize entries skipped and reported; over budget the oldest are evicted; first runs split | [Limits](#limits); [Merge rules](#merge-rules) |
| 12 | `first_run` onto another browser's setup marks unsent entries as sent | Accepted. The reply lists `taken`, `kept` and `skipped`; `:sent` records only `taken`; kept entries go up with that browser's next `replace` (superseded by the second review's findings 5 and 18: kept entries are settled and go up only when the trader changes them in that browser) | [Merge rules](#merge-rules); [Several browsers](#several-browsers) |
| 13 | Wiring misses changes outside `onWorkspaceChange` | Accepted. `noteWorkspaceChanged()` at every direct `autosave.changed()` site and `chartTimeframePreferences().subscribe(sync.changed)` | [When it saves](#when-it-saves); plan C4 |
| 14 | Failure toasts change `/trading` for traders with no device | Accepted (same as 22 and 25). Nothing about chart sync is shown while `devices_reading` is false, which it is until D3 wires it; plan C5 no longer claims no UI was added, it pins that none is shown | [Failures](#failures) |
| 15 | The widget's write journal can undo the reset | Accepted. The page clears `oac-widget-journal:chart` before building the widget whenever `chart.init` carries a newer storage epoch than the page last saw | Mobile "Resetting the chart's storage", M6, M10 |
| 16 | The first-run upload cannot pass nginx on Ubuntu domain installs | Accepted; see 5. `update.sh` is not edited, so the design does not depend on nginx changes | [The default install's request limit](#the-default-installs-request-limit) |
| 17 | The store only grows and fills with no fix from the web | Accepted; see 11. Plus a `mirror` save ("Send this browser's charts to your devices") that deletes, for the panes on screen, entries this browser lacks; the instrument count is checked on the stored rows, not only the body | [Making the server match one browser](#making-the-server-match-one-browser) |
| 18 | A save costs time in proportion to the stored document | Accepted (same as 26). A head row plus one row per drawings document; a save is the head's compare-and-set plus upserts of the body's entries in one transaction; GET joins stored texts; stored drawings capped at 8 MiB; iterative walk with a node cap; memoised normaliser | [Store and data model](#store-and-data-model); [The write](#the-write) |
| 19 | The server copy has no identity of its own | Accepted; see 10. The residual case (a restore followed, before this browser opens, by more saves from another browser than the revisions lost) is covered by the content-addressed ETag for devices and by "Send this browser's charts to your devices" | [When it saves](#when-it-saves) |
| 20 | Device error paths go through browser handlers and can ban the IP | Accepted, with one correction: auto-ban is off by default (`database/settings_db.py:62-64`; `database/traffic_db.py` bans only with it on), permanent when a trader turns it on. Blueprint handlers for 400, 404, 405, 413, 429, 500 in the API shape; `/chart-sync/api/` added to `app.py:658`; JSON 404s returned, never `abort()`, so a device's 404 is never counted | [Errors in the API's shape](#errors-in-the-apis-shape) |
| 21 | The phone downloads the whole document, uncompressed, under a 10 s timeout | Accepted. A device read carries only the panes on screen, of the on-screen context and `grid`, within `?budget=` (default 1,200,000 bytes, ordered as the phone would choose); gzip once per ETag; the phone uses an idle timeout | [`GET /chart-sync/api/state`](#get-chart-syncapistate); mobile "When it syncs" |
| 22 | Web users with no device see new toasts | Accepted; see 14 | [Failures](#failures) |
| 23 | The save trigger fires on almost every chart touch | Accepted, verified at `ChartPane.tsx:1077-1085`. Saves are scheduled only from configuration signals through a new `onSetupChange`; `stripView` and the server's `viewport`/`barSpacing` removal keep view state out; `activePaneId` is outside both fingerprints; C3/C5 test that a wheel zoom, a pan and a pane focus send no PUT; the phone no longer applies a new revision on a quick return | [When it saves](#when-it-saves); mobile "When it syncs" |
| 24 | The first-run upload cannot pass the default nginx | Accepted; see 5 | [First-run upload](#first-run-upload) |
| 25 | Toasts for traders with no devices; one unavailable pane blocks the grid | Accepted; see 14 and 9 | [Failures](#failures) |
| 26 | Every save re-reads and re-serializes the whole document | Accepted; see 18 | [The write](#the-write) |
| 27 | Moving `/openscript/instrument` to `session_or_device` breaks proxied web requests | Accepted. `/openscript/instrument` stays as it is; devices use the device-only `/chart-sync/api/instrument`, published as `instrument_endpoint`; PUT and summary ignore `Authorization` instead of refusing it | [Endpoints](#endpoints) |
| 28 | Owner decision 11 (Remote MCP unaffected) has no coverage | Accepted. File pins and MCP discovery checks now (A8); MCP-token refusals on chart-sync routes and a `read:charts` device token on `/mcp` in D1 and D2; the existing MCP test files in the final verification | [Remote MCP stays as it is](#remote-mcp-stays-as-it-is) |
| 29 | Drawings keyed by pane id only; first run uploads a named workspace's maps instead of the grid's `localStorage` | Accepted; see 8. The first run reads every `oa-trading-p<N>-draw:` key (context `grid`) whatever is on screen | [First-run upload](#first-run-upload) |
