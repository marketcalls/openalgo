/**
 * The React side of the view library: the components OpenAlgo defines or
 * replaces, and the library built with them.
 *
 * Security invariants:
 *
 * - Markdown a model wrote draws no link, no image and no HTML: `a` renders
 *   its text, `img` renders nothing, raw HTML is skipped and every URL is
 *   emptied before React sees it.
 * - Data a read returned is drawn as text, never as components.
 * - Market components send symbols to OpenAlgo's own route and draw the card
 *   OpenAlgo builds; a price never comes from the markup.
 */

import {
  type ComponentRenderer,
  type DataSources,
  useDataSources,
  useIsQueryLoading,
  useStateField,
} from '@openuidev/react-lang'
import {
  Callout as OpenUICallout,
  Card as OpenUICard,
  ListBlock as OpenUIListBlock,
  ListItem as OpenUIListItem,
  MarkDownRenderer as OpenUIMarkdown,
  Tag as OpenUITag,
} from '@openuidev/react-ui'
import { useQuery } from '@tanstack/react-query'
import { ArrowDown, ArrowUp, ChevronLeft, ChevronRight } from 'lucide-react'
import { type ReactNode, useEffect, useId, useMemo, useState, useSyncExternalStore } from 'react'
import type { Options } from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { buildAgentLibrary, type ViewRenderers } from '@/lib/agent/openuiViews'
import { readView, SourceBook, type SourceEntry, type ViewReadError } from '@/lib/agent/viewData'
import { useViewScope } from '@/lib/agent/viewScope'
import { groupIndian } from '@/lib/trading/format'
import { cn } from '@/lib/utils'
import { CandleViz } from './CandleViz'
import { TONE, toneOf } from './cards'
import { LiveComboCard } from './LiveComboCard'
import { LiveQuotesCard } from './LiveQuotesCard'
import { PayoffCard } from './PayoffCard'

// ---------------------------------------------------------------------------
// Text
// ---------------------------------------------------------------------------

function PlainLink({ children }: { children?: ReactNode }) {
  return <span>{children}</span>
}

/** react-markdown options for anything a model wrote. */
export const SAFE_MARKDOWN: Options = {
  remarkPlugins: [remarkGfm],
  skipHtml: true,
  urlTransform: () => '',
  disallowedElements: ['img', 'iframe', 'script', 'style'],
  components: { a: PlainLink, img: () => null },
}

function asString(value: unknown): string {
  if (value === null || value === undefined) return ''
  return typeof value === 'string' ? value : String(value)
}

const BODY_SIZE: Record<string, string> = {
  small: '--openui-text-body-sm',
  large: '--openui-text-body-lg',
  'small-heavy': '--openui-text-body-sm-heavy',
  'large-heavy': '--openui-text-body-lg-heavy',
}

const TextContent: ComponentRenderer<{ text?: string; size?: string }> = ({ props }) => {
  const variable = props.size ? BODY_SIZE[props.size] : undefined
  const style = variable
    ? ({
        '--openui-text-body-default': `var(${variable})`,
        '--openui-text-body-default-letter-spacing': `var(${variable}-letter-spacing)`,
      } as React.CSSProperties)
    : undefined
  return (
    <div style={style}>
      <OpenUIMarkdown textMarkdown={asString(props.text)} options={SAFE_MARKDOWN} />
    </div>
  )
}

const MarkDownRenderer: ComponentRenderer<{ textMarkdown?: string; variant?: string }> = ({
  props,
}) => (
  <OpenUIMarkdown
    textMarkdown={asString(props.textMarkdown)}
    variant={props.variant as 'clear' | 'card' | 'sunk' | undefined}
    options={SAFE_MARKDOWN}
  />
)

const CALLOUT_VARIANT = {
  info: 'info',
  warning: 'warning',
  error: 'danger',
  success: 'success',
  neutral: 'neutral',
} as const

const Callout: ComponentRenderer<{ variant?: string; title?: string; description?: string }> = ({
  props,
}) => (
  <OpenUICallout
    variant={CALLOUT_VARIANT[props.variant as keyof typeof CALLOUT_VARIANT] ?? 'info'}
    title={asString(props.title)}
    description={
      <OpenUIMarkdown textMarkdown={asString(props.description)} options={SAFE_MARKDOWN} />
    }
  />
)

interface NodeLike {
  props?: Record<string, unknown>
}

function nodes(value: unknown): NodeLike[] {
  return Array.isArray(value)
    ? value.filter((item): item is NodeLike => typeof item === 'object' && item !== null)
    : []
}

const ListBlock: ComponentRenderer<{ items?: unknown; size?: 'default' | 'small' }> = ({
  props,
}) => {
  const items = listItemsOf(props.items)
  if (items.length === 0) return null
  return (
    <OpenUIListBlock size={props.size}>
      {items.map((item) => (
        <OpenUIListItem
          key={item.key}
          index={item.position}
          title={item.title}
          subtitle={item.subtitle}
        />
      ))}
    </OpenUIListBlock>
  )
}

const Tag: ComponentRenderer<{ text?: string; size?: 'sm' | 'md' | 'lg'; variant?: string }> = ({
  props,
}) => (
  <OpenUITag
    text={asString(props.text)}
    size={props.size}
    variant={props.variant as 'neutral' | 'info' | 'success' | 'warning' | 'danger' | undefined}
  />
)

// ---------------------------------------------------------------------------
// Figures
// ---------------------------------------------------------------------------

/** A number grouped the Indian way, at most two decimals. */
export function figure(value: number): string {
  if (!Number.isFinite(value)) return '-'
  const digits = Number.isInteger(value) ? 0 : 2
  const [whole, fraction] = Math.abs(value).toFixed(digits).split('.')
  return `${value < 0 ? '-' : ''}${groupIndian(whole)}${fraction ? `.${fraction}` : ''}`
}

/** One cell or figure as text. Objects are shown as short JSON, never drawn. */
export function cellText(value: unknown): string {
  if (value === null || value === undefined || value === '') return '-'
  if (typeof value === 'number') return figure(value)
  if (typeof value === 'string' || typeof value === 'boolean') return String(value)
  const json = JSON.stringify(value)
  return json.length > 80 ? `${json.slice(0, 77)}...` : json
}

const Stat: ComponentRenderer<{
  label?: string
  value?: number | string | null
  change?: number | null
  unit?: string
}> = ({ props }) => {
  const loading = useIsQueryLoading()
  const value = props.value
  const missing = value === null || value === undefined || value === ''
  const change = typeof props.change === 'number' ? props.change : undefined
  return (
    <div className="min-w-0 rounded-md border border-border/60 px-3 py-2">
      <div className="text-[11px] tracking-wide text-muted-foreground uppercase">
        {asString(props.label)}
      </div>
      <div className="flex items-baseline gap-2">
        <span className="font-mono text-lg tabular-nums">
          {missing ? (loading ? '...' : '-') : cellText(value)}
          {!missing && props.unit ? (
            <span className="ml-0.5 text-sm text-muted-foreground">{props.unit}</span>
          ) : null}
        </span>
        {change !== undefined ? (
          <span className={cn('font-mono text-xs tabular-nums', TONE[toneOf(change)])}>
            {change > 0 ? '+' : ''}
            {figure(change)}
          </span>
        ) : null}
      </div>
    </div>
  )
}

interface Column {
  key: string
  position: number
  label: string
  data: unknown[]
}

function uniqueKeys(labels: readonly string[]): string[] {
  const seen = new Map<string, number>()
  return labels.map((label) => {
    const count = (seen.get(label) ?? 0) + 1
    seen.set(label, count)
    return count === 1 ? label : `${label}#${count}`
  })
}

function listItemsOf(value: unknown) {
  const items = nodes(value).map((node, position) => ({
    position,
    title: asString(node.props?.title),
    subtitle: node.props?.subtitle ? asString(node.props.subtitle) : undefined,
  }))
  const keys = uniqueKeys(items.map((item) => `${item.title}\u0000${item.subtitle ?? ''}`))
  return items.map((item, position) => ({ ...item, key: keys[position] }))
}

function columnsOf(value: unknown): Column[] {
  const columns = nodes(value).map((node, position) => ({
    position,
    label: asString(node.props?.label),
    data: Array.isArray(node.props?.data) ? (node.props.data as unknown[]) : [],
  }))
  const keys = uniqueKeys(columns.map((column) => column.label))
  return columns.map((column, position) => ({ ...column, key: keys[position] }))
}

function compare(a: unknown, b: unknown): number {
  if (typeof a === 'number' && typeof b === 'number') return a - b
  if (a === null || a === undefined) return 1
  if (b === null || b === undefined) return -1
  return String(a).localeCompare(String(b), 'en-IN', { numeric: true })
}

const Table: ComponentRenderer<{ columns?: unknown; pageSize?: number }> = ({ props }) => {
  const loading = useIsQueryLoading()
  const columns = useMemo(() => columnsOf(props.columns), [props.columns])
  const [sort, setSort] = useState<{ column: number; descending: boolean } | null>(null)
  const [page, setPage] = useState(0)
  const pageSize = Math.min(Math.max(Math.round(props.pageSize ?? 10), 5), 50)
  const rowCount = columns.reduce((most, column) => Math.max(most, column.data.length), 0)
  const order = useMemo(() => {
    const rows = Array.from({ length: rowCount }, (_, index) => index)
    if (!sort || !columns[sort.column]) return rows
    const data = columns[sort.column].data
    rows.sort((a, b) => compare(data[a], data[b]) * (sort.descending ? -1 : 1))
    return rows
  }, [columns, rowCount, sort])
  if (columns.length === 0) return null
  if (rowCount === 0) {
    return (
      <p className="text-sm text-muted-foreground">{loading ? 'Reading...' : 'No rows to show.'}</p>
    )
  }
  const pages = Math.ceil(rowCount / pageSize)
  const current = Math.min(page, pages - 1)
  const shown = order.slice(current * pageSize, (current + 1) * pageSize)
  return (
    <div className="min-w-0">
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-border">
              {columns.map((column) => {
                const sorted = sort?.column === column.position
                return (
                  <th
                    key={column.key}
                    className="px-2 py-1.5 text-left font-medium"
                    scope="col"
                    aria-sort={sorted ? (sort?.descending ? 'descending' : 'ascending') : undefined}
                  >
                    <button
                      type="button"
                      className="inline-flex items-center gap-1 hover:text-foreground"
                      onClick={() =>
                        setSort((was) =>
                          was?.column === column.position
                            ? { column: column.position, descending: !was.descending }
                            : { column: column.position, descending: false }
                        )
                      }
                    >
                      {column.label}
                      {sorted ? (
                        sort?.descending ? (
                          <ArrowDown className="h-3 w-3" aria-hidden />
                        ) : (
                          <ArrowUp className="h-3 w-3" aria-hidden />
                        )
                      ) : null}
                    </button>
                  </th>
                )
              })}
            </tr>
          </thead>
          <tbody>
            {shown.map((row) => (
              <tr key={row} className="border-b border-border/50 last:border-0">
                {columns.map((column) => {
                  const cell = column.data[row]
                  return (
                    <td
                      key={column.key}
                      className={cn(
                        'px-2 py-1.5',
                        typeof cell === 'number' && 'text-right font-mono tabular-nums'
                      )}
                    >
                      {cellText(cell)}
                    </td>
                  )
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {pages > 1 ? (
        <div className="flex items-center justify-end gap-2 pt-2 text-xs text-muted-foreground">
          <button
            type="button"
            aria-label="Previous page"
            disabled={current === 0}
            onClick={() => setPage(current - 1)}
            className="rounded p-1 disabled:opacity-40"
          >
            <ChevronLeft className="h-4 w-4" aria-hidden />
          </button>
          <span>
            {current + 1} / {pages}
          </span>
          <button
            type="button"
            aria-label="Next page"
            disabled={current >= pages - 1}
            onClick={() => setPage(current + 1)}
            className="rounded p-1 disabled:opacity-40"
          >
            <ChevronRight className="h-4 w-4" aria-hidden />
          </button>
        </div>
      ) : null}
    </div>
  )
}

const Segmented: ComponentRenderer<{ name?: string; items?: unknown; value?: unknown }> = ({
  props,
}) => {
  const field = useStateField(asString(props.name) || 'choice', props.value)
  const items = nodes(props.items).map((node) => ({
    value: asString(node.props?.value),
    label: asString(node.props?.label ?? node.props?.value),
  }))
  if (items.length === 0) return null
  const chosen = asString(field.value)
  return (
    <fieldset
      aria-label={asString(props.name)}
      className="inline-flex min-w-0 flex-wrap gap-1 rounded-md bg-muted p-0.5"
    >
      {items.map((item) => (
        <button
          key={item.value}
          type="button"
          aria-pressed={item.value === chosen}
          onClick={() => field.setValue(item.value)}
          className={cn(
            'rounded px-2.5 py-1 text-xs',
            item.value === chosen
              ? 'bg-background font-medium shadow-sm'
              : 'text-muted-foreground hover:text-foreground'
          )}
        >
          {item.label}
        </button>
      ))}
    </fieldset>
  )
}

// ---------------------------------------------------------------------------
// Sources
// ---------------------------------------------------------------------------

const DATA_PROPS = new Set(['value', 'change', 'data', 'values', 'x', 'y', 'z'])
const STRINGS = /"(?:[^"\\]|\\.)*"/g

/**
 * Whether a figure in the view was written into the markup rather than read.
 *
 * @param sources - What `useDataSources` reports.
 */
export function hasTypedNumbers(sources: DataSources | null): boolean {
  if (!sources) return false
  for (const component of Object.values(sources.components)) {
    for (const [name, prop] of Object.entries(component.props)) {
      if (!DATA_PROPS.has(name) || prop.queries.length > 0 || prop.state.length > 0) continue
      const written = [prop.expr, ...prop.via.map((step) => sources.formulas[step] ?? '')]
      if (written.some((text) => /\d/.test(text.replace(STRINGS, '')))) return true
    }
  }
  return false
}

export const TYPED_BY_ASSISTANT = 'Numbers typed by the assistant'

function SourcesLine() {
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
    <div className="space-y-1 border-t border-border/60 pt-2 text-[11px] leading-4">
      {problems.map((entry) => (
        <output
          key={`${entry.label}:${entry.problem}`}
          className="block text-amber-700 dark:text-amber-400"
        >
          {entry.label}: {entry.stale ? 'showing the last read. ' : ''}
          {entry.problem}
        </output>
      ))}
      <p className="text-muted-foreground">
        {labels.length > 0 ? `Sources: ${labels.join(', ')}` : null}
        {labels.length > 0 && typed ? '. ' : null}
        {typed ? TYPED_BY_ASSISTANT : null}
      </p>
    </div>
  )
}

const Card: ComponentRenderer<{ children?: unknown }> = ({ props, renderNode }) => (
  <OpenUICard
    variant="card"
    width="full"
    style={{ display: 'flex', flexDirection: 'column', gap: 'var(--openui-space-m)', minWidth: 0 }}
  >
    {renderNode(props.children)}
    <SourcesLine />
  </OpenUICard>
)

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
  return (
    <div
      className={cn(
        'rounded-md border border-dashed px-3 py-4 text-sm',
        tone === 'warn'
          ? 'border-amber-500/50 text-amber-700 dark:text-amber-400'
          : 'border-border text-muted-foreground'
      )}
    >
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
      return <CandleViz spec={card.spec} title={card.title} source={card.source} />
    case 'payoff':
      return <PayoffCard spec={card.spec} title={card.title} />
    case 'live_quotes':
      return <LiveQuotesCard spec={card.spec} title={card.title} source={card.source} />
    case 'live_combo':
      return <LiveComboCard spec={card.spec} title={card.title} source={card.source} />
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

/** The renderers of the components the view library defines or replaces. */
const VIEW_RENDERERS: ViewRenderers = {
  Card,
  TextContent,
  MarkDownRenderer,
  Callout,
  ListBlock,
  Tag,
  Table,
  Stat,
  Segmented,
  Candlestick,
  Payoff,
  LiveQuote,
  LiveDepth,
  LiveTable,
  LiveCombo,
}

/** The library views are drawn with in the browser. */
export const agentViewLibrary = buildAgentLibrary(VIEW_RENDERERS)
