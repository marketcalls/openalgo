/**
 * The axes a view's Chart is drawn with: which x column holds moments and how
 * they are named on the Indian clock, which x labels have room, where the
 * value axis starts, and how an axis writes a number.
 */

import {
  formatDateTimeIst,
  formatIndian,
  formatIstLabel,
  type IstLabelStyle,
  istDayNumber,
  istWallClockMs,
  istYear,
  writtenDecimals,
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

/** The width of an axis label at the chart's 11px type, in px, a little generous. */
export function labelWidth(text: string): number {
  return text.length * 6.5
}

const LABEL_GAP_PX = 12

/** An x label that is drawn: its row, and the centre of its text in px from the chart's left. */
export interface ShownTick {
  index: number
  x: number
}

/**
 * The x labels that are drawn, so that each one is whole and none touches the
 * next: every n-th label, n chosen once from the widest label and the room
 * between labels, and any label that would still touch the one before left
 * out. A run of equal labels, the days of an intraday series, is named once,
 * at its first row. A label is moved in from the chart's edge rather than cut
 * there.
 *
 * @param centreOf - Where a row sits on the x axis, in px from the chart's left.
 * @param width - The chart's width in px.
 */
export function shownTicks(
  labels: readonly string[],
  centreOf: (index: number) => number,
  width: number
): ShownTick[] {
  const starts = labels.flatMap((label, index) =>
    label && (index === 0 || label !== labels[index - 1]) ? [index] : []
  )
  if (starts.length === 0) return []
  const widest = starts.reduce((most, index) => Math.max(most, labelWidth(labels[index])), 0)
  const room =
    starts.length > 1
      ? (centreOf(starts[starts.length - 1]) - centreOf(starts[0])) / (starts.length - 1)
      : 0
  const stride = room > 0 ? Math.max(1, Math.ceil((widest + LABEL_GAP_PX) / room)) : 1
  const shown: ShownTick[] = []
  let reach = Number.NEGATIVE_INFINITY
  for (let order = 0; order < starts.length; order += stride) {
    const index = starts[order]
    const span = labelWidth(labels[index])
    const left = Math.min(Math.max(centreOf(index) - span / 2, 0), Math.max(0, width - span))
    if (left < reach) continue
    shown.push({ index, x: left + span / 2 })
    reach = left + span + LABEL_GAP_PX
  }
  return shown
}

/** A value axis: its domain and the round values ticked on it. */
export interface ValueScale {
  low: number
  high: number
  step: number
  ticks: number[]
}

function niceStep(span: number, count: number): number {
  const raw = span / Math.max(1, count)
  if (!(raw > 0) || !Number.isFinite(raw)) return 1
  const power = 10 ** Math.floor(Math.log10(raw))
  const error = raw / power
  if (error >= Math.sqrt(50)) return 10 * power
  if (error >= Math.sqrt(10)) return 5 * power
  if (error >= Math.sqrt(2)) return 2 * power
  return power
}

/** More ticks than any axis draws: a domain that asks for more is not ticked. */
const MAX_TICKS = 50

/** The multiples of `step` from `low` to `high`, counted out by index so the loop always ends. */
function multiplesOf(step: number, low: number, high: number): number[] {
  const first = Math.ceil(low / step - 1e-9)
  const last = Math.floor(high / step + 1e-9)
  if (!Number.isSafeInteger(first) || !Number.isSafeInteger(last)) return []
  const count = last - first + 1
  if (count < 1 || count > MAX_TICKS) return []
  const inverse = step < 1 ? Math.round(1 / step) : 0
  return Array.from({ length: count }, (_, offset) => {
    const k = first + offset
    return (inverse ? k / inverse : k * step) || 0
  })
}

/** How much a fitted axis leaves above and below its data, as a share of the data's range. */
const FIT_PADDING = 0.08
/** Values this close, relative to their size, are one flat value: the gap between them is float noise. */
const FLAT = 1e-9

/** Whether `low` and `high` are one value: their gap is float noise, or too small to draw. */
function flatBetween(low: number, high: number): boolean {
  return high - low <= Math.max(Number.EPSILON, Math.max(Math.abs(low), Math.abs(high)) * FLAT)
}

/**
 * The value axis for `values`, with about `count` ticks, always some span
 * wide: no values, or only zeros, give 0 to 1, and one flat value a little
 * room either side. Values too close to tell apart are one flat value, and
 * values past {@link plottable} are left out.
 *
 * `fromZero` keeps 0 on the axis and ends it on round values, for bars and
 * stacked areas, which are read from their baseline. Otherwise the axis fits
 * the data with some padding, and only crosses 0 when the data does.
 */
export function valueScale(
  values: readonly number[],
  count: number,
  fromZero: boolean
): ValueScale {
  const drawn = values.filter(plottable)
  const [min, max] = drawn.length > 0 ? extent(drawn) : [0, 0]
  if (fromZero) {
    const low = Math.min(0, min)
    const top = Math.max(0, max)
    const high = flatBetween(low, top) ? low + 1 : top
    const step = niceStep(high - low, count)
    const niceLow = Math.floor(low / step + 1e-9) * step || 0
    const niceHigh = Math.ceil(high / step - 1e-9) * step
    return { low: niceLow, high: niceHigh, step, ticks: multiplesOf(step, niceLow, niceHigh) }
  }
  const room = Math.max(Math.abs(min), Math.abs(max)) * 0.02
  const flatPad = room > Number.EPSILON ? room : 1
  const pad = flatBetween(min, max) ? flatPad : (max - min) * FIT_PADDING
  let low = min - pad
  let high = max + pad
  if (min >= 0 && low < 0) low = 0
  if (max <= 0 && high > 0) high = 0
  if (!(high > low)) [low, high] = [0, 1]
  const step = niceStep(high - low, count)
  return { low, high, step, ticks: multiplesOf(step, low, high) }
}

const LAKH = 1e5
const CRORE = 1e7

/** Each short unit, and the largest tick from which an axis uses it: 10,00,000 is already 9 characters. */
const UNITS: ReadonlyArray<readonly [number, string, number]> = [
  [CRORE, 'Cr', CRORE],
  [LAKH, 'L', 10 * LAKH],
]

/** The most decimals a chart writes: past 12, a tick or a value is float noise. */
const MAX_DECIMALS = 12

/**
 * How a value axis writes its ticks: Indian grouping (80,000), or lakh and
 * crore (12L, 1.25Cr) where that keeps a tick short, never K or M. One unit
 * for the whole axis, and the decimals its step needs, so every tick reads
 * apart: 0.0000120 and 0.0000122. A unit that would need more than 2
 * decimals is not used.
 */
export function axisNumber(scale: Pick<ValueScale, 'step' | 'ticks'>): (value: number) => string {
  const top = extent(scale.ticks.map(Math.abs))[1]
  const [unit, suffix] = UNITS.find(
    ([size, , from]) => top >= from && scale.step / size >= 0.01 - 1e-12
  ) ?? [1, '']
  const decimals = Math.min(
    MAX_DECIMALS,
    Math.max(0, -Math.floor(Math.log10(scale.step / unit) + 1e-9))
  )
  return (value) => {
    if (value === 0) return '0'
    return `${formatIndian(value / unit, decimals)}${suffix}`
  }
}

/** Significant digits the hover keeps of a value under 1. */
const SMALL_DIGITS = 6

/**
 * A value as the hover shows it, at its own precision: whole numbers whole,
 * others with 2 to 4 decimals (397.50, 83.1225), and a value under 1 to 6
 * significant digits (0.00001234). Float noise past that is dropped.
 */
export function valueText(value: number): string {
  if (Number.isInteger(value)) return formatIndian(value, 0)
  const written = Math.min(writtenDecimals(value), MAX_DECIMALS)
  if (Math.abs(value) >= 1) {
    return formatIndian(value, Math.min(Math.max(written, 2), 4)).replace(/(\.\d\d\d*?)0+$/, '$1')
  }
  const significant = SMALL_DIGITS - 1 - Math.floor(Math.log10(Math.abs(value)))
  return formatIndian(value, Math.min(written, significant, MAX_DECIMALS)).replace(/\.?0+$/, '')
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
