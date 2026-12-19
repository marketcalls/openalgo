/*
 * How the stream consoles print figures. These are the pages' own rules,
 * moved here unchanged so the parts that draw them can share them: prices in
 * en-IN with exactly two decimals, volume in K, L and Cr, times in en-IN.
 */

const PRICE_FORMAT = new Intl.NumberFormat('en-IN', {
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
})

export function formatPrice(price: number): string {
  return PRICE_FORMAT.format(price)
}

export function formatVolume(volume: number): string {
  if (volume >= 10000000) return `${(volume / 10000000).toFixed(2)}Cr`
  if (volume >= 100000) return `${(volume / 100000).toFixed(2)}L`
  if (volume >= 1000) return `${(volume / 1000).toFixed(1)}K`
  return volume.toString()
}

export function formatTime(timestamp?: string): string {
  if (!timestamp) return '--:--:--'
  return new Date(timestamp).toLocaleTimeString('en-IN', {
    hour12: false,
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  })
}

/**
 * Splits a formatted amount into its leading currency glyph and the figure,
 * so the glyph can sit in a quieter slot before the number. The characters
 * are the formatter's own; a signed amount is returned whole, because pulling
 * the glyph out from behind the minus would reorder it.
 */
export function splitCurrency(formatted: string): { glyph: string; figure: string } {
  const match = /^([^\d\s-]+)\s?(\d.*)$/.exec(formatted)
  if (!match) return { glyph: '', figure: formatted }
  return { glyph: match[1], figure: match[2] }
}
