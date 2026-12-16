import { type ClassValue, clsx } from 'clsx'
import { twMerge } from 'tailwind-merge'

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}

/**
 * Sanitize a value for CSV export to prevent formula injection.
 * Prefixes dangerous characters (=, +, -, @) with a single quote.
 */
export function sanitizeCSV(value: string | number | null | undefined): string {
  if (value === null || value === undefined) return ''
  const str = String(value)
  // Prefix dangerous formula characters with a single quote
  if (/^[=+\-@]/.test(str)) {
    return `'${str}`
  }
  // Escape quotes and wrap in quotes if contains comma
  if (str.includes(',') || str.includes('"') || str.includes('\n')) {
    return `"${str.replace(/"/g, '""')}"`
  }
  return str
}

/**
 * Returns a currency formatter bound to the active broker.
 * - deltaexchange → USD ($)
 * - all other brokers  → INR (₹)
 */
type CurrencyFormatter = {
  (value: number): string
  (value: number, decimals: number): string
}

export function makeFormatCurrency(broker?: string | null): CurrencyFormatter {
  const isUSD = broker === 'deltaexchange'
  const formatters = new Map<number, Intl.NumberFormat>()

  const getFormatter = (fractionDigits: number): Intl.NumberFormat => {
    let formatter = formatters.get(fractionDigits)
    if (!formatter) {
      formatter = new Intl.NumberFormat(isUSD ? 'en-US' : 'en-IN', {
        style: 'currency',
        currency: isUSD ? 'USD' : 'INR',
        minimumFractionDigits: fractionDigits,
        maximumFractionDigits: Math.max(2, fractionDigits),
      })
      formatters.set(fractionDigits, formatter)
    }
    return formatter
  }

  // Array.map supplies (value, index, array). Ignore its index so existing
  // uses such as values.map(formatCurrency) retain the native 2 dp default.
  return (value: number, decimals?: number, values?: readonly number[]) => {
    const requestedDecimals = values === undefined ? decimals : undefined
    const fractionDigits =
      typeof requestedDecimals === 'number' && Number.isInteger(requestedDecimals)
        ? Math.max(0, Math.min(20, requestedDecimals))
        : 2
    return getFormatter(fractionDigits).format(value)
  }
}
