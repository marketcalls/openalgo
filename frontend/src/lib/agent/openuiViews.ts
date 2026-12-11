/**
 * The OpenUI library a view is drawn with, defined once for the browser and the guide.
 *
 * Everything here is schemas, names and descriptions: the React renderers are
 * passed in (`buildAgentLibrary`), so `scripts/generate-openui-prompt.mjs`
 * can build the same library under Node with stand-in renderers and write the
 * guide the model reads, and the renderer the browser uses cannot differ from
 * it. `openuiLibrary.test.ts` checks the two specs are identical.
 *
 * The base is OpenUI's chat library with every component that fetches a URL,
 * submits a form or invites invented data removed, and these replaced:
 * `Card` (no linked sources; a Sources line instead), `TextContent`,
 * `MarkDownRenderer` and `Callout` (markdown with no images and no links),
 * `ListBlock` and `ListItem` (no images), `Tag` (no icon) and `Table`
 * (sortable). OpenAlgo's market components and `Stat` and `Segmented` are
 * added.
 */

import {
  type ComponentGroup,
  type ComponentRenderer,
  createLibrary,
  defineAction,
  defineComponent,
  type Library,
  reactive,
  type ToolSpec,
} from '@openuidev/react-lang'
import { openuiChatLibrary } from '@openuidev/react-ui/genui-lib'
import { z } from 'zod/v4'

/** Components of the chat library a view never has. */
export const REMOVED_COMPONENTS: readonly string[] = [
  'Image',
  'ImageBlock',
  'ImageGallery',
  'CodeBlock',
  'RadarChart',
  'RadialChart',
  'SingleStackedBarChart',
  'Form',
  'FormControl',
  'Label',
  'Input',
  'TextArea',
  'DatePicker',
  'Slider',
  'CheckBoxGroup',
  'CheckBoxItem',
  'RadioGroup',
  'RadioItem',
  'SwitchGroup',
  'SwitchItem',
  'Chips',
  'ChipItem',
  'OptionCards',
  'OptionCard',
  'Icon',
  'IconButton',
  'FollowUpBlock',
  'FollowUpItem',
  'Accordion',
  'AccordionItem',
  'Steps',
  'StepsItem',
  'Carousel',
  'EntityList',
  'InlineHeader',
  'EditableTable',
  'SnippetCardBlock',
  'SnippetCardItem',
  'OverviewCardBlock',
  'OverviewCardItem',
  'ContextCardBlock',
  'ContextCardItem',
  'CompositeCardBlock',
  'CompositeCardItem',
  'VisualCardBlock',
  'VisualCardItem',
  'Text',
  'BoldText',
  'IconText',
  'ImageText',
  'ImageTextLarge',
  'MetricIndicatorInline',
  'MetricIndicatorWithStrikethrough',
]

/** The renderers `buildAgentLibrary` takes, by component name. */
export interface ViewRenderers {
  Card: ComponentRenderer<any>
  TextContent: ComponentRenderer<any>
  MarkDownRenderer: ComponentRenderer<any>
  Callout: ComponentRenderer<any>
  ListBlock: ComponentRenderer<any>
  Tag: ComponentRenderer<any>
  Table: ComponentRenderer<any>
  Stat: ComponentRenderer<any>
  Segmented: ComponentRenderer<any>
  Candlestick: ComponentRenderer<any>
  Payoff: ComponentRenderer<any>
  LiveQuote: ComponentRenderer<any>
  LiveDepth: ComponentRenderer<any>
  LiveTable: ComponentRenderer<any>
  LiveCombo: ComponentRenderer<any>
}

const nothing: ComponentRenderer<any> = () => null

/** Renderers that draw nothing, for building the library outside a browser. */
export const NO_RENDERERS: ViewRenderers = {
  Card: nothing,
  TextContent: nothing,
  MarkDownRenderer: nothing,
  Callout: nothing,
  ListBlock: nothing,
  Tag: nothing,
  Table: nothing,
  Stat: nothing,
  Segmented: nothing,
  Candlestick: nothing,
  Payoff: nothing,
  LiveQuote: nothing,
  LiveDepth: nothing,
  LiveTable: nothing,
  LiveCombo: nothing,
}

const chat = openuiChatLibrary.components
const childrenOf = (name: string): z.ZodType =>
  (chat[name].props as unknown as z.ZodObject<Record<string, z.ZodType>>).shape.children

const instrument = z.object({ symbol: z.string(), exchange: z.string() })
const leg = z.object({
  symbol: z.string(),
  exchange: z.string(),
  action: z.enum(['BUY', 'SELL']).optional(),
  quantity: z.number().optional(),
})

/** Where the market and data components may be placed. */
const SLOTS = ['Card', 'TabItem.content', 'SectionItem.content']

/** Fills the order form the instrument card's Buy and Sell use; never places an order. */
export const FillOrderTicket = defineAction({
  name: 'FillOrderTicket',
  description:
    'Puts an order request in the box the trader types in, for them to read and send. Never places an order.',
  params: z.object({
    symbol: z.string(),
    exchange: z.string(),
    action: z.enum(['BUY', 'SELL']),
    quantity: z.number(),
  }),
})

/** The library's custom actions, by name. */
export const VIEW_ACTIONS: readonly string[] = [FillOrderTicket.name]

/** How the guide groups the components, with the notes each group needs. */
export const VIEW_GROUPS: ComponentGroup[] = [
  {
    name: 'Layout and text',
    components: [
      'Card',
      'CardHeader',
      'TextContent',
      'MarkDownRenderer',
      'Callout',
      'TextCallout',
      'Separator',
      'Tabs',
      'TabItem',
      'SectionBlock',
      'SectionItem',
      'ListBlock',
      'ListItem',
      'TagBlock',
      'Tag',
    ],
    notes: [
      '- root is always one Card. Use Tabs or SectionBlock to put several panels in one view.',
      '- Each TabItem and SectionItem needs a unique value id, a label and a content array.',
    ],
  },
  {
    name: 'Figures and tables',
    components: ['Stat', 'Table', 'Col'],
    notes: [
      '- Col(label, data): data is an array, usually a pluck of a Query such as pos.positions.symbol.',
      '- Stat shows one figure: Stat("Total P&L", @Round(@Sum(pos.positions.pnl), 2)).',
    ],
  },
  {
    name: 'Charts',
    components: [
      'LineChart',
      'AreaChart',
      'BarChart',
      'HorizontalBarChart',
      'Series',
      'PieChart',
      'Slice',
      'ScatterChart',
      'ScatterSeries',
      'Point',
    ],
    notes: [
      '- Charts take labels and Series values, usually plucked from a Query. Never chart prices this way: use Candlestick.',
    ],
  },
  {
    name: 'Pickers and buttons',
    components: ['Segmented', 'Select', 'SelectItem', 'Button', 'Buttons'],
    notes: [
      '- Segmented and Select only set a $variable. Pass it in Query args or a market component, and the view reloads with no new answer from you.',
    ],
  },
  {
    name: 'Market (OpenAlgo fetches or streams the data)',
    components: ['Candlestick', 'Payoff', 'LiveQuote', 'LiveDepth', 'LiveTable', 'LiveCombo'],
    notes: [
      '- They take symbols, never prices. Live ones tick off the market data feed while the view is on screen.',
    ],
  },
]

/**
 * The library a view is drawn with.
 *
 * @param render - The renderers of the components defined here.
 * @returns The library, with `Card` as its root.
 */
export function buildAgentLibrary(render: ViewRenderers): Library {
  const base = openuiChatLibrary.extend?.({
    components: {
      override: [
        defineComponent({
          name: 'Card',
          props: z.object({ children: childrenOf('Card') as z.ZodArray<z.ZodType> }),
          description:
            'Vertical container for a view. Children stack top to bottom. A Sources line under it says where its numbers came from.',
          component: render.Card,
        }),
        defineComponent({
          name: 'TextContent',
          props: z.object({
            text: z.string(),
            size: z.enum(['small', 'default', 'large', 'small-heavy', 'large-heavy']).optional(),
          }),
          description: 'Text block. Supports markdown without links or images.',
          component: render.TextContent,
        }),
        defineComponent({
          name: 'MarkDownRenderer',
          props: z.object({
            textMarkdown: z.string(),
            variant: z.enum(['clear', 'card', 'sunk']).optional(),
          }),
          description: 'Markdown without links or images, with an optional container variant.',
          component: render.MarkDownRenderer,
        }),
        defineComponent({
          name: 'Callout',
          props: z.object({
            variant: z.enum(['info', 'warning', 'error', 'success', 'neutral']),
            title: z.string(),
            description: z.string(),
          }),
          description: 'Callout banner with a title and a short markdown description.',
          component: render.Callout,
        }),
        defineComponent({
          name: 'ListItem',
          props: z.object({
            title: z.string(),
            subtitle: z.string().optional(),
          }),
          description: 'Item in a ListBlock: a title with an optional subtitle.',
          component: nothing,
        }),
        defineComponent({
          name: 'Tag',
          props: z.object({
            text: z.string(),
            size: z.enum(['sm', 'md', 'lg']).optional(),
            variant: z.enum(['neutral', 'info', 'success', 'warning', 'danger']).optional(),
          }),
          description: 'Styled tag or badge.',
          component: render.Tag,
        }),
      ],
    },
  })
  if (!base?.extend) throw new Error('The installed OpenUI cannot extend a library')
  const trimmed = base.extend({ components: { remove: [...REMOVED_COMPONENTS] } })
  if (!trimmed.extend) throw new Error('The installed OpenUI cannot extend a library')
  const listItem = trimmed.components.ListItem
  const col = trimmed.components.Col
  const selectItem = trimmed.components.SelectItem
  const built = trimmed.extend({
    components: {
      override: [
        defineComponent({
          name: 'ListBlock',
          props: z.object({
            items: z.array(listItem.ref),
            size: z.enum(['default', 'small']).optional(),
          }),
          description: 'A numbered list of items.',
          component: render.ListBlock,
        }),
        defineComponent({
          name: 'Table',
          props: z.object({
            columns: z.array(col.ref),
            pageSize: z.number().optional(),
          }),
          description:
            'Data table, column-oriented: each Col holds its own data array. Click a header to sort. pageSize defaults to 10.',
          component: render.Table,
        }),
      ],
      add: [
        {
          component: defineComponent({
            name: 'Stat',
            props: z.object({
              label: z.string(),
              value: z.union([z.number(), z.string()]).nullable(),
              change: z.number().nullable().optional(),
              unit: z.string().optional(),
            }),
            description:
              'One figure with its label and an optional change, coloured by sign. unit is shown after the value, e.g. "%".',
            component: render.Stat,
          }),
          slots: SLOTS,
        },
        {
          component: defineComponent({
            name: 'Segmented',
            props: z.object({
              name: z.string(),
              items: z.array(selectItem.ref),
              value: reactive(z.string().optional()),
            }),
            description:
              'A row of choices that sets a $variable, e.g. a timeframe picker. Use SelectItem for each choice.',
            component: render.Segmented,
          }),
          slots: SLOTS,
        },
        {
          component: defineComponent({
            name: 'Candlestick',
            props: z.object({
              symbol: z.string(),
              exchange: z.string(),
              interval: z.string().optional(),
              period: z.enum(['1D', '5D', '1M', '3M', '6M', '1Y']).optional(),
            }),
            description:
              'Candlestick chart of an instrument, fetched by OpenAlgo. interval e.g. "5m", "15m", "1h", "D" (default D); period default 3M for D, 5D intraday.',
            component: render.Candlestick,
          }),
          slots: SLOTS,
        },
        {
          component: defineComponent({
            name: 'Payoff',
            props: z.object({
              legs: z.union([z.array(leg), z.literal('positions')]),
              underlying: z.string().optional(),
            }),
            description:
              'Payoff at expiry of option legs, priced by OpenAlgo: a list of {symbol, exchange, action, quantity}, or "positions" for the open positions.',
            component: render.Payoff,
          }),
          slots: SLOTS,
        },
        {
          component: defineComponent({
            name: 'LiveQuote',
            props: z.object({
              symbol: z.string(),
              exchange: z.string(),
              mode: z.enum(['LTP', 'Quote']).optional(),
            }),
            description: 'One instrument ticking live off the market data feed.',
            component: render.LiveQuote,
          }),
          slots: SLOTS,
        },
        {
          component: defineComponent({
            name: 'LiveDepth',
            props: z.object({ symbol: z.string(), exchange: z.string() }),
            description: 'Live five-level market depth of one instrument.',
            component: render.LiveDepth,
          }),
          slots: SLOTS,
        },
        {
          component: defineComponent({
            name: 'LiveTable',
            props: z.object({
              instruments: z.array(instrument),
              mode: z.enum(['LTP', 'Quote']).optional(),
            }),
            description: 'Several instruments ticking live, one row each (at most 12).',
            component: render.LiveTable,
          }),
          slots: SLOTS,
        },
        {
          component: defineComponent({
            name: 'LiveCombo',
            props: z.object({
              legs: z.union([z.string(), z.array(leg)]),
              formula: z
                .enum(['straddle', 'strangle', 'iron_fly', 'iron_condor', 'custom'])
                .optional(),
              expiry: z.string().optional(),
              exchange: z.string().optional(),
            }),
            description:
              'A combination\'s premium ticking live: an underlying such as "NIFTY" with a formula (default straddle, nearest expiry, ATM), or a list of legs.',
            component: render.LiveCombo,
          }),
          slots: SLOTS,
        },
      ],
    },
    actions: { add: [FillOrderTicket] },
  })
  return createLibrary({
    components: Object.values(built.components),
    componentGroups: VIEW_GROUPS,
    root: 'Card',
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

/** The rules a view is written by, added to OpenUI's own. */
export const AGENT_UI_RULES: readonly string[] = [
  'Every number in a view comes from a Query, a market component, a tool result you received, or a figure the operator gave you. Never type a price, a candle, open interest or a Greek: read it with a Query or draw it with a market component.',
  'Query defaults are always empty: {} or [] or null. The card shows defaults as if they were read, so a default holding data is a typed number in disguise and is refused.',
  'No URLs, links or images anywhere. Title a card with literal figures for what it is, e.g. "Example allocation".',
]

/** Examples of whole views, shown in the guide. */
export const VIEW_EXAMPLES: readonly string[] = [
  `root = Card([header, tfs, candles, quote])
header = CardHeader("RELIANCE", "Candles and live quote")
$tf = "15m"
tfs = Segmented("tf", [SelectItem("5m", "5 min"), SelectItem("15m", "15 min"), SelectItem("D", "Daily")], $tf)
candles = Candlestick("RELIANCE", "NSE", $tf)
quote = LiveQuote("RELIANCE", "NSE")`,
  `root = Card([header, range, chart])
header = CardHeader("NIFTY closes")
$interval = "D"
range = Select("interval", [SelectItem("15m", "15 min"), SelectItem("1h", "1 hour"), SelectItem("D", "Daily")], "Candle size", null, $interval)
h = Query("history", {symbol: "NIFTY", exchange: "NSE_INDEX", interval: $interval}, {})
chart = LineChart(h.candles.timestamp, [Series("Close", h.candles.close)])`,
  `root = Card([header, pnl, table])
header = CardHeader("Open positions")
pos = Query("positions", {}, {}, 30)
pnl = Stat("Total P&L", @Round(@Sum(pos.positions.pnl), 2))
table = Table([Col("Symbol", pos.positions.symbol), Col("Qty", pos.positions.quantity), Col("P&L", pos.positions.pnl)])`,
  `root = Card([header, tabs])
header = CardHeader("NIFTY straddle")
tabs = Tabs([live, legs])
live = TabItem("live", "Live", [LiveCombo("NIFTY", "straddle")])
legs = TabItem("chain", "Chain", [chainTable])
chain = Query("option_chain", {underlying: "NIFTY", exchange: "NSE_INDEX", expiry_date: "30-DEC-26", strike_count: 5}, {})
chainTable = Table([Col("Strike", chain.chain.strike), Col("Call OI", chain.chain.ce.oi), Col("Put OI", chain.chain.pe.oi)])`,
  `root = Card([header, table])
header = CardHeader("Top gainers", "From the screener connector")
g = Query("mcp:screener/top_gainers", {}, {})
table = Table([Col("Symbol", g.rows.symbol), Col("Change %", g.rows.change)])`,
]

/** What the guide says about actions, in place of OpenUI's own section. */
const ACTION_SECTION = `## Action - Button Behavior

Button(label, action) runs one @step, or Action([@steps...]) for several, in order. Nothing in a view places an order, opens a page or writes anything.

- @ToAssistant(message) - Puts the message in the operator's box, for them to send.
- @FillOrderTicket(symbol, exchange, action, quantity) - Puts an order request in the operator's box, for them to read and send. It never places an order.
- @Set($variable, value), @Reset($variable) - Change or restore a picker's value.
- @Run(query) - Read a Query again.

Example: buy = Button("Buy 1 lot", @FillOrderTicket("NIFTY30DEC2624000CE", "NFO", "BUY", 75))`

/** What the guide says about pickers, in place of OpenUI's form-based section. */
const PICKER_SECTION = `## Pickers

1. Declare a $variable with a default: \`$tf = "15m"\`
2. Bind it to a Segmented or Select: \`Segmented("tf", [SelectItem("5m", "5 min"), SelectItem("15m", "15 min")], $tf)\`
3. Pass it to a Query or a market component: \`Query("history", {symbol: "INFY", exchange: "NSE", interval: $tf}, {})\` or \`Candlestick("INFY", "NSE", $tf)\`

$variables hold strings or numbers. If a picker is shown, every Query and component it is about reads its $variable.`

/** What the guide says about data, in place of OpenUI's workflow. */
const DATA_SECTION = `## Data in a view

1. Read with Query on the tools below, or draw with a market component. Never type their numbers into the view.
2. Query defaults are always empty ({} or [] or null), and the fourth argument is the refresh in seconds: 0 or 5 and more for a server read, 1 for live_quote, live_ltp and live_depth.
3. Derive figures with the @ builtins (@Sum, @Avg, @Count, @Filter, @Sort, @Round) on Query results.
4. A connector tool the operator set to Allow is read with Query("mcp:<connector>/<tool>", {args}, {}). Its fields are the ones it returned to you.
5. Literal numbers are only for figures the operator gave you or a tool result you received; the card then says "Numbers typed by the assistant".`

/** Sections of OpenUI's generated guide a view does not use, by heading. */
const DROPPED_SECTIONS = /^## (Mutation|Forms|Data Workflow|Interactive Filters|Action)\b/

/** Lines that must not survive into the guide. */
export const FORBIDDEN_GUIDE_TEXT =
  /mock data|realistic|plausible|condensed|Mutation|OpenUrl|open_url|https?:\/\/|FormControl|Form\(/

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

function withoutDefaults(section: string): string {
  const lines = section.split('\n')
  const out: string[] = []
  let skipping = false
  for (const line of lines) {
    if (line.startsWith('### Default values')) {
      skipping = true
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
    '- Third arg: defaults, always empty: {} or [] or null',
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
  [/ \u2014 defaults resolve immediately so components render with data/g, ''],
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
 * @returns OpenUI's generated guide for the library and the reads, with what a
 *   view never has taken out and OpenAlgo's own sections in its place.
 */
export function buildAgentUiGuide(library: Library, registry: ViewRegistry): string {
  const generated = library.prompt({
    preamble: 'openui-lang is the declarative UI language a view is written in.',
    tools: viewToolSpecs(registry),
    toolExamples: [...VIEW_EXAMPLES],
    additionalRules: [...AGENT_UI_RULES],
  })
  const kept: string[] = []
  for (const section of sections(generated)) {
    if (DROPPED_SECTIONS.test(section)) {
      if (section.startsWith('## Action')) kept.push(ACTION_SECTION, PICKER_SECTION, DATA_SECTION)
      continue
    }
    kept.push(withoutDefaults(section).trimEnd())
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
} {
  return {
    root: library.root ?? 'Card',
    components: Object.keys(library.components).sort(),
    actions: Object.keys(library.actions ?? {}).sort(),
  }
}
