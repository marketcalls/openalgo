import type { DepthRow } from '../spec'
import {
  dayMove,
  type Instrument,
  type QuoteValues,
  readDepthData,
  readQuoteData,
  readWatchlist,
  type Snapshot,
} from './snapshotSpec'

/** Most instruments one live card streams, as the server's live card allows. */
export const MAX_LIVE_INSTRUMENTS = 12

const DERIVATIVE_EXCHANGES: ReadonlySet<string> = new Set([
  'NFO',
  'BFO',
  'CDS',
  'BCD',
  'MCX',
  'NCDEX',
  'NCO',
])

const INDEX_SUFFIX = '_INDEX'
const IST_OFFSET_MS = 330 * 60 * 1000

type Row = Record<string, unknown> & Instrument

interface Refused extends Instrument {
  reason?: string
}

/** Epoch milliseconds as an ISO timestamp on the Indian clock, with its offset. */
export function istTimestamp(ms: number): string {
  return `${new Date(ms + IST_OFFSET_MS).toISOString().slice(0, 19)}+05:30`
}

function seedOf(quote: QuoteValues, bid = quote.bid, ask = quote.ask) {
  return {
    ltp: quote.ltp,
    open: quote.open,
    high: quote.high,
    low: quote.low,
    prev_close: quote.prevClose,
    volume: quote.volume,
    bid,
    ask,
    oi: quote.oi,
  }
}

function instrumentRow(instrument: Instrument, quote: QuoteValues | null): Row {
  const { symbol, exchange } = instrument
  const isIndex = exchange.endsWith(INDEX_SUFFIX)
  const move = dayMove(quote)
  return {
    symbol,
    exchange,
    calendar_exchange: isIndex ? exchange.slice(0, -INDEX_SUFFIX.length) : exchange,
    is_index: isIndex,
    is_derivative: DERIVATIVE_EXCHANGES.has(exchange),
    ...(quote
      ? { seed: seedOf(quote), change: move.change, change_percent: move.changePercent }
      : { unavailable: { seed: 'the snapshot carried no quote for this instrument' } }),
  }
}

function levels(rows: DepthRow[]) {
  return rows.map((row) => ({ price: row.price, quantity: row.quantity }))
}

function cardSpec(
  snapshot: Snapshot,
  mode: 'Quote' | 'Depth',
  instruments: Row[],
  extra: { refused?: Refused[]; notices?: string[] } = {}
): Record<string, unknown> {
  return {
    mode,
    currency: 'INR',
    account_mode: snapshot.analyze ? 'analyze' : 'live',
    as_of: snapshot.takenAt === undefined ? undefined : istTimestamp(snapshot.takenAt),
    timezone: 'Asia/Kolkata',
    instruments,
    subscribe: instruments.map(({ symbol, exchange }) => ({ symbol, exchange })),
    market: { known: false, exchanges: [] },
    ...(extra.refused?.length ? { refused: extra.refused } : {}),
    ...(extra.notices?.length ? { notices: extra.notices } : {}),
  }
}

/**
 * The `live_quotes` spec that streams what a snapshot shows, for the realtime
 * card to take its place: Quote mode for a quote or a watchlist, Depth mode for
 * a depth ladder.
 *
 * The browser has no market calendar here, so the spec says the session is
 * unknown and the realtime card says nothing about it.
 *
 * @param snapshot - The snapshot, read.
 * @returns The spec, or `null` for a read with no instrument to stream.
 */
export function liveQuotesSpec(snapshot: Snapshot): Record<string, unknown> | null {
  if (snapshot.read === 'quotes') {
    const data = readQuoteData(snapshot)
    return data ? cardSpec(snapshot, 'Quote', [instrumentRow(data, data.quote)]) : null
  }
  if (snapshot.read === 'depth') {
    const data = readDepthData(snapshot)
    if (!data) return null
    const row: Row = {
      ...instrumentRow(data, data.quote),
      seed: seedOf(data.quote, data.bids[0]?.price, data.asks[0]?.price),
    }
    if (data.bids.length > 0 || data.asks.length > 0) {
      row.depth = {
        bids: levels(data.bids),
        asks: levels(data.asks),
        total_buy_quantity: data.totalBuy,
        total_sell_quantity: data.totalSell,
      }
    }
    return cardSpec(snapshot, 'Depth', [row])
  }
  if (snapshot.read === 'multi_quotes') {
    const data = readWatchlist(snapshot)
    if (!data) return null
    const quoted = data.rows.filter((row) => row.quote !== null && row.error === undefined)
    if (quoted.length === 0) return null
    const streamed = quoted.slice(0, MAX_LIVE_INSTRUMENTS)
    const left = quoted.length - streamed.length
    return cardSpec(
      snapshot,
      'Quote',
      streamed.map((row) => instrumentRow(row, row.quote)),
      {
        refused: data.rows
          .filter((row) => row.error !== undefined)
          .map(({ symbol, exchange, error }) => ({ symbol, exchange, reason: error })),
        notices:
          left > 0
            ? [
                `A live card streams at most ${MAX_LIVE_INSTRUMENTS} instruments, so ${left} more from the snapshot are not on it.`,
              ]
            : [],
      }
    )
  }
  return null
}
