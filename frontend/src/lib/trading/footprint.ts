import type { Bar, DataFeed } from 'openalgo-charts'

export function footprintSources(available: readonly string[]) {
  return (['1s', '5s'] as const).filter((code) => available.includes(code))
}

interface Cell {
  buy: number
  sell: number
}

interface Column extends Cell {
  time: number
  cells: Map<number, Cell>
  samples: number
}

export interface Footprint {
  source: '1s' | '5s'
  levels: number[]
  columns: Column[]
  step: number
  peak: number
}

/** Anchor buckets to actual chart openings, including session offsets and gaps.
 * Each source candle spreads its volume uniformly over the ticks in its range.
 * Close location estimates direction. A flat range has no directional evidence.
 */
export function estimateFootprint(
  bars: readonly Bar[],
  starts: readonly number[],
  seconds: number,
  tick: number,
  source: Footprint['source']
): Footprint | null {
  if (!starts.length || !Number.isFinite(tick) || tick <= 0 || seconds <= 0) return null
  const unique = new Map<number, Bar>()
  for (const bar of bars) {
    if (bar.time < starts[0] || bar.time >= starts[starts.length - 1] + seconds) continue
    if (
      ![bar.time, bar.low, bar.high, bar.open, bar.close, bar.volume].every(Number.isFinite) ||
      !(bar.volume && bar.volume > 0) ||
      bar.low > Math.min(bar.open, bar.close) ||
      bar.high < Math.max(bar.open, bar.close)
    )
      continue
    unique.set(bar.time, bar)
  }
  const columns: Column[] = starts.map((time) => ({
    time,
    cells: new Map(),
    buy: 0,
    sell: 0,
    samples: 0,
  }))
  let bottom = Infinity
  let top = -Infinity
  const samples = []
  const newestFirst = [...columns].reverse()
  for (const bar of unique.values()) {
    const column = newestFirst.find((c) => c.time <= bar.time)
    if (!column || bar.time >= column.time + seconds) continue
    const lo = Math.round(bar.low / tick)
    const hi = Math.round(bar.high / tick)
    if (!Number.isSafeInteger(lo) || !Number.isSafeInteger(hi)) continue
    bottom = Math.min(bottom, lo)
    top = Math.max(top, hi)
    samples.push({ bar, column, lo, hi })
  }
  if (!samples.length) return null
  // Bound both the amount of work per candle and the number of screen rows.
  const stride = Math.ceil((top - bottom + 1) / 16)
  const levels = Array.from(
    { length: Math.floor((top - bottom) / stride) + 1 },
    (_, i) => (bottom + i * stride) * tick
  )
  let peak = 0
  for (const { bar, column, lo, hi } of samples) {
    const fraction = bar.high === bar.low ? 0.5 : (bar.close - bar.low) / (bar.high - bar.low)
    column.samples++
    for (let i = Math.floor((lo - bottom) / stride); i <= Math.floor((hi - bottom) / stride); i++) {
      const first = bottom + i * stride
      const ticks = Math.min(hi, first + stride - 1) - Math.max(lo, first) + 1
      const volume = (bar.volume ?? 0) * (ticks / (hi - lo + 1))
      const buy = volume * fraction
      const sell = volume - buy
      const cell = column.cells.get(i) ?? { buy: 0, sell: 0 }
      cell.buy += buy
      cell.sell += sell
      column.buy += buy
      column.sell += sell
      column.cells.set(i, cell)
      peak = Math.max(peak, cell.buy + cell.sell)
    }
  }
  return { source, levels, columns, step: stride * tick, peak }
}

export async function loadFootprint(
  feed: Pick<DataFeed, 'getBars'>,
  instrument: { symbol: string; exchange: string; tick: number },
  available: readonly string[],
  starts: readonly number[],
  seconds: number,
  signal: AbortSignal
): Promise<Footprint | null> {
  if (!starts.length) return null
  const { symbol, exchange, tick } = instrument
  let failed = false
  for (const interval of footprintSources(available)) {
    signal.throwIfAborted()
    let bars: Bar[]
    try {
      bars = await feed.getBars({
        symbol,
        exchange,
        interval,
        from: starts[0],
        to: Math.min(Math.floor(Date.now() / 1000), starts[starts.length - 1] + seconds - 1),
        signal,
        timeoutMs: 15000,
      })
    } catch {
      signal.throwIfAborted()
      failed = true
      continue
    }
    signal.throwIfAborted()
    const result = estimateFootprint(bars, starts, seconds, tick, interval)
    if (result) return result
  }
  if (failed) throw new Error('Footprint history unavailable')
  return null
}
