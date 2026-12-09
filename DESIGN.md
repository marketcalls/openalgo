# OpenAlgo design standard

This is the standard every screen of OpenAlgo is built to and measured
against. Traders read dense numbers here all day, on a desktop and on a phone,
in light and in dark, and an order can follow from what they read, so the bar
is a professional trading terminal, not a marketing site. Every rule below is
checked by a machine (the design eval suite, see [The loop](#the-loop)) or by
the review rubric; a rule that neither can check does not belong here.

- Where the interface is today: [`docs/design/current-design.md`](docs/design/current-design.md).
- What is left between today and this standard, page by page:
  [`docs/design/ui-audit.md`](docs/design/ui-audit.md).

Rule identifiers in brackets, such as **[type.min]**, are the names the suite
reports a violation under.

## Contents

1. [Principles](#principles)
2. [Tokens](#tokens)
3. [Typography](#typography)
4. [Numbers](#numbers)
5. [Spacing and layout](#spacing-and-layout)
6. [Components](#components)
7. [States](#states)
8. [Motion](#motion)
9. [Accessibility](#accessibility)
10. [Copy](#copy)
11. [Theme parity](#theme-parity)
12. [The loop](#the-loop)

## Principles

Each principle names the rules that make it checkable.

1. **Clarity over decoration.** Nothing on a screen is there to look busy. No
   gradients, glows or shadows on in-page surfaces; colour carries meaning or
   is neutral. Checked by the token rules ([colour.token], [shadow.scale]) and
   the rubric's clarity score.
2. **Density with hierarchy.** Trading screens show many rows at once, and the
   eye still finds the one number that matters first: one page title, one
   headline figure, then the table. Checked by [density.rows],
   [type.sizes-per-view] and the rubric's hierarchy and density scores.
3. **Numbers first.** Every number is tabular, right-aligned in its column,
   grouped the Indian way, given the decimals its instrument trades in, and
   signed when it is a change. Checked by [number.tabular], [number.align]
   and [pnl.sign].
4. **Calm colour.** The interface is neutral grey; colour is spent on meaning:
   profit, loss, buy, sell, warning and the one primary action. Checked by
   [colour.token] and [colour.palette].
5. **One primary action.** A view or section has at most one filled primary
   button. Checked by [action.primary].
6. **Fail-closed states.** A value that is loading, missing or failed to load
   is shown as such, never as a zero or an empty list; every data view designs
   its empty, loading and error states. Checked by [state.designed] and the
   fixture runs of the suite.

## Tokens

All colour, radius, shadow and layer values come from tokens. Components use
the Tailwind utilities the tokens generate (`bg-card`, `text-profit`,
`rounded-lg`, `shadow-md`, `z-50`), never a palette class (`text-green-600`),
an arbitrary value (`text-[#16a34a]`, `rounded-[7px]`) or a hex literal.

Every token is one complete CSS colour (an `oklch()` value) and is mapped into
`@theme`, so a utility exists for it. A token that is not mapped has no
utility and renders nothing.

### Colour roles

| Token | Used for | Never for |
| --- | --- | --- |
| `background` | the page | cards that need to stand apart (use `card`) |
| `foreground` | body text, figures, icons that carry meaning | |
| `card`, `card-foreground` | cards, panels, table containers | |
| `popover`, `popover-foreground` | menus, popovers, tooltips, toasts | |
| `muted` | quiet fills: table header row, hover row, skeletons | text |
| `muted-foreground` | secondary text: labels, captions, column headers, timestamps | figures a trader acts on |
| `primary`, `primary-foreground` | the one primary action, the selected tab or nav item, links | status, P&L |
| `secondary`, `secondary-foreground` | secondary buttons and neutral badges | |
| `accent`, `accent-foreground` | hover and pressed fills of ghost and outline controls | |
| `border` | dividers and card edges (decorative) | the edge of an input (use `input`) |
| `input` | the edge of a text field, select, checkbox and switch track | |
| `ring` | the focus indicator | decoration |
| `destructive`, `destructive-foreground` | irreversible actions (delete, revoke, cancel all, square off all) and inline errors | losses |
| `chart-1` to `chart-5` | series in charts that have no trading meaning | profit, loss, buy or sell series |

### Trading and status colours

| Token | Means | Used for | Not used for |
| --- | --- | --- | --- |
| `profit` | money made | positive P&L, positive day change, a green candle | a successful save (use `success`) |
| `loss` | money lost | negative P&L, negative day change, a red candle | an error (use `destructive`) |
| `buy` | the buy side | the Buy button, BUY order side badges, bid columns | anything that is not an order side |
| `sell` | the sell side | the Sell button, SELL order side badges, ask columns | errors, losses |
| `success` | an action completed | "Order placed", a healthy connection | P&L |
| `warning` | needs attention, nothing lost yet | a session about to expire, Sandbox banners, a stale feed | errors |
| `info` | neutral notice | an informational alert | |

Each has a `-foreground` token for text on a fill of that colour. A colour
token is never the only cue: P&L carries its sign, an order side its word
(BUY, SELL), a status its label.

### Values and contrast

Light and dark values, with the contrast each must clear. Ratios are WCAG 2.2
contrast against the surfaces named; the suite recomputes them on every run
**[contrast.text]**, **[contrast.non-text]**.

| Token | Light | Dark | Must clear |
| --- | --- | --- | --- |
| `background` | `oklch(1 0 0)` | `oklch(0.145 0 0)` | |
| `card` | `oklch(1 0 0)` | `oklch(0.205 0 0)` | |
| `muted` | `oklch(0.97 0 0)` | `oklch(0.269 0 0)` | |
| `foreground` | `oklch(0.145 0 0)`: 19.8 on background | `oklch(0.985 0 0)`: 17.2 on card | 4.5 on background, card and muted |
| `muted-foreground` | `oklch(0.52 0 0)`: 5.5 on background, 5.1 on muted | `oklch(0.708 0 0)`: 6.9 on card, 5.8 on muted | 4.5 on background, card and muted |
| `primary` / `-foreground` | `oklch(0.205 0 0)` / `oklch(0.985 0 0)`: 17.2 | `oklch(0.922 0 0)` / `oklch(0.205 0 0)`: 14.2 | 4.5 between them; 3 against background |
| `destructive` / `-foreground` | `oklch(0.55 0.22 27)` / white: 5.4 | `oklch(0.704 0.191 22.2)` / `oklch(0.145 0 0)`: 6.8 | 4.5 as text on background and card, 4.5 between them |
| `profit` | `oklch(0.52 0.15 150)`: 5.1 on background, 4.7 on muted | `oklch(0.78 0.17 150)`: 9.5 on card | 4.5 on background, card and muted |
| `loss` | `oklch(0.55 0.21 27)`: 5.4, 5.0 | `oklch(0.72 0.17 22)`: 6.7 on card | same |
| `buy` | `oklch(0.53 0.2 262)`: 5.5, 5.0 | `oklch(0.72 0.14 255)`: 7.2 on card | same |
| `sell` | `oklch(0.55 0.19 40)`: 5.3, 4.8 | `oklch(0.76 0.15 52)`: 8.0 on card | same |
| `success` | same as `profit` | same as `profit` | same |
| `warning` | `oklch(0.55 0.13 70)`: 5.0, 4.6 | `oklch(0.82 0.15 80)`: 10.1 on card | same |
| `info` | same as `buy` | same as `buy` | same |
| `-foreground` of the six above | `oklch(0.985 0 0)` | `oklch(0.145 0 0)` | 4.5 on its fill |
| `input` | `oklch(0.62 0 0)`: 3.6 on background, 3.3 on muted | `oklch(0.55 0 0)`: 3.7 on card, 3.1 on muted | 3 (non-text) |
| `ring` | `oklch(0.55 0 0)`: 4.9 | `oklch(0.708 0 0)`: 6.9 on card | 3 at full opacity against every surface it sits on |
| `border` | `oklch(0.922 0 0)` | `oklch(1 0 0 / 10%)` | none: decorative only, never the sole edge of a control |

Rules:

- **[colour.token]** Every computed text, background, border and outline
  colour on the page equals a token value in the active theme, or a token
  value at one of the opacities 5, 10, 20, 50 or 90 percent. Chart canvases
  are exempt; their colours come from the tokens through one module that
  reads them at runtime (see Charts below).
- **[colour.palette]** No Tailwind palette class (`green-500`, `slate-200`)
  and no hex literal in component code. Brand colours of third parties
  (Telegram, WhatsApp, Slack, Discord) are tokens too: `brand-telegram` and so
  on, used only on that brand's mark.
- **[contrast.text]** Text clears 4.5:1 against its effective background;
  large text (24px and up, or 18.66px and up at weight 600 or more) clears
  3:1. Placeholder text counts as text. Disabled controls are exempt.
- **[contrast.non-text]** The edges of inputs, checkboxes, switches and
  outline buttons, focus indicators, icons that carry meaning without a label
  and chart series lines clear 3:1 against the surface beside them.

### Accent themes and Analyze mode

The accent themes (zinc, slate, gray, neutral, green, blue, violet, orange)
change only `primary`, `primary-foreground` and `ring`, and each accent's pair
clears the same 4.5:1 and 3:1 in light and dark. The store offers no accent
the stylesheet does not define.

Analyze mode is a third palette, dark and violet, applied instead of dark. It
defines every token above and meets every contrast rule above; its
`primary-foreground` is `oklch(0.16 0.02 280)` on the violet `oklch(0.7 0.2
280)` (6.6:1). It is repainted through tokens alone: no `!important` override
of a palette class.

### Charts

Chart libraries draw on a canvas and cannot read CSS variables, so one module
resolves the tokens with `getComputedStyle` and hands every chart the same
palette: `profit` and `loss` for up and down, `buy` and `sell` for order
markers, `chart-1` to `chart-5` for other series, `muted-foreground` for axes
and `border` for grid lines. No chart page defines its own colours.

### Radius

| Token | Value | Used for |
| --- | --- | --- |
| `rounded-none` | 0 | table cells, full-bleed panels, the chart band |
| `rounded-sm` | 4px | checkboxes, chips and tags inside tables, inline code, the close button |
| `rounded-md` | 6px | buttons, inputs, selects, menu items, tabs, tooltips |
| `rounded-lg` | 8px | cards, popovers, menus, alerts, toasts |
| `rounded-xl` | 12px | dialogs and sheets |
| `rounded-full` | pill | badges, avatars, status dots, switches |

`--radius` is 8px and the scale derives from it (`sm` = radius minus 4,
`md` = minus 2, `xl` = plus 4). **[radius.scale]** Every computed corner
radius is 0, 4, 6, 8, 12 or at least half the element's shorter side.

### Elevation

| Token | Used for |
| --- | --- |
| none | everything in the page flow: cards sit on a border, not a shadow |
| `shadow-xs` | outline buttons and inputs |
| `shadow-sm` | a raised selected tab, a sticky header over scrolled content |
| `shadow-md` | popovers, menus, selects, tooltips, toasts |
| `shadow-lg` | dialogs and sheets |

**[shadow.scale]** Every computed `box-shadow` layer is a focus ring (no
offset, no blur) or one of the layers of these four tokens. No glows.

### Layers

| `z-index` | Used for |
| --- | --- |
| 0 | content |
| 10 | sticky table headers and sticky first columns |
| 20 | floating controls inside a page (chart toolbars, resize handles) |
| 30 | the navbar and the bottom bar |
| 40 | overlays behind a dialog or sheet |
| 50 | dialogs, sheets, popovers, menus, selects, tooltips |

Toasts sit above everything through the toast library's own layer.
**[layer.scale]** No other `z-index` value.

## Typography

### Families

- **Sans:** the system stack, `ui-sans-serif, system-ui, sans-serif`. No web
  font is downloaded; a self-hosted install works offline and paints at once.
- **Mono:** `ui-monospace, SFMono-Regular, "SF Mono", Menlo, Consolas,
  monospace`, for code, logs, API keys, order and request IDs, and nothing
  else. Prices and quantities are sans with tabular figures.
- **[type.family]** Every text element's computed family starts with one of
  these two stacks.

### Scale

Six sizes. Each size has one line height.

| Token | Size | Line height | Used for |
| --- | --- | --- | --- |
| `text-xs` | 12px | 16px | captions, badges, column headers, timestamps, chart labels, dense tables |
| `text-sm` | 14px | 20px | body text, table cells, controls, menus, buttons |
| `text-base` | 16px | 24px | prose (guides, the agent transcript, FAQ) and text inputs below 768px, where a smaller input makes a phone zoom |
| `text-lg` | 18px | 28px | card, section and dialog titles |
| `text-2xl` | 24px | 32px | page titles and KPI figures |
| `text-3xl` | 30px | 36px | the one headline figure of a view, such as account value |

- **[type.min]** Nothing renders below 12px.
- **[type.scale]** Every computed font size is one of the six. Public pages
  (`/`, `/faq`, `/download`, `/login`, `/setup`, `/reset-password`) may add
  36px and 48px for their headline.
- **[type.sizes-per-view]** A view uses at most five of the six sizes.
- **[type.weight]** Three weights: 400 for text and figures, 500 for labels,
  column headers, buttons and tabs, 600 for titles and KPI figures. No 700.
- **[type.leading]** Line height is between 1.0 and 1.75 times the size;
  a paragraph that wraps to two lines or more is at least 1.4. `leading-none`
  is for single-line figures and badges only.
- Title case is not used: page titles, buttons and menu items are sentence
  case ("Connected devices", "Place order").
- **[type.measure]** Prose lines are at most 80 characters long
  (`max-w-prose` or narrower).

## Numbers

These rules hold for every number a trader reads: in tables, tickers, cards,
charts' legends, dialogs and toasts.

- **[number.tabular]** Every number in a table, ticker, order ticket, depth
  ladder or KPI tile uses tabular figures (`tabular-nums`), so digits line up
  from row to row and a ticking price does not jitter.
- **[number.align]** Numeric columns are right-aligned, header included.
  Symbols, names, sides and statuses are left-aligned.
- **Decimals follow the instrument.** A price has the decimals of its tick
  size: 0.05 shows two (`24,812.35`), 0.0025 (currency) shows four, 1 (some
  commodities) shows none. A column keeps one count of decimals for all its
  rows. Quantities are whole numbers; percentages and P&L show two decimals;
  Greeks show the decimals their table states.
- **Indian grouping.** `1,23,45,678.90`, never `12,345,678.90` and never the
  browser's locale. Large figures in a tile or chart axis may compact to one
  decimal with `L` or `Cr`: `4.4L`, `1.5Cr`. One shared formatter does this;
  no page formats by hand with `toFixed` or `toLocaleString()`.
- **Currency.** Amounts in rupees carry `₹` before the digits and after the
  sign: `+₹1,240.50`, `-₹380.00`. In a table, the column header carries the
  unit (`P&L (₹)`) and the cells do not repeat it. Crypto brokers show their
  account currency the same way.
- **[pnl.sign]** P&L, day change and any other signed change carries its sign
  and its colour: `+` and `profit` above zero, `-` and `loss` below, no sign
  and `foreground` at zero. Colour is never the only cue.
- **Missing is not zero.** A value that is loading, absent or failed to load
  shows `--` in `muted-foreground` with a `title` that names why, never `0`,
  `0.00` or an empty cell.
- **Dates and times** are on the Indian clock whatever the device's zone:
  `07 Dec 2026, 10:15` for a moment, `7 Dec 2026` for a date, `10:15:32` (24
  hours) for a time of day in a live table.

## Spacing and layout

### The 4px scale

**[space.scale]** Every padding, margin and gap is one of 0, 2, 4, 8, 12, 16,
20, 24, 32, 40, 48, 64, 80, 96 or 128 pixels. 2px is for hairline insets
only (a badge's vertical padding, the space inside a segmented control). 6px,
10px and 14px are not on the scale.

| Space | Value |
| --- | --- |
| Page padding | 16px below 768px, 24px from 768px |
| Card padding | 16px below 768px, 24px from 768px; 12px in dense trading panels (order ticket, depth, rails) |
| Between cards and sections | 16px below 768px, 24px from 768px |
| Inside a card, between groups | 16px |
| Label to its control | 8px |
| Between form fields | 16px |
| Icon to its label | 8px (6px is off scale; use 8px, or 4px inside a 12px badge) |

### Grid and breakpoints

- **Widths every page is designed for:** 360, 390, 768, 1024, 1440 and 1920
  pixels, in both themes.
- **Breakpoints** at which a layout may change: 768 (`md`), 1024 (`lg`), 1280
  (`xl`) and 1536 (`2xl`).
- **Columns:** 4 below 768px, 8 from 768px, 12 from 1024px, with gutters equal
  to the page padding. Cards span whole columns. Content is centred at a
  maximum of 1536px; the full-screen surfaces (`/trading`, `/agent`, Flow,
  Historify) and wide trading tables may use the full width.
- **[layout.align]** Siblings in a row share their top edge, and siblings in a
  column share their left edge, to the pixel.
- **[layout.scroll]** The page never scrolls sideways at any width. A wide
  table scrolls inside its own container, with the symbol column sticky.
- **[layout.overflow]** No text is clipped or overflows its box. Text that
  may not fit (a long symbol such as `BANKNIFTY30DEC2554000CE`, a strategy
  name) truncates with an ellipsis and carries the full text in a `title`, or
  wraps.
- **[layout.overlap]** No two pieces of text or controls overlap, except a
  badge or dot placed on purpose over its anchor.

### Density on trading screens

- **[density.rows]** At 1440 x 900, the order book, trade book, positions and
  holdings show at least 12 data rows without scrolling the page; the option
  chain shows at least 15 strikes.
- Table rows are 36px high by default and 32px in compact mode, never taller
  than 40px for a single-line row.
- Below 768px a trading table becomes a list of rows of two lines (symbol and
  figures) or scrolls inside its container; it never shrinks text below 12px
  to fit.

## Components

The shared components in `frontend/src/components/ui/` are the only way to
draw a control. A page that needs a variant the component lacks adds it to the
component, so the fix lands everywhere; it never restyles a component inline.

**[component.signature]** The same component, variant and size renders with
the same computed font, height, padding, radius, colours and shadow on every
page.

### States every control has

| State | Treatment |
| --- | --- |
| default | as specified below |
| hover | fill one step stronger (`accent` for ghost and outline, 90 percent for filled); no movement |
| focus-visible | a 2px `ring` outline offset by 2px, or a 3px `ring` box-shadow, at full opacity, on keyboard focus only |
| active (pressed) | same as hover; no scale or translate |
| disabled | 50 percent opacity, no pointer events, `aria-disabled` or `disabled`; exempt from contrast |
| loading | the label stays, a 16px spinner replaces the leading icon, the control is disabled, its width does not change |

### Button

| Variant | Use |
| --- | --- |
| `default` (filled primary) | the one primary action of a view or section **[action.primary]** |
| `buy`, `sell` | order entry only, in the order side's token |
| `destructive` | irreversible actions, always behind a confirmation |
| `outline` | secondary actions beside a primary |
| `secondary` | neutral actions in toolbars |
| `ghost` | icon buttons, table row actions, navigation |
| `link` | inline navigation in text |

| Size | Height | Use |
| --- | --- | --- |
| `sm` | 32px | toolbars, table rows, dense panels |
| `default` | 36px | forms and page actions |
| `lg` | 40px | the primary action of a dialog or an order ticket |
| `icon-sm`, `icon`, `icon-lg` | 32, 36, 40px square | icon-only actions, always with `aria-label` |

Below 768px, a primary or order button is at least 44 x 44px
**[target.touch]**. **[action.primary]** A section (a card, dialog, sheet,
form or the page header) contains at most one visible `default` button.

### The other shared components

| Component | Variants and sizes | Use |
| --- | --- | --- |
| Badge | `default`, `secondary`, `outline`, `destructive`, plus `profit`, `loss`, `buy`, `sell`, `warning`, `success` | statuses and order sides, 12px text; never a variant the component does not define |
| Card | one style: `card`, `border`, `rounded-lg`, no shadow; header, title (`text-lg`, 600), description, action, content, footer | every grouped surface |
| Table | `default` (36px rows) and `compact` (32px); numeric cells right-aligned and tabular; header 12px, 500, `muted-foreground`; sticky header in scrolling tables | every tabular list |
| Input, Textarea, Select | 36px (32px `sm`); `input` edge; 3px `ring` focus; `aria-invalid` shows `destructive` edge and a message under the field | forms |
| Checkbox, Switch | 16px box, 44 x 24px switch; 24 x 24px target with their label | booleans |
| Tabs | list on `muted`, trigger 32px; selected trigger on `background` | switching views of one subject |
| Dialog | `max-w-lg` default, `rounded-xl`, `shadow-lg`, title, description, footer with primary on the right | a focused task |
| AlertDialog | as Dialog, destructive action on the right, cancel focused first | confirming an irreversible action |
| Sheet | side panels and the mobile menu; `shadow-lg` | navigation and secondary panels |
| Popover, DropdownMenu, Select content | `rounded-lg`, `shadow-md`, items 32px | menus |
| Tooltip | `popover` colours, 12px, on hover and on focus | naming an icon, explaining a figure |
| Alert | `default`, `destructive`, `warning`, `info`, `success`, from tokens | an inline message that stays |
| Toast | `success`, `error`, `warning`, `info` | a transient result of an action; never the only place an error is shown |
| Skeleton | `muted`, shapes that match the final layout | loading |
| EmptyState | title, one sentence, at most one action; icon optional | an empty list |
| ErrorState (to build) | the cause, the next action, a Retry button | a failed read |
| PageHeader (to build) | `h1` at 24px, one-line description, actions on the right | the top of every `Layout` page |
| StatTile (to build) | label 12px, figure 24px tabular, change signed | KPI figures |
| Money, Price, Pnl (to build) | formatting by the rules in [Numbers](#numbers) | every figure |

**[component.raw]** No hand-built clickable element: no `<button>` styled by
hand outside `components/ui/`, and no `onClick` on a `div`, `span`, `li`, `tr`
or `td`. The chart terminal's rail is a shared component of its own and
follows the same rules.

### Icons

- One library: `lucide-react`.
- Three sizes: 16px inline with text and in controls, 20px in navigation and
  toolbars, 24px in empty states and page headers. **[icon.size]**
- One stroke: 1.75px at every size, set once on the icon component.
- An icon that carries meaning without a label has an `aria-label`; one beside
  its label is `aria-hidden`.

## States

Every view that reads data designs four states, and the key pages show each
one in the suite's fixtures **[state.designed]**.

| State | Design |
| --- | --- |
| Loading | a skeleton in the shape of the final layout, shown at once; the page frame and headers render immediately. A spinner is only for an action the trader started (inside its button). |
| Empty | an EmptyState: what is empty, in one sentence, and the one action that fills it ("No open positions. Positions appear here after an order fills."). |
| Error | an ErrorState in place of the data: the cause in the trader's words, the next action, and a Retry button. A toast may announce it; it never replaces it. Figures that failed to load show `--`, never zero. |
| Long content | long symbols and names truncate with a `title`; long lists paginate or virtualise; a long error message wraps. |

A live view adds a **stale** state: when the feed drops, figures keep their
last value, the time of that value shows beside them, and a `warning` badge
says the feed is reconnecting.

## Motion

- **[motion.duration]** Transitions and animations last 100 to 300ms: 150ms
  for colour changes on hover and press, 200ms for popovers, menus, dialogs and
  toasts, 300ms for sheets and side panels. Continuous indicators (a spinner,
  a live dot, a skeleton's pulse) are exempt.
- Easing: `cubic-bezier(0.22, 1, 0.36, 1)` for anything entering,
  `cubic-bezier(0.4, 0, 1, 1)` for anything leaving.
- Motion explains a change of place (a sheet sliding in); it never decorates.
  A price tick may flash its cell for at most 300ms.
- **[motion.reduced]** Under `prefers-reduced-motion: reduce`, nothing moves:
  no transform or position animation, no flash, no pulse; opacity fades of at
  most 150ms remain. Spinners slow to a static indicator with a text label.

## Accessibility

The bar is WCAG 2.2 AA, checked on every page by axe-core and by the suite's
own measurements.

- **Contrast:** [contrast.text] and [contrast.non-text], in every theme.
- **[focus.visible]** Every focusable element shows a visible focus indicator
  on keyboard focus that differs from its unfocused state and clears 3:1.
- **[target.min]** Every pointer target is at least 24 x 24px, or has 24px of
  clear space around its centre. **[target.touch]** Below 768px, primary
  controls, order buttons, the bottom bar and the menu button are at least
  44 x 44px.
- **Keyboard paths:** every action is reachable with Tab and operable with
  Enter or Space; dialogs trap focus and return it on close; Escape closes the
  topmost overlay; sortable headers are buttons; the order ticket and the
  scalping terminal document their shortcuts on the page.
- **Names:** every input has a label, every icon-only control an
  `aria-label`, every page one `h1`; order results and feed status are
  announced through a polite live region.
- **[a11y.axe]** axe-core reports no violation of the `wcag2a`, `wcag2aa`,
  `wcag21aa` and `wcag22aa` rules on any key page.

## Copy

The words follow `CLAUDE.md`; the design adds tone.

- **Sandbox** and **Live**, never "paper trading" or "virtual trading"; never
  "arm", "armed" or "arming" on any screen.
- No icons or emoji in text, and no em or en dashes.
- Every error names its cause and the next action, in the trader's words,
  never a status code, an exception name, a protocol term or an endpoint:
  "Your broker session expired at 03:00. Log in again to keep trading."
- Indian number formats, the rupee sign and the Indian clock (see Numbers).
- **Tone:** plain, short and exact. Second person, active voice, present tense.
  Say what happened and what to do; no exclamation marks, no apologies, no
  jokes on a screen that handles money. Buttons say what they do ("Place
  order", "Square off all"), never "OK" or "Submit". Sentence case.

## Theme parity

- **Every rule holds in light, dark and Analyze mode.** The suite runs each
  page in light and dark; Analyze mode is held to the same rules.
- A theme changes token values only. Layout, spacing, type and component
  structure are identical across themes, so screenshots of one view in two
  themes differ in colour alone.
- Colour differences between themes live in the tokens, so components need no
  `dark:` colour variants: `text-profit`, not `text-green-600
  dark:text-green-400`.
- Native controls follow the theme through `color-scheme`.

## The loop

Design quality is measured, not asserted. The loop below is the procedure;
the commands that run it belong to the design eval suite and its
`design-loop` skill.

**What is measured.** The design eval suite renders every route in the app
against a fake backend (no network, no live data): at the six widths, in light
and dark, and on the key pages in every state the fixtures produce (loaded with
realistic data including long symbols, crore-sized figures and negative P&L;
empty; loading; error). For each render it reads the computed style and box of
every visible element and checks the rules above under the names in brackets.
It writes a JSON results file, and for each violation a screenshot with the
offending boxes outlined. Key pages are also compared with approved baseline
screenshots, and, when asked for, scored by a judged review against a pinned
rubric.

**The thresholds** live in `evals/thresholds/design.json`:

- **gate:** rules that must hold everywhere: no overflow, clipping or
  overlap, no sideways scroll, contrast, visible focus, target sizes, tabular
  numbers, P&L sign and token, designed states on key pages, reduced motion. A
  gate that fails today is listed with its cases and the date it must pass.
- **ratchet:** counts that cannot reach zero today (off-scale sizes, spacing,
  radii, colours, raw clickables, component drift). Each starts at its
  measured value, may only go down, and has a target of zero and a date.
- **budget:** the pixel difference between a key page and its approved
  baseline.

**The procedure:**

1. Run the suite.
2. Fix failing gates first.
3. Fix in tokens and shared components before pages, so one fix lands
   everywhere.
4. Lower each ratchet to its new measured value as it drops, in the same
   change.
5. Never raise a ratchet or a budget without a written reason in the
   threshold entry.
6. Before a release, a person reviews the screenshot gallery of the key pages
   in both themes.
