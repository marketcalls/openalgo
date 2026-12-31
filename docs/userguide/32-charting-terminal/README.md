# 32 - Charting Terminal

## Introduction

The **Charting Terminal** at `/charts` is where you read a chart and trade from
it. The terminal uses the pinned `openalgo-charts` package: a from-scratch canvas
charting engine with 19 chart types, 113 built-in indicators plus any you write
yourself, and 90 drawing tools, wired to the same broker session and market-data
feed as the rest of OpenAlgo.

Price updates arrive over the WebSocket feed. History refreshes reconcile bars
and supply fields the live quote stream does not report.

## Opening It

Choose **Charts** under **Terminals** in the side rail (in the top bar if you
chose that style, or in the bottom bar on a phone), or go to
`http://127.0.0.1:5000/charts`. The page used to be called Trading, at `/trading`;
old links and bookmarks still open it, with the symbol they name.

You need an API key before the chart can load history. If none exists the page
says so and links to `/apikey`.

## The Layout

The terminal occupies the full viewport without the app's own navigation (the side rail, or the top bar if you chose that style). **Dashboard**, the mode switch, theme toggle and profile menu stay accessible in its toolbar; the other controls can scroll or collapse to icons as the screen narrows. The broker badge appears where space permits. **Live/Analyze** has the same instance-wide effect as it does elsewhere in OpenAlgo.

| Region | What it holds |
|---|---|
| Top bar | Symbol, interval, chart type, product, quantity, indicators, comparisons, layout, sync, One-Click, replay, undo and redo, feed light, full screen, camera and CSV export |
| Left rail | Drawing tools in eleven groups, magnet, keep-tool-selected lock, undo, redo, delete |
| Centre | Chart grid with up to eight panes in presets, or sixteen in an imported workspace |
| Right panel | Watchlist, option chain, Objects, Alerts, Data window, Scripts, Backtest, Strategies or Assistant |
| Right rail | Controls that open or close those panels |
| Bottom bar | Range presets, Go to, market status, clock/timezone and price-scale controls |
| Bottom dock | Orders, positions, trades and GTT across every symbol |

The chart grid takes whatever the rails and panels leave. Resize the right panel or dock by its divider. Drag the gaps between chart panes to change their proportions; double-click a gap to reset the split. Workspaces retain the split, and the unnamed grid remembers it per layout in this browser.

One toolbar serves the whole grid. Click a chart, move keyboard focus to its
chart region, or use **Layout > Selected chart** to choose the chart that
the toolbar controls. The selected chart has a highlighted border. Its symbol,
interval, chart type, studies, alerts, comparisons and quantity remain
independent when you select another chart. Enabled sync options still apply.
Replay keeps the chart that started it as its owner until the session ends.

Adding panes does not repeat the toolbar. Removing the selected pane selects a
surviving chart, and a saved workspace restores its selected chart. The shared toolbar continues to act on the selected chart in full screen. On narrow screens, scroll the toolbar
horizontally to reach its remaining controls. Dashboard and the account controls remain accessible as the chart controls scroll.

## Comparing Symbols

Select a chart, open **Compare**, then choose **Add comparison**. Search for a
broker-supported instrument in **Add comparison symbol** and select its row.
You can add several independent symbols. The menu lists each one with its
colour and shows loading or unavailable-history messages beside that symbol.
**Remove** affects only the comparison on that row.

Choose **Price** for real prices on the chart's price axis, **Percentage** for change since the first shared bar, **Indexed to 100** for the same rebasing starting at 100, or **Own scale** to fit each line to its own range. Comparisons use the selected chart's interval. Missing observations stay
as gaps. Comparison search accepts instruments; arithmetic expressions remain
available through the chart's main symbol search.

Each chart remembers its comparison list and scale choice in this browser. Named workspace comparison modes currently retain the older two-mode representation: Price reopens as Own scale, and Indexed to 100 reopens as Percentage. Hide/show keeps a comparison configured; Remove deletes it. Use Retry if its history load failed. Comparison controls are unavailable
during replay selection, loading and playback.

## Quick Entry, Data Window and Bottom Bar

With focus on the chart and no text field or dialog taking input, type a letter to open symbol search or a digit from 1 to 9 to open quick interval entry. A bare number means minutes (`15`); unit forms include `1h`, `D` and `M`. Lowercase `m` means minutes and uppercase `M` means months. Enter applies a supported interval and Esc cancels. `0` retains the chart's reset-view shortcut.

Open **Data window** on the right rail for the bar and study values under the crosshair. It follows the selected chart and makes missing values visible instead of substituting zero. Chart loading/error overlays and replay readouts explain the current chart state.

The strip above the order dock controls the selected chart: choose a preset history range or **Go to** a date/time. It loads older broker history when needed and reports when the requested history is unavailable. The bar also provides market/session status, clock/timezone and scale toggles. Changing the display timezone relabels the chart; Indian exchange sessions remain aligned to IST.

## Saving Images and Data

Open the selected chart's camera menu and choose **Download image**, **Copy image**
or **Download CSV**. CSV contains the displayed price data, study outputs and
comparison columns. Missing readings remain blank. A chart without available
history reports an error instead of downloading a file.

CSV is unavailable while selecting a replay start or loading replay history.
During active replay it exports the revealed chart data without future rows.
In selected-chart replay, a chart outside the replay continues to export its
displayed live data. Exporting does not change the saved workspace.

## Interval Sync and Volume

In a multi-chart layout, open **Chart sync** and enable **Interval** to follow
interval changes across panes. This switch is independent of symbol, time-range
and crosshair sync. A pane whose feed or session-profile chart cannot use the
selected interval keeps its current interval and explains why.

In **Chart settings > Appearance**, **Snap to candle center** keeps the vertical
crosshair on the nearest candle. The horizontal price cursor still follows the
pointer unless the separate price magnet is enabled.

The **Volume** settings tab controls candle-direction colours and an optional
simple moving average. Its period, colour, thickness and line style are saved
per pane. The average shares the volume scale, starts after a full period and
updates as the current bar forms. Hiding volume hides the average as well.
During replay, both use only the bars revealed by the playhead, including the
formed portion of an intrabar candle.

The readout includes zero volume as `V 0`. Index symbols have no traded volume,
so their volume bars, average and volume readout stay hidden. Switching back to
a traded instrument restores your volume preference.

For a combined symbol, volume is the sum of each distinct expression leg's
reported volume, once per matching candle. Subtraction and price coefficients
do not subtract or multiply that activity. An unavailable leg amount leaves the
combined volume unavailable. Price-only live quotes preserve the last reported
amount; history reconciliation supplies updated volume.

Hover a candle to read its OHLC, volume and study values while live data continues
arriving. Crosshair sync makes each follower read its own candle at the mapped
time. Moving outside the chart or beyond its data returns to the latest displayed
candle, including during replay.

## Open Interest

The indicator picker includes **Open Interest**, **Open Interest Change** and
**Open Interest Buildup**. The first plots the reported level, the second plots
the change between adjacent available readings, and the third colours candles
for the four price/OI regimes. Missing readings leave gaps. A reported zero is
a real reading, and folded bars keep the latest level instead of adding levels.

Enable **Chart settings > Readout > Open interest** to include the selected
candle's OI in the chart readout and exported image. It starts off. Hovered OI
stays on the selected candle while prices continue updating. If the forming bar
has no OI, its reading is absent; the terminal does not carry a historical level
forward as a live observation.

Capability comes from instrument metadata and known exchange segments. Cash,
index and crypto spot instruments suppress placeholder history OI. Futures,
options and perpetual futures retain supplied readings. An unclassified
instrument's capability stays unknown. The readout switch is disabled for an
unsupported instrument while retaining your preference for the next supported
one. Capability says whether OI applies, not whether the broker supplies it on
every bar. The current quote stream does not supply OI.

Study templates and chart workspaces retain OI studies and appearance. Workspaces
also retain the readout preference; observations come from the restored
instrument's history. Expressions and price-generated chart elements do not
have a meaningful position level and omit OI.

## Studies on Another Timeframe

The interval menu groups seconds, minutes, hours and calendar periods. Choose
**Add custom interval**, select the unit and enter a whole-number count. Use the
star to save a shortcut and the remove button to delete a custom choice. Favorites
are shared across chart panes and Historify; choosing an interval changes only
the selected pane. Removing the active interval from the list keeps its chart open.

Custom intervals use compatible broker history: seven minutes uses one-minute
candles, two hours can use hourly candles, and weeks, months and quarters use
daily candles. Unsupported choices are disabled. A broker without seconds history
cannot supply historical seconds charts from minute candles. Exchange sessions
and calendar boundaries determine aggregation; the display timezone only relabels
the axis.

Twenty-nine built-in studies have a **Timeframe** row in their settings: the
moving averages (SMA, EMA, WMA, VWMA, HMA, DEMA, TEMA, ALMA, SMMA, T3, LSMA,
KAMA, McGinley Dynamic, Zero Lag EMA, VIDYA), the bands and channels
(Bollinger, Keltner, Donchian, Envelope), Supertrend, Parabolic SAR, ATR, RSI,
MACD, Stochastic, Stochastic RSI, Williams %R, CCI and ADX. It offers **Chart
interval**, available native intervals and supported custom choices. Chart interval,
the default, draws the study exactly as before. Pick Daily and set EMA length to
200 on a five-minute chart: the study fetches its own daily history, including its
warmup, independently of the shorter chart window. Historify uses downloaded daily
history for the same setting.

Only confirmed values appear. During the session, a daily study uses completed
daily observations. The legend names the requested interval. Missing history or a
failed request produces a study status message rather than a made-up line.
Recursive calculations depend on the fetched seed history, so compare equal input
history when comparing readings. Independent history is unavailable in replay
unless the data source supplies historical value versions.

A setting the chart cannot use, such as a timeframe on a Renko or Heikin Ashi
chart's own bars, keeps the study on the chart without drawing it, and a message
says why. Set **Compute on** to **Underlying bars** (below) or pick Chart
interval to draw it again.

When a study cannot fetch its timeframe's own history and is computed from the
chart's bars instead, a timeframe those bars do not divide into, such as 5
minutes on a 3-minute chart, is refused with a message. Before, it was drawn
from buckets of the wrong length (6 and 3 minutes, each read as 5) with nothing
to say so. A day or longer still works on any intraday chart.

Seven studies are new in this version: **ZigZag**, **52 Week High/Low**, **Zero
Lag EMA**, **Variable Index Dynamic Average**, **Elder-Ray Index**, **Schaff
Trend Cycle** and **Volatility Squeeze**.

## Heikin Ashi, Renko, Range Bars, Line Break, Point & Figure and Kagi

These six chart types are built from the time bars by the chart itself, so a
brick, range bar, column or Heikin Ashi candle forms as the price moves: a tick
that completes a Renko brick adds it at once, and a tick back takes it away
again until the bar closes. The brick, range or box size is set from the
instrument's price when the chart opens (about 0.15 percent of the last close,
rounded to the tick; a Kagi reversal is twice that) and stays the same as the
chart pages in older history. Volume under each element is the sum of the time
bars it was built from, and volume studies such as On-Balance Volume and VWAP
read the same volume on Chart bars. Kagi is the exception: set a volume study
on a Kagi chart to **Underlying bars**.

**Chart settings > Price** shows the chart type's own options: the box or range
size, the reversal, the lines to break, and for Point & Figure how the box is
sized (fixed, a percent of price, or ATR) and which prices it reads. A size of
0 is taken from the loaded history. What you set is kept for that instrument
and chart type, not for the pane, so a box chosen on one symbol never follows
the pane onto another; reset returns to the size set from the price.

A study on one of these charts has a **Compute on** row at the top of its
settings. **Chart bars**, the default, computes on the bricks or candles drawn,
as before. **Underlying bars** computes on the time bars underneath and shows
each value at the brick it was read on, which is what a study with a
**Timeframe** needs. The choice is saved with the study and survives a chart
type change.

Market replay on these charts steps through the time bars, so the bricks form
as each bar is revealed. The bar you pick is the one that completed the brick
you clicked.

## Chart Workspaces

Open **Workspaces**, enter a name, and choose **Save as** to save the complete
grid. It retains each chart's instrument, interval, chart type, settings,
studies, comparisons, drawings and drawing preferences, along with grid proportions, selected
chart and sync switches. **Save** updates the current named workspace.

Choose a saved workspace and select **Open** to restore it. The displayed charts
remain available until every replacement chart has loaded successfully. Loading
locks chart interactions and order entry; a failed load leaves the previous grid
in place and displays the error. **Cancel workspace loading** keeps the previous
grid and releases the pending charts. Workspace changes turn One-Click off. The last
successfully opened workspace is restored when the Charts page reloads.

**New workspace** opens a clean single chart for BHEL on NSE at a five-minute
interval, using the entered name. **Rename**, **Duplicate** and **Delete** manage
saved entries. Deleting an entry keeps its displayed charts available as an
unnamed grid. Recent entries list successfully opened workspaces.

Enable **Autosave chart changes** to save configuration edits after a short pause.
Price ticks do not trigger workspace writes. Autosave applies only to a named
workspace. Storage errors remain visible and leave changes unsaved; use **Save**
to retry or **Refresh** to reread the saved catalog.

Replay selection, history loading and playback pause autosave. Unsaved changes
remain dirty and resume saving after cancellation or exit restores the live
charts. Stop replay before explicitly saving a workspace.

**Export JSON** downloads the selected saved workspace. **Import workspace JSON**
accepts files up to 5 MB, gives the imported workspace a new identity and prepares
its charts before displaying them. Unsupported intervals, missing studies and
unsupported comparison configurations are rejected with an error.

Workspaces belong to your account in this browser and do not synchronize across
devices. Files contain chart configuration only; credentials, order books,
positions and One-Click state are excluded. The first named save preserves your
existing per-chart browser preferences.

## Indicator Templates

Click the chart you want to work with, then open **Templates** beside the grid
controls. Enter a name and choose **Save current studies**. A template retains
every study instance, including repeated studies, parameters, plot styles,
visibility and shared oscillator panes. It can be used on another symbol.

Select a saved template and choose **Replace studies** to replace the selected
chart's studies, or **Add studies** to keep them and append the template. Added
oscillators get new panes while studies grouped together stay together. An empty
template shows **No studies**; replacing with it clears the studies. If a custom
study is unavailable, the terminal lists its ID and keeps the current studies.

Use **Rename**, **Duplicate**, or **Delete** to manage the selected template.
**Export JSON** downloads a portable file; **Import template JSON** accepts a
template file up to 5 MB and creates a new saved entry. This importer accepts
indicator templates only.

Templates are private to your account in this browser. They are not synchronized
to another device. Browser-storage failures remain visible and preserve the
entered name so you can retry; **Refresh templates** reads changes from another
tab. Template files contain study configuration, not credentials or orders.
Applying a template preserves chart prices, drawings and the visible time range.

## Chart Branding and Watermark

Each chart shows the OpenAlgo mark in its bottom-left corner. Activate the mark
with a completed click or tap to open the OpenAlgo site. The matching **Chart by
OpenAlgo** link in the pane toolbar provides the same destination for keyboard
and assistive-technology users. Dragging the mark does not activate the link.

The larger text watermark is a separate, optional background label. Open
**Chart settings**, choose **Appearance**, and use the Watermark controls:

- **Show watermark** turns the watermark on. It is off by default, including
  for panes saved before watermark support was added.
- **Text** sets a custom label. Leave it blank to use the current symbol and
  interval automatically.
- **Color**, **Opacity**, and **Text size** control its appearance.

Automatic text follows symbol and interval changes. Replay keeps the selected
watermark and adds its own Replay marker, so the two meanings remain separate.
**Reset to defaults** turns the optional watermark off again. **Cancel** leaves
the saved settings unchanged, and **OK** applies and remembers the changes for
that pane. PNG and SVG snapshots include the corner branding and any visible
watermark.

## Session Profiles

Choose **Time Price Opportunity** or **Session Volume Profile** from the chart
type menu in the pane toolbar. Both appear in the last group, below Line Break.

Right-click the chart and open **Chart settings...**. The existing
**Price** tab changes to the selected profile's settings. Switching back to
candles restores the candle controls. Each pane remembers both profile types'
settings independently; **Reset to defaults** resets the active profile and
the shared chart settings.

**Session Volume Profile** draws one horizontal volume distribution per session.
Set its width as a percentage of the session, placement, total/up-down/delta
display, row count or ticks per row, colors, and POC/VAH/VAL lines. Value-area
colors, volume values, a histogram background, line extensions, and developing
POC/value area are available in the same tab. Developing lines use a bounded
sample of cumulative snapshots over each session.

**Time Price Opportunity (TPO)** counts time blocks at each price. Set the
day/week/month period, number of periods to combine, block size, automatic or
manual rows, value-area percentage, letters/blocks, gradient colors and split
layout. The tab also controls initial balance, single prints, poor extremes,
session open/close, midpoint, and an optional volume profile with its own levels.

To split one TPO session, right-click its letters or blocks and choose **Split
this session**. Other sessions keep their layout. Right-click the same session
and choose **Unsplit this session** to collapse it again. The selection follows
that session through live updates and replay. The split setting in the Price tab
sets the default layout for all sessions; changing it resets individual overrides.
Individual splits last for the current chart view and reset when the chart is rebuilt.

Both types use loaded intraday history and follow live updates and replay.
Selecting a profile from a daily chart switches to a compatible broker interval,
preferring five minutes. TPO requires a source interval that divides the block
size. Indian exchange sessions use Asia/Kolkata even when the display timezone
changes. Choose **Custom hours** to filter a session; the start/end also support
overnight sessions.

Volume is estimated by distributing each OHLCV bar's volume across its price
range. Up/down volume follows candle direction, and delta is the difference
between those estimates. Smaller source intervals provide more detail; these
values are not historical bid/ask trade classifications. Instruments without
volume have no volume distribution. Load earlier history to include additional
sessions. Very fine rows or large TPO composites may reach the calculation limit;
the terminal reports this so you can increase row size or reduce the period.

## One-Click Trading

**This is the setting to understand before you trade from the chart.**

The chart carries a SELL and BUY panel in its top-left corner, and a right-click
menu with market, limit and stop rows. What those do depends on one switch in
the top bar, which reads either **One-Click off** or **One-Click ON**.

- **Off (the default).** A click runs every check first (replay lock, tradable
  segment, freeze quantity, stop side) and then opens an order ticket prefilled
  with exactly what the chart would have sent. You see the order before it goes.
- **ON.** A click places the order immediately, with no confirmation. A
  second fire within 120 milliseconds is ignored, so a stray double-click cannot
  send two orders.

The switch is remembered between sessions. The badge beside it always shows the
current state.

**One-Click only gates new risk.** Closing a position, cancelling an order and
dragging an order to a new price work whether One-Click is on or off. Turning it
off must never take away your exit.

Orders placed from the chart are tagged with the `chart-trading` strategy and
respect Live and Analyze mode exactly like every other order path in OpenAlgo.

## The Bottom Dock

The dock is a strip under the chart carrying a live count per tab. Click a tab
to open it; drag its top edge to resize; the height and the open tab are
remembered.

| Tab | Shows |
|---|---|
| Orders | Every order in today's book, across all symbols |
| Positions | Every position row, one per symbol, exchange and product |
| Trades | Today's fills |
| GTT | Good-till-triggered orders |

The badge on each tab is the number of rows behind it. The two figures about
live risk sit in the dock's header instead, where they are labelled: the running
open P&L and the number of working orders.

What you can do from a row:

- **Cancel** a working order.
- **Modify** a working order's price, trigger or quantity.
- **Close** one position. This squares off that row only, never everything.
- **Click the row** to chart that symbol in the focused pane.

**Cancel all** and **Close all** sit in the header behind a confirmation.

Rows update from the account order stream as fills and rejections arrive, and
reconcile against the broker's book shortly after. Every write refuses while a
pane is replaying, since a replayed chart must never send an order at a live
price.

## Drawing Tools

Pick a tool from the left rail. A group button selects whatever you last used
from that group again; the small corner wedge opens the full list without
changing the selected tool.

The terminal exposes all 90 drawing tools from openalgo-charts 2.7.5. Each
tool's icon shows its drawing with an open ring at every point you place.
Channels include regression and pitchfork variants; Fibonacci and Gann include
fans, arcs, circles and squares. Patterns include XABCD, head and shoulders and
harmonic patterns with measured ratios. The **Elliott waves** section holds
five counts: impulse (1 2 3 4 5), correction (A B C), triangle (A B C D E),
double combination (W X Y) and triple combination (W X Y X Z). Click the
origin first, point 0, where the first wave starts, then the end of each
wave. The origin has no label; the waves are numbered from the second point,
in parentheses, each label centred over its point, and the count is drawn as
you place it. An impulse or correction drawn before the upgrade to 2.7.1 has
its origin on the end of its first wave; drag that point away to draw the
first wave. Geometric studies include tessellation and
wavefronts. The **Volume studies** group holds **Anchored VWAP** and **Fixed
Range Volume Profile**, each placed by clicking on the chart. Use the scrollable
group menus to reach the complete catalogue.

Two controls change how the tools behave:

- **Magnet** snaps an anchor to the nearest open, high, low or close.
- **Keep tool selected** (the padlock) keeps the tool after you finish a
  drawing. Without it the tool is released after one shape and the rail returns
  to the cursor, so three trend lines mean three trips to the rail. Both
  settings are remembered per pane.

Select a drawing to get a floating bar with colour, width, dash, lock, delete
and, on text tools, an editor. Double-click a text drawing to reopen its editor.

Notes, balloons, comments, signposts and price notes use the same text editor.
For a Table drawing, separate columns with `|` and insert rows with
`Shift+Enter`; the first row supplies the headers. Press Enter to apply.

Drawings are saved per pane and survive a reload. Existing saved tool IDs and
anchor meanings are preserved by the upgrade.

## Pointer and Touch Navigation

- Scroll vertically over the plot to zoom the time axis. Horizontal trackpad
  input, or holding Shift while scrolling, pans through time instead.
- A browser pinch gesture reported as Ctrl-wheel or Cmd-wheel zooms around the
  pointer. It uses the same chart gesture on supported trackpads and browsers.
- Scroll over a visible price axis to expand or compress that price scale around
  the pointed price. This makes the scale manual, so it stays where you put it.
- Drag inside the plot with a mouse or pen to pan through time while preserving
  automatic price fitting. The Navigation setting can explicitly enable panning
  both axes. Dragging a price axis still adjusts it manually. Touch panning moves
  both axes.

While a price scale is automatic, its range eases as navigation brings a new
high or low into view. A manually adjusted or fixed scale stays authoritative.
Use **Reset chart view**, `Home` or `0` to restore the saved default bar count
and automatic price scaling.

On a narrow screen, the pane toolbar scrolls horizontally to keep its actions
reachable. Use the drawing rail, side panels and bottom dock for the remaining
chart and trading controls.

## Watchlist

The **Watchlist** control on the right rail opens your lists of instruments
with their prices. Click a row to chart that instrument in the selected chart;
the charted row is marked.

| Column | Shows |
|---|---|
| Symbol | The instrument, with a letter and its exchange |
| Last | The last traded price |
| Chg | The move from the previous close, in price |
| Chg% | The same move, in percent |

Those four are shown to begin with. **Customise columns** (the three dots at
the top of the panel) adds Volume, High, Low and Open, removes any column, and
hides the letter or the exchange. Your choice is remembered in this browser.

A gain is printed with a plus sign in green and a loss with a minus sign in
red. An instrument sitting exactly on its previous close reads `0.00` and
`0.00%` with no sign and no colour. A dash means the figure is not known yet:
no price has arrived, or there is no previous close to measure from.

Prices and moves are shown to the paisa, and currency contracts on CDS and BCD
to four decimals. An instrument quoted finer than that elsewhere (some crypto
contracts) is still shown to two decimals here, so its Chg can read `0.00`
while its Chg% shows the move.

When the panel is too narrow for a name and its exchange, the exchange gives
way first and the name is shortened last. Hold the pointer over a row to read
both in full, or drag the panel's left edge to widen it. Each column you add
makes the panel's narrowest width a little larger.

The name at the top of the panel opens the list menu: create, copy, rename,
import, export, clear or delete a list, and switch between your lists. **+**
adds an instrument. Drag a row to reorder the list. Hover a row and use the bin
to remove it, or focus the row and press `Delete`.

While the market is open the prices come from the live feed. When the feed is
unavailable or the market is closed, the panel says so at the bottom and shows
the last traded prices.

## Objects Panel

The **Objects** control on the right rail opens an inventory for the active
chart pane. Click anywhere in a pane, including its toolbar, to make that pane
the panel's target. The panel lists the protected price source, indicator
instances, drawings and an active session profile. Search filters the list by
object name, kind or source id.

Drawing rows carry the tool's name as the drawing rail shows it (Anchored VWAP,
Trend Line). Each row offers only actions that object supports. Indicators can be selected,
shown or hidden, configured and removed. Drawings can also be locked and focused;
focusing moves future or off-screen anchors into view. Drawing changes use the
same undo history and per-pane save as edits on the canvas. Profile rows open the
existing chart settings form. The primary price source can be configured but
cannot be hidden, locked or removed.

The panel follows selection and direct changes made on the canvas. Indicator
visibility is remembered with its settings; older saved panes open their
indicators as visible. Removing an external-data indicator also releases its
data requests and empty indicator pane. Object actions do not place, modify or
cancel orders, and replay keeps every existing order restriction in force.

## Keyboard Shortcuts

Chart shortcuts fire while the pointer is over a pane, or while that pane has
focus, so two panes never both respond to one press.

### Navigation

| Key | Action |
|---|---|
| Left, Right | Pan |
| Ctrl or Cmd + Left, Right | Pan faster |
| Up, Down | Pan vertically |
| `=`, `Shift` + `=`, Numpad `+` | Zoom in |
| `-`, Numpad `-` | Zoom out |
| `Home` or `0` | Reset the view |
| `Alt` + `F` | Fit every loaded bar |
| `Alt` + `M` | Toggle crosshair magnet |
| `Alt` + `Shift` + `S` | Save a chart image |

Double-clicking a pane maximizes it, and a second double-click puts the stack
back. On a chart with one pane nothing moves. Double-clicking a text drawing
opens its editor instead.

### Drawing tools

| Key | Selects |
|---|---|
| `Alt` + `T` | Trend line |
| `Alt` + `H` | Horizontal line |
| `Alt` + `J` | Horizontal ray |
| `Alt` + `V` | Vertical line |
| `Alt` + `C` | Cross line |

### Editing a selection

| Key | Action |
|---|---|
| `Delete` or `Backspace` | Delete the selected drawing |
| `Ctrl` or `Cmd` + `Z` | Undo a drawing |
| `Ctrl` or `Cmd` + `Shift` + `Z` | Redo |
| `Ctrl` or `Cmd` + `D` | Duplicate the selection |
| Arrow keys | Nudge the selection one pixel |
| `Shift` + arrow keys | Nudge ten pixels |
| `Esc` | Release the tool, then close the open panel |

While you are placing a multi-point tool, `Enter` finishes the shape and
`Backspace` drops the last anchor.

### Elsewhere on the page

| Key | Action |
|---|---|
| Up, Down and `Enter` | Move and choose in symbol search |
| `Delete` | Remove the focused watchlist row |
| Left, Right | Resize the focused right panel |
| `Shift` + click the camera | Save the image without opening its menu |

There is no keyboard shortcut that places, modifies or cancels an order from the
chart. Order entry is deliberately pointer-driven here; the keyboard-driven
order surface is the [Scalping Terminal](../../scalping).

## Chart Alerts

**Right-click the chart at a price and the alert is made there and then.** No
form: the price is the one thing a form would ask for, and pointing at it has
already given it. The same action on a study plot or a supported drawing watches
that instead, keeping the exact study instance and plot you clicked, or the
clicked drawing even if another one is selected. A notice names the alert it
made, and the alert is editable from the rail the moment it exists.

It is set to fire once, the moment the price is reached, expiring in two months, with a
sound and a desktop notification. Those are the same defaults the form opens
with, so a right-click produces exactly the alert the form would have proposed.

**Alerts** on the toolbar opens that form, for an alert needing a condition, a
trigger, an expiry or a message the defaults do not give it. **Create alert...**
in the right-click menu opens the same form.

**Alerts** on the right rail lists what is already watching, with a **Log** tab
of what has fired. Rows carry the name, the level read from the alert itself,
the instrument and the state, and hover actions to stop, edit or delete one. The
overflow menu starts, stops or removes them all at once.

**An alert that has fired or expired stops drawing its line.** Its row stays in
the list, with its state, and its record is kept: a once-only alert that has
fired is still fired after a reload, which is what stops it firing again on a
price it already reported. What goes is the line on the chart, because a level
nothing is watching is a level in the way, and a chart carrying a week of them
is one you stop reading. An alert anchored to a drawing leaves that drawing
alone. Start a finished alert again from the rail, and if its expiry has passed,
give it a new one first.

**The log outlives the tab.** A firing is written to the database as it happens
and read back the next time `/charts` opens, so closing the browser at four
o'clock no longer takes the afternoon with it, and an alert that fired while you
were on another screen still leaves a row. Each row also names the channels that
accepted the message, so a firing that reached nobody can be told apart from one
that never happened. **Clear** on the Log tab empties it for good.

This is a record, not a scheduler. Alerts are still evaluated by the chart that
is open, so an alert still only fires while `/charts` is running; what changed
is what is left behind afterwards. Firings are kept for 90 days.

**Intrabar touch** is the default. It fires the moment the price is reached,
which is what an alert on a level is for: waiting for the candle to close would
report a level touched at 13:15 on an hourly chart at 14:15, and on a daily
chart the next session. The cost is that it fires on a wick the finished candle
does not keep, so a level brushed once and rejected still sends the message.

**Bar close** is the other choice, one field away on the form. It evaluates the
confirmed candle when the next candle arrives, which is what you want when the
level only counts if it held. Intrabar touch can fire on a wick or study reading
that is absent from the final candle. Missing readings remain unavailable, including
open interest missing from the live quote stream. Alerts retain the symbol,
exchange and interval where they were created.

**Point at a line and press Delete or Backspace to remove it.** The key removes
one thing, and it looks for it in a fixed order: a drawing being placed is
cancelled first, then selected drawings, then the drawing under the pointer,
and only then an alert. An alert's line runs the width of the pane, so it sits
under the pointer far more often than a shape does; taking it last is what
stops Delete removing an alert while you meant to remove a drawing. A field or
a dialog always keeps the key, so erasing a character never erases a drawing.

**An alert stays visible on other timeframes, and is evaluated only on the one
it was made on.** A 5m alert can be seen from the 1h chart, with its own
interval on the label, but it is not watching there. The rail says so under the
row rather than leaving it reading Active on a chart where nothing will fire.
Go back to the interval it was made on for it to watch again.

### Being told when one fires

**When it fires** on the create form is how you are told, chosen per alert. A
price you are waiting on all week and a level you are watching for the next ten
minutes do not deserve the same interruption.

| | Default | Reaches you |
|---|---|---|
| **Sound** | on | A short tone from the tab, including behind another window |
| **Desktop notification** | on | Your operating system's own notification, shown only while the tab is hidden |
| **Telegram** | off | A message through the Telegram bot, which must be running with your account linked |
| **WhatsApp** | off | A message through the paired WhatsApp device |

Sound and the desktop notification never leave the machine. The two messaging
channels send the alert out through the same services order notifications use,
which is why neither is on unless you ask: see
[23 - Telegram Bot](../23-telegram-bot/README.md) and the WhatsApp page for
setting each up. A channel that refuses says so by name and the others still
go; nothing is retried, because a queue growing behind a fired alert is worth
less than the next alert arriving on time.

The browser asks permission for notifications at the moment you save an alert
with that box ticked, which is the only point at which it can. Refusing costs
the desktop notification and nothing else.

**A chart with an active alert keeps working when its tab is hidden.** A chart
with no active alert stops fetching while you are elsewhere, which is the saving
a background tab is for; an active alert switches that off for as long as it is
active. A minimized browser or the tab behind another window makes no difference.
Closing the tab does: these are evaluated by the chart that is open.

### Putting values in the message

A message may carry placeholders, filled in from the bar that fired the alert:

```
{{ticker}} crossed {{price}}, close {{close}} on {{interval}}
```

`{{ticker}}`, `{{exchange}}`, `{{interval}}`, `{{price}}`, `{{close}}`,
`{{open}}`, `{{high}}`, `{{low}}`, `{{volume}}`, `{{time}}` and `{{timenow}}`
are available, and the create form lists them with a click to insert one.
`{{price}}` is the value that met the condition, which is not always the close.
Prices print at the instrument's own precision. A placeholder spelled wrong, or
one the chart has no value for, is left exactly as you typed it rather than
blanked: a sentence with a hole in it reads as a broken alert, and this reads as
the typo it is.

Alerts do not place orders. History loading, replay selection, replay history
loading and playback suppress evaluation. Leaving replay reseeds observations
without delivering historical matches. Named workspace configuration follows
the workspace's Save and Autosave controls.

For an alert already saved in a named workspace, its fired or expired state is
stored separately from chart configuration. A fired once-only alert remains
fired after reload even with Autosave off. New alerts and edited conditions
still require Save or Autosave. Runtime history is isolated by account,
workspace and pane; it applies only when the saved alert condition still
matches. Save as creates independent history, and deleting a workspace removes
its history. Browser storage failures produce an error notice.

## Market Replay

Select a chart and click **Replay**, then choose its starting bar. The shared
transport identifies that chart for the whole session. Selecting another chart
or moving keyboard focus does not redirect replay. **Selected chart** replays
only its owner; **All charts** uses one clock across every visible chart.
Hidden charts being prepared for another workspace do not join the session.

While picking, future bars are shaded on the owner and, with **All charts**,
on the other charts at the same time boundary. **Cancel** leaves selection or
history loading immediately. Every visible chart must be available, and replay
prepares their histories before playback starts. If a required history fails,
the session returns to live charts and displays the error.

The single transport provides previous, play or pause, next, a scrub bar, speed
and exit. Across different intervals, progress follows the combined observation
times, so a chart advances only when it has an available observation. Switch the
scope after loading to include all charts or return to the original chart.
The transport follows the fullscreen chart without creating a second session.
Replayed charts carry a watermark and hide their trading panel.

**Exit**, or the toolbar's **Replay** button during playback, asks whether to
leave. **Stay** keeps the playhead; **Leave** restores live charts. Changing a
symbol, interval, chart type, layout or workspace stops the session before that
change proceeds.

Live ticks and history refreshes continue in the background during replay.
They do not reveal candles beyond the playhead or move its viewport, including
when an older history page finishes loading. Exit replay to return to the
updated live chart.

**No order can leave the chart during replay.** Every order route on the page,
including sibling charts, the dock and the GTT tab, refuses during selection,
history loading and playback. Replay is
a simulation, and the prices on screen are not the market's.

## Sizing an order

The chart toolbar still counts whole lots on derivatives. In the order ticket, a fractional contract takes units directly. For a step of 0.001 BTC, enter 0.005 for five lots. Off-step quantities disable placement. The crypto modify ticket checks the instrument step again. Close half rounds down to whole steps.

On a CoinDCX USDT futures ticket or an NSE/BSE CNC buy, choose **Load balance**. Set a percentage with the slider or the number field. Review the estimated margin and remaining funds, then choose **Use quantity** to copy the proposed size into the ticket. This does not submit the order. Refresh after other trades.

The futures estimate uses the USDT futures wallet only and the configured common leverage, with a 1× estimate when unknown. Cash uses available INR at 1×. Fees, slippage and broker-specific margin tiers can change the actual requirement. The slider never changes account leverage.

## OpenScript, Backtests and Server Strategies

**Scripts** on the right rail edits [OpenScript](../../openscript.md) studies and strategies. Choose New script, select Study or Strategy, save and read compiler diagnostics. **Add to chart** plots a study. For a strategy, **Run on chart** opens Backtest and displays its plots and historical fills.

For a custom indicator, choose **New script → Study → JavaScript formula subset**. Edit the title in the study declaration to rename the plot on the chart. Keep one calculation or plot per line. For example, save this study and choose **Add to chart**.

```js
// @study-formula
study("My average", true);
const length = input(20, "Length");
const average = sma(close, length);
plot(average, "Average", aqua);
```

The editor compiles these formulas as OpenScript. Browser APIs, imports and arbitrary JavaScript modules are unsupported. Choose **Script actions → Export source** to download the editor text. Under **New script**, import a formula file (.js) or OpenScript study (.oscript) using a new file name. Saved studies are available across charts.

**Backtest** uses the selected chart's instrument and interval. Choose a saved Strategy, dates and inputs, then Run backtest after changing dates or inputs. Inspect summary, equity, drawdown and trade results; Show trades on chart and Clear marks control the fill markers. The browser backtest sends no broker orders and its input overrides do not change deployed runs.

**Strategies** manages deployments on the server. Deploy a saved strategy on an instrument, exchange and interval, optionally choose product and inputs, then explicitly Start live or Start in sandbox after checking the platform mode. One script can have independent deployments on different instruments or intervals.

- **Pause** ends the process and leaves its position for you to manage.
- **Stop** asks to close its position and end the process, and requires confirmation. Read any refusal and verify actual orders and positions.
- **Activity** opens the deployment's orders, trades and positions.
- Closing the browser stops no server strategy. Logging out is not a position close.

Read [OpenScript](../../openscript.md#running-one-as-a-strategy) for lifecycle routes, schedules, logs, mode changes and the compatibility `/stop` route, which means pause. JavaScript [custom chart indicators](../../custom-indicators.md) and Python `openalgo.ta` indicators are separate systems.

## The Chart Assistant

The **Assistant** button on the right rail opens a chat that reads the chart you
are looking at: its symbol, interval, visible bars, indicators and your own
drawings. It can mark the chart up with levels, trend lines, zones and markers,
and add or remove indicators.

Its markup lives in its own named groups, so clearing what it drew can never
remove a drawing of yours.

**Orders.** It places orders only when **Allow the agent to place, modify and
cancel orders** is on in the Trading section of `/agent/config`, the same
switch the `/agent` page uses. Then every order it proposes appears in the panel
as an approval card showing the exact order, and nothing reaches your broker
until you press Approve; the agent's risk limits still apply after that. If a
card says some details did not arrive, Approve is disabled: reject it and ask
again. With the switch off, it tells you trading is switched off and offers
no Buy or Sell buttons.

**OpenScript.** Ask it to write a study and it shows you the full source, then
saves it to your OpenScript scripts once you approve. It is saved as source
only: pick it in the OpenScript editor on this page, where it compiles, plots and
lists any errors, and save it there once the console is clean before using it as
a strategy.

It needs a model configured first, at `/agent/config`.

## What Is Remembered

Reloading the page brings back the grid layout, the pane sync settings, the open
right panel and its width, the dock's open tab and height, the One-Click state,
and per pane: the symbol, interval, chart type, product, indicators, comparisons, drawings,
magnet, keep tool selected, grid, volume and watermark settings.

Watchlists are stored on the server, so they follow you between devices.
Everything else above is stored in the browser.

## Related

- [Writing your own chart indicators](../../custom-indicators.md)
- [Order Types Explained](../11-order-types/README.md)
- [Analyzer Mode](../15-analyzer-mode/README.md)
- [Scalping Terminal](../../scalping)
