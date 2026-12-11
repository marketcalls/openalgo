/**
 * The times the bot set to come back to this chat, above its composer, each
 * with Cancel; and one that could not start, with why and Dismiss.
 */

import { Clock, X } from 'lucide-react'
import type { CheckBack } from '@/api/agent'
import { Button } from '@/components/ui/button'
import { istTime } from '@/lib/agent/istTime'
import { cn } from '@/lib/utils'

interface CheckBacksProps {
  items: readonly CheckBack[]
  error: string | null
  botName: string
  onCancel: (item: CheckBack) => void
  className?: string
}

function CheckBackRow({
  item,
  botName,
  onCancel,
}: {
  item: CheckBack
  botName: string
  onCancel: (item: CheckBack) => void
}) {
  const failed = item.status === 'failed'
  const starting = item.status === 'starting'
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
        <span className="text-muted-foreground">
          {failed
            ? `Did not come back at ${istTime(item.due_at)}: `
            : item.status === 'paused'
              ? `Paused, does not start until resumed on the Automations page (due ${istTime(item.due_at)}): `
              : `${botName} comes back ${starting ? 'now' : `at ${istTime(item.due_at)}`}: `}
        </span>
        <span className="line-clamp-2 break-words">{item.note}</span>
        {item.outcome ? (
          <span className="block text-muted-foreground">
            {failed ? item.outcome : `Could not start yet, trying again: ${item.outcome}`}
          </span>
        ) : null}
      </span>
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

export function CheckBacks({ items, error, botName, onCancel, className }: CheckBacksProps) {
  if (items.length === 0 && !error) return null
  return (
    <section
      aria-label="Check-backs"
      className={cn('max-h-32 overflow-y-auto rounded-lg border bg-muted/40 px-2 py-1', className)}
    >
      <ol className="flex flex-col">
        {items.map((item) => (
          <CheckBackRow key={item.id} item={item} botName={botName} onCancel={onCancel} />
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
