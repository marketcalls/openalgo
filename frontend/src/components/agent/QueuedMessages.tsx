/**
 * The messages waiting for a chat's answer to end, above its composer.
 *
 * The server sends the first one when the answer ends, then the next when that
 * answer ends. Only the first can be sent ahead of its turn: while an answer
 * runs, an engine takes it into that answer, and any other model's answer is
 * stopped for it, which the button says.
 */

import { Pencil, X } from 'lucide-react'
import type { QueuedMessage } from '@/api/agent'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'

interface QueuedMessagesProps {
  items: readonly QueuedMessage[]
  running: boolean
  /** The running answer can take the first message without stopping. */
  steers: boolean
  error: string | null
  onRemove: (item: QueuedMessage) => void
  /** Take the message back into the composer to change it. */
  onEdit: (item: QueuedMessage) => void
  onSendNow: (item: QueuedMessage) => void
  className?: string
}

export function QueuedMessages({
  items,
  running,
  steers,
  error,
  onRemove,
  onEdit,
  onSendNow,
  className,
}: QueuedMessagesProps) {
  if (items.length === 0 && !error) return null
  return (
    <section
      aria-label="Messages waiting to send"
      className={cn(
        'max-h-36 overflow-y-auto rounded-lg border bg-muted/40 px-2 py-1.5',
        className
      )}
    >
      {items.length > 0 && (
        <p className="px-1 text-[11px] text-muted-foreground">
          {items.length === 1
            ? 'Sends when this answer ends'
            : `${items.length} waiting, sent in turn as each answer ends`}
        </p>
      )}
      <ol className="flex flex-col">
        {items.map((item, index) => (
          <li key={item.id} className="flex items-center gap-1 py-0.5">
            <span className="line-clamp-2 min-w-0 flex-1 whitespace-pre-wrap break-words px-1 text-sm">
              {item.content}
            </span>
            {index === 0 && (
              <Button
                type="button"
                size="sm"
                variant="ghost"
                className="h-7 shrink-0 px-2 text-xs"
                onClick={() => onSendNow(item)}
              >
                {running && !steers ? 'Stop and send' : 'Send now'}
              </Button>
            )}
            <Button
              type="button"
              size="icon-sm"
              variant="ghost"
              className="size-7 shrink-0"
              onClick={() => onEdit(item)}
              aria-label="Edit this message"
              title="Edit"
            >
              <Pencil className="h-3.5 w-3.5" aria-hidden />
            </Button>
            <Button
              type="button"
              size="icon-sm"
              variant="ghost"
              className="size-7 shrink-0"
              onClick={() => onRemove(item)}
              aria-label="Remove this message"
              title="Remove"
            >
              <X className="h-3.5 w-3.5" aria-hidden />
            </Button>
          </li>
        ))}
      </ol>
      {error && (
        <p className="px-1 text-[11px] text-destructive" role="alert">
          {error}
        </p>
      )}
    </section>
  )
}
