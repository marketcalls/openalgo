/**
 * A bot's journal: one IST day of the changes it made, such as orders, with how
 * each ended; the answers it gave; and what its model calls spent.
 */

import { useQuery } from '@tanstack/react-query'
import { ChevronLeft, ChevronRight } from 'lucide-react'
import { type ReactNode, useId, useState } from 'react'
import { Link } from 'react-router'
import {
  agentErrorMessage,
  agentQueryKeys,
  type BotJournal,
  getBotJournal,
  type JournalCall,
  type JournalReply,
  type JournalSpend,
} from '@/api/agent'
import { Button } from '@/components/ui/button'
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from '@/components/ui/sheet'
import { Skeleton } from '@/components/ui/skeleton'
import { callMode, journalDay, journalTime, OUTCOME_LABELS, spendKind } from '@/lib/agent/journal'
import { type MemoryBot, memoryOwner } from '@/lib/agent/memory'
import { cn } from '@/lib/utils'
import { BotAvatar } from './BotAvatar'
import { formatCost, formatTokens } from './UsageBadge'

export interface JournalPanelProps {
  open: boolean
  bot: MemoryBot | null
  onOpenChange: (open: boolean) => void
}

export function JournalPanel({ open, bot, onOpenChange }: JournalPanelProps) {
  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent side="right" className="flex w-full flex-col gap-0 p-0 sm:max-w-md">
        {/* Keyed so each bot opens on today. */}
        {open && bot && (
          <JournalDays key={memoryOwner(bot)} bot={bot} onClose={() => onOpenChange(false)} />
        )}
      </SheetContent>
    </Sheet>
  )
}

function JournalDays({ bot, onClose }: { bot: MemoryBot; onClose: () => void }) {
  const owner = memoryOwner(bot)
  const [day, setDay] = useState<string | null>(null)
  const journal = useQuery({
    queryKey: agentQueryKeys.botJournal(owner, day),
    queryFn: () => getBotJournal(owner, day),
    staleTime: 0,
  })
  const shown = journal.data

  return (
    <>
      <SheetHeader className="flex-row items-center gap-3 border-b border-border px-5 py-4">
        <BotAvatar name={bot.name} color={bot.color} faceColor={bot.face_color} shape={bot.shape} />
        <div className="min-w-0">
          <SheetTitle className="truncate">{bot.name}'s journal</SheetTitle>
          <SheetDescription className="text-xs">
            What it did each day: the changes it made, its answers and what it spent. Times are IST.
          </SheetDescription>
        </div>
      </SheetHeader>

      <nav
        aria-label="Day"
        className="flex items-center gap-1 border-b border-border px-3 py-2 text-sm"
      >
        <Button
          type="button"
          variant="ghost"
          size="icon-sm"
          aria-label="Previous day"
          disabled={!shown}
          onClick={() => shown && setDay(shown.previous)}
        >
          <ChevronLeft className="h-4 w-4" aria-hidden />
        </Button>
        <span className="min-w-0 flex-1 text-center font-medium" aria-live="polite">
          {shown ? (shown.next === null ? 'Today' : journalDay(shown.day)) : ' '}
        </span>
        <Button
          type="button"
          variant="ghost"
          size="icon-sm"
          aria-label="Next day"
          disabled={!shown?.next}
          onClick={() => shown?.next && setDay(shown.next)}
        >
          <ChevronRight className="h-4 w-4" aria-hidden />
        </Button>
        {day !== null && (
          <Button type="button" variant="outline" size="sm" onClick={() => setDay(null)}>
            Today
          </Button>
        )}
      </nav>

      <div className="min-h-0 flex-1 space-y-5 overflow-y-auto px-5 py-4">
        {journal.isError ? (
          <p role="alert" className="text-xs text-destructive">
            {agentErrorMessage(journal.error, 'Could not read the journal')}
          </p>
        ) : shown ? (
          <JournalBody journal={shown} onClose={onClose} />
        ) : (
          <Skeleton className="h-48 w-full" />
        )}
      </div>
    </>
  )
}

function JournalBody({ journal, onClose }: { journal: BotJournal; onClose: () => void }) {
  return (
    <>
      <JournalSection
        title="Changes it made"
        empty="No orders or other changes."
        count={journal.calls.length}
      >
        {journal.calls.map((call) => (
          <CallRow key={call.id} call={call} onClose={onClose} />
        ))}
        {journal.more_calls && <MoreLine />}
      </JournalSection>
      <JournalSection title="Answers" empty="No answers." count={journal.replies.length}>
        {journal.replies.map((reply) => (
          <ReplyRow key={reply.id} reply={reply} onClose={onClose} />
        ))}
        {journal.more_replies && <MoreLine />}
      </JournalSection>
      <JournalSection title="Spend" empty="Nothing spent." count={journal.spend.length}>
        {journal.spend.map((row) => (
          <SpendRow key={`${row.kind}-${row.billing}`} row={row} />
        ))}
      </JournalSection>
    </>
  )
}

function JournalSection({
  title,
  empty,
  count,
  children,
}: {
  title: string
  empty: string
  count: number
  children: ReactNode
}) {
  const headingId = useId()
  return (
    <section aria-labelledby={headingId} className="space-y-2">
      <h3 id={headingId} className="text-sm font-medium">
        {title}
      </h3>
      {count === 0 ? (
        <p className="text-[11px] text-muted-foreground">{empty}</p>
      ) : (
        <ul className="space-y-2">{children}</ul>
      )}
    </section>
  )
}

function MoreLine() {
  return (
    <li className="text-[11px] text-muted-foreground">Only the first 300 of this day are shown.</li>
  )
}

function ChatLink({
  conversationId,
  chat,
  deleted,
  onClose,
}: {
  conversationId: number | null
  chat: string | null
  deleted?: boolean
  onClose: () => void
}) {
  if (deleted || conversationId === null) {
    return <span className="text-muted-foreground">a deleted chat</span>
  }
  return (
    <Link to={`/agent/c/${conversationId}`} onClick={onClose} className="underline">
      {chat || 'Untitled chat'}
    </Link>
  )
}

function CallRow({ call, onClose }: { call: JournalCall; onClose: () => void }) {
  const mode = callMode(call)
  const refused = call.outcome === 'failed' || call.outcome === 'blocked'
  return (
    <li className="space-y-0.5 text-xs">
      <div className="flex flex-wrap items-center gap-x-2">
        <span className="tabular-nums text-muted-foreground">{journalTime(call.at)}</span>
        <span className="font-mono">{call.tool}</span>
        <span className={cn(refused && 'text-destructive')}>{OUTCOME_LABELS[call.outcome]}</span>
        {mode && (
          <span className="rounded border border-border px-1 text-[10px] uppercase">{mode}</span>
        )}
      </div>
      {call.line && <p className="break-words font-mono text-[11px]">{call.line}</p>}
      <p className="text-[11px] text-muted-foreground">
        In{' '}
        <ChatLink
          conversationId={call.conversation_id}
          chat={call.chat}
          deleted={call.chat_deleted}
          onClose={onClose}
        />
        {call.order_ids.length > 0 && <>, order {call.order_ids.join(', ')}</>}
      </p>
    </li>
  )
}

function ReplyRow({ reply, onClose }: { reply: JournalReply; onClose: () => void }) {
  return (
    <li className="space-y-0.5 text-xs">
      <div className="flex flex-wrap items-center gap-x-2 text-[11px] text-muted-foreground">
        <span className="tabular-nums">{journalTime(reply.at)}</span>
        <ChatLink conversationId={reply.conversation_id} chat={reply.chat} onClose={onClose} />
      </div>
      <p className="break-words">{reply.text}</p>
      {reply.tools.length > 0 && (
        <p className="font-mono text-[10px] text-muted-foreground">{reply.tools.join(', ')}</p>
      )}
    </li>
  )
}

function spendCost(row: JournalSpend): string {
  if (row.billing === 'subscription') return 'included in your ChatGPT plan'
  if (row.billing === 'engine') return "billed to the engine's own account"
  if (row.unpriced === row.calls) return formatCost(null)
  const cost = formatCost(row.cost_usd)
  return row.unpriced ? `${cost}, ${row.unpriced} not priced` : cost
}

function SpendRow({ row }: { row: JournalSpend }) {
  return (
    <li className="flex items-baseline justify-between gap-3 text-xs">
      <span>
        {spendKind(row)}{' '}
        <span className="text-[11px] text-muted-foreground">
          {row.calls} {row.calls === 1 ? 'call' : 'calls'}, {formatTokens(row.input_tokens)} in,{' '}
          {formatTokens(row.output_tokens)} out
        </span>
      </span>
      <span className="shrink-0 tabular-nums">{spendCost(row)}</span>
    </li>
  )
}
