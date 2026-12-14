/**
 * The composer's context ring: how full the model's context is, with Compact
 * context and Start fresh in its popover.
 */

import { Gauge, RotateCcw, Shrink } from 'lucide-react'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'
import {
  CONTEXT_DANGER_PERCENT,
  CONTEXT_WARNING_PERCENT,
  type ContextReading,
} from '@/lib/agent/context'
import { type ContextControls, START_FRESH_KEYS } from '@/lib/agent/useContextControls'
import { cn } from '@/lib/utils'

export const CONTEXT_TITLE = 'Context'
export const NO_READING = "No reading yet. It shows after the bot's next reply."
export const UNKNOWN_WINDOW = "This model's context window is not known, so there is no share."
export const COMPACT_CONTEXT = 'Compact context'
export const COMPACT_HINT =
  'Summarizes older messages into a short note. The whole conversation stays here.'
export const COMPACTING = 'Compacting...'
export const START_FRESH = 'Start fresh'
export const START_FRESH_HINT =
  'The bot stops reading the messages above. Nothing is deleted; memory and learned skills stay.'
export const STARTING_FRESH = 'Starting fresh...'

type Tone = 'quiet' | 'warning' | 'danger'

const TONE_INK: Record<Tone, string> = {
  quiet: 'text-muted-foreground',
  warning: 'text-amber-600 dark:text-amber-400',
  danger: 'text-destructive',
}
const TONE_FILL: Record<Tone, string> = {
  quiet: 'bg-muted-foreground',
  warning: 'bg-amber-500',
  danger: 'bg-destructive',
}

function toneOf(percent: number): Tone {
  if (percent < CONTEXT_WARNING_PERCENT) return 'quiet'
  return percent < CONTEXT_DANGER_PERCENT ? 'warning' : 'danger'
}

const tokenCount = new Intl.NumberFormat('en-US', {
  notation: 'compact',
  maximumFractionDigits: 1,
})

const RING = 16
const RADIUS = 6
const LENGTH = 2 * Math.PI * RADIUS

function Ring({ percent }: { percent: number }) {
  const filled = (LENGTH * Math.min(100, Math.max(4, percent))) / 100
  return (
    <svg
      aria-hidden
      width={RING}
      height={RING}
      viewBox={`0 0 ${RING} ${RING}`}
      fill="none"
      stroke="currentColor"
      strokeWidth={1.75}
      className="-rotate-90"
    >
      <circle cx={RING / 2} cy={RING / 2} r={RADIUS} opacity={0.3} />
      <circle
        cx={RING / 2}
        cy={RING / 2}
        r={RADIUS}
        strokeLinecap="round"
        strokeDasharray={`${filled} ${LENGTH}`}
      />
    </svg>
  )
}

/** The ring's name, which says the share when there is one. */
export function ringLabel(reading: ContextReading | null): string {
  return reading?.percent != null ? `Context: ${reading.percent}% used` : CONTEXT_TITLE
}

function Meter({ reading }: { reading: ContextReading }) {
  if (reading.percent === null || reading.window === null) {
    return (
      <div className="space-y-1 px-1">
        <p className="text-[13px] font-medium tabular-nums">
          {tokenCount.format(reading.tokens)} tokens used
        </p>
        <p className="text-[11px] leading-relaxed text-muted-foreground">{UNKNOWN_WINDOW}</p>
      </div>
    )
  }
  const tone = toneOf(reading.percent)
  return (
    <div className="space-y-1.5 px-1" data-testid="context-meter">
      <div className="flex items-baseline gap-3 text-[13px]">
        <span className={cn('font-medium tabular-nums', tone !== 'quiet' && TONE_INK[tone])}>
          {reading.percent}% used
        </span>
        <span className="ms-auto text-[11px] tabular-nums text-muted-foreground">
          {tokenCount.format(reading.tokens)} of {tokenCount.format(reading.window)} tokens
        </span>
      </div>
      <div aria-hidden className="h-1 overflow-hidden rounded-full bg-muted">
        <div
          className={cn('h-full rounded-full', TONE_FILL[tone])}
          style={{ width: `${Math.min(100, reading.percent)}%` }}
        />
      </div>
    </div>
  )
}

const ROW =
  'flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-xs transition-colors hover:bg-muted disabled:cursor-not-allowed disabled:opacity-50 disabled:hover:bg-transparent'

export function ContextRing({
  controls,
  disabled = false,
}: {
  controls: ContextControls
  /** The composer cannot be used yet. */
  disabled?: boolean
}) {
  const { reading, open, setOpen, compacting, startingFresh, note } = controls
  const working = compacting || startingFresh
  const tone = reading?.percent != null ? toneOf(reading.percent) : 'quiet'
  const label = ringLabel(reading)
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild disabled={disabled}>
        <button
          type="button"
          aria-label={label}
          title={label}
          data-testid="context-ring"
          className={cn(
            'flex h-7 w-7 shrink-0 items-center justify-center rounded-full transition-colors hover:bg-muted',
            TONE_INK[tone],
            open && 'bg-muted text-foreground'
          )}
        >
          {reading?.percent != null ? (
            <Ring percent={reading.percent} />
          ) : (
            <Gauge className="h-4 w-4" aria-hidden />
          )}
        </button>
      </PopoverTrigger>
      <PopoverContent
        side="top"
        align="end"
        className="w-72 space-y-2 p-2"
        aria-label={CONTEXT_TITLE}
      >
        <p className="px-1 text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
          {CONTEXT_TITLE}
        </p>
        {reading ? (
          <Meter reading={reading} />
        ) : (
          <p className="px-1 text-xs text-muted-foreground">{NO_READING}</p>
        )}
        <div className="h-px bg-border" />
        <button
          type="button"
          className={ROW}
          disabled={working}
          title={COMPACT_HINT}
          onClick={controls.compact}
        >
          <Shrink className="h-4 w-4 shrink-0 text-muted-foreground" aria-hidden />
          <span>{compacting ? COMPACTING : COMPACT_CONTEXT}</span>
        </button>
        <button
          type="button"
          className={ROW}
          disabled={working}
          title={START_FRESH_HINT}
          aria-keyshortcuts="Control+Shift+K Meta+Shift+K"
          onClick={controls.startFresh}
        >
          <RotateCcw className="h-4 w-4 shrink-0 text-muted-foreground" aria-hidden />
          <span>{startingFresh ? STARTING_FRESH : START_FRESH}</span>
          <kbd className="ms-auto font-sans text-[10px] text-muted-foreground">
            {START_FRESH_KEYS}
          </kbd>
        </button>
        {note && (
          <p className="px-1 text-[11px] leading-relaxed text-destructive" role="alert">
            {note}
          </p>
        )}
      </PopoverContent>
    </Popover>
  )
}
