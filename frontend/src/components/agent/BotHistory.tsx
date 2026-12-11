/**
 * A bot's history in its editor: what each save changed, newest first, and the
 * earlier instructions each instructions change kept, which the trader can put
 * back in the editor and save like any edit.
 */

import { useQuery } from '@tanstack/react-query'
import { useId, useState } from 'react'
import {
  agentErrorMessage,
  agentQueryKeys,
  type BotChange,
  type BotRef,
  getBotChanges,
} from '@/api/agent'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { formatRelative } from '@/lib/agent/relativeTime'

export interface BotHistoryProps {
  botId: BotRef
  /** The instructions in the editor now. */
  instructions: string
  onUse: (instructions: string) => void
}

export function BotHistory({ botId, instructions, onUse }: BotHistoryProps) {
  const headingId = useId()
  const changes = useQuery({
    queryKey: agentQueryKeys.botChanges(botId),
    queryFn: () => getBotChanges(botId),
  })

  return (
    <section aria-labelledby={headingId} className="space-y-2">
      <h3 id={headingId} className="text-sm font-medium">
        History
      </h3>
      {changes.isError ? (
        <p role="alert" className="text-xs text-destructive">
          {agentErrorMessage(changes.error, 'Could not read the history')}
        </p>
      ) : (
        <ChangeList changes={changes.data} instructions={instructions} onUse={onUse} />
      )}
    </section>
  )
}

interface ChangeListProps {
  changes: BotChange[] | undefined
  instructions: string
  onUse: (instructions: string) => void
}

function ChangeList({ changes, instructions, onUse }: ChangeListProps) {
  if (changes === undefined) return <Skeleton className="h-10 w-full" />
  if (changes.length === 0) {
    return (
      <p className="text-[11px] text-muted-foreground">No changes yet. Each save is kept here.</p>
    )
  }
  return (
    <ul className="space-y-1.5">
      {changes.map((change) => (
        <ChangeRow key={change.id} change={change} instructions={instructions} onUse={onUse} />
      ))}
    </ul>
  )
}

interface ChangeRowProps {
  change: BotChange
  instructions: string
  onUse: (instructions: string) => void
}

function ChangeRow({ change, instructions, onUse }: ChangeRowProps) {
  const [open, setOpen] = useState(false)
  const keepsInstructions = change.field === 'instructions'

  return (
    <li className="text-xs">
      <div className="flex items-start gap-2">
        <div className="min-w-0 flex-1">
          <p className="break-words">{change.summary}</p>
          <p className="text-[11px] text-muted-foreground">
            {formatRelative(change.at)}
            {change.actor === 'bot' ? ', by the bot' : null}
          </p>
        </div>
        {keepsInstructions && (
          <Button
            type="button"
            size="sm"
            variant="ghost"
            aria-expanded={open}
            onClick={() => setOpen((shown) => !shown)}
          >
            {open ? 'Hide' : 'Earlier version'}
          </Button>
        )}
      </div>
      {keepsInstructions && open && (
        <EarlierInstructions change={change} instructions={instructions} onUse={onUse} />
      )}
    </li>
  )
}

function EarlierInstructions({ change, instructions, onUse }: ChangeRowProps) {
  const inEditor = change.before.trim() === instructions.trim()

  return (
    <div className="mt-1.5 space-y-1.5 rounded-md border border-border bg-muted/40 p-2">
      <p className="max-h-40 overflow-y-auto whitespace-pre-wrap break-words font-mono text-[11px]">
        {change.before || 'No instructions.'}
      </p>
      {change.restorable ? (
        <Button
          type="button"
          size="sm"
          variant="outline"
          disabled={inEditor}
          onClick={() => onUse(change.before)}
        >
          {inEditor ? 'In the editor' : 'Put back in the editor'}
        </Button>
      ) : (
        <p className="text-[11px] text-muted-foreground">
          It held a key or password, so only a masked copy was kept, and it cannot be put back.
        </p>
      )}
    </div>
  )
}
