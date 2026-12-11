/**
 * Where a view's data comes from in the browser.
 *
 * A view reads in two ways and both go through here:
 *
 * - A server read: `POST /agent/api/view-data` with the chat's id, a registry
 *   name or `mcp:<connector>/<tool>`, and the arguments. The server decides
 *   what may be read (`services/agent/views.py`); this only carries the call.
 * - A live field (`live_quote`, `live_ltp`, `live_depth`): read from the one
 *   shared `MarketDataManager` cache. The first read subscribes, `release`
 *   unsubscribes everything a view holds, and the view calls it on unmount.
 *
 * Security invariants: nothing here fetches a URL a view names; the only
 * request is the fixed route above, with the session and CSRF token of
 * `webClient`. Data that comes back is never rendered as components: an object
 * shaped like an OpenUI element node is made inert before the renderer sees it.
 */

import type { McpClientLike } from '@openuidev/react-lang'
import { isAxiosError } from 'axios'
import { webClient } from '@/api/client'
import {
  type MarketData,
  MarketDataManager,
  type SubscriptionMode,
  type SymbolData,
} from '@/lib/MarketDataManager'
import type { ViewRegistry, ViewToolEntry } from './openuiViews'
import { AGENT_API_BASE } from './stream'
import { type WebPage, webPage } from './webSources'
import registryJson from './viewTools.generated.json'

export const VIEW_REGISTRY = registryJson as ViewRegistry

const BY_NAME: ReadonlyMap<string, ViewToolEntry> = new Map(
  VIEW_REGISTRY.views.map((view) => [view.name, view])
)

/** Why a read did not answer, as the card says it. */
export type ViewReadState =
  | 'refused'
  | 'off'
  | 'failed'
  | 'no_data'
  | 'too_large'
  | 'rate_limited'
  | 'waiting'
  | 'unsaved'

/** A read that did not answer, in the trader's words. */
export class ViewReadError extends Error {
  readonly state: ViewReadState

  constructor(message: string, state: ViewReadState) {
    super(message)
    this.name = 'ViewReadError'
    this.state = state
  }
}

/** One answered read. */
export interface ViewAnswer {
  data: unknown
  /** The Sources line's words for it, e.g. `Quote INFY`. */
  source: string
  /** Seconds since the epoch, when the server read it. */
  asOf: number
  cached: boolean
}

const READ_STATES: ReadonlySet<string> = new Set([
  'refused',
  'off',
  'failed',
  'no_data',
  'too_large',
])

const RATE_LIMITED =
  'This view is reading faster than OpenAlgo allows. It reads again on its next refresh.'
const UNSAVED = 'This view reads once the chat is saved.'

function failure(error: unknown): ViewReadError {
  if (isAxiosError(error)) {
    if (error.response?.status === 429) return new ViewReadError(RATE_LIMITED, 'rate_limited')
    const body = error.response?.data as { message?: unknown; state?: unknown } | undefined
    const message =
      typeof body?.message === 'string' && body.message
        ? body.message
        : 'OpenAlgo could not be reached for this read.'
    const state =
      typeof body?.state === 'string' && READ_STATES.has(body.state) ? body.state : 'failed'
    return new ViewReadError(message, state as ViewReadState)
  }
  return new ViewReadError('OpenAlgo could not be reached for this read.', 'failed')
}

/**
 * Read one server view.
 *
 * @param conversationId - The chat the view is in; null before it is saved.
 * @param tool - A registry name or `mcp:<connector>/<tool>`.
 * @param args - The arguments the view wrote.
 * @throws ViewReadError when the read is refused or fails.
 */
export async function readView(
  conversationId: number | null,
  tool: string,
  args: Record<string, unknown>
): Promise<ViewAnswer> {
  if (conversationId === null) throw new ViewReadError(UNSAVED, 'unsaved')
  try {
    const response = await webClient.post(`${AGENT_API_BASE}/view-data`, {
      conversation_id: conversationId,
      tool,
      args,
    })
    const body = response.data as Record<string, unknown>
    return {
      data: inert(body.data),
      source: typeof body.source === 'string' ? body.source : '',
      asOf: typeof body.as_of === 'number' ? body.as_of : Date.now() / 1000,
      cached: body.cached === true,
    }
  } catch (error) {
    throw failure(error)
  }
}

/** Longest text an object shaped like a component is drawn as. */
const MAX_INERT_TEXT = 2_000

/**
 * Data with every object shaped like an OpenUI element node turned into text.
 *
 * Security invariant: a read's answer comes from a broker or a connector, and
 * the Intelligent UI library draws any object with `type: "element"` as a
 * component wherever a cell or a text part may hold one (its `isElement` in
 * @openuidev/intelligent-ui-library 0.0.6 checks `type` alone). Such an
 * object is drawn as its JSON text instead.
 */
export function inert(value: unknown, depth = 0): unknown {
  if (depth > 32 || value === null || typeof value !== 'object') return value
  if (Array.isArray(value)) return value.map((item) => inert(item, depth + 1))
  const record = value as Record<string, unknown>
  if (record.type === 'element') return JSON.stringify(record).slice(0, MAX_INERT_TEXT)
  const out: Record<string, unknown> = {}
  for (const [key, item] of Object.entries(record)) out[key] = inert(item, depth + 1)
  return out
}

// ---------------------------------------------------------------------------
// Live fields, from the browser's market data cache
// ---------------------------------------------------------------------------

const LIVE_MODES: Record<string, SubscriptionMode> = {
  live_ltp: 'LTP',
  live_quote: 'Quote',
  live_depth: 'Depth',
}

/** How long a live field may wait for its first tick before the card says so. */
const FIRST_TICK_MS = 10_000

function text(value: unknown): string {
  return typeof value === 'string' ? value.trim().toUpperCase() : ''
}

function liveShape(name: string, symbol: string, exchange: string, cached: SymbolData) {
  const data: MarketData = cached.data
  const base = {
    symbol,
    exchange,
    ltp: data.ltp ?? null,
    as_of: cached.lastUpdate ?? null,
    from: cached.updateSource ?? null,
  }
  if (name === 'live_ltp') return base
  if (name === 'live_depth') {
    const levels = (side: unknown) =>
      Array.isArray(side)
        ? side.map((level) => ({ price: level.price, quantity: level.quantity }))
        : []
    const bids = levels(data.depth?.buy)
    const asks = levels(data.depth?.sell)
    const total = (rows: Array<{ quantity: number }>) =>
      rows.reduce((sum, row) => sum + (Number(row.quantity) || 0), 0)
    return { ...base, bids, asks, totalbuyqty: total(bids), totalsellqty: total(asks) }
  }
  return {
    ...base,
    open: data.open ?? null,
    high: data.high ?? null,
    low: data.low ?? null,
    prev_close: data.close ?? null,
    volume: data.volume ?? null,
    change: data.change ?? null,
    change_percent: data.change_percent ?? null,
    bid: data.bid_price ?? null,
    ask: data.ask_price ?? null,
  }
}

/** The most instruments one view follows live at once. */
export const MAX_LIVE_FIELDS = 25
/** A live field no Query has read for this long is let go: a picker moved off it. */
export const UNREAD_RELEASE_MS = 30_000

/** The live subscriptions one view holds. */
export class LiveFields {
  private readonly held = new Map<string, { release: () => void; since: number; readAt: number }>()

  /** Every subscription this view holds, as `EXCHANGE:SYMBOL:MODE`. */
  keys(): string[] {
    return [...this.held.keys()]
  }

  /**
   * One live field's current value, subscribing on the first read.
   *
   * @throws ViewReadError when the arguments name no instrument or no tick came.
   */
  read(name: string, args: Record<string, unknown>): Record<string, unknown> {
    const mode = LIVE_MODES[name]
    const symbol = text(args.symbol)
    const exchange = text(args.exchange)
    if (!mode || !symbol || !exchange) {
      throw new ViewReadError(`${name} needs a symbol and an exchange.`, 'refused')
    }
    const manager = MarketDataManager.getInstance()
    const key = `${exchange}:${symbol}:${mode}`
    const now = Date.now()
    this.releaseUnread(now)
    let entry = this.held.get(key)
    if (!entry) {
      if (this.held.size >= MAX_LIVE_FIELDS) {
        throw new ViewReadError(
          `A view follows at most ${MAX_LIVE_FIELDS} instruments live.`,
          'refused'
        )
      }
      entry = {
        release: manager.subscribe(symbol, exchange, mode, () => {}),
        since: now,
        readAt: now,
      }
      this.held.set(key, entry)
      const state = manager.getState()
      if (!state.isConnected) void manager.connect().catch(() => undefined)
    }
    entry.readAt = now
    const cached = manager.getCachedData(symbol, exchange)
    if (!cached || cached.data.ltp === undefined) {
      if (now - entry.since < FIRST_TICK_MS) return { symbol, exchange, ltp: null, waiting: true }
      throw new ViewReadError(
        `No ticks for ${symbol} on ${exchange} yet. The market data feed may be off or the market closed.`,
        'waiting'
      )
    }
    return liveShape(name, symbol, exchange, cached)
  }

  private releaseUnread(now: number): void {
    for (const [key, entry] of this.held) {
      if (now - entry.readAt < UNREAD_RELEASE_MS) continue
      entry.release()
      this.held.delete(key)
    }
  }

  /** Unsubscribe everything this view holds. */
  release(): void {
    for (const entry of this.held.values()) entry.release()
    this.held.clear()
  }
}

// ---------------------------------------------------------------------------
// The tool provider a view's Renderer reads through
// ---------------------------------------------------------------------------

const CARD_PREFIX = 'card\u0000'

/** What the Sources line says about one read: where it came from, and what went wrong. */
export interface SourceEntry {
  label: string
  /** Set when the last read failed; the card says it beside the label. */
  problem?: string
  state?: ViewReadState
  /** True when the figures shown are from an earlier read. */
  stale?: boolean
}

function same(a: SourceEntry | undefined, b: SourceEntry): boolean {
  return (
    a !== undefined &&
    a.label === b.label &&
    a.problem === b.problem &&
    a.state === b.state &&
    a.stale === b.stale
  )
}

function samePages(a: readonly WebPage[], b: readonly WebPage[]): boolean {
  return (
    a.length === b.length &&
    a.every((page, index) => page.url === b[index].url && page.title === b[index].title)
  )
}

/** What the Sources line says about each read the view made, by call, and the web pages it cites. */
export class SourceBook {
  private readonly entries = new Map<string, SourceEntry>()
  private readonly pages = new Map<string, readonly WebPage[]>()
  private readonly listeners = new Set<() => void>()
  private version = 0

  static key(tool: string, args: unknown): string {
    return `${tool}\u0000${JSON.stringify(args ?? {})}`
  }

  static cardKey(id: string): string {
    return `${CARD_PREFIX}${id}`
  }

  set(key: string, entry: SourceEntry): void {
    if (same(this.entries.get(key), entry)) return
    this.entries.set(key, entry)
    this.changed()
  }

  delete(key: string): void {
    if (this.entries.delete(key)) this.changed()
  }

  get(key: string): SourceEntry | undefined {
    return this.entries.get(key)
  }

  /** Record the pages one `WebSources` cites, under its own key. */
  setPages(key: string, pages: readonly WebPage[]): void {
    const before = this.pages.get(key)
    if (before && samePages(before, pages)) return
    this.pages.set(key, pages)
    this.changed()
  }

  deletePages(key: string): void {
    if (this.pages.delete(key)) this.changed()
  }

  /** Every page the view cites, once each, in the order cited. */
  webPages(): WebPage[] {
    const seen = new Map<string, WebPage>()
    for (const list of this.pages.values()) {
      for (const page of list) if (!seen.has(page.url)) seen.set(page.url, page)
    }
    return [...seen.values()]
  }

  /** The cited page at `url`, or null when the view does not cite it. */
  citedPage(url: unknown): WebPage | null {
    const page = this.webPages().find((cited) => cited.url === url)
    return page ? webPage(page) : null
  }

  /** What market components recorded with `cardKey`, in the order they drew. */
  cards(): SourceEntry[] {
    return [...this.entries]
      .filter(([key]) => key.startsWith(CARD_PREFIX))
      .map(([, entry]) => entry)
  }

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener)
    return () => {
      this.listeners.delete(listener)
    }
  }

  snapshot = (): number => this.version

  private changed(): void {
    this.version += 1
    for (const listener of this.listeners) listener()
  }
}

function liveLabel(name: string, args: Record<string, unknown>): string {
  const what = name === 'live_depth' ? 'Live depth' : 'Live'
  return `${what} ${text(args.symbol)} ${text(args.exchange)} (market data feed)`
}

function labelOf(name: string, args: Record<string, unknown>): string {
  if (name in LIVE_MODES) return liveLabel(name, args)
  return BY_NAME.get(name)?.label ?? name
}

/** Failures where the last figures are still the latest the trader can have. */
const TRANSIENT: ReadonlySet<ViewReadState> = new Set(['rate_limited', 'failed', 'waiting'])

/**
 * A view's tool provider: what its `Query` statements call.
 *
 * A failed read never fails the Query: the renderer would hide the whole view.
 * It answers with no figures instead (or, for a passing failure, the figures of
 * the last good read, marked stale), and the Sources line says what went wrong.
 *
 * @param conversationId - The chat the view is in.
 * @param live - The view's live subscriptions.
 * @param sources - Where each read is recorded for the Sources line.
 */
export function viewToolProvider(
  conversationId: number | null,
  live: LiveFields,
  sources: SourceBook
): McpClientLike {
  const lastGood = new Map<string, unknown>()
  return {
    async callTool({ name, arguments: raw }) {
      const args = raw ?? {}
      const key = SourceBook.key(name, args)
      let data: unknown
      try {
        if (name in LIVE_MODES) {
          data = live.read(name, args)
          sources.set(key, { label: liveLabel(name, args) })
        } else {
          const answer = await readView(conversationId, name, args)
          data = answer.data
          sources.set(key, { label: answer.source || labelOf(name, args) })
        }
        lastGood.set(key, data)
      } catch (error) {
        const failed =
          error instanceof ViewReadError
            ? error
            : new ViewReadError('This read failed in the browser.', 'failed')
        const kept = TRANSIENT.has(failed.state) && lastGood.has(key)
        data = kept ? lastGood.get(key) : {}
        sources.set(key, {
          label: labelOf(name, args),
          problem: failed.message,
          state: failed.state,
          stale: kept,
        })
      }
      return { content: [{ type: 'text', text: '' }], structuredContent: data }
    },
  }
}

// ---------------------------------------------------------------------------
// A picker's value, kept with the view
// ---------------------------------------------------------------------------

/** Only `$name` keys with short scalar values are kept, as the server checks too. */
export function keptState(state: Record<string, unknown>): Record<string, unknown> {
  const out: Record<string, unknown> = {}
  for (const [key, value] of Object.entries(state)) {
    if (!/^\$[A-Za-z_]\w{0,40}$/.test(key)) continue
    if (typeof value === 'string' && value.length > 200) continue
    if (value === null || ['string', 'number', 'boolean'].includes(typeof value)) out[key] = value
  }
  return out
}

/**
 * Keep the values picked in one view with the message that drew it.
 *
 * @returns True when kept; false when the message is not saved yet or the
 *   request failed, which the caller retries on the next change.
 */
export async function saveViewState(
  conversationId: number,
  view: string,
  state: Record<string, unknown>
): Promise<boolean> {
  try {
    await webClient.put(`${AGENT_API_BASE}/views/${conversationId}/${view}/state`, {
      state: keptState(state),
    })
    return true
  } catch {
    return false
  }
}

/** The registry entry for a name, if it is one. */
export function viewEntry(name: string): ViewToolEntry | undefined {
  return BY_NAME.get(name)
}
