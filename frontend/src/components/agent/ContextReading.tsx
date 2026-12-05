/**
 * How full the model's context is, with Compact now beside it.
 *
 * Shown from half of a known window. From the warning share the server
 * condenses the chat after a turn on its own; Compact now does it at once, on
 * the operator's word.
 */

import { Gauge } from 'lucide-react'
import { CONTEXT_WARNING_PERCENT, type ContextReading } from '@/lib/agent/context'
import { cn } from '@/lib/utils'

const compactNumber = new Intl.NumberFormat('en-US', {
  notation: 'compact',
  maximumFractionDigits: 1,
})

export const COMPACT_NOW = 'Compact now'
export const COMPACTING = 'Compacting...'

export function contextLabel(reading: ContextReading): string {
  return `Context ${compactNumber.format(reading.tokens)} (${reading.percent}% of ${compactNumber.format(reading.window)})`
}

export function ContextReadingPill({
  reading,
  busy,
  pending,
  onCompact,
  className,
}: {
  reading: ContextReading
  /** A turn is running; the chat cannot be condensed under it. */
  busy: boolean
  /** Compact now was asked for and has not answered yet. */
  pending: boolean
  /** Omitted where the chat cannot be condensed by OpenAlgo, such as an engine's. */
  onCompact?: () => void
  className?: string
}) {
  const warning = reading.percent >= CONTEXT_WARNING_PERCENT
  return (
    <div
      data-testid="context-reading"
      className={cn(
        'flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] leading-none',
        warning
          ? 'border-amber-500/50 bg-amber-50 text-amber-900 dark:border-amber-600/50 dark:bg-amber-950/40 dark:text-amber-200'
          : 'border-border bg-muted/40 text-muted-foreground',
        className
      )}
      title={`The conversation fills ${reading.percent}% of the model's context. Compact now summarizes the earlier turns into a short note; the whole conversation stays here.`}
    >
      <Gauge className="h-3.5 w-3.5 shrink-0" aria-hidden />
      <output className="tabular-nums">{contextLabel(reading)}</output>
      {onCompact && (
        <button
          type="button"
          className="rounded-full px-1 font-medium text-primary hover:underline disabled:cursor-not-allowed disabled:no-underline disabled:opacity-50"
          disabled={busy || pending}
          onClick={onCompact}
          title={busy ? 'Wait for the answer to finish first' : undefined}
        >
          {pending ? COMPACTING : COMPACT_NOW}
        </button>
      )}
    </div>
  )
}
