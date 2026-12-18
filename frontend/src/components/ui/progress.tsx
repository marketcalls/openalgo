import type * as React from 'react'

import { cn } from '@/lib/utils'

/**
 * threshold colours the fill by how full it is (loss below 50, warning from
 * 50, profit from 80). It stays the default because pages already pair their
 * own words with those bands, such as the password strength labels and the
 * web search allowance measured as what remains. accent is for plain progress
 * that carries no health reading.
 */
type ProgressTone = 'threshold' | 'accent' | 'profit' | 'warning' | 'loss'

interface ProgressProps extends React.ComponentProps<'div'> {
  value?: number
  max?: number
  tone?: ProgressTone
}

const TONE_FILL: Record<Exclude<ProgressTone, 'threshold'>, string> = {
  accent: 'bg-brand',
  profit: 'bg-profit',
  warning: 'bg-warning',
  loss: 'bg-loss',
}

function fillFor(tone: ProgressTone, percentage: number, indeterminate: boolean): string {
  if (tone !== 'threshold') return TONE_FILL[tone]
  // With no value there is no band to read, so the sweep takes the accent.
  if (indeterminate) return TONE_FILL.accent
  if (percentage >= 80) return 'bg-profit'
  if (percentage >= 50) return 'bg-warning'
  return 'bg-loss'
}

function Progress({ className, value, max = 100, tone = 'threshold', ...props }: ProgressProps) {
  // A page passes no value when the work has no known end (Master Contract
  // while it downloads). It still reports 0 to assistive tech, as it always has.
  const indeterminate = value === undefined
  const current = value ?? 0
  const percentage = Math.min(Math.max((current / max) * 100, 0), 100)

  return (
    <div
      role="progressbar"
      aria-valuemin={0}
      aria-valuemax={max}
      aria-valuenow={current}
      data-slot="progress"
      className={cn('relative h-1 w-full overflow-hidden rounded-full bg-raised', className)}
      {...props}
    >
      <div
        data-slot="progress-indicator"
        className={cn(
          'h-full rounded-full transition-[width] duration-300 ease-out motion-reduce:transition-none',
          fillFor(tone, percentage, indeterminate),
          indeterminate &&
            'animate-[progress-slide_1.2s_ease-in-out_infinite] motion-reduce:ml-[34%] motion-reduce:animate-none'
        )}
        style={{ width: indeterminate ? '32%' : `${percentage}%` }}
      />
    </div>
  )
}

export { Progress }
