/**
 * Whether a symbol's figures are in dollars rather than rupees.
 *
 * Every Indian exchange quotes in rupees. A crypto venue quotes a pair in the
 * currency its name ends in, so a rupee pair (BTCINR) is in rupees and every
 * other crypto symbol, USD and USDT pairs, perpetuals and options alike, is in
 * dollars.
 */
export function quotedInDollars(exchange: string, symbol: string): boolean {
  return exchange === 'CRYPTO' && !symbol.endsWith('INR')
}

/** The currency a symbol's figures are quoted in, as the sign printed before them. */
export function currencySign(exchange: string, symbol: string): string {
  return quotedInDollars(exchange, symbol) ? '$' : '₹'
}
