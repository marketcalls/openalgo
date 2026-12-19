/**
 * The option chain's number words and column helpers, shared by the page and
 * its rows.
 */
import { cn } from '@/lib/utils'
import type { ColumnKey, OptionData, OptionStrike } from '@/types/option-chain'
import { COLUMN_DEFINITIONS } from '@/types/option-chain'

// Format number in lakhs (divide by 100000)
export function formatInLakhs(num: number | undefined | null): string {
  if (num === undefined || num === null || num === 0) return '0'
  const lakhs = num / 100000
  if (lakhs >= 100) {
    return `${lakhs.toFixed(0)}L`
  } else if (lakhs >= 10) {
    return `${lakhs.toFixed(1)}L`
  } else if (lakhs >= 1) {
    return `${lakhs.toFixed(2)}L`
  } else {
    // Less than 1 lakh, show in thousands
    const thousands = num / 1000
    if (thousands >= 1) {
      return `${thousands.toFixed(1)}K`
    }
    return num.toLocaleString()
  }
}

export function formatPrice(num: number | undefined | null): string {
  if (num === undefined || num === null) return '0.00'
  return num.toFixed(2)
}

/**
 * Format a Greek, rendering a dash when it is not computable for that leg.
 *
 * A missing Greek is genuinely absent (no quote, an unconvergeable price, an
 * expired chain, or the implied volatility of a chain past its expiry cut-off)
 * and must not be shown as 0.00, which a trader would read as a real value.
 */
export function formatGreek(num: number | undefined | null, decimals: number): string {
  if (num === undefined || num === null || !Number.isFinite(num)) return '-'
  return num.toFixed(decimals)
}

/** Dim the placeholder dash so absent Greeks recede instead of reading as data. */
export function greekMutedClass(num: number | undefined | null): string {
  return num === undefined || num === null || !Number.isFinite(num) ? 'text-text-3' : ''
}

export interface PlaceOrderParams {
  symbol: string
  exchange: string
  action: 'BUY' | 'SELL'
  lotSize: number
  tickSize: number
}

/** A column's alignment, read from its definition. */
export function columnAlignClass(key: ColumnKey): string {
  const colDef = COLUMN_DEFINITIONS.find((c) => c.key === key)
  return cn(
    colDef?.align === 'right' && 'text-right',
    colDef?.align === 'center' && 'text-center',
    colDef?.align === 'left' && 'text-left'
  )
}

/** The column's word without its side, so a call and a put column share one key. */
export function columnField(key: ColumnKey): string {
  return key.slice(3)
}

/** A side's bid-ask spread, or 0 until both sides of the book are quoted. */
export function legSpread(leg: OptionData | null | undefined): number {
  return leg && leg.bid > 0 && leg.ask > 0 ? leg.ask - leg.bid : 0
}

/**
 * What a chain cell shows for one side's field. The row draws it and the page
 * sizes the columns by it, so the two cannot disagree on a value's length.
 */
export function chainValueText(leg: OptionData | null | undefined, field: string): string {
  switch (field) {
    case 'oi':
      return formatInLakhs(leg?.oi)
    case 'volume':
      return formatInLakhs(leg?.volume)
    case 'bid_qty':
      return String(leg?.bid_qty ?? 0)
    case 'ask_qty':
      return String(leg?.ask_qty ?? 0)
    case 'bid':
      return formatPrice(leg?.bid)
    case 'ltp':
      return formatPrice(leg?.ltp)
    case 'ask':
      return formatPrice(leg?.ask)
    case 'spread':
      return formatPrice(legSpread(leg))
    case 'iv':
      return formatGreek(leg?.implied_volatility, 2)
    case 'delta':
      return formatGreek(leg?.delta, 4)
    case 'gamma':
      return formatGreek(leg?.gamma, 4)
    case 'theta':
      return formatGreek(leg?.theta, 2)
    case 'vega':
      return formatGreek(leg?.vega, 2)
    default:
      return ''
  }
}

/** The most characters any visible value in the chain takes. */
export function widestChainValue(
  chain: OptionStrike[] | undefined,
  ceColumns: ColumnKey[],
  peColumns: ColumnKey[]
): number {
  let widest = 0
  for (const strike of chain ?? []) {
    for (const key of ceColumns) {
      widest = Math.max(widest, chainValueText(strike.ce, columnField(key)).length)
    }
    for (const key of peColumns) {
      widest = Math.max(widest, chainValueText(strike.pe, columnField(key)).length)
    }
  }
  return widest
}

/**
 * On a phone the chain shows two columns a side: OI and LTP, or Delta and LTP
 * with the Greeks on. Every other visible column is listed in the strike's
 * detail row, opened by tapping the strike.
 */
export function phoneColumns(columns: ColumnKey[], greeks: boolean): ColumnKey[] {
  const wanted = greeks ? ['delta', 'ltp'] : ['oi', 'ltp']
  const kept = columns.filter((key) => wanted.includes(columnField(key)))
  return kept.length > 0 ? kept : columns.slice(0, 2)
}

/** A row in the phone's chain settings sheet: 44 high, the word at the left. */
export const SHEET_ROW =
  'text-foreground h-11 w-full justify-start gap-3 rounded-none px-4 text-sm font-normal'
