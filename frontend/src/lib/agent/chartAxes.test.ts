import { describe, expect, it } from 'vitest'
import {
  axisNumber,
  categoryAxis,
  labelWidth,
  readMoments,
  seriesName,
  shownTicks,
  valueScale,
  valueText,
} from './chartAxes'

const IST_MS = 330 * 60 * 1000

describe('readMoments', () => {
  it('reads epoch seconds, epoch milliseconds and ISO dates, and nothing else', () => {
    const open = Date.UTC(2026, 11, 11, 3, 45)
    expect(readMoments([open / 1000], 'time')).toEqual([open])
    expect(readMoments([open], 'time')).toEqual([open])
    expect(readMoments(['2026-12-11 09:15'], 'x')).toEqual([open])
    expect(readMoments(['2026-12-11T03:45:00Z'], 'x')).toEqual([open])
    expect(readMoments(['2026-12-11T09:15:00+0530'], 'x')).toEqual([open])
    expect(readMoments(['2026-12-11'], 'expiry')).toEqual([Date.UTC(2026, 11, 11) - IST_MS])

    expect(readMoments([24000, 24100], 'time')).toBeNull()
    expect(readMoments(['Promoters', 'FIIs'], 'holder')).toBeNull()
    expect(readMoments(['2026-12-11', 'Total'], 'date')).toBeNull()
  })

  it('reads numbers as moments only in a field named for a time or a date', () => {
    const open = Date.UTC(2026, 11, 11, 3, 45)
    for (const field of [
      't',
      'dt',
      'time',
      'timestamp',
      'ts',
      'date',
      'datetime',
      'open_time',
      'tradeDate',
    ]) {
      expect(readMoments([open / 1000], field)).toEqual([open])
      expect(readMoments([open], field)).toEqual([open])
    }
    expect(readMoments([1.2e12, 9.8e12], 'market_cap')).toBeNull()
    expect(readMoments([2.5e9, 8e9], 'turnover')).toBeNull()
    for (const field of ['amt', 'net_amount', 'units', 'qty']) {
      expect(readMoments([open / 1000], field)).toBeNull()
    }
  })
})

describe('categoryAxis', () => {
  it('names a bare date in full without a time, and a moment with its time', () => {
    expect(categoryAxis(['2026-09-15', '2026-09-16'], 'date').names).toEqual([
      '15 Sep 2026',
      '16 Sep 2026',
    ])
    expect(categoryAxis(['2026-09-15 09:15', '2026-09-15 09:20'], 'time').names).toEqual([
      '15 Sep 2026, 09:15',
      '15 Sep 2026, 09:20',
    ])
  })

  it('names the year when the dates cross into a new one', () => {
    const daily = (year: number, month: number, day: number, count: number) =>
      Array.from({ length: count }, (_, index) =>
        new Date(Date.UTC(year, month, day + index)).toISOString().slice(0, 10)
      )

    expect(categoryAxis(daily(2026, 8, 15, 60), 'date').ticks[0]).toBe('15 Sep')
    expect(categoryAxis(daily(2026, 11, 24, 14), 'date').ticks.slice(7, 9)).toEqual([
      '31 Dec 2026',
      '01 Jan 2027',
    ])
    expect(new Set(categoryAxis(daily(2026, 10, 1, 120), 'date').ticks)).toEqual(
      new Set(['Nov 26', 'Dec 26', 'Jan 27', 'Feb 27'])
    )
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
      [[0, 5e-324], true],
      [[0, 5e-324], false],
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

  it('ends, with a few finite ticks, for values that differ only by float noise', () => {
    for (const values of [
      [0.3, 0.30000000000000004],
      [100, 100.00000000000001],
      [24000, 24000.000000000004],
    ]) {
      const scale = valueScale(values, 4, false)
      expect(scale.ticks.length).toBeGreaterThan(1)
      expect(scale.ticks.length).toBeLessThan(12)
      for (const tick of scale.ticks) expect(Number.isFinite(tick)).toBe(true)
      expect(scale.low).toBeLessThan(values[0])
      expect(scale.high).toBeGreaterThan(values[1])
    }
  })

  it('leaves out values too large to draw', () => {
    for (const [values, fromZero] of [
      [[1.7e308], true],
      [[-1.7e308, 5], true],
      [[0, 1.7e308], false],
      [[Number.POSITIVE_INFINITY, 3], false],
    ] as const) {
      const scale = valueScale(values, 4, fromZero)
      expect(Number.isFinite(scale.high - scale.low)).toBe(true)
      expect(scale.ticks.length).toBeGreaterThan(0)
      for (const tick of scale.ticks) expect(Number.isFinite(tick)).toBe(true)
    }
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

  it('writes as many decimals as the step needs, so small ticks read apart', () => {
    const ticks = write([0.000012, 0.00001234, 0.0000125])
    expect(ticks.length).toBeGreaterThan(1)
    expect(new Set(ticks).size).toBe(ticks.length)
    for (const tick of ticks) expect(Number(tick)).toBeGreaterThan(0)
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

describe('valueText', () => {
  it('writes a value at its own precision, without float noise', () => {
    expect(valueText(83.1225)).toBe('83.1225')
    expect(valueText(397.5)).toBe('397.50')
    expect(valueText(24150)).toBe('24,150')
    expect(valueText(1234567.891)).toBe('12,34,567.891')
    expect(valueText(0.00001234)).toBe('0.00001234')
    expect(valueText(0.1 + 0.2)).toBe('0.3')
  })
})

describe('shownTicks', () => {
  it('picks the labels of 20,000 rows in one pass, each whole and apart', () => {
    const labels = Array.from({ length: 20_000 }, (_, index) => `${'Category '.repeat(10)}${index}`)
    let reads = 0
    const centreOf = (index: number) => {
      reads += 1
      return 40 + (index * 520) / (labels.length - 1)
    }

    const shown = shownTicks(labels, centreOf, 600)

    expect(reads).toBeLessThan(labels.length)
    expect(shown.map(({ index }) => index)).toEqual([0])
  })

  it('leaves room between the labels it draws', () => {
    const labels = Array.from({ length: 60 }, (_, index) => `${10 + (index % 20)} Sep`)
    const shown = shownTicks(labels, (index) => 40 + index * 9, 600)

    expect(shown.length).toBeGreaterThan(3)
    expect(shown[0].index).toBe(0)
    for (const [order, tick] of shown.entries()) {
      if (order === 0) continue
      const before = shown[order - 1]
      expect(tick.x - before.x).toBeGreaterThanOrEqual(labelWidth(labels[tick.index]))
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
