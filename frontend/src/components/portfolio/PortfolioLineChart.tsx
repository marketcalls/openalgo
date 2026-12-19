/**
 * Interactive line/area chart for the backtest report, on openalgo-charts.
 *
 * Replaces a static SVG: an equity curve is something an investor reads by
 * pointing at it — "what was I worth in March 2022", "how deep was that dip" —
 * and a picture cannot answer either. The engine gives crosshair, tooltip,
 * zoom and pan for free, and it is the same renderer the trading terminal uses,
 * so the two look and behave alike.
 */
import { createChart } from 'openalgo-charts'
import { useEffect, useRef, useState } from 'react'
import { buildChartTheme, resolveCssColor } from '@/lib/trading/chartTheme'
import { formatDate, formatIndian } from '@/lib/trading/format'
import { cn } from '@/lib/utils'
import { useThemeStore } from '@/stores/themeStore'
import { MISSING } from './reportFormat'

export interface SeriesSpec {
  name: string
  /** Any CSS colour, a theme token such as `var(--foreground)` included. */
  color: string
  data: { date: string; value: number }[]
  /** Fill under the line — right for a single equity curve, wrong for a pair. */
  area?: boolean
  /** Dashed for a comparison line, so it reads as secondary without colour. */
  lineStyle?: 'solid' | 'dashed' | 'dotted'
  lineWidth?: number
}

interface Props {
  series: SeriesSpec[]
  height?: number
  /** Formats the crosshair readout; defaults to a plain number. */
  format?: (v: number) => string
}

/** ISO date -> epoch seconds, which is what the chart indexes on. */
const toEpoch = (iso: string) => Math.floor(new Date(`${iso}T00:00:00Z`).getTime() / 1000)

export function PortfolioLineChart({ series, height = 320, format }: Props) {
  const holder = useRef<HTMLDivElement>(null)
  const [readout, setReadout] = useState<{ label: string; values: string[] } | null>(null)
  const { mode, appMode } = useThemeStore()

  useEffect(() => {
    const el = holder.current
    if (!el || series.length === 0) return

    // The terminal's own theme builder, so the report and the trading chart
    // are the same chart wearing the same colours.
    // No height option: the engine sizes itself to its container, which the
    // wrapper below fixes.
    const chart = createChart(el, { theme: buildChartTheme(mode, appMode) })

    // The canvas cannot read a CSS variable, so each colour is resolved in the
    // current look; the effect reruns when the look changes.
    const handles = series.map((s) => {
      const color = resolveCssColor(s.color)
      // The fill fades the line's own colour to nothing, as the hex alphas did.
      const rgb =
        color
          .match(/[\d.]+/g)
          ?.slice(0, 3)
          .join(',') ?? '0,0,0'
      return chart.addSeries(s.area ? 'area' : 'line', {
        style: {
          color,
          lineWidth: s.lineWidth ?? 2,
          lineStyle: s.lineStyle ?? 'solid',
          topColor: `rgba(${rgb},0.2)`,
          bottomColor: `rgba(${rgb},0)`,
        },
      })
    })

    series.forEach((s, i) => {
      handles[i].setData(
        s.data.map((p) => ({ time: toEpoch(p.date), value: p.value, close: p.value }))
      )
    })

    const longest = series.reduce((a, b) => (a.data.length >= b.data.length ? a : b))
    chart.timeScale.fitContent(longest.data.length)

    // Crosshair readout. The chart is canvas-only and ships no DOM, so the
    // label is ours to render — which also keeps it styled like the rest of
    // the page rather than like a chart library.
    chart.subscribeCrosshairMove((e) => {
      const i = e.index
      if (i === null || i < 0 || i >= longest.data.length) {
        setReadout(null)
        return
      }
      setReadout({
        label: formatDate(longest.data[i]?.date),
        values: series.map((s) => {
          const v = s.data[i]?.value
          return v === undefined ? MISSING : format ? format(v) : formatIndian(v, 2)
        }),
      })
    })

    // The engine tracks its own container size, so there is no resize call to
    // make here; destroying it on unmount is the whole cleanup.
    return () => chart.destroy()
  }, [series, format, mode, appMode])

  return (
    <div className="space-y-2">
      <div className="flex min-h-4 flex-wrap items-center gap-x-4 gap-y-1 text-xs leading-4">
        {series.map((s, i) => (
          <span key={s.name} className="flex items-center gap-1.5">
            {/* The key draws the line itself: its colour and, for a comparison, its dash. */}
            <span
              aria-hidden="true"
              className={cn(
                'inline-block w-3 border-t-2',
                s.lineStyle === 'dashed' && 'border-dashed',
                s.lineStyle === 'dotted' && 'border-dotted'
              )}
              style={{ borderColor: s.color }}
            />
            <span className="text-text-2">{s.name}</span>
            <span className="text-foreground font-mono tabular-nums">
              {readout?.values[i] ?? ''}
            </span>
          </span>
        ))}
        {readout && (
          <span className="text-text-3 ml-auto font-mono tabular-nums">{readout.label}</span>
        )}
      </div>
      <div ref={holder} style={{ height }} />
    </div>
  )
}
