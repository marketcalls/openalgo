/**
 * The Inbox: what waits on the trader, and nothing else. A sidebar row with
 * the count opens the list; an item opens to be answered in place, and once it
 * is answered the next one opens, or the list when none is left.
 */

import { ArrowLeft, Inbox as InboxIcon } from 'lucide-react'
import { type ReactNode, useState } from 'react'
import { Link } from 'react-router'
import type { BotListing, InboxAnswer, InboxItem } from '@/api/agent'
import { MissingDetails, RequestedCall } from '@/components/agent/ApprovalParts'
import { isConnectorPage } from '@/components/agent/config/mcpConnectors'
import { sectionPath } from '@/components/agent/config/sections'
import { QuestionCard } from '@/components/agent/QuestionCard'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select'
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from '@/components/ui/sheet'
import {
  nextAfter,
  senderOf,
  type UseInboxResult,
  useInbox,
  useInboxNotices,
} from '@/lib/agent/inbox'
import { istTime } from '@/lib/agent/istTime'
import { readQuestionSet } from '@/lib/agent/questions'
import { formatRelative } from '@/lib/agent/relativeTime'
import { conversationPlace } from '@/lib/agent/storedThread'
import { cn } from '@/lib/utils'

const KIND_LABELS: Record<InboxItem['kind'], string> = {
  approval: 'Approve or reject',
  question: 'Question',
  sign_in: 'Sign in',
  failed: 'Could not run',
  engine: 'Engine off',
  offer: 'Skills',
}

const ENGINES_PAGE = sectionPath('engines')

/** Longest note the trader may add to a decision. */
const NOTE_CHARS = 500

/** The OpenAlgo page an item links to and what the link says, for the pages an item may name. */
function pageLink(link: string | null | undefined): { to: string; text: string } | null {
  if (link === ENGINES_PAGE) return { to: link, text: 'Open the engine settings' }
  if (isConnectorPage(link)) return { to: link, text: "Open the connector's page" }
  return null
}

/** The calls an approval asks about, and whether any lacks an argument it needs. */
function callsOf(item: InboxItem): { calls: ReactNode; lacks: boolean } {
  const { card } = item
  if (card.source === 'engine') {
    const missing = card.missing ?? []
    return {
      lacks: missing.length > 0,
      calls: (
        <>
          {card.summary ? <p className="text-sm">{card.summary}</p> : null}
          <ul className="mt-2 space-y-2">
            <RequestedCall tool={card.tool ?? 'call'} args={card.args ?? {}} />
          </ul>
          <MissingDetails missing={missing} />
        </>
      ),
    }
  }
  const requirements = card.requirements ?? []
  return {
    lacks: requirements.some((requirement) => requirement.missing.length > 0),
    calls: (
      <ul className="space-y-2">
        {requirements.map((requirement) => (
          <li key={requirement.id || requirement.tool_call_id} className="space-y-1">
            <p className="text-sm">{requirement.summary}</p>
            <ul>
              <RequestedCall tool={requirement.tool_name} args={requirement.args} />
            </ul>
            <MissingDetails missing={requirement.missing} />
          </li>
        ))}
      </ul>
    ),
  }
}

interface InboxButtonProps {
  bots: BotListing
  busy?: boolean
  onOpenChat: (conversationId: number) => void
}

export function InboxButton({ bots, busy, onOpenChat }: InboxButtonProps) {
  const [open, setOpen] = useState(false)
  const inbox = useInbox()
  useInboxNotices(inbox.view)
  const { count } = inbox.view
  return (
    <>
      <div className="shrink-0 px-2 pb-1">
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="w-full justify-start text-muted-foreground"
          onClick={() => setOpen(true)}
          aria-label={count > 0 ? `Inbox, ${count} waiting on you` : 'Inbox'}
        >
          <InboxIcon className="h-4 w-4" aria-hidden />
          Inbox
          {count > 0 && (
            <span className="ml-auto rounded-full bg-primary px-1.5 text-[11px] font-medium text-primary-foreground">
              {count}
            </span>
          )}
        </Button>
      </div>
      <Sheet open={open} onOpenChange={setOpen}>
        <SheetContent side="left" className="flex w-full flex-col gap-0 p-0 sm:max-w-md">
          <SheetHeader className="border-b border-border px-5 py-4">
            <SheetTitle>Inbox</SheetTitle>
            <SheetDescription className="text-xs">
              What waits on you: approvals, questions, sign-ins and routines that could not run.
              Results go to each bot's chat.
            </SheetDescription>
          </SheetHeader>
          <InboxPanel
            inbox={inbox}
            bots={bots}
            busy={busy}
            onOpenChat={(conversationId) => {
              setOpen(false)
              onOpenChat(conversationId)
            }}
            onLeave={() => setOpen(false)}
          />
        </SheetContent>
      </Sheet>
    </>
  )
}

interface InboxPanelProps {
  inbox: UseInboxResult
  bots: BotListing
  busy?: boolean
  onOpenChat: (conversationId: number) => void
  /** An item's link to another OpenAlgo page was followed. */
  onLeave?: () => void
}

/** The list, or the item the trader opened from it. */
export function InboxPanel({ inbox, bots, busy, onOpenChat, onLeave }: InboxPanelProps) {
  const [openId, setOpenId] = useState<number | null>(null)
  const { rows } = inbox.view
  const opened = rows.find((item) => item.id === openId) ?? null
  const done = (item: InboxItem) => setOpenId(nextAfter(rows, item.id)?.id ?? null)
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      {inbox.error ? (
        <p role="alert" className="px-5 py-2 text-xs text-destructive">
          {inbox.error}
        </p>
      ) : null}
      {opened ? (
        <InboxReading
          key={opened.id}
          item={opened}
          bots={bots}
          sender={senderOf(opened, bots)}
          busy={busy}
          sending={inbox.answering === opened.id}
          onBack={() => setOpenId(null)}
          onAnswer={async (answer) => {
            if (await inbox.answer(opened, answer)) done(opened)
          }}
          onDismiss={async () => {
            if (await inbox.dismiss(opened)) done(opened)
          }}
          onOpenChat={onOpenChat}
          onLeave={onLeave}
        />
      ) : rows.length === 0 ? (
        <div className="px-5 py-8 text-center">
          <p className="text-sm font-medium">Nothing waits on you.</p>
          <p className="mt-1 text-xs text-muted-foreground">
            When a bot needs an approval, an answer or a sign-in, or a routine could not run, it
            shows up here. What a routine found goes to its bot's chat.
          </p>
        </div>
      ) : (
        <ol className="min-h-0 flex-1 overflow-y-auto">
          {rows.map((item) => (
            <InboxRow
              key={item.id}
              item={item}
              sender={senderOf(item, bots)}
              onOpen={() => setOpenId(item.id)}
            />
          ))}
        </ol>
      )}
    </div>
  )
}

function KindLabel({ kind }: { kind: InboxItem['kind'] }) {
  return (
    <span
      className={cn(
        'shrink-0 rounded px-1 text-[10px] font-medium',
        kind === 'failed' || kind === 'engine'
          ? 'bg-destructive/10 text-destructive'
          : 'bg-amber-500/15 text-amber-700 dark:text-amber-400'
      )}
    >
      {KIND_LABELS[kind]}
    </span>
  )
}

function InboxRow({
  item,
  sender,
  onOpen,
}: {
  item: InboxItem
  sender: string
  onOpen: () => void
}) {
  return (
    <li className="border-b border-border">
      <button
        type="button"
        className="block w-full px-4 py-2.5 text-left hover:bg-muted/50"
        onClick={onOpen}
        aria-label={`${KIND_LABELS[item.kind]}: ${sender}, ${item.subject}`}
      >
        <span className="flex items-center gap-1.5 text-xs">
          <span className="truncate font-semibold">{sender}</span>
          <KindLabel kind={item.kind} />
          <span className="ml-auto shrink-0 text-[11px] text-muted-foreground">
            {formatRelative(item.created_at)}
          </span>
        </span>
        <span className="mt-0.5 block truncate text-xs font-medium">{item.subject}</span>
        <span className="mt-0.5 line-clamp-2 block text-xs text-muted-foreground">{item.text}</span>
      </button>
    </li>
  )
}

interface InboxReadingProps {
  item: InboxItem
  bots: BotListing
  sender: string
  busy?: boolean
  sending: boolean
  onBack: () => void
  onAnswer: (answer: InboxAnswer) => Promise<void>
  onDismiss: () => Promise<void>
  onOpenChat: (conversationId: number) => void
  onLeave?: () => void
}

function InboxReading({
  item,
  bots,
  sender,
  busy,
  sending,
  onBack,
  onAnswer,
  onDismiss,
  onOpenChat,
  onLeave,
}: InboxReadingProps) {
  const page = pageLink(item.link)
  const chat = item.conversation_id
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex shrink-0 items-center gap-2 border-b border-border px-3 py-1.5">
        <Button type="button" variant="ghost" size="sm" className="h-7 text-xs" onClick={onBack}>
          <ArrowLeft className="h-3.5 w-3.5" aria-hidden />
          All items
        </Button>
      </div>
      <div className="min-h-0 flex-1 space-y-3 overflow-y-auto px-5 py-4">
        <div className="flex items-center gap-1.5 text-xs">
          <span className="truncate font-semibold">{sender}</span>
          <KindLabel kind={item.kind} />
          <span className="ml-auto shrink-0 text-[11px] text-muted-foreground">
            {istTime(item.created_at)}
          </span>
        </div>
        <h3 className="text-sm font-medium">{item.subject}</h3>
        {item.kind === 'approval' ? (
          <ApprovalAnswer item={item} sending={sending} onAnswer={onAnswer} />
        ) : item.kind === 'question' ? (
          <QuestionAnswer item={item} sending={sending} onAnswer={onAnswer} />
        ) : item.kind === 'offer' ? (
          <SkillsOffer
            item={item}
            bots={bots}
            sending={sending}
            onAnswer={onAnswer}
            onLeave={onLeave}
          />
        ) : (
          <>
            <p className="text-sm whitespace-pre-wrap">{item.text}</p>
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={() => void onDismiss()}
              disabled={sending}
            >
              Dismiss
            </Button>
          </>
        )}
        <div className="flex flex-wrap gap-3 pt-1 text-xs">
          {page ? (
            <Link
              to={page.to}
              onClick={onLeave}
              className="font-medium underline underline-offset-4"
            >
              {page.text}
            </Link>
          ) : null}
          {chat !== null && item.surface === 'chart' ? (
            <Link
              to={conversationPlace(chat, item.surface)}
              onClick={onLeave}
              className="font-medium underline underline-offset-4"
            >
              Open on the Trading page
            </Link>
          ) : null}
          {chat !== null && item.surface !== 'chart' ? (
            <button
              type="button"
              className="font-medium underline underline-offset-4 disabled:opacity-60"
              onClick={() => onOpenChat(chat)}
              disabled={busy}
            >
              Open the chat
            </button>
          ) : null}
        </div>
      </div>
    </div>
  )
}

function ApprovalAnswer({
  item,
  sending,
  onAnswer,
}: {
  item: InboxItem
  sending: boolean
  onAnswer: (answer: InboxAnswer) => Promise<void>
}) {
  const [note, setNote] = useState('')
  const { calls, lacks } = callsOf(item)
  const decide = (decision: 'approve' | 'reject') => {
    const said = note.trim()
    void onAnswer(said ? { decision, note: said } : { decision })
  }
  return (
    <div className="space-y-3">
      {calls}
      {item.card.paper ? (
        <p className="text-xs text-muted-foreground">This goes to the Sandbox.</p>
      ) : null}
      {item.expires_at ? (
        <p className="text-xs text-muted-foreground">
          It expires at {istTime(item.expires_at)} if nobody answers.
        </p>
      ) : null}
      <Input
        value={note}
        onChange={(event) => setNote(event.target.value)}
        maxLength={NOTE_CHARS}
        placeholder="A note for the bot (optional)"
        aria-label="A note for the bot"
        disabled={sending}
      />
      <div className="flex gap-2">
        <Button
          type="button"
          size="sm"
          onClick={() => decide('approve')}
          disabled={sending || lacks}
        >
          Approve
        </Button>
        <Button
          type="button"
          size="sm"
          variant="outline"
          onClick={() => decide('reject')}
          disabled={sending}
        >
          Reject
        </Button>
      </div>
    </div>
  )
}

/** The address of a bot's Skills settings; null is the built-in bot. */
export function skillsSettingsPath(botId: number | null): string {
  return botId === null ? '/agent?settings=skills' : `/agent?bot=${botId}&settings=skills`
}

const BUILTIN_CHOICE = 'builtin'

function SkillsOffer({
  item,
  bots,
  sending,
  onAnswer,
  onLeave,
}: {
  item: InboxItem
  bots: BotListing
  sending: boolean
  onAnswer: (answer: InboxAnswer) => Promise<void>
  onLeave?: () => void
}) {
  const [choice, setChoice] = useState(BUILTIN_CHOICE)
  const choices = [
    { value: BUILTIN_CHOICE, name: bots.builtin.name },
    ...bots.bots
      .filter((bot) => !bot.archived)
      .map((bot) => ({ value: String(bot.id), name: bot.name })),
  ]
  const botId = choice === BUILTIN_CHOICE ? null : Number(choice)
  const chosen = choices.find((entry) => entry.value === choice)?.name ?? bots.builtin.name
  const skills = item.card.skills ?? []
  return (
    <div className="space-y-3">
      <p className="text-sm whitespace-pre-wrap">{item.text}</p>
      {skills.length > 0 ? (
        <p className="text-xs text-muted-foreground">
          {skills.map((skill) => skill.title).join(' and ')} stay off for every other bot, and each
          skill on adds to every message that bot gets.
        </p>
      ) : null}
      <div className="space-y-1">
        <Label htmlFor={`offer-bot-${item.id}`} className="text-xs">
          Bot
        </Label>
        <Select value={choice} onValueChange={setChoice} disabled={sending}>
          <SelectTrigger id={`offer-bot-${item.id}`} size="sm" className="w-full">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {choices.map((entry) => (
              <SelectItem key={entry.value} value={entry.value}>
                {entry.name}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <Button
          type="button"
          size="sm"
          disabled={sending}
          onClick={() => void onAnswer({ turn_on: true, bot_id: botId })}
        >
          Turn on
        </Button>
        <Button
          type="button"
          size="sm"
          variant="outline"
          disabled={sending}
          onClick={() => void onAnswer({ turn_on: false })}
        >
          Not now
        </Button>
        <Link
          to={skillsSettingsPath(botId)}
          onClick={onLeave}
          className="text-xs font-medium underline underline-offset-4"
        >
          Open {chosen}'s Skills settings
        </Link>
      </div>
    </div>
  )
}

function QuestionAnswer({
  item,
  sending,
  onAnswer,
}: {
  item: InboxItem
  sending: boolean
  onAnswer: (answer: InboxAnswer) => Promise<void>
}) {
  const [attempt, setAttempt] = useState(0)
  const set = readQuestionSet({
    id: item.request_id ?? String(item.id),
    questions: item.card.questions,
  })
  return (
    <div className="space-y-3">
      {item.card.report ? (
        <p className="max-h-60 overflow-y-auto rounded-md border border-border bg-muted/30 p-2 text-xs whitespace-pre-wrap">
          {item.card.report}
        </p>
      ) : null}
      {set ? (
        <QuestionCard
          key={attempt}
          set={set}
          onAnswer={
            sending
              ? undefined
              : (text) => {
                  void onAnswer({ text }).finally(() => setAttempt((count) => count + 1))
                }
          }
        />
      ) : (
        <p className="text-sm whitespace-pre-wrap">{item.text}</p>
      )}
    </div>
  )
}
