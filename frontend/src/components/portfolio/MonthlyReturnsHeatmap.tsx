/**
 * Month-by-month returns grid — years down, months across, one chip per cell.
 *
 * This is how an investor actually reads a track record: not "CAGR 18%" but
 * "which months hurt, and did the bad ones cluster". A single annualised
 * number cannot show a run of four negative months, and that run is what makes
 * people abandon a strategy.
 */
interface Props {
  years: string[]
  columns: string[]
  /**
   * Fractions as openstatz returns them (0.1728 = 17.28%), null where the
   * month is absent. Not percentages -- formatting them as though they were
   * showed a 17% year as '0.2%'.
   */
  values: (number | null)[][]
}

export function MonthlyReturnsHeatmap({ years, columns, values }: Props) {
  const flat = values.flat().filter((v): v is number => v !== null)
  // Scale colour to the data's own worst move, so a calm portfolio is not
  // washed out and a violent one is not saturated.
  const extent = Math.max(...flat.map(Math.abs), 0.01)

  const cell = (v: number | null) => {
    if (v === null || Number.isNaN(v)) return 'transparent'
    const a = Math.min(Math.abs(v) / extent, 1) * 0.85
    // The theme's profit and loss at the same strength the size of the move earns.
    return `color-mix(in oklab, var(${v >= 0 ? '--profit' : '--loss'}) ${(a * 100).toFixed(1)}%, transparent)`
  }

  return (
    <div className="overflow-x-auto">
      <div
        className="grid gap-1"
        style={{ gridTemplateColumns: `2.5rem repeat(${columns.length}, minmax(2.25rem, 1fr))` }}
      >
        <div />
        {/* One column per month of the returns grid, so a month's label is unique. */}
        {columns.map((c) => (
          <div key={c} className="text-text-3 pb-1 text-center text-xs font-medium">
            {c.charAt(0)}
          </div>
        ))}

        {years.map((y, i) => (
          <div key={y} className="contents">
            <div className="text-text-2 flex items-center font-mono text-xs">{y}</div>
            {columns.map((c, j) => {
              const v = values[i]?.[j] ?? null
              return (
                <div
                  key={`${y}-${c}-${j}`}
                  className="text-foreground rounded-md border border-grid px-1 py-2 text-center font-mono text-xs tabular-nums"
                  style={{ background: cell(v) }}
                >
                  {v === null || Number.isNaN(v) ? '' : (v * 100).toFixed(1)}
                </div>
              )
            })}
          </div>
        ))}
      </div>
    </div>
  )
}
