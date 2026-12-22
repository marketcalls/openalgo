/**
 * The dashboard library a view rooted at `Dashboard` is drawn with, and its guide.
 *
 * It is OpenUI's dashboard library as it ships, every component with its own
 * renderer, plus `WebSources` among the Dashboard's own parts. A view picks
 * its library by its root: `root = Col(...)` is drawn with the agent library
 * of `openuiViews.ts`, `root = Dashboard(...)` with this one, so Row, Card and
 * Table mean what the library the view was written for means by them.
 */

import {
  dashboardComponents,
  componentGroups as dashboardGroups,
  additionalRules as dashboardRules,
} from '@openuidev/dashboard-library'
import {
  type ComponentGroup,
  createLibrary,
  type DefinedComponent,
  defineComponent,
  type Library,
} from '@openuidev/react-lang'
import { z } from 'zod/v4'
import {
  rewrittenGuide,
  type ViewRegistry,
  type ViewRenderers,
  viewToolSpecs,
  WEB_SOURCES,
  webSourcesComponent,
} from './openuiViews.ts'

/** The root a dashboard view is written with. */
export const DASHBOARD_ROOT = 'Dashboard'

/** The guide's group for citing the web in a dashboard. */
export const DASHBOARD_WEB_GROUP: ComponentGroup = {
  name: "Web pages (figures from this answer's web search)",
  components: [WEB_SOURCES],
  notes: [
    '- A view never fetches a page. Open the page this turn, then cite the address you opened, exactly as it was; any other URL is refused.',
    '- WebSources goes last in Dashboard([...]), never inside a Card: root = Dashboard([lead, src]).',
    '- Figures you write from those pages are labelled with the page\'s site; without WebSources they are labelled "Numbers typed by the assistant".',
  ],
}

type ChildrenSchema = z.ZodObject<{ children: z.ZodArray<z.ZodUnion<z.ZodType[]>> }>

type AnyComponent = DefinedComponent<any>

function dashboardWithSources(base: AnyComponent, sources: AnyComponent): AnyComponent {
  const parts = (base.props as unknown as ChildrenSchema).shape.children.element.options
  return defineComponent({
    name: base.name,
    props: z.object({ children: z.array(z.union([...parts, sources.ref])) }),
    description: `${base.description} WebSources, last, cites the pages its written figures came from.`,
    component: base.component,
  })
}

/**
 * The dashboard library with `WebSources`.
 *
 * @param render - The renderers; only `render.WebSources` is used, the dashboard
 *   components keep their own.
 * @returns Every dashboard component in the library's order, then `WebSources`,
 *   rooted at `Dashboard`, with no actions.
 */
export function buildDashboardLibrary(render: ViewRenderers): Library {
  const sources = webSourcesComponent(render)
  return createLibrary({
    components: [
      ...dashboardComponents.map((component) =>
        component.name === DASHBOARD_ROOT ? dashboardWithSources(component, sources) : component
      ),
      sources,
    ],
    componentGroups: [...dashboardGroups, DASHBOARD_WEB_GROUP],
    root: DASHBOARD_ROOT,
  })
}

/** The dashboard library's own rules about writing, forms and invented data, rewritten for a view. */
const DASHBOARD_RULE_REWRITES: ReadonlyArray<[RegExp, string]> = [
  [/, FormControl/g, ''],
  [
    /^A dashboard only shows data\. Never write a Mutation, a form or a refresh button\.$/,
    'A dashboard only shows data: nothing in it writes. Never write a form or a refresh button.',
  ],
  [
    /^Without a data tool, write realistic, professional data into the program, and use only/,
    'Figures no read here brings (from a page you opened this turn, the operator, or your own working) are written into the program; for them, use only',
  ],
  [
    /DateRangeFilter and MultiSelectFilter need a data tool/,
    'DateRangeFilter and MultiSelectFilter need a Query',
  ],
  [
    /^With a data tool, load every number with Query\./,
    'Load every figure a read here brings with Query.',
  ],
  [/ and no made-up numbers/, ' and no figures'],
]

/** The dashboard library's rules, rewritten where they teach writing or invented data. */
export function dashboardLibraryRules(): string[] {
  return dashboardRules.map((rule) => {
    let text = rule
    for (const [pattern, replacement] of DASHBOARD_RULE_REWRITES)
      text = text.replace(pattern, replacement)
    return text
  })
}

/** OpenAlgo's rules for a dashboard view, added to the library's own. */
export const DASHBOARD_UI_RULES: readonly string[] = [
  'Never type a price, a candle or anything worked out from them (change, % change, 52-week high or low, VWAP), traded volume, open interest, a Greek, or an account figure (your P&L, funds, holdings, positions): read it with a Query, or draw it with a market component in a root = Col( view. A part whose label, title, subtitle, axis or row names one of them and that holds a written number is refused, a fallback such as q.quote.ltp || 0 too. A $variable holds what the trader picks, never a figure.',
  'Written figures are labelled "Numbers typed by the assistant" unless WebSources, last in Dashboard([...]), cites the page they came from; then the card names its site.',
  'A TimeSeries holds at most 8 series: draw more of one measure as SmallMultiples. PointMap takes no value below zero: use GeoMap or Leaderboard. Part of a whole is never a line: Donut or SegmentedBar for one moment, a TimeSeries stacked "percent" for shares over time.',
  'Money is in rupees: write its format as {type: "currency", currency: "INR"}, or a number with a suffix such as {type: "number", suffix: " cr"} for crores.',
  'No URLs, links or images anywhere but the page addresses in WebSources: a Column never has kind "link".',
]

/** Examples of whole dashboards on OpenAlgo's data and on figures from the web, shown in the guide. */
export const DASHBOARD_EXAMPLES: readonly string[] = [
  `Open positions: headline numbers and a table, every figure read with Query:

root = Dashboard([lead, detail])
pos = Query("positions", {}, {positions: []}, 30)
lead = Section("", [Kpis([Kpi("Open positions", @Count(pos.positions), "number"), Kpi("Total P&L", @Sum(pos.positions.pnl), {type: "currency", currency: "INR"}, null, "up")])])
detail = Section("Detail", [Row([Card("Positions", [Table([Column("Symbol", pos.positions.symbol, "primary"), Column("Quantity", pos.positions.quantity, "number", "number"), Column("P&L", pos.positions.pnl, "delta", {type: "currency", currency: "INR"})])], "full")])])`,
  `Holdings ranked by return, read with Query:

root = Dashboard([lead])
hold = Query("holdings", {}, {holdings: []}, 60)
lead = Section("", [Row([Card("Holdings by return", [Leaderboard(hold.holdings.symbol, hold.holdings.pnlpercent, "percent", null, "up", 10)], "half")])])`,
  `Shareholding from a page you opened this turn, as a donut cited at the address you opened:

root = Dashboard([lead, src])
lead = Section("", [Row([Card("RELIANCE shareholding", [Donut(["Promoters", "FIIs", "DIIs", "Public"], [50.1, 19.2, 19.5, 11.2], "percent")], "half", "Percent of shares, latest quarter")])])
src = WebSources([{url: "https://example.com/reliance-shareholding", title: "Shareholding pattern"}])`,
  `Shares over time from a page you opened this turn, stacked to 100 percent:

root = Dashboard([lead, src])
lead = Section("", [Row([Card("RELIANCE holders by quarter", [TimeSeries(["2026-03", "2026-06", "2026-09"], [Series("Promoters", [50.3, 50.1, 50.1]), Series("Institutions", [38.4, 38.6, 38.7]), Series("Public", [11.3, 11.3, 11.2])], "area", "percent", "percent")], "full", "Percent of shares")])])
src = WebSources([{url: "https://example.com/reliance-shareholding-history", title: "Shareholding history"}])`,
  `Quarterly results the operator gave, as a trend and a table, labelled as typed:

root = Dashboard([lead, detail])
lead = Section("", [Kpis([Kpi("Revenue, Q2 FY27", 64259, {type: "number", suffix: " cr"}, 63437)]), Row([Card("TCS revenue by quarter", [TimeSeries(quarters, [Series("Revenue", revenue)], "bar", {type: "number", suffix: " cr"})], "full", "Rs crore")])])
detail = Section("Detail", [Row([Card("Results", [Table([Column("Quarter", quarters, "primary"), Column("Revenue", revenue, "number", "number"), Column("Margin", [24.1, 24.5, 24.9, 25.2], "number", "percent")])], "full")])])
quarters = ["Q3 FY26", "Q4 FY26", "Q1 FY27", "Q2 FY27"]
revenue = [60583, 62613, 63437, 64259]`,
]

/** What the guide says about data in a dashboard, in place of OpenUI's workflow, forms and mutations. */
const DASHBOARD_DATA_SECTION = `## Data in a dashboard

1. Read with Query on the tools below. Never type their numbers into the view.
2. A Query's default has its result's shape with empty lists and no figures, as Default values for Query results lists it, and the fourth argument is the refresh in seconds: 0 or 5 and more for a server read, 1 for live_quote, live_ltp and live_depth.
3. Pluck a column across rows (pos.positions.pnl), and sum, count or sort it with the built-in functions (@Sum, @Count, @Sort, @Filter) for headline numbers.
4. A connector tool the operator set to Allow is read with Query("mcp:<connector>/<tool>", {args}, {rows: []}), its default shaped like what it returned to you, whose fields it reads.
5. Literal numbers are only for figures no read here brings: a page you opened this turn, the operator, or your own working, such as a company's shareholding or quarterly results. Cite that page in WebSources at the address you opened, last in Dashboard([...]), and the card names it; else it says "Numbers typed by the assistant". Numbers stay raw (5.25, not "5.25%") with a Format.`

/** The generated guide's lines about components a dashboard does not have. */
const DASHBOARD_REWRITES: ReadonlyArray<[RegExp, string]> = [
  [/^- Manual refresh: .*\n/m, ''],
  [/^- Refresh all queries: .*\n?/m, ''],
  [/ \| "link"/g, ''],
  [/ "link" \(a URL, shown without https:\/\/ and opened in a new tab\),/, ''],
]

/**
 * The guide the model reads before drawing a dashboard.
 *
 * @param library - The library, as `buildDashboardLibrary` builds it.
 * @param registry - The view reads, as `services/agent/views.py` exports them.
 * @returns OpenUI's generated guide for the dashboard library and the reads,
 *   with the library's own chooser notes and rules, what a view never has
 *   taken out, and OpenAlgo's data section, rules and examples.
 */
export function buildDashboardUiGuide(library: Library, registry: ViewRegistry): string {
  const generated = library.prompt({
    preamble:
      'openui-lang is the declarative UI language a view is written in. A dashboard is rooted at Dashboard and drawn with the dashboard library: KPIs, trends, comparisons, composition, tables and maps.',
    bindings: true,
    tools: viewToolSpecs(registry),
    toolExamples: [...DASHBOARD_EXAMPLES],
    additionalRules: [...dashboardLibraryRules(), ...DASHBOARD_UI_RULES],
  })
  let guide = rewrittenGuide(generated, registry, [DASHBOARD_DATA_SECTION])
  for (const [pattern, replacement] of DASHBOARD_REWRITES)
    guide = guide.replace(pattern, replacement)
  return guide
}
