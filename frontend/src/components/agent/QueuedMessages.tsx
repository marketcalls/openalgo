/**
 * The messages waiting for a chat's answer, above its composer.
 *
 * The server sends them as the next turn when the answer ends. While it runs,
 * Steer takes the first one, or all of them as one message, into the answer
 * now, and Stop and send stops the answer and the work it started to send them
 * instead. A message on its way into the answer shows as steering until the
 * answer takes it in.
 */

import { ChevronDown, CornerDownRight, Loader2, Pencil, Trash2 } from 'lucide-react'
import type { QueuedMessage } from '@/api/agent'
import { Button } from '@/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { cn } from '@/lib/utils'

export const FILES_HELD =
  "This bot's running turn can't take these files. Your message will be sent as the next turn."

interface QueuedMessagesProps {
  items: readonly QueuedMessage[]
  running: boolean
  /** The running answer takes a message now. */
  canSteer: boolean
  /** The newest answer holds a card for the trader; waiting messages wait for their answer. */
  waitsOnCard: boolean
  botName: string
  error: string | null
  /** Delete a message, as the trash button does. */
  onRemove: (item: QueuedMessage) => void
  /** Take the message back into the composer to change it. */
  onEdit: (item: QueuedMessage) => void
  /** Steer the first waiting message, or all of them, into the answer; send them when none runs. */
  onSteer: (all: boolean) => void
  /** Stop the answer and the work it started, then send the first waiting message or all of them. */
  onRestart: (all: boolean) => void
  className?: string
}

export function QueuedMessages({
  items,
  running,
  canSteer,
  waitsOnCard,
  botName,
  error,
  onRemove,
  onEdit,
  onSteer,
  onRestart,
  className,
}: QueuedMessagesProps) {
  if (items.length === 0 && !error) return null
  const waiting = items.filter((item) => !item.steering)
  const steering = waiting.length === 0 && items.length > 0
  const first = waiting[0]
  const many = waiting.length > 1
  const who = botName || 'your bot'

  return (
    <section
      aria-label={items.length === 1 ? '1 queued message' : `${items.length} queued messages`}
      aria-live="polite"
      className={cn(
        'max-h-40 overflow-y-auto rounded-lg border bg-muted/40 px-2 py-1.5',
        className
      )}
    >
      <Notes items={items} running={running} waitsOnCard={waitsOnCard} who={who} />
      <ol aria-label="Queued messages" className="flex flex-col">
        {items.map((item, index) => (
          <li key={item.id} className="flex min-h-8 items-center gap-1 py-0.5">
            <CornerDownRight className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden />
            <span dir="auto" title={item.content} className="min-w-0 flex-1 truncate px-1 text-sm">
              {item.content}
              {item.files && item.files.length > 0 ? (
                <span className="ml-1.5 text-[11px] text-muted-foreground">
                  {item.files.length === 1 ? '1 file' : `${item.files.length} files`}
                </span>
              ) : null}
            </span>
            {item.steering ? (
              <span className="inline-flex shrink-0 items-center gap-1 px-2 text-xs text-muted-foreground">
                <Loader2 className="h-3 w-3 animate-spin" aria-hidden />
                Steering
              </span>
            ) : (
              <>
                {item === first && (running || !waitsOnCard) && (
                  <SendControls
                    running={running}
                    canSteer={canSteer}
                    many={many}
                    count={waiting.length}
                    who={who}
                    onSteer={onSteer}
                    onRestart={onRestart}
                  />
                )}
                <Button
                  type="button"
                  size="icon-sm"
                  variant="ghost"
                  className="size-7 shrink-0"
                  onClick={() => onEdit(item)}
                  aria-label={`Edit queued message ${index + 1} of ${items.length}`}
                  title="Edit: move this message back into the composer"
                >
                  <Pencil className="h-3.5 w-3.5" aria-hidden />
                </Button>
                <Button
                  type="button"
                  size="icon-sm"
                  variant="ghost"
                  className="size-7 shrink-0"
                  onClick={() => onRemove(item)}
                  aria-label={`Delete queued message ${index + 1} of ${items.length}`}
                  title="Delete this queued message"
                >
                  <Trash2 className="h-3.5 w-3.5" aria-hidden />
                </Button>
              </>
            )}
          </li>
        ))}
      </ol>
      {steering && <output className="sr-only">Steering queued messages</output>}
      {error && (
        <p className="px-1 text-[11px] text-destructive" role="alert">
          {error}
        </p>
      )}
    </section>
  )
}

function Notes({
  items,
  running,
  waitsOnCard,
  who,
}: {
  items: readonly QueuedMessage[]
  running: boolean
  waitsOnCard: boolean
  who: string
}) {
  const notes: string[] = []
  if (items.some((item) => item.held === 'files')) notes.push(FILES_HELD)
  if (items.some((item) => item.held === 'restart')) notes.push(`Stopping ${who} to send this.`)
  if (waitsOnCard && items.some((item) => !item.steering)) {
    notes.push('Sends after you answer the card above. A message never answers it for you.')
  } else if (items.some((item) => !item.steering && item.held !== 'restart')) {
    notes.push(running ? 'Sends when this turn finishes.' : 'Sends next.')
  }
  return (
    <>
      {notes.map((note) => (
        <p key={note} className="px-1 text-[11px] text-muted-foreground">
          {note}
        </p>
      ))}
    </>
  )
}

interface SendWaitingProps {
  canSteer: boolean
  many: boolean
  count: number
  who: string
  onSteer: (all: boolean) => void
  onRestart: (all: boolean) => void
}

function SendControls({ running, ...props }: SendWaitingProps & { running: boolean }) {
  if (!running) {
    return (
      <Button
        type="button"
        size="sm"
        variant="ghost"
        className="h-7 shrink-0 px-2 text-xs"
        onClick={() => props.onSteer(true)}
        title={props.many ? `Send all ${props.count} queued messages now` : 'Send this message now'}
      >
        Send now
      </Button>
    )
  }
  return (
    <div className="flex shrink-0 items-center">
      <SendAllNow {...props} />
      <MoreWaysToSend {...props} />
    </div>
  )
}

/** Steer every waiting message in, or where the turn cannot take them, stop it and send them. */
function SendAllNow({ canSteer, many, count, who, onSteer, onRestart }: SendWaitingProps) {
  const primary = canSteer
    ? {
        label: many ? 'Steer all' : 'Steer',
        title: many ? `Steer all ${count} queued messages now` : 'Steer queued message now',
        run: () => onSteer(true),
      }
    : {
        label: many ? 'Stop and send all' : 'Stop and send',
        title: stopTitle(who, many ? `all ${count} queued messages` : 'this message'),
        run: () => onRestart(true),
      }
  return (
    <Button
      type="button"
      size="sm"
      variant="ghost"
      className="h-7 px-2 text-xs"
      onClick={primary.run}
      title={primary.title}
    >
      <CornerDownRight className="h-3 w-3" aria-hidden />
      {primary.label}
    </Button>
  )
}

function MoreWaysToSend({ canSteer, many, count, who, onSteer, onRestart }: SendWaitingProps) {
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          type="button"
          size="icon-sm"
          variant="ghost"
          className="h-7 w-5 shrink-0"
          aria-label="More ways to send the queued messages"
          title="More ways to send"
        >
          <ChevronDown className="h-3 w-3" aria-hidden />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="min-w-[15rem]">
        {canSteer && many && (
          <DropdownMenuItem className="text-xs" onSelect={() => onSteer(false)}>
            Steer next
          </DropdownMenuItem>
        )}
        <DropdownMenuItem
          className="text-xs"
          onSelect={() => onRestart(false)}
          title={stopTitle(who, many ? 'the next queued message' : 'this message')}
        >
          {many ? 'Stop and send next' : 'Stop and send'}
        </DropdownMenuItem>
        {many && (
          <DropdownMenuItem
            className="text-xs"
            onSelect={() => onRestart(true)}
            title={stopTitle(who, `all ${count} queued messages`)}
          >
            Stop and send all
          </DropdownMenuItem>
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

function stopTitle(who: string, what: string): string {
  return `Stop ${who}'s running turn and any work it started, then send ${what} now`
}
