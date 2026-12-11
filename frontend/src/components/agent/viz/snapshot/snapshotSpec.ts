import { readNotices } from '../live'
import { type NearMonth, nearMonthOf, readNearMonths } from '../nearMonth'
import { asNumber, asRecord, asText, type DepthRow, nonZero, parseLevels } from '../spec'

/** The `kind` of a viz frame that carries a snapshot. */
export const SNAPSHOT_VIZ = 'snapshot'

/** The reads a snapshot card draws, by their names in the views registry. */
export const SNAPSHOT_READS = [
  'quotes',
  'multi_quotes',
  'depth',
  'funds',
  'positions',
  'holdings',
  'order_book',
] as const

export type SnapshotRead = (typeof SNAPSHOT_READS)[number]

/**
 * The `spec` of a `kind: "snapshot"` viz frame: one read of the views registry,
 * made when the agent called the matching market or account tool, drawn as a
 * card in place of a table.
 *
 * Every field may be missing or malformed on the wire; `readSnapshot` reads it
 * and a card never throws on it.
 */
export interface SnapshotSpec {
  /** The registry name of the read. */
  read: SnapshotRead
  /**
   * The read's arguments as the registry takes them: `{symbol, exchange}` for
   * `quotes` and `depth`, `{symbols: [{symbol, exchange}, ...]}` for
   * `multi_quotes`, `{}` for the account reads.
   */
  args: Record<string, unknown>
  /**
   * Exactly what the views route answers for that read and those arguments:
   * the registry's shaped output, outlined per read in the registry.
   */
  data: unknown
  /** Epoch seconds of the read. */
  as_of: number
  /** The account the read came from: the live broker account or the Analyzer sandbox. */
  mode: 'live' | 'analyze'
  /** Bare underlyings the server read as their near-month future, one per name resolved. */
  resolved?: Array<{ from: string; symbol: string; exchange: string; expiry?: string }>
}

/** A snapshot frame, read. */
export interface Snapshot {
  read: SnapshotRead
  args: Record<string, unknown>
  data: Record<string, unknown>
  /** Epoch milliseconds of the read, when the frame carried one. */
  takenAt?: number
  analyze: boolean
  nearMonths: NearMonth[]
}

const READS: ReadonlySet<string> = new Set(SNAPSHOT_READS)

/** Below this an `as_of` is seconds; above it, milliseconds. */
const MILLISECOND_FLOOR = 1e12

/**
 * Each item with an id built from what it is, made unique by counting repeats
 * of the same id, so a row keeps its key when the rows around it change.
 */
export function withIds<T>(items: T[], idOf: (item: T) => string): Array<T & { id: string }> {
  const seen = new Map<string, number>()
  return items.map((item) => {
    const base = idOf(item)
    const count = (seen.get(base) ?? 0) + 1
    seen.set(base, count)
    return { ...item, id: count === 1 ? base : `${base}#${count}` }
  })
}

/**
 * Read a `kind: "snapshot"` spec.
 *
 * @param value - The frame's `spec`, exactly as it came off the wire.
 * @returns The snapshot, or `null` when it names no read this client draws or
 *   carries no answer.
 */
export function readSnapshot(value: unknown): Snapshot | null {
  const root = asRecord(value)
  if (!root) return null
  const read = asText(root.read)
  const data = asRecord(root.data)
  if (!read || !READS.has(read) || !data) return null
  const asOf = asNumber(root.as_of)
  const mode = asText(root.mode)?.toLowerCase()
  return {
    read: read as SnapshotRead,
    args: asRecord(root.args) ?? {},
    data,
    takenAt:
      asOf === null || asOf <= 0 ? undefined : asOf >= MILLISECOND_FLOOR ? asOf : asOf * 1000,
    analyze: mode === 'analyze' || mode === 'analyzer',
    nearMonths: readNearMonths(root.resolved),
  }
}

// ---------------------------------------------------------------------------
// Market reads
// ---------------------------------------------------------------------------

/** One instrument a market read is about. */
export interface Instrument {
  symbol: string
  exchange: string
}

/**
 * A quote. `ltp` keeps a zero, which means nothing has printed yet; every other
 * zero is the feed spelling absence and is dropped.
 */
export interface QuoteValues {
  ltp?: number
  open?: number
  high?: number
  low?: number
  prevClose?: number
  volume?: number
  bid?: number
  ask?: number
  oi?: number
}

/** Read a quote object, or `null` when it is not one. */
export function readQuoteValues(value: unknown): QuoteValues | null {
  const row = asRecord(value)
  if (!row) return null
  return {
    ltp: asNumber(row.ltp) ?? undefined,
    open: nonZero(row.open),
    high: nonZero(row.high),
    low: nonZero(row.low),
    prevClose: nonZero(row.prev_close),
    volume: nonZero(row.volume),
    bid: nonZero(row.bid),
    ask: nonZero(row.ask),
    oi: nonZero(row.oi),
  }
}

/** The day's move against the previous close, when both ends are known. */
export function dayMove(quote: QuoteValues | null): { change?: number; changePercent?: number } {
  const ltp = quote?.ltp
  const prevClose = quote?.prevClose
  if (!ltp || !prevClose) return {}
  const change = ltp - prevClose
  return { change, changePercent: (change / prevClose) * 100 }
}

function instrumentOf(
  data: Record<string, unknown>,
  args: Record<string, unknown>
): Instrument | null {
  const symbol = (asText(data.symbol) ?? asText(args.symbol))?.toUpperCase()
  const exchange = (asText(data.exchange) ?? asText(args.exchange))?.toUpperCase()
  return symbol && exchange ? { symbol, exchange } : null
}

export interface QuoteData extends Instrument {
  quote: QuoteValues | null
  notices: string[]
}

/** The `quotes` answer, or `null` when it names no instrument. */
export function readQuoteData(snapshot: Snapshot): QuoteData | null {
  const instrument = instrumentOf(snapshot.data, snapshot.args)
  if (!instrument) return null
  return {
    ...instrument,
    quote: readQuoteValues(snapshot.data.quote),
    notices: readNotices(snapshot.data.notices),
  }
}

export interface WatchRow extends Instrument {
  /** A stable key: the instrument, with a count when it repeats. */
  id: string
  quote: QuoteValues | null
  /** Why this instrument has no quote, in the broker's words. */
  error?: string
  /** The bare underlying this row's contract is the near month of, when it was asked that way. */
  nearMonthOf?: string
}

export interface WatchlistData {
  rows: WatchRow[]
  omitted: number
  notices: string[]
}

/** The `multi_quotes` answer, or `null` when it carries no list of results. */
export function readWatchlist(snapshot: Snapshot): WatchlistData | null {
  const results = snapshot.data.results
  if (!Array.isArray(results)) return null
  const rows: Array<Omit<WatchRow, 'id'>> = []
  for (const entry of results) {
    const item = asRecord(entry)
    if (!item) continue
    const symbol = asText(item.symbol)?.toUpperCase()
    const exchange = asText(item.exchange)?.toUpperCase()
    if (!symbol || !exchange) continue
    rows.push({
      symbol,
      exchange,
      quote: readQuoteValues(item.data),
      error: asText(item.error) ?? undefined,
      nearMonthOf: nearMonthOf(snapshot.nearMonths, symbol, exchange)?.from,
    })
  }
  return {
    rows: withIds(rows, (row) => `${row.exchange}:${row.symbol}`),
    omitted: nonZero(snapshot.data.results_omitted) ?? 0,
    notices: readNotices(snapshot.data.notices),
  }
}

export interface DepthData extends Instrument {
  quote: QuoteValues
  bids: DepthRow[]
  asks: DepthRow[]
  totalBuy?: number
  totalSell?: number
  notices: string[]
}

/** The `depth` answer, or `null` when it names no instrument. */
export function readDepthData(snapshot: Snapshot): DepthData | null {
  const instrument = instrumentOf(snapshot.data, snapshot.args)
  if (!instrument) return null
  const book = asRecord(snapshot.data.depth) ?? {}
  return {
    ...instrument,
    quote: readQuoteValues(book) ?? {},
    bids: parseLevels(book.bids),
    asks: parseLevels(book.asks),
    totalBuy: nonZero(book.totalbuyqty ?? book.total_buy_quantity),
    totalSell: nonZero(book.totalsellqty ?? book.total_sell_quantity),
    notices: readNotices(snapshot.data.notices),
  }
}

// ---------------------------------------------------------------------------
// Account reads
// ---------------------------------------------------------------------------

/** Most rows of a book a card lists. */
export const MAX_BOOK_ROWS = 50

function currencyOf(data: Record<string, unknown>): string {
  return asText(data.currency)?.toUpperCase() ?? 'INR'
}

function amount(value: unknown): number | undefined {
  return asNumber(value) ?? undefined
}

export interface FundsData {
  currency: string
  availableCash?: number
  collateral?: number
  usedMargin?: number
  realised?: number
  unrealised?: number
}

/** The `funds` answer, or `null` when it carries no funds object. */
export function readFunds(snapshot: Snapshot): FundsData | null {
  const funds = asRecord(snapshot.data.funds)
  if (!funds) return null
  return {
    currency: currencyOf(snapshot.data),
    availableCash: amount(funds.availablecash),
    collateral: amount(funds.collateral),
    usedMargin: amount(funds.utiliseddebits),
    realised: amount(funds.m2mrealized),
    unrealised: amount(funds.m2munrealized),
  }
}

/** A book's rows as the card lists them, with how many the answer held in all. */
export interface Book<Row> {
  rows: Row[]
  total: number
  /** Rows in the book that are not listed: dropped by the server, or past `MAX_BOOK_ROWS`. */
  omitted: number
  currency: string
}

function readBook<Row extends { id: string }>(
  snapshot: Snapshot,
  key: string,
  readRow: (row: Record<string, unknown>) => Omit<Row, 'id'> | null,
  idOf: (row: Omit<Row, 'id'>) => string
): Book<Row> | null {
  const list = snapshot.data[key]
  if (!Array.isArray(list)) return null
  const read: Array<Omit<Row, 'id'>> = []
  for (const entry of list) {
    const item = asRecord(entry)
    const row = item ? readRow(item) : null
    if (row) read.push(row)
  }
  const rows = withIds(read, idOf) as Row[]
  const shown = rows.slice(0, MAX_BOOK_ROWS)
  const dropped = nonZero(snapshot.data.rows_omitted) ?? 0
  const total = Math.max(asNumber(snapshot.data.count) ?? 0, rows.length + dropped)
  return {
    rows: shown,
    total,
    omitted: total - shown.length,
    currency: currencyOf(snapshot.data),
  }
}

export interface PositionRow {
  /** A stable key: the instrument and product, with a count when they repeat. */
  id: string
  symbol: string
  exchange?: string
  product?: string
  quantity?: number
  average?: number
  ltp?: number
  pnl?: number
}

/** The `positions` answer, or `null` when it carries no list. */
export function readPositions(snapshot: Snapshot): Book<PositionRow> | null {
  return readBook<PositionRow>(
    snapshot,
    'positions',
    (row) => {
      const symbol = asText(row.symbol)?.toUpperCase()
      if (!symbol) return null
      return {
        symbol,
        exchange: asText(row.exchange)?.toUpperCase(),
        product: asText(row.product)?.toUpperCase(),
        quantity: amount(row.quantity),
        average: nonZero(row.average_price),
        ltp: nonZero(row.ltp),
        pnl: amount(row.pnl),
      }
    },
    instrumentRowId
  )
}

function instrumentRowId(row: Omit<PositionRow, 'id'>): string {
  return `${row.exchange ?? ''}:${row.symbol}:${row.product ?? ''}`
}

export interface HoldingRow extends PositionRow {
  pnlPercent?: number
}

export interface HoldingsData extends Book<HoldingRow> {
  value?: number
  invested?: number
  pnl?: number
  pnlPercent?: number
}

/** The `holdings` answer, or `null` when it carries no list. */
export function readHoldings(snapshot: Snapshot): HoldingsData | null {
  const book = readBook<HoldingRow>(
    snapshot,
    'holdings',
    (row) => {
      const symbol = asText(row.symbol)?.toUpperCase()
      if (!symbol) return null
      return {
        symbol,
        exchange: asText(row.exchange)?.toUpperCase(),
        product: asText(row.product)?.toUpperCase(),
        quantity: amount(row.quantity),
        average: nonZero(row.average_price),
        ltp: nonZero(row.ltp),
        pnl: amount(row.pnl),
        pnlPercent: amount(row.pnlpercent),
      }
    },
    instrumentRowId
  )
  if (!book) return null
  const totals = asRecord(snapshot.data.statistics) ?? {}
  return {
    ...book,
    value: amount(totals.totalholdingvalue),
    invested: amount(totals.totalinvvalue),
    pnl: amount(totals.totalprofitandloss),
    pnlPercent: amount(totals.totalpnlpercentage),
  }
}

export interface OrderRow {
  /** A stable key: the broker's order id, else what the order is, with a count when it repeats. */
  id: string
  orderId?: string
  symbol: string
  exchange?: string
  side?: string
  quantity?: number
  price?: number
  priceType?: string
  status?: string
  time?: string
}

const TIME_OF_DAY = /\b(\d{1,2}:\d{2}(?::\d{2})?)\b/
const IST_OFFSET_MS = 330 * 60 * 1000

/**
 * The time of day an order was placed, as written: brokers send `timestamp` as
 * text in several layouts, or as an epoch.
 */
export function orderTime(value: unknown): string | undefined {
  if (typeof value === 'number' && Number.isFinite(value) && value > 0) {
    const ms = value >= MILLISECOND_FLOOR ? value : value * 1000
    return new Date(ms + IST_OFFSET_MS).toISOString().slice(11, 19)
  }
  const text = asText(value)
  if (!text) return undefined
  return TIME_OF_DAY.exec(text)?.[1] ?? text
}

/** The `order_book` answer, or `null` when it carries no list. */
export function readOrders(snapshot: Snapshot): Book<OrderRow> | null {
  return readBook<OrderRow>(
    snapshot,
    'orders',
    (row) => {
      const symbol = asText(row.symbol)?.toUpperCase()
      if (!symbol) return null
      return {
        orderId: asText(row.orderid) ?? undefined,
        symbol,
        exchange: asText(row.exchange)?.toUpperCase(),
        side: asText(row.action)?.toUpperCase(),
        quantity: amount(row.quantity),
        price: amount(row.price),
        priceType: asText(row.pricetype)?.toUpperCase(),
        status: asText(row.order_status)?.toLowerCase(),
        time: orderTime(row.timestamp),
      }
    },
    (row) =>
      row.orderId ?? `${row.exchange ?? ''}:${row.symbol}:${row.side ?? ''}:${row.time ?? ''}`
  )
}
