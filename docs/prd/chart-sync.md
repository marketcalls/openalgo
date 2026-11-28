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

The implementation plan is [chart-sync-plan.md](chart-sync-plan.md). The app
side is [chart-sync-mobile.md](chart-sync-mobile.md), which the mobile
repository adopts as its own design. The device sign-in this builds on is
[device-auth.md](device-auth.md) (its
[Follow-up: chart sync](device-auth.md#follow-up-chart-sync) section lists what
it reserved for this feature).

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

## Goals

- A trader who opens the app sees the studies, chart type, chart settings and
  drawings they last set on the web, within one request of opening it.
- An unchanged setup costs one small reply per app open (`304 Not Modified`).
- Traders lose nothing: what each browser already holds is uploaded the first
  time `/trading` opens after the upgrade, and no upload removes drawings a
  browser does not know about.
- The trader's custom indicators and OpenScript studies run on the phone,
  fetched by content hash, so the app downloads each version once and can
  prove it got the bytes the server listed.
- Indicator code on the phone can reach less than it can on the web, and never
  the API key or the device's tokens.
- Nothing changes for web `/trading` behaviour, for API-key clients, for
  `/api/v1/chart`, or for installs that never sign in a device.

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
Browser /trading                 OpenAlgo (Flask)                          Phone
 trader changes a study  ---->|
 (localStorage as today)      |
 2 s later: build document    |
 PUT /chart-sync/api/state -->|  merge, revision 42, store
 (session + CSRF)             |
                              |<--- GET /chart-sync/api/state ------------- app opens
                              |     Authorization: Bearer (read:charts)
                              |     If-None-Match: "cs1-41-9a0c..."
                              |---- 200 document + module manifest ------>  stores it,
                              |     ETag: "cs1-42-9a0c..."                   resets the chart
                              |                                             to it
                              |<--- GET /chart-sync/api/modules/<sha256> -- only hashes it
                              |---- bytes (immutable) ------------------->  does not have
                              |
                              |<--- GET /chart-sync/api/state ------------- next open
                              |---- 304 (no body) ----------------------->  resets the chart
                                                                            from its copy
```

## What the web keeps today

The research behind the format. Line numbers are at `c17a4c263`.

### Per pane, in `localStorage`

Each chart of the `/trading` grid is a `TradingTerminal` with its own
namespace, `oa-trading-p<N>` (`frontend/src/components/trading/ChartPane.tsx:621`,
`frontend/src/lib/trading/terminal.ts:1541`). Every read and write goes through
`lsGet`/`lsSet` (`terminal.ts:1601-1635`), which use the terminal's pluggable
`preferences` store when one is given (`terminal.ts:859-860, 1542`) and
`localStorage` otherwise; pane `-p0` also falls back once to a pre-namespacing
key (`terminal.ts:1607`). Each `lsSet` that changes a value calls the page's
`onWorkspaceChange` (`terminal.ts:1614, 1624-1633`), as does every successful
history load (`terminal.ts:6967`).

| Key `oa-trading-p<N>-…` | Written at | Holds |
|---|---|---|
| `symbol` | `terminal.ts:7087` | `{"symbol","exchange"}` |
| `interval`, `ctype`, `range`, `product` | `7181`, `7196`, `7314`, `7206` | Interval, chart type, history range, order product |
| `indicators` | `5021` | `{"version":2,"indicators":[IndicatorState]}`, read by `indicatorTemplates.ts:45-74` |
| `chartsettings` | `4923` | Flat map of the settings dialog's non-default values, applied to the engine |
| `grid`, `vol`, `magnet`, `magnet-mode`, `stay` | `4958, 5657`, `5683`, `3711-3712`, `3725` | Grid lines (`"11"`), volume, drawing magnet and stay-in-drawing |
| `comparisons` | `5235, 5341` | `{"items","mode","scale"}` |
| `transforms`, `panes-folded` | `3029`, `4028-4034` | Renko and similar choices per instrument, folded study panes |
| `draw:<EX>:<SYM>` | `2955-2963` | One drawings document per instrument (`drawingScope.ts:54-59`); the old unscoped `draw` entry is filed under its instrument once (`drawingScope.ts:97-104`) |
| `alerts` | `4300` | Alerts document; its runtime copy goes to `oa-trading-alert-runtime:…` (`alertRuntime.ts:52-58`) |

`restoreChartTools` reads them back at construction (`terminal.ts:2857-2910`).

### Per page and per browser

`frontend/src/pages/Trading.tsx:133-143`: the layout preset
`oa-trading-layout` (one of seven, up to eight panes,
`frontend/src/lib/chart/layouts.tsx:28-75`), the link settings
`oa-trading-sync`, the open panel, one-click `oa-trading-armed`, the folded
rail; `oa-trading-layout-sizes` for dragged grid weights
(`lib/trading/gridSizes.ts:30`); interval favourites `openalgo-chart-timeframes`
in the library's own format (`lib/trading/timeframePreferences.ts:13-17`);
indicator favourites and recents (`components/trading/IndicatorPickerDialog.tsx:44-45`).

### Named workspaces, in IndexedDB

Named layouts and indicator templates are a `WorkspaceRepository` catalogue in
IndexedDB, namespace `oa-trading:<account>`
(`frontend/src/hooks/useChartWorkspaceCatalog.ts:33-36, 85`). Saving one calls
`captureWorkspace()` (`Trading.tsx:996-1013`): every pane's
`captureWorkspacePane` (`terminal.ts:5053-5103`, the engine's `chart.getState()`
with the current instrument's drawings) assembled by `capturePresetWorkspace`
(`lib/trading/workspaceGrid.ts:40-88`) into the library's `WorkspacePayload`.
Autosave debounces it by 600 ms (`hooks/useWorkspaceAutosave.ts:101-123`). A
named workspace opens each pane on a detached preference map built from its
`WorkspacePane` (`lib/trading/workspaceState.ts:23-52`), which is the exact
mapping from the library's pane to the terminal's keys.

### Custom indicators and OpenScript

- Custom indicators are `strategies/indicators/*.js` ES modules
  (`export default function (api)`, calling `api.registerIndicator`,
  `docs/custom-indicators.md:73-74, 125-146`). `blueprints/custom_indicators.py`
  lists them as `{file, mtime}` (`:47-75`) and serves each as
  `text/javascript` (`:78-104`), session only. The chart imports
  `/custom-indicators/<file>?v=<mtime>` (`lib/trading/customIndicators.ts:297-298, 332`)
  and wraps `registerIndicator` with its own checks (`:118-161, 365-418`). They
  are not sandboxed on the web (CLAUDE.md, "Custom chart indicators").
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
  into one (`widgetPane`, `:73-81`; `migrateWidgetWorkspace`,
  `src/workspace/documents.ts:575-588`). A saved layout naming a study that is
  not registered is refused whole (`src/widget/widget-persist.ts:179-183, 194-219`).

### The phone's chart

The app builds the widget with `persist: 'chart'`, `drawingScope: 'instrument'`
and a bridged asynchronous storage (`openalgo-mobile src/dom/chart/widgetOptions.ts:17, 51-75`,
`src/dom/chart/ChartDom.tsx:152-161`); the native side keeps `chartDrawings:<EX>:<SYM>`
and `chartPrefs:<key>` records (`src/dom/gateway/chartStorage.ts:13-28`), at
most 1,500,000 bytes and 2,000 records (`src/dom/gateway/domStorage.ts:14-16`),
1,000,000 per value (`src/dom/bridge/schemas.ts:19-20`). Its page runs under
`script-src 'self'; connect-src 'none'` (`src/dom/web/csp.ts:6-9`). See
[chart-sync-mobile.md](chart-sync-mobile.md).

## The server format

### Decision

**The server stores one versioned chart-setup document per user, built from
the library's own portable formats: the web's on-screen grid as a
`WorkspacePayload` (openalgo-charts workspace version 1), the drawings of every
instrument as `DrawingsDocument`s keyed by pane and by the library's
instrument key, and the interval favourites in the library's timeframe
format.** The envelope around them (`openalgo.chart-setup`, version 1) is
OpenAlgo's; everything inside is the library's.

Why:

- **Both sides already speak it, through library code.** The terminal produces
  a `WorkspacePayload` for named workspaces today (`captureWorkspace`,
  `Trading.tsx:996-1013`) and opens one (`workspaceState.ts:23-52`). The widget
  opens a `WorkspacePane` with `restorePane` and produces one with `widgetPane`.
  Mapping web to phone is therefore library-to-library: the app copies a pane
  into a `WidgetState` the way `restorePane` does, and no OpenAlgo code
  translates chart internals.
- **Validation and secret stripping come with it.** `parseWorkspacePayload` is
  the strict reader both clients already ship, with size limits, and it drops
  `apikey`, `token`, `armed`, `oneclick`, `orders`, `positions` and the other
  private names. The server repeats the size and private-name checks in Python
  so a document that skipped the library cannot store them either.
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

### The document

What `GET /chart-sync/api/state` returns inside the API's envelope (the PUT
body is shown under [Web write path](#web-write-path)):

```json
{
  "status": "success",
  "data": {
    "format": "openalgo.chart-setup",
    "version": 1,
    "revision": 42,
    "saved_at": "2026-11-28T11:12:40Z",
    "writer": { "library": "2.7.5", "openalgo": "2.0.3.7" },
    "workspace": {
      "layout": { "preset": "cols2", "rows": 1, "columns": 2,
                  "slots": [ { "paneId": "p0", "row": 0, "column": 0, "rowSpan": 1, "columnSpan": 1 },
                             { "paneId": "p1", "row": 0, "column": 1, "rowSpan": 1, "columnSpan": 1 } ],
                  "rowWeights": [1], "columnWeights": [1, 1] },
      "activePaneId": "p0",
      "sync": { "crosshair": true, "viewport": true, "symbol": false, "interval": false },
      "panes": [
        { "id": "p0", "symbol": "NIFTY", "exchange": "NSE_INDEX", "interval": "5m",
          "chartType": "candlestick",
          "chart": { "version": 1, "indicators": [
              { "instanceId": "i1", "indicatorId": "ema", "paneIndex": 0, "visible": true,
                "settings": { "length": 20, "ema:color": "#2962ff" } },
              { "instanceId": "i2", "indicatorId": "openscript:rsi_div", "paneIndex": 1,
                "settings": { "length": 14 } },
              { "instanceId": "i3", "indicatorId": "vwap_bands", "paneIndex": 0, "settings": {} } ],
            "panes": [ { "weight": 3 }, { "weight": 1 } ], "grid": { "vertLines": false, "horzLines": true } },
          "settings": { "canvas.grid.vertLines": false },
          "volume": true, "magnet": "weak", "stay": false,
          "comparisons": [], "comparisonMode": "price" }
      ]
    },
    "drawings": {
      "p0": { "NSE_INDEX:NIFTY": { "version": 2, "drawings": [ { "id": "d81736000017", "tool": "trendline",
                "points": [ { "time": 1764300600, "price": 26120 }, { "time": 1764318600, "price": 26240 } ],
                "style": { "color": "#f23645", "lineWidth": 2 }, "paneIndex": 0, "zIndex": 1 } ] },
              "NSE:INFY": { "version": 2, "drawings": [] } }
    },
    "drawings_changed": { "p0": { "NSE_INDEX:NIFTY": "2026-11-28T11:12:40Z", "NSE:INFY": "2026-11-20T04:01:13Z" } },
    "preferences": { "timeframes": { "version": 1, "favorites": ["1m", "5m", "15m", "1h", "D"], "custom": [] } },
    "modules": {
      "indicators": [ { "file": "vwap_bands.js", "sha256": "4f3c…64 hex…", "bytes": 4120 } ],
      "openscript": [ { "file": "rsi_div.oscript", "id": "openscript:rsi_div", "sha256": "b0e1…", "bytes": 2210 } ],
      "skipped": [ { "file": "huge.js", "reason": "too_large" } ]
    }
  }
}
```

Field rules:

- **`revision`** starts at 1 with the first save and grows by exactly one with
  every stored change. `0` with `workspace: null`, empty `drawings` and empty
  `preferences` means nothing has been saved yet.
- **`saved_at`, `drawings_changed`** are server time, UTC. `drawings_changed`
  is when the server last saw that entry's content change; the phone uses it to
  choose which instruments fit in its storage first.
- **`workspace`** is what `/trading` shows: its grid, link settings and every
  pane, through `parseWorkspacePayload`. Each pane's `chart.drawings` and
  `chart.alerts` are removed: drawings live in `drawings`, alerts are not
  synced.
- **`drawings[paneId][instrumentKey]`** is the library's drawings document for
  that instrument in that pane, migrated to version 2 or 3. An empty document is
  kept: it records that the trader cleared that instrument (the terminal keeps
  emptied entries for the same reason, `terminal.ts:2948-2963`). Entries of
  panes that are not in the current layout stay stored, because the terminal
  keeps those panes' storage and they come back when the grid grows; devices
  use only the panes in `workspace.panes`.
- **`preferences.timeframes`** is the library's timeframe document. No other
  preference is accepted in version 1.
- **`modules`** is computed on each request from the files on disk (see
  [Modules for devices](#modules-for-devices)); it is not stored.

### From the web, to the phone

| Web (`/trading`) | Document | Phone widget (`oac-widget:chart:…`) |
|---|---|---|
| Layout preset and weights (`Trading.tsx:258, 806`, `gridSizes.ts:30`) | `workspace.layout` | Not used (one chart); a TV grid uses it |
| Link settings (`Trading.tsx:886`) | `workspace.sync` | Not used |
| `-symbol` | `panes[i].symbol`, `exchange` | `state.symbol`, `exchange`; the widget still opens on the instrument the trader tapped and drops the saved view (`src/widget/widget-persist.ts:194-200`) |
| `-interval`, `-ctype` | `panes[i].interval`, `chartType` | `state.interval`, `chartType`; an unknown chart type becomes candlestick |
| `-indicators` | `panes[i].chart.indicators` | `state.chart.indicators`, less any study the phone cannot run |
| `-chartsettings`, `-grid` | Applied to the engine, so present in `panes[i].chart` (settings blocks, grid, study panes); the flat map also in `panes[i].settings` | `state.chart`; `settings` is not read |
| `-magnet`, `-magnet-mode`, `-stay` | `panes[i].magnet`, `stay` | `state.rail.magnet`, `stay` |
| `-vol`, `-comparisons` | `panes[i].volume`, `comparisons`, `comparisonMode` | Not shown |
| `-draw:<EX>:<SYM>` | `drawings[paneId]["<EX>:<SYM>"]` | `drawings:<EX>:<SYM in capitals>` (see the projection rule in [chart-sync-mobile.md](chart-sync-mobile.md#which-pane-and-which-drawings)) |
| `openalgo-chart-timeframes` | `preferences.timeframes` | `timeframes` |
| `-alerts`, `-product`, `-range`, `-transforms`, `-panes-folded`, one-click, panels, favourites, drafts | Not synced | Not touched |

### Limits

| What | Limit | Why |
|---|---|---|
| PUT body | 8 MiB | Bounds one request; a normal save sends the workspace and only the drawings that changed |
| `workspace` serialized | 5 MiB, 100,000 nodes, depth 32, 16 panes, 256 studies per pane | The library's own limits, so whatever the server stores every client can parse |
| Pane ids in `drawings` | 16 | The library's pane limit |
| Instruments per pane | 2,000 | The phone's record limit per area |
| One drawings document | 1,000,000 bytes | The phone's bridge value limit |
| Stored document | 32 MiB | 16 panes of the above would exceed it only by abuse; a save that would pass it is refused with a sentence |
| `preferences` | 64 KiB, known keys only | |
| Instrument key | 1 to 200 characters of `encodeURIComponent` output, at most one colon separating exchange and symbol | The key is the library's; anything else is not an instrument |
| Strings, numbers | Finite JSON numbers; no NaN, no Infinity | Python's `json` would otherwise accept them |

Private names are removed at any depth, compared as the library compares them
(lower case, everything outside `[a-z0-9_]` dropped, underscores dropped), with
the library's list. The count removed is logged once per save at WARNING; the
save still succeeds, because a trader's sync must not stop over an input named
`token` in an indicator's settings.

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

One table in `db/openalgo.db`, `database/chart_sync_db.py` (engine from
`database.engine_factory.create_db_engine()`, NullPool, the module's
`db_session` registered in `utils/db_sessions` for the app teardown):

`chart_sync_state`:

| Column | Type | Notes |
|---|---|---|
| `username` | String(255), primary key | The session user or the token's `sub` |
| `revision` | Integer, not null | Compare-and-set on every write |
| `document` | Text, not null | Canonical JSON of `{workspace, drawings, preferences}` |
| `drawings_index` | Text, not null | `{paneId: {instrumentKey: {"sha256", "changed_at"}}}` |
| `document_bytes` | Integer | |
| `writer_id` | String(32) | The browser that saved last (random id, see below) |
| `writer_library`, `writer_openalgo` | String(16) | |
| `created_at`, `updated_at` | DateTime (UTC) | |

Nothing in it is secret (the private names are removed before storage), so no
column is Fernet-encrypted and pepper rotation does not touch it.

### Merge rules

A save carries a `mode`:

- **`replace`** (every save after the first): `workspace` and `preferences`
  replace the stored ones; each `drawings[pane][instrument]` entry in the body
  replaces the stored entry; stored entries the body does not mention are kept.
  An entry whose content hash changed gets `changed_at` now.
- **`first_run`** (the first save a browser makes): when nothing is stored,
  everything is stored as in `replace`. When a setup is already stored, the
  workspace and preferences are kept and only drawing entries the server does
  not have are added. The reply says which (`"applied": "all"` or
  `"drawings_only"`). Opening a second browser therefore never changes what the
  phone shows; only a change the trader makes there does.

The write is a read, a merge and a compare-and-set `UPDATE … WHERE username = ?
AND revision = ?` (an `INSERT` for the first row). A lost race re-reads and
merges again, up to three times, then answers 409 "The chart setup was saved
from another window at the same moment. It will be saved again with your next
change." Two saves can never both win the same revision, under eventlet, gthread
or the development server.

### Several browsers

Each browser has a random writer id (`oa-chart-sync:<account>:writer`). The
server holds what was saved last: the phone shows the setup of the browser the
trader last changed a chart in, plus every instrument's drawings from any
browser that saved them, latest save per instrument. A background tab never
overwrites a newer setup by itself (the save rules below). Web-to-web sync is an
open point for the owner.

## Web write path

### What a save contains

`frontend/src/lib/trading/chartSync.ts` (pure, no network) builds the body from
what `/trading` already produces:

1. `workspace`: `captureWorkspace()` (`Trading.tsx:996-1013`), the same capture
   named workspaces save, with each pane's `chart.drawings` moved out and
   `chart.alerts` deleted, then `parseWorkspacePayload`.
2. `drawings`: for each pane on screen, every `draw:` entry of its preference
   store, through a new terminal method `storedDrawingEntries()` (it lists the
   `localStorage` keys under `oa-trading-p<N>-draw:`, or the entries of a named
   workspace's detached map). The current instrument's entry is taken from the
   capture, which is newer than storage. A 1.9.x array is migrated with
   `migrateDrawings` first, so the server never holds one.
3. `preferences.timeframes`: `chartTimeframePreferences()` in the library's
   format.
4. Per-entry fingerprints: only entries whose text differs from what this
   browser last had acknowledged are sent (`oa-chart-sync:<account>:sent`, a
   short hash per entry). The workspace is always sent; it is small.

```json
{ "mode": "replace", "base_revision": 41, "writer": "q2Jx0bE1n9wYxk3a",
  "library": "2.7.5", "workspace": { … }, "drawings": { "p0": { "NSE:INFY": { … } } },
  "preferences": { "timeframes": { … } } }
```

Reply `200 {"status":"success","data":{"revision":42,"saved_at":"…","applied":"all"}}`.

### When it saves

`frontend/src/hooks/useChartSync.ts`, wired to the same `onWorkspaceChange`
callback named-workspace autosave already uses (`Trading.tsx:1595, 1654`):

- **Debounced:** 2 s after the last change, at most one save in flight, a
  change during a save schedules one more. Market data never starts a timer
  (the callback fires on configuration changes and history loads only).
- **Only real changes:** the built body is compared with the last acknowledged
  one; equal means no request. Every history load calls `onWorkspaceChange`
  (`terminal.ts:6967`), so this comparison is what keeps opening `/trading` from
  writing.
- **Only from the tab the trader is using:** a `replace` is sent only while the
  page is visible and after a pointer or key input on it since it loaded. A
  stale tab left open since yesterday cannot overwrite today's setup by itself.
- **Not while it cannot capture:** `captureWorkspace` refuses during loading,
  replay and an unavailable history; the save waits for the next change, or
  retries every 5 s up to six times.
- **At close:** an unsent change sets `oa-chart-sync:<account>:pending`. The
  next `/trading` open reads `GET /chart-sync/api/summary`; when the server's
  revision is still the one this browser last acknowledged, it sends the save
  without waiting for input; when another browser has saved since, the pending
  change is dropped, because the other browser's later change wins.

### First-run upload

The first time `/trading` opens in a browser after the upgrade (no
`oa-chart-sync:<account>:ack`), the hook waits until every pane can be
captured, then sends `mode: "first_run"` with every drawings entry of every pane
on screen, without waiting for input. Nothing is lost: when the server is
empty, this browser's setup becomes the setup; when another browser already
saved, only the instruments the server lacks are added. Drawings in panes that
are not on screen (an eight-chart grid used once) are uploaded when that pane
next opens.

### Failures

No toast for a failed save that a later one repairs. When saves have failed for
two minutes, one toast per page: "Chart setup could not be saved for your
devices. This chart is unchanged." A 413 says which limit was passed
("This chart has more drawings than can be shared with your devices. Remove
some from instruments you no longer chart."). The web's own chart never waits
for the server: `localStorage` stays its working store.

## Device read API

### Endpoints

Blueprint `chart_sync_bp`, prefix `/chart-sync`, outside `/api/v1` (the device
token reaches it through the device-auth guard, not the `/api/v1` gate):

| Method | Path | Who | Purpose |
|---|---|---|---|
| GET | `/chart-sync/api/state` | Session, or device with `read:charts` | The document and module manifest, with an ETag |
| PUT | `/chart-sync/api/state` | Session, CSRF token | The web's save |
| GET | `/chart-sync/api/summary` | Session | `{revision, saved_at, writer_id}` for the web's own bookkeeping |
| GET | `/chart-sync/api/modules/<sha256>` | Session, or device with `read:charts` | One module's bytes by content hash |
| GET | `/openscript/instrument` | Session, or device with `read:charts` (changed) | Instrument facts an OpenScript study needs |

The read views use `@session_or_device("read:charts")` and
`current_username()` from `utils/device_auth/guard.py` (device-auth "Token auth
outside `/api/v1`"): a request with a Bearer header is decided by the token
alone, a cookie beside it ignored; one without goes through
`check_session_validity` exactly as today. The PUT and the summary keep
`@check_session_validity` and the global CSRF protection; a Bearer header on
them is refused with 403 "Signed-in devices cannot change the chart setup. It
comes from OpenAlgo web." `write:charts` stays reserved.

### `GET /chart-sync/api/state`

- `If-None-Match` is read as RFC 9110 says for GET: a list of entity tags
  compared weakly, `*` matching any current state.
- The ETag is `"cs1-<revision>-<manifest16>"`: the revision, and the first 16
  hex characters of the SHA-256 of the manifest (sorted file names with their
  hashes). Editing an indicator file changes the ETag without a web save.
- A match answers `304` with the ETag and no body, after reading only the
  stored revision and listing the two folders; the document column is not read.
- Otherwise `200` with the document. The stored canonical JSON is placed into
  the reply as text, not parsed and re-serialized.
- Headers: `Cache-Control: private, no-cache`, `Vary: Authorization, Cookie`,
  `X-Content-Type-Options: nosniff`.
- Nothing saved yet: `200` with revision 0, `workspace: null` and the manifest,
  so a phone can still load the trader's indicators.

Refusals, all in the API's shape with the device-auth OAuth fields on the token
path:

| Case | Status | Sentence |
|---|---|---|
| Token without `read:charts` | 403 `insufficient_scope`, `scope="read:charts"` | "This device was not allowed to read charts. Sign it out and sign it in again with Charts ticked." |
| Device sign-in off, bad or revoked token | 401 | The guard's own sentences (device-auth) |
| No session, no token | 401 `{"error": "session_expired"}` | As every session JSON route (`utils/session.py:446-485`) |
| Rate limit | 429 | "Too many chart setup requests. Try again in a minute." |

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
  "instrument_endpoint": "https://demo.openalgo.in/openscript/instrument"
}
```

  built from the address the device used, like every other discovery URL. The
  app never builds these paths itself.

### Rate limits

Flask-Limiter with keys from device-auth: the session user, or the grant id for
a token. `GET state` 60 per minute; `PUT state` 60 per minute; `GET summary` 30
per minute; `GET modules` 300 per minute (a first sync of 64 modules fits).

## Modules for devices

### Manifest

`services/chart_sync_modules.py` lists `strategies/indicators/` with the
existing name rule (`blueprints/custom_indicators.py:39`) and
`strategies/openscript/*.oscript` with OpenScript's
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

### `GET /chart-sync/api/modules/<sha256>`

- The path is exactly 64 lower-case hex characters, else 404.
- The server finds the current manifest entry with that hash, reads the file
  once, hashes what it read, and serves it only if the hash still matches. A file
  edited between the listing and the fetch is 404 "This indicator changed on
  OpenAlgo. Open the chart again to fetch it." The app then fetches the state
  again on its next open.
- `Content-Type: text/javascript; charset=utf-8` for an indicator,
  `text/plain; charset=utf-8` for OpenScript; `X-Content-Type-Options: nosniff`;
  `Cache-Control: private, max-age=31536000, immutable`; ETag `"<sha256>"`.
- Why a new hash-addressed route rather than `/custom-indicators/<file>` with
  the device decorator (which device-auth anticipated): the manifest and the
  bytes can never disagree, the app verifies what it got against the name it
  asked for, and a hash never needs revalidating. The web keeps its routes as
  they are.

### Instrument facts

A study reads its instrument's exchange, time zone, tick, lot size and session
from `/openscript/instrument`
(`services/openscript_instrument_service.py:295-320`). It changes from
`@check_session_validity` to `@session_or_device("read:charts")`; it reads the
master contract and the market calendar, never the broker session. The phone's
native gateway forwards the chart page's request with the token.

## Security

### Who can do what

| Caller | Read setup and modules | Save setup |
|---|---|---|
| Web session | Yes | Yes, with the CSRF token |
| Device token with `read:charts` | Yes | No |
| Device token without it | No (403) | No |
| API key | No: chart sync follows the device decision; the API-key app path is unchanged | No |
| Nobody | No | No |

### What never reaches the store

- Private field names, removed by the library on the web and again by the
  server at any depth.
- Alerts (removed from every pane's chart), one-click, the order product,
  panels, drafts: never in the body.
- Module bytes: never stored; the manifest is computed from the folders.

The setup is private to the trader (it shows what they watch and where they
draw), not a credential. It is served only to the session and to devices with
`read:charts`, never cached by a shared cache (`private`), and every device
that can read it is on the Connected devices page.

### Indicator code on a device

A custom indicator is the trader's own JavaScript from their own server. On the
web it already runs with the full session (CLAUDE.md: "They are not
sandboxed"). On the phone it runs inside the chart's WebView page, which is
narrower:

| It can | It cannot |
|---|---|
| Compute plots from the bars the chart has, with the same `api` object as on the web | See the API key: the page only ever has the placeholder `__native__` and native adds the key (`openalgo-mobile src/dom/bridge/protocol.ts:20`, `src/dom/gateway/requests.ts:77-80`) |
| Ask native for what the chart page may ask: history, symbol search, instrument facts, module bytes | See the device's access or refresh token: native attaches it in the gateway; the page never holds it |
| Read and change the chart page's own storage (the phone's temporary chart setup), which the next open resets | Reach any network itself: `connect-src 'none'`, no remote script, style, font, image, frame, worker or form origin (`src/dom/web/csp.ts:6-9`) |
| See the order and position lines native draws on the chart for the instrument on screen | Call any `/api/v1` path outside the chart page's allowlist (`src/dom/gateway/chartRoutes.ts:48-60`), so no funds, holdings or books |
| Press the chart's own buttons (the page cannot tell its code from the indicator's), which open the order ticket or the confirmations native already shows | Place an order without the trader: while a custom indicator is loaded the chart's one-tap placing is off and the ticket opens instead (proposed, an open point); links ask first and show the host |
| | Touch the server: devices only download bytes, by hash |

OpenScript studies are programs interpreted by `openalgo-script`, which has no
`eval`; they run with no new permission and no policy change.

What this asks of the app (details in
[chart-sync-mobile.md](chart-sync-mobile.md#loading-custom-indicators-safely)):
the chart page's policy gains `blob:` in `script-src` and nothing else; the app
imports only blobs it made from bytes whose SHA-256 matched the manifest; the
module bytes travel over the bridge from native's cache, never from the
network; and tool pages keep today's policy.

### Threats

| Threat | Mitigation |
|---|---|
| A device writes or corrupts the setup | No device write route; PUT is session plus CSRF; a Bearer header on it is refused |
| A stolen device token reads the setup and the trader's indicator sources | Scope-limited, 15-minute token, listed and revocable on Connected devices; the setup holds no secrets by construction |
| A stale browser tab overwrites the setup | Saves need a visible page and trader input since load; pending saves are dropped when another browser saved since |
| Two saves race | Compare-and-set on the revision; tested at the write under real threads |
| A document crafted to exhaust the server | Byte, node, depth and count limits checked while parsing; 8 MiB body cap before parsing |
| A document carrying secrets to devices | Private names removed on the web and on the server; alerts removed |
| A swapped module between listing and download | The download re-hashes the bytes it serves; the app verifies the hash it asked for |
| Path tricks in module names | Name patterns, exact-hash lookup, no links, no path outside the folders |
| An untrusted indicator from the internet | Runs as above with no key, no token, no network; one-tap off while it is loaded; documented in `docs/custom-indicators.md` |

## Runtime constraints

- **Eventlet default, gthread opt-in, development server:** no `asyncio`, no
  threads, no executors. The write's race handling is the compare-and-set
  `UPDATE`, which is correct in all three; the quiet path (no device, no save)
  is unchanged for every other route.
- **Caches:** the hash cache is a `LockedTTLCache` with `get_or_load`; no bare
  `cachetools` cache.
- **File descriptors:** one NullPool engine with its session released by the
  app teardown; module files opened with `with` and closed before the response
  is built (bytes, not a file stream, at most 256 KiB). Run `fd-audit` on the
  change.
- **No ZeroMQ, no WebSocket proxy change:** sync on open is a plain request.

## Migration and backwards compatibility

- `upgrade/migrate_chart_sync.py` creates `chart_sync_state`; idempotent
  (`sqlite_master`), `--status`, nothing to backfill (browsers upload on their
  next `/trading` open), registered in `MIGRATIONS` and `REQUIRED_MIGRATIONS`.
  `init_db()` also creates it at startup.
- Web `/trading`: behaviour unchanged; one PUT a few seconds after a change,
  and one GET of the summary on a page load that follows an unsent change.
- `/api/v1/chart`: unchanged, still API-key only and "not for devices".
- `/custom-indicators/*` and `/openscript/*` web routes: unchanged except
  `/openscript/instrument` also accepting a device token.
- A downgrade leaves an unused table; an older app ignores the new discovery
  block; an app on an older server (no `chart_sync` in discovery) keeps its own
  chart as today.

## Tests

The plan lists them task by task. In short: the document checks (each limit,
private names at every depth, alerts removed, non-finite numbers refused); the
merge rules (replace keeps unmentioned entries, first_run adds only missing
ones, `changed_at` only on change); the compare-and-set race staged at the write
and under gthread threads; ETag and `If-None-Match` (match, list, weak, `*`,
mismatch, a file edit changing the ETag, 304 never reading the document); every
route with session, token with and without `read:charts`, revoked token, API
key, nothing; CSRF on PUT; module hashing, the edit race, links and limits; the
migration twice; on the web, the builder, the save rules (debounce, unchanged
body, hidden tab, no input, pending after close, first run) and the
`/trading` wiring.

## Ownership

| Area | Source |
|---|---|
| Document checks, canonical JSON, private names | `utils/chart_sync/document.py` |
| Persistence | `database/chart_sync_db.py` |
| Merge, revision, ETag | `services/chart_sync_service.py` |
| Module manifest and bytes | `services/chart_sync_modules.py` |
| Routes | `blueprints/chart_sync.py`, `blueprints/openscript.py` (instrument view) |
| Scope, clients, discovery | `utils/device_auth/scopes.py`, `utils/device_auth/clients.py`, `blueprints/device_oauth.py` |
| Migration | `upgrade/migrate_chart_sync.py`, `upgrade/migrate_all.py` |
| Web builder and saves | `frontend/src/lib/trading/chartSync.ts`, `frontend/src/hooks/useChartSync.ts`, `frontend/src/pages/Trading.tsx` |
| Terminal drawings listing | `frontend/src/lib/trading/terminal.ts`, `frontend/src/lib/trading/workspaceState.ts` |

## Open points for the owner

1. **Which web chart the phone uses.** The design takes the first chart of the
   web's layout (`p0`), which stays put; the alternative is the chart selected
   on the web, which changes with every click there.
2. **One-tap with custom indicators.** The design turns the chart's one-tap
   placing off while a custom JavaScript indicator is loaded on the phone (the
   ticket opens instead). The web lets the same indicator trade through the
   session, so keeping one-tap would match the web.
3. **What "opens" means.** The design resets the phone's temporary changes on a
   cold start and on a return to the app after two minutes or more in the
   background (and whenever the web's setup changed); a quick glance at a
   notification does not reset a drawing in progress.
4. **Several browsers.** The phone follows the browser changed last; drawings
   merge per instrument; browsers do not adopt each other's setup. Web-to-web
   sync (a browser opening on the server's setup) could follow later on the same
   store.
