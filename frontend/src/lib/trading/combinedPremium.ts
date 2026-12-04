import type { Bar } from 'openalgo-charts'

export interface PremiumLeg {
  symbol: string
  exchange: string
}

/** Only the fixed, same-market CE+PE expression may inherit a leg's session. */
export function premiumReference(symbol: string): PremiumLeg | undefined {
  const match = /^'([A-Z_]+):([^']+)'\+'([A-Z_]+):([^']+)'$/.exec(symbol)
  if (!match) return undefined
  const ce = { exchange: match[1], symbol: match[2] }
  const pe = { exchange: match[3], symbol: match[4] }
  try {
    return premiumExpression(ce, pe) === symbol ? ce : undefined
  } catch {
    return undefined
  }
}

/** Compact display name; saved data and drawings still use full contract identities. */
export function premiumLabel(ce: PremiumLeg, pe: PremiumLeg): string {
  const pattern = /^(.+?)(\d{2}[A-Z]{3}\d{2})(\d+(?:\.\d+)?)(CE|PE)$/
  const call = pattern.exec(ce.symbol)
  const put = pattern.exec(pe.symbol)
  if (!call || !put) return `${ce.symbol} + ${pe.symbol}`
  const strikes = call[3] === put[3] ? `${call[3]} CE+PE` : `${call[3]}CE + ${put[3]}PE`
  return `${call[1]} ${strikes} · ${call[2]}`
}

/** Fixed contracts only: the workspace must never roll strikes as spot moves. */
export function premiumExpression(ce: PremiumLeg, pe: PremiumLeg): string {
  const pattern = /^(.+?)(\d{2}[A-Z]{3}\d{2})(\d+(?:\.\d+)?)(CE|PE)$/
  const call = pattern.exec(ce.symbol)
  const put = pattern.exec(pe.symbol)
  if (!call || !put || call[4] !== 'CE' || put[4] !== 'PE')
    throw new Error('Select one CE and one PE option contract.')
  if (ce.exchange !== pe.exchange || call[1] !== put[1] || call[2] !== put[2])
    throw new Error('Both legs must use the same exchange, underlying and expiry.')
  if (!['NFO', 'BFO'].includes(ce.exchange))
    throw new Error('Select NSE or BSE option contracts (NFO/BFO).')
  if (!/^[A-Z_]+$/.test(ce.exchange) || /['"+*/()]/.test(ce.symbol + pe.symbol))
    throw new Error('Unsupported contract name.')
  return `'${ce.exchange}:${ce.symbol}'+'${pe.exchange}:${pe.symbol}'`
}

/** Historical O/C samples cannot reveal the intervening combined extrema. */
export function approximatePremium(call: readonly Bar[], put: readonly Bar[]): Bar[] {
  const puts = new Map(put.map((bar) => [bar.time, bar]))
  return call.flatMap((a) => {
    const b = puts.get(a.time)
    if (!b) return []
    const open = a.open + b.open
    const close = a.close + b.close
    return [
      {
        time: a.time,
        open,
        high: Math.max(open, close),
        low: Math.min(open, close),
        close,
        ...(a.volume !== undefined && b.volume !== undefined
          ? { volume: a.volume + b.volume }
          : {}),
      },
    ]
  })
}

/** Keep intrabar combined samples when displaying a coarser broker interval.
 * Target timestamps retain the broker's session alignment, including special sessions.
 * Leg highs/lows are deliberately not added: they need not occur together.
 */
export function retainPremiumWicks(
  targets: readonly Bar[],
  samples: readonly Bar[],
  intervalSeconds: number
): Bar[] {
  const sorted = [...samples].sort((a, b) => a.time - b.time)
  let cursor = 0
  return targets.map((target) => {
    const result = { ...target }
    while (cursor < sorted.length && sorted[cursor].time < target.time) cursor++
    while (cursor < sorted.length && sorted[cursor].time < target.time + intervalSeconds) {
      result.high = Math.max(result.high, sorted[cursor].high)
      result.low = Math.min(result.low, sorted[cursor].low)
      cursor++
    }
    return result
  })
}

/** Bounded browser archive of observed bars. Never substitutes leg extrema for live OHLC. */
export class PremiumArchive {
  private sets = new Map<string, Map<number, Bar>>()
  private timer: ReturnType<typeof setTimeout> | undefined
  private failed = false
  private storage: Pick<Storage, 'getItem' | 'setItem'> | null
  private key: string
  private onFailure: () => void
  constructor(
    storage: Pick<Storage, 'getItem' | 'setItem'> | null,
    key: string,
    onFailure: () => void = () => {}
  ) {
    this.storage = storage
    this.key = key
    this.onFailure = onFailure
    try {
      const saved = JSON.parse(storage?.getItem(key) ?? '[]')
      if (!Array.isArray(saved)) return
      for (const [id, rows] of saved.slice(-8)) {
        if (typeof id !== 'string' || !Array.isArray(rows)) continue
        const valid = rows
          .filter(
            (b: Bar) =>
              b &&
              [b.time, b.open, b.high, b.low, b.close].every(Number.isFinite) &&
              b.low <= Math.min(b.open, b.close) &&
              b.high >= Math.max(b.open, b.close)
          )
          .slice(-2000)
        this.sets.set(id, new Map(valid.map((b: Bar) => [b.time, b])))
      }
    } catch {
      /* A damaged archive must not prevent live charting. */
    }
  }
  record(id: string, bar: Bar) {
    const rows = this.sets.get(id) ?? new Map<number, Bar>()
    const old = rows.get(bar.time)
    rows.set(bar.time, { ...bar, open: old?.open ?? bar.open,
      high: Math.max(old?.high ?? bar.high, bar.high),
      low: Math.min(old?.low ?? bar.low, bar.low) })
    while (rows.size > 2000) rows.delete(rows.keys().next().value!)
    this.sets.delete(id)
    this.sets.set(id, rows)
    while (this.sets.size > 8) this.sets.delete(this.sets.keys().next().value!)
    if (!this.timer) this.timer = setTimeout(() => this.flush(), 1500)
  }
  get(id: string, time: number) {
    return this.sets.get(id)?.get(time)
  }
  merge(id: string, history: readonly Bar[], from = -Infinity, to = Infinity): Bar[] {
    const rows = new Map(history.map((bar) => [bar.time, bar]))
    for (const [time, bar] of this.sets.get(id) ?? []) {
      if (time >= from && time < to) {
        const historical = rows.get(time)
        rows.set(time, {
          ...bar,
          // A recording can begin mid-candle. Never erase extrema already
          // recovered from earlier historical samples in the same bucket.
          high: Math.max(bar.high, historical?.high ?? bar.high),
          low: Math.min(bar.low, historical?.low ?? bar.low),
          volume: historical?.volume ?? bar.volume,
        })
      }
    }
    return [...rows.values()].sort((a, b) => a.time - b.time)
  }
  flush = () => {
    clearTimeout(this.timer)
    this.timer = undefined
    try {
      this.storage?.setItem(
        this.key,
        JSON.stringify([...this.sets].map(([id, bars]) => [id, [...bars.values()]]))
      )
    } catch {
      if (!this.failed) this.onFailure()
      this.failed = true
    }
  }
}

/** Wait for both legs, reject backwards events and stop folding a stale partner. */
export class PremiumQuotes {
  private legs = new Map<string, { price: number; time: number; received: number }>()
  clear() {
    this.legs.clear()
  }
  update(leg: string, price: number, time: number, received: number) {
    const old = this.legs.get(leg)
    if (!Number.isFinite(price) || price <= 0 || !Number.isFinite(time) || (old && time < old.time))
      return false
    if (received - time > 30 || time - received > 5) return false
    this.legs.set(leg, { price, time, received })
    return true
  }
  sum(names: readonly string[], now: number): number | null {
    let sum = 0
    for (const name of names) {
      const leg = this.legs.get(name)
      if (!leg || now - leg.received > 15 || now - leg.time > 30) return null
      sum += leg.price
    }
    return sum
  }
}
