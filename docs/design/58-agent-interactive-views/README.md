# 58. Agent Interactive Views

Status: design, agreed on 2026-12-10 and 2026-12-11 (see Decisions). Builds
on the engine toolkits fix, which gives Claude Code and Codex `render_ui`.

## The problem

The agent draws in three ways today:

1. **Tools that fetch their own data** (`viz.py`, `option_viz.py`, `instrument.py`):
   candles, OI, GEX, the IV surface, combined premium, payoff, the instrument
   card. Trustworthy, because the model never types a number. Fixed in shape:
   one tool, one chart.
2. **Live cards** (`live.py`): `stream_quotes` (LTP, Quote, Depth) and
   `stream_combo`, ticking off the browser's one market data socket.
3. **`render_ui`** (`openui.py`): OpenUI Lang markup the model writes, rendered
   with a 22-component subset of OpenUI 0.2. Flexible, but every number in it
   is typed by the model, so the provenance rule lives only in prompt text,
   and it cannot show a connector's (MCP) data without retyping it.

Traders want the flexibility of the third with the trust of the first and the
liveness of the second, and they want it over connector data too: "show
NIFTY's straddle and its legs live, with a timeframe picker", "chart what the
screener connector returned, sortable".

## The idea

OpenUI Lang 1.x has `Query(tool, args, defaults, refreshSeconds)`: a statement
that calls a tool when the view renders and binds components to fields of the
JSON it returns, plus `$variables`, pickers that rerun queries, and built-ins
such as `@Sort`, `@Filter` and `@Sum`. The host supplies the tools through the
renderer's `toolProvider`. So the model writes the *view* and the *queries*,
and OpenAlgo supplies the *numbers*:

```
root = Col([title, tfs, chart, legs])
title = Title("NIFTY ATM straddle", "lg")
$tf = "5m"
tfs = SegmentedControl($tf, ["1m", "5m", "15m"])
prem = Query("combined_premium", {underlying: "NIFTY", exchange: "NSE_INDEX", interval: $tf}, {})
chart = Chart("line", prem.rows, "time", ["value"])
legs = LiveCombo("NIFTY", "straddle")
```

Nothing in that markup is a price. Changing the picker reruns the query in the
browser with no model call, and the legs tick off the websocket.

## Decisions

Agreed with the user on 2026-12-10:

- **Data sources a view may read:** OpenAlgo's read tools, and connector tools
  that are read-only and set to Allow. Never an order, money or account-changing
  tool, and never a connector tool set to Ask first or Blocked.
- **Live data:** LTP, quote and depth tick in real time off the market data
  websocket, as the live cards do. Not polling.
- **Release:** 2.0.4.2 ships with this and the engine toolkits fix.

Agreed on 2026-12-11:

- Literal numbers stay possible in generic charts and tables, but the card's
  Sources line says "Numbers typed by the assistant". Prices, candles, OI and
  Greeks reach a view only through market components and queries.
- The OpenUI language guide moves out of the system prompt into the guide tool
  for every model, API models and engines alike.
- Views use the exact design OpenUI's Intelligent UI library has for charts,
  animations and the rest: its own components, styles and animations,
  unchanged, with its theme following OpenAlgo's light or dark theme.

Follows from the above:

- Upgrade OpenUI to react-lang 1.3 and draw views with the Intelligent UI
  library 0.0.6 (`@openuidev/intelligent-ui-library`, on
  `@openuidev/react-components` 0.0.6). react-ui and react-headless leave the
  app; nothing else used them.

## Components

Views are drawn with OpenUI's Intelligent UI library: its components, styles,
charts and animations as OpenUI ships them, minus four, plus OpenAlgo's six
market components, `Sparkline` and `WebSources`
(`frontend/src/lib/agent/openuiViews.ts`).
The root is `Col`.

| Group | Components | Notes |
|---|---|---|
| Layout | Col, Row, Box, Grid, Card, Carousel, Popover, Divider, Spacer | Card has an outline and a soft (filled) variant |
| Text | Title, Text, Caption, Label, Badge, List and ListItem, Markdown, Quote, Code, Math | Markdown escapes raw HTML; Math is KaTeX with `trust` off |
| Inputs | Button, IconButton, Pressable, Input, TextArea, Select, SegmentedControl, Slider, Checkbox, RadioGroup, DatePicker, Timer, Form | set `$variables` or run an allowed action (see Actions); a Form never submits anywhere |
| Data | Icon, Table, Chart (bar, line, area, pie, donut, scatter) | the library's D3 charts: tooltips, legend, animation; Icon draws from 83 allowed names, Table writes numbers in Indian grouping |
| Play | Flashcard, Celebration | as in the library |
| Drawing | Svg, G, Circle, Ellipse, Rect, Line, Path, Polyline, Polygon, SvgText | shapes and text only: no href, foreignObject, script or event attribute |
| Market (OpenAlgo) | Candlestick(symbol, exchange, interval, period, type), Payoff(legs or "positions", underlying), LiveQuote(symbol, exchange, mode), LiveDepth(symbol, exchange), LiveTable(instruments, mode), LiveCombo(legs or underlying, formula) | fetch or stream their own data; take symbols, never prices |
| Trend (OpenAlgo) | Sparkline(data, reference, kind) | a compact 100 by 24 line (or area) of every value a Query read, straight segments, for a table cell; coloured by return (see below) |
| Web (OpenAlgo) | WebSources(pages: [{url, title}]) | the pages opened this turn that the view's figures came from; draws nothing in place, the Sources line lists them (see below) |

The library's 59 functions come with it (`@Format`, `@Sum`, `@Each`,
`@GroupBy`, `@MovingAvg`, `@Percent` and the rest); `render_ui` reads their
names from `docs/prompt/openui-components.json`. `@Format` is OpenAlgo's
(`lib/agent/viewFormat.ts`): Indian grouping (12,34,567.80), rupees by default
(`"currency"` gives ₹12,34,567.80), percentages with two decimals (1.50%), a
whole number with none, and `"compact"` in lakh and crore (85,000, 12.3L,
1.2Cr). Table cells that are numbers use the same grouping, one number of
decimals per column so a column never mixes 3,071.2 and 2,921.75: a column
of counts (Qty, Lots, Volume, OI, Orders) none, a percentage column two, and
any other column the most decimals its figures carry, at least two (four for a
currency pair's 0.0025 tick); a price column (LTP, Close, P&L, Value...) keeps
two even when every price is whole.

The library's `Icon` loads any lucide icon by name, which the bundler turns
into a chunk per icon (about 1,900). The build aliases
`lucide-react/dynamicIconImports.mjs` to `lib/agent/viewIcons.ts`, which holds
the 83 names in `lib/agent/viewIconNames.ts` in one small chunk; the guide
lists them, and any other name draws a dot. CI runs
`frontend/scripts/check-bundle-budget.mjs` after the build: at most 450
JavaScript chunks (415 measured) and at most 540 KB gzipped for the view
runtime (498 KB measured), which a page loads only when a chat draws a view.

Removed on purpose: `HtmlView` (it renders HTML the model wrote), `Image` (a
fetch to a URL the model chose), `YouTube` (a player from another site) and
`Link` (it opens a page). Also left out: `Mutation` (nothing in a view
writes), `@OpenUrl` (refused by the tool) and forms that submit (a Form's
values travel only with a `@ToAssistant`, into the box the trader types in).

A price over time is a `Candlestick` with type `line` or `area`, never the
library's `Chart`, so it is coloured by return and read by OpenAlgo. Pickers
whose `$variable` is the period or the type redraw it with no new answer from
the model. `Candlestick` periods `1D` and `5D` keep the last 1 and 5 trading
sessions (`sessions` on the read), so `1D` on a weekend is Friday; with no
period the chart reads about the last 100 candles. A trend table puts
`Sparkline(h.candles.close, h.reference_close)` in a cell, one `history` read
per row, so the guide keeps it to 10 rows. A Select whose `$variable` is in a
Query's arguments reruns the read the same way. The guide's examples show
these, and `OpenUiViz.test.tsx` pins them.

### Theme

A view sits in the library's `ThemeProvider`. Its mode follows OpenAlgo's
theme (`useIsDarkTheme`): light or dark as the trader set it, and dark in the
analyzer, whose page is dark. It switches live when the trader toggles the theme. The
library scopes its CSS variables to the view
(`.openui-intelligent-theme-<id>`), so nothing leaks into the rest of the app.

Market components are OpenAlgo's own cards. Each sits in a frame
(`MARKET_SCOPE_STYLE` in `frontend/src/lib/agent/viewTokens.ts`) that points
the app's colour variables (`--foreground`, `--card`, `--border`, the emerald,
red and amber shades) at the library's tokens, so a market card is drawn in the
library's ink, canvas, border and status colours in both modes. The payoff
chart is Plotly and keeps its own palette, whose dark background is a little
bluer than the library's card.

A test renders a card in dark mode and checks that its text, muted text, chart
axis labels and card background come from the library's dark theme, and that
body text has at least 4.5:1 contrast (WCAG AA) on the dark page, the card and
the analyzer page. The same check runs in light mode.

Market components reuse what exists. Each sends its symbols to the view-data
route, which runs the agent's own card tool (`plot_price_chart`,
`plot_payoff`, `stream_quotes`, `stream_combo`) and returns the card's spec;
the browser draws it with the same card a chat answer uses (`CandleViz`,
`PayoffCard`, `LiveQuotesCard`, `LiveComboCard`). The live ones tick on the
shared `MarketDataManager` socket under the same `MAX_LIVE_CARDS` budget.

### Price colour by return

A price drawn as a line or an area is green on an up day and red on a down
day. One rule, `returnTone(last, reference)` in
`frontend/src/lib/trading/returnTone.ts`, decides it for every component: up
when the last price is at or above the reference (flat counts as up), down
below it.

| Chart | Reference | Colour |
|---|---|---|
| `CandleViz` line, step, area (chat card, `Candlestick` with `type`) | the spec's `reference_close` | line in the tone; the area fades from the tone to transparent |
| `CandleViz` baseline | the spec's `reference_close` as `baseValue` | green above the reference, red below |
| `CandleViz` candles, Heikin Ashi, bars | none | per bar, as before |
| `Sparkline` in a view table | `reference`, else the first value | line or area in the tone |
| `LiveCombo` trend line | the combination at the previous close | up when the premium rose |

The reference comes from the server. `plot_price_chart` (and so the
`candles` view a `Candlestick` reads) adds `reference_close` and
`reference_source` to the spec:

- Intraday (`1m` to `Nh`): the close of the session before the chart's last
  one, read as one daily candle from `history_service` over the ten days
  before that session. `reference_source` is `previous_close`, so the colour
  is the day's return.
- Daily and longer: the first bar's close, `first_bar`.
- When the previous close cannot be read (no daily row before the last
  session, or the read fails), the first bar's close, `first_bar`, and a
  notice in the spec and in the tool's answer that says so.

The instrument card sets the reference from the quote's previous close. The
chart footer names it ("Coloured against the previous close 24,020.50" or
"against the first close"), and the header percent is measured from it.

The price axis, the last-price tag and the footer print prices the same way:
Indian grouping with the instrument's decimals, at least two (24,191.00), and
four on the currency segments CDS and BCD (83.2525, and 0.1475 on an option).
The chart spec carries the master contract's `tick_size`
(`candles_card.master_tick`), which wins over the exchange's. With no tick
(CRYPTO without one in the master) the reference price gives the decimals it
is written with, at least two (2.1234), and a price under one keeps at least
four significant digits, at most eight decimals (0.00001234). `fmtShownPrice` and `quoteTick` in `lib/trading/format.ts` are
shared with the cards; the terminal's `fmtPrice`, which also snaps orders to a
tick, is unchanged. `CandleViz` passes the formatter to `createChart` as
`priceFormatter`. After the fit it widens the
visible range by 28 px to the left of the first bar, so the first date label,
which is centred on that bar, is not cut at the card's edge at 400 px.

A live chart colours itself on each tick: the last price comes from the
socket, and when it crosses the reference the series and the last-price tag
change colour through `applyOptions` and `setTheme`, without creating the
chart again. openalgo-charts 2.7.5 colours the last-price tag by the last
bar's own move, so the tag takes the tone too; otherwise a down day ending on
an up bar shows a green tag on a red line.

The colours are the candle pair (`CANDLE_PAIRS` in
`frontend/src/lib/trading/chartTheme.ts`, which is `RETURN_COLORS`): the
candles' own green and red, chosen per ground, dark in dark mode and in the
analyzer, light otherwise. Every up and down price colour in a view reads
that one pair through `returnColors(dark)`, so candles, lines, areas and
sparklines agree in light, dark and analyzer mode. The `--buy` and `--sell`
tokens are not used: they are the order sides' blue and orange, which the
chart theme gives the engine's Buy and Sell, and an up day is an outcome,
not a side.

react-components 0.0.6 draws a mini chart at 100px at least, keeps only the
latest points that fit (one per 20px), and scales from zero. A `Sparkline`
therefore samples its values to six points, first and last always kept, and
measures them from their own low, so a price series keeps its shape instead
of a flat line at the top of the cell.

## Data: the view-data route

`toolProvider` is an MCP-like client (`frontend/src/lib/agent/viewData.ts`).
A server read posts to one route:

```
POST /agent/api/view-data
{ "conversation_id": 812, "tool": "quotes", "args": {"symbol": "NIFTY", "exchange": "NSE_INDEX"} }
-> 200 { "status": "success", "data": { ... JSON ... }, "source": "Quote NIFTY", "as_of": 1765432100.5, "cached": false }
-> 4xx { "status": "error", "message": "...", "state": "refused" | "off" | "failed" | "no_data" | "too_large" }
```

The chat, not the message, names the read: a view is drawn and reads while
its answer is still streaming, before the message row exists. The same
reason keys the picked-values route by chat and view id (see Several views).
A failed read never fails the Query (OpenUI would hide the whole view): the
view keeps its layout, shows no figure where the read failed, and its Sources
line says what went wrong. A passing failure (a rate limit, a network error)
keeps the last read's figures and marks them stale.

- **Who:** the signed-in owner of the conversation the message belongs to,
  with the session and CSRF checks every agent route uses.
- **What:** a fixed registry of read-only view tools, each a small function
  returning JSON (not the model-wrapped text the agent tools return):
  quotes, multi-quotes, depth, history (candles), intervals, expiries, option
  chain, option Greeks, combined premium, OI by strike, positions, holdings,
  order book, trade book, funds, symbol search (`services/agent/views.py`).
  Each runs the agent's own tool function through the same argument guard a
  model's call takes, in the chat's context narrowed to its bot with trading
  and web search off. The bot's tool switches apply as they are now: a bot
  with account tools off gets no positions in its views.
- **Connectors:** `mcp:<connector>/<tool>` runs through the same permission
  check `call_mcp_tool` uses and is allowed only when the tool is set to Allow,
  is read-only, and is not classified as trading or money. The result is the
  tool's `structuredContent`, else its text parsed as JSON, else the text.
  Connector reads keep their own 60 second cache of that structured answer,
  per user, bot, tool and arguments. They do not reuse the agent's result
  cache, which holds the text the model was shown, so a view's fields never
  change shape between a fresh read and a cached one.
- **Arguments:** validated on the server with the same models the agent tools
  use. A view's arguments come from the model through the browser and are
  never trusted.
- **Limits:** a per-user rate limit (300 reads a minute), a result cache per
  user, bot, tool and arguments (5 to 600 seconds by read), a 16 KB request
  and a 400,000 character answer, so ten views on screen do not run a broker
  past its API limits.

## Live data

Two ways, both on the one market data socket:

1. **Live components** (LiveQuote, LiveDepth, LiveTable, LiveCombo): tick by
   tick, exactly as today's live cards.
2. **Live fields in queries:** the `toolProvider` serves `live_quote`,
   `live_depth` and `live_ltp` from the browser's socket cache with no network
   call, and a query on them reruns every second, so any chart, table or
   `@Sum` bound to them updates live. A view follows at most 25 instruments
   live, and all the views of one chat at most 50; it lets go of one no Query
   has read for 30 seconds (a picker moved off it), and of all of them when it
   unmounts. A field with no tick yet shows no figure, and after ten seconds
   says the feed may be off or the market closed.

A view reads only while it is on screen (an `IntersectionObserver` with a
300 px margin): a Query waits while the view is scrolled away and runs when it
returns, and a market card does the same and never refetches on window focus.
Two Queries asking the same read at once share one request, and the server
runs one read per cache key at a time. A view with an id arrives whole in one
`ui` frame, so it reads while the rest of the answer is still streaming.

## Where every number came from

OpenUI 1.x reports, for every component prop, the queries and `$variables` it
reads (`dataSources` in lang-core, `useDataSources` in react-lang).

- Each card gets a small **Sources** line: "Data: Quotes NIFTY; Screener
  (connector) top_gainers". It names only the reads some drawn prop shows. A
  figure written into the markup says "Numbers typed by the assistant": a
  figure inside any string (three digits or more, a decimal, digits grouped
  with commas, or a percentage) in any prop, a Table row, a Text or a ListItem
  title or description, even beside a read; and a bare number in a prop that
  holds figures and reads nothing. Dates, times and contract symbols such as
  `NIFTY30DEC2624000CE` are names, not figures.
- **Query defaults must be empty** (`[]`, `{}`, `null`). OpenUI shows defaults
  until the first result and keeps them when a fetch fails, so a non-empty
  default is a typed number in disguise. `render_ui` refuses it.
- **Market components take no numbers.** Prices, candles, OI and Greeks reach a
  view only through a market component or a query.
- OpenUI's built-in prompt rules "use realistic mock data" and "put real data
  in condensed Query defaults" are overridden in `additionalRules`.

### Figures from the web

A web search answer gets a view too: news, results, a table or a chart of
figures from a page the model read this turn. The view never fetches a page:
there is no browser-side URL fetch and no web source in the view-data
registry, so to refresh, the trader asks again.

- **Citing.** The model lists the pages with
  `WebSources([{url: "...", title: "..."}])`, at most 8, each written out in
  the call. `render_ui` refuses a URL anywhere else in the markup, as before.
- **Provenance.** A cited URL must be one this turn's own web steps returned
  or opened, and the guide tells the model to open the page, then cite the
  address it opened. Each request gets a page record (`services/agent/web_sources.py`)
  in `ToolContext.extras`, beside the viz sink, and an engine's bridge session
  shares it:

  | Model | Recorded from |
  |---|---|
  | API models | `web_search` results, `web_research` citations, `web_fetch` pages and where they redirected (`tools/websearch.py`) |
  | Claude Code | the result links of a `WebSearch` (its `Links: [...]` lists, nothing else in the text) and `WebFetch` addresses, on a successful result in the stream (`claude_stream.py`, `WEB_CALLS`) |
  | Codex | each finished `webSearch` item's result URLs and an `openPage` address (`codex_stream.py`) |

  Pages match on a strict key (`citation_key`): the scheme, the host in lower
  case, the port only when it is not the default, and the path and query as
  written, without the fragment. `web_fetch` keeps its looser `url_key`. A
  citation outside the record is refused, and the model is told to open the
  page, then cite the address it opened, or leave the page out.
- **The browser cites only what the server accepted.** `render_ui` puts the
  addresses it checked on the `ui` frame (`pages`), the message keeps them, and
  the view lists and opens only a page at exactly one of those addresses. An
  object literal shaped like a component (`type: "element"` or a `typeName`
  key) is refused by the server, and a read never becomes an address: a page
  built at run time, or one inside a value a Query returned, is neither listed
  nor opened. Values a read returns are drawn as text, and anything nested
  deeper than 32 levels as "(nested too deep to show)".
- **Only plain public web pages.** A cited URL is http or https with a host,
  no user name or password, no white space, quote, bracket, backslash, control
  or invisible format character (such as a right-to-left override), and at
  most 2,048 characters. Its host is not `localhost`, a `.localhost`,
  `.local`, `.internal` or `home.arpa` name, a private, loopback, link-local
  or multicast address in any spelling, or OpenAlgo's own host. The server
  (`citable`) and the browser (`webSources.ts`) both check, and the browser
  shows and opens the parsed address (`new URL(url).href`). `javascript:` and
  `data:` never pass.
- **The Sources line.** Figures typed into a view that cites pages are
  labelled "From the web (rbi.org.in)" instead of "Numbers typed by the
  assistant". Under the line, a "From the web" list in the look of OpenUI's
  Sources list shows each page's site, title and full address. It loads no
  favicon or other remote resource: the site's first letter stands in for
  the icon.
- **Opening a page.** A click raises an action the view's `onAction` handles.
  It opens the page only if the view itself cites it and the address passes
  the browser check, with `window.open(url, "_blank", "noopener,noreferrer")`.
  This is the only way a view opens a page, so `Link` stays removed.

`render_ui` checks the markup on the server so a refusal reaches the model as a
tool error it can fix in one retry, not as a blank card. There is no OpenUI
parser for Python, so a small one in `services/agent/openui_lang.py` covers
what the checks need (statements, calls, literals, member access), tested for
parity on OpenUI's own spec fixtures (`spec/fixtures/1.0`, less its editing
cases: a view is always a whole program). It refuses markup nested past 64
levels or with more than 10,000 references to follow, rather than running out
of stack. Each component call is also checked against the library's
parameters, which the generator writes from `library.toJSONSchema()` into
`docs/prompt/openui-components.json`: more arguments than the component takes,
a required one missing or `null`, or a literal outside the words a parameter
takes (`Chart("doughnut", ...)`) is refused, naming the statement, with the
signature and the allowed words. The browser runs the same checks through
lang-core as a second line, and a part it still cannot draw is said on the
view's Sources line until the program changes: "Part of this view could not be
drawn. Ask again to redraw it." A warning, an argument past the last one and
an optional argument the renderer drops leave the part drawn, so they add no
such line.

## Actions

`Button`, `IconButton` and `Pressable` may run only these, alone or in an
`Action([...])`; `render_ui` refuses any other `@` name that is not one of the
library's functions. The renderer's `onAction` handles:

- `@ToAssistant("...")`: puts the text in the box the trader types in; the
  trader sends it. A button inside a `Form` adds the Form's values, so
  "Size the trade" arrives as "Size the trade (size: 2 lots)".
- `FillOrderTicket(symbol, exchange, action, quantity)`: puts an order
  request in the box the trader types in, as the instrument card's Buy and
  Sell do ("Buy 65 units of NIFTY30DEC2624000CE on NFO at market."). The
  quantity is in units; the guide reads a lot size with `symbol_search`
  rather than assuming one. It never places an order; the trader sends the
  request, and orders go through the agent's tools and their approval cards.
- `@Set`, `@Reset`, and `@Run` on a Query (`render_ui` refuses `@Run` on
  anything else): local, no server writes.

A click on a page in the Sources line's "From the web" list raises one more,
which opens that page in a new tab only if the view cites it (see Figures
from the web). Anything else is refused and logged.

## Several views in one answer

Each `render_ui` call is its own view with a 12 hex digit id, stored in order
with the charts (`blueprints/agent.py` `_TurnRecorder`, at most 8 a turn;
`useAgentStream.ts`; `hydrate.ts`). A stored entry without an id is read as
the single view an older server kept. Each view's `$variables` are kept on the
message through `onStateUpdate`:

```
PUT /agent/api/views/<conversation id>/<view id>/state
{ "state": { "$tf": "5m" } }
```

The route is keyed by chat and view id rather than message id because a
picker can be used while its answer is still streaming, before the message
row exists. The browser holds a pick made while the answer is still being
written and saves it once the answer ends, and saves a pick still waiting when
the view goes. A save that finds no message yet answers 404 and is tried again;
the server saves under a lock per chat, because the views of one message share
one row. Only `$name` keys with short scalar values are kept, at most 48 a
view; past that the server answers 400 "A view keeps at most 48 picked
values." and the view says so under itself instead of dropping the picks
silently. The values come back as `initialState` after a reload. A view that
fails to draw says "This view could not be drawn. Ask again to redraw it."

## Prompt

- `docs/prompt/openui-lang.md` is generated with lang-core 1.x
  `generateSystemPrompt`, from the same library object the browser renders
  with, with the view tools passed as `tools` (name, description, input and
  output schema) so the model learns their JSON shapes. It carries the
  Intelligent UI library's own prompt options: its examples (a shopping list,
  a trip plan, an Svg bookcase) and its additional rules, put through the
  overrides below, then OpenAlgo's six view examples, one of them a table of
  figures from a cited web page.
- The guide is read through the guide tool when the model draws, for API
  models and engines alike; the system prompt keeps a two-line pointer. The
  chat prompt went from 25,559 to 17,041 characters and the voice prompt from
  26,380 to 17,862. The guide itself is 46,636 characters (pinned at 48,500)
  and is read only before a view is drawn; the library's 59 function
  signatures and its rules are most of it.
- OpenUI's generated guide is post-processed (`buildAgentUiGuide`): the
  Mutation, Forms, Data Workflow, Interactive Filters and Action sections and
  the "default values" and "mock data" rules are replaced with OpenAlgo's own,
  the library's rules about images, photos, links and `@OpenUrl` are cut, and
  the generator fails if any of that text survives (mock data, realistic,
  condensed, Mutation, OpenUrl, a URL, HtmlView, YouTube, Image, Link, photo).
  A page address may stand only inside the `WebSources` example.
- Connectors: the MCP prompt teaches "draw a connector's data with a Query on
  it", and `structuredContent` reaches the model so it can name the fields.

## Cards for data tools

A data tool draws its own card of what it read, on every kind of model, so the
model never has to retype a quote or a book as a table.

| Tool | Card |
|---|---|
| `get_quote` | quote: last price, change chip, day range bar, open, high, low, previous close, bid, ask, volume, open interest |
| `get_quotes` | watchlist: one row per instrument with its change chip, day range bar and an intraday trend line coloured by its return |
| `get_depth` | depth ladder: bids green on the left, asks red on the right, quantity bars, best bid and ask, spread, and the buy and sell imbalance |
| `get_funds` | funds: available cash, collateral, used margin, realised and unrealised P&L |
| `get_positions`, `get_holdings`, `get_orderbook` | the book, with totals |
| `get_history` | the range as the `candles` chart `plot_price_chart` draws |

`services/agent/tools/snapshot_cards.py` emits a `snapshot` frame (spec:
`read`, `args`, `data`, `as_of`, `mode`). The data is the registry read's
answer taken from the tool's own result through the shaping a view's read
uses, so a card and a view of one read cannot differ. The browser's card
(`frontend/src/components/agent/viz/snapshot/`) draws it as read, with a
footer that says when; only the watchlist's trend lines read more, through
`POST /agent/api/view-data`.

- **Once per answer.** A `SnapshotCards` record per turn keeps the reads drawn
  by read and arguments; a second call with the same arguments draws nothing,
  and `get_history` does not chart a range `plot_price_chart` already charted
  in that answer. At most 8 snapshot cards are kept on a message.
- **`display: false`** on each of the eight tools reads the figures only to
  reason with (a price before an order, a check inside a routine) and draws
  nothing.
- **The answer says so.** When a card is on screen the tool's answer ends with
  "The trader already sees these figures in a card above your answer. Do not
  retype them as a markdown table", and the prompt's data cards section says
  the same once.
- **Go live.** The quote, watchlist and depth cards have a Go live button that
  swaps in the realtime card on the same instrument and exchange (for example
  `MCX:CRUDEOIL19DEC26FUT`), from the browser's market data socket.
- **Numbers.** Prices use the instrument's tick decimals, at least two (6,123.00
  on MCX, 83.2525 and 0.1475 on CDS and BCD, four significant digits for a
  coin under one); the change chip signs both the move and the
  percent (-188.00 (-0.25%)); quantities are whole. The spread as a percent of
  mid keeps three decimals below 0.1% and the imbalance one.
- **The watchlist's trend line** reads `history` at 5m with `sessions: 1` over
  the week up to the snapshot's day, so a card opened later draws the session
  it was taken on, and a Monday morning or a day after a holiday still finds a
  traded session.
- **A bare underlying reads its near month.** On MCX, NFO, BFO and CDS a
  name that is not a contract but an underlying (CRUDEOIL, NIFTY) is read as
  its nearest unexpired future (`services/agent/tools/near_month.py`), in
  code and with no extra model step. `get_quote`, `get_quotes`, `get_depth`,
  `get_history`, `plot_price_chart`, `show_instrument` and the indicator
  tools resolve the same way; `watch` does not. The date is India's
  (`option_symbol_service.ist_now`), whatever the machine's zone. On its
  expiry day a contract stays the near month until its own session closes by
  the market timings (`contract_session_window`, so 15:30 for index
  derivatives), and the next contract is read once that close is known to
  have passed. The calendar answers None for a failed read as for a closed
  day, so a window it cannot give keeps the expiring contract, flagged. A
  contract that stops before its exchange (CDS futures on expiry day, some
  MCX agri contracts) rolls at the exchange close, since the master holds no
  per-contract last trading time; its card says "expires today" meanwhile.
  Option chains keep the expiring contract until it is gone. The frame carries `resolved`
  (`from`, `symbol`, `exchange`, `expiry`, `expires_today`), the card's
  heading reads "CRUDEOIL, near month: CRUDEOIL19DEC26FUT", with
  " (expires today)" on its last day before the close (a watchlist row "MCX,
  near month of CRUDEOIL", a chart's header the same as the card), and the
  tool's answer says in one line that it is a future and not a spot price. A
  name that is neither stays an unknown symbol, with the nearest matches.
  When the exchange holds no instruments yet, or the lookup fails, the answer
  says "Master contracts not ready" or that the lookup failed, and how to
  load them, instead of calling the name unknown.
- **At most four charts a turn.** `viz_sink.MAX_TURN_CHARTS` (4) caps the
  charts a turn draws live, and the stored turn keeps the same number. An
  engine turn's bridge session is one turn, and its shared sink is a
  `VizSink` that claims each chart under its lock, so Claude Code and Codex
  are capped the same way when their calls run on several workers. A
  chart past it is not drawn, and its tool answers "The chart for X is left
  out: an answer shows at most 4 charts." Data tool cards, connector
  sign-in cards and `show_data` views are not counted; views have a cap of
  their own (`viz_sink.MAX_TURN_VIEWS`, 4), so the five histories a comparison
  reads leave room for the comparison.
- **Chat apps** have no viz sink, so no card is drawn and the tool's answer
  carries the figures as before.
- **Analyzer.** An account card read in Analyzer mode says so in its header.

## Tables in an answer

A markdown table the model writes is the fallback when no card fits, so it is
drawn to read like one. `AnswerTable` in
`frontend/src/components/agent/AnswerTable.tsx` replaces react-markdown's
table parts in `Message.tsx`, and `frontend/src/lib/agent/answerTable.ts`
reads the table once from the parsed tree:

- A column is a figure column when at least 60% of its written cells are
  figures (3,071.20, -0.40%, ₹ 19,23,456 Cr, 1.38x, (1,250), -2.42 pts;
  blanks such as N/A or - do not count). Figures are right-aligned in tabular
  digits and kept exactly as written: the rupee sign, the grouping and the
  percent are the model's.
- A figure column is a change column when its header names a move (Change,
  Chg, Return, P&L, Gain, Loss, Growth, YoY, CAGR and the like) or a cell is
  written with a plus. A level or an amount set in advance (Stop loss, SL,
  Max loss, Max profit) stays a plain figure column whatever its header says. Its cells take the chart theme's green and red by sign
  (`TONE` in `viz/cards.tsx`, the `RETURN_COLORS` pair); a zero is muted. A
  minus alone does not colour a column: a negative net debt is not a loss.
- Headers use the cards' label style: small, upper case, muted.
- When the columns cannot each have 96 px (`MIN_COLUMN_PX`) and there are
  more than two, the rows stack into blocks: the first cell is the row's
  title and each other cell reads "LABEL value" on its own line. A table
  never scrolls sideways at 400 px. The width is measured with a
  `ResizeObserver`, before the first paint.
- Under the table: its sources, by site (each once, at most five). They are
  the sites linked between the table before it, or the start of the answer,
  and its last row, so two tables from two sites each name their own; when
  none is linked there, every site the answer links to. Then a Copy button (tab-separated, which a spreadsheet
  pastes into columns) and a CSV download (UTF-8 with a byte order mark, so
  Excel shows the rupee sign). In both, a cell a spreadsheet would run as a
  formula (starting with `=` or `@`, or with a `+` or `-` that does not start
  a figure, after any leading spaces, tabs or line breaks) is led by an
  apostrophe so it opens as text; -0.40% and +1,240.50
  are kept as written (`inertCell`).

Links in a cell go through react-markdown's URL filter like any other link,
so a `javascript:` address never becomes a live link.

## Drawing a stored result: show_data

A model that read figures asks for a view of them by name; it never types a
figure into one. The tool (`services/agent/tools/show_data.py`) is offered to
every bot on every surface and model kind (`bots.ALWAYS_OFFERED`).

**Labels.** Every read's `<tool_result>` block is kept for the turn and its
opening tag gains `result="r3-kqd"`: the read's place in the turn, then three
letters drawn for the turn (`services/agent/data_results.py`). The hook that
does it runs outermost, on the API path (`builder.tool_hooks`) and on the
engine bridge (`bridge_tools.run_hooks`), so the label is on what each model
kind is shown, connector and MCP reads included (`call_mcp_tool` is a bridge
tool like any other). A failure, a tool that changes something and show_data's
own answer get none. A turn keeps at most 100 results.

**Choosing.** `show_data(shape, source, options, title)` reads the stored JSON
as a table (`services/agent/data_table.py`) and the view is chosen in code
(`services/agent/data_shapes.py`):

| Shape | View |
|---|---|
| ranking | rank bars, or diverging bars when a figure is below zero |
| change | diverging bars |
| composition | donut, with a segmented bar beside it on the toggle |
| composition_over_time | stacked bars |
| range (before and after, low and high) | dumbbell |
| meter (one value within its range) | meter |
| series (one instrument's close in its own units; two to five indexed to 100) | lines |
| compare (two to four rows of figures) | compare card |
| headline | hero number |
| anything else, or `auto` with no single fit | styled table |

With `auto`, a connector read whose manifest names a `shape` for its tool
(`connector.json`, see the connector guide) is drawn as that shape when its rows
fit it; otherwise, and for every other read, a deterministic detector reads the
columns (kinds, row count, a monotonic time column, shares that add up to 100)
and picks the one shape they plainly fit. Figures a broker sends as text
(`"342.50"`) are figures, except in id, token, code and symbol columns. A time
is an epoch, an ISO date, a broker's order book clock (`17-Dec-2025 10:54:03`)
or a month or quarter (`Mar 2026`); a time column whose figures are shares
adding up to 100 at each time is parts over time. Rows that each name a
different thing (a symbol, a company, an order id) are entries, never points on
a line, so an order book, positions with their expiry and a results calendar
stay tables whatever their times. A record nested in a row is read beside it;
when two nested records share a name, as an option chain's CE and PE sides do,
each is named by its side (CE LTP, PE LTP), and a chain's rows are named by
their strike. A table reads 48 columns (an option chain with its Greeks is 41)
and every column a view names; any more are named under the table, never
dropped silently. A figure's format (percent, count,
money) is read from the whole words of its key, so `pivot_point` is not open
interest and `share_qty` is a count. A percent change is never a share of a
whole. A connector read is read from
the server's own answer, never the page around it, so prose is never drawn. A connector answer whose text is
prose beside its `structuredContent` (the data its `outputSchema` declares)
reaches the model as `{"summary": <text>, "data": <structuredContent>}`, so its
rows are read and drawn like any other; a long answer's page, and a query over
it, send their rows as `{"columns", "rows"}`, which is read as rows too. A result that does not fit the shape
asked for is drawn as the table, with one line saying why. A dumbbell keeps
every row on one axis from zero, so a before and after whose widest gap is
under 3% of that axis (five stocks' day lows and highs at very different
prices) is a table too: its two marks would read as one. `options` name columns (`value`, `values`), a `limit` and a
`sort`, never a figure. The only figures computed are several instruments'
lines indexed to 100 at their first shared date (the card says "Indexed to 100
at" that date, and the Table side keeps the stored prices), the Other slice, a
whole's total and a day's move in percent from a previous close and a price
(shown on the Table side beside them), each from the stored values.

A read that says it left rows out (`truncated`, a `rows_omitted`,
`results_omitted` or `strikes_omitted` count, a connector page of several, a
query that matched more rows than it returned) or holds more rows than the
reader takes (500) is never ranked, totalled or traced: it is shown as a table
whose line says what was left out. Views of several results lead their table
with a Source column; results with different columns are a table each, named
by their result. A chat app gets the view's table as text, grouped the Indian
way, times as dates, with rows of every result. A routine run draws in a chat
of its own, so its report, written into the bot's chat and sent to its
channels, and a check-back's answer sent on carry each view's table in
Markdown after the text (`data_text.tables_drawn`), escaped so a connector's
label cannot become a link. A data tool's card goes the same way as its read's
rows (a depth card as its last price and totals, then a Bids and an Asks
table), its title naming when it was read and, in Analyzer mode, saying so. A
`render_ui` view goes as the `Table` and `Chart` rows its program writes out,
labelled as typed or with the sites it cites; a view that reads its figures
with a Query adds nothing. A frame that cannot be read is left out and logged,
so the turn still reports and sends what waits. A turn sent as text is told,
in a prompt section of its own on every model kind
(`prompts.SENT_AS_TEXT_SECTION`), to write those figures out in its answer;
its opening, the heading of what is sent, stays its own.

**Limits.**

- A label from an earlier turn or another chat names other letters and is
  refused with a sentence: only what this turn read is drawn. Two turns draw
  the same three letters once in 6,859.
- A view or page id is not a source: a saved view stores no data, it queries
  in the browser.
- Figures from web search, the engines' own web search included, are text, not
  a stored result, so `show_data` refuses them and points to `render_ui`,
  which draws them cited with `WebSources` (or labelled "Numbers typed by the
  assistant"). A read whose answer is text is refused the same way. A table in
  the answer may still be styled when its cells come from a stored result.

**Evals.** The `views` suite (hermetic) and `views-live` (each model kind) ask
42 view questions on the fixed market, NSE's connector, a custom server and a
recorded web page, and score the view drawn, its figures against the answer
key, the fallback's reason, the web view's citation and what is never drawn
(`evals/trading/README.md`).

## Chat apps

Telegram and WhatsApp drop charts and views today. Until a later phase renders
a picture on the server, the reply says in one line that a chart or view is in
OpenAlgo's chat. (OpenUI's channels package is Node only.)

## Security

- The view-data route is read-only by construction: a registry, not a proxy.
  No order, money, or settings tool is in it, and connector tools pass the
  same permission and classification checks as the agent's own calls.
  The bot's switches and a connector tool's Allow are checked on every read,
  before a kept answer is served, so switching one off takes effect at once.
  A body with no length or over 16 KB is refused before it is parsed.
- No URL is fetched from a view: no image, embed or HTML component, no
  `@OpenUrl`, and `render_ui` refuses any URL in markup outside `WebSources`
  and any string that holds HTML, a script or data URL, an href or an event
  handler. A `WebSources` page must be one this turn's web steps returned, is
  never fetched, and opens only on the trader's click, with no opener and no
  referrer. In the
  browser a guard (`frontend/src/lib/agent/viewGuard.ts`) strips `href`, `src`,
  `srcset`, `action`, `formaction`, `poster`, `background`, `ping` and `data`
  from whatever the library draws, watches for new ones, and cancels a click on
  a link, so a link Markdown builds from a read's text goes nowhere. It covers
  the panels the library portals outside the view (a Popover's content) as
  well. Market cards are OpenAlgo's own code and are left as they are.
- Everything the model or a read writes is drawn as text: the library renders
  strings as React text, Markdown escapes raw HTML, Math runs KaTeX with
  `trust` off, colours pass the library's CSS guard (no `url(`), Svg shapes
  take no link or event, and a read's answer shaped like a library element
  (`type: "element"`) is drawn as its JSON (`viewData.ts`), because the
  library would otherwise render it as a real component.
- A view never feeds data to the model by itself. `@ToAssistant` only fills
  the box; the trader sends it.
- OpenUI's install telemetry (lang-core postinstall) is turned off with
  `OPENUI_TELEMETRY_DISABLED=1` in CI, the Dockerfile and the install scripts.
  lang-core's runtime telemetry (parses and prompt generation, sent to a
  PostHog host) never runs in a browser and in Node only with
  `OPENUI_RUNTIME_TELEMETRY_ENABLED`; the guide generator sets the disable flag
  anyway. react-lang's devtools widget, which loads a script from a CDN in
  development, is aliased to a stub in the Vite and Vitest configs. Checked
  against react-lang 1.3.0, intelligent-ui-library 0.0.6, react-components
  0.0.6 and lang-core as installed with them.
- Query results are shown, not executed: the renderer has no HTML or script
  path.

## Upgrade notes

- react-lang 1.x: `root` first; a program with no entry statement renders
  nothing; non-built-in `@Name(...)` is null; the prompt must be regenerated
  with lang-core 1.x.
- Intelligent UI library 0.0.6: the root is `Col`; charts measure text on a
  canvas, so tests stub `getContext`; its tokens are not exported, so
  `viewTokens.ts` copies their expressions; its element check looks at `type`
  only, hence the read guard above.
- The `zustand` override moves to react-components; check the peer ranges.

## Tests

- Python: the parser on OpenUI's spec fixtures; `render_ui` refusals (non-empty
  defaults, URL, unknown component, `Mutation`, unknown action); web citations
  (a page this turn returned passes; another page, `javascript:`, `data:`, a
  user name or password, a page not written out, more than 8 are refused); the
  page record from web search, research and fetch, and from the Claude Code
  and Codex streams; the view-data
  route (owner only, registry only, bot switches, connector Allow and read-only
  checks, argument validation, rate limit, cache).
- Frontend: rendering with a mocked `toolProvider`; a picker reruns its query;
  a `$kind` switches the chart type; live fields tick from a mocked socket and
  release on unmount; a market card ticks in place in the library's tokens;
  the Sources line; several views in order and their state after a reload;
  `onAction` routes and Form values; dark, light and analyzer colours with a
  WCAG AA contrast check; no URL, link or script from markup, a read or an
  Svg; cited pages listed by site, title and address, labelled "From the web",
  with no favicon, image or read, opened only through `onAction` with
  `noopener,noreferrer`, and never for a page the view does not cite.
  Colour by return: up, down and flat (flat is up); the first-close fallback
  and its footer; a baseline's `baseValue` is the reference; a live tick that
  crosses the reference recolours the series and the last-price tag with one
  chart; the pair in light, dark and analyzer mode is the chart theme's; a
  `Sparkline` and the `LiveCombo` trend line flip on the same rule.
- Python: `plot_price_chart` measures an intraday chart against the previous
  session's close (read as daily candles ending the day before), a daily chart
  against its first close, and falls back to the first close with a notice
  when the previous close is missing, fails, or falls on the chart's own day.
- Engines: a `render_ui` with a Query, a picker, a live field and a market
  component from Claude Code and Codex reaches the browser as a view with its
  id (`test_agent_flagship_parity.py`). On the API, Claude Code and Codex
  alike, a view cites a page that model's own web step returned, and is
  refused for any other page and for `javascript:`.
- Parity: every view, component and view-data entry is reachable from every
  model kind (API chat, Claude Code, Codex) by the parity test Phase 1 adds; a
  model kind that loses one fails it.
- Budgets: the size test pins the guide, the tool listing per model kind and
  the view-data answer size, with 3 to 7 percent headroom. A view's first paint
  with ten live fields and a Query table of 200 rows is measured on a long chat.

## Foundation rules

- One registry decides what a view may read; the model, the route and the docs
  read it, so a read added in one place cannot be missing in another.
- A view holds no copy of server state: Query results live in the OpenUI store,
  live fields in the socket cache, and a reload rebuilds both from the saved
  view and the registry.
- A failure is a visible state on the card (no data, stale, refused, rate
  limited), never a blank or a guessed number.
- Wording on every card is the trader's: what it shows, where the numbers came
  from, and what a button will do.

## Later

- Server-rendered pictures of charts and views for Telegram and WhatsApp.
- A view saved to a dashboard page of its own.
- A market timings read. There is no agent tool for it yet
  (`services/market_calendar_service.get_timings` exists); it joins the
  registry when one is added.
- A time-series component with reference lines, bands and markers, and table
  search, totals and sparkline columns, once the Intelligent UI library has
  them.
- Releasing a view's live fields while it is scrolled off screen, as the live
  cards do.
