/**
 * The Inbox: what waits on the trader, and nothing else. A sidebar row with
 * the count opens the list; an item opens to be answered in place, and once it
 * is answered the next one opens, or the list when none is left.
 */

import { ArrowLeft, Inbox as InboxIcon } from 'lucide-react'
import { type ReactNode, useEffect, useRef, useState } from 'react'
import { Link, useLocation, useNavigate } from 'react-router'
import type { BotListing, InboxAnswer, InboxItem } from '@/api/agent'
import { drawsOwnHeadline, MissingDetails, ParkedCall } from '@/components/agent/ApprovalParts'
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
import { routinePath } from '@/lib/agent/automations'
import {
  INBOX_PATH,
  inboxLabel,
  nextAfter,
  senderOf,
  type UseInboxResult,
  useInbox,
  useInboxNotices,
} from '@/lib/agent/inbox'
import { istTime } from '@/lib/agent/istTime'
import { readQuestionSet } from '@/lib/agent/questions'
import { formatRelative } from '@/lib/agent/relativeTime'
import { skillsSettingsPath } from '@/lib/agent/skills'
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

/** How long the item that opens after an answer keeps its answers off, so a second click of a double-click lands on nothing. */
const ARM_DELAY_MS = 500

/** The OpenAlgo page an item links to and what the link says, for the pages an item may name. */
function pageLink(item: InboxItem): { to: string; text: string } | null {
  const { link } = item
  if (link === ENGINES_PAGE) return { to: link, text: 'Open the engine settings' }
  if (isConnectorPage(link)) return { to: link, text: "Open the connector's page" }
  if (item.kind === 'failed' && item.origin === 'routine' && item.routine_id !== null) {
    return {
      to: routinePath(item.bot_id ?? 'builtin', item.routine_id),
      text: 'Open the automation',
    }
  }
  return null
}

/** A call's summary above its card, unless the card says what it does itself. */
function CallSummary({ tool, summary }: { tool: string; summary: string | undefined }) {
  if (!summary || drawsOwnHeadline(tool)) return null
  return <p className="text-sm">{summary}</p>
}

/** The calls an approval asks about, drawn as the chat draws them, and whether any lacks an argument it needs. */
function callsOf(item: InboxItem): { calls: ReactNode; lacks: boolean } {
  const { card } = item
  if (card.source === 'engine') {
    const tool = card.tool ?? 'call'
    const missing = card.missing ?? []
    return {
      lacks: missing.length > 0,
      calls: (
        <>
          <CallSummary tool={tool} summary={card.summary} />
          <ul className="mt-2 space-y-2">
            <ParkedCall
              tool={tool}
              args={card.args ?? {}}
              missing={missing}
              connector={card.kind === 'connector'}
            />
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
            <CallSummary tool={requirement.tool_name} summary={requirement.summary} />
            <ul>
              <ParkedCall
                tool={requirement.tool_name}
                args={requirement.args}
                missing={requirement.missing}
                connector={requirement.kind === 'connector'}
              />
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
  const { pathname } = useLocation()
  const navigate = useNavigate()
  const atAddress = pathname === INBOX_PATH
  const [opened, setOpened] = useState(false)
  const inbox = useInbox()
  useInboxNotices(inbox.view, inbox.ready)
  const { count } = inbox.view
  const open = opened || atAddress
  const setOpen = (next: boolean) => {
    setOpened(next)
    if (!next && atAddress) navigate('/agent', { replace: true })
  }
  return (
    <>
      <div className="shrink-0 px-2 pb-1">
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="w-full justify-start text-muted-foreground"
          onClick={() => setOpen(true)}
          aria-label={inboxLabel(count)}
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
  /** The item opened because the one before it was answered, whose answers wait to be armed. */
  const [followed, setFollowed] = useState<number | null>(null)
  /** The row focus goes back to when the list shows again. */
  const [returnTo, setReturnTo] = useState<number | null>(null)
  const [said, setSaid] = useState('')
  const acting = useRef(false)
  const { rows } = inbox.view
  const opened = rows.find((item) => item.id === openId) ?? null

  const openItem = (id: number) => {
    setReturnTo(null)
    setFollowed(null)
    setOpenId(id)
  }
  const moveOn = (item: InboxItem, done: string) => {
    const next = nextAfter(rows, item.id)
    setOpenId(next?.id ?? null)
    setFollowed(next?.id ?? null)
    setSaid(
      next
        ? `${done} Next: ${next.subject}, from ${senderOf(next, bots)}.`
        : `${done} Nothing else waits on you.`
    )
  }
  const settle = async (item: InboxItem, work: () => Promise<boolean>, done: string) => {
    if (acting.current) return
    acting.current = true
    try {
      if (await work()) moveOn(item, done)
    } finally {
      acting.current = false
    }
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <p aria-live="polite" aria-atomic="true" className="sr-only">
        {said}
      </p>
      {inbox.listError ? (
        <div className="flex items-center gap-2 px-5 py-2">
          <p role="alert" className="min-w-0 flex-1 text-xs text-destructive">
            {inbox.listError}
          </p>
          <Button type="button" size="sm" variant="outline" onClick={inbox.retry}>
            Retry
          </Button>
        </div>
      ) : null}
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
          sending={inbox.sending === opened.id}
          arming={followed === opened.id}
          onBack={() => {
            setReturnTo(opened.id)
            setOpenId(null)
          }}
          onAnswer={(answer) => settle(opened, () => inbox.answer(opened, answer), 'Sent.')}
          onDismiss={() => settle(opened, () => inbox.dismiss(opened), 'Dismissed.')}
          onOpenChat={onOpenChat}
          onLeave={onLeave}
        />
      ) : !inbox.ready ? (
        inbox.listError ? null : (
          <output className="block px-5 py-8 text-center text-sm text-muted-foreground">
            Reading the inbox
          </output>
        )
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
              refocus={item.id === returnTo}
              onOpen={() => openItem(item.id)}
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
  refocus,
  onOpen,
}: {
  item: InboxItem
  sender: string
  /** The trader came back to the list from this item. */
  refocus: boolean
  onOpen: () => void
}) {
  const button = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    if (refocus) button.current?.focus()
  }, [refocus])
  return (
    <li className="border-b border-border">
      <button
        ref={button}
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

/** False for `ARM_DELAY_MS` after mount when `waits`, then true; true from the start otherwise. */
function useArmed(waits: boolean): boolean {
  const [armed, setArmed] = useState(!waits)
  useEffect(() => {
    if (armed) return
    const timer = setTimeout(() => setArmed(true), ARM_DELAY_MS)
    return () => clearTimeout(timer)
  }, [armed])
  return armed
}

interface InboxReadingProps {
  item: InboxItem
  bots: BotListing
  sender: string
  busy?: boolean
  sending: boolean
  /** It opened because the item before it was answered, so its answers arm after a pause. */
  arming: boolean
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
  arming,
  onBack,
  onAnswer,
  onDismiss,
  onOpenChat,
  onLeave,
}: InboxReadingProps) {
  const page = pageLink(item)
  const chat = item.conversation_id
  const armed = useArmed(arming)
  const locked = sending || !armed
  const heading = useRef<HTMLHeadingElement>(null)
  useEffect(() => {
    heading.current?.focus()
  }, [])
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
        <h3 ref={heading} tabIndex={-1} className="text-sm font-medium outline-none">
          {item.subject}
        </h3>
        {item.kind === 'approval' ? (
          <ApprovalAnswer item={item} sending={sending} locked={locked} onAnswer={onAnswer} />
        ) : item.kind === 'question' ? (
          <QuestionAnswer item={item} sending={sending} locked={locked} onAnswer={onAnswer} />
        ) : item.kind === 'offer' ? (
          <SkillsOffer
            item={item}
            bots={bots}
            sending={sending}
            locked={locked}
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
              disabled={locked}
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

interface AnswerProps {
  item: InboxItem
  /** Its answer is on its way. */
  sending: boolean
  /** Its answers are off: one is on its way, or it has just opened after an answer. */
  locked: boolean
  onAnswer: (answer: InboxAnswer) => Promise<void>
}

function ApprovalAnswer({ item, sending, locked, onAnswer }: AnswerProps) {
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
          disabled={locked || lacks}
        >
          Approve
        </Button>
        <Button
          type="button"
          size="sm"
          variant="outline"
          onClick={() => decide('reject')}
          disabled={locked}
        >
          Reject
        </Button>
      </div>
    </div>
  )
}

const BUILTIN_CHOICE = 'builtin'

function SkillsOffer({
  item,
  bots,
  locked,
  onAnswer,
  onLeave,
}: AnswerProps & { bots: BotListing; onLeave?: () => void }) {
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
  const titles = skills.map((skill) => skill.title).join(' and ')
  return (
    <div className="space-y-3">
      {skills.length > 0 ? (
        <>
          <p className="text-sm">Turn on {titles} for a bot?</p>
          <p className="text-xs text-muted-foreground">
            {titles} stay off for every other bot, and each skill on adds to every message that bot
            gets.
          </p>
        </>
      ) : (
        <p className="text-sm whitespace-pre-wrap">{item.text}</p>
      )}
      <div className="space-y-1">
        <Label htmlFor={`offer-bot-${item.id}`} className="text-xs">
          Bot
        </Label>
        <Select value={choice} onValueChange={setChoice} disabled={locked}>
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
          disabled={locked}
          onClick={() => void onAnswer({ turn_on: true, bot_id: botId })}
        >
          Turn on
        </Button>
        <Button
          type="button"
          size="sm"
          variant="outline"
          disabled={locked}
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

function QuestionAnswer({ item, sending, locked, onAnswer }: AnswerProps) {
  const [attempt, setAttempt] = useState(0)
  const set = readQuestionSet({
    id: item.request_id ?? String(item.id),
    questions: item.card.questions,
  })
  const trading = item.card.trading === true
  return (
    <div className="space-y-3">
      {item.card.report ? (
        <p className="max-h-60 overflow-y-auto rounded-md border border-border bg-muted/30 p-2 text-xs whitespace-pre-wrap">
          {item.card.report}
        </p>
      ) : null}
      {set ? (
        <fieldset disabled={locked} className="min-w-0">
          <QuestionCard
            key={attempt}
            set={set}
            onAnswer={
              sending
                ? undefined
                : (text) => {
                    void onAnswer({ text, trading_enabled: trading }).finally(() =>
                      setAttempt((count) => count + 1)
                    )
                  }
            }
          />
        </fieldset>
      ) : (
        <p className="text-sm whitespace-pre-wrap">{item.text}</p>
      )}
    </div>
  )
}
