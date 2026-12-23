export function isContinuous(symbol: string, exchange: string) {
  return exchange === 'NFO' && /^(BANKNIFTY|NIFTY)[12]!$/i.test(symbol)
}

// A rank changes on the calendar day after the front contract expires in India.
export function expiredRank(validThrough: string, now = Date.now()) {
  return new Date(now + 330 * 60_000).toISOString().slice(0, 10) > validThrough
}

export function validListing(alias: string, row: Record<string, unknown>) {
  return (
    row.exchange === 'NFO' &&
    row.continuous_symbol === alias.toUpperCase() &&
    typeof row.symbol === 'string' &&
    row.symbol.startsWith(alias.slice(0, -2).toUpperCase()) &&
    /^\d{2}[A-Z]{3}\d{2}FUT$/.test(row.symbol.slice(alias.length - 2)) &&
    typeof row.valid_through === 'string' &&
    /^\d{4}-\d{2}-\d{2}$/.test(row.valid_through) &&
    !expiredRank(row.valid_through)
  )
}
