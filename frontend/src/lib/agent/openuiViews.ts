/**
 * The OpenUI library a view is drawn with, defined once for the browser and the guide.
 *
 * Everything here is schemas, names and descriptions: the market renderers are
 * passed in (`buildAgentLibrary`), so `scripts/generate-openui-prompt.mjs`
 * can build the same library under Node with stand-in renderers and write the
 * guide the model reads, and the renderer the browser uses cannot differ from
 * it. `openuiLibrary.test.ts` checks the two specs are identical.
 *
 * The base is OpenUI's Intelligent UI library, drawn with its own components,
 * styles and animations. The components that load outside content, render raw
 * HTML or open a URL are removed; OpenAlgo's market components and the
 * `FillOrderTicket` action are added, `@Format` and Table write numbers in
 * Indian grouping, and Chart takes series labels (`viz/AgentChart.tsx`).
 */

import {
  library as intelligentLibrary,
  additionalRules as intelligentRules,
} from '@openuidev/intelligent-ui-library'
import {
  type ComponentGroup,
  type ComponentRenderer,
  createLibrary,
  type DefinedComponent,
  defineAction,
  defineComponent,
  type Library,
  type ToolSpec,
} from '@openuidev/react-lang'
import { z } from 'zod/v4'
import { IndianFormat, indianTable } from './viewFormat.ts'
import { VIEW_ICON_NAMES } from './viewIconNames.ts'

/** Components of the Intelligent UI library a view never has. */
export const REMOVED_COMPONENTS: readonly string[] = ['HtmlView', 'Image', 'YouTube', 'Link']

/** The market components, whose renderers `buildAgentLibrary` takes. */
export const MARKET_COMPONENTS = [
  'Candlestick',
  'Payoff',
  'LiveQuote',
  'LiveDepth',
  'LiveTable',
  'LiveCombo',
] as const

export type MarketComponent = (typeof MARKET_COMPONENTS)[number]

/** The component a view cites web pages with. */
export const WEB_SOURCES = 'WebSources'

/** The trend line a view draws over values it read. */
export const SPARKLINE = 'Sparkline'

/** The library's Chart, which keeps its arguments and takes series labels. */
export const CHART = 'Chart'

/** The renderers `buildAgentLibrary` takes, by component name. */
export type ViewRenderers = Record<
  MarketComponent | typeof WEB_SOURCES | typeof SPARKLINE | typeof CHART,
  ComponentRenderer<any>
>

const nothing: ComponentRenderer<any> = () => null

/** Renderers that draw nothing, for building the library outside a browser. */
export const NO_RENDERERS: ViewRenderers = {
  Candlestick: nothing,
  Payoff: nothing,
  LiveQuote: nothing,
  LiveDepth: nothing,
  LiveTable: nothing,
  LiveCombo: nothing,
  WebSources: nothing,
  Sparkline: nothing,
  Chart: nothing,
}

const instrument = z.object({ symbol: z.string(), exchange: z.string() })
const leg = z.object({
  symbol: z.string(),
  exchange: z.string(),
  action: z.enum(['BUY', 'SELL']).optional(),
  quantity: z.number().optional(),
})

/** Puts an order request in the composer, as the instrument card's Buy and Sell do; never places an order. */
export const FillOrderTicket = defineAction({
  name: 'FillOrderTicket',
  description:
    'Puts an order request in the box the trader types in, for them to read and send. Never places an order. quantity is in units.',
  params: z.object({
    symbol: z.string(),
    exchange: z.string(),
    action: z.enum(['BUY', 'SELL']),
    quantity: z.number(),
  }),
})

/** The library's custom actions, by name. */
export const VIEW_ACTIONS: readonly string[] = [FillOrderTicket.name]

/** The guide's group for the market components. */
export const MARKET_GROUP: ComponentGroup = {
  name: 'Market (OpenAlgo fetches or streams the data)',
  components: [...MARKET_COMPONENTS],
  notes: [
    '- They take symbols, never prices. Live ones tick off the market data feed while the view is on screen.',
    '- Each draws its own card; place it in a Col, a Grid cell or a Card like any other block.',
    '- A Candlestick of type line or area is green when the last price is at or above its reference, red below; candles are coloured bar by bar.',
    '- Draw a price over time with Candlestick, type "line" or "area" for a line; never with Chart.',
  ],
}

/** The guide's group for a trend line over values a view read. */
export const TREND_GROUP: ComponentGroup = {
  name: 'Trend',
  components: [SPARKLINE],
  notes: [
    '- Green when the last value is at or above the reference (default: the first value), red below.',
  ],
}

function sparkline(render: ViewRenderers) {
  return defineComponent({
    name: SPARKLINE,
    props: z.object({
      data: z.array(z.number()),
      reference: z.number().optional(),
      kind: z.enum(['line', 'area']).optional(),
    }),
    description:
      'A small trend line for a Table cell: Sparkline(h.candles.close, h.reference_close) for a history read h; without reference, against its first value. Each row needs its own history Query, so keep a trend table to 10 rows.',
    component: render.Sparkline,
  })
}

/**
 * The library's Chart with a last argument, `labels`, that names its series,
 * drawn by `render.Chart` through the library's own Chart. Its other
 * arguments keep their places, so a view written before reads the same.
 */
function chart(base: DefinedComponent, render: ViewRenderers): DefinedComponent {
  return defineComponent({
    name: CHART,
    props: (base.props as unknown as z.ZodObject).extend({
      labels: z.array(z.string()).optional(),
    }),
    description: `${base.description} labels names the series, in order, in the legend and the hover; without it a field is named in words, e.g. call_oi as Call OI.`,
    component: render.Chart,
  })
}

/** The guide's group for citing the web. */
export const WEB_GROUP: ComponentGroup = {
  name: "Web pages (figures from this answer's web search)",
  components: [WEB_SOURCES],
  notes: [
    '- A view never fetches a page. Open the page this turn, then cite the address you opened, exactly as it was; any other URL is refused.',
    '- Figures you write from those pages are labelled with the page\'s site instead of "typed by the assistant".',
  ],
}

/** The `WebSources` component, drawn by `render.WebSources`, for either library. */
export function webSourcesComponent(render: ViewRenderers) {
  return defineComponent({
    name: WEB_SOURCES,
    props: z.object({
      pages: z.array(z.object({ url: z.string(), title: z.string().optional() })),
    }),
    description:
      "The web pages the figures in this view came from, listed under the view's Sources line by title and site; the trader opens one with a click. At most 8.",
    component: render.WebSources,
  })
}

function marketComponents(render: ViewRenderers) {
  return [
    defineComponent({
      name: 'Candlestick',
      props: z.object({
        symbol: z.string(),
        exchange: z.string(),
        interval: z.string().optional(),
        period: z.enum(['1D', '5D', '1M', '3M', '6M', '1Y']).optional(),
        type: z.enum(['candlestick', 'line', 'area', 'baseline']).optional(),
      }),
      description:
        'Price chart of an instrument, fetched by OpenAlgo. interval e.g. "5m", "15m", "1h", "D" (default D); period: 1D and 5D are the last 1 and 5 trading sessions, the default about the last 100 candles; type default candlestick. A line or area is measured against the previous close intraday, the first close otherwise.',
      component: render.Candlestick,
    }),
    defineComponent({
      name: 'Payoff',
      props: z.object({
        legs: z.union([z.array(leg), z.literal('positions')]),
        underlying: z.string().optional(),
      }),
      description:
        'Payoff at expiry of option legs, priced by OpenAlgo: a list of {symbol, exchange, action, quantity}, or "positions" for the open positions.',
      component: render.Payoff,
    }),
    defineComponent({
      name: 'LiveQuote',
      props: z.object({
        symbol: z.string(),
        exchange: z.string(),
        mode: z.enum(['LTP', 'Quote']).optional(),
      }),
      description: 'One instrument ticking live off the market data feed.',
      component: render.LiveQuote,
    }),
    defineComponent({
      name: 'LiveDepth',
      props: z.object({ symbol: z.string(), exchange: z.string() }),
      description: 'Live five-level market depth of one instrument.',
      component: render.LiveDepth,
    }),
    defineComponent({
      name: 'LiveTable',
      props: z.object({
        instruments: z.array(instrument),
        mode: z.enum(['LTP', 'Quote']).optional(),
      }),
      description: 'Several instruments ticking live, one row each (at most 12).',
      component: render.LiveTable,
    }),
    defineComponent({
      name: 'LiveCombo',
      props: z.object({
        legs: z.union([z.string(), z.array(leg)]),
        formula: z.enum(['straddle', 'strangle', 'iron_fly', 'iron_condor', 'custom']).optional(),
        expiry: z.string().optional(),
        exchange: z.string().optional(),
      }),
      description:
        'A combination\'s premium ticking live: an underlying such as "NIFTY" with a formula (default straddle, nearest expiry, ATM), or a list of legs.',
      component: render.LiveCombo,
    }),
  ]
}

/**
 * The library a view is drawn with.
 *
 * @param render - The renderers of the market components.
 * @returns The Intelligent UI library without its URL and HTML components,
 *   with the market components and `FillOrderTicket`, rooted at `Col`.
 */
export function buildAgentLibrary(render: ViewRenderers): Library {
  const trimmed = intelligentLibrary.extend({ components: { remove: [...REMOVED_COMPONENTS] } })
  return createLibrary({
    components: [
      ...Object.values(trimmed.components).map((component) => {
        if (component.name === 'Table') return indianTable(component)
        return component.name === CHART ? chart(component, render) : component
      }),
      ...marketComponents(render),
      sparkline(render),
      webSourcesComponent(render),
    ],
    componentGroups: [...(trimmed.componentGroups ?? []), MARKET_GROUP, TREND_GROUP, WEB_GROUP],
    functions: Object.values(trimmed.functions ?? {}).map((fn) =>
      fn.name === IndianFormat.name ? IndianFormat : fn
    ),
    root: trimmed.root,
    actions: [FillOrderTicket],
  })
}

/**
 * A view tool as the guide lists it: what `Query` may read.
 *
 * `served` is `server` for a read the route answers, `browser` for a live
 * field, `component` for a market component's card (not listed for Query).
 */
export interface ViewToolEntry {
  name: string
  label: string
  description: string
  served: 'server' | 'browser' | 'component'
  subject: string[]
  inputSchema: Record<string, unknown>
  outputSchema?: Record<string, unknown>
}

/** The registry `services/agent/views.py` exports. */
export interface ViewRegistry {
  views: ViewToolEntry[]
  minRefreshSeconds: number
  connectorPrefix: string
}

/**
 * The reads a Query may name, as prompt tools.
 *
 * @param registry - The exported registry.
 * @returns One tool per server read and live field.
 */
export function viewToolSpecs(registry: ViewRegistry): ToolSpec[] {
  return registry.views
    .filter((view) => view.served !== 'component')
    .map((view) => ({
      name: view.name,
      description:
        view.served === 'browser'
          ? `${view.description} Live from the browser; Query it with refresh 1.`
          : view.description,
      inputSchema: view.inputSchema,
      outputSchema: view.outputSchema ?? { type: 'object' },
      annotations: { readOnlyHint: true },
    }))
}

/** The rules a view is written by, added to the Intelligent UI library's own. */
export const AGENT_UI_RULES: readonly string[] = [
  'A figure a Query can read is bound with Query, never copied into the view, and prices come from a market component. Literal numbers are only for figures from a page you opened this turn, the operator, or your own working. Never type a price, a candle or anything worked out from them (change, % change, 52-week high or low, VWAP), traded volume, open interest, a Greek, or an account figure (your P&L, funds, holdings, positions): read it with a Query or draw it with a market component.',
  "A Query's default has its result's shape with empty lists and no figures, as Default values for Query results lists it: {positions: []} for positions. The card shows defaults as if they were read, so a default holding a number or text is a typed figure in disguise and is refused.",
  'No URLs, links or images anywhere but the page addresses in WebSources. Title a card with literal figures for what it is, e.g. "Example allocation".',
]

/** The library's own rules about components a view does not have, rewritten or left out. */
const RULE_REWRITES: ReadonlyArray<[RegExp, string]> = [
  [/^Use Image only\b.*$/s, ''],
  [/^A photo beside text is a media row\b.*$/s, ''],
  [/ For example: c = Card\(.*$/s, ''],
  [/ and the same Image aspect ratio/g, ''],
  [/; HtmlView only for a game or animation that needs a loop/g, ''],
  [/ A photo shows what a thing looks like;[^.]*\./g, ''],
]

/** The Intelligent UI library's rules, without the ones about images, pages and HTML. */
export function libraryRules(): string[] {
  const out: string[] = []
  for (const rule of intelligentRules) {
    let text = rule
    for (const [pattern, replacement] of RULE_REWRITES) text = text.replace(pattern, replacement)
    if (text.trim()) out.push(text)
  }
  return out
}

/** Examples of whole views on OpenAlgo's data, shown in the guide. */
export const VIEW_EXAMPLES: readonly string[] = [
  `Candles with a timeframe picker and a live quote:

root = Col([title, tfs, candles, quote])
$tf = "15m"
title = Title("RELIANCE", "lg")
tfs = SegmentedControl($tf, [{value: "5m", label: "5 min"}, {value: "15m", label: "15 min"}, {value: "D", label: "Daily"}])
candles = Candlestick("RELIANCE", "NSE", $tf)
quote = LiveQuote("RELIANCE", "NSE")`,
  `A price over time, with pickers for the period and the chart type:

root = Col([title, Row([range, kind], 3, "end"), chart])
$period = "3M"
$kind = "line"
title = Title("NIFTY", "lg")
range = SegmentedControl($period, ["1D", "5D", "1M", "3M", "1Y"])
kind = SegmentedControl($kind, ["line", "area", "candlestick"])
chart = Candlestick("NIFTY", "NSE_INDEX", "D", $period, $kind)`,
  `A trend table: one history read per row, each line against its reference:

root = Col([Title("Banks today", "lg"), table])
a = Query("history", {symbol: "HDFCBANK", exchange: "NSE", interval: "5m", sessions: 1}, {candles: []})
b = Query("history", {symbol: "ICICIBANK", exchange: "NSE", interval: "5m", sessions: 1}, {candles: []})
table = Table(["Symbol", "Today"], [["HDFCBANK", Sparkline(a.candles.close, a.reference_close)], ["ICICIBANK", Sparkline(b.candles.close, b.reference_close)]])`,
  `Open positions with a total and a table:

root = Col([title, total, Card([table])])
pos = Query("positions", {}, {positions: []}, 30)
title = Title("Open positions", "lg")
total = Card([Caption("Total P&L"), Title(@Format(@Sum(pos.positions.pnl), "number", 2), "2xl", @Sum(pos.positions.pnl) < 0 ? "danger" : "success")], "soft")
table = Table(["Symbol", "Qty", "P&L"], @Each(pos.positions, "p", [p.symbol, p.quantity, p.pnl]))`,
  `A live straddle, its chain behind a switch, and a button that fills an order request:

root = Col([title, pick, body, buy])
$part = "live"
title = Title("NIFTY straddle", "lg")
pick = SegmentedControl($part, [{value: "live", label: "Live"}, {value: "chain", label: "Chain"}])
body = $part == "live" ? LiveCombo("NIFTY", "straddle") : chainTable
chain = Query("option_chain", {underlying: "NIFTY", exchange: "NSE_INDEX", expiry_date: "30-DEC-26", strike_count: 5}, {chain: []})
chainTable = Table(["Strike", "Call OI", "Put OI"], @Each(chain.chain, "r", [r.strike, r.ce.oi, r.pe.oi]))
call = Query("symbol_search", {query: "NIFTY30DEC2624000CE", exchange: "NFO"}, {matches: []})
buy = Button("Buy 1 lot of the call", @FillOrderTicket("NIFTY30DEC2624000CE", "NFO", "BUY", call.matches[0].lotsize), "outline")`,
  `A connector tool set to Allow, charted and listed from the same read:

root = Col([Title("Top gainers", "lg"), Caption("From the screener connector"), chart, table])
g = Query("mcp:screener/top_gainers", {}, {rows: []})
chart = Chart("bar", g.rows, "symbol", ["change"])
table = Table(["Symbol", "Change %"], @Each(g.rows, "r", [r.symbol, r.change]))`,
  `Shareholding from a page you opened this turn, as a donut cited at the address you opened:

root = Col([Title("RELIANCE shareholding", "lg"), Caption("Percent of shares, latest quarter"), chart, src])
chart = Chart("donut", [{holder: "Promoters", pct: 50.1}, {holder: "FIIs", pct: 19.2}, {holder: "DIIs", pct: 19.5}, {holder: "Public", pct: 11.2}], "holder", ["pct"], "percent")
src = WebSources([{url: "https://example.com/reliance-shareholding", title: "Shareholding pattern"}])`,
  `Figures from a page you opened this turn, raw numbers shown with @Format:

root = Col([Title("RBI policy decision", "lg"), table, src])
table = Table(["Rate", "Now", "Before"], [["Repo", @Format(5.25, "percent"), @Format(5.5, "percent")], ["CRR", @Format(3, "percent"), @Format(3, "percent")]])
src = WebSources([{url: "https://example.com/rbi-policy", title: "Monetary policy statement"}])`,
]

/** What the guide says about actions, in place of OpenUI's own section. */
const ACTION_SECTION = `## Action - Button Behavior

Button, IconButton and Pressable run one @step, or Action([@steps...]) for several, in order. Nothing in a view places an order, opens a page or writes anything.

- @ToAssistant(message) - Puts the message in the operator's box, with any Form values, for them to send.
- @FillOrderTicket(symbol, exchange, action, quantity) - Puts an order request in the operator's box, for them to read and send. It never places an order. quantity is in units: for a lot, read the instrument's lotsize with symbol_search; never assume one.
- @Set($variable, value), @Reset($variable) - Change or restore a $variable.
- @Run(query) - Read a Query again.`

/** What the guide says about pickers, in place of OpenUI's form-based section. */
const PICKER_SECTION = `## Pickers

1. Declare a $variable with a default: \`$tf = "15m"\`
2. Bind it to an input: \`SegmentedControl($tf, [{value: "5m", label: "5 min"}, {value: "15m", label: "15 min"}])\` or \`Select($tf, ["5m", "15m", "1h"], "Candle size")\`
3. Pass it to a Query or a market component: \`Query("history", {symbol: "INFY", exchange: "NSE", interval: $tf}, {candles: []})\` or \`Candlestick("INFY", "NSE", $tf)\`

If a picker is shown, every Query and component it is about reads its $variable, and the view reloads with no new answer from you.`

/** What the guide says about data, in place of OpenUI's workflow. */
const DATA_SECTION = `## Data in a view

1. Read with Query on the tools below, or draw with a market component. Never type their numbers into the view.
2. A Query's default has its result's shape with empty lists and no figures, as Default values for Query results lists it, and the fourth argument is the refresh in seconds: 0 or 5 and more for a server read, 1 for live_quote, live_ltp and live_depth.
3. Derive figures with the @functions (@Sum, @Format, @Each, @Filter, @Top, @Change) on Query results, and chart rows with Chart(type, q.rows, "x", ["y"]). A price over time is a Candlestick, never a Chart.
4. A connector tool the operator set to Allow is read with Query("mcp:<connector>/<tool>", {args}, {rows: []}), its default shaped like what it returned to you, whose fields it reads.
5. A figure a read here can bring is bound with Query, never copied. Literal numbers are only for figures from a page you opened this turn, the operator, or your own working, such as a company's shareholding or other fundamentals from the web: cite that page in WebSources at the address you opened and the card names it, else it says "Numbers typed by the assistant". Numbers stay raw (5.25, not "5.25%"): show them with @Format, or a Chart's format.`

/** Sections of OpenUI's generated guide a view does not use, by heading. */
const DROPPED_SECTIONS = /^## (Mutation|Forms|Data Workflow|Interactive Filters|Action|Hoisting)\b/

/** Text that must not survive into the guide. */
export const FORBIDDEN_GUIDE_TEXT =
  /mock data|realistic|plausible|condensed|Mutation|OpenUrl|open_url|https?:\/\/|FormControl|HtmlView|YouTube|\bImage\(|\bLink\(|\bphotos?\b/i

/** The guide's lines that teach something a view refuses; a page address may stand only in a WebSources call. */
export function forbiddenGuideLines(guide: string): string[] {
  return guide.split('\n').filter((line) => {
    const checked = line.includes(`${WEB_SOURCES}(`)
      ? line.replace(/"https?:\/\/[^"]*"/g, '""')
      : line
    return FORBIDDEN_GUIDE_TEXT.test(checked) || /\bundefined\(/.test(line)
  })
}

function sections(text: string): string[] {
  const out: string[] = []
  let current: string[] = []
  for (const line of text.split('\n')) {
    if (line.startsWith('## ') && current.length > 0) {
      out.push(current.join('\n'))
      current = []
    }
    current.push(line)
  }
  if (current.length > 0) out.push(current.join('\n'))
  return out
}

/**
 * A read's default: its result's shape with every list empty and every figure
 * left out, so a pluck such as `pos.positions.pnl` reads `[]` before the first
 * answer and the card never shows a number nobody read.
 */
function emptyShape(schema: unknown): string | null {
  if (!schema || typeof schema !== 'object') return null
  const node = schema as { type?: unknown; properties?: Record<string, unknown> }
  if (node.type === 'array') return '[]'
  if (node.type !== 'object' || !node.properties) return null
  const entries = Object.entries(node.properties).flatMap(([key, value]) => {
    const inner = emptyShape(value)
    return inner === null ? [] : [`${key}: ${inner}`]
  })
  return entries.length > 0 ? `{${entries.join(', ')}}` : null
}

/** The guide's own list of each read's default, in place of OpenUI's, which writes 0 and "". */
export function queryDefaultsSection(registry: ViewRegistry): string {
  return [
    '### Default values for Query results',
    '',
    "Pass each read's default as the third argument of its Query: the result's shape with empty lists and no figures. Never put a number or text in a default.",
    ...viewToolSpecs(registry).map(
      (tool) => `- ${tool.name}: ${emptyShape(tool.outputSchema) ?? '{}'}`
    ),
  ].join('\n')
}

function withOurDefaults(section: string, defaults: string): string {
  const out: string[] = []
  let skipping = false
  for (const line of section.split('\n')) {
    if (line.startsWith('### Default values')) {
      skipping = true
      out.push(defaults)
      continue
    }
    if (skipping && (line.startsWith('CRITICAL') || line.startsWith('## '))) skipping = false
    if (skipping || line.startsWith('CRITICAL: Use ONLY the tools')) continue
    out.push(line)
  }
  return out.join('\n')
}

const REWRITES: ReadonlyArray<[RegExp, string]> = [
  [
    /Use these with Query\(\) for read operations or Mutation\(\) for write operations\..*$/m,
    'Read these with Query(). Use ONLY these, or mcp:<connector>/<tool> for a connector tool set to Allow.',
  ],
  [/\{defaultField: 0, defaultData: \[\]\}/g, '{}'],
  [
    /- Third arg: default data \(rendered immediately before fetch resolves\)/,
    "- Third arg: defaults, the result's shape with empty lists and no figures: see Default values for Query results",
  ],
  [
    /- Fourth arg \(optional\): refresh interval in seconds.*$/m,
    '- Fourth arg (optional): refresh in seconds: 0, or 5 and more; 1 for live_quote, live_ltp and live_depth',
  ],
  [/Execute a Mutation or re-fetch a Query/g, 'Re-fetch a Query'],
  [/ \| Mutation/g, ''],
  [/, forms for input/g, ''],
  [/\(e\.g\. 30 for auto-refresh every 30s\)/g, ''],
  [/, @OpenUrl/g, ''],
  [
    /Lucide icon by name, e\.g\. "map-pin"\./,
    `Icon by name, one of: ${VIEW_ICON_NAMES.join(', ')}. Any other name draws a dot.`,
  ],
  [/; prefer references for better streaming/g, ''],
  [/ \(for optimal streaming\)/g, ''],
  [/\]\), "secondary"\)/g, ']), "outline")'],
  [/ \u2014 defaults resolve immediately so components render with data/g, ''],
  [/, `code` and \[links\]\([^)]*\)/g, ' and `code`'],
  [/: photos, cards, options, days/g, ': cards, options, days'],
  [
    /Fetch data from available tools\. Returns defaults instantly, swaps in real data when it arrives\./,
    'Reads data from the tools below when the view shows, and again when a $variable in its arguments changes.',
  ],
]

/**
 * The guide the model reads before drawing a view.
 *
 * @param library - The library, as `buildAgentLibrary` builds it.
 * @param registry - The view reads, as `services/agent/views.py` exports them.
 * @returns OpenUI's generated guide for the library and the reads, with the
 *   Intelligent UI library's own rules, what a view never has taken out, and
 *   OpenAlgo's own sections and examples in its place.
 */
export function buildAgentUiGuide(library: Library, registry: ViewRegistry): string {
  const generated = library.prompt({
    preamble: 'openui-lang is the declarative UI language a view is written in.',
    bindings: true,
    tools: viewToolSpecs(registry),
    toolExamples: [...VIEW_EXAMPLES],
    additionalRules: [...libraryRules(), ...AGENT_UI_RULES],
  })
  return rewrittenGuide(generated, registry, [ACTION_SECTION, PICKER_SECTION, DATA_SECTION])
}

/**
 * OpenUI's generated guide with the sections a view does not use taken out,
 * `inPlaceOfActions` where its Action section was, and OpenAlgo's defaults.
 */
export function rewrittenGuide(
  generated: string,
  registry: ViewRegistry,
  inPlaceOfActions: readonly string[]
): string {
  const defaults = queryDefaultsSection(registry)
  const parts = sections(generated)
  const dropped = parts.filter((section) => DROPPED_SECTIONS.test(section))
  const anchor = dropped.find((section) => section.startsWith('## Action')) ?? dropped[0]
  const kept: string[] = []
  for (const section of parts) {
    if (DROPPED_SECTIONS.test(section)) {
      if (section === anchor) kept.push(...inPlaceOfActions)
      continue
    }
    kept.push(withOurDefaults(section, defaults).trimEnd())
  }
  let guide = kept.join('\n\n')
  for (const [pattern, replacement] of REWRITES) guide = guide.replace(pattern, replacement)
  return guide
}

/** The names `render_ui` checks a program against, as `docs/prompt/openui-components.json` holds them. */
export function libraryNames(library: Library): {
  root: string
  components: string[]
  actions: string[]
  functions: string[]
} {
  return {
    root: library.root ?? 'Col',
    components: Object.keys(library.components).sort(),
    actions: Object.keys(library.actions ?? {}).sort(),
    functions: Object.keys(library.functions ?? {}).sort(),
  }
}
