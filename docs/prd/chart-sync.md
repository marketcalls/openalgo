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

This revision resolves the independent design review of `aa66d9ca5`; the
[Review resolution](#review-resolution) table at the end maps each finding to
the change it made.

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
  stored.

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
 2 s later: build the body,     |
 view stripped, only real       |
 changes, at most 768 KiB each  |
 PUT /chart-sync/api/state ---->|  head row compare-and-set (revision 42),
 (session + CSRF)               |  upsert only the entries in the body
 [a big first run: several PUTs,|
  each chained on the revision] |
                                |<--- GET /chart-sync/api/state?budget=1200000 -- app opens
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
  (`:4071, 4128, 4137`) and every successful history load (`:6967`).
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
  kind usually has the key written into its source.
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
  `src/workspace/json.ts:22-27`.
- **`stripView`** (`openalgo-charts/widget`, `dist/widget/index.d.ts:3238-3243`):
  "the saved chart state without what describes the old view: the viewport and
  every pinned price range go, the indicators, drawings and pane weights stay".
- **`DrawingsDocument`** `{version: 2|3, drawings, groups?}`, points in UTC
  seconds (`dist/draw/index.d.ts:203, 319`); `migrateDrawings` reads 1.9.x arrays
  and re-mints duplicate ids (`src/draw/migrate.ts:96`). Instruments are keyed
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
  registered is refused whole (`src/widget/widget-persist.ts:179-183, 194-219`).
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
  private names. The server repeats the size and private-name checks in Python
  so a document that skipped the library cannot store them either, and also
  removes the account's API key wherever it appears as a value.
- **A row per drawings document** makes a save cost what it changes: the head
  row's compare-and-set plus upserts of the entries in the body, never a parse
  of everything stored. A read joins stored texts without parsing them.
- **Versioned twice.** The envelope has `version: 1`; the workspace, each pane's
  chart state (`version` 1 or 2) and each drawings document (2 or 3) carry the
  library's own versions and migrations.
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

The document says which context is on screen (`workspace_context`); devices
project that context's drawings, and fall back to `grid` for an instrument the
on-screen context has no entry for.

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
    "modules": {
      "indicators": [ { "file": "vwap_bands.js", "sha256": "4f3c…64 hex…", "bytes": 4120 } ],
      "openscript": [ { "file": "rsi_div.oscript", "id": "openscript:rsi_div", "sha256": "b0e1…", "bytes": 2210 } ],
      "skipped": [ { "file": "huge.js", "reason": "too_large" },
                   { "file": "oi_feed.js", "reason": "contains_api_key" } ]
    }
  }
}
```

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
  apart from `activePaneId`, the same preferences, entries with the same
  content) stores nothing and keeps the revision. `0` with `workspace: null`,
  empty `drawings` and empty `preferences` means nothing has been saved yet.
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
| `-chartsettings`, `-grid` | Applied to the engine, so present in `panes[i].chart` (settings blocks, grid, study panes); the flat map also in `panes[i].settings` | `state.chart`; `settings` is not read |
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
| `workspace` | 512 KiB of canonical JSON, and the library's own limits (16 panes, 256 studies per pane, 100,000 nodes, depth 32) | Fits one request with the preferences; a larger one is skipped (`"workspace": "too_large"`) and the drawings in the same body are still stored |
| `preferences` | 64 KiB, `timeframes` only | |
| One drawings document | 512 KiB of canonical JSON | Fits one request and the phone's 1,000,000-byte value limit; a larger one is skipped (`too_large`), reported, and the rest of the save goes on |
| One request's tree | 250,000 nodes, depth 64, walked iteratively; a parser `RecursionError` is a 400 | Bounds the walk on the single worker |
| Contexts | 16 per user | Reaching a 17th drops the context least recently on screen |
| Pane ids per context | 16, each `^[A-Za-z0-9_-]{1,32}$` | The library's pane limit |
| Instruments per (context, pane) | 2,000 non-empty documents | The phone's record limit per area; over it, the oldest by `drawings_changed` is evicted |
| Stored drawings | 8 MiB of non-empty canonical JSON per user | Over it, the oldest non-empty documents by `drawings_changed` are evicted, never one in this body and never the current instrument of a pane on screen. A drawings budget never refuses a workspace save |
| Empty drawings documents | Not counted by any limit | Pruned 30 days after they became empty |
| A context not on screen | Pruned 90 days after it was last on screen; a named workspace removed from the catalogue is deleted at its next save | Stops entries from every browser, origin and expired contract accumulating for ever |
| Instrument key | 1 to 200 characters of `encodeURIComponent` output, at most one colon separating exchange and symbol | The key is the library's; anything else is not an instrument |
| Numbers | Finite JSON numbers; no NaN, no Infinity | Python's `json` would otherwise accept them |
| Strings | Any JSON string; stored with ASCII escapes (`ensure_ascii=True`) | A lone surrogate (an emoji cut in half in a drawing label) is valid JSON from the browser; stored escaped it hashes, stores and round-trips instead of failing every later save |

Private names are removed at any depth, compared as the library compares them
(lower case, everything outside `[a-z0-9_]` dropped, underscores dropped), with
the library's list. Any string value equal to, or containing, the account's API
key is replaced with an empty string. The count removed is logged once per save
at WARNING, never the value; the save still succeeds, because a trader's sync
must not stop over an input named `token` in an indicator's settings.

### Versioning and compatibility

- **Envelope `version: 1`.** A client refuses a version it does not know and
  keeps what it had ("Update the app to use your chart setup from OpenAlgo
  web"). The server only ever writes the one version it knows.
- **The library's versions** inside are read by the library. The web writes
  with openalgo-charts 2.7.5 and records it in `writer.library`. The library's
  parsers keep known fields and drop unknown ones, so a newer web's extra
  fields are lost on an older app rather than breaking it, while a newer
  document version is refused by that pane alone. The app moves to 2.7.5 with
  this feature (mobile task M1).
- **New fields** are added to the envelope only with a new `version`.

## Store and data model

Two tables in `db/openalgo.db`, `database/chart_sync_db.py` (engine from
`database.engine_factory.create_db_engine()`, NullPool, the module's
`db_session` registered in `utils/db_sessions` for the app teardown).

`chart_sync_state`, one row per user (the head):

| Column | Type | Notes |
|---|---|---|
| `username` | String(255), primary key | The session user or the token's `sub` |
| `store_id` | String(16), not null | Random hex, minted when the row is inserted |
| `revision` | Integer, not null | Compare-and-set on every stored change |
| `workspace` | Text, null | Canonical JSON (ASCII) of the workspace |
| `workspace_sha` | String(64), null | SHA-256 of the workspace's canonical JSON **without** `activePaneId`: the change fingerprint |
| `workspace_context` | String(24), null | `grid`, `ws:<16 hex>` or `draft` |
| `workspace_panes` | Text, null | `[{"id","instrument"}]` of the panes on screen, so a read chooses drawings without parsing the workspace |
| `preferences` | Text, null | Canonical JSON |
| `preferences_sha` | String(64), null | |
| `contexts_seen` | Text, not null | `{context: ISO time last on screen}`, at most 16 keys |
| `drawings_bytes` | Integer, not null | Sum of `bytes` over non-empty drawings rows |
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
| `changed_at` | DateTime (UTC), not null | When the content last changed |

Index `(username, changed_at)` for eviction and pruning. Nothing in either
table is secret (private names and the API key are removed before storage), so
no column is Fernet-encrypted and pepper rotation does not touch them.

### Merge rules

A save carries a `mode`. Every entry is decided on its own, so a save never
needs anything stored except the head row and the rows it names:

- **`replace`** (every save after a browser's first run): a `workspace` in the
  body replaces the stored one (its `workspace_context` with it); a
  `preferences` in the body replaces the stored one; a field left out keeps
  what is stored. Each `drawings[context][pane][instrument]` entry replaces the
  stored entry; `null` deletes it; entries the body does not mention are kept.
  An entry whose hash changed gets `changed_at` now. Each context in
  `delete_contexts` is deleted whole (never the one on screen).
- **`first_run`** (a browser's first upload, possibly in several requests):
  when nothing is stored yet (no workspace), the body is applied as in
  `replace`. When a setup is already stored, the stored workspace and
  preferences are kept, an entry the server does not have is added, an entry
  with the same content counts as taken, and an entry the server holds with
  different content is kept as stored and **listed in the reply** (`kept`); a
  `null` is ignored. Opening a second browser therefore never changes what the
  phone shows; only a change the trader makes there does.
- **`mirror`** ("Send this browser's charts to your devices", see
  [Making the server match one browser](#making-the-server-match-one-browser)):
  as `replace`, and for every `(context, pane)` listed in the body's `present`,
  stored entries whose instrument is not listed are deleted. A `(context, pane)`
  list is never split across requests.

The reply lists what happened to each entry so the browser records as sent
only what the server holds:

```json
{ "status": "success", "data": {
    "store_id": "7f3a9c01b2d4e6f8", "revision": 42, "saved_at": "2026-11-28T11:12:40Z",
    "workspace": "taken",
    "taken": [["grid", "p0", "NSE:INFY"]],
    "kept": [["grid", "p0", "NSE:SBIN"]],
    "skipped": [ { "context": "grid", "pane": "p1", "instrument": "NSE:TCS", "reason": "too_large" } ],
    "evicted": 0, "removed_private": 1, "removed_api_key": 0,
    "devices_reading": false } }
```

`workspace` is `taken`, `same` (equal to what is stored, apart from
`activePaneId`), `kept` (first run onto an existing setup), `too_large` or
`absent` (not in the body). `devices_reading` is whether any live device grant
of this user holds `read:charts` (hard-wired `false` until the deferred task D3
wires it); the web shows nothing about chart sync while it is false.

### The write

One transaction per request, decided in two phases so the write lock is held
only for the writes:

1. **Read** (no write lock): the head row without `workspace` and
   `preferences` (their hashes suffice), and the stored `sha256` of each entry
   the body names, in one `IN` query per `(context, pane)`. Decide every entry,
   the workspace and the preferences. When eviction or pruning is due, read the
   candidates' keys, `bytes` and `changed_at` (never their documents).
2. If nothing would change, answer at once with the current revision (and, at
   most once a day, record the on-screen context in `contexts_seen` with an
   `UPDATE` that keeps the revision).
3. **Write:** the head's compare-and-set first,
   `UPDATE chart_sync_state SET revision = revision + 1, … WHERE username = ? AND revision = ?`
   (an `INSERT` with a new `store_id` when there is no row; its
   `IntegrityError` is a lost race), then the upserts and deletes of the
   decided entries, the evictions and prunes, the new `drawings_bytes`, and the
   commit. A compare-and-set that changes no row rolls back and starts again
   from the read, up to three times, then answers 409 "The chart setup was
   saved from another window at the same moment. It will be saved again with
   your next change." Two saves can never both win the same revision, under
   eventlet, gthread or the development server.

A save therefore costs what its body costs (at most 1 MiB to parse, walk and
canonicalize, measured in tens of milliseconds) plus one row per entry, never
the size of the store.

### Several browsers

Each browser has a random writer id (`oa-chart-sync:<account>:writer`). The
server holds what was saved last: the phone shows the setup of the browser the
trader last changed a chart in, plus every instrument's drawings from any
browser that saved them, latest save per instrument and context. A browser's
first run never replaces another browser's setup or drawings; entries it held
that the server kept from another browser go up with that browser's next
`replace`, which is sent only after the trader works in it. A background tab
never overwrites a newer setup by itself (the save rules below). Web-to-web
sync is an open point for the owner.

## Web write path

### What a save contains

`frontend/src/lib/trading/chartSync.ts` (pure, no network) builds the body from
what `/trading` already holds. Nothing it does can block or change the chart.

1. **`workspace`**, built **per pane**, so one unavailable pane never blocks the
   rest:
   - the pane's live `captureWorkspacePane` when it succeeds;
   - otherwise this page's last good capture of that pane, when its symbol,
     interval and chart type are unchanged;
   - otherwise, for the preset grid, a pane built from its stored preferences
     (`paneFromPreferences`, the inverse of `createWorkspacePanePreferences`,
     reading `oa-trading-p<N>-symbol`, `interval`, `ctype`, `indicators`,
     `chartsettings`, `grid`, `vol`, `magnet`, `magnet-mode`, `stay`,
     `comparisons`), and for a named workspace, its catalogue snapshot's pane.
   Then the layout (the preset with its dragged weights, or the prepared grid's
   layout), the link settings and the selected pane, each pane's `chart` passed
   through the library's `stripView`, `chart.drawings` and `chart.alerts`
   removed, and `parseWorkspacePayload` over the result.
2. **`drawings`**, read from storage, not from the capture:
   - context `grid`: every `localStorage` key matching
     `^oa-trading-(p\d{1,2})-draw:(.+)$`, whatever is on screen (the unscoped
     `-draw` and the `-draw-scoped` marker are not entries). The terminal writes
     each drawing change to its entry at once (`afterDrawChange`, `terminal.ts:3291`),
     so storage is current and needs no engine;
   - the on-screen named workspace or draft: each live terminal's
     `storedDrawingEntries()`, the `draw:` keys of its detached map (a pane
     whose terminal is gone is left out, and the server keeps its entries).
   A 1.9.x array is migrated with `migrateDrawings`; an unparseable entry is
   left out; an entry over 512 KiB is not sent and is recorded locally as
   skipped until its text changes; an entry this browser had sent and no longer
   holds is sent as `null`.
3. **`preferences.timeframes`**: `chartTimeframePreferences()` in the library's
   format.
4. **Only real changes.** A fingerprint (FNV-1a 64) of the workspace without
   `activePaneId`, of the preferences, and of each entry's text is compared
   with what this browser last had acknowledged
   (`oa-chart-sync:<account>:sent`). Only differing entries are sent; the
   workspace and preferences are sent only when theirs differ. Nothing differing
   means no request. The server checks the same (`workspace: "same"`, entries
   with the same hash), so a misfire still stores nothing.
5. **Split to fit.** The body is cut into requests of at most 768 KiB (UTF-8
   length of the JSON): the first carries the workspace and preferences with as
   many entries as fit, the next ones carry only entries, each chained on the
   revision the previous one returned. A `(context, pane)` list of `present` is
   never split.

```json
{ "mode": "replace", "store_id": "7f3a9c01b2d4e6f8", "base_revision": 41,
  "writer": "q2Jx0bE1n9wYxk3a", "library": "2.7.5",
  "workspace_context": "grid", "workspace": { … },
  "preferences": { "timeframes": { … } },
  "drawings": { "grid": { "p0": { "NSE:INFY": { … }, "NSE:SBIN": null } } },
  "delete_contexts": ["ws:0c4e7d21a9b3f655"] }
```

`store_id` and `base_revision` are what this browser last acknowledged; the
server does not refuse on them (every entry is merged on its own) and logs a
mismatch at INFO for diagnosis.

### When it saves

`frontend/src/hooks/useChartSync.ts` returns `{ changed() }`. It is called from
**configuration signals only**:

- the terminal's own change callback (a stored value changed in `lsSet`, a
  study pane moved or folded, undo, a history load), forwarded by `ChartPane`
  through a new `onSetupChange` prop that the pane's pointer-up, wheel and
  key-up handlers do **not** call (those keep calling `onWorkspaceChange` for
  named-workspace autosave, whose capture includes the view);
- one `noteWorkspaceChanged()` in `Trading.tsx` that calls both
  `autosave.changed()` and `sync.changed()`, used at every place that calls
  `autosave.changed()` directly today (grid weights `:941`, layout preset
  `:1124, 1145`, explicit save `:1217`, link toggles `:1381`);
- `chartTimeframePreferences().subscribe(sync.changed)`;
- a named workspace removed from the catalogue (`onRemoved`), which queues its
  context in `delete_contexts`.

A pan, a zoom, a click or a focus change on a chart therefore never schedules a
save, and a history load that changed nothing produces an equal body and no
request. A study pane's height dragged inside one chart is saved with that
chart's next configuration change.

- **Debounced:** 2 s after the last signal, at most one save in flight, a
  signal during a save schedules one more. Market data never starts a timer.
- **Only from the tab the trader is using:** a `replace` is sent only while the
  page is visible and after a pointer or key input on it since it loaded. A
  stale tab left open since yesterday cannot overwrite today's setup by itself.
- **Capture refusals are not failures.** A pane that cannot be captured falls
  back as above; nothing waits for every pane.
- **At close:** an unsent change sets `oa-chart-sync:<account>:pending` with the
  `{store_id, revision}` this browser last acknowledged. The next `/trading`
  open reads `GET /chart-sync/api/summary`; when the server's `store_id` and
  revision are still those, it sends the save without waiting for input; when
  another browser has saved since, the pending change is dropped, because the
  other browser's later change wins.
- **The server's copy was replaced:** when the summary or a reply carries a
  `store_id` other than the acknowledged one, or a revision below it (a
  database restored from a backup, a reinstall, a fresh volume), the browser
  clears `:ack` and `:sent` and runs the first-run upload again.

### First-run upload

The first time `/trading` opens in a browser after the upgrade (no
`oa-chart-sync:<account>:ack`), and whenever the server's copy was replaced, the
hook builds the body as soon as the page has mounted its panes (every pane
falls back as above, so nothing waits for history) and sends `mode:
"first_run"` with every `grid` entry in `localStorage` and every entry of the
named workspace on screen, split into requests of at most 768 KiB, without
waiting for input. `:ack` (`{store_id, revision}`) is written after the last
request; a first run cut short by a closed tab runs again in full next time,
and the server counts entries it already holds as taken. Nothing is lost: when
the server is empty, this browser's setup becomes the setup; when another
browser already saved, only what the server lacks is added and the rest is
listed as kept. Drawings of a named workspace that is not on screen go up when
it next opens.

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
  `/trading`.** Failures are retried and kept in the page's own diagnostics
  (`console.debug`), never toasted. A trader without a device sees no new toast.
- **A 413 of any kind on a request** (nginx's HTML page, or the server's JSON
  `request_too_large`) means "split further": the hook halves its request
  target (768, 384, 192 KiB) and sends again; a single entry refused at the
  floor is recorded as skipped locally until its text changes. It is never a
  toast.
- 409 retries at once; 429 waits a minute; any other failure retries with
  backoff (5 s, 15 s, 60 s, then every 5 minutes); 401 stops until the next page
  load (the page's own session handling shows the sign-in).
- With `devices_reading` true: when saves have failed for two minutes, one
  toast per page, "Chart setup could not be saved for your devices. This chart
  is unchanged."; a skipped entry, once per instrument and page, "Drawings on
  INFY are too many to share with your devices. They stay on this chart."; a
  workspace over its limit, once per page, "This chart layout has too many
  studies to share with your devices."; a removed API key, once per page, "A
  setting on this chart holds your API key. It was not shared with your
  devices."
- The web's own chart never waits for the server: `localStorage` stays its
  working store.

## Device read API

### Endpoints

Blueprint `chart_sync_bp`, prefix `/chart-sync`, outside `/api/v1` (the device
token reaches it through the device-auth guard, not the `/api/v1` gate):

| Method | Path | Who | Purpose | Built in |
|---|---|---|---|---|
| PUT | `/chart-sync/api/state` | Session, CSRF token | The web's save | Track server-store |
| GET | `/chart-sync/api/summary` | Session | `{store_id, revision, saved_at, writer_id, devices_reading}` for the web's own bookkeeping | Track server-store |
| GET | `/chart-sync/api/state` | Session, or device with `read:charts` | The document and module manifest, with an ETag | Deferred D1 |
| GET | `/chart-sync/api/modules/<sha256>` | Session, or device with `read:charts` | One module's bytes by content hash | Deferred D1 |
| GET | `/chart-sync/api/instrument` | Device with `read:charts` only | Instrument facts an OpenScript study needs, from `get_instrument_facts` | Deferred D2 |

- The read views use `@session_or_device("read:charts")` and
  `current_username()` from `utils/device_auth/guard.py` (device-auth "Token auth
  outside `/api/v1`"). Their reply logic is built and tested now as plain
  functions (`state_reply`, `module_reply`); the deferred tasks only add the
  routes.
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
  `store_id`, the revision, `workspace_sha`, `preferences_sha`,
  `workspace_context`, the budget, the manifest digest, and each chosen entry's
  key, hash and `changed_at`. It names the exact content of the reply, so a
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

- `chart_sync_bp` has error handlers for 400, 404, 405, 413, 429 and 500 that
  answer `{"status": "error", "message": <sentence>}` (the pattern of
  `blueprints/flow.py:1001`), the 500 one after `logger.exception`.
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
| Request over 1 MiB | 413 `reason: "request_too_large"` | "This change is too large to save at once. It will be saved in parts." |
| Malformed body | 400 | "The chart setup could not be read. Reload the page and try again." |
| Rate limit | 429 | "Too many chart setup requests. Try again in a minute." |
| Anything unexpected | 500 | "The chart setup could not be saved or read. Try again in a minute." |

### Scopes and discovery (deferred D2)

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

### A module never carries the API key to a device

Every file's bytes are checked for the account's API key (decrypted with
`database.auth_db.get_api_key_for_tradingview`). A file that contains it is
listed in `skipped` with `contains_api_key` and never served, and the web says
so in the custom indicators section of its docs. The result is cached by
`(file sha256, key fingerprint)` (the first 16 hex of the key's SHA-256) in a
`LockedTTLCache`, so a regenerated key is checked again and an unchanged file
is not. OpenScript sources are checked the same way. The check is a substring
match: a key split or encoded in the source is not found, which
`docs/custom-indicators.md` states plainly ("never write your API key into an
indicator: devices that read charts get its bytes").

### `GET /chart-sync/api/modules/<sha256>`

- The path is exactly 64 lower-case hex characters, else a JSON 404.
- The server finds the current manifest entry with that hash, reads the file
  once, hashes what it read, and serves it only if the hash still matches. A file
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
`/chart-sync/api/instrument` (deferred D2), which reads the master contract and
the market calendar, never the broker session. The phone's native gateway
forwards the chart page's request with the token.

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

- Private field names, removed by the library on the web and again by the
  server at any depth.
- The account's API key, as any string value of a save and in any module's
  bytes.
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
sandboxed"). On the phone it runs inside the chart's WebView page. That page is
narrower than the web **only if the page cannot leave its bundle**: the
review found that `@expo/dom-webview` lets page code navigate the WebView to
any site, which keeps the native bridge and has no policy (no
`shouldOverrideUrlLoading` on Android, `DomWebView.kt:193-224`; no
`decidePolicyFor` and user scripts with `forMainFrameOnly: false` on iOS,
`DomWebView.swift:366-385`; the page's link guard sees only clicks,
`src/dom/web/links.ts:34`), and that `RTCPeerConnection` is outside the page's
policy. So custom JavaScript indicators load on a platform only after the app
ships the navigation lock and it passes the device test
([chart-sync-mobile.md](chart-sync-mobile.md#the-navigation-lock)); until then
that platform drops each one with "not supported on this phone yet", and
built-ins, OpenScript studies, settings and drawings still sync. With the lock
in place:

| It can | It cannot |
|---|---|
| Compute plots from the bars the chart has, with the same `api` object as on the web | See the API key: the page only ever has the placeholder `__native__` and native adds the key (`openalgo-mobile src/dom/bridge/protocol.ts:20`, `src/dom/gateway/requests.ts:77-80`); a module whose bytes hold the key is never served |
| Ask native for what the chart page may ask: history, symbol search, instrument facts, module bytes | See the device's access or refresh token: native attaches it in the gateway; the page never holds it |
| Read and change the chart page's own storage (the phone's temporary chart setup), which the next open resets | Leave its bundle: every navigation other than the exported bundle's file URL is cancelled, and messages from any other frame URL are dropped |
| See the order updates of the instrument on screen, which native filters before they reach the page | Reach any network itself: `connect-src 'none'`, no remote script, style, font, image, frame, worker or form origin (`src/dom/web/csp.ts:6-9`), and no `RTCPeerConnection` |
| Press the chart's own buttons (the page cannot tell its code from the indicator's), which open the order ticket or the confirmations native already shows | Call any `/api/v1` path outside the chart page's allowlist (`src/dom/gateway/chartRoutes.ts:48-60`), so no funds, holdings or books |
| | Place an order without the trader: native marks the page "custom code" from what it serves (before `chart.init` whenever the setup lists an indicator module, and on any module request), never from what the page reports; while marked, a trade opens the ticket even with one-tap on, and links from the page are refused |
| | Touch the server: devices only download bytes, by hash |

OpenScript studies are programs interpreted by `openalgo-script`, which has no
`eval`; they run with no new permission and no policy change, and do not mark
the page.

### Threats

| Threat | Mitigation |
|---|---|
| A device writes or corrupts the setup | No device write route; PUT is session plus CSRF |
| A stolen device token reads the setup and the trader's indicator sources | Scope-limited, 15-minute token, listed and revocable on Connected devices; the setup holds no secrets by construction; module bytes holding the API key are never served |
| A stale browser tab overwrites the setup | Saves need a visible page and trader input since load; pending saves are dropped when another browser saved since |
| Two saves race | Compare-and-set on the head revision; tested at the write and under real threads |
| A document crafted to exhaust the server | 1 MiB before parsing; node, depth and count limits on an iterative walk; `RecursionError` refused; per-entry rows so no save parses what is stored |
| Ordinary data breaking every save | Lone surrogates stored escaped; oversize entries skipped, not refused; drawings over budget evicted, never refused |
| A document carrying secrets to devices | Private names and the API key removed on the server; the library also removes the names on the web; alerts removed |
| A swapped module between listing and download | The download re-hashes the bytes it serves; the app verifies the hash it asked for |
| Path tricks in module names | Name patterns, exact-hash lookup, no links, no path outside the folders |
| An indicator escaping the phone's chart page | The navigation lock and the device test gate custom JavaScript per platform; no WebRTC; native decides one-tap and links from what it served |
| An indicator reading the day's order flow | Native passes the chart page only the order updates of the instrument on screen |
| An untrusted indicator from the internet | Runs as above with no key, no token, no network; documented in `docs/custom-indicators.md` |
| A restored or replaced store misleading clients | `store_id` and a content-addressed ETag; browsers re-run the first run when it changes |

## Runtime constraints

- **Eventlet default, gthread opt-in, development server:** no `asyncio`, no
  threads, no executors. The write's race handling is the compare-and-set
  `UPDATE`, which is correct in all three; the quiet path (no device, no save)
  is unchanged for every other route.
- **Cost on the single worker:** one request is at most 1 MiB, parsed once,
  walked iteratively with the private-name normaliser memoised
  (`functools.lru_cache`, 4,096 names); a save writes only the rows it names; a
  read joins stored texts; gzip runs once per ETag on at most the budget.
  Stored drawings are at most 8 MiB per user.
- **The write lock** of `openalgo.db` is held only from the head's
  compare-and-set to the commit, for the rows of one request, so other writers
  (which wait in 100 ms steps, `database/__init__.py`) are not held up by the
  size of the store.
- **Caches:** the module hash cache, the API-key check cache and the gzip reply
  cache are `LockedTTLCache`s with `get_or_load`; no bare `cachetools` cache.
- **File descriptors:** one NullPool engine with its session released by the
  app teardown; module files opened with `with` and closed before the response
  is built (bytes, not a file stream, at most 256 KiB). Run `fd-audit` on the
  change.
- **No ZeroMQ, no WebSocket proxy change:** sync on open is a plain request.

## Migration and backwards compatibility

- `upgrade/migrate_chart_sync.py` creates `chart_sync_state` and
  `chart_sync_drawings` with their index; idempotent (`sqlite_master`),
  `--status`, nothing to backfill (browsers upload on their next `/trading`
  open), registered in `MIGRATIONS` and `REQUIRED_MIGRATIONS` at the end of the
  list (after device-auth's entry once both are merged). `init_db()` also
  creates them at startup.
- Web `/trading`: behaviour unchanged for a trader without a device; one PUT a
  few seconds after a configuration change (more than one only for a large
  first run), and one GET of the summary on a page load that follows an unsent
  change.
- nginx: nothing to change. The design fits the 1 MiB default; `update.sh`
  is not edited.
- `/api/v1/chart`: unchanged, still API-key only and "not for devices".
- `/custom-indicators/*` and `/openscript/*` web routes: unchanged.
- A downgrade leaves two unused tables; an older app ignores the new discovery
  block; an app on an older server (no `chart_sync` in discovery) keeps its own
  chart as today.

## Remote MCP stays as it is

Device-auth decision 11. Chart sync changes no file of Remote MCP
(`utils/oauth_*.py`, `database/oauth_db.py`, `blueprints/mcp_http.py`,
`blueprints/mcp_oauth.py`), adds no scope to MCP's authorization-server
metadata, and accepts no MCP token:

- now (track server-store): a test pins those files unchanged against the
  merge base, as device-auth's `test_device_auth_tokens` does, and one checks
  `/.well-known/oauth-authorization-server`'s `scopes_supported` is exactly
  MCP's set, without `read:charts`;
- deferred D1 and D2: an MCP access token (same signing keys, `aud`
  `MCP_PUBLIC_URL/mcp`) is refused on `GET /chart-sync/api/state`,
  `/modules/<sha256>` and `/instrument`; a device token with `read:charts` is
  refused on `/mcp`; the existing MCP test files run unchanged in the final
  verification.

## Tests

The plan lists them task by task. In short: the document checks (each limit,
private names and the API key at every depth, alerts and view removed,
non-finite numbers refused, a lone surrogate stored, deep nesting refused with
400); the merge rules (replace keeps unmentioned entries, `null` deletes,
first run adds only missing entries and lists kept ones, mirror deletes what
`present` lacks, `changed_at` only on change, an unchanged save keeps the
revision, eviction and pruning, a drawings budget never refusing a workspace);
the compare-and-set race staged at the write and under gthread threads; the
state reply (budget order, ETag content, 304 reading no document, gzip,
`store_id`); every route with session, without a session, with an
`Authorization` header, over 1 MiB, malformed, rate-limited and failing, in the
API's shape; module hashing, the API-key check, the edit race, links and
limits; the migration twice; MCP unchanged; on the web, the builder (contexts,
`stripView`, per-pane fallbacks, storage entries, splitting), the save rules
(configuration signals only, no PUT on a wheel zoom, a pan or a pane focus,
debounce, unchanged body, hidden tab, no input, pending after close, first run
in parts, a replaced store, no toast while `devices_reading` is false) and the
`/trading` wiring.

## Ownership

| Area | Source | Track |
|---|---|---|
| Document checks, canonical JSON, private names, API-key removal | `utils/chart_sync/document.py` | server-store |
| Persistence | `database/chart_sync_db.py` | server-store |
| Merge, revision, store id, pruning, state reply, ETag, gzip | `services/chart_sync_service.py` | server-store |
| Web routes, error handlers | `blueprints/chart_sync.py`, `app.py` | server-store |
| Migration | `upgrade/migrate_chart_sync.py`, `upgrade/migrate_all.py` | server-store |
| Module manifest, API-key check, module reply | `services/chart_sync_modules.py` | server-modules |
| Module docs for devices | `docs/custom-indicators.md`, `docs/openscript.md` | server-modules |
| Web builder and saves | `frontend/src/lib/trading/chartSync.ts`, `frontend/src/api/chartSync.ts`, `frontend/src/hooks/useChartSync.ts`, `frontend/src/pages/Trading.tsx` | web |
| Terminal and grid listings, setup signal | `frontend/src/lib/trading/terminal.ts`, `workspaceState.ts`, `preparedGrid.ts`, `frontend/src/components/trading/ChartPane.tsx` | web |
| Device read routes, instrument route, scope, clients, discovery, `devices_reading` | `blueprints/chart_sync.py`, `utils/device_auth/scopes.py`, `utils/device_auth/clients.py`, `blueprints/device_oauth.py`, `services/chart_sync_service.py` | Deferred D1 to D4 |

## Deferred until device sign-in merges

These need `utils/device_auth/guard.py`, the scope catalogue, the clients and
the grant store, which `feat/device-auth` builds; they start once it is merged
into `feat/chart-sync`, and each only wires finished pieces together:

- **D1. Device read routes:** `GET /chart-sync/api/state` and
  `GET /chart-sync/api/modules/<sha256>` with `@session_or_device("read:charts")`,
  calling `state_reply` and `module_reply`; device, MCP-token and API-key tests.
- **D2. Charts becomes a permission:** `read:charts` grantable and default
  ticked, both clients' defaults, discovery's `chart_sync` block, the
  device-only `GET /chart-sync/api/instrument`, MCP discovery unchanged, a
  device token refused on `/mcp`.
- **D3. `devices_reading`:** the summary and the PUT reply report whether any
  live grant of the user holds `read:charts`, which turns on the web's chart
  sync toasts and the "Send this browser's charts to your devices" entry.
- **D4. Device sign-in documents:** `docs/prd/device-auth.md` scope table
  (`read:charts` Grantable) and its follow-up section pointing here.

## Open points for the owner

1. **Custom JavaScript indicators on phones in 0.2.0.** They load only on a
   platform where the navigation lock (a patch to `@expo/dom-webview`) passes
   the device test. The design's recommendation: ship 0.2.0 without them on any
   platform that has not passed by the release build, with built-ins,
   OpenScript studies, settings and drawings syncing everywhere.
2. **One-tap and links with custom code.** While a custom indicator is on the
   phone's chart, one-tap opens the ticket and links from the chart page are
   refused (decided by native). Keeping links with a confirm that shows the
   host is the alternative.
3. **"Send this browser's charts to your devices"** in `/trading`'s layout
   menu, shown only once a device can read charts. The alternative is a button
   on the Connected devices page.
4. **Which web chart the phone uses.** The design takes the first chart of the
   web's layout (`p0`), which stays put; the alternative is the chart selected
   on the web, which changes with every click there.
5. **What "opens" means.** The design resets the phone's temporary changes on a
   cold start and on a return to the app after two minutes or more in the
   background; a quick glance at a notification does not reset a drawing in
   progress, and a web change found then is applied at the next open.
6. **Several browsers and pruning.** The phone follows the browser changed
   last; drawings merge per instrument and context; empty documents go after 30
   days, a named workspace not on screen for 90 days goes, and beyond 8 MiB the
   oldest drawings are evicted from the server copy (never from a browser).

## Review resolution

The independent review of `aa66d9ca5` raised 29 findings; several are the same
defect seen from two angles and share one change. Every finding is accepted;
where the evidence differed from the finding, the note says so.

| # | Finding | Resolution | Where |
|---|---|---|---|
| 1 | One-tap guard trusts a flag the page reports about itself | Accepted. Native marks the page epoch "custom code" before posting `chart.init` whenever the setup lists an indicator module, and on any `/native/chart-module/` request; the flag is never read from the page; while set, a trade opens the ticket and links are refused. Verified: `ready` is sent only after `probeCsp` (`ChartDom.tsx:139-148`), one-tap places MARKET with no confirm (`useChartIntents.ts:147-152`, `useOneTap.ts:166-215`), lots up to 9999 (`schemas.ts:111`) | [Indicator code on a device](#indicator-code-on-a-device); mobile "What the code can and cannot reach", M7, M11 |
| 2 | Indicator code can navigate the WebView away and keep the bridge | Accepted, verified in `DomWebView.kt:193-224` and `DomWebView.swift:366-385`. A patched `@expo/dom-webview` cancels every navigation other than the bundle's file URL and drops messages from other frame URLs; the chart prelude removes `RTCPeerConnection`; M2 gains the navigation and WebRTC cases; custom JS ships per platform only after they pass (open point 1) | [Indicator code on a device](#indicator-code-on-a-device); mobile "The navigation lock", M2, M9a |
| 3 | Module bytes can carry the API key to devices | Accepted. The manifest skips any file containing the account's decrypted API key (`contains_api_key`), cached by hash and key fingerprint; the save removes the key from string values; the phone's module cache moves out of backups | [A module never carries the API key](#a-module-never-carries-the-api-key-to-a-device); plan B2, A1; mobile "Storing" |
| 4 | The chart socket hands every order update to page code | Accepted. Native passes the chart page only the order updates of the instrument on screen; the contract table says so | [Indicator code on a device](#indicator-code-on-a-device); mobile M7b |
| 5 | Size limits do not fit the default Ubuntu nginx | Accepted (same defect as 16 and 24). Server cap 1 MiB per request, web requests at most 768 KiB, first runs and large saves split and chained on the revision, one drawings document at most 512 KiB, any 413 means "split further", no toast while `devices_reading` is false | [Limits](#limits); [What a save contains](#what-a-save-contains); [Failures](#failures) |
| 6 | Lone surrogates and deep nesting break every save | Accepted, both reproduced (`UnicodeEncodeError` with `ensure_ascii=False`, `RecursionError` at 100,000 `[`). Canonical JSON is stored with `ensure_ascii=True`; `RecursionError` is a 400; both are task A1 tests | [Limits](#limits); plan A1 |
| 7 | The synced workspace carries the web's view | Accepted. The builder runs each pane's chart through `stripView` before fingerprinting and upload; the server also removes `viewport` and `barSpacing` | [What a save contains](#what-a-save-contains); plan C2, A1 |
| 8 | Drawings keyed by pane id mix two stores | Accepted (same as 29). Drawings are keyed by context (`grid`, `ws:<hex>`, `draft`), then pane, then instrument; the document names the on-screen context; the phone projects it with `grid` as fallback | [Contexts](#contexts) |
| 9 | Capture is all-or-nothing | Accepted. Capture per pane with fallbacks (last good capture, stored preferences, catalogue snapshot); drawings come from storage whatever the capture does; capture refusals are not failures | [What a save contains](#what-a-save-contains) |
| 10 | Nothing tells clients the store was replaced | Accepted (same as 19). `store_id` minted with the head row, in the document, the PUT reply and the summary; the ETag is content-addressed; a browser whose acknowledged `store_id` differs, or whose revision is above the server's, re-runs the first run | [The document](#the-document); [When it saves](#when-it-saves) |
| 11 | Stored drawings only grow and every limit refuses the whole save | Accepted (same as 17). Limits count non-empty entries only; `null` deletes; empty entries pruned after 30 days and unused contexts after 90; oversize entries skipped and reported; over budget the oldest are evicted; first runs split | [Limits](#limits); [Merge rules](#merge-rules) |
| 12 | `first_run` onto another browser's setup marks unsent entries as sent | Accepted. The reply lists `taken`, `kept` and `skipped`; `:sent` records only `taken`; kept entries go up with that browser's next `replace` | [Merge rules](#merge-rules); [Several browsers](#several-browsers) |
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
