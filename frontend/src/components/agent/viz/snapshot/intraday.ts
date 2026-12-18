import { useQuery } from '@tanstack/react-query'
import { readView, type ViewAnswer } from '@/lib/agent/viewData'
import { asNumber, asRecord } from '../spec'

/** How long one intraday series is reused before it is read again. */
export const INTRADAY_STALE_MS = 60_000

/** The fewest closes that make a line. */
const MIN_POINTS = 2

const IST_OFFSET_MS = 330 * 60 * 1000

/** The closes of the latest session, oldest first, and the price the line is coloured against. */
export interface IntradaySeries {
  closes: number[]
  reference: number | null
}

/** Calendar days a sparkline's read looks back for the latest session that traded. */
const LOOKBACK_DAYS = 7
const DAY_MS = 86_400_000

function istDate(ms: number): string {
  return new Date(ms + IST_OFFSET_MS).toISOString().slice(0, 10)
}

/**
 * The arguments of the `history` read a sparkline draws: the latest session
 * that traded up to the day of the snapshot, in five minute candles.
 *
 * @param symbol - The instrument.
 * @param exchange - Its exchange.
 * @param day - Epoch milliseconds on the day the line ends.
 */
export function intradayArgs(
  symbol: string,
  exchange: string,
  day: number
): Record<string, unknown> {
  return {
    symbol,
    exchange,
    interval: '5m',
    start_date: istDate(day - LOOKBACK_DAYS * DAY_MS),
    end_date: istDate(day),
    sessions: 1,
  }
}

function sessionOf(timestamp: unknown): string | null {
  if (typeof timestamp === 'string') {
    const day = timestamp.trim().slice(0, 10)
    return /^\d{4}-\d{2}-\d{2}$/.test(day) ? day : null
  }
  const epoch = asNumber(timestamp)
  if (epoch === null || epoch <= 0) return null
  return istDate(epoch >= 1e12 ? epoch : epoch * 1000)
}

/**
 * The series a `history` answer draws as a sparkline.
 *
 * Only the latest session's candles are kept, so an answer that spans more
 * than one session still draws the day the reference close belongs to.
 *
 * @param data - The answer's `data`: `{candles, reference_close, ...}`.
 * @returns The series, or `null` when it has too few closes for a line.
 */
export function intradaySeries(data: unknown): IntradaySeries | null {
  const root = asRecord(data)
  if (!root || !Array.isArray(root.candles)) return null
  const points: Array<{ close: number; session: string | null }> = []
  for (const entry of root.candles) {
    const candle = asRecord(entry)
    const close = candle ? asNumber(candle.close) : null
    if (candle && close !== null) points.push({ close, session: sessionOf(candle.timestamp) })
  }
  const last = points.at(-1)?.session ?? null
  const closes = points
    .filter((point) => last === null || point.session === last)
    .map((point) => point.close)
  if (closes.length < MIN_POINTS) return null
  return { closes, reference: asNumber(root.reference_close) }
}

function seriesOf(answer: ViewAnswer): IntradaySeries | null {
  return intradaySeries(answer.data)
}

/**
 * One instrument's intraday closes, read from the views route.
 *
 * @param conversationId - The saved chat the card is in.
 * @param symbol - The instrument.
 * @param exchange - Its exchange.
 * @param day - Epoch milliseconds on the day the line ends.
 * @param enabled - Whether the card is on screen.
 */
export function useIntradaySeries(
  conversationId: number,
  symbol: string,
  exchange: string,
  day: number,
  enabled: boolean
) {
  const args = intradayArgs(symbol, exchange, day)
  return useQuery({
    queryKey: ['agent-snapshot-intraday', conversationId, args],
    queryFn: () => readView(conversationId, 'history', args),
    select: seriesOf,
    enabled,
    staleTime: INTRADAY_STALE_MS,
    refetchOnWindowFocus: false,
    retry: false,
  })
}
