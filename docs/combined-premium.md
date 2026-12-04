# Combined Premium workspace

## Strike group controls

The index selector keeps separate NIFTY and SENSEX contracts and layouts. Each
panel's indicators, appearance and timeframe carry across index switches. Existing
customized studies are adopted once when the other index still has no studies.
Contract-specific drawings remain separate; the original legacy keys are retained.

Use **−200 / −100 / +100 / +200** to move every populated, unpinned panel by that
many strike points. Both legs move equally, preserving strangle widths and uneven
spacing between panels. **Pin** excludes a panel from shifts and ATM recentering.
It does not exclude it from an explicit expiry or all-panel timeframe change.
**Undo strikes** restores the previous group after a successful change.

**Centre on ATM** fetches a fresh underlying reference. For an existing group it
translates the strikes so the middle populated panel's call strike is at ATM,
preserving offsets. Empty panels use the selected spacing around ATM. On a new
index workspace, choose an expiry and press Centre on ATM to populate the grid.
Individual **Strikes** controls retain manual CE/PE selection and add nearby listed
strikes and previous/next shortcuts. Those shortcuts shift both legs together.

Expired saved contracts roll on workspace restoration to the earliest upcoming
listed expiry, preserving strikes. The regular equity-options expiry cutoff is
15:30 IST; same-day contracts are kept until that time. Holidays are handled by
using listed expiry dates, not adding seven days. There is no unattended mid-session
strike movement. A still-valid saved expiry missing from master contracts is an
error, not permission to substitute another date.

Every group change validates target contracts before loading. Missing contracts
leave current charts unchanged and offer explicitly reviewable nearest listed
alternatives when an option chain is available. Loading covers the panels until the
batch finishes; a load failure rolls previous pairs back and resets newly filled
panels. Failed rollbacks are reported explicitly. Controls block overlapping group
changes. Drawings continue to belong to their full contract identities.

**Timeframe: all charts** applies an interval to every visible panel after checking
support. Individual chart timeframe controls remain independent; keyboard entry
targets the last panel clicked. **Fit all charts** removes the minimum column width
so five panels fit across the viewport without horizontal scrolling.

Open **Combined Premium** in the navigation, or `/combined-premium`. This is an
integrated OpenAlgo feature; `Straddle Chart/` remains the original reference
folder. The existing `/straddle` page and ordinary Trading workspace are separate.

## Use

1. Log in to your broker and configure your OpenAlgo API key as for Trading.
2. Select a CE and a PE from the master-contract search, then click **Apply pair**.
   Both must be NFO or BFO contracts with the same underlying and expiry. Equal
   strikes form a straddle; different strikes form a strangle. Strikes never roll
   automatically. Prices are one CE premium plus one PE premium, not lot-value P&L.
3. Choose 1, 2, 4, 5 or 6 charts, in a grid or side by side. On narrow screens the
   workspace scrolls to keep each chart usable. Contracts, chart settings,
   drawings and layout restore in this browser, separately from Trading.
4. Use the chart's indicator picker for VWAP, Supertrend and installed OpenScript
   studies. The OpenScript button opens the existing editor. The drawing row
   provides horizontal lines/rays and trend lines; chart menus retain the engine's
   drawing controls. **Open Trading alongside** opens the normal terminal in a tab.

The workspace starts in **Chart view**, with navigation hidden. Applying a pair
automatically closes its strike selector. Each pane keeps a compact contract label
and **Strikes**, **Tools**, and **Info** controls. Tools reveals timeframe, indicator,
drawing and OpenScript controls; closing it returns that space to the chart. Info
shows recording counts and the observed day low. The top toolbar stays on one row,
with **Show navigation** and **Full screen** always visible on the right. Other
toolbar controls scroll horizontally when space is limited.

**Tools → Indicators** opens the shared searchable library (VWAP, Supertrend,
other built-ins, saved OpenScript studies and custom indicators). Use **OpenScript**
alongside it to edit or apply your own source. Fixed same-exchange CE+PE expressions
now supply OpenScript with the options exchange's session and volume capability,
so session-based VWAP and trigger rules can run. The combined instrument has unit
size one and no open interest; its volume remains summed leg activity.

**Full screen** expands all panes together and hides browser chrome. Press Escape
or **Exit full screen** to leave. **Show navigation** restores the OpenAlgo menu.
These view changes preserve mounted charts, live subscriptions and drawings.
Each chart also has a pinned expand icon in its compact header, available even
when Tools is closed or several narrow charts are side by side. It expands that
chart alone; the restore icon or Escape returns to the grid.

## Price and recording contract

### Expired NIFTY contracts

In **Strikes**, set **Archived NIFTY expiry** before searching for the CE and PE.
The archive reads `D:\Trading\Historical Data\NIFTY_Historical\Options` (override
with `PREMIUM_OPTIONS_ARCHIVE`). It is read-only. Expiry directory names determine
contract expiry; both monthly and weekly filename conventions are supported.
Expired NIFTY pairs load from this archive directly, without broker symbol/history
availability. The initial window ends at expiry rather than today. Missing files
produce an explicit error. A server restart may be needed after installing the
new API routes; refresh the browser after the frontend build.

Every matched five-second opening and closing sample contributes to the combined
range before aggregation. Unmatched timestamps are excluded, not forward-filled.
Independent leg highs/lows are not summed. The header identifies **5s archive**;
Tools offers **5-second candles**. Sub-five-second combined extrema remain unknown.
This NIFTY archive does not supply SENSEX/BFO history. Archived data takes precedence
over browser recordings and does not subscribe expired legs to live updates.

Verified against actual files: NIFTY 25800 CE+PE, expiry 23 Nov 2026, 20 Nov
09:15–09:20 IST: 60 matched samples, O 447.25, H 503.75, L 408.05, C 417.35.
The maximum opening sample occurs at 09:15:45. Adding independent leg highs would
instead give 521.30 and is not a valid synchronized combined high.

### Remaining live and broker-history limitations

Broker reconstruction uses minute opening/closing samples, so it still misses
intraminute extrema. The live freshness gate rejects updates when either leg is
older than 15 seconds by receipt (30 seconds by event time); an infrequently
updating leg can therefore pause the combination. This gate remains in place,
rather than silently treating an arbitrarily old quote as current. Live ticks now
preserve the historical range already on the chart, and restarted recordings retain
their previous extrema. No claim is made that broker history or browser recording
captures every exchange tick or matches InstaOptions exactly.

- Live OHLC is built from the sum of the most recently received valid leg prices,
  after both legs have fresh quotes. This is an observed synthetic price, not an
  exchange-traded basket or a claim to capture every exchange tick.
- A leg older than 15 seconds by receipt or 30 seconds by event time stops combined
  updates. Backwards events, nonpositive prices and future events beyond five
  seconds are rejected. The status indicates waiting for legs. Disconnects clear
  quote state; REST snapshot polls do not fabricate tick candles.
- Broker leg candles cannot reconstruct exact combined highs and lows. Intraday
  intervals above one minute now combine aligned CE+PE one-minute opening and
  closing samples before retaining their extrema in the requested candles. Saved
  one-minute recordings contribute their observed wicks too. Requested broker bar
  timestamps preserve session alignment. Missing leg timestamps are excluded;
  failure to fetch either minute series fails the load rather than silently showing
  body-only coarse candles. One-minute and daily-or-longer historical candles still
  use paired opening/closing samples. **Unrecorded sub-minute wicks remain unknown**;
  samples are approximate when leg trades are asynchronous. Summing separate leg
  highs/lows is not used because those extrema need not occur together.
- Recorded combined opens/closes take precedence on refresh and reload. Highs/lows
  retain the union of recorded and historical sample extrema, so a recording begun
  mid-candle cannot erase earlier reconstructed wicks. Historical CE volume + PE volume supplies synthetic activity for
  volume-based studies; missing volume is not inferred from quote counts.
- Each panel retains up to 2,000 observed bars for each of its eight most recently
  updated pair/timeframe combinations. The account/broker/panel namespace isolates
  archives. Writes are batched every 1.5 seconds and flushed on pagehide/unmount.
  Browser crashes can lose the final batch; clearing site data removes recordings.
  This is browser recording, not an always-on server recorder or a backup.
- No data is recorded while the workspace is closed. Opening mid-bar, packet loss,
  throttled tabs or reconnecting produces partial observed candles. The status row
  counts observed and approximate candles; **Observed low today** uses only the
  current pane's recorded bars for today's IST date and is not a guaranteed full
  session low. Different timeframes have separate archives.
- Volume and reconstructed history affect VWAP and Supertrend. These limitations
  also apply to OpenScript studies requesting another timeframe.

## InstaOptions comparison remains unverified

Reference screenshots: NIFTY 25,800 CE + PE, 23 November 2026 expiry; displayed
closing premium 225.00; 1-minute VWAP 278.09 and 5-minute VWAP 277.86. These values
do not identify its volume weighting, price source or session reset convention.
The workspace uses the existing OpenAlgo VWAP over synthetic activity and explicitly
does not claim numerical equivalence. Before relying on a match, compare complete,
timestamp-aligned sessions against InstaOptions, at both intervals and on multiple
strike pairs. A fit to one closing value is insufficient.

## Maintain through OpenAlgo upgrades

The implementation branch is `feature/combined-premium-charts`. Keep source changes
as commits on this branch and push it to a repository you control. Uncommitted work
is not protected by having a branch alone. Do not overwrite the installation with
a freshly downloaded OpenAlgo directory.

Before an upgrade, back up configuration, databases and custom scripts using your
normal secure backup process. Keep credentials and trading databases out of Git.
Commit only this feature's changes, not unrelated local strategy files. Configure
an `upstream` remote to the official OpenAlgo repository if one is not already set.
Fetch upstream, create a trial upgrade branch from your feature branch, and merge
the desired upstream release there. Review conflicts, especially chart-engine
integration, routing and navigation, before testing.

From `frontend/`, install locked dependencies with `npm ci`, run the focused suite:

```text
npm run test:run -- src/lib/trading/combinedPremium.test.ts src/lib/trading/expressionFeed.test.ts src/lib/trading/terminalHistory.test.ts src/components/trading/ChartPane.test.tsx src/pages/CombinedPremium.test.tsx
npm run build
```

Use the Node version required by `frontend/package.json`. Verify broker login,
five live panels, both legs changing, disconnect/reconnect, reload preservation,
drawings, a custom study and normal Trading in another tab. Deploy the tested
build and restart OpenAlgo through your existing service workflow. Keep the previous
release available for rollback. This feature adds no database migration or new
broker/API credentials. Do not assume an upstream upgrade will be conflict-free.
