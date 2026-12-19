/**
 * Shared pieces of the Backtest Report: the table frame the tabs draw their
 * tables in, the correlation grid and its scale (shared with the Portfolio
 * Analyzer), and the footnote.
 */
import type * as React from 'react'
import { cn } from '@/lib/utils'
import { correlationColour, MISSING } from './reportFormat'
import { THEAD_ROW } from './toolClasses'

/** A panel-wide table that scrolls sideways inside its panel when it is wider. */
export function ReportTable({ className, children, ...props }: React.ComponentProps<'table'>) {
  return (
    <div className="overflow-x-auto">
      <table className={cn('w-full text-sm leading-5', className)} {...props}>
        {children}
      </table>
    </div>
  )
}

/** The head row of a report table. */
export function HeadRow({ children }: { children: React.ReactNode }) {
  return (
    <thead>
      <tr className={THEAD_ROW}>{children}</tr>
    </thead>
  )
}

/** The scale under a correlation grid: apart, none, together. */
export function CorrelationLegend({ className }: { className?: string }) {
  return (
    <div className={cn('flex items-center gap-2 font-mono text-[11px] leading-4', className)}>
      <span className="text-text-3">-1</span>
      <span
        aria-hidden="true"
        className="h-1.5 w-32 rounded-full bg-[linear-gradient(90deg,color-mix(in_oklab,var(--info)_85%,transparent),transparent,color-mix(in_oklab,var(--loss)_85%,transparent))] ring-1 ring-grid ring-inset"
      />
      <span className="text-text-3">+1</span>
    </div>
  )
}

/** Correlation heatmap. Null cells are drawn empty rather than as a colour. */
export function CorrelationHeatmap({
  symbols,
  matrix,
}: {
  symbols: string[]
  matrix: (number | null)[][]
}) {
  return (
    <div className="overflow-x-auto">
      <table className="border-separate border-spacing-0.5 text-xs">
        <thead>
          <tr>
            <th className="p-1" />
            {symbols.map((s) => (
              <th key={s} className="text-text-2 p-1 text-left font-mono font-medium">
                {s}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {symbols.map((row, i) => (
            <tr key={row}>
              <td className="text-text-2 p-1 pr-2 font-mono font-medium whitespace-nowrap">
                {row}
              </td>
              {symbols.map((col, j) => {
                const v = matrix[i]?.[j] ?? null
                return (
                  <td
                    key={col}
                    className="text-foreground h-12 min-w-14 rounded-sm border border-grid p-1.5 text-center font-mono tabular-nums"
                    style={{ background: correlationColour(v) }}
                    title={v === null ? 'too little overlap to measure' : `${row} vs ${col}`}
                  >
                    {v === null ? MISSING : v.toFixed(2)}
                  </td>
                )
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

/** A note set apart at the foot of a tab, such as the method behind a figure. */
export function Footnote({ className, ...props }: React.ComponentProps<'p'>) {
  return (
    <p className={cn('text-text-3 px-3 py-3 text-xs leading-4 xl:px-4', className)} {...props} />
  )
}
