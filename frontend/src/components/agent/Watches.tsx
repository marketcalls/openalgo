/**
 * The prices the bot watches for in this chat, above its composer, each with
 * Stop; and one that ended unmet, with Dismiss.
 */

import { Eye, X } from 'lucide-react'
import type { Watch } from '@/api/agent'
import { Button } from '@/components/ui/button'
import { istTime } from '@/lib/agent/istTime'
import { priceText, watchCondition } from '@/lib/agent/watches'
import { cn } from '@/lib/utils'

interface WatchesProps {
  items: readonly Watch[]
  error: string | null
  botName: string
  onCancel: (item: Watch) => void
  className?: string
}

function WatchRow({
  item,
  botName,
  onCancel,
}: {
  item: Watch
  botName: string
  onCancel: (item: Watch) => void
}) {
  const ended = item.status === 'expired'
  const seen = item.last_price === null ? '' : `, last ${priceText(item.last_price)}`
  return (
    <li className="flex items-center gap-1.5 py-0.5">
      <Eye className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden />
      <span className="min-w-0 flex-1 px-0.5 text-xs">
        <span className="text-muted-foreground">
          {ended
            ? `${item.symbol} never got to ${priceText(item.level)} by ${istTime(item.expires_at)}: `
            : `${botName} watches for ${watchCondition(item)}${seen}: `}
        </span>
        <span className="line-clamp-2 break-words">{item.note}</span>
      </span>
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

export function Watches({ items, error, botName, onCancel, className }: WatchesProps) {
  if (items.length === 0 && !error) return null
  return (
    <section
      aria-label="Watches"
      className={cn('max-h-32 overflow-y-auto rounded-lg border bg-muted/40 px-2 py-1', className)}
    >
      <ol className="flex flex-col">
        {items.map((item) => (
          <WatchRow key={item.id} item={item} botName={botName} onCancel={onCancel} />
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
