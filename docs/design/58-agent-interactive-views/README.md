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
OpenAlgo's own figures, pickers and market components
(`frontend/src/lib/agent/openuiViews.ts`).

| Group | Components | Notes |
|---|---|---|
| Layout and text | Card, CardHeader, TextContent, MarkDownRenderer, Callout, TextCallout, Separator, Tabs, SectionBlock and SectionItem, ListBlock and ListItem, TagBlock and Tag | as today, plus Tabs |
| Charts | LineChart, AreaChart, BarChart, HorizontalBarChart, PieChart, ScatterChart, with Series and Slice | D3 in react-ui 0.17 and later: hover tooltips, click a legend entry to hide a series |
| Figures and tables | Stat(label, value, change, unit), Table(columns, pageSize) with Col | built on react-ui: header sort, pagination, cells drawn as text |
| Pickers | Select and SelectItem, Segmented | only set `$variables`; nothing submits |
| Market (OpenAlgo) | Candlestick(symbol, exchange, interval, period), Payoff(legs or "positions"), LiveQuote(symbol, exchange, mode), LiveDepth(symbol, exchange), LiveTable(instruments, mode), LiveCombo(legs, formula) | fetch or stream their own data; take symbols, never prices |

Left out on purpose: every image component and `HtmlView` (a rendered image or
script is a fetch to a URL the model chose); `Mutation` (nothing in a view
writes); `@OpenUrl` (refused by the tool already); forms that submit.

OpenUI's dashboard library is not used: it brings Recharts 3 next to react-ui's
D3 charts, and a second theme system. Stat and the sortable Table are built on
react-ui instead. A time series is a react-ui `LineChart` over a `history`
Query, with a `Select` picker whose `$variable` is in the Query's arguments, so
picking a candle size reruns the read with no new answer from the model (the
guide's examples show it, and `OpenUiViz.test.tsx` pins it).

Market components reuse what exists. Each sends its symbols to the view-data
route, which runs the agent's own card tool (`plot_price_chart`,
`plot_payoff`, `stream_quotes`, `stream_combo`) and returns the card's spec;
the browser draws it with the same card a chat answer uses (`CandleViz`,
`PayoffCard`, `LiveQuotesCard`, `LiveComboCard`). The live ones tick on the
shared `MarketDataManager` socket under the same `MAX_LIVE_CARDS` budget.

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
   live; it lets go of one no Query has read for 30 seconds (a picker moved off
   it), and of all of them when it unmounts. A field with no tick yet shows no figure, and after ten seconds
   says the feed may be off or the market closed.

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
row exists; a save that finds no message yet answers 404 and the browser saves
again on the next change. Only `$name` keys with short scalar values are kept,
and the values come back as `initialState` after a reload.

## Prompt

- `docs/prompt/openui-lang.md` is generated with lang-core 1.x
  `generateSystemPrompt`, from the same library object the browser renders
  with, with the view tools passed as `tools` (name, description, input and
  output schema) so the model learns their JSON shapes.
- The guide is read through the guide tool when the model draws, for API
  models and engines alike; the system prompt keeps a two-line pointer. The
  chat prompt went from 25,559 to 17,041 characters and the voice prompt from
  26,380 to 17,862. The guide itself is about 22,000 characters and is read
  only before a view is drawn.
- OpenUI's generated guide is post-processed (`buildAgentUiGuide`): the
  Mutation, Forms, Data Workflow, Interactive Filters and Action sections and
  the "default values" and "mock data" rules are replaced with OpenAlgo's own,
  and the generator fails if any of that text survives.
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
  The bot's switches and a connector tool's Allow are checked on every read,
  before a kept answer is served, so switching one off takes effect at once.
  A body with no length or over 16 KB is refused before it is parsed.
- No URL leaves the browser from a view: no image or script component, no
  `@OpenUrl`, and `render_ui` refuses any URL in markup.
- A view never feeds data to the model by itself. `@ToAssistant` only fills
  the box; the trader sends it.
- OpenUI's install telemetry (lang-core postinstall) is turned off with
  `OPENUI_TELEMETRY_DISABLED=1` in CI, the Dockerfile and the install scripts.
  lang-core's runtime telemetry (parses and prompt generation, sent to a
  PostHog host) never runs in a browser and in Node only with
  `OPENUI_RUNTIME_TELEMETRY_ENABLED`; the guide generator sets the disable flag
  anyway. react-lang's devtools widget, which loads a script from a CDN in
  development, is aliased to a stub in the Vite and Vitest configs. Checked
  against react-lang 1.3.0, react-ui 0.20.3, react-headless 0.20.3 and
  lang-core as installed with them.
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
- Engines: a `render_ui` with a Query, a picker, a live field and a market
  component from Claude Code and Codex reaches the browser as a view with its
  id (`test_agent_flagship_parity.py`).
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
  search, totals and sparkline columns, once react-ui has them or OpenUI's
  dashboard library moves to react-ui's charts.
- Releasing a view's live fields while it is scrolled off screen, as the live
  cards do.
