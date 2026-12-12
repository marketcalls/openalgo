/**
 * Numbers in a view as an Indian trader reads them: grouped in lakhs and
 * crores, in rupees unless told otherwise.
 *
 * The Intelligent UI library writes `@Format` and Table cells in en-US with
 * dollars. This module replaces both, built on the same grouping the cards
 * use, so a view and the card beside it write one figure the same way.
 */

import { type DefinedComponent, defineFunction } from '@openuidev/react-lang'
import { createElement } from 'react'
import { z } from 'zod/v4'
import { formatIndian } from '../trading/format.ts'

const LAKH = 1e5
const CRORE = 1e7
const MAX_DECIMALS = 10
/** A price keeps its tick's decimals: two for equity and F&O, four for a currency pair's 0.0025. */
const MIN_PRICE_DECIMALS = 2
const MAX_PRICE_DECIMALS = 4
const PERCENT_DECIMALS = 2
/** A column of counts: shares, lots, contracts, orders. */
const COUNT_COLUMN =
  /\b(qty|quantity|lots?|volume|vol|oi|open interest|count|orders?|shares|units|trades)\b/i
const PERCENT_COLUMN = /%|\bpercent\b|\bpct\b/i
/** A column of rupee figures that keeps two decimals even when every value is whole. */
const MONEY_COLUMN =
  /\b(price|ltp|last|close|open|high|low|avg|average|value|p&l|pnl|premium|bid|ask|cash|margin|amount|invested|current)\b/i

/**
 * A number with Indian grouping and at most `max` decimals, keeping at least
 * `min` of them: 1234567.5 at (2, 0) is 12,34,567.5, at (2, 2) 12,34,567.50.
 */
export function indianNumber(value: number, max = 2, min = 0): string {
  const fixed = formatIndian(value, max)
  const [whole, fraction = ''] = fixed.split('.')
  let kept = fraction.replace(/0+$/, '')
  if (kept.length < min) kept = fraction.slice(0, min)
  const text = kept ? `${whole}.${kept}` : whole
  return /^-[0,.]*$/.test(text) ? text.slice(1) : text
}

/** 85,000 below a lakh, then 12.3L and 1.2Cr, the way the amounts are said aloud. */
export function indianCompact(value: number, decimals = 1): string {
  const abs = Math.abs(value)
  const sign = value < 0 ? '-' : ''
  const lakhs = Number((abs / LAKH).toFixed(decimals))
  if (lakhs >= 100) return `${sign}${indianNumber(abs / CRORE, decimals)}Cr`
  if (Math.round(abs) >= LAKH) return `${sign}${indianNumber(lakhs, decimals)}L`
  return indianNumber(value, 0)
}

function withCurrency(value: number, body: (abs: number) => string, currency: string): string {
  const code = /^[A-Z]{3}$/.test(currency) ? currency : 'INR'
  const mark = code === 'INR' ? '₹' : `${code} `
  return `${value < 0 ? '-' : ''}${mark}${body(Math.abs(value))}`
}

/** `@Format`, in Indian grouping with rupees by default. */
export const IndianFormat = defineFunction({
  name: 'Format',
  description:
    'Number as text in Indian style: "number" 12,34,567.80 (a whole number has no decimals; a price keeps at least two), "currency" 12,34,567.80 after the rupee sign (rupees unless currency names another code), "percent" 1.5 -> 1.50%, "compact" 85,000, 12.3L, 1.2Cr (with the currency sign when currency is given)',
  params: z.object({
    value: z.number(),
    kind: z.enum(['number', 'currency', 'percent', 'compact']).optional(),
    decimals: z.number().optional(),
    currency: z.string().optional(),
  }),
  returns: z.string(),
  fn: ({ value, kind = 'number', decimals, currency }) => {
    if (!Number.isFinite(value)) throw new Error('value is not a finite number')
    const d =
      decimals === undefined ? undefined : Math.min(Math.max(Math.trunc(decimals), 0), MAX_DECIMALS)
    const code = (currency ?? 'INR').toUpperCase()
    switch (kind) {
      case 'currency':
        return withCurrency(value, (abs) => indianNumber(abs, d ?? 2, d ?? 2), code)
      case 'percent':
        return `${indianNumber(value, d ?? PERCENT_DECIMALS, d ?? PERCENT_DECIMALS)}%`
      case 'compact':
        return currency
          ? withCurrency(value, (abs) => indianCompact(abs, d ?? 1), code)
          : indianCompact(value, d ?? 1)
      default:
        return Number.isInteger(value) && d === undefined
          ? indianNumber(value, 0)
          : indianNumber(value, d ?? MAX_PRICE_DECIMALS, d ?? MIN_PRICE_DECIMALS)
    }
  },
})

/** The decimals a figure was given with, ignoring floating-point noise past a tick's four. */
function decimalsOf(value: number): number {
  const fraction = value.toFixed(MAX_PRICE_DECIMALS).split('.')[1]?.replace(/0+$/, '') ?? ''
  return fraction.length
}

/**
 * The decimals one Table column is written with, so a column never mixes
 * 3,071.2 and 2,921.75: counts none, percentages two, and other figures the
 * most any of them carries, at least two.
 */
export function columnDecimals(header: unknown, values: readonly number[]): number {
  const name = typeof header === 'string' ? header : ''
  if (PERCENT_COLUMN.test(name)) return PERCENT_DECIMALS
  if (COUNT_COLUMN.test(name)) return 0
  const fractional = values.some((value) => !Number.isInteger(value))
  if (!fractional && !MONEY_COLUMN.test(name)) return 0
  return Math.max(MIN_PRICE_DECIMALS, ...values.map(decimalsOf))
}

function indianRows(columns: unknown, rows: unknown): unknown {
  if (!Array.isArray(rows)) return rows
  const headers = Array.isArray(columns) ? columns : []
  const width = Math.max(0, ...rows.map((row) => (Array.isArray(row) ? row.length : 0)))
  const decimals = Array.from({ length: width }, (_, column) =>
    columnDecimals(
      headers[column],
      rows.flatMap((row) => {
        const cell = Array.isArray(row) ? row[column] : undefined
        return typeof cell === 'number' && Number.isFinite(cell) ? [cell] : []
      })
    )
  )
  return rows.map((row) =>
    Array.isArray(row)
      ? row.map((cell, column) =>
          typeof cell === 'number' && Number.isFinite(cell)
            ? indianNumber(cell, decimals[column], decimals[column])
            : cell
        )
      : row
  )
}

/**
 * The library's Table, writing its number cells in Indian grouping.
 *
 * @param base - The Intelligent UI library's Table.
 */
export function indianTable(base: DefinedComponent): DefinedComponent {
  const Base = base.component as (args: { props: Record<string, unknown> }) => unknown
  return {
    ...base,
    component: (args: { props: Record<string, unknown> }) =>
      createElement(Base as never, {
        ...args,
        props: { ...args.props, rows: indianRows(args.props.columns, args.props.rows) },
      }),
  }
}
