/**
 * Number formats of the Backtest Report and the correlation colour scale it
 * shares with the Portfolio Analyzer.
 */
import { MISSING } from '@/lib/classes'
import { formatIndian } from '@/lib/trading/format'

/** What a figure reads when the server did not send it. */
export { MISSING }

export const pct = (v: number | null | undefined, dp = 2) =>
  v === null || v === undefined ? MISSING : `${formatIndian(v * 100, dp)}%`
export const num = (v: number | null | undefined, dp = 2) =>
  v === null || v === undefined ? MISSING : formatIndian(v, dp)
export const money = (v: number) => `₹${formatIndian(v, 0)}`

/**
 * Correlation as a diverging colour: loss for moving together, info for moving
 * apart, nothing at zero. Alpha carries strength so a near-zero correlation
 * reads as absence rather than as a pale colour.
 */
export function correlationColour(v: number | null): string {
  if (v === null) return 'transparent'
  const a = Math.min(Math.abs(v), 1) * 0.85
  return `color-mix(in oklab, var(${v >= 0 ? '--loss' : '--info'}) ${(a * 100).toFixed(1)}%, transparent)`
}
