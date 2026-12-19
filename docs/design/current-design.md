# OpenAlgo's design before v3 (9 Dec 2026)

This records the visual design of the React frontend as the code built it at
commit `0c6cc1da9`, before the v3 look, without judging it. Every statement
below is true of that commit and not of the look now, which is what
[`DESIGN.md`](../../DESIGN.md) describes and `frontend/src/index.css` and
`frontend/src/components/ui/` build. The gap between this record and that
standard, counted page by page at the same baseline, is
[`ui-audit.md`](ui-audit.md).

**How the numbers were taken.** Every count below comes from the source at
commit `0c6cc1da9` (main, 9 Dec 2026). Every `.ts` and `.tsx` file under
`frontend/src` was parsed (708 files; tests, `src/test/` and the two generated
files `lib/trading/chromeIcons.ts` and `lib/trading/drawingToolMetadata.ts`
excluded), and every class token in its string and template literals was
classified as a Tailwind utility. A count is a number of occurrences in the
source, not a number of elements on screen: a class inside a list item counts
once however many rows render. Values are resolved against Tailwind 4 and
[`index.css`](../../frontend/src/index.css). The scanner that took them ships
with the design eval suite.

## Contents

1. [Stack](#stack)
2. [Tokens](#tokens)
3. [Colour palette in use](#colour-palette-in-use)
4. [Typography](#typography)
5. [Spacing](#spacing)
6. [Radii, shadows and layers](#radii-shadows-and-layers)
7. [Shared components](#shared-components)
8. [Layouts and navigation](#layouts-and-navigation)
9. [Numbers, P&L, dates and times](#numbers-pl-dates-and-times)
10. [Empty, loading and error states](#empty-loading-and-error-states)
11. [Icons](#icons)
12. [Motion](#motion)
13. [Light, dark and Analyze mode](#light-dark-and-analyze-mode)

## Stack

- React 19, Vite 8, Tailwind CSS 4 through `@tailwindcss/vite`, with
  `tw-animate-css` for enter and exit animations
  ([`package.json`](../../frontend/package.json)).
- There is no `tailwind.config` file. The theme is declared in CSS with
  `@theme inline` in [`index.css`](../../frontend/src/index.css), which is
  1,382 lines long and also holds the Flow editor, chart terminal, scrollbar,
  OpenScript syntax and agent animation styles.
- Shared components are shadcn-style wrappers over Radix primitives in
  [`components/ui/`](../../frontend/src/components/ui/), composed with
  `class-variance-authority` and `cn()` from
  [`lib/utils.ts`](../../frontend/src/lib/utils.ts).
- Theme state (light or dark, accent colour, Live or Analyze mode) lives in
  [`stores/themeStore.ts`](../../frontend/src/stores/themeStore.ts), persisted
  in local storage under `openalgo-theme`. See also
  [49 Themes](49-themes/README.md).
- Toasts are `sonner`; icons are `lucide-react`; charts are `openalgo-charts`
  (the `/trading` terminal), Plotly (the `/tools` analytics) and
  `@xyflow/react` (Flow).

## Tokens

### Two token systems in one file

[`index.css`](../../frontend/src/index.css) declares the base colour tokens
twice:

1. inside `@layer base`, as HSL channel triplets (`--background: 0 0% 100%`)
   meant for `hsl(var(--x))`;
2. after it, unlayered, as complete `oklch()` colours
   (`--background: oklch(1 0 0)`).

Unlayered declarations win over layered ones, so the `oklch()` values are the
ones in force for every token both blocks define. Tokens that only the layered
block defines keep their HSL triplets: `--profit`, `--loss`, `--buy`, `--sell`
and their `-foreground` pairs, and `--destructive-foreground`. The Flow node
colours (`--node-trigger` and the rest) are HSL triplets too.

Code that wraps a token in `hsl(var(--x))` therefore produces an invalid colour
whenever the token is an `oklch()` value. That happens in `index.css` (the
React Flow background, controls and minimap, `.scrollbar-thin`) and in four
places in TypeScript (`hsl(var(--primary))`). The comment above the scrollbar
rules in `index.css` records the consequence.

### Colour roles defined

The values in force, light (`:root`) and dark (`.dark`):

| Token | Light | Dark |
| --- | --- | --- |
| `--background` | `oklch(1 0 0)` (#ffffff) | `oklch(0.145 0 0)` (#0a0a0a) |
| `--foreground` | `oklch(0.145 0 0)` (#0a0a0a) | `oklch(0.985 0 0)` (#fafafa) |
| `--card`, `--popover` | `oklch(1 0 0)` | `oklch(0.205 0 0)` (#171717) |
| `--primary` | `oklch(0.205 0 0)` (#171717) | `oklch(0.922 0 0)` (#e5e5e5) |
| `--primary-foreground` | `oklch(0.985 0 0)` | `oklch(0.205 0 0)` |
| `--secondary`, `--muted`, `--accent` | `oklch(0.97 0 0)` (#f5f5f5) | `oklch(0.269 0 0)` (#262626) |
| `--muted-foreground` | `oklch(0.556 0 0)` (#737373) | `oklch(0.708 0 0)` (#a1a1a1) |
| `--destructive` | `oklch(0.577 0.245 27.325)` (#e7000b) | `oklch(0.704 0.191 22.216)` (#ff6467) |
| `--border` | `oklch(0.922 0 0)` (#e5e5e5) | `oklch(1 0 0 / 10%)` |
| `--input` | `oklch(0.922 0 0)` | `oklch(1 0 0 / 15%)` |
| `--ring` | `oklch(0.708 0 0)` (#a1a1a1) | `oklch(0.556 0 0)` (#737373) |
| `--chart-1` to `--chart-5` | orange, teal, slate blue, yellow, amber | blue, green, amber, violet, red |
| `--sidebar*` (8 tokens) | neutral greys | neutral greys, violet primary |
| `--radius` | `0.625rem` (10px) | same |

### Trading colours

Defined only as HSL triplets in the layered block, and **not mapped into
`@theme`**, so Tailwind generates no utility for them: the built stylesheet in
`frontend/dist` has no `.text-profit`, `.text-buy` or `.bg-sell` rule.

| Token | Light | Dark |
| --- | --- | --- |
| `--profit` | `142 76% 36%` (#16a249) | `142 69% 58%` (#4ade80) |
| `--loss` | `0 84% 60%` (#ef4343) | `0 91% 71%` (#f87272) |
| `--buy` | `217 91% 60%` (#3c83f6) | `217 91% 65%` (#5593f7) |
| `--sell` | `25 95% 53%` (#f97415) | `25 95% 63%` (#fa9247) |

Where they appear as classes: `text-buy`, `text-sell`, `bg-buy/20`,
`bg-sell/10` and similar, 60 occurrences, all in the Flow nodes under
[`components/flow/nodes/`](../../frontend/src/components/flow/nodes/). Those
classes render no colour. `--profit` and `--loss` are not referenced as
classes anywhere. P&L and order sides are coloured with raw palette classes
instead (see below). The `.badge-buy` and `.badge-sell` classes in
`index.css` hard-code green and red HSL values.

### Other token families

- Accent themes: `[data-theme="green" | "blue" | "violet" | "orange" | "slate" | "gray" | "neutral"]`
  override `--primary` and `--ring` (zinc is the default and has no override).
  The store's type also names stone, red, rose and yellow, which have no CSS;
  the Profile page offers eight (zinc, slate, gray, neutral, green, blue,
  violet, orange) in [`pages/Profile.tsx`](../../frontend/src/pages/Profile.tsx).
- `.analyzer`: a full dark violet palette applied instead of `.dark` in Analyze
  mode, plus `!important` overrides that repaint specific raw palette classes
  (`bg-green-50`, `text-red-700` and others) on the Profile page and in amber
  alerts.
- `.sandbox`: an amber palette that no code path applies (the store only ever
  adds `analyzer` or `dark`).
- Chart terminal: `--oa-band` and the `--oa-rail-*` family, mixed from the base
  tokens with `color-mix()`.
- OpenScript editor: `--oscript-*`, eight syntax colours per theme.

### Tokens used as classes

5,427 colour utilities reference a token. The most used:

| Token | Uses | Token | Uses |
| --- | ---: | --- | ---: |
| `muted-foreground` | 2,493 | `accent` | 157 |
| `muted` | 545 | `card` | 102 |
| `primary` | 414 | `ring` | 89 |
| `foreground` | 377 | `primary-foreground` | 64 |
| `border` | 377 | `popover` | 44 |
| `destructive` | 357 | `input` | 42 |
| `background` | 200 | `sell`, `buy` | 34, 26 |

`chart-1` to `chart-5` are not used as classes.

## Colour palette in use

Besides the tokens, the code uses Tailwind's raw palette directly: **2,205**
palette utilities across 21 hues, and 318 `dark:` variants that pair a light
shade with a dark one (88 files).

| Hue | Uses | Hue | Uses | Hue | Uses |
| --- | ---: | --- | ---: | --- | ---: |
| amber | 362 | cyan | 101 | sky | 46 |
| emerald | 336 | purple | 91 | gray | 25 |
| red | 307 | yellow | 82 | teal | 11 |
| green | 301 | orange | 64 | slate | 11 |
| rose | 219 | pink | 56 | indigo | 10 |
| blue | 124 | violet | 50 | neutral, zinc, fuchsia, lime | 9 |

The most frequent classes: `text-green-500` 76, `text-red-500` 75,
`bg-green-500` 75, `text-red-600` 74, `text-emerald-400` 68, `bg-emerald-500`
68, `text-green-600` 63, `bg-red-500` 59, `text-rose-400` 56.

**Hex colours.** 457 hex literals (158 distinct) appear in TypeScript strings.
Most are chart and editor colours: Plotly layouts in the `/tools` pages
([`SectorRotation.tsx`](../../frontend/src/pages/SectorRotation.tsx),
[`OIProfile.tsx`](../../frontend/src/pages/OIProfile.tsx),
[`GEXDashboard.tsx`](../../frontend/src/pages/GEXDashboard.tsx)), the chart
terminal ([`lib/trading/profileSettings.ts`](../../frontend/src/lib/trading/profileSettings.ts),
[`lib/trading/chartTheme.ts`](../../frontend/src/lib/trading/chartTheme.ts)),
and the CodeMirror themes in
[`python-editor.tsx`](../../frontend/src/components/ui/python-editor.tsx),
[`log-viewer.tsx`](../../frontend/src/components/ui/log-viewer.tsx) and
[`json-editor.tsx`](../../frontend/src/components/ui/json-editor.tsx).
Brand colours for Telegram, WhatsApp, Slack and Discord appear as arbitrary
classes (`text-[#25D366]`, 21 arbitrary colour classes in all). `index.css`
adds hex glows for the Flow editor (`#e879f9`, `#22d3ee`).

## Typography

### Families

No font is loaded: [`index.html`](../../frontend/index.html) has no font link
and `@theme` sets no `--font-sans`, so text uses Tailwind's default system
stack (`ui-sans-serif, system-ui, sans-serif` and the emoji fallbacks).
Monospace is Tailwind's `ui-monospace` stack through `font-mono` (463 uses),
the `.mono-data` class in `index.css`, and inline `fontFamily` in the three
CodeMirror wrappers.

### Sizes

24 distinct sizes, 4,053 font size utilities:

| Size | Pixels | Uses | Size | Pixels | Uses |
| --- | ---: | ---: | --- | ---: | ---: |
| `text-xs` | 12 | 1,385 | `text-xl` | 20 | 34 |
| `text-sm` | 14 | 1,107 | `text-3xl` | 30 | 30 |
| `text-[10px]` | 10 | 541 | `text-[8px]` | 8 | 20 |
| `text-[11px]` | 11 | 269 | `text-5xl` | 48 | 11 |
| `text-2xl` | 24 | 162 | `text-[14px]` | 14 | 9 |
| `text-[9px]` | 9 | 149 | `text-4xl` | 36 | 9 |
| `text-[13px]` | 13 | 104 | `text-[15px]` | 15 | 7 |
| `text-base` | 16 | 78 | `text-[17px]` | 17 | 3 |
| `text-lg` | 18 | 65 | `text-[12px]` | 12 | 64 |

Single uses: `text-6xl`, `text-7xl`, `text-[18px]`, `text-[10.5px]`,
`text-[9.5px]`, `text-[0.85em]`. 981 occurrences set a size below 12px
(`text-[8px]` to `text-[11px]`); they cluster in the Flow node panels, the
chart terminal panels, the strategy builder and the agent transcript. The
agent pages set most text at 13px and 14px (a comment in `index.css` says so).

### Weights

| Weight | Uses |
| --- | ---: |
| `font-medium` (500) | 837 |
| `font-semibold` (600) | 348 |
| `font-bold` (700) | 251 |
| `font-normal` (400) | 45 |

### Line heights

252 explicit line heights; everything else takes the line height Tailwind
pairs with the size. `leading-relaxed` 76, `leading-tight` 72, `leading-none`
40, `leading-4` 21, `leading-snug` 11, `leading-5` 11, `leading-[18px]` 9,
and seven others with three uses or fewer.

### The page header pattern

Most `Layout` pages open with an `<h1>`: `text-2xl font-bold` (61 variants of
it, some with `tracking-tight` or a leading icon), `text-3xl font-bold` on
about 17 pages (Holdings, Health, Analyzer, GoCharting and others), and
`text-2xl md:text-3xl` on the Dashboard. Full-screen surfaces use smaller
headers: `/agent` `text-base font-semibold`, Agent settings `text-base
font-semibold leading-none`, Historify `text-lg font-semibold`. Public pages
go larger: Home `text-5xl sm:text-6xl lg:text-7xl`, Login and FAQ
`text-4xl lg:text-5xl`, Download `text-4xl`.

## Spacing

8,114 spacing utilities (padding, margin, gap, space) resolve to these pixel
values:

| Pixels | Uses | Pixels | Uses | Pixels | Uses |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 8 | 2,679 | 32 | 129 | 14 | 20 |
| 4 | 1,335 | 0 | 124 | 40 | 14 |
| 12 | 1,155 | 10 | 112 | 3 | 8 |
| 16 | 969 | 20 | 62 | 28 | 5 |
| 6 | 787 | 48 | 39 | 96 | 5 |
| 24 | 314 | 64 | 36 | 36, 80 | 4 each |
| 2 | 279 | 1 | 29 | 13, 11, 56, 112 | 1 or 2 |

The page frame is `container mx-auto px-4 py-6` in
[`Layout.tsx`](../../frontend/src/components/layout/Layout.tsx) (16px sides,
24px top and bottom, 96px bottom on phones for the bottom bar). A
[`Card`](../../frontend/src/components/ui/card.tsx) pads 24px (`py-6`,
`px-6`) with a 24px gap between header, content and footer. Grids of cards use
`gap-4` (16px) or `gap-4 md:gap-6`.

## Radii, shadows and layers

### Radii

`--radius` is 10px, so `rounded-sm` is 6px, `rounded-md` 8px, `rounded-lg`
10px, `rounded-xl` 14px and `rounded-2xl` 18px. The bare `rounded` is
Tailwind's fixed 4px.

| Class | Pixels | Uses | Class | Pixels | Uses |
| --- | ---: | ---: | --- | ---: | ---: |
| `rounded` | 4 | 461 | `rounded-xl` | 14 | 39 |
| `rounded-lg` | 10 | 314 | `rounded-2xl` | 18 | 4 |
| `rounded-md` | 8 | 284 | `rounded-none` | 0 | 4 |
| `rounded-full` | pill | 209 | `rounded-xs` | 2 | 3 |
| `rounded-sm` | 6 | 40 | arbitrary (`[1px]` to `[18px]`) | various | 11 |

The shared components use: Card `rounded-xl` (14px), Dialog and Alert and
TabsList `rounded-lg` (10px), Button, Input, Select, Popover and Dropdown
`rounded-md` (8px), Badge `rounded-full`, the dialog close button `rounded-xs`.
The chart rail buttons use 6px in CSS.

### Shadows

135 shadow utilities: `shadow-lg` 41, `shadow-sm` 35, `shadow-md` 13,
`shadow-2xl` 8, `shadow-xs` 8, `shadow-xl` 7, and 20 arbitrary shadows (glows
on status dots such as `shadow-[0_0_8px_rgba(52,211,153,0.8)]`, inset
underline indicators, one `shadow-[0_14px_40px_rgba(0,0,0,0.4)]`). Card uses
`shadow-sm`; Dialog, Sheet and Popover `shadow-lg` or `shadow-md`; outline
buttons and inputs `shadow-xs`. The Flow editor adds neon glows in
`index.css`.

### Layers

`z-50` 32 uses (Navbar, bottom bar, every Radix overlay), `z-10` 27, `z-30`
12, `z-20` 11, `z-40` 11, plus `z-0`, `z-auto` and five arbitrary values
(`z-[1]`, `z-[11]`, `z-[15]`, `z-[60]`, `z-[100]`). The chart rail tab sets
`z-index: 21` in CSS. Sonner manages its own layer.

## Shared components

38 files in [`components/ui/`](../../frontend/src/components/ui/), 35 of them
components. Counts are files that import each one, and JSX uses of each
variant.

| Component | Files | Variants and sizes as built | Use in the source |
| --- | ---: | --- | --- |
| [Button](../../frontend/src/components/ui/button.tsx) | 195 | variants `default`, `destructive`, `outline`, `secondary`, `ghost`, `link`; sizes `default` (36px), `sm` (32px), `lg` (40px), `icon` (36px), `icon-sm` (32px), `icon-lg` (40px) | outline+sm 208, outline 139, default 124, ghost+sm 101, ghost+icon 100, default+sm 77, ghost 30, destructive 36 |
| [Card](../../frontend/src/components/ui/card.tsx) | 93 | one style: `rounded-xl border py-6 shadow-sm`, header, title (`font-semibold leading-none`), description, action, content, footer | 421 Card elements |
| [Input](../../frontend/src/components/ui/input.tsx) | 87 | 36px high, `text-base md:text-sm`, 3px focus ring | |
| [Badge](../../frontend/src/components/ui/badge.tsx) | 75 | `default`, `secondary`, `destructive`, `outline`; `text-xs`, pill | outline 133, secondary 110, default 85, destructive 15; 39 uses pass a variant the component does not define (`BUY`, `live`, `success`, `MIS` and 11 others), which renders the base style |
| [Label](../../frontend/src/components/ui/label.tsx) | 68 | one style | |
| [Select](../../frontend/src/components/ui/select.tsx) | 56 | trigger sizes `default` and `sm` | |
| [Alert](../../frontend/src/components/ui/alert.tsx) | 49 | `default`, `destructive`, `warning` (amber palette) | destructive 49, default 39, warning 12 |
| [Dialog](../../frontend/src/components/ui/dialog.tsx) | 46 | `max-w-lg`, `p-6`, `rounded-lg`, `shadow-lg`, 200ms zoom and fade | |
| [Table](../../frontend/src/components/ui/table.tsx) | 35 | `text-sm`, header 40px, cells `p-2`, row hover `bg-muted/50`, scrolls inside its own container | 63 tables |
| [AlertDialog](../../frontend/src/components/ui/alert-dialog.tsx) | 31 | confirm and cancel actions | |
| [Switch](../../frontend/src/components/ui/switch.tsx) | 29 | 44 x 24px | |
| [DropdownMenu](../../frontend/src/components/ui/dropdown-menu.tsx) | 24 | items `px-2 py-1.5 text-sm` | |
| [Skeleton](../../frontend/src/components/ui/skeleton.tsx) | 23 | `bg-accent animate-pulse rounded-md` | 61 elements |
| [Checkbox](../../frontend/src/components/ui/checkbox.tsx) | 23 | 16px box | |
| [Tabs](../../frontend/src/components/ui/tabs.tsx) | 20 | list 36px on `bg-muted`, active trigger raised with `shadow-sm` | |
| [Popover](../../frontend/src/components/ui/popover.tsx) | 20 | `w-72 p-4 shadow-md` | |
| [Command](../../frontend/src/components/ui/command.tsx) | 17 | cmdk palette | |
| [Textarea](../../frontend/src/components/ui/textarea.tsx) | 13 | | |
| ScrollArea, Collapsible, Separator, Progress | 7 or 8 each | | |
| [Sheet](../../frontend/src/components/ui/sheet.tsx) | 6 | sides `top`, `right`, `bottom`, `left`; opens in 500ms, closes in 300ms | mobile navigation, side panels |
| [EmptyState](../../frontend/src/components/ui/empty-state.tsx) | 5 | icon (48px, muted), `text-lg` title, `text-sm` description, optional action | 7 elements |
| JsonEditor, PythonEditor, LogViewer, CodeBoxes | 1 to 6 | CodeMirror with hard-coded light and dark hex themes | |
| [Tooltip](../../frontend/src/components/ui/tooltip.tsx) | 3 | inverted (`bg-foreground`) | 8 elements |
| Accordion | 2 | | |
| [Toaster](../../frontend/src/components/ui/sonner.tsx) | 1 | sonner with `richColors`, 64px offset, position chosen by the user | |
| [PageLoader](../../frontend/src/components/ui/page-loader.tsx) | 1 | full-screen spinner and "Loading..." for route chunks | |
| Sidebar, Resizable, Avatar | 0 | | not imported |

Outside the shared Button, the source has **373 clickable elements built by
hand**: raw `<button>` elements and `onClick` handlers on `div`, `span`, `li`,
`tr`, `td` and `img`. 213 of them are in the `/trading` terminal, which styles
its rail with the `.oa-rail__btn` CSS component.

## Layouts and navigation

- **Routes.** [`App.tsx`](../../frontend/src/App.tsx) declares 117 routes: 114
  render a page (106 distinct page components, some shared by several paths)
  and 3 redirect. Each page is a `lazy()` chunk behind `<Suspense
  fallback={<PageLoader />}>`.
- **`Layout`** ([`Layout.tsx`](../../frontend/src/components/layout/Layout.tsx)):
  the sticky [`Navbar`](../../frontend/src/components/layout/Navbar.tsx), a
  centred `container` (Tailwind's: full width below 640px, then 640, 768,
  1024, 1280 and 1536px), the
  [`Footer`](../../frontend/src/components/layout/Footer.tsx) from 768px up,
  and the [`MobileBottomNav`](../../frontend/src/components/layout/MobileBottomNav.tsx)
  below 768px. 90 routes use it.
- **`FullWidthLayout`** ([`FullWidthLayout.tsx`](../../frontend/src/components/layout/FullWidthLayout.tsx)):
  a fixed-height viewport with no chrome, for `/trading`, `/agent`, Agent
  settings, `/playground`, Historify and the Flow editor. `/agent` and Agent
  settings render the Navbar themselves (`fluid` mode); `/trading` renders
  its own toolbar band with the same
  [`AccountControls`](../../frontend/src/components/layout/AccountControls.tsx).
- **Public pages** (Home, Login, Setup, FAQ, Download, broker selection and
  login, errors) have no shared layout; each sets its own frame.
- **Navbar.** 56px high, sticky, `z-50`, `bg-background/95` with a backdrop
  blur. Ten items from [`config/navigation.ts`](../../frontend/src/config/navigation.ts)
  (Dashboard, Orderbook, Tradebook, Positions, Trading, Agent, Platforms,
  Strategies, Logs, Tools); items collapse into a "More" menu below 1024px or
  1280px each, and labels show from 1280px. On the right: broker badge, Live
  or Analyze badge, mode switch, theme toggle, profile menu. Below 768px a
  hamburger opens a left Sheet (288px) with the items the bottom bar does not
  carry, plus the profile menu items.
- **Bottom bar** (below 768px): fixed, 64px high, four items (Dashboard,
  Orderbook, Tradebook, Positions), each 64 x 44px minimum with a 20px icon
  and a 10px label.
- **Profile menu:** 16 entries (Profile, API Key, Action Center, Connected
  devices, Master Contract, Alerts, Holdings, Flow Editor, Scalping, Python
  Strategies, PnL Tracker, Historify, Search, Sandbox, Leverage, Admin) and a
  Docs link, filtered by broker capability.
- **Page header:** an `<h1>` (see Typography), usually with a muted
  description below and action buttons to the right on wide screens.
- **Cards** are the main grouping surface: KPI tiles on the Dashboard
  (`grid-cols-1 sm:grid-cols-3 lg:grid-cols-5`), forms and settings sections
  elsewhere.
- **Tables** use the shared Table on 35 files; the order book, positions and
  trade book wrap it in a Card, sort with header buttons and filter above it.
  The option chain, scalping ladder and chart terminal panels build their own
  grids.
- **Dialogs** (46 files) confirm and edit; **AlertDialog** (31 files) confirms
  destructive actions; **Sheets** (6 files) hold the mobile menu and some side
  panels.
- **Toasts:** 677 calls through [`utils/toast.ts`](../../frontend/src/utils/toast.ts)
  (`showToast.error` 448, `success` 196, `warning` 22, `info` 11), filtered by
  the alert categories the user turns on, plus four direct `toast` calls.

## Numbers, P&L, dates and times

- **Formatters.** [`lib/trading/format.ts`](../../frontend/src/lib/trading/format.ts)
  holds byte-stable Indian formatting (`formatIndian`, `fmtPrice` by tick
  size, `compactIndian` as 4.4L and 1.5Cr, `formatPercent`,
  `formatDateTimeIst`, `formatDate`).
  [`types/strategy_module.ts`](../../frontend/src/types/strategy_module.ts)
  has `formatPnl`, `formatLivePnl` and `formatPrice`. Many pages format
  locally instead: `toFixed(2)` appears 159 times, `toFixed(1)` 63,
  `toLocaleString()` with no locale 51 (grouping then follows the browser's
  language, 1,234,567 on an English US browser), `toLocaleString('en-IN', ...)`
  17, `Intl.NumberFormat('en-IN')` 6. The Dashboard has its own
  `formatIndianNumber` with two-decimal L and Cr suffixes.
- **Alignment.** `text-right` appears 537 times; numeric table columns in the
  order book, positions and holdings are right-aligned.
- **Tabular figures.** `tabular-nums` appears in 238 places and `.mono-data`
  sets it; 463 `font-mono` uses render prices and quantities in monospace on
  some pages.
- **Rupee sign.** `₹` appears 47 times in 14 files; most amounts show no
  currency sign.
- **P&L.** Colour comes from raw palette classes chosen by sign, either inline
  (`pnl >= 0 ? 'text-green-600' : 'text-red-600'`) or from per-page helpers
  such as `getPnLColor` in [`Dashboard.tsx`](../../frontend/src/pages/Dashboard.tsx)
  and `isProfit` in [`Positions.tsx`](../../frontend/src/pages/Positions.tsx).
  The scanner finds 73 such colour-by-sign sites in 28 files. A `+` prefix is
  added for positive values on some pages (Positions percentages, Holdings,
  the strategy portfolio) and not on others (the Dashboard KPI tiles, the
  option chain, the custom straddle). Positions also shows a trend arrow icon
  beside P&L.
- **Dates and times.** `formatDateTimeIst` shows "07 Dec 2026, 10:15" on the
  Indian clock; other pages use `toLocaleTimeString()` and
  `toLocaleDateString()` without a locale (10 uses), `toLocaleTimeString('en-IN',
  { hour12: false })` (5) and `formatIst` in the strategy module.

## Empty, loading and error states

- **Loading.** Route chunks show [`PageLoader`](../../frontend/src/components/ui/page-loader.tsx).
  Inside pages: `Skeleton` in 23 files, a spinning `Loader2` (168
  `animate-spin` uses, often inside buttons), and on the Dashboard the text
  `...` in each KPI tile.
- **Empty.** The shared `EmptyState` is used in 5 files; other pages render a
  line of muted text such as "No orders" in a table cell.
- **Error.** Errors mostly surface as toasts (448 `showToast.error` calls).
  Inline error states use `Alert variant="destructive"` (49) and page-level
  messages; `ErrorBoundary` catches render errors. 16 data pages offer a
  retry control.
- **Missing values.** The Dashboard shows `0.00` when the funds read returns
  nothing.
- **Where states are missing** (by static markers in each page's own source
  and the modules it imports): of the 107 page routes that read data, 18 show
  no loading marker, 26 no empty-state marker and 33 no inline error marker.
  The per-page list is in [`ui-audit.md`](ui-audit.md#designed-states).

## Icons

- **Library:** `lucide-react` only (257 files import it). No other icon
  library is installed.
- **Sizes** of 1,336 icon elements: 16px 694, 14px 225, 12px 186, 20px 104,
  24px 39, 32px 36, 48px 9, and 8 other sizes from 8px to 64px; 20 set no
  size. Shared components size icons with `size-4` (Button, Select, Dropdown,
  Sonner) and Badge with `size-3`.
- **Stroke:** Lucide's default 2px. 22 icons pass `strokeWidth={1.5}`; the
  agent pages thin every default icon to 1.9 with a CSS rule on
  `[data-agent-ui]`; the chart rail chevron uses 2.2.

## Motion

- 530 motion utilities: `animate-spin` 168, `transition-colors` 160,
  `transition-opacity` 27, `transition-all` 27, `animate-pulse` 16,
  `transition-transform` 13, `animate-in`/`animate-out` 11 each, `animate-ping`
  5, `animate-bounce` 1, `animate-float` 3.
- Explicit durations: `duration-200` 11, `duration-300` 11, `duration-500` 5,
  `duration-100` 1; Tailwind's default transition is 150ms.
- Shared overlays: Dialog 200ms; Sheet 500ms open and 300ms close.
- `index.css` keyframes: `mascot-in` 380ms, `check-pop` 420ms, `menu-in`
  160ms, `icon-swap-in` 140ms, `chevron-turn` 150ms, side panels 240ms, the
  chart rail 90 to 100ms, `flow-pulse` 2s loop. They use the easing
  `cubic-bezier(0.22, 1, 0.36, 1)` or close relatives.
- `prefers-reduced-motion` turns off the agent animations and the chart rail
  transitions in `index.css`; 5 `motion-safe:` and 5 `motion-reduce:` variants
  appear in components. Tailwind's `animate-spin`, `animate-pulse` and
  `tw-animate-css` overlays keep running under reduced motion.

## Light, dark and Analyze mode

- Light is the default (`mode: 'light'` in the store); dark adds `.dark` to
  `<html>`. Analyze mode replaces `.dark` with `.analyzer` and locks the theme
  and accent controls until Live mode returns.
- The neutral tokens invert between light and dark. In dark, `--card` and
  `--popover` sit one step above the background (#171717 on #0a0a0a), and
  `--border` and `--input` are translucent white (10% and 15%).
- `--destructive` lightens in dark (#e7000b to #ff6467); the destructive
  Button switches to `dark:bg-destructive/60` with white text.
- The trading colours lighten in dark (profit #16a249 to #4ade80).
- Raw palette colours rely on `dark:` pairs written per element (318 of them),
  for example `text-green-600 dark:text-green-400`; elements without a pair
  keep their light shade in dark.
- `color-scheme` is `light` on `:root` and `dark` on `.dark` and `.analyzer`,
  so native controls and scrollbars follow the theme.
- CodeMirror editors carry their own light and dark hex themes; Plotly charts
  receive colours per theme from each page.
