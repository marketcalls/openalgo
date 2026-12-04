import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  approximatePremium,
  PremiumArchive,
  PremiumQuotes,
  premiumExpression,
  retainPremiumWicks,
} from './combinedPremium'

const bar = (time: number, price: number) => ({
  time,
  open: price,
  high: price,
  low: price,
  close: price,
})
const ce = { symbol: 'NIFTY23NOV2625800CE', exchange: 'NFO' }
const pe = { symbol: 'NIFTY23NOV2625800PE', exchange: 'NFO' }
afterEach(() => vi.useRealTimers())

describe('fixed combined premium', () => {
  it('keeps sample wicks in their session-aligned bucket and excludes unmatched times', () => {
    const targets = [bar(100, 200), bar(400, 210), bar(86500, 220)]
    const samples = [bar(99, 999), bar(399, 250), bar(400, 180), bar(700, 999), bar(86500, 230)]
    expect(retainPremiumWicks(targets, samples, 300).map(({ high, low }) => [high, low]))
      .toEqual([[250, 200], [210, 180], [230, 220]])
  })
  it('accepts a straddle or strangle but rejects another expiry, underlying or exchange', () => {
    expect(premiumExpression(ce, pe)).toBe("'NFO:NIFTY23NOV2625800CE'+'NFO:NIFTY23NOV2625800PE'")
    expect(premiumExpression(ce, { ...pe, symbol: 'NIFTY23NOV2625700PE' })).toContain('25700PE')
    for (const other of [
      ce,
      { ...pe, symbol: 'NIFTY30NOV2625800PE' },
      { ...pe, exchange: 'BFO' },
      { ...pe, symbol: 'BANKNIFTY23NOV2625800PE' },
    ])
      expect(() => premiumExpression(ce, other)).toThrow()
  })
  it('does not add nonsynchronous leg highs or lows and excludes unpaired bars', () => {
    const a = [{ time: 60, open: 100, high: 160, low: 70, close: 110, volume: 20 }, bar(120, 100)]
    const b = [{ time: 60, open: 100, high: 140, low: 60, close: 95, volume: 30 }]
    expect(approximatePremium(a, b)).toEqual([
      { time: 60, open: 200, high: 205, low: 200, close: 205, volume: 50 },
    ])
  })
  it('waits for both legs, rejects late/nonpositive ticks and stops with a stale partner', () => {
    const quotes = new PremiumQuotes()
    expect(quotes.update('CE', 100, 100, 100)).toBe(true)
    expect(quotes.sum(['CE', 'PE'], 100)).toBeNull()
    quotes.update('PE', 90, 101, 101)
    expect(quotes.sum(['CE', 'PE'], 101)).toBe(190)
    expect(quotes.update('CE', 999, 99, 101)).toBe(false)
    expect(quotes.update('CE', 0, 102, 102)).toBe(false)
    expect(quotes.sum(['CE', 'PE'], 117)).toBeNull()
    expect(quotes.update('PE', 90, 100, 200)).toBe(false)
    quotes.clear()
    expect(quotes.sum(['CE', 'PE'], 101)).toBeNull()
  })
})

describe('observed candle archive', () => {
  it('does not shrink recorded wicks when a builder restarts within the candle', () => {
    const archive = new PremiumArchive(null, 'restart')
    archive.record('pair|5m', { ...bar(60, 440), high: 503.7, low: 390 })
    archive.record('pair|5m', { ...bar(60, 445), high: 450, low: 430 })
    expect(archive.get('pair|5m', 60)).toMatchObject({ open: 440, high: 503.7, low: 390, close: 445 })
    archive.flush()
  })
  it('survives a restart and history refresh while accepting authoritative volume', () => {
    vi.useFakeTimers()
    const values = new Map<string, string>()
    const storage = {
      getItem: (k: string) => values.get(k) ?? null,
      setItem: (k: string, v: string) => {
        values.set(k, v)
      },
    }
    const archive = new PremiumArchive(storage, 'panel')
    const recorded = { time: 60, open: 200, high: 215, low: 190, close: 202 }
    archive.record('pair|1m', recorded)
    vi.advanceTimersByTime(1500)
    const restored = new PremiumArchive(storage, 'panel')
    expect(restored.merge('pair|1m', [{ ...bar(60, 200), volume: 42 }])).toEqual([
      { ...recorded, volume: 42 },
    ])
    expect(restored.merge('pair|5m', [bar(60, 999)])[0].close).toBe(999)
    expect(restored.merge('pair|1m', [], 61, 120)).toEqual([])
    expect(new PremiumArchive(storage, 'other-panel').merge('pair|1m', [])).toEqual([])
  })
  it('does not let a partial recording erase historical intrabar extrema', () => {
    const archive = new PremiumArchive(null, 'partial')
    archive.record('pair|5m', { ...bar(60, 440), high: 447.25, low: 430 })
    expect(archive.merge('pair|5m', [{ ...bar(60, 435), high: 503.7, low: 410 }])[0])
      .toMatchObject({ high: 503.7, low: 410, close: 440 })
    archive.flush()
  })
  it('bounds retained combinations and bars, reports persistence failure once', () => {
    vi.useFakeTimers()
    const failed = vi.fn()
    const archive = new PremiumArchive(
      {
        getItem: () => null,
        setItem: () => {
          throw new Error('quota')
        },
      },
      'panel',
      failed
    )
    for (let i = 0; i < 2002; i++) archive.record('pair|1m', bar(i, 10))
    expect(archive.merge('pair|1m', [])).toHaveLength(2000)
    expect(archive.get('pair|1m', 0)).toBeUndefined()
    archive.flush()
    archive.flush()
    expect(failed).toHaveBeenCalledTimes(1)
    for (let i = 0; i < 9; i++) archive.record(`pair${i}`, bar(60, 10))
    expect(archive.get('pair|1m', 2001)).toBeUndefined()
    archive.flush()
  })
})
