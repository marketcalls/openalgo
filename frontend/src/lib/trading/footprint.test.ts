import type { Bar, BarsRequest } from 'openalgo-charts'
import { describe, expect, it, vi } from 'vitest'
import { estimateFootprint, footprintSources, loadFootprint } from './footprint'

function bar(time: number, overrides: Partial<Bar> = {}): Bar {
  return { time, open: 101, low: 100, high: 102, close: 102, volume: 30, ...overrides }
}

describe('approximate footprint', () => {
  it('preserves the candle volume and estimates direction per tick', () => {
    const grid = estimateFootprint(
      [
        bar(10),
        bar(11, { close: 100, volume: 15 }),
        bar(12, { low: 101, high: 101, close: 101, volume: 4 }),
      ],
      [10],
      60,
      1,
      '1s'
    )!
    expect(grid.levels).toEqual([100, 101, 102])
    expect(grid.columns[0].cells.get(1)).toEqual({ buy: 12, sell: 7 })
    expect(grid.columns[0]).toMatchObject({ buy: 32, sell: 17, samples: 3 })
    expect(grid.peak).toBe(19)
  })
  it('bounds extreme ranges and preserves fractional volume', () => {
    const grid = estimateFootprint(
      [bar(0, { low: 1, high: 100001, close: 50001, volume: 0.015 })],
      [0],
      60,
      0.0001,
      '5s'
    )!
    expect(grid.levels.length).toBeLessThanOrEqual(16)
    expect(grid.columns[0].buy).toBeCloseTo(0.0075, 10)
    expect(grid.columns[0].sell).toBeCloseTo(0.0075, 10)
  })
  it('respects chart boundaries, gaps, duplicate updates and missing bars', () => {
    const bars = [bar(9), bar(70), bar(70, { volume: 11 }), bar(69), bar(130), bar(299), bar(360)]
    const grid = estimateFootprint(bars, [10, 70, 300], 60, 1, '5s')!
    expect(grid.columns.map((c) => c.buy)).toEqual([30, 11, 0])
    expect(grid.columns[2].cells.size).toBe(0)
  })
  it('ignores malformed or zero volume observations', () => {
    expect(
      estimateFootprint(
        [
          bar(1, { low: 103 }),
          bar(2, { volume: NaN }),
          bar(3, { volume: 0 }),
          bar(4, { close: Infinity }),
        ],
        [0],
        60,
        0.05,
        '1s'
      )
    ).toBeNull()
  })
  it('prefers one second when both are advertised and never requests unsupported data', async () => {
    expect(footprintSources(['5s', '1m', '1s'])).toEqual(['1s', '5s'])
    const feed = { getBars: vi.fn(async (_request: BarsRequest) => [bar(1)]) }
    expect(await load(feed, [])).toBeNull()
    expect(feed.getBars).not.toHaveBeenCalled()
    expect((await load(feed, ['5s', '1s']))?.source).toBe('1s')
    expect(feed.getBars).toHaveBeenCalledTimes(1)
    expect(feed.getBars.mock.calls[0][0]).toMatchObject({
      symbol: 'DEMO',
      exchange: 'NSE',
      interval: '1s',
      from: 0,
      to: 59,
    })
  })
  it.each(['empty', 'error', 'zero'])('falls back on %s one-second history', async (reason) => {
    const getBars = vi.fn(async ({ interval }: BarsRequest) => {
      if (interval === '5s') return [bar(5)]
      if (reason === 'error') throw new Error('history unavailable')
      return reason === 'empty' ? [] : [bar(1, { volume: 0 })]
    })
    expect((await load({ getBars }, ['1s', '5s']))?.source).toBe('5s')
    expect(getBars.mock.calls.map(([r]) => r.interval)).toEqual(['1s', '5s'])
  })
  it('does not fall back after the chart is closed', async () => {
    const controller = new AbortController()
    const getBars = vi.fn(async () => {
      controller.abort()
      return []
    })
    await expect(load({ getBars }, ['1s', '5s'], controller.signal)).rejects.toMatchObject({
      name: 'AbortError',
    })
    expect(getBars).toHaveBeenCalledTimes(1)
  })
  it('reports failure when the available feed fails', async () => {
    await expect(
      load(
        {
          getBars: async () => {
            throw new Error()
          },
        },
        ['5s']
      )
    ).rejects.toThrow('history unavailable')
  })
})
function load(
  feed: { getBars: (r: BarsRequest) => Promise<Bar[]> },
  sources: string[],
  signal = new AbortController().signal
) {
  return loadFootprint(feed, { symbol: 'DEMO', exchange: 'NSE', tick: 1 }, sources, [0], 60, signal)
}
