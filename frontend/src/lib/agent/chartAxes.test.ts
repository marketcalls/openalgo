import { describe, expect, it } from 'vitest'
import { categoryAxis, libraryChartArgs, readMoments, seriesName } from './chartAxes'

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

describe('seriesName', () => {
  it("takes the view's label, or puts the field in words", () => {
    expect(seriesName('call_oi', 'Calls')).toBe('Calls')
    expect(seriesName('call_oi')).toBe('Call OI')
    expect(seriesName('value', '  ')).toBe('Value')
    expect(seriesName('netPnl')).toBe('Net P&L')
    expect(seriesName('NIFTY')).toBe('NIFTY')
  })
})

describe('libraryChartArgs', () => {
  it('names each series by its label or its field in words, and reads figures written as text', () => {
    const args = libraryChartArgs({
      type: 'bar',
      data: [{ s: 'NIFTY', call_oi: '4', pe_oi: 3, note: 'x' }],
      x: 's',
      series: ['call_oi', 'pe_oi'],
      labels: ['Calls'],
    })
    expect(args).toEqual({
      type: 'bar',
      data: [{ s: 'NIFTY', Calls: 4, 'PE OI': 3 }],
      x: 's',
      series: ['Calls', 'PE OI'],
    })
  })

  it('keeps the field names when a label would take the x column or another series', () => {
    const args = libraryChartArgs({
      type: 'line',
      data: [{ day: 'a', v: 1, w: 2 }],
      x: 'day',
      series: ['v', 'w'],
      labels: ['day', 'day'],
    })
    expect(args.series).toEqual(['v', 'w'])
  })

  it('writes a column of moments as Indian dates, in full where short ones would repeat', () => {
    const open = Date.UTC(2026, 11, 11, 3, 45) / 1000
    const day = libraryChartArgs({
      type: 'line',
      data: [
        { date: '2026-12-07', c: 1 },
        { date: '2026-12-08', c: 2 },
      ],
    })
    expect(day.data.map((row) => row.date)).toEqual(['07 Dec', '08 Dec'])
    const intraday = libraryChartArgs({
      type: 'line',
      data: [
        { time: open, c: 1 },
        { time: open + 86_400, c: 2 },
        { time: open + 90_000, c: 3 },
      ],
      x: 'time',
    })
    expect(intraday.data.map((row) => row.time)).toEqual([
      '11 Dec 2026, 09:15',
      '12 Dec 2026, 09:15',
      '12 Dec 2026, 10:15',
    ])
  })

  it('keeps a missing figure missing, never a zero bar or point', () => {
    const bars = libraryChartArgs({
      type: 'bar',
      data: [
        { strike: '24000', oi: 1200 },
        { strike: '24100', oi: null },
        { strike: '24200' },
        { strike: '24300', oi: 'n/a' },
      ],
      x: 'strike',
      series: ['oi'],
    })
    expect(bars.data.map((row) => row.OI)).toEqual([1200, null, null, null])

    const points = libraryChartArgs({
      type: 'scatter',
      data: [
        { beta: null, ret: 10 },
        { beta: 0.8, ret: null },
      ],
      x: 'beta',
      series: ['ret'],
    })
    expect(points.data).toEqual([
      { beta: null, Ret: 10 },
      { beta: 0.8, Ret: null },
    ])
  })

  it('keeps a scatter x as a number and passes format, stacked and height on', () => {
    const args = libraryChartArgs({
      type: 'scatter',
      data: [{ beta: '0.8', ret: 10 }],
      x: 'beta',
      series: ['ret'],
      stacked: true,
      height: 200,
      format: 'number',
    })
    expect(args).toEqual({
      type: 'scatter',
      data: [{ beta: 0.8, Ret: 10 }],
      x: 'beta',
      series: ['Ret'],
      format: 'number',
      stacked: true,
      height: 200,
    })
  })
})
