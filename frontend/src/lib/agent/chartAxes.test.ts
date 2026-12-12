import { describe, expect, it } from 'vitest'
import { axisNumber, categoryAxis, readMoments, seriesName, valueScale } from './chartAxes'

const IST_MS = 330 * 60 * 1000

describe('readMoments', () => {
  it('reads epoch seconds, epoch milliseconds and ISO dates, and nothing else', () => {
    const open = Date.UTC(2026, 11, 11, 3, 45)
    expect(readMoments([open / 1000])).toEqual([open])
    expect(readMoments([open])).toEqual([open])
    expect(readMoments(['2026-12-11 09:15'])).toEqual([open])
    expect(readMoments(['2026-12-11T03:45:00Z'])).toEqual([open])
    expect(readMoments(['2026-12-11T09:15:00+0530'])).toEqual([open])
    expect(readMoments(['2026-12-11'])).toEqual([Date.UTC(2026, 11, 11) - IST_MS])

    expect(readMoments([24000, 24100])).toBeNull()
    expect(readMoments(['Promoters', 'FIIs'])).toBeNull()
    expect(readMoments(['2026-12-11', 'Total'])).toBeNull()
  })
})

describe('categoryAxis', () => {
  it('names a bare date in full without a time, and a moment with its time', () => {
    expect(categoryAxis(['2026-09-15', '2026-09-16']).names).toEqual(['15 Sep 2026', '16 Sep 2026'])
    expect(categoryAxis(['2026-09-15 09:15', '2026-09-15 09:20']).names).toEqual([
      '15 Sep 2026, 09:15',
      '15 Sep 2026, 09:20',
    ])
  })
})

describe('valueScale', () => {
  it('fits data with room on both sides, never below 0 for data that is not', () => {
    const fitted = valueScale([270, 400], 4, false)
    expect(fitted?.low).toBeGreaterThan(250)
    expect(fitted?.low).toBeLessThan(270)
    expect(fitted?.high).toBeGreaterThan(400)
    expect(valueScale([2, 100], 4, false)?.low).toBe(0)

    const flat = valueScale([25000, 25000], 4, false)
    expect(flat?.low).toBeLessThan(25000)
    expect(flat?.high).toBeGreaterThan(25000)
  })

  it('gives a column of zeros, one flat value, one point or no values a drawable span', () => {
    for (const [values, fromZero] of [
      [[0, 0], false],
      [[0, 0], true],
      [[100, 100], false],
      [[-5], false],
      [[272.5], false],
      [[], false],
      [[Number.NaN], true],
    ] as const) {
      const scale = valueScale(values, 4, fromZero)
      expect(scale.high - scale.low).toBeGreaterThan(0)
      expect(Number.isFinite(scale.high - scale.low)).toBe(true)
      expect(scale.step).toBeGreaterThan(0)
      expect(scale.ticks.length).toBeGreaterThan(0)
      for (const tick of scale.ticks) expect(Number.isFinite(tick)).toBe(true)
      for (const value of values.filter(Number.isFinite)) {
        expect(value).toBeGreaterThanOrEqual(scale.low)
        expect(value).toBeLessThanOrEqual(scale.high)
      }
    }
    expect(valueScale([0, 0], 4, false)).toMatchObject({ low: 0, high: 1 })
  })

  it('starts bars at 0 and ends them on a round value', () => {
    expect(valueScale([270, 400], 4, true)).toMatchObject({ low: 0, high: 400 })
    expect(valueScale([-30, 70], 4, true)).toMatchObject({ low: -40, high: 80 })
  })
})

describe('axisNumber', () => {
  const write = (values: number[]) => {
    const scale = valueScale(values, 4, false)
    if (!scale) throw new Error('no scale')
    return scale.ticks.map(axisNumber(scale))
  }

  it('writes ticks under ten lakh in full, in Indian grouping', () => {
    expect(write([20000, 120000])).toContain('1,20,000')
    expect(write([99500, 100500])).toContain('1,00,000')
    expect(write([272.5, 290])).toContain('280')
  })

  it('writes lakh and crore where ticks are that large', () => {
    expect(write([1200000, 5000000])).toContain('40L')
    expect(write([12000000, 15000000])).toContain('1.3Cr')
  })

  it('never writes K, M or B', () => {
    for (const values of [
      [1500, 14000],
      [80000, 95000],
      [2.5e6, 9e6],
      [3e8, 9e9],
    ]) {
      for (const tick of write(values)) expect(tick).not.toMatch(/[KMB]/)
    }
  })
})

describe('seriesName', () => {
  it("takes the view's label, or puts the field in words", () => {
    expect(seriesName('call_oi', 'Calls')).toBe('Calls')
    expect(seriesName('call_oi')).toBe('Call OI')
    expect(seriesName('value', '  ')).toBe('Value')
    expect(seriesName('netPnl')).toBe('Net P&L')
    expect(seriesName('NIFTY')).toBe('NIFTY')
  })
})
