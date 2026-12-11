/**
 * The React side of the view library: OpenAlgo's market components, the
 * Sources line under a view, and the library built with them.
 *
 * Security invariants:
 *
 * - Market components send symbols to OpenAlgo's own route and draw the card
 *   OpenAlgo builds; a price never comes from the markup.
 * - Data a read returned is drawn by the library as text, never as components.
 */

import { type ComponentRenderer, type DataSources, useDataSources } from '@openuidev/react-lang'
import { useQuery } from '@tanstack/react-query'
import { type ReactNode, useEffect, useId, useMemo, useSyncExternalStore } from 'react'
import { buildAgentLibrary, type ViewRenderers } from '@/lib/agent/openuiViews'
import { readView, SourceBook, type SourceEntry, type ViewReadError } from '@/lib/agent/viewData'
import { useViewScope } from '@/lib/agent/viewScope'
import { MARKET_SCOPE_STYLE, viewTokens } from '@/lib/agent/viewTokens'
import { CandleViz } from './CandleViz'
import { LiveComboCard } from './LiveComboCard'
import { LiveQuotesCard } from './LiveQuotesCard'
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

/** Props that hold rows: a Chart's data and a Table's rows. */
const ROW_PROPS = new Set(['data', 'rows'])
/** A figure in text: a decimal, or digits grouped with commas. */
const FIGURE = /\d\.\d|\d,\d{2}/
const STRINGS = /"(?:[^"\\]|\\.)*"/g

function writtenFigure(name: string, text: string): boolean {
  if (ROW_PROPS.has(name)) return /\d/.test(text.replace(STRINGS, ''))
  if (name !== 'text') return false
  return (text.match(STRINGS) ?? []).some((literal) => FIGURE.test(literal))
}

/**
 * Whether a figure in the view was written into the markup rather than read.
 *
 * @param sources - What `useDataSources` reports.
 */
export function hasTypedNumbers(sources: DataSources | null): boolean {
  if (!sources) return false
  for (const component of Object.values(sources.components)) {
    for (const [name, prop] of Object.entries(component.props)) {
      if (prop.queries.length > 0 || prop.state.length > 0) continue
      const written = [prop.expr, ...prop.via.map((step) => sources.formulas[step] ?? '')]
      if (written.some((text) => writtenFigure(name, text))) return true
    }
  }
  return false
}

export const TYPED_BY_ASSISTANT = 'Numbers typed by the assistant'

/** Where the view's numbers came from, and any read that failed, under the view. */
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
  for (const query of Object.values(sources?.queries ?? {})) {
    if (query.toolName) add(scope.sources.get(SourceBook.key(query.toolName, query.args)))
  }
  for (const entry of scope.sources.cards()) add(entry)
  const labels = [...new Set(entries.map((entry) => entry.label))]
  const problems = entries.filter((entry) => entry.problem)
  const typed = hasTypedNumbers(sources)
  if (labels.length === 0 && !typed) return null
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
        {typed ? TYPED_BY_ASSISTANT : null}
      </p>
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
  const id = useId()
  const query = useQuery({
    queryKey: ['agent-view-card', scope.conversationId, view, args],
    queryFn: () => readView(scope.conversationId, view, args ?? {}),
    enabled: args !== null,
    staleTime: CARD_STALE_MS[view] ?? 30_000,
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

const PERIOD_DAYS: Record<string, number> = {
  '1D': 1,
  '5D': 7,
  '1M': 31,
  '3M': 92,
  '6M': 183,
  '1Y': 366,
}

/**
 * The candle read a Candlestick asks for.
 *
 * @param today - Today, as the browser's clock has it.
 */
export function candleArgs(
  props: { symbol?: unknown; exchange?: unknown; interval?: unknown; period?: unknown },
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
        },
        new Date(`${day}T00:00:00Z`)
      ),
    [props.symbol, props.exchange, props.interval, props.period, day]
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

/** The renderers of the market components. */
const VIEW_RENDERERS: ViewRenderers = {
  Candlestick,
  Payoff,
  LiveQuote,
  LiveDepth,
  LiveTable,
  LiveCombo,
}

/** The library views are drawn with in the browser. */
export const agentViewLibrary = buildAgentLibrary(VIEW_RENDERERS)
