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

/** Return a valid instrument tick, or 0 when metadata is unavailable. */
export function tickSize(tick: number | null | undefined, _refPrice = 0): number {
  const value = Number(tick)
  return Number.isFinite(value) && value > 0 ? value : 0
}

/** Convert a finite JS number's shortest decimal representation to an exact decimal. */
function decimalParts(value: number): { negative: boolean; coefficient: bigint; scale: number } {
  const negative = value < 0
  const text = Math.abs(value).toString().toLowerCase()
  const [mantissa, exponentText] = text.split('e')
  const exponent = exponentText === undefined ? 0 : Number(exponentText)
  const [integerPart, fractionalPart = ''] = mantissa.split('.')
  const digits = `${integerPart}${fractionalPart}`.replace(/^0+(?=\d)/, '') || '0'
  let coefficient = BigInt(digits)
  let scale = fractionalPart.length - exponent
  if (scale < 0) {
    coefficient *= 10n ** BigInt(-scale)
    scale = 0
  }
  return { negative, coefficient, scale }
}

/** Decimal places required to represent every valid multiple of a known tick. */
export function tickDecimals(tick: number | null | undefined, _refPrice = 0): number {
  const value = tickSize(tick)
  return value ? decimalParts(value).scale : 0
}

/**
 * Display precision follows the terminal's native policy: a known tick has at
 * least two decimals; without a tick, infer display precision from the reference
 * price without treating that inference as a tradable tick.
 */
export const priceDp = (tick: number | null | undefined, refPrice: number): number =>
  shownDecimals(tick ?? undefined, refPrice)

function floorDiv(numerator: bigint, denominator: bigint): bigint {
  if (numerator >= 0n) return numerator / denominator
  return -((-numerator + denominator - 1n) / denominator)
}

function scaledIntegerToNumber(value: bigint, scale: number): number {
  const negative = value < 0n
  const digits = (negative ? -value : value).toString()
  const padded = digits.padStart(scale + 1, '0')
  const whole = scale ? padded.slice(0, -scale) : padded
  const fraction = scale ? `.${padded.slice(-scale)}` : ''
  return Number(`${negative ? '-' : ''}${whole}${fraction}`)
}

/** Snap using exact decimal representations of the supplied JS numbers. */
export function snapTick(price: number, tick: number | null | undefined, _refPrice = 0): number {
  const step = tickSize(tick)
  if (!step || !Number.isFinite(price)) return price

  const priceParts = decimalParts(price)
  const tickParts = decimalParts(step)
  const scale = Math.max(priceParts.scale, tickParts.scale)
  const priceMagnitude = priceParts.coefficient * 10n ** BigInt(scale - priceParts.scale)
  const signedPrice = priceParts.negative ? -priceMagnitude : priceMagnitude
  const tickMagnitude = tickParts.coefficient * 10n ** BigInt(scale - tickParts.scale)
  // Match Math.round's tie direction (towards +infinity), without binary division noise.
  const units = floorDiv(2n * signedPrice + tickMagnitude, 2n * tickMagnitude)
  return scaledIntegerToNumber(units * tickMagnitude, scale)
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

/** Format a price using tick precision or the native reference-price display policy. */
function groupPriceFixed(value: number, decimals: number): string {
  const parts = decimalParts(value)
  let scaled = parts.coefficient
  if (parts.scale < decimals) {
    scaled *= 10n ** BigInt(decimals - parts.scale)
  } else if (parts.scale > decimals) {
    const divisor = 10n ** BigInt(parts.scale - decimals)
    const quotient = scaled / divisor
    const remainder = scaled % divisor
    scaled = quotient + (remainder * 2n >= divisor ? 1n : 0n)
  }
  const digits = scaled.toString().padStart(decimals + 1, '0')
  const integerPart = decimals ? digits.slice(0, -decimals) : digits
  const fractionalPart = decimals ? digits.slice(-decimals) : ''
  const grouped = groupIndian(integerPart)
  const sign = parts.negative && scaled !== 0n ? '-' : ''
  return `${sign}${grouped}${fractionalPart ? `.${fractionalPart}` : ''}`
}

export function fmtPrice(n: number, tick: number | null | undefined, refPrice = n): string {
  if (!Number.isFinite(n)) return ''
  return groupPriceFixed(n, priceDp(tick, refPrice))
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

const MAX_DECIMALS = 8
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
 * Never more than eight.
 */
export function shownDecimals(tick: number | undefined, reference: number): number {
  const step = Number(tick)
  if (step > 0) return Math.min(MAX_DECIMALS, Math.max(2, tickDecimals(step)))
  const size = Math.abs(reference)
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
