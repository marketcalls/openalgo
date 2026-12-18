/**
 * Where a long conversation's earlier turns were condensed into a summary.
 *
 * The transcript above the divider stays on screen and stays stored; what
 * changed is what the agent reads, which is the summary and the turns after
 * it. The divider opens to show that summary, so the operator can see what the
 * agent still knows.
 */

import { ChevronRight } from 'lucide-react'
import { useState } from 'react'
import type { CompactionBy } from '@/api/agent'
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible'
import { cn } from '@/lib/utils'

export const COMPACTION_TITLE = 'Earlier context summarized'
export const COMPACTION_HINT =
  'Your full conversation is still here. The agent uses this summary and recent messages when continuing.'
export const ENGINE_COMPACTION_TITLE = 'Chat condensed into a summary'
export const ENGINE_COMPACTION_HINT =
  'The AI summarized earlier messages to make room. Your full conversation is still here, but the agent may not recall older details exactly.'
export const FRESH_START_TITLE = 'Fresh start'
export const FRESH_START_HINT = "Messages above this line aren't sent to the bot"
export const UNDO_FRESH_START = 'Undo'

/**
 * An engine's summary is its own and never reaches OpenAlgo, so its divider
 * says what happened instead of showing one.
 */
export function CompactionDivider({
  id,
  summary,
  by,
  onUndo,
  className,
}: {
  id: string
  summary: string
  by?: CompactionBy
  /** Offered on a fresh start nothing has been sent after. */
  onUndo?: (dividerId: string) => void
  className?: string
}) {
  const [open, setOpen] = useState(false)
  if (by === 'fresh') return <FreshStartDivider id={id} onUndo={onUndo} className={className} />
  const engine = by === 'engine'
  return (
    <Collapsible
      open={open}
      onOpenChange={setOpen}
      className={cn('text-xs text-muted-foreground', className)}
      data-message-id={id}
      data-testid="compaction-divider"
    >
      <div className="flex items-center gap-3">
        <span aria-hidden className="h-px flex-1 bg-border" />
        <CollapsibleTrigger className="flex items-center gap-1.5 rounded-md px-2 py-1 font-medium transition-colors hover:bg-muted/60 hover:text-foreground">
          <ChevronRight
            className={cn('h-3.5 w-3.5 shrink-0 transition-transform', open && 'rotate-90')}
            aria-hidden
          />
          {engine ? ENGINE_COMPACTION_TITLE : COMPACTION_TITLE}
        </CollapsibleTrigger>
        <span aria-hidden className="h-px flex-1 bg-border" />
      </div>
      <CollapsibleContent>
        <div className="mx-auto mt-2 max-w-[600px] space-y-2 rounded-lg border border-border bg-muted/30 px-3 py-2 leading-relaxed">
          <p>{engine ? ENGINE_COMPACTION_HINT : COMPACTION_HINT}</p>
          {summary && (
            <p className="whitespace-pre-wrap break-words text-foreground/80">{summary}</p>
          )}
        </div>
      </CollapsibleContent>
    </Collapsible>
  )
}

/** Where the chat started fresh: the model reads nothing above it, and nothing was deleted. */
function FreshStartDivider({
  id,
  onUndo,
  className,
}: {
  id: string
  onUndo?: (dividerId: string) => void
  className?: string
}) {
  return (
    <div
      className={cn('flex items-center gap-3 text-xs text-muted-foreground', className)}
      data-message-id={id}
      data-testid="fresh-start-divider"
    >
      <span aria-hidden className="h-px flex-1 bg-border" />
      <p className="px-2 py-1">
        <span className="font-medium text-foreground/80">{FRESH_START_TITLE}</span>
        <span aria-hidden> &middot; </span>
        {FRESH_START_HINT}
        {onUndo && (
          <>
            <span aria-hidden> &middot; </span>
            <button
              type="button"
              className="font-medium text-foreground/80 underline-offset-2 hover:underline focus-visible:underline"
              onClick={() => onUndo(id)}
            >
              {UNDO_FRESH_START}
            </button>
          </>
        )}
      </p>
      <span aria-hidden className="h-px flex-1 bg-border" />
    </div>
  )
}

export function EngineCompactionNote() {
  return (
    <div
      className="rounded-lg border border-border bg-muted/30 px-3 py-2 text-xs leading-relaxed text-muted-foreground"
      data-testid="engine-compaction-note"
    >
      <p className="font-medium">{ENGINE_COMPACTION_TITLE}</p>
      <p className="mt-1">{ENGINE_COMPACTION_HINT}</p>
    </div>
  )
}
