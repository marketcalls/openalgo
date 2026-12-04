import type { PremiumLeg } from './combinedPremium'

export type PremiumIndex = 'NIFTY' | 'SENSEX'
export type PremiumPair = { ce: PremiumLeg; pe: PremiumLeg }
export const premiumExchange = (index: PremiumIndex) => (index === 'NIFTY' ? 'NFO' : 'BFO')
const months = ['JAN', 'FEB', 'MAR', 'APR', 'MAY', 'JUN', 'JUL', 'AUG', 'SEP', 'OCT', 'NOV', 'DEC']
export function normalizeExpiry(value: string): string {
  const compact = value.toUpperCase().replace(/-/g, '')
  if (/^\d{2}[A-Z]{3}\d{4}$/.test(compact)) return compact.slice(0, 5) + compact.slice(-2)
  if (/^\d{2}[A-Z]{3}\d{2}$/.test(compact)) return compact
  throw new Error(`Unrecognized listed expiry: ${value}`)
}
export function expiryClose(expiry: string): number {
  const e = normalizeExpiry(expiry)
  const month = months.indexOf(e.slice(2, 5))
  if (month < 0) throw new Error('Invalid expiry month')
  // NSE/BSE equity options regular-session cutoff, 15:30 IST = 10:00 UTC.
  return Date.UTC(2000 + Number(e.slice(5)), month, Number(e.slice(0, 2)), 10)
}
export function contractParts(leg: PremiumLeg) {
  const match = /^(NIFTY|SENSEX)(\d{2}[A-Z]{3}\d{2})(\d+(?:\.\d+)?)(CE|PE)$/.exec(leg.symbol)
  if (!match) throw new Error('Group controls support NIFTY and SENSEX contracts.')
  return { index: match[1] as PremiumIndex, expiry: match[2], strike: Number(match[3]) }
}
export function makePremiumPair(
  index: PremiumIndex,
  expiry: string,
  ce: number,
  pe = ce
): PremiumPair {
  if (![ce, pe].every((n) => Number.isFinite(n) && n > 0))
    throw new Error('Strike must be positive.')
  const exchange = premiumExchange(index)
  return {
    ce: { symbol: `${index}${normalizeExpiry(expiry)}${ce}CE`, exchange },
    pe: { symbol: `${index}${normalizeExpiry(expiry)}${pe}PE`, exchange },
  }
}
export function shiftPremiumPair(pair: PremiumPair, amount: number, expiry?: string): PremiumPair {
  const ce = contractParts(pair.ce),
    pe = contractParts(pair.pe)
  return makePremiumPair(ce.index, expiry ?? ce.expiry, ce.strike + amount, pe.strike + amount)
}
export function choosePremiumExpiry(
  saved: string | undefined,
  listed: string[],
  now = Date.now()
): string {
  const available = [...new Set(listed.map(normalizeExpiry))]
    .filter((e) => expiryClose(e) > now)
    .sort((a, b) => expiryClose(a) - expiryClose(b))
  if (saved && expiryClose(saved) > now) {
    if (!available.includes(saved))
      throw new Error(
        `Saved expiry ${saved} is absent from the contract list. Refresh the master contract.`
      )
    return saved
  }
  if (!available.length)
    throw new Error('No upcoming listed expiry. Refresh the master contract and retry.')
  return available[0]
}

/** Adopt legacy panels once, without deleting or rewriting their original preferences. */
export function migratePremiumWorkspace(storage: Storage, base: string, index: PremiumIndex) {
  for (const suffix of ['count', 'layout', 'chart-view']) {
    const next = `${base}-${index}-${suffix}`,
      previous = storage.getItem(`${base}-${suffix}`)
    if (storage.getItem(next) === null && previous !== null) storage.setItem(next, previous)
  }
  for (let i = 0; i < 6; i++) {
    const old = `${base}-${i}`,
      next = `${base}-${index}-${i}`
    if (storage.getItem(`${next}-pair`)) continue
    try {
      const pair = JSON.parse(storage.getItem(`${old}-pair`) ?? 'null') as PremiumPair | null
      if (!pair || contractParts(pair.ce).index !== index) continue
      storage.setItem(`${next}-pair`, JSON.stringify(pair))
      const prefix = `oa-trading-${old}-`
      const entries = Array.from({ length: storage.length }, (_, n) => storage.key(n)!).filter(
        (key) => key.startsWith(prefix)
      )
      for (const key of entries)
        storage.setItem(`oa-trading-${next}-${key.slice(prefix.length)}`, storage.getItem(key)!)
    } catch {
      /* Preserve legacy state if storage is unavailable. */
    }
  }
}

/** Changing the underlying keeps the trader's presentation, never another contract's drawings. */
export function carryPremiumChartPreferences(
  storage: Storage,
  base: string,
  from: PremiumIndex,
  to: PremiumIndex,
  slots = [0, 1, 2, 3, 4, 5]
) {
  if (from === to) return
  const settings = [
    'indicators',
    'chartsettings',
    'interval',
    'ctype',
    'grid',
    'vol',
    'transforms',
    'panes-folded',
    'magnet',
    'magnet-mode',
    'stay',
  ]
  for (const slot of slots) {
    for (const setting of settings) {
      const value = storage.getItem(`oa-trading-${base}-${from}-${slot}-${setting}`)
      if (value !== null) storage.setItem(`oa-trading-${base}-${to}-${slot}-${setting}`, value)
    }
  }
}

/** One-time adoption prevents an already-open, default workspace from erasing the customized one. */
export function adoptPremiumChartPreferences(
  storage: Storage,
  base: string,
  selected: PremiumIndex
) {
  if (storage.getItem(`${base}-shared-presentation-v1`) === '1') return
  const other = selected === 'NIFTY' ? 'SENSEX' : 'NIFTY'
  const hasStudies = (index: PremiumIndex, slot: number) => {
    try {
      const value = JSON.parse(
        storage.getItem(`oa-trading-${base}-${index}-${slot}-indicators`) ?? 'null'
      )
      return (Array.isArray(value) ? value : (value?.indicators ?? [])).length > 0
    } catch {
      return false
    }
  }
  for (let slot = 0; slot < 6; slot++) {
    if (
      (!hasStudies(selected, slot) && hasStudies(other, slot)) ||
      (storage.getItem(`oa-trading-${base}-${selected}-${slot}-chartsettings`) === null &&
        storage.getItem(`oa-trading-${base}-${selected}-${slot}-indicators`) === null)
    ) {
      carryPremiumChartPreferences(storage, base, other, selected, [slot])
    }
  }
  storage.setItem(`${base}-shared-presentation-v1`, '1')
}
