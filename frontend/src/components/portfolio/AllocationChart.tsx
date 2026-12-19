/**
 * Portfolio allocation over time — a stacked area of weights, 0 to 100%.
 *
 * The headline return hides what an investor most needs to see: a 60/40
 * portfolio that was never rebalanced does not stay 60/40, and by the end it
 * may be a different portfolio from the one they chose. Bands that visibly
 * widen and snap back on rebalance dates make that concrete in a way a final
 * weight column cannot.
 *
 * There is no cash band because the engine is long-only and fully invested —
 * weights always sum to 1. Drawing a flat zero would imply a capability that
 * does not exist.
 */
import { useState } from 'react'
import { cn } from '@/lib/utils'

interface Props {
  dates: string[]
  symbols: string[]
  series: Record<string, number[]>
  average: Record<string, number>
  height?: number
}

// The theme's five series colours, stable per position so a symbol keeps its
// colour between the chart and the legend. Bands six to ten repeat the five
// paler, and the legend beside the chart names every one.
const SERIES = ['--series-1', '--series-2', '--series-3', '--series-4', '--series-5']
const PALETTE = [
  ...SERIES.map((token) => `var(${token})`),
  ...SERIES.map((token) => `color-mix(in oklab, var(${token}) 50%, var(--surface))`),
]

export function AllocationChart({ dates, symbols, series, average, height = 300 }: Props) {
  const [hover, setHover] = useState<number | null>(null)
  if (dates.length === 0 || symbols.length === 0) return null

  const n = dates.length
  const x = (i: number) => (i / Math.max(n - 1, 1)) * 100

  // Cumulative bands, bottom to top. Each area is drawn as its own closed
  // polygon between the running total below it and above it.
  let running = new Array(n).fill(0)
  const bands = symbols.map((symbol, s) => {
    const values = series[symbol] ?? new Array(n).fill(0)
    const lower = running
    const upper = lower.map((v, i) => v + (values[i] ?? 0))
    running = upper
    const top = upper.map((v, i) => `${x(i).toFixed(3)},${(100 - v * 100).toFixed(3)}`)
    const bottom = lower.map((v, i) => `${x(i).toFixed(3)},${(100 - v * 100).toFixed(3)}`).reverse()
    return {
      symbol,
      colour: PALETTE[s % PALETTE.length],
      points: [...top, ...bottom].join(' '),
    }
  })

  return (
    <div className="space-y-2">
      <div className="flex items-start gap-4 max-md:flex-col max-md:items-stretch">
        <div className="relative ml-10 min-w-0 flex-1" style={{ height }}>
          <svg
            viewBox="0 0 100 100"
            preserveAspectRatio="none"
            className="h-full w-full"
            role="img"
            aria-label="Portfolio allocation over time"
            onMouseLeave={() => setHover(null)}
            onMouseMove={(e) => {
              const rect = e.currentTarget.getBoundingClientRect()
              const frac = (e.clientX - rect.left) / rect.width
              setHover(Math.min(n - 1, Math.max(0, Math.round(frac * (n - 1)))))
            }}
          >
            <title>Weight of each holding over the backtest</title>
            {bands.map((b) => (
              <polygon key={b.symbol} points={b.points} fill={b.colour} fillOpacity={0.85} />
            ))}
            {hover !== null && (
              <line
                x1={x(hover)}
                x2={x(hover)}
                y1={0}
                y2={100}
                stroke="currentColor"
                strokeWidth={0.3}
                vectorEffect="non-scaling-stroke"
                className="text-foreground"
              />
            )}
          </svg>
          <div className="text-text-3 pointer-events-none absolute inset-y-0 -left-10 flex w-8 flex-col justify-between text-right font-mono text-[11px] leading-none tabular-nums">
            <span>100%</span>
            <span>50%</span>
            <span>0%</span>
          </div>
        </div>

        <div className="w-full shrink-0 space-y-1 text-xs leading-4 md:w-44">
          {symbols.map((s, i) => (
            <div key={s} className="flex items-center gap-1.5">
              <span
                aria-hidden="true"
                className="inline-block size-2.5 shrink-0 rounded-[2px]"
                style={{ background: PALETTE[i % PALETTE.length] }}
              />
              <span className="text-foreground min-w-0 font-mono [overflow-wrap:anywhere]">
                {s}
              </span>
              <span className="text-text-2 ml-auto font-mono tabular-nums">
                {hover !== null
                  ? `${((series[s]?.[hover] ?? 0) * 100).toFixed(1)}%`
                  : `${((average[s] ?? 0) * 100).toFixed(1)}%`}
              </span>
            </div>
          ))}
          <div
            className={cn(
              'text-text-3 border-t border-line pt-1 text-xs',
              hover !== null && 'font-mono tabular-nums',
              '[--tw-border-style:var(--rule-style)]'
            )}
          >
            {hover !== null ? dates[hover] : 'average weight'}
          </div>
        </div>
      </div>

      <div className="text-text-3 ml-10 flex justify-between font-mono text-[11px] tabular-nums md:mr-48">
        <span>{dates[0]}</span>
        <span>{dates[dates.length - 1]}</span>
      </div>
    </div>
  )
}
