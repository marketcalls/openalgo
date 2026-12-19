import { Badge } from '@/components/ui/badge'
import { STATUS_LABELS } from '@/types/python-strategy'

/*
 * The dot carries the status and the word stays in text colour. Green, red,
 * blue and orange mean money and sides in v3, so the host's statuses map onto
 * the state tones: running is the good, alive state; error is a loss; paused
 * waits on the calendar; a manual stop is simply off.
 */
const TONE = {
  running: 'status-done',
  scheduled: 'status-working',
  paused: 'status-warning',
  manually_stopped: 'status-off',
  stopped: 'status-off',
  error: 'status-failed',
} as const

/** A strategy's status as the host names it, with the word printed as sent. */
export function StrategyStatusPill({ status, className }: { status: string; className?: string }) {
  const tone = TONE[status as keyof typeof TONE] ?? 'status-unknown'
  return (
    <Badge variant={tone} className={className}>
      {STATUS_LABELS[status] || status}
    </Badge>
  )
}
