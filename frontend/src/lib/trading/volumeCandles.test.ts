import { DEFAULT_THEME, getChartType } from 'openalgo-charts'
import { describe, expect, it, vi } from 'vitest'
import { volumeHistogramType } from './volumeCandles'

// Exercise the chart engine's real device-pixel geometry, not just a scale factor.
function draw(volumes: number[], spacing = 28, dpr = 1, type = 'volume-candle') {
  const histogram = volumeHistogramType(type)
  const bars = volumes.map((volume, i) => ({
    x: (i + 0.5) * spacing,
    bar: { time: i + 1, open: 5, low: 3, high: 15, close: 12, volume },
  }))
  const columns = bars.map(({ x, bar }) => ({
    x,
    bar: { time: bar.time, open: 0, low: 0, close: bar.volume, high: bar.volume },
  }))
  const paint = (series: string, items: typeof bars | typeof columns) => {
    const fillRect = vi.fn<CanvasRenderingContext2D['fillRect']>()
    const ctx = { fillRect } as unknown as CanvasRenderingContext2D
    getChartType(series).draw(
      ctx,
      items,
      (v) => 500 - v,
      spacing,
      dpr,
      { borderVisible: false, wickVisible: false },
      { theme: DEFAULT_THEME, plotHeight: 500, maxVolume: Math.max(...volumes) }
    )
    return fillRect.mock.calls
  }
  const bodies = paint(type, bars)
  const histogramBars = paint(histogram, columns)
  expect(bars.map((item) => item.bar.volume)).toEqual(volumes)
  return {
    bodies: bodies.map(([x, , width]) => [x, width]),
    columns: histogramBars.map(([x, , width]) => [x, width]),
    heights: histogramBars.map(([, , , height]) => height),
  }
}

describe('Volume Candles', () => {
  it.each([
    [28, 1],
    [12.5, 2],
    [7, 1.25],
    [3, 1],
  ])('aligns both layers at spacing %i and pixel ratio %i', (spacing, dpr) => {
    const { bodies, columns } = draw([0, 10, 30, 60, 400], spacing, dpr)
    expect(bodies).toHaveLength(5)
    expect(columns).toEqual(bodies)
    bodies.forEach(([x, width], i) => {
      expect(width).toBeGreaterThanOrEqual(1)
      if (i) expect(bodies[i - 1][0] + bodies[i - 1][1]).toBeLessThanOrEqual(x)
    })
  })

  it('bounds outliers without altering histogram heights or source data', () => {
    const a = draw([0, 10, 20, 30, 300], 60)
    const b = draw([0, 10, 20, 30, 3_000_000], 60)
    expect(a.heights).toEqual([1, 10, 20, 30, 300])
    expect(b.bodies).toEqual(a.bodies)
    expect(b.columns).toEqual(a.bodies)
    const widths = a.bodies.map(([, width]) => width)
    for (let i = 1; i < widths.length; i++) expect(widths[i]).toBeGreaterThan(widths[i - 1])
  })

  it('uses full-sized candles without volume and leaves ordinary histograms alone', () => {
    const empty = draw([0, 0, 0])
    const standard = draw([0, 1, 90], 28, 1, 'candlestick')
    expect(empty.bodies).toEqual(standard.bodies)
    expect(new Set(standard.columns.map(([, width]) => width)).size).toBe(1)
    expect(volumeHistogramType('line')).toBe('histogram')
  })

  it('recalculates a changed last bar and a new viewport without retaining the old scale', () => {
    const first = draw([20, 40, 10])
    const updated = draw([20, 40, 80])
    expect(updated.columns).toEqual(updated.bodies)
    expect(updated.bodies[2][1]).toBeGreaterThan(first.bodies[2][1])
    expect(draw([20, 40, 10])).toEqual(first)
  })
})
