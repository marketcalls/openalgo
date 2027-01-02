import {
  candleGeometry,
  DEFAULT_HISTOGRAM_STYLE,
  getChartType,
  registerChartType,
  type SeriesType,
} from 'openalgo-charts'

type Items = Parameters<ReturnType<typeof getChartType>['draw']>[1]

/**
 * Use the same visible sample on each price/volume pair. Scale linearly between
 * a readable minimum and the full body width, clipping spikes at three times
 * the lower median. Empty markets keep the normal full-width candles.
 */
function widthScale(items: Items, read: (item: Items[number]) => number) {
  const volumes = items
    .map(read)
    .filter((v) => Number.isFinite(v) && v > 0)
    .sort((a, b) => a - b)
  if (!volumes.length) return () => 1
  const ceiling = Math.min(volumes[volumes.length - 1], 3 * volumes[(volumes.length - 1) >> 1])
  return (volume: number) =>
    Number.isFinite(volume) ? 0.2 + 0.8 * Math.min(1, Math.max(0, volume) / ceiling) : 0.2
}

// Registration accepts custom names, though addSeries types only the built-ins.
export const VOLUME_HISTOGRAM = 'volume-candle-histogram' as SeriesType

let installed = false

/** Install before creating the price series, even when the volume overlay is hidden. */
export function volumeHistogramType(chartType: string): SeriesType {
  if (chartType !== 'volume-candle') return 'histogram'
  if (installed) return VOLUME_HISTOGRAM

  const candles = getChartType('volume-candle')
  registerChartType('volume-candle', {
    ...candles,
    draw(ctx, items, toY, spacing, dpr, style, rc) {
      const scale = widthScale(items, (item) => item.bar.volume ?? 0)
      // Only the renderer sees normalized volume. Indicators, tooltips and
      // exports need actual volume. Keep native candle colors, wicks and borders.
      const scaled = items.map((item) => ({
        ...item,
        bar: { ...item.bar, volume: scale(item.bar.volume ?? 0) },
      }))
      candles.draw(ctx, scaled, toY, spacing, dpr, style, { ...rc, maxVolume: 1 })
    },
  })

  const histogram = getChartType('histogram')
  registerChartType(VOLUME_HISTOGRAM, {
    ...histogram,
    draw(ctx, items, toY, spacing, dpr, style) {
      const scale = widthScale(items, (item) => item.bar.close)
      const base = Math.round(toY(style.base ?? 0) * dpr)
      for (const { x, bar } of items) {
        const { bodyX, bodyW } = candleGeometry(x, spacing, dpr, scale(bar.close))
        const top = Math.round(toY(bar.close) * dpr)
        ctx.fillStyle = bar.color ?? style.color ?? DEFAULT_HISTOGRAM_STYLE.color
        ctx.fillRect(bodyX, Math.min(top, base), bodyW, Math.max(1, Math.abs(top - base)))
      }
    },
  })
  installed = true
  return VOLUME_HISTOGRAM
}
