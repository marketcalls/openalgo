/**
 * Tick-size + price formatting for the chart-trading terminal, and the numbers
 * and moments on the /tools pages.
 *
 * All display uses toFixed (platform-independent) with decimals derived from the
 * instrument tick, plus manual Indian digit grouping — Intl 'en-IN' data and
 * minMove-based auto-precision both vary across OS/browser, which produced
 * different decimals on Windows vs macOS.
 */
import type { Config } from 'plotly.js'

/** The instrument tick, guarded against an implausibly coarse feed. */
export function tickSize(tick: number | undefined, refPrice: number): number {
  const t = Number(tick)
  if (!(t > 0)) return 0.05
  // A tick greater than ~1% of the price is impossible for a real instrument
  // (e.g. a ₹1 tick on a ₹23 stock, or a paise/rupee unit mismatch) and would
  // snap every order to a whole number — fall back to a valid 0.05.
  if (refPrice > 0 && t > refPrice * 0.01) return 0.05
  return t
}

const MAX_DECIMALS = 8

function decimalsOf(step: number): number {
  if (step >= 1) return 0
  let d = 0
  let v = step
  while (d < MAX_DECIMALS && Math.abs(v - Math.round(v)) > 1e-9) {
    v *= 10
    d++
  }
  return d
}

/** Decimals implied by the tick (0.05→2, 0.01→2, 0.1→1, 1→0), computed numerically. */
export function tickDecimals(tick: number | undefined, refPrice: number): number {
  return decimalsOf(tickSize(tick, refPrice))
}

/** Display decimals: tick-accurate, floored at 2 so every price shows ≥ 2 dp. */
export const priceDp = (tick: number | undefined, refPrice: number): number =>
  Math.max(2, tickDecimals(tick, refPrice))

/** Snap a price to the instrument tick. */
export function snapTick(price: number, tick: number | undefined, refPrice: number): number {
  const t = tickSize(tick, refPrice)
  return Number((Math.round(price / t) * t).toFixed(tickDecimals(tick, refPrice)))
}

/**
 * Indian digit grouping (12,34,567) of an integer string.
 *
 * Exported because a quantity is grouped the same way a price is, and the
 * agent's instrument card shows volume, open interest and position size. Intl
 * 'en-IN' is not an option for the reason at the top of this file.
 */
export function groupIndian(intStr: string): string {
  if (intStr.length <= 3) return intStr
  return `${intStr.slice(0, -3).replace(/\B(?=(\d{2})+(?!\d))/g, ',')},${intStr.slice(-3)}`
}

function groupFixed(n: number, decimals: number): string {
  const [ip, fp] = Number(n).toFixed(decimals).split('.')
  const neg = ip.startsWith('-')
  const grouped = groupIndian(neg ? ip.slice(1) : ip)
  return `${neg ? '-' : ''}${grouped}${fp ? `.${fp}` : ''}`
}

/** Fixed-decimal price with Indian grouping — byte-identical on every platform. */
export function fmtPrice(n: number, tick: number | undefined, refPrice: number): string {
  return groupFixed(n, priceDp(tick, refPrice))
}

const CURRENCY_TICK = 0.0025
const PAISE = 0.01
const QUOTE_TICKS: Readonly<Record<string, number>> = {
  CDS: CURRENCY_TICK,
  BCD: CURRENCY_TICK,
  NSE: PAISE,
  BSE: PAISE,
  NFO: PAISE,
  BFO: PAISE,
  MCX: PAISE,
  NCDEX: PAISE,
  NCO: PAISE,
  NSE_INDEX: PAISE,
  BSE_INDEX: PAISE,
  MCX_INDEX: PAISE,
}

/**
 * The step a price on `exchange` is quoted to, where the exchange fixes one:
 * 0.0025 for currency pairs on CDS and BCD, paise on the other Indian
 * exchanges. CRYPTO and an unknown exchange have none.
 */
export function quoteTick(exchange: string | null | undefined): number | undefined {
  return exchange ? QUOTE_TICKS[exchange] : undefined
}

const SIGNIFICANT_DIGITS = 4

/** The decimals a number is written with: 0.0025 has 4, 1.5e-7 has 8, 120 none. */
export function writtenDecimals(n: number): number {
  const [mantissa, exponent] = Math.abs(n).toString().split('e')
  const fraction = mantissa.split('.')[1]?.length ?? 0
  return Math.max(0, fraction - Number(exponent ?? 0))
}

/**
 * Decimals to show a price with, never to snap one. A tick gives its own
 * decimals, at least two, so a 0.0025 tick shows 0.1475 even on a price under
 * one. With no tick the reference price gives the decimals it is written with,
 * at least two, so XRPUSD at 2.1234 does not read 2.12, and a price under one
 * keeps at least four significant digits, so 0.00001234 does not read 0.00.
 * A price float arithmetic left long, such as 0.30000000000000004, is read to
 * twelve significant digits first. Never more than eight.
 */
export function shownDecimals(tick: number | undefined, reference: number): number {
  const step = Number(tick)
  if (step > 0) return Math.max(2, decimalsOf(step))
  const size = Number(Math.abs(reference).toPrecision(12))
  if (!(size > 0) || !Number.isFinite(size)) return 2
  const significant = size < 1 ? SIGNIFICANT_DIGITS - 1 - Math.floor(Math.log10(size)) : 0
  return Math.min(MAX_DECIMALS, Math.max(2, significant, writtenDecimals(size)))
}

/** A price to read, with {@link shownDecimals} and Indian grouping. */
export function fmtShownPrice(n: number, tick: number | undefined, reference: number): string {
  return groupFixed(n, shownDecimals(tick, reference))
}

/**
 * A number with a fixed count of decimals and Indian grouping: 25752.8 at 2 is
 * 25,752.80, -110000 at 0 is -1,10,000. A missing value is an empty string,
 * which a page renders the way it rendered an absent field before.
 */
export function formatIndian(n: number | null | undefined, decimals: number): string {
  if (n === null || n === undefined || !Number.isFinite(n)) return ''
  return groupFixed(n, decimals)
}

/**
 * A strike as it is listed: 25,750 or 292.5. Strikes are levels, not quotes,
 * so a whole one carries no decimals and a fractional one only those it has.
 */
export function formatStrike(strike: number | null | undefined): string {
  return formatIndian(strike, 2).replace(/\.?0+$/, '')
}

/** A percentage with a fixed count of decimals: 31.70%, so a column lines up. */
export function formatPercent(value: number | null | undefined, decimals: number): string {
  const body = formatIndian(value, decimals)
  return body ? `${body}%` : ''
}

/**
 * A ratio to two decimals, or a dash where it has no value: a put-call ratio
 * with no call open interest to divide by is null, and 0 would read as no puts.
 */
export function formatRatio(value: number | null | undefined): string {
  return formatIndian(value, 2) || '-'
}

const LAKH = 1e5
const CRORE = 1e7

/**
 * Open interest or gamma exposure in lakh and crore, the way it is said aloud:
 * 4.4L, -1.5Cr. Below a lakh the whole number is written out (85,000), because
 * 85K is not how an Indian reader says it.
 */
export function compactIndian(value: number): string {
  if (!Number.isFinite(value)) return ''
  const abs = Math.abs(value)
  if (Math.round(abs) === 0) return '0'
  const sign = value < 0 ? '-' : ''
  const lakhs = Number((abs / LAKH).toFixed(1))
  // Tested after rounding, so 99.97 lakh reads 1.0Cr rather than 100.0L.
  if (lakhs >= 100) return `${sign}${(abs / CRORE).toFixed(1)}Cr`
  if (Math.round(abs) >= LAKH) return `${sign}${lakhs.toFixed(1)}L`
  return formatIndian(value, 0)
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
// IST has kept +05:30 with no daylight saving since 1945, so a fixed offset
// gives the Indian clock on a device set to any zone, without Intl zone data.
const IST_OFFSET_MS = 330 * 60 * 1000
const pad2 = (n: number) => String(n).padStart(2, '0')

/** A moment as 07 Dec 2026, 10:15 on the Indian clock, whatever the device's zone. */
export function formatDateTimeIst(moment: Date | number): string {
  const ms = typeof moment === 'number' ? moment : moment.getTime()
  if (!Number.isFinite(ms)) return ''
  const ist = new Date(ms + IST_OFFSET_MS)
  const day = `${pad2(ist.getUTCDate())} ${MONTHS[ist.getUTCMonth()]} ${ist.getUTCFullYear()}`
  return `${day}, ${pad2(ist.getUTCHours())}:${pad2(ist.getUTCMinutes())}`
}

/**
 * How a chart names a moment on the Indian clock: `clock` 10:15, `day` 07 Dec,
 * `month` Dec 26, `date` 07 Dec 2026.
 */
export type IstLabelStyle = 'clock' | 'day' | 'month' | 'date'

export function formatIstLabel(ms: number, style: IstLabelStyle): string {
  if (!Number.isFinite(ms)) return ''
  const ist = new Date(ms + IST_OFFSET_MS)
  const month = MONTHS[ist.getUTCMonth()]
  const day = `${pad2(ist.getUTCDate())} ${month}`
  if (style === 'clock') return `${pad2(ist.getUTCHours())}:${pad2(ist.getUTCMinutes())}`
  if (style === 'month') return `${month} ${String(ist.getUTCFullYear()).slice(-2)}`
  if (style === 'date') return `${day} ${ist.getUTCFullYear()}`
  return day
}

/** The epoch milliseconds of a wall-clock time on the Indian clock. */
export function istWallClockMs(
  year: number,
  month: number,
  day: number,
  hours = 0,
  minutes = 0,
  seconds = 0
): number {
  return Date.UTC(year, month - 1, day, hours, minutes, seconds) - IST_OFFSET_MS
}

/** The IST calendar day of a moment, as a whole number of days since 1970. */
export function istDayNumber(ms: number): number {
  return Math.floor((ms + IST_OFFSET_MS) / 86_400_000)
}

/** The year of a moment on the Indian clock. */
export function istYear(ms: number): number {
  return new Date(ms + IST_OFFSET_MS).getUTCFullYear()
}

/**
 * A calendar date as 7 Dec 2021, or 7 Dec without the year, from the
 * YYYY-MM-DD a backtest reports. A date has no zone, so it is read as written
 * rather than through the device's clock; anything else comes back as sent.
 */
export function formatDate(iso: string | null | undefined, withYear = true): string {
  if (!iso) return ''
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso)
  const month = match ? MONTHS[Number(match[2]) - 1] : undefined
  if (!match || !month) return iso
  const dayMonth = `${Number(match[3])} ${month}`
  return withYear ? `${dayMonth} ${match[1]}` : dayMonth
}

/**
 * Plotly config that groups a d3 number format (`%{y:,}` in a hover, or
 * `tickformat: ','` on an axis) the Indian way: 1,23,45,678. Plotly takes the
 * grouping from its locale, and d3 cycles the list instead of repeating its
 * last entry, so the pairs are spelt out to 17 digits.
 */
export const PLOTLY_INDIAN_LOCALE: Pick<Config, 'locale' | 'locales'> = {
  locale: 'en-IN',
  locales: { 'en-IN': { format: { grouping: [3, 2, 2, 2, 2, 2, 2, 2] } } },
}

/** 2-decimal grouped rupee value (₹ P&L) — never rounds paise away to ₹0. */
export function money(n: number): string {
  const [ip, fp] = Math.abs(Number(n)).toFixed(2).split('.')
  return `${groupIndian(ip)}.${fp}`
}
