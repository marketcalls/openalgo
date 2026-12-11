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
    'Number as text in Indian style: "number" 12,34,567.8, "currency" ₹12,34,567.80 (rupees unless currency names another code), "percent" 45 -> 45%, "compact" 85,000, 12.3L, 1.2Cr (₹12.3L with a currency)',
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
        return `${indianNumber(value, d ?? 1)}%`
      case 'compact':
        return currency
          ? withCurrency(value, (abs) => indianCompact(abs, d ?? 1), code)
          : indianCompact(value, d ?? 1)
      default:
        return indianNumber(value, d ?? 2)
    }
  },
})

function indianRows(rows: unknown): unknown {
  if (!Array.isArray(rows)) return rows
  return rows.map((row) =>
    Array.isArray(row)
      ? row.map((cell) =>
          typeof cell === 'number' && Number.isFinite(cell) ? indianNumber(cell) : cell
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
        props: { ...args.props, rows: indianRows(args.props.rows) },
      }),
  }
}
