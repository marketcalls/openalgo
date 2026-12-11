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
root = Card([header, tfs, chart, legs])
header = CardHeader("NIFTY ATM straddle")
$tf = "5m"
tfs = Select("tf", [SelectItem("1m", "1 min"), SelectItem("5m", "5 min")], null, null, $tf)
prem = Query("combined_premium", {underlying: "NIFTY", expiry: "15-DEC-26", interval: $tf}, {})
chart = LineChart(prem.rows.time, [Series("Straddle", prem.rows.value)])
legs = LiveTable([{symbol: prem.ce, exchange: "NFO"}, {symbol: prem.pe, exchange: "NFO"}], "quote")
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

Follows from the above:

- Upgrade OpenUI to react-lang 1.3, react-ui 0.20 and react-headless 0.20 (all
  three together; react-ui 0.18 and later need react-lang 1.x).

## Components

The library is OpenUI's chat library cut to what a trading answer needs, plus
pieces of OpenUI's dashboard library, plus OpenAlgo's own market components.

| Group | Components | Notes |
|---|---|---|
| Layout and text | Card, CardHeader, TextContent, MarkDownRenderer, Callout, TextCallout, Separator, Tabs, SectionBlock and SectionItem, ListBlock and ListItem, TagBlock and Tag | as today, plus Tabs |
| Charts | LineChart, AreaChart, BarChart, HorizontalBarChart, PieChart, ScatterChart, with Series and Slice | D3 in react-ui 0.17 and later: hover tooltips, click a legend entry to hide a series |
| Dashboard | TimeSeries (reference lines, markers, low and high bands, step curve), Table and Column (header sort, pagination, search, totals; sparkline, delta, bar and badge columns), Stat | from OpenUI's dashboard library |
| Inputs | Select and SelectItem, PeriodPicker, segmented choice | only to set `$variables`; nothing submits |
| Market (OpenAlgo) | Candlestick(symbol, exchange, interval, period), Payoff(legs or "positions"), LiveQuote(symbol, exchange, mode), LiveDepth(symbol, exchange), LiveTable(instruments, mode), LiveCombo(legs, formula) | fetch or stream their own data; take symbols, never prices |

Left out on purpose: every image component and `HtmlView` (a rendered image or
script is a fetch to a URL the model chose); `Mutation` (nothing in a view
writes); `@OpenUrl` (refused by the tool already); forms that submit.

Market components reuse what exists: Candlestick is `CandleViz` on
openalgo-charts, Payoff is `PayoffChart`, the live ones are the live cards'
`useMarketData` on the shared `MarketDataManager` socket, under the same
`MAX_LIVE_CARDS` budget.

## Data: the view-data route

`toolProvider` is a function map. Each function posts to one new route:

```
POST /agent/api/view-data
{ "message_id": 812, "tool": "quotes", "args": {"symbol": "NIFTY", "exchange": "NSE_INDEX"} }
-> 200 { "data": { ... JSON ... } }
-> 4xx { "error": "..." }   (the view shows it in place)
```

- **Who:** the signed-in owner of the conversation the message belongs to,
  with the session and CSRF checks every agent route uses.
- **What:** a fixed registry of read-only view tools, each a small function
  returning JSON (not the model-wrapped text the agent tools return):
  quotes, multi-quotes, depth, history (candles), intervals, expiries, option
  chain, option Greeks, combined premium, OI by strike, positions, holdings,
  order book, trade book, funds, symbol search, market timings. The bot's tool
  switches apply as they are now: a bot with account tools off gets no
  positions in its views.
- **Connectors:** `mcp:<connector>/<tool>` runs through the same permission
  check `call_mcp_tool` uses and is allowed only when the tool is set to Allow,
  is read-only, and is not classified as trading or money. The result is the
  tool's `structuredContent`, else its text parsed as JSON, else the text.
  Repeat calls hit the existing per-connector result cache, so a view that
  re-reads what the bot just fetched costs no second call.
- **Arguments:** validated on the server with the same models the agent tools
  use. A view's arguments come from the model through the browser and are
  never trusted.
- **Limits:** a per-user rate limit and a short result cache per (tool, args),
  so ten views on screen do not run a broker past its API limits.

## Live data

Two ways, both on the one market data socket:

1. **Live components** (LiveQuote, LiveDepth, LiveTable, LiveCombo): tick by
   tick, exactly as today's live cards.
2. **Live fields in queries:** the `toolProvider` serves `live_quote`,
   `live_depth` and `live_ltp` from the browser's socket cache with no network
   call, and a query on them reruns every second, so any chart, table or
   `@Sum` bound to them updates live. Subscriptions are released when the view
   scrolls off screen or unmounts.

## Where every number came from

OpenUI 1.x reports, for every component prop, the queries and `$variables` it
reads (`dataSources` in lang-core, `useDataSources` in react-lang).

- Each card gets a small **Sources** line: "Data: Quotes NIFTY; Screener
  (connector) top_gainers". A chart or table with literal numbers says
  "Numbers typed by the assistant".
- **Query defaults must be empty** (`[]`, `{}`, `null`). OpenUI shows defaults
  until the first result and keeps them when a fetch fails, so a non-empty
  default is a typed number in disguise. `render_ui` refuses it.
- **Market components take no numbers.** Prices, candles, OI and Greeks reach a
  view only through a market component or a query.
- OpenUI's built-in prompt rules "use realistic mock data" and "put real data
  in condensed Query defaults" are overridden in `additionalRules`.

`render_ui` checks the markup on the server so a refusal reaches the model as a
tool error it can fix in one retry, not as a blank card. There is no OpenUI
parser for Python, so a small one in `services/agent/openui_lang.py` covers
what the checks need (statements, calls, literals, member access), tested for
parity on OpenUI's own spec fixtures (`spec/fixtures/1.0`). The browser runs
the same checks through lang-core as a second line.

## Actions

The renderer's `onAction` handles:

- `@ToAssistant("...")`: puts the text in the box the trader types in; the
  trader sends it.
- `FillOrderTicket(symbol, exchange, action, quantity)`: fills the order form
  the instrument card's Buy and Sell use. It never places an order; orders go
  through the agent's tools and their approval cards.
- `@Set`, `@Reset` and `@Run` on queries: local, no server writes.

Anything else is refused and logged.

## Several views in one answer

Today every `render_ui` delta of a turn joins one block, stored once at the
end. Each call becomes its own block, stored in order with the charts
(`blueprints/agent.py` `_TurnRecorder`, `useAgentStream.ts`, `hydrate.ts`), and
each view's `$variables` are saved on the message through `onStateUpdate`, so a
picked timeframe survives a reload.

## Prompt

- `docs/prompt/openui-lang.md` is generated with lang-core 1.x
  `generateSystemPrompt`, from the same library object the browser renders
  with, with the view tools passed as `tools` (name, description, input and
  output schema) so the model learns their JSON shapes.
- The guide is read through the guide tool when the model draws, for API
  models and engines alike; the system prompt keeps a two-line pointer. This
  frees about 8,800 characters of every chat request.
- Connectors: the MCP prompt teaches "draw a connector's data with a Query on
  it", and `structuredContent` reaches the model so it can name the fields.

## Chat apps

Telegram and WhatsApp drop charts and views today. Until a later phase renders
a picture on the server, the reply says in one line that a chart or view is in
OpenAlgo's chat. (OpenUI's channels package is Node only.)

## Security

- The view-data route is read-only by construction: a registry, not a proxy.
  No order, money, or settings tool is in it, and connector tools pass the
  same permission and classification checks as the agent's own calls.
- No URL leaves the browser from a view: no image or script component, no
  `@OpenUrl`, and `render_ui` refuses any URL in markup.
- A view never feeds data to the model by itself. `@ToAssistant` only fills
  the box; the trader sends it.
- OpenUI's install telemetry (lang-core postinstall) is turned off with
  `OPENUI_TELEMETRY_DISABLED=1` in CI and the install scripts.
- Query results are shown, not executed: the renderer has no HTML or script
  path.

## Upgrade notes

- react-lang 1.x: `root` first; a program with no entry statement renders
  nothing; non-built-in `@Name(...)` is null; the prompt must be regenerated
  with lang-core 1.x.
- react-ui 0.17: charts move from Recharts to D3; `theme` is gone and some
  chart props are renamed. 0.20.3: series values may be null (gaps).
- The `zustand` override stays; check the peer ranges.

## Tests

- Python: the parser on OpenUI's spec fixtures; `render_ui` refusals (non-empty
  defaults, URL, unknown component, `Mutation`, unknown action); the view-data
  route (owner only, registry only, bot switches, connector Allow and read-only
  checks, argument validation, rate limit, cache).
- Frontend: rendering with a mocked `toolProvider`; a picker reruns its query;
  live fields tick from a mocked socket and release on unmount; the Sources
  line; several views in order and their state after a reload; `onAction`
  routes.
- Engines: a `render_ui` with a Query from Claude Code reaches the browser and
  fetches.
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
