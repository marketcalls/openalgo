/**
 * How a view's Chart names what it plots: which x column holds moments and how
 * they are named on the Indian clock, and each series in words.
 */

import {
  formatDateTimeIst,
  formatIstLabel,
  type IstLabelStyle,
  istDayNumber,
  istWallClockMs,
  istYear,
} from '../trading/format.ts'

const DAY_MS = 86_400_000
const EPOCH_SECONDS: readonly [number, number] = [1e9, 1e10]
const EPOCH_MILLIS: readonly [number, number] = [1e12, 1e13]
/**
 * The words of a field that make its numbers moments, each a whole word of
 * the field: `t` and `open_time` name moments, `amt` does not. A number is
 * read as a moment only in a field so named: market caps and turnover in
 * rupees fall in the same range as epoch seconds and milliseconds.
 */
const MOMENT_WORDS = new Set(['t', 'dt', 'time', 'timestamp', 'date', 'datetime', 'ts', 'epoch'])
const ISO_MOMENT =
  /^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?$/

/** The largest value a chart draws: past it, padding and stacking would overflow. */
const PLOTTABLE = 1e300

/** Whether a value can be drawn: finite, and small enough to pad, stack and scale. */
export function plottable(value: number): boolean {
  return Number.isFinite(value) && Math.abs(value) <= PLOTTABLE
}

function inRange(values: readonly unknown[], [low, high]: readonly [number, number]): boolean {
  return values.every((value) => typeof value === 'number' && value >= low && value < high)
}

function isoMoment(value: unknown): number | null {
  if (typeof value !== 'string') return null
  const text = value.trim()
  const match = ISO_MOMENT.exec(text)
  if (!match) return null
  const [, year, month, day, hours, minutes, seconds, zone] = match
  if (zone) {
    const offset = zone === 'Z' ? zone : `${zone.slice(0, 3)}:${zone.slice(-2)}`
    const ms = Date.parse(`${text.slice(0, text.length - zone.length).replace(' ', 'T')}${offset}`)
    return Number.isFinite(ms) ? ms : null
  }
  return istWallClockMs(
    Number(year),
    Number(month),
    Number(day),
    Number(hours ?? 0),
    Number(minutes ?? 0),
    Number(seconds ?? 0)
  )
}

/**
 * Each value as epoch milliseconds when the whole column holds moments: ISO
 * dates and times in any column, or epoch seconds or milliseconds in a column
 * whose field names a moment. A time without a zone is read on the Indian
 * clock, and a bare date as that calendar day. Null for any other column.
 */
export function readMoments(values: readonly unknown[], field: string): number[] | null {
  if (values.length === 0) return null
  if (fieldWords(field).some((word) => MOMENT_WORDS.has(word.toLowerCase()))) {
    if (inRange(values, EPOCH_SECONDS)) return values.map((value) => (value as number) * 1000)
    if (inRange(values, EPOCH_MILLIS)) return values.map((value) => value as number)
  }
  const moments = values.map(isoMoment)
  return moments.every((ms): ms is number => ms !== null) ? moments : null
}

function extent(values: readonly number[]): [number, number] {
  let low = Number.POSITIVE_INFINITY
  let high = Number.NEGATIVE_INFINITY
  for (const value of values) {
    if (value < low) low = value
    if (value > high) high = value
  }
  return [low, high]
}

/** The longest span across a new year whose moments are still named by their day. */
const SEASON_MS = 92 * DAY_MS

/**
 * Within one Indian day a moment is its time, and within one calendar year
 * its day. A span that crosses into a new year names the year: by day and
 * year over a few months, else by month and year.
 */
export function momentStyle(moments: readonly number[]): IstLabelStyle {
  const [first, last] = extent(moments)
  if (istDayNumber(first) === istDayNumber(last)) return 'clock'
  if (istYear(first) === istYear(last)) return 'day'
  return last - first <= SEASON_MS ? 'date' : 'month'
}

/** The x of a chart: the short label under each row, and the full name its hover shows. */
export interface CategoryAxis {
  ticks: string[]
  names: string[]
  moments: number[] | null
}

export function categoryAxis(values: readonly unknown[], field: string): CategoryAxis {
  const moments = readMoments(values, field)
  if (!moments) {
    const names = values.map((value) =>
      value === null || value === undefined ? '' : String(value)
    )
    return { ticks: names, names, moments: null }
  }
  const style = momentStyle(moments)
  const timed = moments.some((ms) => (ms - istWallClockMs(1970, 1, 1)) % DAY_MS !== 0)
  return {
    ticks: moments.map((ms) => formatIstLabel(ms, style)),
    names: moments.map((ms) => (timed ? formatDateTimeIst(ms) : formatIstLabel(ms, 'date'))),
    moments,
  }
}

/** Words a trader writes in capitals, or spells their own way. */
const SPELLED: Record<string, string> = {
  atm: 'ATM',
  ce: 'CE',
  ema: 'EMA',
  gex: 'GEX',
  iv: 'IV',
  ltp: 'LTP',
  macd: 'MACD',
  oi: 'OI',
  pcr: 'PCR',
  pe: 'PE',
  pnl: 'P&L',
  rsi: 'RSI',
  sma: 'SMA',
  vwap: 'VWAP',
}

/** The words of a field name: `call_oi` is call and oi, `openTime` open and Time. */
function fieldWords(field: string): string[] {
  return field
    .replace(/([a-z0-9])([A-Z])/g, '$1 $2')
    .split(/[\s_-]+/)
    .filter(Boolean)
}

/**
 * A series' name in the legend and the hover: the label the view gave it, or
 * else its field in words, so `call_oi` reads Call OI and `value` Value.
 */
export function seriesName(field: string, label?: unknown): string {
  if (typeof label === 'string' && label.trim()) return label.trim()
  const words = fieldWords(field)
  if (words.length === 0) return field
  return words
    .map((word) => SPELLED[word.toLowerCase()] ?? word[0].toUpperCase() + word.slice(1))
    .join(' ')
}

/** A Chart's arguments as a view writes them: the library's, and the series' labels. */
export interface ViewChartArgs {
  type?: string
  data?: unknown
  x?: string | null
  series?: string[] | null
  format?: string | null
  stacked?: boolean | null
  height?: number | null
  labels?: string[] | null
}

/** A Chart's arguments as the library's Chart takes them. */
export interface LibraryChartArgs {
  type: string
  data: Array<Record<string, string | number | null>>
  x?: string
  series?: string[]
  format?: string
  stacked?: boolean
  height?: number
}

type Row = Record<string, unknown>

function rowsOf(data: unknown): Row[] {
  return Array.isArray(data)
    ? data.filter(
        (row): row is Row => typeof row === 'object' && row !== null && !Array.isArray(row)
      )
    : []
}

/** The x column: the one the view named, or else the first text column, as the library picks it. */
function categoryOf(rows: Row[], x: unknown): string {
  if (typeof x === 'string' && x) return x
  const first = rows[0] ?? {}
  const keys = Object.keys(first)
  return keys.find((key) => typeof first[key] === 'string') ?? keys[0] ?? ''
}

/** The value columns: the ones the view named, or else every number column but x. */
function seriesOf(rows: Row[], category: string, series: unknown): string[] {
  if (Array.isArray(series) && series.length > 0)
    return series.filter((field): field is string => typeof field === 'string' && field !== '')
  const first = rows[0] ?? {}
  return Object.keys(first).filter((key) => key !== category && typeof first[key] === 'number')
}

function numberOf(value: unknown): number | null {
  if (typeof value === 'number') return plottable(value) ? value : null
  if (typeof value !== 'string' || !value.trim()) return null
  const parsed = Number(value)
  return plottable(parsed) ? parsed : null
}

/** The x text of each row: a moment on the Indian clock, short where every row stays distinct. */
function categoryText(values: readonly unknown[], field: string): Array<string | number> {
  const axis = categoryAxis(values, field)
  if (!axis.moments) {
    return values.map((value, index) => (typeof value === 'number' ? value : axis.names[index]))
  }
  return new Set(axis.ticks).size === axis.ticks.length ? axis.ticks : axis.names
}

/**
 * The library Chart's arguments for a view's Chart: the same chart, with each
 * series named by its label or its field in words (the legend and the hover
 * read the key), a column of moments named on the Indian clock rather than as
 * epoch numbers or ISO text, and figures written as text read as numbers.
 */
export function libraryChartArgs(args: ViewChartArgs): LibraryChartArgs {
  const rows = rowsOf(args.data)
  const category = categoryOf(rows, args.x)
  const fields = seriesOf(rows, category, args.series)
  const labels = Array.isArray(args.labels) ? args.labels : []
  const named = fields.map((field, index) => seriesName(field, labels[index]))
  const distinct = new Set([category, ...named]).size === named.length + 1
  const keys = distinct ? named : fields
  const scatter = args.type === 'scatter'
  const xs = scatter
    ? rows.map((row) => numberOf(row[category]))
    : categoryText(
        rows.map((row) => row[category]),
        category
      )
  const data = rows.map((row, index) => {
    const out: Record<string, string | number | null> = { [category]: xs[index] ?? null }
    fields.forEach((field, at) => {
      out[keys[at]] = numberOf(row[field])
    })
    return out
  })
  const shaped: LibraryChartArgs = { type: args.type ?? 'bar', data, x: category, series: keys }
  if (typeof args.format === 'string') shaped.format = args.format
  if (typeof args.stacked === 'boolean') shaped.stacked = args.stacked
  if (typeof args.height === 'number') shaped.height = args.height
  return shaped
}
