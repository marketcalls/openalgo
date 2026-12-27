/**
 * The times the bot set to come back to this chat, above its composer, each
 * with where its answer also goes and Cancel; and one that could not start,
 * with why and Dismiss.
 */

import { Clock, X } from 'lucide-react'
import type { CheckBack, ReportChannel } from '@/api/agent'
import { AlsoSendMenu } from '@/components/agent/AlsoSendMenu'
import { Button } from '@/components/ui/button'
import { alsoSentLine } from '@/lib/agent/alsoSend'
import { istTime } from '@/lib/agent/istTime'
import { cn } from '@/lib/utils'

interface CheckBacksProps {
  items: readonly CheckBack[]
  error: string | null
  botName: string
  onCancel: (item: CheckBack) => void
  /** The alert channels set up now, which "Also send to" offers. */
  channels?: readonly ReportChannel[]
  /** Change where a waiting or paused one's answer also goes; no menu without it. */
  onSendTo?: (item: CheckBack, channel: ReportChannel, on: boolean) => void
  className?: string
}

type RowProps = Pick<CheckBacksProps, 'botName' | 'onCancel' | 'channels' | 'onSendTo'> & {
  item: CheckBack
}

const NO_CHANNELS: readonly ReportChannel[] = []
const STILL_TO_COME = new Set<CheckBack['status']>(['pending', 'paused'])

/** When it comes back, or why it does not, ahead of its note. */
function whenLine(item: CheckBack, botName: string): string {
  const due = istTime(item.due_at)
  switch (item.status) {
    case 'failed':
      return `Did not come back at ${due}: `
    case 'paused':
      return `Paused, does not start until resumed on the Automations page (due ${due}): `
    case 'starting':
      return `${botName} comes back now: `
    default:
      return `${botName} comes back at ${due}: `
  }
}

function CheckBackRow({ item, botName, onCancel, channels = NO_CHANNELS, onSendTo }: RowProps) {
  const failed = item.status === 'failed'
  const starting = item.status === 'starting'
  const also = failed ? '' : alsoSentLine(item.send_to, item.send_places)
  return (
    <li className="flex items-center gap-1.5 py-0.5">
      <Clock
        className={cn(
          'h-3.5 w-3.5 shrink-0',
          failed ? 'text-destructive' : 'text-muted-foreground'
        )}
        aria-hidden
      />
      <span className="min-w-0 flex-1 px-0.5 text-xs">
        <span className="text-muted-foreground">{whenLine(item, botName)}</span>
        <span className="line-clamp-2 break-words">{item.note}</span>
        {item.outcome ? (
          <span className="block text-muted-foreground">
            {failed ? item.outcome : `Could not start yet, trying again: ${item.outcome}`}
          </span>
        ) : null}
        {also ? <span className="block text-muted-foreground">{also}</span> : null}
      </span>
      {STILL_TO_COME.has(item.status) && onSendTo ? (
        <AlsoSendMenu
          subject={item.note}
          chosen={item.send_to}
          setUp={channels}
          onToggle={(channel, on) => onSendTo(item, channel, on)}
        />
      ) : null}
      {!starting && (
        <Button
          type="button"
          size="sm"
          variant="ghost"
          className="h-7 shrink-0 px-2 text-xs"
          onClick={() => onCancel(item)}
          aria-label={failed ? `Dismiss: ${item.note}` : `Cancel the check-back: ${item.note}`}
        >
          {failed ? <X className="h-3.5 w-3.5" aria-hidden /> : 'Cancel'}
        </Button>
      )}
    </li>
  )
}

export function CheckBacks({
  items,
  error,
  botName,
  onCancel,
  channels,
  onSendTo,
  className,
}: CheckBacksProps) {
  if (items.length === 0 && !error) return null
  return (
    <section
      aria-label="Check-backs"
      className={cn('max-h-32 overflow-y-auto rounded-lg border bg-muted/40 px-2 py-1', className)}
    >
      <ol className="flex flex-col">
        {items.map((item) => (
          <CheckBackRow
            key={item.id}
            item={item}
            botName={botName}
            onCancel={onCancel}
            channels={channels}
            onSendTo={onSendTo}
          />
        ))}
      </ol>
      {error ? (
        <p role="alert" className="px-1 text-xs text-destructive">
          {error}
        </p>
      ) : null}
    </section>
  )
}
