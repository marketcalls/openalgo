/**
 * A bot's journal, a tab of its panel: one IST day of the changes it made, such
 * as orders, with how each ended; the answers it gave; and what its model calls
 * spent.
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
import { Skeleton } from '@/components/ui/skeleton'
import { callMode, journalDay, journalTime, OUTCOME_LABELS, spendKind } from '@/lib/agent/journal'
import { type MemoryBot, memoryOwner } from '@/lib/agent/memory'
import { cn } from '@/lib/utils'
import { formatCost, formatTokens } from '../UsageBadge'

interface JournalTabProps {
  bot: MemoryBot
  /** A chat named in the journal is being opened. */
  onOpenChat?: () => void
}

/** The bot's days, today first. The panel mounts one per bot, so each opens on today. */
export function JournalTab({ bot, onOpenChat }: JournalTabProps) {
  const owner = memoryOwner(bot)
  const [day, setDay] = useState<string | null>(null)
  const journal = useQuery({
    queryKey: agentQueryKeys.botJournal(owner, day),
    queryFn: () => getBotJournal(owner, day),
    staleTime: 0,
  })
  const shown = journal.data

  return (
    <div className="space-y-3 pt-3">
      <p className="px-0.5 text-[12px] leading-4 text-muted-foreground">
        What {bot.name} did each day: the changes it made, its answers and what it spent. Times are
        IST.
      </p>
      <nav
        aria-label="Day"
        className="flex items-center gap-1 rounded-lg bg-foreground/[0.03] px-1 py-1 text-sm"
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

      <div className="space-y-5 px-0.5">
        {journal.isError ? (
          <p role="alert" className="text-xs text-destructive">
            {agentErrorMessage(journal.error, 'Could not read the journal')}
          </p>
        ) : shown ? (
          <JournalBody journal={shown} onOpenChat={onOpenChat} />
        ) : (
          <Skeleton className="h-48 w-full" />
        )}
      </div>
    </div>
  )
}

function JournalBody({ journal, onOpenChat }: { journal: BotJournal; onOpenChat?: () => void }) {
  return (
    <>
      <JournalSection
        title="Changes it made"
        empty="No orders or other changes."
        count={journal.calls.length}
      >
        {journal.calls.map((call) => (
          <CallRow
            key={`${call.imported ? 'imported' : 'own'}-${call.id}`}
            call={call}
            onOpenChat={onOpenChat}
          />
        ))}
        {journal.more_calls && <MoreLine />}
      </JournalSection>
      <JournalSection title="Answers" empty="No answers." count={journal.replies.length}>
        {journal.replies.map((reply) => (
          <ReplyRow key={reply.id} reply={reply} onOpenChat={onOpenChat} />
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
  onOpenChat,
}: {
  conversationId: number | null
  chat: string | null
  deleted?: boolean
  onOpenChat?: () => void
}) {
  if (deleted || conversationId === null) {
    return <span className="text-muted-foreground">a deleted chat</span>
  }
  return (
    <Link to={`/agent/c/${conversationId}`} onClick={onOpenChat} className="underline">
      {chat || 'Untitled chat'}
    </Link>
  )
}

function CallRow({ call, onOpenChat }: { call: JournalCall; onOpenChat?: () => void }) {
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
        {call.imported ? (
          <>Imported, from the chat {call.chat || 'Untitled chat'}</>
        ) : (
          <>
            In{' '}
            <ChatLink
              conversationId={call.conversation_id}
              chat={call.chat}
              deleted={call.chat_deleted}
              onOpenChat={onOpenChat}
            />
          </>
        )}
        {call.order_ids.length > 0 && <>, order {call.order_ids.join(', ')}</>}
      </p>
    </li>
  )
}

function ReplyRow({ reply, onOpenChat }: { reply: JournalReply; onOpenChat?: () => void }) {
  return (
    <li className="space-y-0.5 text-xs">
      <div className="flex flex-wrap items-center gap-x-2 text-[11px] text-muted-foreground">
        <span className="tabular-nums">{journalTime(reply.at)}</span>
        <ChatLink
          conversationId={reply.conversation_id}
          chat={reply.chat}
          onOpenChat={onOpenChat}
        />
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
