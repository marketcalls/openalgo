# OpenAlgo design standard

This is the standard every screen of OpenAlgo is built to and measured
against. Traders read dense numbers here all day, on a desktop and on a phone,
in light and in dark, and an order can follow from what they read, so the bar
is a professional trading terminal, not a marketing site. Every rule below is
checked by a machine (the design eval suite, see [The loop](#the-loop)) or by
the review rubric; a rule that neither can check does not belong here.

- The interface before v3, as measured on 9 Dec 2026:
  [`docs/design/current-design.md`](docs/design/current-design.md).
- The gap between that interface and this standard, page by page, at the same
  baseline: [`docs/design/ui-audit.md`](docs/design/ui-audit.md).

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
4. **Calm colour.** Chrome is ink on a neutral ground; hue is spent on money
   and sides: profit, loss, buy, sell and warning. One accent marks the
   current thing (where you are, what is selected, what is on); the primary
   action is ink, never the accent. Checked by [colour.token] and
   [colour.palette].
5. **One primary action.** A view or section has at most one filled primary
   button. Checked by [action.primary].
6. **Fail-closed states.** A value that is loading, missing or failed to load
   is shown as such, never as a zero or an empty list; every data view designs
   its empty, loading and error states. Checked by [state.designed] and the
   fixture runs of the suite.

## Tokens

All colour, radius, shadow and layer values come from tokens. Components use
the Tailwind utilities the tokens generate (`bg-surface`, `text-profit`,
`rounded-lg`, `shadow-overlay`, `z-50`), never a palette class
(`text-green-600`), an arbitrary value (`text-[#16a34a]`, `rounded-[7px]`) or
a hex literal.

Every colour token except the two translucent ones is one complete CSS colour
(an `oklch()` value) and is mapped into `@theme`, so a utility exists for it.
A token that is not mapped has no utility and renders nothing. The
translucent ones are the scrim behind a dialog or sheet and the colour inside
the overlay shadow: `rgba()` values in every look, read as `var(--scrim)` and
through `shadow-overlay`. The names in brackets below are the shadcn aliases:
each holds the same value as its role in every look, so `bg-card` and
`bg-surface` paint one colour. shadcn's `accent` is the hover fill
(`raised`), not the accent colour, which is `brand`.

### Colour roles

| Token (alias) | Used for | Never for |
| --- | --- | --- |
| `canvas` | the frame: side rail, top bar, status strip, phone bottom bar, toolbar bands | panels |
| `surface` (`background`, `card`) | panels: the page body, cards, tables, side panels, the chart; a hovered control on `canvas` | the frame |
| `raised` (`muted`, `secondary`, `accent`) | inputs, the segmented track, the hover row, the table header, neutral tags, secondary buttons, skeletons | text |
| `pressed` | the selected row, a pressed or open control, the current nav item, the pointed-at menu item | |
| `overlay` (`popover`) | menus, popovers, selects, dialogs, sheets, toasts | in-page panels |
| `foreground` | body text, figures, icons that carry meaning | |
| `text-2` (`muted-foreground`) | secondary text: labels, descriptions, idle nav items and tabs | |
| `text-3` | tertiary text: micro labels and column headers, placeholders, the status strip | a figure a trader acts on |
| `ink`, `on-ink` (`primary`, `primary-foreground`) | the one primary action, the default badge, tooltips, the Live mode plate, the avatar | the current thing |
| `brand`, `on-brand`, `brand-soft` (`ring`) | the current thing: the rule beside the current nav item and the selected row, the selected tab's underline, focus, a switch that is on, a checked box, the line chart and its crosshair pills | primary buttons, data |
| `line` (`border`) | hairlines between panels, bands and rails, and the edges of cards, menus and dialogs | the edge of a control (use `edge`) |
| `line-strong` | a stronger divider, the edge of a pressed secondary button | |
| `edge` (`input`) | the edges of inputs, selects, checkboxes, switch tracks and outline buttons | decoration |
| `grid` | row separators in tables and lists, the chart grid | a boundary between panels (use `line`) |
| `series-1` to `series-5` (`chart-1` to `chart-5`) | comparison lines and series with no trading meaning, handed out in that order | profit, loss, buy or sell series |

### Trading and status colours

| Token (alias) | Means | Used for | Not used for |
| --- | --- | --- | --- |
| `profit` | money made, or an action completed | positive P&L, positive day change, a success toast's icon, a done status | a buy (use `buy`) |
| `loss` (`destructive`) | money lost, or an action that cannot be undone | negative P&L, negative day change, destructive actions, inline errors, a failed status | a sell (use `sell`) |
| `buy` | the buy side | the Buy button, BUY side tags, bid columns, buy markers on a chart | anything that is not an order side |
| `sell` | the sell side | the Sell button, SELL side tags, ask columns, sell markers on a chart | errors, losses |
| `warning` | needs attention, nothing lost yet | a session about to expire, Sandbox banners, a stale feed | errors |
| `info` | neutral notice | an informational alert or toast | the current thing (use `brand`) |

Each of `profit`, `loss`, `buy`, `sell` and `warning` has a `-soft` ground
for a tinted tag or alert behind its strong text, and `info` takes its own
colour at 16 percent for that ground. `on-fill` is the text on any of their
solid fills; the `-foreground` names of the trading colours hold the same
value. There is no `success` token: a completed action uses `profit`. A
colour token is never the only cue: P&L carries its sign, an order side its
word (BUY, SELL), a status its label.

### Values and contrast

The values of each look, with the contrast each must clear. Ratios are WCAG
2.2 contrast, rounded down to one decimal; the suite recomputes them on every
run **[contrast.text]**, **[contrast.non-text]**. The stylesheet holds every
value as `oklch()`, and the frontend's token test converts each back to sRGB
and pins the hex written here.

The grounds:

| Ground | Live light | Live dark | Analyzer |
| --- | --- | --- | --- |
| `canvas` | `#F5F5F5` | `#040404` | `#001C28` |
| `surface` | `#FFFFFF` | `#0A0A0A` | `#002532` |
| `raised` | `#F6F6F6` | `#131313` | `#00313F` |
| `pressed` | `#EBEBEB` | `#242424` | `#063E4E` |
| `overlay` | `#FFFFFF` | `#171717` | `#003442` |

Text and marks on them. Each cell gives the value, then its contrast on
`surface`, its lowest on `canvas`, `raised` and `overlay`, and its contrast on
`pressed`:

| Token | Live light | Live dark | Analyzer | Must clear |
| --- | --- | --- | --- | --- |
| `foreground` | `#0F0F0F` 19.1, 17.5, 16.0 | `#F3F3F3` 17.8, 16.1, 13.9 | `#E6F7FA` 14.5, 12.1, 10.5 | 4.5 on every ground |
| `text-2` | `#525252` 7.8, 7.1, 6.5 | `#ABABAB` 8.6, 7.8, 6.7 | `#A2D1D9` 9.6, 8.0, 7.0 | same |
| `text-3` | `#6E6E6E` 5.0, 4.6, 4.2 | `#828282` 5.1, 4.6, 4.0 | `#6CA3AE` 5.7, 4.7, 4.1 | same |
| `profit` | `#007A34` 5.4, 5.0, 4.5 | `#3DDF7D` 11.3, 10.2, 8.9 | `#57E88B` 10.1, 8.4, 7.3 | same |
| `loss` | `#CD1622` 5.6, 5.1, 4.7 | `#FF5E5E` 6.6, 5.9, 5.1 | `#FF7C7C` 6.4, 5.3, 4.6 | same |
| `buy` | `#1957D2` 6.2, 5.7, 5.2 | `#5EA1FF` 7.5, 6.8, 5.9 | `#94B4FF` 7.8, 6.5, 5.6 | same |
| `sell` | `#C14900` 4.9, 4.5, 4.1 | `#FE973B` 9.1, 8.2, 7.1 | `#FFA351` 8.0, 6.7, 5.8 | same |
| `warning` | `#976200` 5.1, 4.7, 4.3 | `#F9C635` 12.4, 11.2, 9.7 | `#FACF4E` 10.7, 8.9, 7.8 | same |
| `info` | `#006C9D` 5.7, 5.3, 4.8 | `#6EC3EB` 10.0, 9.1, 7.8 | `#4DB0F7` 6.7, 5.6, 4.9 | same |
| `edge` | `#808080` 3.9, 3.6, 3.3 | `#636363` 3.2, 2.9, 2.5 | `#448C9B` 4.1, 3.4, 3.0 | 3 (non-text) |
| `brand` as the focus ring | `#C003A0` 5.5, 5.1, 4.6 | `#F94AD3` 6.5, 5.9, 5.1 | `#6CE6F1` 10.8, 9.0, 7.8 | 3 at full opacity against every ground |

Text on a fill or a soft ground:

| Pair | Live light | Live dark | Analyzer | Must clear |
| --- | --- | --- | --- | --- |
| `on-ink` on `ink` (`primary`) | `#FCFCFC` on `#0F0F0F`: 18.6 | `#0A0A0A` on `#F3F3F3`: 17.8 | `#001C28` on `#E6F7FA`: 15.9 | 4.5 |
| `on-brand` on `brand` | `#FFFFFF` on `#C003A0`: 5.5 | `#0A0A0A` on `#F94AD3`: 6.5 | `#001C28` on `#6CE6F1`: 11.8 | 4.5 |
| `on-fill` on `profit`, `loss`, `buy`, `sell`, `warning`, `info` | `#FFFFFF`: 4.9 (`sell`) and up | `#0A0A0A`: 6.6 (`loss`) and up | `#001C28`: 7.0 (`loss`) and up | 4.5 |
| The tone on its soft ground: `profit`, `loss`, `buy`, `sell`, `warning`, `info`, `brand` | 4.8, 4.7, 5.4, 4.2, 4.4, 4.5, 4.7 | 7.6, 5.0, 5.7, 6.6, 8.5, 7.6, 5.1 | 7.2, 5.0, 5.9, 6.0, 7.5, 5.0, 8.0 | 4.5 |

The decorative colours, which clear nothing because they are never the sole
edge of a control:

| Token | Live light | Live dark | Analyzer |
| --- | --- | --- | --- |
| `line` | `#E3E3E3` | `#1E1E1E` | `#1B5361` |
| `line-strong` | `#CACACA` | `#3D3D3D` | `#286472` |
| `grid` | `#F0F0F0` | `#141414` | `#164A58` |

`series-1` to `series-5` are one set in every look: `#F5A623`, `#A3E635`,
`#22D3EE`, `#A78BFA` and `#F472B6`. On `surface` they reach 7.2:1 and up in
Live dark and 5.8:1 and up in Analyzer, and 1.5 to 2.7:1 in Live light.

Short of the bar as measured, and reported by the suite until the tokens move:
`text-3` on `pressed` in every look; in Live light, `sell` and `warning` on
`pressed` and on their own soft grounds (a SELL tag, a warning tag);
in Live dark, `edge` on `overlay` and `pressed` (a field in a dialog); and
every series colour on white.

Rules:

- **[colour.token]** Every computed text, background, border and outline
  colour on the page equals a token value in the active look, or a token
  value at one of the opacities the shared components use: 16 (the info
  ground), 40 (an alert's tone edge), 45 (a link's resting underline), 50 (the
  outline colour at rest), 56 (a danger-outline button hovered), 76 (a filled
  button pressed) or 88 (a filled button hovered) percent. Chart canvases are
  exempt; their colours come from the tokens through one module that reads
  them at runtime (see Charts below).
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

### Accents and Analyzer

The Live accent is Magenta by default, or Violet or Ink, chosen on Profile,
Theme. Green, blue and orange are not offered, because they mean profit, buy
and sell. An accent changes only `brand`, `on-brand`, `brand-soft`, `ring` and
the sidebar accent pair, never `primary` or `ink`: the accent marks the
current thing, and the primary action is ink.

| Accent | Live light `brand`, `on-brand` | Live dark `brand`, `on-brand` | Lowest as a ring, on `pressed` |
| --- | --- | --- | --- |
| Magenta | `#C003A0`, `#FFFFFF`: 5.5 | `#F94AD3`, `#0A0A0A`: 6.5 | 4.6 light, 5.1 dark |
| Violet | `#7A3FE0`, `#FFFFFF`: 5.8 | `#B58CFF`, `#0A0A0A`: 7.6 | 4.8 light, 6.0 dark |
| Ink | `ink`, `on-ink`: 18.6 | `ink`, `on-ink`: 17.8 | 16.0 light, 13.9 dark |

Each accent's `on-brand` clears 4.5:1 on `brand` and `brand` clears 3:1 as a
ring on every ground, in light and dark. The store offers no accent the
stylesheet does not define, and a saved name it no longer offers maps to the
nearest: violet to Violet, the greys to Ink, anything else to Magenta.

Analyzer is a third look, applied instead of dark, so `dark:` variants apply
in it too: a petrol blueprint ground with a cyan accent (`#6CE6F1`, with
`#001C28` on it at 11.8:1) and its own sky-blue `info` (`#4DB0F7`), so an
info mark never reads as the current thing. It also changes line style: the
hairlines between panels, bands and rails are dashed (`--rule-style`), the
chart grid is dotted, and the mode plate is a dashed accent outline on
`brand-soft` where Live's is solid ink. It adds the draft tape, a 4px
diagonal hatch in `brand` along the top edge of every page. Row separators
and the edges of controls stay solid. The light and dark toggle is disabled
while it is on. It defines every token above, is held to every contrast rule
above, and no Live accent reaches it. It is repainted through tokens alone:
no `!important` override of a palette class. The stylesheet still holds such
overrides for the pages that draw with palette classes, and they go as those
pages move to tokens.

### Charts

Chart libraries draw on a canvas and cannot read CSS variables or `oklch()`,
so one module resolves the tokens to `rgb()` at runtime, rebuilt when the
look changes, and the canvas charts take these roles from it:

- Buy and sell markers and the depth ladder use `buy` and `sell`; a
  position's P&L and its stop and target bands use `profit` and `loss`.
- Comparison lines take `series-1` to `series-5` in order.
- Axis text is `muted-foreground`, axis lines and pane separators are
  `border`, and the grid is `grid`, solid in Live and dotted in Analyzer.
- The line chart, its area fill and the crosshair pills use `brand`; the
  pills take `foreground` instead when an accent cannot carry `on-fill` at
  4.5:1.
- Candles, and any price line coloured by its return, take one up and down
  pair tuned for the ground: a darker pair on white, so the last-price tag's
  white text reads on it, and one pair for every dark ground, Analyzer
  included, so an up candle means the same in every look.
- The tool charts (Plotly) resolve the same tokens through the same module
  and set figures in Geist Mono and words in Mona Sans, with roles of their
  own: tick labels are `text-3`, axis titles and legends `text-2`, axis and
  zero lines `line-strong`, and calls and puts use `profit` and `loss`. The
  grid is `grid`, dotted in Analyzer as on the canvas charts.

No chart page defines its own colours.

### Radius

| Token | Value | Used for |
| --- | --- | --- |
| `rounded-none` | 0 | panels, cards, bands, table cells, the chart |
| `rounded-sm` | 4px | tags and badges, the mode plate, checkboxes, menu items, the segments of a segmented control, 24px buttons, skeleton blocks |
| `rounded-md` | 6px | buttons, inputs, selects, tabs, the segmented track, rail rows, tooltips, alerts |
| `rounded-lg` | 8px | menus, popovers, select lists, toasts |
| `rounded-xl` | 12px | dialogs, and the corners of a sheet that stand free of the screen edge |
| `rounded-full` | pill | status and count pills, avatars, status dots, switches |

`rounded-sm` (4px), `rounded-md` (6px), `rounded-lg` (8px) and `rounded-xl`
(12px) are fixed values in `@theme`; `--radius` is 6px, and only `2xl` and
larger derive from it. **[radius.scale]** Every computed corner radius is 0,
4, 6, 8, 12 or at least half the element's shorter side.

### Elevation

| Token | Used for |
| --- | --- |
| none | everything in the page: panels, cards and controls sit on a 1px hairline or edge, never a shadow |
| `shadow-overlay` | every layer that floats: popovers, menus, selects, dialogs, sheets and toasts (the toasts tucked behind the front one cast none). One layer, `0 16px 40px`, in each look's shadow colour |

**[shadow.scale]** Every computed `box-shadow` layer is a focus ring (no
offset, no blur), the selected row's inset rule (no blur), or the layer of
`shadow-overlay`. No glows.

### Layers

| `z-index` | Used for |
| --- | --- |
| 0 | content |
| 10 | sticky table headers and sticky first columns |
| 20 | floating controls inside a page (chart toolbars, resize handles) |
| 30 | the status strip |
| 40 | the top bar, the classic navbar and the Analyzer draft tape |
| 50 | the phone bottom bar, the scrim behind a dialog or sheet, dialogs, sheets, popovers, menus, selects, tooltips |

Toasts sit above everything through the toast library's own layer.
**[layer.scale]** No other `z-index` value.

## Typography

### Families

Two voices: the app speaks in Mona Sans and the market in Geist Mono.

- **Sans:** Mona Sans, then `ui-sans-serif, system-ui, sans-serif`, for the
  app's words: labels, buttons, titles, prose. Its width axis narrows micro
  labels to 90 percent (`font-stretch-[90%]`) and widens titles to 112.5
  percent (`font-stretch-[112.5%]`, with tracking -0.02em).
- **Mono:** Geist Mono, then `ui-monospace, SFMono-Regular, Menlo,
  monospace`, for the market's words: symbols, prices, quantities, P&L,
  times, order and request IDs, codes such as NSE, MIS and BUY, the mode
  plate, the status strip, key chords, logs and API keys. A figure in a
  table, ticker or tile is mono with tabular figures (`.mono-data` sets
  both).
- Both files ship with the app under the SIL Open Font License, because the
  content security policy allows fonts from this origin only. Nothing is
  fetched from a font service, so an offline install draws them too.
- **[type.family]** Every text element's computed family starts with
  `Mona Sans` or `Geist Mono`.

### Scale

Six sizes. Each size has one line height.

| Token | Size | Line height | Used for |
| --- | --- | --- | --- |
| `text-xs` | 12px | 16px | captions, badges, micro labels (column headers, section and dense field labels), timestamps, chart labels, dense tables |
| `text-sm` | 14px | 20px | body text, table cells, controls, menus, buttons, card and panel titles |
| `text-base` | 16px | 24px | prose (guides, the agent transcript, FAQ), text inputs below 768px (where a smaller input makes a phone zoom), dialog and sheet titles, the compact page header's title |
| `text-lg` | 18px | 28px | section headings and KPI figures |
| `text-2xl` | 24px | 32px | page titles and headline figures |
| `text-3xl` | 30px | 36px | the one headline figure of a view, such as account value |

- **[type.min]** Nothing renders below 12px.
- **[type.scale]** Every computed font size is one of the six. Public pages
  (`/`, `/faq`, `/download`, `/login`, `/setup`, `/reset-password`) may add
  36px and 48px for their headline.
- **[type.sizes-per-view]** A view uses at most five of the six sizes.
- **[type.weight]** Three weights: 400 for text and figures, 500 for labels,
  column headers, buttons, tabs and KPI figures, 600 for titles. No 700.
- **[type.leading]** Line height is between 1.0 and 1.75 times the size;
  a paragraph that wraps to two lines or more is at least 1.4. `leading-none`
  is for single-line figures and badges only.
- Title case is not used: page titles, buttons and menu items are sentence
  case ("Connected devices", "Place order"). Uppercase is used only for micro
  labels (12px, 500, tracking 0.06em, `text-3`: column headers, section and
  dense field labels) and for words that are codes (BUY, MIS, NSE).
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

**[space.scale]** Every padding, margin and gap is one of 0, 2, 4, 6, 8, 10,
12, 16, 20, 24, 32, 40, 48, 64, 80, 96 or 128 pixels, measured from the outer
edge of a bordered box: a button's padding plus its 1px border, so 11px inside
the border counts as 12. 2px is for hairline insets only (a badge's vertical
padding, the space inside a segmented control). 6px is for the tight insets of
small parts: an icon to its label inside a button or tab, a menu item's or
tooltip's top and bottom, and the band around a filter bar's controls. 10px is
the side inset of a 28px button and of the text in an input or a 32px select.
14px is not on the scale.

| Space | Value |
| --- | --- |
| Page padding | 12px below 1280px, 16px from 1280px; a page drawn edge to edge marks its root `data-page-flush` and the frame drops it (a phone keeps the space above the bottom bar) |
| Card and panel padding | 12px below 1280px, 16px from 1280px; panels tile on 1px `line` hairlines |
| Between cards and sections | none where panels tile on a hairline; 12 or 16px between cards that stand apart |
| Inside a card, between groups | 16px |
| Label to its control | 8px |
| Between form fields | 16px |
| Icon to its label | 6px inside a button or tab; 4px inside a tag and in the phone bottom bar, where the label sits under the icon; 12px in a side rail row; 8px elsewhere |

### The frame

Signed-in pages sit in one frame, drawn edge to edge, except the full-screen
ones named at the end of this section: no page sits in a centred container.

- **Draft tape**, in Analyzer only: 4px across the top, above the rail and
  the bar, and pinned there while the page scrolls; the rail and the top bar
  stick under it.
- **Side rail**, the default navigation from 768px (Profile, Theme,
  Navigation offers the classic top bar instead): `canvas` ground and a right
  hairline; 240px wide with labels under group micro labels from 1280px, and
  56px with icons and tooltips below it, until the trader folds or opens it,
  after which it stays as they left it. A 48px band at the top holds the
  logo with the fold toggle at its right. Folded, the logo is the toggle: it
  turns into the open icon under the pointer or the keyboard's focus, and a
  touch screen shows the icon instead of the logo. Rows are 36px on
  tablets, where the rail is tapped, and 28px from 1280px. The current item
  has the `pressed` ground, the text colour and a 2px `brand` rule at its left
  edge.
- **Top bar**: 48px, sticky, `canvas` ground and a bottom hairline. The page
  title, with its parent for a sub-page, sits at the left; the update badge
  when there is one and the account controls (broker tag, mode plate, mode
  switch, theme toggle, profile menu) sit at the right. Below 768px it is the
  phone bar, with a 44px menu button in front of the title. With the classic
  top bar, the navbar fills the same 48px band and the page title sits in a
  40px band under it.
- **Body**: `surface` ground, with the page padding above.
- **Status strip**: 28px at the foot from 768px, sticky on a page that
  scrolls, `canvas` ground and a top hairline, Geist Mono 12px in `text-3`:
  the broker, the session count and the project's links, and the version on
  every page but the agent and the Historify charts. It takes the footer's
  place on signed-in pages. Every page outside the frame (home, FAQ,
  download, sign-in, set-up, reset password, the broker pages and the status
  pages) ends with the one footer, by the owner's choice.
- **Phone**, below 768px: a 56px bottom bar plus the safe area, fixed, on
  `canvas` with a top hairline; its Menu item opens the grouped navigation in
  a sheet. The body keeps space above the bar.
- The agent and the Historify charts fill the height between the bars and
  scroll inside themselves. The chart terminal at `/trading` draws no frame:
  one toolbar band carries Dashboard and the same account controls. The Flow
  editor's canvas, the Historify page and the Playground draw no frame either,
  each with a band of its own. Each page without the frame draws the draft
  tape itself.

### Grid and breakpoints

- **Widths every page is designed for:** 360, 390, 768, 1024, 1440 and 1920
  pixels, in all three looks.
- **Breakpoints** at which a layout may change: 768 (`md`), 1024 (`lg`), 1280
  (`xl`) and 1536 (`2xl`). The frame changes at 768 (the rail and the status
  strip replace the phone bars) and at 1280 (the rail opens to 240px and the
  insets grow from 12 to 16px).
- **Columns:** 4 below 768px, 8 from 768px, 12 from 1024px, with gutters equal
  to the page padding. Cards span whole columns. Every page uses the full
  width: no centred maximum container. The home, download, sign-in, setup and
  Select Broker pages are the exceptions, by the owner's choice: the home
  page's sections sit in a centred column up to 1152px, one at a time, the
  download page's cards sit one after another in a centred column up to 896px,
  the sign-in and setup pages set their welcome and their form side by side in
  the middle of the screen, and Select Broker sets its broker cards apart,
  three across from 1024px, in a centred column up to 1152px.
- **[layout.align]** Siblings in a row share their top edge, and siblings in a
  column share their left edge, to the pixel.
- **[layout.scroll]** The page never scrolls sideways at any width. A wide
  table scrolls inside its own container, with the symbol column sticky.
- **[layout.scrollbar]** A scrollbar is drawn only while it is in use: while
  its container scrolls and, for a native bar, while the mouse is on it. It
  keeps its place at rest, or lies over the content (`ScrollArea`), so nothing
  moves when it shows. A container that scrolls sideways needs another cue
  that there is more, such as a fade at its edge.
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
- Table rows are 36px high by default, 32px in compact tables and 28px in the
  terminal (dock, watchlist, option chain); a touch list below 768px uses 44px
  rows. The shared Table's rows render 37px, its 36px cells plus the 1px
  separator under every row but the last. Elsewhere a single-line row is
  never taller than 40px.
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
| hover | one step up: `raised` for ghost and outline, `pressed` for secondary, `surface` for a control on `canvas`, 88 percent for filled; no movement |
| focus-visible | a 2px `ring` outline offset by 2px, at full opacity, on keyboard focus only; tabs and rail rows draw it inside, where a scrolling strip would clip it, and fields also turn their edge `brand` |
| active (pressed) | `pressed`, or 76 percent for filled; no scale or translate |
| disabled | 50 percent opacity, no pointer events, `aria-disabled` or `disabled`; exempt from contrast |
| loading | the label stays, a 16px spinner replaces the leading icon, the control is disabled, its width does not change |

### Button

| Variant | Use |
| --- | --- |
| `default` (ink) | the one primary action of a view or section, in `ink` and never the accent **[action.primary]** |
| `buy`, `sell` | order entry only, in the order side's token: blue and orange, never green or red |
| `danger-outline` | a destructive action on the page: Cancel all, Close all, Delete, Clear SL; a `loss` edge and label on no fill |
| `destructive` | the final button of the confirm dialog for such an action, solid `loss`, never on the page itself |
| `outline` | secondary actions beside a primary |
| `secondary` | neutral actions in toolbars |
| `ghost` | icon buttons, table row actions, navigation |
| `link` | inline navigation in text, underlined at rest because a touch screen has no hover |

Every variant carries a 1px border, transparent where none is drawn, so a
filled and an outlined button of one size are the same box. The label is
Mona Sans 500, and an icon is 16px with a 6px gap.

| Size | Height | Side inset | Use |
| --- | --- | --- | --- |
| `xs` | 24px | 8px | in-row actions; 4px corners |
| `sm` | 28px | 10px | the terminal toolbar, dense forms |
| `default` | 32px | 12px | page actions and forms |
| `lg` | 36px | 16px | forms on calm pages |
| `touch` | 44px | 16px | any button below 768px |
| `icon-xs`, `icon-sm`, `icon`, `icon-lg`, `icon-touch` | 24, 28, 32, 36 and 44px square | | icon-only actions, always with an `aria-label`; 20px icons at 44 |

The label is 12px at 24 and 28px and 14px above.

Below 768px, a primary or order button is at least 44 x 44px
**[target.touch]**. **[action.primary]** A section (a card, dialog, sheet,
form or the page header) contains at most one visible `default` button.

### The other shared components

| Component | Variants and sizes | Use |
| --- | --- | --- |
| Badge | `default` (ink), `secondary`, `outline`, `destructive`, and the tones `accent`, `profit`, `loss`, `buy`, `sell`, `warning` and `info` (soft ground, strong text): 20px high, 12px 500, `rounded-sm`, an icon 4px from its label, the sides 7px from the outer edge (6px inside the 1px border), which is short of the scale. `count`: an 18px mono pill. The status pills `status-working`, `status-done`, `status-failed`, `status-warning`, `status-off` and `status-unknown`: a 6px tone dot (an empty ring for unknown) 6px before the label, the label 12px 400 in text colour with no ground and no side padding; working's dot is `text-2`, never the accent. A code is mono | statuses, sides and codes; never a variant the component does not define |
| Card | one style: `card` ground, a 1px `line` edge (dashed in Analyzer), square corners, no shadow, a 12px inset (16px from 1280px); a header of at least 40px with a hairline only when a body follows, title 14px at 600, description 14px `text-2`, action, content, footer | every grouped surface |
| Table | one style: a 32px header of micro labels in `text-3` on `raised`, over a `line` hairline; rows of 36px cells (8px padding, 16px at the row's ends), each but the last over a 1px `grid` separator, so a row takes 37px; hover `raised`; the selected row `pressed` with a 2px `brand` rule at its left; numeric cells right-aligned and tabular; sticky header in scrolling tables. A page sets the 32px and 28px rows of a denser table on its cells | every tabular list |
| Input, Textarea, Select | an Input and a Select 32px (a Select also 28px `sm`), a Textarea at least 80px; a `raised` fill and a 1px `edge`; the text 10px in from the outer edge, except at a Textarea's sides (12px) and in a 28px Select (8px); placeholder `text-3`; 14px text, which an Input and a Textarea raise to 16px below 768px and a Select keeps (12px at `sm`); on focus a `brand` edge and the 2px `ring` outline; `aria-invalid` gives a `loss` edge and a message under the field | forms |
| Checkbox, Switch | a 16px box, `rounded-sm`, checked in `brand` with an `on-brand` tick; a 28 x 16px switch track with a 12px knob, off `raised` with an `edge` outline, on `brand`; 24 x 24px target with their label | booleans |
| Tabs | underline tabs: a 36px list on the band's hairline (dashed in Analyzer), labels 14px 500 in `text-2`; the current tab in text colour with a 2px `brand` underline sitting on the hairline | switching views of one subject |
| Segmented | a `raised` track, 32px, 2px inside; segments 12px 500 in `text-2`, the chosen one on `surface` with a 1px `line`; a radio group to assistive technology, moved with the arrow keys, Home and End | one choice from a short set |
| FilterBar | a band of filters with the page's actions at the right end: 40px with 28px controls, 44px with 32px controls; on `surface` over a `line` hairline, dashed in Analyzer; controls that do not fit wrap onto another line | the controls above a table |
| KeyValueList | label and value rows at 28 or 32px on `grid` separators, in one or two columns; labels `text-2`, values mono and right-aligned, in `profit`, `loss`, `buy` or `sell` when the caller gives that tone; `--` for a missing value | a record's fields, an order's details |
| Dialog | `max-w-lg` default, `rounded-xl`, `overlay` ground, a 1px `line`, `shadow-overlay` over the scrim, 20px padding; title 16px 600, description, footer with the primary on the right; the close button 44px on a phone, 36px on a tablet, 32px from 1280px | a focused task |
| AlertDialog | as Dialog at 400px wide; the action on the right, solid `destructive` when it cannot be undone; cancel focused first | confirming an irreversible action |
| Sheet | side panels and the mobile menu: `overlay` ground, a `line` along the open edge, `rounded-xl` on the corners that stand free, `shadow-overlay` over the scrim | navigation and secondary panels |
| Popover, DropdownMenu, Select content | `rounded-lg`, `overlay` ground, a 1px `line`, `shadow-overlay`; a menu or select list holds its items 4px in from its outer edge, and a popover pads its content 12px inside its line; items 32px, `rounded-sm`, the pointed-at item `pressed`, a chosen item's check in `brand` at the right, a destructive item in `loss`; shortcuts mono 12px `text-3` | menus |
| Tooltip | an `ink` ground, `on-ink` text, 12px 500, `rounded-md`, 6 x 8px padding, at most 260px wide; on hover and on focus | naming an icon, explaining a figure |
| Alert | `default`, `destructive`, `warning`, `info`, `profit`: a soft ground with a 40 percent tone edge (`raised` and `line` for `default`), `rounded-md`, 12px padding, a 16px icon in the tone, 14px text | an inline message that stays |
| Toast | `success`, `error`, `warning`, `info`: an `overlay` ground, a 1px `line`, `rounded-lg`, `shadow-overlay`, 12px padding, title 14px 500, description 12px `text-2`; the type shows only in the icon's tone (`profit`, `loss`, `warning`, `info`), and the close button stays visible | a transient result of an action; never the only place an error is shown |
| Skeleton | `raised` (`pressed` on a `raised` or `overlay` ground), `rounded-sm`, shapes that match the final layout | loading |
| EmptyState | a 24px icon in `text-3`, title 14px 500, one sentence 12px `text-2`, at most one action | an empty list |
| ErrorState (to build) | the cause, the next action, a Retry button | a failed read |
| PageHeader | `h1` at 24px (600, widened to 112.5 percent) over a one-line 14px description, or a 48px compact band with a 16px title beside it; actions on the right; `surface` ground and a bottom hairline, inset 12px (16px from 1280px) | the top of a page body |
| StatTile (to build) | label 12px, figure 18px mono tabular at 500, change signed | KPI figures |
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

- **[motion.duration]** Transitions and animations last 100 to 200ms: 120ms
  for colour changes on hover and press, 150ms for popovers, menus, selects
  and tooltips, 160ms for sheets and side panels, 200ms for dialogs.
  Continuous indicators (a spinner, a live dot, a skeleton's pulse) are
  exempt.
- Easing: `ease-out` for hover, press and sheets; popovers, menus and
  dialogs open and close on the animation library's own `ease`.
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

- **Every rule holds in Live light, Live dark and Analyzer**, and the suite
  runs each page in all three.
- Live light and Live dark change token values only, so screenshots of one
  view in the two differ in colour alone. Analyzer also dashes the hairlines
  between panels, bands and rails, dots the chart grid and draws the draft
  tape, so that it is never mistaken for Live. Layout, spacing, type and
  component structure are identical in all three, but for the tape's 4px at
  the top edge.
- Colour differences between looks live in the tokens, so components need no
  `dark:` colour variants: `text-profit`, not `text-green-600
  dark:text-green-400`. The line style lives in a token too (`--rule-style`),
  so a hairline that turns dashed in Analyzer reads it rather than testing the
  mode.
- Native controls follow the theme through `color-scheme`.

## The loop

Design quality is measured, not asserted. The loop below is the procedure;
the commands that run it belong to the design eval suite and its
`design-loop` skill.

**What is measured.** The design eval suite renders every route in the app
against a fake backend (no network, no live data): at the six widths, in Live
light, Live dark and Analyzer, and on the key pages in every state the
fixtures produce (loaded with realistic data including long symbols,
crore-sized figures and negative P&L; empty; loading; error). For each render
it reads the computed style and box of every visible element and checks the
rules above under the names in brackets.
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
   in all three looks.
