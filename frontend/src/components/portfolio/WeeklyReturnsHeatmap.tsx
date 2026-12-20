/**
 * Weekly returns as a chip grid for one year at a time, each chip carrying its
 * own week-ending date.
 *
 * Fifty-two weeks across a table is unreadable at a glance; picking one year
 * and showing its actual calendar dates is what lets a reader place a bad
 * week against an event they remember, rather than against an ISO week
 * number nobody thinks in.
 */
import { useMemo, useState } from 'react'
import type { CurvePoint } from '@/api/portfolio'
import { formatDate } from '@/lib/trading/format'

interface Props {
  /** Week-ending return points, one per calendar week, across the whole backtest. */
  series: CurvePoint[]
}

export function WeeklyReturnsHeatmap({ series }: Props) {
  const years = useMemo(
    () => Array.from(new Set(series.map((p) => p.date.slice(0, 4)))).sort(),
    [series]
  )
  const [year, setYear] = useState(years[years.length - 1] ?? '')

  // Fixed to the full dataset, not the visible year, so switching years does
  // not repaint a quiet year as dramatic simply because it is being viewed alone.
  const extent = Math.max(...series.map((p) => Math.abs(p.value)), 0.005)

  const cell = (v: number) => {
    const a = Math.min(Math.abs(v) / extent, 1) * 0.85
    // The theme's profit and loss at the same strength the size of the move earns.
    return `color-mix(in oklab, var(${v >= 0 ? '--profit' : '--loss'}) ${(a * 100).toFixed(1)}%, transparent)`
  }

  const rows = series.filter((p) => p.date.slice(0, 4) === year)

  if (years.length === 0) {
    return <p className="text-text-2 text-sm">Not enough history for weekly returns.</p>
  }

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-text-2 text-xs">{rows.length} weeks &middot; week-ending return</p>
        <select
          value={year}
          onChange={(e) => setYear(e.target.value)}
          className="border-edge bg-raised text-foreground focus-visible:outline-ring h-11 rounded-md border px-2 font-mono text-sm focus-visible:outline-2 md:h-8"
        >
          {years.map((y) => (
            <option key={y} value={y}>
              {y}
            </option>
          ))}
        </select>
      </div>

      <div className="flex flex-wrap gap-1.5">
        {rows.map((p) => (
          <div
            key={p.date}
            title={`Week ending ${formatDate(p.date)}: ${(p.value * 100).toFixed(2)}%`}
            className="border-grid w-20 rounded-md border p-2 text-center"
            style={{ background: cell(p.value) }}
          >
            <div className="text-foreground font-mono text-sm font-medium tabular-nums">
              {(p.value * 100).toFixed(1)}
            </div>
            <div className="text-text-2 mt-0.5 text-xs leading-4">{formatDate(p.date, false)}</div>
          </div>
        ))}
      </div>
    </div>
  )
}
