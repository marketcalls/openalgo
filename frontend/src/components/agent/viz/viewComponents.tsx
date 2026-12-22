/**
 * The React side of the view library: OpenAlgo's market components, the
 * Sources line under a view, and the library built with them.
 *
 * Security invariants:
 *
 * - Market components send symbols to OpenAlgo's own route and draw the card
 *   OpenAlgo builds; a price never comes from the markup.
 * - Data a read returned is drawn by the library as text, never as components.
 * - A cited web page is drawn as text with no image or favicon, and its click
 *   is an action the view's host decides on; nothing here opens it.
 */

import {
  type ComponentRenderer,
  type DataSources,
  useDataSources,
  useTriggerAction,
} from '@openuidev/react-lang'
import { useQuery } from '@tanstack/react-query'
import { type ReactNode, useEffect, useId, useMemo, useSyncExternalStore } from 'react'
import { buildDashboardLibrary } from '@/lib/agent/dashboardViews'
import { buildAgentLibrary, type ViewRenderers } from '@/lib/agent/openuiViews'
import {
  passingFailure,
  readView,
  SourceBook,
  type SourceEntry,
  type ViewReadError,
} from '@/lib/agent/viewData'
import { useViewScope, useViewShown } from '@/lib/agent/viewScope'
import { MARKET_SCOPE_STYLE, viewTokens } from '@/lib/agent/viewTokens'
import { OPEN_WEB_PAGE, type WebPage, webPage } from '@/lib/agent/webSources'
import { returnTone } from '@/lib/trading/returnTone'
import { AgentChart } from './AgentChart'
import { CandleViz } from './CandleViz'
import { LiveComboCard } from './LiveComboCard'
import { LiveQuotesCard } from './LiveQuotesCard'
import { TrendLine } from './live'
import { PayoffCard } from './PayoffCard'

function asString(value: unknown): string {
  if (value === null || value === undefined) return ''
  return typeof value === 'string' ? value : String(value)
}

interface NodeLike {
  props?: Record<string, unknown>
}

function nodes(value: unknown): NodeLike[] {
  return Array.isArray(value)
    ? value.filter((item): item is NodeLike => typeof item === 'object' && item !== null)
    : []
}

// ---------------------------------------------------------------------------
// Sources
// ---------------------------------------------------------------------------

/**
 * Props that hold figures: a Chart's or a Sparkline's data, a Table's rows, a
 * Sparkline's reference, and the dashboard library's values, previous values,
 * targets, coordinates and ranges.
 */
const ROW_PROPS = new Set([
  'data',
  'rows',
  'reference',
  'value',
  'values',
  'previous',
  'target',
  'xs',
  'ys',
  'sizes',
  'before',
  'after',
  'estimates',
  'lows',
  'highs',
  'mins',
  'q1s',
  'medians',
  'q3s',
  'maxes',
  'lats',
  'lons',
])
/** A figure in text: three digits or more, a decimal, digits grouped with commas, or a percentage. */
const FIGURE = /\d{3,}|\d\.\d|\d,\d|\d\s*%/
const STRINGS = /"(?:[^"\\]|\\.)*"/g
/** Dates and times, which are not figures: 2026-12-11, 11 Dec 2026, Dec 11, 2026, Dec 2026, 09:15. */
const DATES =
  /\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}\s+[A-Z][a-z]{2,8}\s+\d{4}\b|\b[A-Z][a-z]{2,8}\s+\d{1,2},?\s+\d{4}\b|\b[A-Z][a-z]{2,8}\s+\d{4}\b|\b\d{1,2}:\d{2}\b/g

/** A contract's trading symbol, e.g. NIFTY30DEC2624000CE or CRUDEOIL19JAN26FUT: a name, not a figure. */
const CONTRACTS = /\b[A-Z][A-Z0-9&-]*\d{2}[A-Z]{3}\d{2}[0-9.]*(?:CE|PE|FUT)\b/g

function figureIn(literal: string): boolean {
  return FIGURE.test(literal.replace(DATES, '').replace(CONTRACTS, ''))
}

/** A number literal in markup, not a digit inside a name such as `h0`. */
const NUMBER_LITERAL = /(?<![\w$.])\d/

function writtenFigure(name: string, text: string, read: boolean): boolean {
  if ((text.match(STRINGS) ?? []).some(figureIn)) return true
  return !read && ROW_PROPS.has(name) && NUMBER_LITERAL.test(text.replace(STRINGS, ''))
}

/**
 * Whether a figure in the view was written into the markup rather than read.
 *
 * A figure written as text counts wherever it is, beside a read or not: in a
 * Table's rows, a Text, a ListItem's title or description, a Badge. A bare
 * number counts in a prop that holds figures and reads nothing.
 *
 * @param sources - What `useDataSources` reports.
 */
export function hasTypedNumbers(sources: DataSources | null): boolean {
  if (!sources) return false
  for (const component of Object.values(sources.components)) {
    for (const [name, prop] of Object.entries(component.props)) {
      const read = prop.queries.length > 0 || prop.state.length > 0
      const written = [prop.expr, ...prop.via.map((step) => sources.formulas[step] ?? '')]
      if (written.some((text) => writtenFigure(name, text, read))) return true
    }
  }
  return false
}

/** The Queries whose answers some drawn prop shows. */
export function drawnQueries(sources: DataSources | null): string[] {
  if (!sources) return []
  const used = new Set<string>()
  for (const component of Object.values(sources.components)) {
    for (const prop of Object.values(component.props)) {
      for (const query of prop.queries) used.add(query)
    }
  }
  return Object.keys(sources.queries).filter((id) => used.has(id))
}

const PART_UNDRAWN = 'Part of this view could not be drawn. Ask again to redraw it.'
export const TYPED_BY_ASSISTANT = 'Numbers typed by the assistant'
export const FROM_THE_WEB = 'From the web'

/** The label for figures written into a view that cites these pages. */
export function typedLabel(pages: readonly WebPage[]): string {
  if (pages.length === 0) return TYPED_BY_ASSISTANT
  return `${FROM_THE_WEB} (${[...new Set(pages.map((page) => page.domain))].join(', ')})`
}

const PAGE_CARD = {
  display: 'flex',
  flexDirection: 'column',
  alignItems: 'flex-start',
  gap: 4,
  width: 220,
  maxWidth: '100%',
  height: '100%',
  padding: 8,
  border: `1px solid ${viewTokens.border}`,
  borderRadius: 10,
  background: 'transparent',
  color: viewTokens.ink,
  font: 'inherit',
  textAlign: 'left',
  cursor: 'pointer',
} as const

const PAGE_LOGO = {
  display: 'flex',
  alignItems: 'center',
  justifyContent: 'center',
  flexShrink: 0,
  width: 20,
  height: 20,
  border: `1px solid ${viewTokens.border}`,
  borderRadius: 6,
  fontSize: 11,
  fontWeight: 600,
} as const

/**
 * The pages a view cites, in the look of OpenUI's Sources list, each opened by a click.
 * It names itself only when the line above does not already say "From the web".
 */
function WebPageList({ pages, named }: { pages: readonly WebPage[]; named: boolean }) {
  const trigger = useTriggerAction()
  return (
    <section
      aria-label={FROM_THE_WEB}
      data-view-web-pages=""
      style={{ display: 'flex', flexDirection: 'column', gap: 8, marginTop: 8 }}
    >
      {named ? null : (
        <span style={{ color: viewTokens.muted, fontSize: 13, fontWeight: 560 }}>
          {FROM_THE_WEB}
        </span>
      )}
      <ul style={{ display: 'flex', flexWrap: 'wrap', gap: 8, margin: 0, padding: 0 }}>
        {pages.map((page) => (
          <li key={page.url} style={{ listStyle: 'none', maxWidth: '100%' }}>
            <button
              type="button"
              title={page.url}
              style={PAGE_CARD}
              onClick={() =>
                void trigger(page.title, undefined, {
                  type: OPEN_WEB_PAGE,
                  params: { url: page.url },
                })
              }
            >
              <span style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <span aria-hidden="true" style={PAGE_LOGO}>
                  {page.domain.charAt(0).toUpperCase()}
                </span>
                <span style={{ fontSize: 14 }}>{page.domain}</span>
              </span>
              <span style={{ color: viewTokens.muted, fontSize: 13 }}>{page.title}</span>
              <span style={{ color: viewTokens.muted, fontSize: 11, wordBreak: 'break-all' }}>
                {page.url}
              </span>
            </button>
          </li>
        ))}
      </ul>
    </section>
  )
}

const RETRY_STYLE = {
  marginLeft: 8,
  padding: '0 6px',
  border: `1px solid ${viewTokens.border}`,
  borderRadius: 6,
  background: 'transparent',
  color: viewTokens.ink,
  font: 'inherit',
  cursor: 'pointer',
} as const

/** Reads the failed Queries again, as `@Run` would. */
function RetryReads({ queries }: { queries: string[] }) {
  const trigger = useTriggerAction()
  return (
    <button
      type="button"
      style={RETRY_STYLE}
      onClick={() =>
        void trigger('', undefined, {
          steps: queries.map((statementId) => ({ type: 'run', statementId, refType: 'query' })),
        })
      }
    >
      Retry
    </button>
  )
}

/** Where the view's numbers came from, and any read that failed, with a retry, under the view. */
export function ViewSources() {
  const scope = useViewScope()
  const sources = useDataSources()
  useSyncExternalStore(scope.sources.subscribe, scope.sources.snapshot, scope.sources.snapshot)
  const entries: SourceEntry[] = []
  const add = (entry: SourceEntry | undefined) => {
    if (!entry) return
    const twin = entries.find(
      (seen) => seen.label === entry.label && seen.problem === entry.problem
    )
    if (!twin) entries.push(entry)
  }
  for (const id of drawnQueries(sources)) {
    const query = sources?.queries[id]
    if (query?.toolName) add(scope.sources.get(SourceBook.key(query.toolName, query.args)))
  }
  for (const entry of scope.sources.cards()) add(entry)
  const labels = [...new Set(entries.map((entry) => entry.label))]
  const problems = entries.filter((entry) => entry.problem)
  const failed = drawnQueries(sources).filter((id) => {
    const query = sources?.queries[id]
    const entry = query?.toolName
      ? scope.sources.get(SourceBook.key(query.toolName, query.args))
      : undefined
    return Boolean(entry?.problem) && passingFailure(entry?.state)
  })
  const pages = scope.sources.webPages()
  const typed = hasTypedNumbers(sources) ? typedLabel(pages) : ''
  const undrawn = scope.sources.partUndrawn()
  if (labels.length === 0 && !typed && pages.length === 0 && !undrawn) return null
  return (
    <div
      data-view-sources=""
      style={{
        marginTop: 12,
        paddingTop: 8,
        borderTop: `1px solid ${viewTokens.border}`,
        fontFamily: viewTokens.font,
        fontSize: 12,
        lineHeight: 1.6,
      }}
    >
      {undrawn ? (
        <output style={{ display: 'block', color: viewTokens.warning }}>{PART_UNDRAWN}</output>
      ) : null}
      {problems.map((entry) => (
        <output
          key={`${entry.label}:${entry.problem}`}
          style={{ display: 'block', color: viewTokens.warning }}
        >
          {entry.label}: {entry.stale ? 'showing the last read. ' : ''}
          {entry.problem}
        </output>
      ))}
      <p style={{ margin: 0, color: viewTokens.muted }}>
        {labels.length > 0 ? `Sources: ${labels.join(', ')}` : null}
        {labels.length > 0 && typed ? '. ' : null}
        {typed}
        {failed.length > 0 ? <RetryReads queries={failed} /> : null}
      </p>
      {pages.length > 0 ? (
        <WebPageList pages={pages} named={typed.startsWith(FROM_THE_WEB)} />
      ) : null}
    </div>
  )
}

// ---------------------------------------------------------------------------
// Market components: OpenAlgo builds the card from symbols
// ---------------------------------------------------------------------------

interface CardAnswer {
  kind: string
  spec: Record<string, unknown>
  title: string
  source: string
}

function readCard(value: unknown): CardAnswer | null {
  if (typeof value !== 'object' || value === null) return null
  const record = value as Record<string, unknown>
  const spec = record.spec
  if (typeof record.kind !== 'string' || typeof spec !== 'object' || spec === null) return null
  return {
    kind: record.kind,
    spec: spec as Record<string, unknown>,
    title: asString(record.title),
    source: asString(record.source),
  }
}

/** Seconds a component's card is kept before it is read again. */
const CARD_STALE_MS: Record<string, number> = {
  candles: 30_000,
  payoff: 10_000,
  live_quotes: 30_000,
  live_combo: 30_000,
}

function useViewCard(view: string, args: Record<string, unknown> | null) {
  const scope = useViewScope()
  const shown = useViewShown()
  const id = useId()
  const query = useQuery({
    queryKey: ['agent-view-card', scope.conversationId, view, args],
    queryFn: () => readView(scope.conversationId, view, args ?? {}),
    enabled: args !== null && shown,
    staleTime: CARD_STALE_MS[view] ?? 30_000,
    refetchOnWindowFocus: false,
    retry: false,
  })
  const label = query.data?.source
  useEffect(() => {
    const key = SourceBook.cardKey(id)
    if (label) scope.sources.set(key, { label })
    return () => scope.sources.delete(key)
  }, [id, label, scope.sources])
  return query
}

function CardState({ children, tone = 'muted' }: { children: ReactNode; tone?: 'muted' | 'warn' }) {
  const color = tone === 'warn' ? viewTokens.warning : viewTokens.muted
  return (
    <div
      style={{
        padding: '12px 16px',
        border: `1px dashed ${tone === 'warn' ? viewTokens.warning : viewTokens.border}`,
        borderRadius: viewTokens.radiusLg,
        color,
        fontFamily: viewTokens.font,
        fontSize: 13,
        lineHeight: '18px',
      }}
    >
      {children}
    </div>
  )
}

/**
 * A market card inside a view, in the library's colours, type and radius.
 * `data-view-market` marks it as OpenAlgo's own drawing for the view's link guard.
 */
function MarketFrame({ children }: { children: ReactNode }) {
  return (
    <div data-view-market="" style={MARKET_SCOPE_STYLE} className="min-w-0 [&>*]:my-0">
      {children}
    </div>
  )
}

function MarketCard({
  view,
  args,
  what,
}: {
  view: string
  args: Record<string, unknown> | null
  what: string
}) {
  const query = useViewCard(view, args)
  if (args === null)
    return <CardState tone="warn">{what} needs a symbol and an exchange.</CardState>
  if (query.isPending) return <CardState>Reading {what.toLowerCase()}...</CardState>
  if (query.isError) {
    const error = query.error as ViewReadError
    return (
      <CardState tone="warn">
        {what}: {error.message}
      </CardState>
    )
  }
  const card = readCard(query.data.data)
  if (!card) return <CardState tone="warn">{what}: OpenAlgo sent nothing to draw.</CardState>
  switch (card.kind) {
    case 'candles':
      return (
        <MarketFrame>
          <CandleViz spec={card.spec} title={card.title} source={card.source} />
        </MarketFrame>
      )
    case 'payoff':
      return (
        <MarketFrame>
          <PayoffCard spec={card.spec} title={card.title} />
        </MarketFrame>
      )
    case 'live_quotes':
      return (
        <MarketFrame>
          <LiveQuotesCard spec={card.spec} title={card.title} source={card.source} />
        </MarketFrame>
      )
    case 'live_combo':
      return (
        <MarketFrame>
          <LiveComboCard spec={card.spec} title={card.title} source={card.source} />
        </MarketFrame>
      )
    default:
      return <CardState tone="warn">{what}: this card is not one this page can draw.</CardState>
  }
}

function upper(value: unknown): string {
  return typeof value === 'string' ? value.trim().toUpperCase() : ''
}

/** Calendar days a period reads back; 1D and 5D read wide enough to hold the sessions they keep. */
const PERIOD_DAYS: Record<string, number> = {
  '1D': 10,
  '5D': 14,
  '1M': 31,
  '3M': 92,
  '6M': 183,
  '1Y': 366,
}

/** Trading sessions a period keeps, so 1D is the last session on a holiday or a weekend too. */
const PERIOD_SESSIONS: Record<string, number> = { '1D': 1, '5D': 5 }

/**
 * The candle read a Candlestick asks for.
 *
 * @param today - Today, as the browser's clock has it.
 */
const CHART_TYPES = new Set(['candlestick', 'line', 'area', 'baseline'])

export function candleArgs(
  props: {
    symbol?: unknown
    exchange?: unknown
    interval?: unknown
    period?: unknown
    type?: unknown
  },
  today: Date
): Record<string, unknown> | null {
  const symbol = upper(props.symbol)
  const exchange = upper(props.exchange)
  if (!symbol || !exchange) return null
  const args: Record<string, unknown> = { symbol, exchange }
  if (typeof props.interval === 'string' && props.interval.trim())
    args.interval = props.interval.trim()
  const days = typeof props.period === 'string' ? PERIOD_DAYS[props.period] : undefined
  if (days) {
    const start = new Date(today.getTime() - days * 86_400_000)
    args.start_date = start.toISOString().slice(0, 10)
  }
  const sessions = typeof props.period === 'string' ? PERIOD_SESSIONS[props.period] : undefined
  if (sessions) args.sessions = sessions
  if (typeof props.type === 'string' && CHART_TYPES.has(props.type)) args.chart_type = props.type
  return args
}

function legsOf(value: unknown): Array<Record<string, unknown>> {
  return nodes(value)
    .map((leg) => (leg.props ?? leg) as Record<string, unknown>)
    .filter((leg) => upper(leg.symbol))
    .slice(0, 8)
    .map((leg) => {
      const out: Record<string, unknown> = {
        symbol: upper(leg.symbol),
        exchange: upper(leg.exchange),
      }
      if (leg.action === 'BUY' || leg.action === 'SELL') out.action = leg.action
      if (typeof leg.quantity === 'number') out.quantity = leg.quantity
      return out
    })
}

const Candlestick: ComponentRenderer<{
  symbol?: string
  exchange?: string
  interval?: string
  period?: string
  type?: string
}> = ({ props }) => {
  const day = new Date().toISOString().slice(0, 10)
  const args = useMemo(
    () =>
      candleArgs(
        {
          symbol: props.symbol,
          exchange: props.exchange,
          interval: props.interval,
          period: props.period,
          type: props.type,
        },
        new Date(`${day}T00:00:00Z`)
      ),
    [props.symbol, props.exchange, props.interval, props.period, props.type, day]
  )
  return <MarketCard view="candles" args={args} what="Candles" />
}

const Payoff: ComponentRenderer<{ legs?: unknown; underlying?: string }> = ({ props }) => {
  const args = useMemo(() => {
    if (props.legs === 'positions') return {}
    const legs = legsOf(props.legs)
    if (legs.length === 0) return null
    const out: Record<string, unknown> = { legs }
    if (props.underlying) out.underlying = upper(props.underlying)
    return out
  }, [props.legs, props.underlying])
  if (args === null) return <CardState tone="warn">Payoff needs at least one leg.</CardState>
  return <MarketCard view="payoff" args={args} what="Payoff" />
}

function quotesArgs(instruments: unknown, mode: unknown): Record<string, unknown> | null {
  const pairs = (Array.isArray(instruments) ? instruments : [])
    .map((item) => {
      const record = (item ?? {}) as Record<string, unknown>
      return { symbol: upper(record.symbol), exchange: upper(record.exchange) }
    })
    .filter((pair) => pair.symbol && pair.exchange)
    .slice(0, 12)
  if (pairs.length === 0) return null
  return { symbols: pairs, mode: mode === 'LTP' || mode === 'Depth' ? mode : 'Quote' }
}

const LiveQuote: ComponentRenderer<{ symbol?: string; exchange?: string; mode?: string }> = ({
  props,
}) => {
  const args = useMemo(
    () => quotesArgs([{ symbol: props.symbol, exchange: props.exchange }], props.mode),
    [props.symbol, props.exchange, props.mode]
  )
  return <MarketCard view="live_quotes" args={args} what="Live quote" />
}

const LiveDepth: ComponentRenderer<{ symbol?: string; exchange?: string }> = ({ props }) => {
  const args = useMemo(
    () => quotesArgs([{ symbol: props.symbol, exchange: props.exchange }], 'Depth'),
    [props.symbol, props.exchange]
  )
  return <MarketCard view="live_quotes" args={args} what="Live depth" />
}

const LiveTable: ComponentRenderer<{ instruments?: unknown; mode?: string }> = ({ props }) => {
  const args = useMemo(
    () => quotesArgs(props.instruments, props.mode),
    [props.instruments, props.mode]
  )
  return <MarketCard view="live_quotes" args={args} what="Live quotes" />
}

const LiveCombo: ComponentRenderer<{
  legs?: unknown
  formula?: string
  expiry?: string
  exchange?: string
}> = ({ props }) => {
  const args = useMemo(() => {
    const out: Record<string, unknown> = {}
    if (typeof props.legs === 'string') {
      if (!upper(props.legs)) return null
      out.underlying = upper(props.legs)
      out.structure = props.formula && props.formula !== 'custom' ? props.formula : 'straddle'
    } else {
      const legs = legsOf(props.legs)
      if (legs.length === 0) return null
      out.legs = legs
    }
    if (props.expiry) out.expiry = upper(props.expiry)
    if (props.exchange) out.exchange = upper(props.exchange)
    return out
  }, [props.legs, props.formula, props.expiry, props.exchange])
  if (args === null)
    return <CardState tone="warn">Live combo needs an underlying or legs.</CardState>
  return <MarketCard view="live_combo" args={args} what="Live combo" />
}

const MAX_CITED_PAGES = 8

/** The pages a `WebSources` call cites that may be opened, once each. */
export function citedPages(value: unknown): WebPage[] {
  const out: WebPage[] = []
  for (const item of nodes(value)) {
    const page = webPage(item.props ?? item)
    if (page && !out.some((seen) => seen.url === page.url)) out.push(page)
  }
  return out.slice(0, MAX_CITED_PAGES)
}

/** The finite numbers of a Sparkline's data, oldest first. */
function sparkValues(value: unknown): number[] {
  return Array.isArray(value)
    ? value.filter((item): item is number => typeof item === 'number' && Number.isFinite(item))
    : []
}

const Sparkline: ComponentRenderer<{ data?: unknown; reference?: unknown; kind?: string }> = ({
  props,
}) => {
  const values = useMemo(() => sparkValues(props.data), [props.data])
  if (values.length < 2) return <CardState>Not enough values for a trend line.</CardState>
  const reference =
    typeof props.reference === 'number' && Number.isFinite(props.reference)
      ? props.reference
      : values[0]
  return (
    <div data-sparkline={returnTone(values[values.length - 1], reference)}>
      <TrendLine
        values={values}
        reference={reference}
        area={props.kind === 'area'}
        className="w-[100px]"
        label={`Trend of ${values.length} values`}
      />
    </div>
  )
}

/** Draws nothing in place: it hands its pages to the view's Sources line. */
const WebSources: ComponentRenderer<{ pages?: unknown }> = ({ props }) => {
  const scope = useViewScope()
  const id = useId()
  const pages = useMemo(() => citedPages(props.pages), [props.pages])
  useEffect(() => {
    const key = SourceBook.cardKey(id)
    scope.sources.setPages(key, pages)
    return () => scope.sources.deletePages(key)
  }, [id, pages, scope.sources])
  return null
}

/** The renderers of the market components, `WebSources`, `Sparkline` and `Chart`. */
const VIEW_RENDERERS: ViewRenderers = {
  Candlestick,
  Payoff,
  LiveQuote,
  LiveDepth,
  LiveTable,
  LiveCombo,
  WebSources,
  Sparkline,
  Chart: AgentChart,
}

/** The library views rooted at `Col` are drawn with in the browser. */
export const agentViewLibrary = buildAgentLibrary(VIEW_RENDERERS)

/** The library views rooted at `Dashboard` are drawn with in the browser. */
export const dashboardViewLibrary = buildDashboardLibrary(VIEW_RENDERERS)
