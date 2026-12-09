/**
 * The interval grammar Historify's DuckDB store actually accepts.
 *
 * This exists because nothing on the server will tell you.
 * `/historify/api/historify-intervals` reports six tokens, sorted
 * lexicographically ("15m" < "1h" < "1m" < "30m" < "5m" < "D"), while
 * `/historify/api/data` never validates `interval` at all and happily serves
 * any multiple the parser understands. Driving a timeframe list from that route
 * would hide most of what works; passing a token it has not heard of returns an
 * empty 200 rather than an error.
 *
 * So the grammar is mirrored here from `database/historify_db.py:659-734`:
 *
 *     ^(\d+)([mhDWMQY])$     plus the bare letters D W M Q Y
 *
 * Case matters, and it is the trap in the whole scheme: lowercase `m` is
 * minutes, uppercase `M` is months.
 *
 * Daily multiples are aggregated from D storage. Month tokens remain uppercase
 * so a saved minute choice cannot turn into a month.
 */

/** The unit letters the store understands, with minutes and months distinct. */
export type IntervalUnit = 's' | 'm' | 'h' | 'D' | 'W' | 'M' | 'Q' | 'Y'

/** Which stored interval a token is served or aggregated from. */
export type SourceInterval = '1s' | '1m' | 'D'

export interface ParsedInterval {
  unit: IntervalUnit | 'D'
  value: number
  /** The stored interval this token needs in order to return anything. */
  source: SourceInterval
}

/** Units the stored-data custom builder offers. */
export const CUSTOM_UNITS: ReadonlyArray<{ value: IntervalUnit; label: string }> = [
  { value: 's', label: 'sec' },
  { value: 'm', label: 'min' },
  { value: 'h', label: 'hr' },
  { value: 'D', label: 'Day' },
  { value: 'W', label: 'Week' },
  { value: 'M', label: 'Month' },
  { value: 'Q', label: 'Qtr' },
  { value: 'Y', label: 'Year' },
]

/**
 * The standard timeframe pills, in time order.
 *
 * Hand-held rather than fetched, for the reason in the file header. Ordered by
 * duration, which the server's own sorted list is not.
 */
export const STANDARD_INTERVALS: readonly string[] = [
  '1s',
  '5s',
  '10s',
  '15s',
  '30s',
  '45s',
  '1m',
  '3m',
  '5m',
  '10m',
  '15m',
  '30m',
  '1h',
  '2h',
  '4h',
  'D',
  'W',
  'M',
  'Q',
  'Y',
]

const TOKEN = /^(\d+)([smhDWMQY])$/

/** Parse a token the way the server does, or null if it would return nothing. */
export function parseInterval(token: string): ParsedInterval | null {
  const raw = token?.trim()
  if (!raw) return null

  // The bare letters. `D` reads from storage; the rest aggregate from it.
  if (raw === 'D') return { unit: 'D', value: 1, source: 'D' }
  if (raw === 'W') return { unit: 'W', value: 1, source: 'D' }
  if (raw === 'M') return { unit: 'M', value: 1, source: 'D' }
  if (raw === 'Q') return { unit: 'Q', value: 1, source: 'D' }
  if (raw === 'Y') return { unit: 'Y', value: 1, source: 'D' }

  const match = TOKEN.exec(raw)
  if (!match) return null

  const value = Number(match[1])
  const unit = match[2] as IntervalUnit | 'D'
  if (!Number.isInteger(value) || value <= 0 || value > 100_000) return null

  if (unit === 's') return { unit, value, source: '1s' }
  if (unit === 'm' || unit === 'h') return { unit, value, source: '1m' }
  return { unit, value, source: 'D' }
}

/**
 * Build a token from the custom builder's two fields.
 *
 * Returns null rather than a broken token when the pair cannot be expressed,
 * so a caller cannot accidentally request something that answers with silence.
 */
export function composeInterval(value: number | string, unit: IntervalUnit): string | null {
  const n = Math.floor(Number(value))
  if (!Number.isFinite(n) || n <= 0) return null

  // A single week, month, quarter or year is the bare letter. `1W` also works
  // on the server, but the bare form is what the standard pills use and one
  // spelling per timeframe keeps saved layouts comparable.
  if (unit !== 's' && unit !== 'm' && unit !== 'h') {
    return n === 1 ? unit : `${n}${unit}`
  }
  return `${n}${unit}`
}

/** Whether a token is intraday, which decides IST handling and session logic. */
export function isIntradayInterval(token: string): boolean {
  const parsed = parseInterval(token)
  return parsed?.source === '1s' || parsed?.source === '1m'
}

/**
 * The stored intervals present for one symbol, from catalog rows.
 */
export function storedSources(intervals: Iterable<string>): Set<SourceInterval> {
  const found = new Set<SourceInterval>()
  for (const interval of intervals) {
    if (interval === '1s') found.add('1s')
    else if (interval === '1m') found.add('1m')
    else if (interval === 'D') found.add('D')
  }
  return found
}

/** Whether a token can return candles given what has been downloaded. */
export function isIntervalAvailable(token: string, stored: Set<SourceInterval>): boolean {
  const parsed = parseInterval(token)
  if (!parsed) return false
  if (stored.has(parsed.source)) return true
  // Minute/hour timeframes can also be aggregated from 1s when 1m wasn't separately downloaded
  if (parsed.source === '1m' && stored.has('1s')) return true
  return false
}

/** The standard pills worth showing for a symbol, given what it has stored. */
export function availableIntervals(stored: Set<SourceInterval>): string[] {
  return STANDARD_INTERVALS.filter((token) => isIntervalAvailable(token, stored))
}

/**
 * Why a timeframe cannot be drawn, written for a trader.
 *
 * Returns null when it can.
 */
export function unavailableReason(token: string, stored: Set<SourceInterval>): string | null {
  const parsed = parseInterval(token)
  if (!parsed) {
    return `${token} is not a timeframe this data store can build. Pick one from the list, or compose seconds, minutes, hours, weeks, months, quarters or years.`
  }
  if (isIntervalAvailable(token, stored)) return null

  if (parsed.source === '1s') {
    return 'This timeframe is built from 1 second data, which has not been recorded for this symbol yet. Use the Live Seconds Recorder first.'
  }
  if (parsed.source === '1m') {
    return 'This timeframe is built from 1 minute data, which has not been downloaded for this symbol. Download 1 minute data from Historify first.'
  }
  return 'Weekly, monthly, quarterly and yearly candles are built from daily data, which has not been downloaded for this symbol. Download daily data from Historify first.'
}
