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
} from '../trading/format.ts'

const DAY_MS = 86_400_000
/** Epoch seconds from September 2001 to 2286: no price, strike or count a chart's x holds. */
const EPOCH_SECONDS: readonly [number, number] = [1e9, 1e10]
const EPOCH_MILLIS: readonly [number, number] = [1e12, 1e13]
const ISO_MOMENT =
  /^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?$/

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
 * Each value as epoch milliseconds when the whole column holds moments: epoch
 * seconds or milliseconds, or ISO dates and times. A time without a zone is
 * read on the Indian clock, and a bare date as that calendar day. Null for any
 * other column.
 */
export function readMoments(values: readonly unknown[]): number[] | null {
  if (values.length === 0) return null
  if (inRange(values, EPOCH_SECONDS)) return values.map((value) => (value as number) * 1000)
  if (inRange(values, EPOCH_MILLIS)) return values.map((value) => value as number)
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

/** Within one Indian day a moment is its time, within a year its day, across years its month. */
export function momentStyle(moments: readonly number[]): IstLabelStyle {
  const [first, last] = extent(moments.map(istDayNumber))
  if (first === last) return 'clock'
  return last - first <= 366 ? 'day' : 'month'
}

/** The x of a chart: the short label under each row, and the full name its hover shows. */
export interface CategoryAxis {
  ticks: string[]
  names: string[]
  moments: number[] | null
}

export function categoryAxis(values: readonly unknown[]): CategoryAxis {
  const moments = readMoments(values)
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
 * next: every n-th label, n as small as fits. A run of equal labels, the days
 * of an intraday series, is named once, at its first row. A label is moved in
 * from the chart's edge rather than cut there.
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
  const placed = (index: number): ShownTick & { left: number; right: number } => {
    const span = labelWidth(labels[index])
    const left = Math.min(Math.max(centreOf(index) - span / 2, 0), Math.max(0, width - span))
    return { index, x: left + span / 2, left, right: left + span }
  }
  const strip = ({ index, x }: ShownTick): ShownTick => ({ index, x })
  for (let step = 1; step <= starts.length; step += 1) {
    const picked = starts.filter((_, order) => order % step === 0).map(placed)
    const apart = picked.every(
      (tick, order) => order === 0 || tick.left >= picked[order - 1].right + LABEL_GAP_PX
    )
    if (apart) return picked.map(strip)
  }
  return starts.slice(0, 1).map(placed).map(strip)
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

function multiplesOf(step: number, low: number, high: number): number[] {
  const inverse = step < 1 ? Math.round(1 / step) : 0
  const at = (k: number) => (inverse ? k / inverse : k * step)
  const first = Math.ceil(low / step - 1e-9)
  const last = Math.floor(high / step + 1e-9)
  if (!(last - first < 100)) return []
  const ticks: number[] = []
  for (let k = first; k <= last; k += 1) ticks.push(at(k) || 0)
  return ticks
}

/** How much a fitted axis leaves above and below its data, as a share of the data's range. */
const FIT_PADDING = 0.08

/**
 * The value axis for `values`, with about `count` ticks, always some span
 * wide: no values, or only zeros, give 0 to 1, and one flat value a little
 * room either side.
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
  const finite = values.filter(Number.isFinite)
  const [min, max] = finite.length > 0 ? extent(finite) : [0, 0]
  if (fromZero) {
    const low = Math.min(0, min)
    const high = Math.max(0, max) === low ? low + 1 : Math.max(0, max)
    const step = niceStep(high - low, count)
    const niceLow = Math.floor(low / step + 1e-9) * step || 0
    const niceHigh = Math.ceil(high / step - 1e-9) * step
    return { low: niceLow, high: niceHigh, step, ticks: multiplesOf(step, niceLow, niceHigh) }
  }
  const pad = min === max ? Math.abs(min) * 0.02 || 1 : (max - min) * FIT_PADDING
  let low = min - pad
  let high = max + pad
  if (min >= 0 && low < 0) low = 0
  if (max <= 0 && high > 0) high = 0
  if (!(high > low && Number.isFinite(high - low))) [low, high] = [0, 1]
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

/**
 * How a value axis writes its ticks: Indian grouping (80,000), or lakh and
 * crore (12L, 1.25Cr) where that keeps a tick short, never K or M. One unit
 * and one count of decimals for the whole axis, enough to tell its ticks
 * apart: a unit that would need more than 2 decimals is not used.
 */
export function axisNumber(scale: Pick<ValueScale, 'step' | 'ticks'>): (value: number) => string {
  const top = extent(scale.ticks.map(Math.abs))[1]
  const [unit, suffix] = UNITS.find(
    ([size, , from]) => top >= from && scale.step / size >= 0.01 - 1e-12
  ) ?? [1, '']
  const decimals = Math.min(4, Math.max(0, -Math.floor(Math.log10(scale.step / unit) + 1e-9)))
  return (value) => {
    if (value === 0) return '0'
    return `${formatIndian(value / unit, decimals)}${suffix}`
  }
}

/** A value as the hover shows it: whole numbers whole, others to 2 decimals, or 4 under 1. */
export function valueText(value: number): string {
  if (Number.isInteger(value)) return formatIndian(value, 0)
  if (Math.abs(value) >= 1) return formatIndian(value, 2)
  return formatIndian(value, 4).replace(/\.?0+$/, '')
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

/**
 * A series' name in the legend and the hover: the label the view gave it, or
 * else its field in words, so `call_oi` reads Call OI and `value` Value.
 */
export function seriesName(field: string, label?: unknown): string {
  if (typeof label === 'string' && label.trim()) return label.trim()
  const words = field
    .replace(/([a-z0-9])([A-Z])/g, '$1 $2')
    .split(/[\s_-]+/)
    .filter(Boolean)
  if (words.length === 0) return field
  return words
    .map((word) => SPELLED[word.toLowerCase()] ?? word[0].toUpperCase() + word.slice(1))
    .join(' ')
}
