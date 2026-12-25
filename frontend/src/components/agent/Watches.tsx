/**
 * The prices and orders the bot watches in this chat, above its composer, each
 * with where its answer also goes and Stop; and one that ended unmet, with
 * Dismiss.
 */

import { Eye, X } from 'lucide-react'
import type { ReportChannel, Watch } from '@/api/agent'
import { AlsoSendMenu } from '@/components/agent/AlsoSendMenu'
import { Button } from '@/components/ui/button'
import { alsoSentLine } from '@/lib/agent/alsoSend'
import { watchLead } from '@/lib/agent/watches'
import { cn } from '@/lib/utils'

interface WatchesProps {
  items: readonly Watch[]
  error: string | null
  botName: string
  onCancel: (item: Watch) => void
  /** The alert channels set up now, which "Also send to" offers. */
  channels?: readonly ReportChannel[]
  /** Change where a watching one's answer also goes; no menu without it. */
  onSendTo?: (item: Watch, channel: ReportChannel, on: boolean) => void
  className?: string
}

type RowProps = Pick<WatchesProps, 'botName' | 'onCancel' | 'channels' | 'onSendTo'> & {
  item: Watch
}

const NO_CHANNELS: readonly ReportChannel[] = []

function WatchRow({ item, botName, onCancel, channels = NO_CHANNELS, onSendTo }: RowProps) {
  const ended = item.status === 'expired'
  const also = ended ? '' : alsoSentLine(item.send_to, item.send_places)
  return (
    <li className="flex items-center gap-1.5 py-0.5">
      <Eye className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden />
      <span className="min-w-0 flex-1 px-0.5 text-xs">
        <span className="text-muted-foreground">{watchLead(item, botName)}</span>
        <span className="line-clamp-2 break-words">{item.note}</span>
        {also ? <span className="block text-muted-foreground">{also}</span> : null}
      </span>
      {!ended && onSendTo ? (
        <AlsoSendMenu
          subject={item.note}
          chosen={item.send_to}
          setUp={channels}
          onToggle={(channel, on) => onSendTo(item, channel, on)}
        />
      ) : null}
      <Button
        type="button"
        size="sm"
        variant="ghost"
        className="h-7 shrink-0 px-2 text-xs"
        onClick={() => onCancel(item)}
        aria-label={ended ? `Dismiss: ${item.note}` : `Stop watching: ${item.note}`}
      >
        {ended ? <X className="h-3.5 w-3.5" aria-hidden /> : 'Stop'}
      </Button>
    </li>
  )
}

export function Watches({
  items,
  error,
  botName,
  onCancel,
  channels,
  onSendTo,
  className,
}: WatchesProps) {
  if (items.length === 0 && !error) return null
  return (
    <section
      aria-label="Watches"
      className={cn('max-h-32 overflow-y-auto rounded-lg border bg-muted/40 px-2 py-1', className)}
    >
      <ol className="flex flex-col">
        {items.map((item) => (
          <WatchRow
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
