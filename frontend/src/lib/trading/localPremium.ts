import type { Bar, BarsRequest } from 'openalgo-charts'
import { premiumReference } from './combinedPremium'

/** End of the expiry date in IST, used to load old contracts near their last session. */
export function premiumExpiryEnd(symbol: string): number | undefined {
  const leg = premiumReference(symbol)
  const match = leg && /^(?:NIFTY|SENSEX)(\d{2})([A-Z]{3})(\d{2})\d+(?:CE|PE)$/.exec(leg.symbol)
  if (!match) return undefined
  const month = ['JAN', 'FEB', 'MAR', 'APR', 'MAY', 'JUN', 'JUL', 'AUG', 'SEP', 'OCT', 'NOV', 'DEC'].indexOf(match[2])
  if (month < 0) return undefined
  return Date.UTC(2000 + Number(match[3]), month, Number(match[1]) + 1) / 1000 - 19800
}

export function usesLocalPremium(symbol: string, now = Date.now() / 1000): boolean {
  const leg = premiumReference(symbol)
  const end = premiumExpiryEnd(symbol)
  return !!leg && leg.exchange === 'NFO' && leg.symbol.startsWith('NIFTY') && end !== undefined && now >= end
}

export async function localPremiumHistory(req: BarsRequest): Promise<Bar[] | null> {
  if (!usesLocalPremium(req.symbol)) return null
  const match = /^'NFO:([^']+)'\+'NFO:([^']+)'$/.exec(req.symbol)!
  const end = req.to ?? premiumExpiryEnd(req.symbol)!
  const response = await fetch('/straddle/api/archive/history', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    signal: req.signal,
    body: JSON.stringify({ ce: match[1], pe: match[2], interval: req.interval,
      from: Math.max(req.from ?? end - 30 * 86400, end - 366 * 86400), to: end }),
  })
  const body = await response.json()
  if (!response.ok || body.status !== 'success')
    throw new Error(body.message ?? 'Unable to read the five-second options archive')
  return body.data.bars
}
