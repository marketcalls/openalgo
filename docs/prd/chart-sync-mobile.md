# Chart Sync: the mobile app

This is the app half of [chart-sync.md](chart-sync.md) (the server and web
design; read its "The server format" and "Device read API" first). It is written
in the OpenAlgo worktree so both halves are reviewed together; the controller
copies it into the `openalgo-mobile` repository as that repository's design,
where file references below are relative to its root. Line numbers there are as
of branch `phase1/v0.2.0` on 28 November 2026 (`fdabd4b`).

Target: app 0.2.0 with OpenAlgo 2.0.3.7. The review of the first draft
(`aa66d9ca5`) changed this half in five places: who decides that custom code is
on the page (finding 1), the navigation lock (2), the module cache out of
backups (3), order updates filtered to the instrument on screen (4) and the
widget's write journal cleared at a reset (15); and it changed the fetch (a
budgeted view, gzip, an idle timeout, findings 21 and 23). The second review
(`7d5e0e62a`) changed it in four more: custom JavaScript runs in a `blob:`
worker, never in the chart page (finding 3); studies a custom module the phone
did not load had registered are dropped, and a refused restore is retried
without the failing study (6); the app checks that it can read a setup before
it resets anything, and asks for the envelope version it knows (7); and a
pane's flat `settings` are applied (9). See the
[Review resolution](chart-sync.md#review-resolution) tables.

## What the trader sees

- The phone's chart opens with the studies, chart type, chart settings,
  interval and drawings set on OpenAlgo web, and with the trader's own
  OpenScript studies available, and their JavaScript indicators where the phone
  supports them.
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
- The bridged store's journal is the page's own `localStorage`
  (`src/dom/web/storage.ts:19-22`, `ChartDom.tsx:153`). At load the widget
  replays journaled writes that never landed and, for drawings keys, three-way
  merges them over what native holds (`openalgo-charts@2.7.5 src/widget/widget-storage.ts:345-358, 512-514`).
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
  (`src/dom/web/prelude.ts:20`). The page's fetch accepts only
  `https://native.invalid` (`src/dom/web/fetch.ts:57-61`), the chart's routes are
  `/api/v1/history` and `/api/v1/search` (`src/dom/gateway/chartRoutes.ts:48-60`),
  and the key is the placeholder `__native__` (`src/dom/bridge/protocol.ts:20`).
- **The page can leave its bundle today.** `@expo/dom-webview` gives Android a
  `WebViewClient` with no `shouldOverrideUrlLoading`, registers both JavaScript
  interfaces for every page and re-injects its scripts on every
  `onPageStarted` (`node_modules/@expo/dom-webview/android/src/main/java/expo/modules/webview/DomWebView.kt:193-224`);
  iOS has no `decidePolicyFor` and adds its user scripts with
  `forMainFrameOnly: false` (`ios/DomWebView.swift:366-385`). It ignores
  `originWhitelist` (`src/dom/bridge/DomHost.tsx:5-8`), and the page's link
  guard intercepts clicks only (`src/dom/web/links.ts:34`). So
  `location.href = 'https://…'` loads a remote page with no policy and the
  whole bridge. Today's pages run only the app's own code, so this has not
  mattered; it does the moment a trader's module runs on the chart page.
- The chart's socket emulation serves `subscribe_orders` with every order
  update of the account (`src/dom/gateway/wsEmulation.ts:424-434`, created for
  the chart in `src/features/chart/hooks/useChartGateway.ts:68`).
- Native HTTP adds the API key to every request (`src/core/http/client.ts:259, 287`),
  sends `credentials: 'omit'` (`:157`), reads only `content-type` and `date`
  (`:159, 167`), and has no ETag, 304 or Bearer support yet.
- App open: `coldStart()` and `lifecycle.appState` (`src/core/services/services.tsx:422-454`,
  wired in `src/app/(app)/_layout.tsx:265-277`). Server capabilities come from
  `probeServer` and `VERSION_GATES` (`src/core/capabilities/probe.ts:35-40, 95-118`,
  `src/core/capabilities/gates.ts:7-16`).
- Chart intents: with one-tap on, a `trade` intent places a MARKET order
  directly, with no confirm (`src/features/chart/hooks/useChartIntents.ts:147-152`,
  `useOneTap.ts:166-215`), for page-chosen lots up to 9999
  (`src/dom/bridge/schemas.ts:111`); `cancel` and `close` act on fresh books
  (`useChartIntents.ts:207-228`). The page's `ready` event is sent only after
  the first load and `probeCsp`, which can take up to a second
  (`ChartDom.tsx:139-148`).
- Custom JS indicators were a phase 1 non-goal because they sat behind session
  routes (`docs/superpowers/specs/2026-11-23-openalgo-mobile-phase1-design.md:74, 173, 660`).

Dependency: the app's device sign-in client (token store, `Authorization:
Bearer`, single-flight refresh, discovery), from the device-auth app work. Chart
sync adds no sign-in code of its own.

## When it syncs

**An open** is: a cold start; the first moments after device sign-in (the
"first sign-in imports it"); and a return to the foreground after at least two
minutes in the background (an open point in the server design). At most one
sync runs at a time.

On every open:

1. **Fetch** `chart_sync.state_endpoint` from discovery with
   `?v=1&budget=1200000` (`v` is the highest envelope version this build
   reads), the device's Bearer token and `If-None-Match: <stored ETag>`. The
   native HTTP stack sends `Accept-Encoding: gzip` and decompresses on both
   platforms. The request is abandoned after **15 s with no bytes received** (an
   idle timeout, not a total one), and after 60 s in all.
   - `200`: check the envelope (`format`, a `version` this build reads,
     `store_id`, the field types; fields it does not know are ignored, never
     refused; the library checks the chart parts in the chart page), write it
     to the local copy, store the ETag.
   - `304`: keep the local copy.
   - `503` `check_unavailable` (the server could not read its own credentials
     to check the setup) and anything else: keep the local copy and remember
     why (see [States](#states)).
2. **Modules:** for each manifest hash not in the module cache, fetch
   `module_endpoint + sha256` (four at a time), hash the bytes with
   `expo-crypto`, keep them only if the hash equals the name. Delete cached
   hashes the manifest no longer lists.
3. **Apply** (cold start, sign-in, a long background): check that this build
   can read the copy ([Before the reset](#before-the-reset-can-this-app-read-it)),
   then reset the phone's chart storage to it, below. Applying needs no
   network, so a phone that is offline still discards its temporary changes
   from its last copy.

**A return within two minutes** still checks the server (conditional, so it
usually costs a 304). A new revision found then is stored but **not applied
while a chart is on screen**: a drawing in progress is never reset by a quick
glance away. It is applied at the next open, or when a chart screen is next
opened fresh; meanwhile the line reads "Chart setup changed on OpenAlgo web.
Reopen the chart to see it."

The web sends a new revision only for a real setup change (never for a pan,
a zoom or opening a browser), so most opens are a 304.

Endpoints come from discovery only, and only when their origin equals the
server address the trader entered; anything else is ignored and chart sync is
off for that server.

## Storing the setup and the modules

- The document is a file per profile, `<documentDirectory>/chart-sync/<pid>/state.json`
  (`expo-file-system`), not AsyncStorage: a setup can pass the roughly 2 MB per
  value Android's AsyncStorage can hold. The ETag, `store_id`, revision,
  `saved_at`, the last result and the time of the last apply are a small
  preferences record.
- Module bytes are files named by hash under the **cache directory**,
  `<cacheDirectory>/chart-sync/<pid>/modules/`, which iOS does not back up and
  Android's auto-backup leaves out; a module the system clears is fetched again
  by hash. They are read back and hashed again before each use (at most
  256 KiB each). The server never lists a module whose bytes hold the API key,
  and keeping the rest out of backups keeps the trader's sources out of cloud
  backups too.
- Signing out, switching profile or removing the server deletes the profile's
  document and module folders.

## Which pane and which drawings

The phone shows one chart; the web may show up to eight. Projection is a pure
function (`src/features/chartsync/project.ts`) from the document to widget
records:

- **The setup pane** is `workspace.panes[0]`, the first chart of the web's
  layout (an open point in the server design).
- **The context** is `workspace_context` (`grid`, a named workspace `ws:…`, or
  `draft`). For an instrument, a pane's drawings are its entry in that context,
  or, when that context has none for the instrument, its entry in `grid`.
- **State** (`oac-widget:chart:state`), as the library's `restorePane` builds it
  (`openalgo-charts@2.7.5 src/widget/layouts-target.ts:84-97`):
  `{version: 1, symbol, exchange, interval, chartType, chart, rail}` from the
  setup pane, with `chart.drawings` and `chart.alerts` absent (the web already
  removed the view), the phone's own `theme` kept (the app keeps its palette),
  and `rail` the phone's existing rail preferences with the pane's `magnet` and
  `stay` on top. `volume` and `comparisons` are not used.
- **Settings:** the setup pane's flat `settings` (the web's chart settings
  dialog values) travel to the chart page in `ChartInit.setup.settings`. On the
  first page load of a new epoch, after the widget restored its state, the page
  applies them with the library's `applyChartSettings`, which writes only keys
  it knows and ignores the rest (`openalgo-charts@2.7.5
  src/model/chart-settings.ts:869-874`); the widget then saves its state as
  usual. A pane the web built from stored preferences (its `chart` holds only
  `version`, `grid` and `indicators`) therefore still opens with the web's
  chart settings. Within an epoch they are not applied again, so the trader's
  temporary changes stay until the next open.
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
- **Budget:** the server already sent at most 1,200,000 bytes of drawings,
  current instruments first (`drawings_omitted` counts the rest). Records are
  written in order of `drawings_changed`, newest first, until 1,200,000 bytes
  or 1,800 records, leaving room for the session's own changes; an entry over
  1,000,000 bytes is never written. The instrument a chart opens on is always
  written, evicting the oldest written one if needed (done by the chart screen
  before `chart.init`). The note's sheet says how many instruments' drawings
  stayed on the web.

## Before the reset: can this app read it

OpenAlgo updates far more often than a phone takes a new APK, so a web on a
newer library must never cost the phone its chart. Before step 1 below, native
checks the local copy against what this build reads:

- each pane's `chart.version` against the bundled library's
  `CHART_STATE_VERSION` (2 in openalgo-charts 2.7.5; `restoreState` refuses a
  newer one, `src/core/chart-state.ts:260-262`);
- the major version of `writer.library` against the bundled library's.

When either is newer, nothing is reset: the phone keeps its current chart setup
(the last one it could read, or its own), and the line says "Update the app to
use your chart setup from OpenAlgo web". Drawings documents of a later version
are not a reason to stop: the library reads them leniently on purpose, keeping
what it knows (`src/draw/migrate.ts:36-40`). The envelope version is checked at
the fetch, and the server never sends one the app did not ask for.

## Resetting the chart's storage

The phone owns only its rail pins and last tools (`rail` inside the state, the
`rail` key) and its shortcuts (`keymap`). Everything else in the chart areas is
the web's and is replaced at each apply:

1. **Epoch:** native bumps a chart-storage epoch first. Storage messages from a
   chart page opened before the bump are dropped, so the write-behind of a page
   being replaced (flushed on `pagehide`) can never land on the new setup.
2. Remove every `chartDrawings:` record and the `state` and `timeframes`
   preferences; write the projected records with `writeChartRecords`.
3. **The page's journal.** `chart.init` carries the epoch. Before it builds its
   storage, the chart page compares it with the epoch it last saw (kept in its
   own `localStorage` as `oa-chart:epoch`); when the push carries a newer one,
   it removes `oac-widget-journal:chart` and records the new epoch, so a phone
   drawing still journaled from before the reset is never merged back over the
   web's setup. Within one epoch the journal works as today.
4. If a chart is on screen at a cold start, wait for the open's fetch for up to
   3 s, then remount its page once (its `DomHost` keyed by epoch).
5. **The first apply on a phone that already has a chart setup** (from 0.1.x)
   copies the existing chart records to `chart-sync/<pid>/before-sync.json`
   first. The Backup screen exports it as "Chart setup from before OpenAlgo web
   sync"; nothing else uses it.

The chart screen already waits up to `SOURCE_WAIT_MS = 3_000` for its sources
before posting `chart.init` (`src/features/chart/screens/ChartScreen.tsx:70, 322-341`);
it also waits, within that window, for an open's apply in progress.

## Studies the phone cannot run

Because the widget refuses a whole layout over one unknown study, or over one
whose inputs do not match the registered descriptor
(`src/model/indicator-dependencies.ts:126-141`), and then toasts and keeps its
defaults (`widget-persist.ts:206-214`), the chart page checks before and while
it builds the widget (`src/dom/chart/setup.ts`):

1. Register the trader's modules (next two sections) after the built-ins.
2. Read `state` through the bridged storage and remove:
   - each study whose `indicatorId` is not registered;
   - each study whose `indicatorId` is a key of the document's `custom_ids`
     (an id a custom module registered on the web, possibly replacing a
     built-in) unless this page loaded that file's module from the manifest.
     Without this, an overridden `ema` would stay and silently compute the
     built-in EMA with the custom module's settings;
   and change an unknown chart type to candlestick.
3. Take `state` out of storage, build the widget with `createWidget` as today
   (it opens on the tapped instrument with its defaults and shows no toast),
   then restore the filtered state, its `symbol` and `exchange` set to the
   instrument the widget opened on and its `interval` kept, with
   `widget.restoreState(state)`, which returns `{applied, reason}` instead of
   toasting. On a refusal, restore again without the study the
   report names (or, when it names none, without each remaining custom or
   OpenScript study in turn), at most once per study; the widget saves what it
   applied as usual.
4. Report what was removed to native in the `ready` event (`dropped: [{id,
   reason}]`), which the note's sheet lists: "Not available on this phone:
   vwap_bands (the indicator could not be loaded)", "ema (comes from your
   indicator my_ema.js, which this phone does not run)", "rsi_div (needs a newer
   app)", "supertrend_x (its settings do not match this phone's version)",
   "oi_feed (not supported on this phone yet)". The server's own `skipped` list
   adds "oi_feed (holds one of your saved keys or tokens, so OpenAlgo did not
   send it)". The `dropped` list is shown to the trader; nothing native decides
   rests on it.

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
- Instrument facts come from `chart_sync.instrument_endpoint` (the device-only
  `/chart-sync/api/instrument`), forwarded by the native gateway with the token
  (a new chart route), cached per instrument for the page's life.
- OpenScript is interpreted; `openalgo-script` has no `eval`, so studies need no
  policy change, and loading them does not mark the page as running custom code.

## Loading custom indicators safely

**Decision (second review, finding 3): a custom module's code never runs in
the chart page's realm.** The page-level guard of the first revision (a
navigation lock plus `RTCPeerConnection` removed from the window) cannot be
proven: an `<iframe>` with no `src` (its initial `about:blank`) or with
`srcdoc` is not fetched, so `frame-src 'none'` does not stop it, and it brings
a fresh realm with its own `RTCPeerConnection`, which `window[0]` reaches even
if `contentWindow` is patched; patching every way to insert a frame is not a
guard. Code in the page's realm can also press the chart's own buttons, and
the page cannot tell its code from the indicator's.

Custom JavaScript indicators load on a platform only when the worker loader
below is in the app and the M2 device test passed on that platform with a
release build. Otherwise each one is dropped with "not supported on this phone
yet", and built-ins, OpenScript studies, settings and drawings still sync
(open point 1 of the server design, which recommends 0.2.0 without them).

### The worker

- Each module runs in its own dedicated `Worker` created from a `blob:` URL.
  A `blob:` worker inherits the creating page's policy, so `connect-src 'none'`
  and the page's script rules hold inside it. A worker has no DOM, no frames,
  no navigation, no `RTCPeerConnection`, no storage of the page and no bridge.
  Both claims are what the M2 device test proves on each platform with a
  release build: a platform whose worker does not inherit the policy, or
  exposes a peer connection, fails the gate and ships without custom
  JavaScript indicators.
- The worker's own code (the message loop and the indicator `api`: the core
  and indicator helpers the web passes, `{...core, ...indicators}`, built from
  openalgo-charts' tiers) ships with the app as an asset and reaches the page
  through the same `request` bridge as the module bytes
  (`GET /native/chart-worker`), because the chart page cannot fetch and a
  worker from the bundle's file URL is refused on file origins. The page makes
  one `blob:` from the worker code and one from the module bytes; the worker
  imports the module's blob, calls its default export with the `api` and a
  `registerIndicator` that posts each descriptor's declarative parts (id, name,
  category, inputs, plots, levels, panes) to the page, ported from the web's
  checks (`frontend/src/lib/trading/customIndicators.ts:118-161, 216-243, 365-418`).
- The page registers each declared indicator as an asynchronous study with
  the library's contract for studies whose values come from outside the bars'
  calculation (`createTier2Indicator`, exported from `openalgo-charts/indicators`,
  `src/indicators/external.ts`): each calculation posts the bars and settings
  to the worker and resolves with the values the worker computed; a newer
  request or the study's removal cancels the older one. The page treats
  everything the worker posts as data, checks it against the descriptor (plot
  keys, lengths, finite numbers or null) and never evaluates it.
- A module that needs what a worker does not have (the DOM, the chart object,
  a drawing or render hook, a timer-driven fetch) is dropped with "uses
  something this phone does not allow". One module failing does not stop the
  others; each failure is a dropped-study reason: "module has no
  default-exported function", "module never called registerIndicator", a
  descriptor error, a calculation that throws or times out (2 s per request).
- At most 64 modules and 4 MiB per page, the server's own limits; one worker
  per module, terminated when the chart page goes.

### Defence in depth

These no longer gate custom code (no indicator code runs in the page), but stay
because they also close paths for the page's own code and its dependencies:

- **The navigation lock**, a patch to `@expo/dom-webview` kept with
  `patch-package` under `patches/` and re-checked by a test on every upgrade
  of the package. Android: the `WebViewClient` overrides
  `shouldOverrideUrlLoading` to cancel every navigation whose URL is not the
  exported bundle's own file URL, `onPageStarted` injects nothing for any other
  URL, `setSupportMultipleWindows(false)` stays, and the bridge interfaces drop
  calls while the current URL is not the bundle's. iOS: a
  `WKNavigationDelegate` `decidePolicyFor navigationAction` cancels every
  navigation of any frame whose URL is not the bundle's, `createWebViewWith`
  returns nil, and the script message handler drops a message whose
  `frameInfo` is not the main frame on the bundle's URL.
- **The prelude** removes `RTCPeerConnection`, `webkitRTCPeerConnection` and
  `RTCDataChannel` from the page's window as non-configurable, non-writable
  `undefined` properties before any other module, and the policy keeps
  `frame-src 'none'`.

### The policy

The chart page alone gets a policy with `blob:` added to `script-src` and
`worker-src`:

```
default-src 'none'; script-src 'self' blob:; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:;
font-src 'self' data:; connect-src 'none'; media-src 'none'; object-src 'none'; frame-src 'none';
worker-src blob:; form-action 'none'; base-uri 'none'
```

`src/dom/web/csp.ts` exports `DOM_CSP_CHART`; the prelude takes the page's
policy from the page that imports it (`src/dom/chart/ChartDom.tsx` asks for the
chart policy, every tool page keeps `DOM_CSP`); `scripts/check-dom-export.mjs`
checks each exported page holds its own policy literal. No `'unsafe-eval'`, no
`data:` in `script-src` (markup could carry a `data:` script; a `blob:` URL
exists only if page code made it), no network origin.

### The bytes

- The page never fetches a module. It asks native through the existing
  `request` bridge kind for `GET /native/chart-module/<sha256>` (a path on the
  page's placeholder origin), which the gateway answers from the module cache
  after hashing the file again, and never forwards to the network.
- The page makes a `Blob` of type `text/javascript` from the bytes for the
  worker and revokes the URL once the worker has imported it. When
  `crypto.subtle` is available in the page it checks the hash once more.

### What the code can and cannot reach

The server design's table ([Indicator code on a device](chart-sync.md#indicator-code-on-a-device))
is the contract. On the app side that means:

- The key stays native (`__native__` in the page), the access and refresh
  tokens stay in the native secure store and are attached in the gateway, and
  neither the page nor a worker has a cookie.
- A module's code runs only in its worker: no page objects, no buttons, no
  storage, no frames, no navigation, no bridge; `connect-src 'none'` and no
  `RTCPeerConnection` in a worker leave no network path.
- **Native still decides that custom code is on the page, from what it
  serves.** It marks the page's epoch "custom code" before posting
  `chart.init` whenever `ChartInit.setup` lists any indicator module, and again
  on any `/native/chart-module/` request of that epoch. Nothing the page sends
  (its `ready` event included) can set or clear the mark. While an epoch is
  marked:
  - a `trade` intent opens the ticket even when one-tap is on; the chart's buy
    and sell buttons still work, through the ticket, where the trader sees the
    quantity;
  - a link from the page is refused, with the toast "Links are off while your
    own indicators are on this chart.";
  - `cancel` and `close` keep their fresh-book checks and native confirmations.
  With the worker the indicator can no longer reach those buttons; whether to
  keep the mark once the worker ships is open point 2 of the server design.
- **Order updates are filtered by native.** The chart host's socket emulation
  passes an order frame to the page only when its symbol and exchange are the
  instrument of the chart's current history request (which native serves), so
  the page sees the order lines it draws and never the rest of the day's order
  flow.
- Storage the page writes is the chart's temporary setup, reset at the next
  open.

## States

| Situation | Chart | The line says |
|---|---|---|
| Signed in with a code, setup fetched | The web's setup | "Chart setup comes from OpenAlgo web" |
| Offline at open, with a local copy | The local copy, reset | "Chart setup comes from OpenAlgo web, as fetched on 28 Nov at 4:42 pm" |
| Offline, never fetched (first run) | The phone's own chart, as today | "Chart setup from OpenAlgo web will appear when OpenAlgo can be reached" |
| Nothing saved on the web yet (revision 0) | The phone's own chart; the trader's indicators are available | "Open the chart on OpenAlgo web once to bring its setup here" |
| A web change found on a quick return | The chart as it is | "Chart setup changed on OpenAlgo web. Reopen the chart to see it." |
| The server's copy replaced (a new `store_id`) | The new setup, applied as any new revision | As the first row |
| Device without Charts (403 `insufficient_scope`) | The phone's own chart | The server's sentence: "This device was not allowed to read charts. Sign it out and sign it in again with Charts ticked." |
| Signed out by the server (401) | As device sign-in handles it | As device sign-in handles it |
| Signed in with the API key, server offers chart sync | The phone's own chart, as today | "Sign in with a code to use your chart setup from OpenAlgo web" (tap opens sign-in; hidden for 30 days when dismissed) |
| Older server (no discovery, or no `chart_sync`) | The phone's own chart, as today | Nothing |
| Envelope version the app does not know | The last copy it could read, or the phone's own | "Update the app to use your chart setup from OpenAlgo web" |
| A setup from a newer web (a pane's `chart.version` or the `writer.library` major above this build's) | The current chart setup, not reset | "Update the app to use your chart setup from OpenAlgo web" |
| The server could not check the setup (503 `check_unavailable`) | The local copy, reset, or the phone's own | "Chart setup comes from OpenAlgo web, as fetched on 28 Nov at 4:42 pm" |
| Not signed in | No chart | |

While the phone shows its own chart (rows 3, 4, 7, 9, 10), its changes persist
as they do today: there is no web setup to go back to.

## Tests

Jest 30, the `dom` project in jsdom for the chart page, as `src/dom/chart/chart.test.ts`
does today.

- **Projection (pure):** the setup pane is `panes[0]`; the state matches
  `restorePane`'s shape with the phone's theme and rail pins kept; alerts and
  drawings absent from the state's chart; the on-screen context's entry wins and
  `grid` fills an instrument it lacks; the drawings union rules (other panes'
  study-pane and screen-fixed drawings left out, duplicates dropped, id clashes
  suffixed, groups filtered); keys with capitals and encoded parts
  (`NSE:M%26M`); budget order by `drawings_changed`, the 1,000,000-byte entry
  skipped, the opened instrument always written; empty results write nothing.
- **Fetch:** the request carries `?v=1&budget=1200000`; 200 stores the copy and the
  ETag; a 200 with a field the app does not know is accepted; the next request sends `If-None-Match`; 304 keeps the copy; 403 with
  `scope="read:charts"` gives the no-Charts state; a server that stops sending
  for 15 s is abandoned and keeps the copy, one that trickles for 40 s is not;
  an unknown `version` is refused; a 503 `check_unavailable` keeps the copy; a discovery endpoint on another origin turns
  chart sync off; no request carries an `apikey`; the token is sent only as
  `Authorization`.
- **Modules:** a hash mismatch is discarded; a cached file changed on disk is
  refused on read; hashes not in the manifest are deleted; four downloads at a
  time; per-profile folders under the cache directory; sign-out deletes them.
- **When:** cold start applies; foreground after 119 s fetches but does not
  apply when unchanged; after 120 s applies; a new revision found after 60 s
  with a chart on screen is stored, not applied, and the line says so, then
  applies at the next chart open; one sync at a time; sign-in imports; API-key
  mode and an older server send nothing.
- **Before the reset:** a copy with a pane's `chart.version` 3, or `writer.library`
  3.0.0, resets nothing, keeps the current setup and shows "Update the app";
  a drawings document of version 4 does not stop the reset.
- **Reset:** the epoch drops a stale page's writes (a write sent after the bump
  is not stored); the reset removes drawings and state and keeps `keymap` and
  rail pins; a page given a newer epoch removes `oac-widget-journal:chart`
  before building its storage, and a journaled phone drawing from before the
  reset does not reappear; a page given the same epoch keeps its journal; the
  first apply writes `before-sync.json` once.
- **Chart page:** an unregistered study is removed from `state` before
  `createWidget` and reported; a study whose id is in `custom_ids` is removed
  unless its file's module was loaded, so a custom `ema` with no module loaded
  never runs as the built-in; an unknown chart type becomes candlestick; a
  study whose inputs the descriptor refuses is dropped and the restore retried
  without it, with no widget toast; the pane's `settings` are applied once per
  epoch with `applyChartSettings` and an unknown key is ignored; the
  widget then restores the remaining studies and the drawings of `NSE:INFY`
  (extending the persistence round-trip at `chart.test.ts:879-941`, which still
  fails on any unexpected key); OpenScript compiles and registers
  `openscript:<stem>`, a compile error is reported; the worker loader imports a
  module blob in a worker, registers its indicator as an asynchronous study
  whose values come from the worker, and refuses a module without a default
  export, one that throws, one that never registers, one that touches the DOM
  and a calculation that runs past 2 s, each reported without stopping the
  others; values of the wrong length or not finite are refused by the page; the
  prelude leaves `RTCPeerConnection`,
  `webkitRTCPeerConnection` and `RTCDataChannel` undefined and not
  redefinable.
- **Policy:** the chart page's policy string exactly (with `worker-src blob:`); every tool page's string
  unchanged; the export check finds each.
- **Guards:** with an indicator module in `ChartInit.setup`, the epoch is
  marked before `chart.init` is posted; a `/native/chart-module/` request marks
  it too; a `trade` intent sent before `ready` and one sent after both open the
  ticket although one-tap is on; a link is refused; a `ready` event claiming no
  custom code does not clear the mark; with no module listed or requested, both
  behave as today.
- **Order frames:** with the chart's history on `NSE:INFY`, an update for
  `NSE:INFY` reaches the page and one for `NSE:SBIN` does not; after the chart
  moves to `NSE:SBIN`, the reverse.
- **Navigation lock:** the patch is applied (a test reads the patched native
  sources for the override and the delegate); the bridge drops a message from a
  non-bundle URL in the native unit test where the platform allows one.
- **Device test** (release builds, Android and iOS), the M2 gate: a `blob:`
  worker starts under the chart policy and `probeCsp` reports true; module code
  in the worker calling `fetch`, `XMLHttpRequest`, `WebSocket`, `EventSource`,
  `importScripts` or `import()` of a remote URL, and `new Worker` of a remote
  URL, is blocked with a policy violation; `RTCPeerConnection`,
  `RTCDataChannel`, `document` and `window` are undefined in the worker; an
  indicator computed in the worker draws through the asynchronous study; and,
  for the defence in depth, `location.href`, `location.assign`,
  `location.replace`, `window.open`, a link with `target=_top`, a
  `<meta http-equiv="refresh">` and a form from page code are all cancelled and
  the page stays on its bundle, and a remote page (served from a scratch host)
  that posts `$$native_action` reaches no native handler; a custom indicator
  and an OpenScript study draw; an app open after a web change
  shows it, and a phone drawing is gone after the next open.

## Tasks

### M1: openalgo-charts 2.7.5 and openalgo-script 0.9.0

**Files:** `package.json`, `src/dom/chart/eagerChunks.ts`,
`test/fixtures/chartKeys.ts`, `src/dom/chart/chart.test.ts`.
Move to the web's library version so both sides parse the same documents; add
`openalgo-script` 0.9.0. Update the eager chunk names for 2.7.5.
**Tests:** the existing chart suite passes; the registry count is the 2.7.5
built-ins'; the export check passes.

### M2: Worker loader and navigation spike (gate)

**Files:** a throwaway page and a note in this design.
Release builds on one Android and one iPhone, with the M9a patch applied: the
prelude with the chart policy, a `blob:` worker made from the worker code
delivered through the bridge, a module blob imported in it that registers an
indicator, the indicator drawn on the page through `createTier2Indicator`, and
module code in the worker that tries `fetch`, `XMLHttpRequest`, `WebSocket`,
`EventSource`, `importScripts` and `import()` of a remote URL, a nested
`new Worker`, a `new Function`, `RTCPeerConnection` and `RTCDataChannel`; from
page code, `location.href`, `location.assign`, `location.replace`,
`window.open`, a `target=_top` link, a meta refresh and a form post; a remote
page posting `$$native_action`. Whether the worker code can carry the library's
indicator helpers (a module worker, or a classic worker with the helpers
bundled) is settled here.
**Result recorded here** before M9 starts; a failing platform ships without
custom JavaScript indicators.

### M3: Conditional reads with the device token

**Files:** `src/core/http/client.ts` (or a sibling `conditional.ts`),
`src/core/http/client.test.ts`.
A GET with `Authorization: Bearer` from the device sign-in client, an optional
`If-None-Match`, the `v` query, an idle timeout and a total cap, returning
`{status: 200, body, etag}` or `{status: 304}`; reads `etag` from the response; never adds
`apikey`; a 401 refreshes once through the sign-in client's single flight; the
same-origin rule for discovery URLs.
**Tests:** the fetch cases above.

### M4: The local copy and the module cache

**Files:** `src/features/chartsync/schemas.ts`, `store.ts`, `modules.ts`, tests.
zod envelope (shape only, `store_id` included, unknown keys passed through,
never `strict()`), per-profile document file,
hashed module files under the cache directory verified on write and read,
eviction, deletion on sign-out and profile switch.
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
Open detection, sign-in import, single flight, the states, the version check
before the reset, the epoch, the reset, no apply on a quick return while a chart
is on screen, `before-sync.json`, the chart screen's wait and remount.
**Tests:** the "When", "Before the reset" and "Reset" cases above.

### M7: Bridge and gateway

**Files:** `src/dom/bridge/protocol.ts`, `src/dom/bridge/schemas.ts`,
`src/dom/gateway/chartRoutes.ts`, tests.
`ChartInit.setup: {revision, epoch, settings, customIds, modules: {indicators:
[{sha256, file}], openscript: [{sha256, file, id}]}} | null`; the local
`GET /native/chart-module/<sha256>` route (cache only), which marks the epoch,
and `GET /native/chart-worker` (the worker code from the app's assets);
the forwarded instrument-facts route; `ready` gains `dropped` (for the sheet
only; no `customCode` field).
**Tests:** schema cases (a hash that is not 64 hex characters, an id not
`openscript:` plus a stem, oversize lists, more than 512 `customIds`) are
refused; the module route never
calls the network and marks the epoch; the facts route sends the token and no
key.

### M7b: Order frames for the instrument on screen

**Files:** `src/dom/gateway/wsEmulation.ts`,
`src/features/chart/hooks/useChartGateway.ts`, tests.
The chart host's emulation takes the current instrument from the chart's
history route and passes an order frame only for it.
**Tests:** the order-frame cases above; the other hosts of the emulation are
unchanged.

### M8: OpenScript on the chart page

**Files:** `src/dom/chart/openscript.ts`, `src/dom/chart/eagerChunks.ts`, tests.
**Tests:** the OpenScript chart-page cases above.

### M9a: The navigation lock

**Files:** `patches/@expo+dom-webview+<version>.patch`, `package.json`
(`postinstall: patch-package`), `src/dom/web/prelude.ts` (the WebRTC removal),
tests.
**Tests:** the navigation-lock and prelude cases above; M2 on device.
Defence in depth since the second review: it no longer gates M9.

### M9: Custom indicators in a worker

**Files:** `src/dom/web/csp.ts`, `src/dom/web/prelude.ts`,
`src/dom/chart/ChartDom.tsx`, `scripts/check-dom-export.mjs`,
`src/dom/chart/customModules.ts`, `src/dom/chart/indicatorWorker.ts` (the
worker code, shipped as an asset), `src/dom/gateway/chartRoutes.ts`
(`GET /native/chart-worker`), tests.
The chart policy with `worker-src blob:`, the worker loader, the
`registerIndicator` wrapper inside the worker, each indicator registered in the
page as an asynchronous study, enabled per platform only where M2 passed.
**Tests:** the policy and loader cases above.

### M10: Check the setup before the widget

**Files:** `src/dom/chart/setup.ts`, `src/dom/chart/ChartDom.tsx`, tests.
Clear the journal on a newer epoch, register, filter (unregistered studies and
studies from `custom_ids` whose module this page did not load), build, restore
through `widget.restoreState` with the retry without a refused study, apply
`settings` once per epoch, report.
**Tests:** the unregistered-study, `custom_ids`, refused-restore, settings and
chart-type cases above, the journal cases, and the extended persistence
round-trip.

### M11: Guards while custom code is loaded

**Files:** `src/features/chart/hooks/useChartIntents.ts`,
`src/dom/bridge/DomHost.tsx`, `src/dom/gateway/chartStorage.ts` (the epoch's
mark), tests.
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
M9a -> M2 -> M9
M3 -> M4 -> M5 -> M6
M7 (needs M1) -> M8, M9, M10, M11
M7b any time
M6, M10 -> M11, M12
M13 last
```

M1, M3, M7b and M9a can start at once; M3 and M6 need the device sign-in
client, and M6 onwards needs the server's deferred tasks D1 and D2 on a
scratch instance.

## Open points

The owner questions are in [chart-sync.md](chart-sync.md#open-points-for-the-owner)
(custom JavaScript indicators: the worker loader after 0.2.0, or in-page
with an accepted WebRTC risk; one-tap and links with custom code; pausing when
a credential cannot be read; the wider private-name rule; which web chart; what
"opens" means; several browsers). One more for the app:
the API-key prompt ("Sign in with a code to use your chart setup from OpenAlgo
web") is proposed on the chart line; it could live only in Settings instead.
