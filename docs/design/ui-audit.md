# UI audit before v3: the design of 9 Dec 2026 against the standard

This is the difference between OpenAlgo's design before v3
([`current-design.md`](current-design.md)) and the standard it is held to
([`DESIGN.md`](../../DESIGN.md)), counted page by page at commit `0c6cc1da9`.
It fixes nothing. Its counts are the pre-v3 baseline the design suite's
ratchets start from, and they stay as measured rather than being lowered
here.

**The token gaps under v3.** The v3 look closes token gaps 1 (the trading
colours have utilities), 6 (radius), 7 (cards cast no shadow) and the accent
list in 8 (the store offers Magenta, Violet and Ink, and the stylesheet
defines all three), and closes 3 in part (`warning` and `info` exist; there
is no `success` token, and a completed action uses `profit`). The values
named in 4 and 5 now clear their bars: on white `profit` 5.4:1, `loss` 5.6,
`buy` 6.2 and `sell` 4.9, `muted-foreground` on `muted` 7.2, `ring` drawn at
full opacity on focus, `input` 3.9, the dark destructive Button 6.6, and
Analyzer's primary Button 15.9 and `input` 4.1. The pairs v3 adds
that fall short are listed in `DESIGN.md` under Values and contrast. Gap 2
(the layered HSL block and the `hsl(var(...))` rules for React Flow), the
unused `.sandbox` palette in 8, and 9 (the Analyzer `!important` overrides)
remain. The shared component table and the per-page counts below are the
baseline's and are not remeasured here.

## Method

- **Source:** commit `0c6cc1da9` (main, 9 Dec 2026). 708 `.ts` and `.tsx`
  files under `frontend/src`, tests and two generated files excluded.
- **Static analysis.** Each file is parsed, every class token in its string
  and template literals is classified as a Tailwind utility and checked against
  the scales in `DESIGN.md`, and JSX is inspected for raw buttons, tables,
  icons and P&L colouring. Counts are occurrences in the source, not elements
  on screen.
- **Per page** means the page's module, every page and component module it
  imports (followed transitively, except the shared `components/ui/` and
  `components/layout/`), and the library modules those import directly. A
  feature component imported by two pages counts on both; the totals count
  each file once. States are read from the whole import closure, hooks and
  API modules included.
- **Heuristics, stated so they can be checked:**
  - *Colour-only P&L* is a conditional on a value's sign (`x >= 0 ? ... : ...`,
    `if (x > 0) return ...`, `isProfit(x) ? ...`) that picks a green or red
    class, in a file that talks about P&L, where the file never prefixes a `+`.
  - *Tables without tabular figures* are tables in a file that never sets
    `tabular-nums` (or the `.mono-data` class).
  - *States* are markers in the page's modules: a skeleton, spinner or
    "Loading" text for loading; an `EmptyState`, a length check or "No ..."
    text for empty; an inline error (`isError`, `error &&`, an `Alert`,
    `role="alert"`) for error, a toast alone not counting; `refetch(` or a
    Retry or Try again control for retry. A page that reads no data is
    `static` and needs none.
- **What static analysis cannot see** is listed at the end; the design eval
  suite measures those on rendered pages.

## Headline

| Measure | Count | Rule in DESIGN.md |
| --- | ---: | --- |
| Arbitrary Tailwind values (`text-[13px]`, `w-[120px]`, `bg-[#hex]`) | 1,794 | tokens and scales only |
| Raw palette classes | 2,205 | [colour.palette] |
| of which a semantic token exists for the role | 1,885 | [colour.token] |
| Hex colours in TypeScript | 457 | [colour.palette] |
| Font sizes off the six-size scale | 1,140 | [type.scale] |
| Font sizes below 12px | 981 | [type.min] |
| Weight 700 (`font-bold`) | 251 | [type.weight] |
| Spacing off the 4px scale | 970 | [space.scale] |
| Radius classes off the scale, by name | 15 | [radius.scale] |
| Shadows off the scale (`xl`, `2xl`, glows) | 35 | [shadow.scale] |
| Layers off the scale | 5 | [layer.scale] |
| Durations outside 100 to 300ms | 5 | [motion.duration] |
| Clickable elements not built from the shared Button | 373 | [component.raw] |
| Tables without tabular figures | 71 of 111 | [number.tabular] |
| Sign-coloured P&L without a `+` sign | 32 sites in 15 files | [pnl.sign] |
| Data pages without a loading state | 18 of 107 | [state.designed] |
| Data pages without an empty state | 26 of 107 | [state.designed] |
| Data pages without an inline error state | 33 of 107 | [state.designed] |
| Data pages with a retry control | 16 of 107 | [state.designed] |

## Tokens: the gaps that one change closes everywhere

These sit in `index.css` and the theme store. Fixing them first is what the
loop's third step means: each lands on every page at once.

1. **The trading colours have no utilities.** `--profit`, `--loss`, `--buy`
   and `--sell` are HSL triplets in a layered block and are not mapped into
   `@theme`, so `text-profit` does not exist and the 60 `text-buy` and
   `bg-sell` classes in the Flow nodes render no colour. Every P&L and order
   side on every page uses a raw palette class instead.
2. **Two token systems.** The base tokens are declared as HSL triplets and
   again as `oklch()`; the `oklch()` set wins, so every `hsl(var(--x))` in
   `index.css` (React Flow, `.scrollbar-thin`) and in four TypeScript sites is
   an invalid colour.
3. **No success, warning or info tokens.** Amber (362 uses), yellow (82) and
   the Alert `warning` variant are raw palette.
4. **Light-theme contrast** of the values at that commit, against white:
   - `profit` 3.4:1, `loss` 3.8:1, `buy` 3.6:1, `sell` 2.8:1, all below 4.5:1
     for text;
   - the raw classes standing in for them: `text-green-600` 3.2:1,
     `text-green-500` 2.2:1, `text-emerald-600` 3.7:1, `text-amber-600` 3.2:1;
   - `muted-foreground` on `muted` 4.3:1 (table header rows, hover rows);
   - `ring` 2.6:1 at full opacity, and every shared control draws it at 50
     percent;
   - `input` 1.3:1: the edge of every text field is decorative-strength.
5. **Dark and Analyze mode contrast:** the destructive Button is white on
   `destructive/60` in dark, about 2.9:1; Analyze mode's primary button is
   white on violet, 2.8:1; Analyze mode's `input` edge is 1.7:1.
6. **Radius base.** `--radius` is 10px, so `rounded-lg` is 10px and
   `rounded-xl` 14px, both off the 0, 4, 6, 8, 12 scale: every Card (421
   elements) and every Dialog is off by value until `--radius` is 8px.
7. **Cards cast a shadow** (`shadow-sm`); the standard puts in-page surfaces
   on a border alone.
8. **Accent themes:** the store's type lists stone, red, rose and yellow,
   which have no CSS. The `.sandbox` palette is never applied.
9. **Analyze mode** repaints palette classes with 12 `!important` overrides
   instead of tokens.

## Shared components

| Component | Gap against DESIGN.md |
| --- | --- |
| Button | no `buy` and `sell` variants; focus ring at 50 percent; destructive dark style fails contrast; sizes are 32 to 40px with no 44px touch size; `gap-1.5` (6px) in `sm` |
| Badge | no `profit`, `loss`, `buy`, `sell`, `warning`, `success` variants; 39 uses pass undefined variants (`BUY`, `live`, `success`, `MIS` and others) and render the base style |
| Card | radius 14px; `shadow-sm`; title `leading-none` at 16px, not `text-lg` |
| Table | no numeric column alignment or `tabular-nums`; no compact density; row height from `p-2` (about 37px), not 36 or 32 |
| Alert | `warning` is amber palette, no `info` or `success` |
| Input, Select, Textarea | `input` edge 1.3:1; focus ring at 50 percent |
| DropdownMenu, Select items | `py-1.5` (6px) padding |
| Tabs | `p-[3px]` list padding |
| Sheet | opens in 500ms (standard: 300) |
| Dialog | `rounded-lg` (10px at that commit), standard `rounded-xl` at 12px |
| EmptyState | used in 5 files; most pages write their own "No ..." line |
| Missing | ErrorState, PageHeader, StatTile, and Money, Price and Pnl formatters do not exist; pages build each by hand |
| Unused | Sidebar, Resizable, Avatar are not imported anywhere |

## By rule

### Arbitrary values: 1,794

1,170 are font sizes (`text-[10px]` 541, `text-[11px]` 269, `text-[9px]`
149, `text-[13px]` 104, `text-[12px]` 64), 414 are widths and heights
(`min-w-[120px]` 34, `w-[100px]` 30 and the like, mostly fixed table column
widths), 71 are other utilities (`ring-[3px]` 12 in the shared controls,
`bg-foreground/[0.06]` and similar opacity steps), 25 grid templates, 21
colours, 20 shadows, 18 positions, 15 line heights, 13 letter spacings, 11
radii, 11 spacings and 5 layers.

### Colour: 2,205 palette classes and 457 hex literals

| Role the palette class stands in for | Hues | Uses |
| --- | --- | ---: |
| `profit` or `success` | green, emerald, lime | 638 |
| `loss` or `destructive` | red, rose | 526 |
| `warning` | amber, yellow | 444 |
| `buy` or `info` | blue, sky | 170 |
| `sell` or `warning` | orange | 64 |
| `foreground`, `muted-foreground` or `border` | gray, slate, neutral, zinc | 43 |
| no token: decoration or chart series | cyan 101, purple 91, pink 56, violet 50, teal 11, indigo 10, fuchsia 1 | 320 |

Hex literals sit mostly in chart and editor code: the `/tools` Plotly pages
(SectorRotation 28, OIProfile 17, GammaDensity, GEXDashboard and MaxPain 14
each, IVSmile, OIRange and OITracker 12 each), the chart terminal settings
(`lib/trading/profileSettings.ts` 26, `chartTheme.ts` 13, `terminal.ts` 13),
the CodeMirror themes (`python-editor.tsx` 28, `log-viewer.tsx` 20,
`json-editor.tsx` 13) and the agent mascot palette (17). The standard routes
all of them through one chart palette read from the tokens.

### Typography

- **Off the scale: 1,140.** 981 below 12px (`text-[8px]` to `text-[11px]`),
  104 at 13px, 34 at 20px (`text-xl`), 7 at 15px, 3 at 17px, and 11 others:
  display sizes on pages that are not public (the 404, error and rate-limit
  pages, backtest results, the Token page, the Playground), Home's 60px and
  72px, and one size set in `em`.
- **Below 12px by folder:** `components/flow` 400, `components/trading`
  223, `components/agent` 125, `components/strategy-builder` 81,
  `pages/strategy` 53, and the bottom bar labels (10px).
- **Weight 700:** 251 uses, mostly page titles (`text-2xl font-bold` on about
  60 pages) and KPI figures.
- **Sizes per view** and **line heights** need rendering; the suite counts
  them.

### Spacing: 970 off the scale

6px 787 (`p-1.5`, `gap-1.5`, `py-1.5`, much of it in shared menus and
buttons), 10px 112, 1px 29, 14px 20, 3px 8, 28px 5, 36px 4, and six single
values.

### Radii and shadows

By class name, 15 radii (`rounded-2xl` 4, `rounded-xs` 3, eight arbitrary)
and 35 shadows (`shadow-2xl` 8, `shadow-xl` 7, 20 arbitrary glows and inset
indicators). By value, the 10px base of that commit also puts every
`rounded-lg` (314) and `rounded-xl` (39) off the scale (see Tokens 6).

### Clickable elements not built from the shared Button: 373

356 raw `<button>` elements and 17 `onClick` handlers on `div`, `span` or
`img`, in 111 files. The chart terminal holds 213 (`ChartPane.tsx` 45,
`DrawingStyleBar.tsx` 23, `ScriptPanel.tsx` 12, `StrategiesPanel.tsx` 12,
`DrawingRail.tsx` 10); then the strategy wizard 13, the Flow config panel 9.
The shared Button is used 890 times.

### Tables without tabular figures: 71 of 111

In 39 of the 58 files that render a table, including the four core trading
tables: [`OrderBook.tsx`](../../frontend/src/pages/OrderBook.tsx),
[`TradeBook.tsx`](../../frontend/src/pages/TradeBook.tsx),
[`Positions.tsx`](../../frontend/src/pages/Positions.tsx) and
[`Holdings.tsx`](../../frontend/src/pages/Holdings.tsx) (they set prices in
`font-mono`, which lines digits up only by accident of the font), plus the
dock's `PositionsTable.tsx`, the strategy detail page (12 tables), the Sandbox
P&L and commissions pages (4 each) and the monitoring dashboards.

### P&L shown by colour alone: 32 sites in 15 files

`components/strategy-builder/PositionsPanel.tsx` 6, `pages/CustomStraddle.tsx`
5, `pages/OptionChain.tsx` 4, `pages/Dashboard.tsx` 2 (the Unrealised and
Realised P&L tiles), `pages/SandboxPnL.tsx` 2, `lib/sandboxCharges.ts` 2,
`components/strategy-builder/PnLTab.tsx` 2, `components/trading/BacktestResultTabs.tsx`
2, and one each in `InstrumentCard.tsx`, `PayoffCard.tsx`, `SetSLDialog.tsx`,
`BacktestPanel.tsx`, `StrategyBooks.tsx`, `HealthMonitor.tsx` and `Token.tsx`.
No P&L anywhere uses the `profit` or `loss` token, because neither has a
utility (Tokens 1).

### Numbers formatted by hand

`toFixed(2)` 159 times, `toFixed(1)` 63, `toLocaleString()` with no locale 51
(Western grouping on most browsers), local Lakh and Crore helpers on the
Dashboard; the rupee sign appears in 14 files. The shared formatters in
`lib/trading/format.ts` exist and most pages do not use them. The Dashboard
shows `0.00` when the funds read returns nothing, and `...` while loading.

### Designed states

107 of the 114 page routes read data; the 7 that do not are `static` in the
table below.

- **No loading state (18):** `/`, `/faq`, `/reset-password`, `/error`,
  `/portfolio-backtester` and its results, `/sip-backtester` and its results,
  `/portfolio-analyzer`, `/scalping`, `/ivchart`, `/maxpain`,
  `/strikeprofile`, `/chart/test`, `/python/new`, `/python/guide`,
  `/chartink/new`, `/devices`.
- **No empty state (26):** `/dashboard`, `/apikey`, `/pnl-tracker`,
  `/sandbox`, `/sandbox/calculator`, `/leverage`, `/admin`, `/telegram`,
  `/telegram/config`, `/alerts`, `/slack`, `/discord`,
  `/python/:strategyId/edit`, `/tradingview`, `/gocharting`, and the sign-in
  and broker pages (`/`, `/faq`, `/setup`, `/login`, `/reset-password`,
  `/error`, `/device`, `/broker/config`, `/broker/:broker/totp`,
  `/broker/samco/auth`, `/:broker/auth`), several of which show no list and
  need none.
- **No inline error state (33):** every options analytics tool except the
  option chain (`/ivchart`, `/oitracker`, `/oirange`, `/gammadensity`,
  `/maxpain`, `/straddle`, `/straddlepnl`, `/volsurface`, `/gex`,
  `/strikeprofile`, `/ivsmile`, `/oiprofile`, `/arbitrage`), the WebSocket
  test pages (5 routes), `/pnl-tracker`, `/sandbox/mypnl`, `/analyzer`,
  `/logs/sandbox`, `/logs/live`, `/health`, `/admin`, `/admin/freeze`,
  `/admin/timings`, the Telegram pages (3), `/python/:strategyId/schedule`,
  `/`, `/faq`. These report a failed read by toast only.
- **Retry:** 16 data pages offer one; the order book, positions, trade book
  and holdings do not.

## Key pages

| Page | Modules | Main gaps |
| --- | ---: | --- |
| `/dashboard` | 3 | P&L by colour alone and without `₹`; `0.00` on a failed read; `...` as loading; no empty state; 61 palette classes; KPI figures in `font-bold` |
| `/trading` | 189 | 601 arbitrary values, 295 sizes below 12px, 289 spacing off scale, 213 raw clickables, 154 hex literals (chart settings) |
| `/agent` | 117 | 329 arbitrary values, 175 sizes off scale (13px body), 187 spacing off scale, 85 hex literals (mascot, code themes) |
| Agent settings | 48 | 58 palette classes (status colours), 15 spacing off scale |
| `/tools` | 2 | 20 palette classes on the tool tiles (category colours), 13 of them for roles that have a token |
| `/optionchain` | 5 | 37 palette classes; change columns by colour alone (4 sites); 12 `font-bold` |
| `/flow` | 2 | close to the standard; the editor it opens (`/flow/editor/:id`, 72 modules) has 328 arbitrary values and 256 sizes below 12px |
| `/orderbook` | 7 | no `tabular-nums`; no retry; 33 palette classes for status and side |
| `/positions` | 5 | no `tabular-nums`; 49 palette classes for P&L and side; no retry |
| `/login` | 3 | display sizes allowed; one `shadow-2xl` |

## Per page

Columns are counts for the page and its own modules. States: `L` loading,
`E` empty, `X` inline error, `R` retry, `.` absent.

| Route | Files | Arbitrary | Hex | Raw palette | Size off scale | Below 12px | Bold | Spacing off | Radius or shadow off | Raw clickables | Tables without tabular | Colour-only P&L | States |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `/` | 2 | 3 | 0 | 49 | 7 | 0 | 7 | 6 | 1 | 0 | 0 | 0 | .... |
| `/faq` | 1 | 0 | 0 | 0 | 2 | 0 | 3 | 0 | 0 | 0 | 0 | 0 | .... |
| `/setup` | 2 | 0 | 0 | 6 | 1 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | L.X. |
| `/login` | 3 | 0 | 0 | 0 | 1 | 0 | 1 | 0 | 1 | 0 | 0 | 0 | L.X. |
| `/reset-password` | 2 | 1 | 0 | 13 | 0 | 0 | 0 | 0 | 0 | 2 | 0 | 0 | ..X. |
| `/download` | 1 | 0 | 0 | 0 | 0 | 0 | 1 | 3 | 0 | 0 | 1 | 0 | static |
| `/error` | 1 | 1 | 0 | 2 | 2 | 0 | 3 | 0 | 0 | 0 | 0 | 0 | ..X. |
| `/rate-limited` | 1 | 1 | 0 | 4 | 3 | 0 | 2 | 0 | 0 | 0 | 0 | 0 | static |
| `/device` | 3 | 0 | 0 | 1 | 3 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | L.X. |
| `/broker` | 5 | 0 | 0 | 4 | 0 | 0 | 1 | 1 | 0 | 1 | 0 | 0 | LEX. |
| `/broker/config` | 2 | 1 | 0 | 3 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | L.X. |
| `/broker/:broker/totp` | 5 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 1 | 1 | 0 | 0 | L.X. |
| `/broker/samco/auth` | 3 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | L.X. |
| `/:broker/auth` | 5 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 1 | 1 | 0 | 0 | L.X. |
| `/dashboard` | 3 | 2 | 0 | 61 | 1 | 0 | 8 | 1 | 0 | 0 | 0 | 2 | L.X. |
| `/positions` | 5 | 19 | 0 | 88 | 0 | 0 | 3 | 1 | 0 | 0 | 1 | 0 | LEX. |
| `/orderbook` | 7 | 29 | 0 | 38 | 1 | 1 | 1 | 2 | 0 | 0 | 2 | 0 | LEX. |
| `/tradebook` | 6 | 0 | 0 | 18 | 0 | 0 | 1 | 1 | 0 | 0 | 1 | 0 | LEX. |
| `/holdings` | 4 | 0 | 0 | 29 | 0 | 0 | 3 | 0 | 0 | 0 | 1 | 0 | LEX. |
| `/search/token` | 2 | 0 | 0 | 2 | 2 | 0 | 1 | 2 | 0 | 5 | 0 | 1 | LEX. |
| `/search` | 1 | 1 | 0 | 0 | 0 | 0 | 2 | 0 | 0 | 0 | 1 | 0 | LEX. |
| `/apikey` | 3 | 0 | 0 | 13 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | L.X. |
| `/platforms` | 1 | 0 | 0 | 3 | 0 | 0 | 2 | 0 | 0 | 0 | 0 | 0 | static |
| `/tradingview` | 2 | 0 | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 1 | 0 | 0 | L.X. |
| `/portfolio-backtester` | 5 | 7 | 0 | 3 | 6 | 6 | 1 | 1 | 0 | 3 | 0 | 0 | .EX. |
| `/portfolio-backtester/results` | 12 | 14 | 36 | 85 | 13 | 12 | 2 | 26 | 0 | 0 | 0 | 0 | .EX. |
| `/sip-backtester` | 6 | 7 | 0 | 0 | 6 | 6 | 1 | 1 | 0 | 3 | 0 | 0 | .EX. |
| `/sip-backtester/results` | 6 | 4 | 16 | 28 | 5 | 4 | 2 | 1 | 0 | 1 | 0 | 0 | .EX. |
| `/portfolio-analyzer` | 5 | 5 | 0 | 31 | 3 | 3 | 1 | 9 | 0 | 0 | 0 | 0 | .EX. |
| `/sector-rotation` | 2 | 6 | 28 | 12 | 0 | 0 | 1 | 8 | 0 | 3 | 0 | 0 | LEX. |
| `/gocharting` | 1 | 0 | 0 | 3 | 0 | 0 | 1 | 0 | 0 | 1 | 0 | 0 | L.X. |
| `/pnl-tracker` | 3 | 0 | 16 | 13 | 0 | 0 | 5 | 2 | 0 | 0 | 0 | 0 | L... |
| `/sandbox` | 2 | 0 | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | L.X. |
| `/sandbox/mypnl` | 2 | 0 | 0 | 2 | 0 | 0 | 12 | 0 | 0 | 0 | 4 | 2 | LE.. |
| `/sandbox/commissions` | 3 | 0 | 0 | 2 | 0 | 0 | 2 | 0 | 0 | 0 | 4 | 2 | LEX. |
| `/sandbox/calculator` | 3 | 0 | 0 | 2 | 1 | 0 | 2 | 2 | 0 | 0 | 0 | 2 | L.X. |
| `/analyzer` | 1 | 5 | 0 | 40 | 0 | 0 | 5 | 0 | 0 | 0 | 1 | 0 | LE.. |
| `/tools` | 2 | 0 | 0 | 20 | 0 | 0 | 2 | 0 | 0 | 0 | 0 | 0 | static |
| `/scalping` | 10 | 8 | 17 | 36 | 3 | 3 | 1 | 6 | 0 | 3 | 0 | 1 | .EX. |
| `/optionchain` | 5 | 4 | 0 | 37 | 5 | 4 | 12 | 7 | 0 | 4 | 0 | 4 | LEXR |
| `/ivchart` | 4 | 5 | 13 | 10 | 1 | 0 | 0 | 2 | 0 | 0 | 0 | 0 | .E.. |
| `/oitracker` | 4 | 5 | 12 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | LE.. |
| `/oirange` | 4 | 5 | 12 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | LE.. |
| `/gammadensity` | 4 | 7 | 14 | 4 | 2 | 2 | 2 | 0 | 0 | 0 | 0 | 0 | LE.. |
| `/maxpain` | 4 | 5 | 14 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | .E.. |
| `/straddle` | 3 | 5 | 17 | 0 | 1 | 0 | 0 | 6 | 0 | 3 | 0 | 0 | LE.. |
| `/straddlepnl` | 3 | 9 | 15 | 11 | 1 | 0 | 0 | 9 | 0 | 3 | 1 | 5 | LE.. |
| `/volsurface` | 3 | 5 | 10 | 0 | 0 | 0 | 1 | 1 | 0 | 1 | 0 | 0 | LE.. |
| `/gex` | 4 | 8 | 14 | 14 | 0 | 0 | 1 | 4 | 0 | 0 | 1 | 0 | LE.. |
| `/strikeprofile` | 5 | 7 | 11 | 0 | 0 | 0 | 2 | 5 | 0 | 1 | 0 | 0 | .E.. |
| `/ivsmile` | 4 | 5 | 12 | 6 | 0 | 0 | 1 | 0 | 0 | 0 | 1 | 0 | LE.. |
| `/oiprofile` | 3 | 6 | 17 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | LE.. |
| `/arbitrage` | 3 | 0 | 0 | 4 | 0 | 0 | 1 | 9 | 0 | 0 | 0 | 0 | LE.. |
| `/strategybuilder` | 33 | 147 | 55 | 273 | 108 | 100 | 23 | 89 | 2 | 33 | 0 | 8 | LEX. |
| `/strategybuilder/portfolio` | 3 | 14 | 0 | 62 | 13 | 13 | 6 | 6 | 0 | 3 | 0 | 0 | LEX. |
| `/websocket/test` | 3 | 19 | 0 | 86 | 14 | 13 | 5 | 15 | 4 | 5 | 1 | 0 | LE.. |
| `/websocket/order` | 3 | 11 | 0 | 46 | 7 | 6 | 2 | 4 | 3 | 0 | 1 | 0 | LE.. |
| `/chart/test` | 3 | 3 | 13 | 4 | 0 | 0 | 1 | 0 | 0 | 2 | 0 | 0 | .EX. |
| `/websocket/test/20` | 3 | 19 | 0 | 86 | 14 | 13 | 5 | 15 | 4 | 5 | 1 | 0 | LE.. |
| `/websocket/test/30` | 3 | 19 | 0 | 86 | 14 | 13 | 5 | 15 | 4 | 5 | 1 | 0 | LE.. |
| `/websocket/test/50` | 3 | 19 | 0 | 86 | 14 | 13 | 5 | 15 | 4 | 5 | 1 | 0 | LE.. |
| `/python` | 1 | 2 | 0 | 23 | 1 | 1 | 4 | 1 | 0 | 0 | 0 | 0 | LEX. |
| `/python/new` | 2 | 0 | 0 | 10 | 0 | 0 | 1 | 0 | 0 | 2 | 0 | 0 | .EX. |
| `/python/:strategyId/edit` | 1 | 1 | 0 | 12 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | L.X. |
| `/python/:strategyId/logs` | 1 | 6 | 0 | 1 | 0 | 0 | 1 | 2 | 0 | 1 | 0 | 0 | LEX. |
| `/python/:strategyId/schedule` | 2 | 0 | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 1 | 0 | 0 | LE.. |
| `/python/guide` | 1 | 1 | 0 | 14 | 0 | 0 | 1 | 0 | 0 | 0 | 4 | 0 | .EX. |
| `/strategy` | 3 | 1 | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 1 | 0 | LEXR |
| `/strategy/new` | 3 | 25 | 0 | 11 | 25 | 25 | 1 | 40 | 0 | 13 | 0 | 0 | LEXR |
| `/strategy/:strategyId` | 4 | 30 | 0 | 28 | 33 | 28 | 4 | 32 | 0 | 2 | 12 | 0 | LEXR |
| `/strategy/:strategyId/edit` | 4 | 25 | 0 | 11 | 25 | 25 | 1 | 40 | 0 | 13 | 0 | 0 | LEXR |
| `/chartink` | 1 | 0 | 0 | 8 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | LEX. |
| `/chartink/new` | 1 | 0 | 0 | 3 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | .EX. |
| `/chartink/:strategyId` | 1 | 0 | 0 | 4 | 0 | 0 | 1 | 0 | 0 | 0 | 1 | 0 | LEX. |
| `/chartink/:strategyId/configure` | 1 | 1 | 0 | 3 | 0 | 0 | 1 | 0 | 0 | 0 | 1 | 0 | LEX. |
| `/flow` | 2 | 2 | 0 | 4 | 0 | 0 | 1 | 0 | 0 | 2 | 0 | 0 | LEXR |
| `/flow/shortcuts` | 1 | 1 | 0 | 0 | 0 | 0 | 1 | 1 | 0 | 0 | 0 | 0 | static |
| `/leverage` | 1 | 2 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | L.XR |
| `/admin` | 1 | 0 | 0 | 10 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | L... |
| `/admin/freeze` | 1 | 1 | 0 | 0 | 0 | 0 | 4 | 1 | 0 | 0 | 1 | 0 | LE.. |
| `/admin/holidays` | 1 | 5 | 0 | 2 | 0 | 0 | 4 | 0 | 0 | 0 | 1 | 0 | LEX. |
| `/admin/timings` | 1 | 1 | 0 | 9 | 0 | 0 | 1 | 0 | 0 | 0 | 1 | 0 | LE.. |
| `/admin/diagnostics` | 2 | 0 | 0 | 17 | 0 | 0 | 2 | 2 | 0 | 4 | 2 | 0 | LEX. |
| `/admin/remote-mcp` | 1 | 0 | 0 | 5 | 0 | 0 | 4 | 1 | 0 | 0 | 1 | 0 | LEX. |
| `/admin/device-sign-in` | 1 | 0 | 0 | 0 | 0 | 0 | 1 | 2 | 0 | 0 | 0 | 0 | LEX. |
| `/telegram` | 1 | 0 | 0 | 8 | 0 | 0 | 5 | 0 | 0 | 0 | 1 | 0 | L.X. |
| `/telegram/config` | 1 | 0 | 0 | 5 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | L... |
| `/telegram/users` | 1 | 1 | 0 | 2 | 0 | 0 | 5 | 1 | 0 | 0 | 1 | 0 | LE.. |
| `/telegram/analytics` | 1 | 0 | 0 | 6 | 0 | 0 | 5 | 0 | 0 | 0 | 1 | 0 | LE.. |
| `/whatsapp` | 2 | 0 | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | LEX. |
| `/alerts` | 1 | 0 | 0 | 3 | 0 | 0 | 1 | 0 | 0 | 0 | 1 | 0 | L.X. |
| `/slack` | 1 | 0 | 0 | 1 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | L.X. |
| `/discord` | 1 | 0 | 0 | 1 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | L.X. |
| `/logs` | 1 | 0 | 0 | 6 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | static |
| `/logs/live` | 1 | 0 | 0 | 16 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | LE.. |
| `/logs/sandbox` | 1 | 5 | 0 | 40 | 0 | 0 | 5 | 0 | 0 | 0 | 1 | 0 | LE.. |
| `/logs/security` | 1 | 6 | 0 | 10 | 0 | 0 | 7 | 3 | 0 | 1 | 5 | 0 | LEX. |
| `/logs/traffic` | 1 | 1 | 0 | 0 | 0 | 0 | 4 | 0 | 0 | 0 | 2 | 0 | LEX. |
| `/logs/latency` | 1 | 1 | 0 | 20 | 1 | 0 | 15 | 0 | 0 | 0 | 3 | 0 | LEXR |
| `/health` | 3 | 2 | 15 | 27 | 0 | 0 | 2 | 0 | 0 | 0 | 3 | 1 | LE.. |
| `/profile` | 3 | 0 | 0 | 68 | 0 | 0 | 1 | 0 | 0 | 3 | 0 | 0 | LEX. |
| `/master-contract` | 2 | 0 | 0 | 8 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | LEX. |
| `/action-center` | 3 | 0 | 0 | 19 | 0 | 0 | 6 | 0 | 0 | 0 | 1 | 0 | LEX. |
| `/devices` | 3 | 0 | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | .EX. |
| `/playground` | 7 | 16 | 0 | 76 | 15 | 14 | 0 | 20 | 0 | 6 | 0 | 0 | LEX. |
| `/trading` | 189 | 601 | 154 | 258 | 373 | 295 | 3 | 289 | 26 | 213 | 4 | 6 | LEXR |
| `/agent` | 117 | 329 | 85 | 120 | 175 | 122 | 0 | 187 | 10 | 31 | 2 | 2 | LEXR |
| `/agent/c/:conversationId` | 117 | 329 | 85 | 120 | 175 | 122 | 0 | 187 | 10 | 31 | 2 | 2 | LEXR |
| `/agent/config/:section?` | 48 | 19 | 0 | 58 | 8 | 4 | 0 | 15 | 0 | 4 | 0 | 0 | LEXR |
| `/historify` | 5 | 7 | 0 | 19 | 2 | 2 | 0 | 8 | 0 | 4 | 3 | 0 | LEXR |
| `/historify/charts` | 26 | 28 | 13 | 0 | 15 | 8 | 0 | 10 | 2 | 20 | 0 | 0 | LEXR |
| `/historify/charts/:symbol` | 26 | 28 | 13 | 0 | 15 | 8 | 0 | 10 | 2 | 20 | 0 | 0 | LEXR |
| `/flow/editor/:id` | 72 | 328 | 10 | 58 | 256 | 256 | 4 | 198 | 0 | 1 | 0 | 0 | LEXR |
| `*` | 1 | 1 | 0 | 0 | 2 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | static |

## Worst offenders

The score adds every counted gap except palette classes with no token:
arbitrary values, hex literals, palette classes with a token, sizes, weights,
radii, shadows, spacing, layers, durations, raw clickables, tables without
tabular figures and colour-only P&L. A page that shares its component with
another route (`/agent/c/:conversationId`, the WebSocket test depths) is
listed once.

### Pages

- `/trading`: 1923
- `/agent`: 942
- `/flow/editor/:id`: 837
- `/strategybuilder`: 705
- `/portfolio-backtester/results`: 166
- `/strategy/:strategyId`: 141
- `/playground`: 120
- `/strategy/new`: 115
- `/strategy/:strategyId/edit`: 115
- `/websocket/test`: 114
- `/agent/config/:section?`: 104
- `/strategybuilder/portfolio`: 102
- `/historify/charts`: 88
- `/scalping`: 75
- `/optionchain`: 74

### Files

| File | Score | Arbitrary | Hex | Raw palette | Size off scale | Spacing off | Raw clickables |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `components/flow/panels/ConfigPanel.tsx` | 217 | 81 | 0 | 52 | 72 | 2 | 9 |
| `pages/strategy/Detail.tsx` | 141 | 30 | 0 | 28 | 33 | 32 | 2 |
| `pages/strategy/Wizard.tsx` | 115 | 25 | 0 | 11 | 25 | 40 | 13 |
| `pages/WebSocketTest.tsx` | 114 | 19 | 0 | 86 | 14 | 15 | 5 |
| `components/trading/StrategiesPanel.tsx` | 110 | 35 | 0 | 10 | 35 | 18 | 12 |
| `components/trading/ChartPane.tsx` | 106 | 22 | 0 | 8 | 9 | 18 | 45 |
| `components/flow/panels/NodePalette.tsx` | 103 | 19 | 8 | 112 | 11 | 9 | 1 |
| `components/trading/ScriptPanel.tsx` | 102 | 29 | 0 | 12 | 21 | 28 | 12 |
| `pages/StrategyPortfolio.tsx` | 102 | 14 | 0 | 62 | 13 | 6 | 3 |
| `components/strategy-builder/PositionsPanel.tsx` | 97 | 17 | 0 | 44 | 14 | 15 | 1 |
| `components/strategy-builder/PnLTab.tsx` | 89 | 24 | 0 | 35 | 17 | 4 | 0 |
| `components/agent/ModelPicker.tsx` | 87 | 52 | 0 | 7 | 11 | 15 | 0 |
| `components/strategy-builder/ManualLegBuilder.tsx` | 87 | 18 | 0 | 27 | 13 | 13 | 6 |
| `pages/OptionChain.tsx` | 74 | 4 | 0 | 37 | 5 | 7 | 4 |
| `pages/Positions.tsx` | 72 | 19 | 0 | 88 | 0 | 0 | 0 |
| `components/agent/viz/InstrumentCard.tsx` | 71 | 19 | 0 | 19 | 18 | 14 | 0 |
| `components/flow/panels/CustomLegsFields.tsx` | 69 | 26 | 0 | 9 | 26 | 3 | 5 |
| `components/trading/BacktestPanel.tsx` | 69 | 28 | 0 | 4 | 27 | 6 | 3 |
| `pages/Profile.tsx` | 67 | 0 | 0 | 65 | 0 | 0 | 2 |
| `pages/PortfolioBacktesterResults.tsx` | 64 | 0 | 10 | 41 | 1 | 10 | 0 |
| `components/flow/panels/MarginPositionsFields.tsx` | 61 | 27 | 0 | 6 | 26 | 1 | 1 |
| `components/strategy-builder/TemplateGrid.tsx` | 59 | 7 | 0 | 40 | 5 | 7 | 3 |
| `pages/WebSocketOrder.tsx` | 59 | 11 | 0 | 46 | 7 | 4 | 0 |
| `components/trading/OptionChainPanel.tsx` | 57 | 25 | 0 | 18 | 7 | 3 | 3 |
| `pages/SectorRotation.tsx` | 57 | 6 | 28 | 12 | 0 | 8 | 2 |

## What static analysis cannot see

These need the rendered page, and the design eval suite measures them:

- contrast of each piece of text against what is actually behind it, in each
  theme;
- text that overflows, is clipped, or overlaps, and sideways page scroll at
  each width;
- focus indicators that are invisible in practice;
- target sizes as rendered;
- font sizes, weights and line heights that come from inheritance rather than
  a class;
- the same component rendering differently on two pages;
- more than one primary button in a section;
- animations that ignore reduced motion, and their real durations;
- rows visible at 1440 x 900 on the trading tables.
