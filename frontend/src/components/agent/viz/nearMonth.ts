import { asRecord, asText } from './spec'

/**
 * A bare underlying the server resolved to its near-month future: a quote of
 * CRUDEOIL on MCX is CRUDEOIL19DEC26FUT's, which the card must say, so the
 * figure is never read as a spot price.
 */
export interface NearMonth {
  /** The name as asked: CRUDEOIL. */
  from: string
  /** The contract read: CRUDEOIL19DEC26FUT. */
  symbol: string
  exchange: string
  expiry?: string
}

/** The spec's `resolved` list, each entry upper-cased; malformed entries are dropped. */
export function readNearMonths(value: unknown): NearMonth[] {
  if (!Array.isArray(value)) return []
  const months: NearMonth[] = []
  for (const entry of value) {
    const item = asRecord(entry)
    const from = asText(item?.from)?.toUpperCase()
    const symbol = asText(item?.symbol)?.toUpperCase()
    const exchange = asText(item?.exchange)?.toUpperCase()
    if (!from || !symbol || !exchange) continue
    months.push({ from, symbol, exchange, expiry: asText(item?.expiry) ?? undefined })
  }
  return months
}

export function nearMonthOf(
  months: readonly NearMonth[],
  symbol: string | null | undefined,
  exchange: string | null | undefined
): NearMonth | undefined {
  const wanted = symbol?.toUpperCase()
  const on = exchange?.toUpperCase()
  return months.find((month) => month.symbol === wanted && month.exchange === on)
}

/** A card's heading: the contract, named as the near month of what was asked when it was one. */
export function nearMonthHeading(
  months: readonly NearMonth[],
  symbol: string,
  exchange: string | null | undefined
): string {
  const month = nearMonthOf(months, symbol, exchange)
  return month ? `${month.from}, near month: ${month.symbol}` : symbol
}
