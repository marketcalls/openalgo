/**
 * The Inbox: what waits on the trader, and nothing else. An icon at the top of
 * the sidebar, badged with the count, opens the list; an item opens to be
 * answered in place, and once it is answered the next one opens, or the list
 * when none is left.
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
  inboxBadge,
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
import { SidebarIconButton } from './SidebarIconButton'

const KIND_LABELS: Record<InboxItem['kind'], string> = {
  approval: 'Approve or reject',
  question: 'Question',
  sign_in: 'Sign in',
  failed: 'Could not run',
  engine: 'Engine off',
  offer: 'Skills',
  channel: 'Alerts stopped',
}

const ENGINES_PAGE = sectionPath('engines')
const WHATSAPP_PAGE = '/whatsapp'

/** Longest note the trader may add to a decision. */
const NOTE_CHARS = 500

/** How long the item that opens after an answer keeps its answers off, so a second click of a double-click lands on nothing. */
const ARM_DELAY_MS = 500

/** The OpenAlgo page an item links to and what the link says, for the pages an item may name. */
function pageLink(item: InboxItem): { to: string; text: string } | null {
  const { link } = item
  if (link === ENGINES_PAGE) return { to: link, text: 'Open the engine settings' }
  if (link === WHATSAPP_PAGE) return { to: link, text: 'Open the WhatsApp page' }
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
              command={card.kind === 'command'}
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
      <SidebarIconButton
        label={inboxLabel(count)}
        active={open}
        badge={inboxBadge(count)}
        aria-haspopup="dialog"
        aria-expanded={open}
        onClick={() => setOpen(true)}
      >
        <InboxIcon className="h-4 w-4" aria-hidden />
      </SidebarIconButton>
      <Sheet open={open} onOpenChange={setOpen}>
        <SheetContent side="left" className="flex w-full flex-col gap-0 p-0 sm:max-w-md">
          {/* Right inset clears the sheet's Close button (44 on a phone, 32 from 1280). */}
          <SheetHeader className="border-b border-line py-3 pr-14 pl-4 [--tw-border-style:var(--rule-style)] xl:pr-12">
            <SheetTitle>Inbox</SheetTitle>
            <SheetDescription className="text-xs text-text-2">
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
  /** The row focus goes back to when the list shows again. */
  const [returnTo, setReturnTo] = useState<number | null>(null)
  const [said, setSaid] = useState('')
  const acting = useRef(false)
  const { rows } = inbox.view
  const opened = rows.find((item) => item.id === openId) ?? null

  const openItem = (id: number) => {
    setReturnTo(null)
    setOpenId(id)
  }
  const moveOn = (item: InboxItem, done: string) => {
    const next = nextAfter(rows, item.id)
    setOpenId(next?.id ?? null)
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
        <div className="flex items-center gap-2 px-4 py-2">
          <p role="alert" className="min-w-0 flex-1 text-xs text-loss">
            {inbox.listError}
          </p>
          <Button type="button" size="sm" variant="outline" onClick={inbox.retry}>
            Retry
          </Button>
        </div>
      ) : null}
      {inbox.error ? (
        <p role="alert" className="px-4 py-2 text-xs text-loss">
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
          <output className="block px-4 py-8 text-center text-sm text-text-2">
            Reading the inbox
          </output>
        )
      ) : rows.length === 0 ? (
        <div className="px-4 py-8 text-center">
          <p className="text-sm font-medium text-foreground">Nothing waits on you.</p>
          <p className="mt-1 text-xs text-text-2">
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
        'shrink-0 rounded-sm px-1.5 py-px text-xs font-medium',
        // Amber waits on you; red is a run that failed or a channel that stopped.
        kind === 'failed' || kind === 'engine' || kind === 'channel'
          ? 'bg-loss-soft text-loss'
          : 'bg-warning-soft text-warning'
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
    <li className="border-b border-line [--tw-border-style:var(--rule-style)]">
      <button
        ref={button}
        type="button"
        className="block w-full px-4 py-3 text-left transition-colors duration-120 hover:bg-raised focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring motion-reduce:transition-none"
        onClick={onOpen}
        aria-label={`${KIND_LABELS[item.kind]}: ${sender}, ${item.subject}`}
      >
        <span className="flex items-center gap-1.5 text-xs">
          <span className="truncate font-semibold text-foreground">{sender}</span>
          <KindLabel kind={item.kind} />
          <span className="ml-auto shrink-0 text-xs text-text-3">
            {formatRelative(item.created_at)}
          </span>
        </span>
        <span className="mt-1 block truncate text-xs font-medium text-foreground">
          {item.subject}
        </span>
        <span className="mt-0.5 line-clamp-2 block text-xs text-text-2">{item.text}</span>
      </button>
    </li>
  )
}

/** False for `ARM_DELAY_MS` after mount, then true: the second click of a double-click that opened an item answers nothing. */
function useArmed(): boolean {
  const [armed, setArmed] = useState(false)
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
  const page = pageLink(item)
  const chat = item.conversation_id
  const armed = useArmed()
  const locked = sending || !armed
  const heading = useRef<HTMLHeadingElement>(null)
  useEffect(() => {
    heading.current?.focus()
  }, [])
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex h-11 shrink-0 items-center gap-2 border-b border-line px-2 [--tw-border-style:var(--rule-style)]">
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="max-md:h-11 md:pointer-coarse:h-9"
          onClick={onBack}
        >
          <ArrowLeft className="h-3.5 w-3.5" aria-hidden />
          All items
        </Button>
      </div>
      <div className="min-h-0 flex-1 space-y-3 overflow-y-auto px-4 py-4">
        <div className="flex items-center gap-1.5 text-xs">
          <span className="truncate font-semibold text-foreground">{sender}</span>
          <KindLabel kind={item.kind} />
          <span className="ml-auto shrink-0 text-xs text-text-3">{istTime(item.created_at)}</span>
        </div>
        <h3
          ref={heading}
          tabIndex={-1}
          className="text-sm font-semibold text-foreground outline-none"
        >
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
              className="font-medium text-foreground underline decoration-current/45 underline-offset-4 hover:decoration-current"
            >
              {page.text}
            </Link>
          ) : null}
          {chat !== null && item.surface === 'chart' ? (
            <Link
              to={conversationPlace(chat, item.surface)}
              onClick={onLeave}
              className="font-medium text-foreground underline decoration-current/45 underline-offset-4 hover:decoration-current"
            >
              Open on the Trading page
            </Link>
          ) : null}
          {chat !== null && item.surface !== 'chart' ? (
            <button
              type="button"
              className="font-medium text-foreground underline decoration-current/45 underline-offset-4 hover:decoration-current disabled:opacity-60"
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
      {/* The parked calls in the approval's own card: warning edge on a warning tint. */}
      <div className="rounded-sm border border-warning bg-warning-soft p-3">{calls}</div>
      {item.card.paper ? <p className="text-xs text-text-2">This goes to the Sandbox.</p> : null}
      {item.expires_at ? (
        <p className="text-xs text-text-2">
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
        <p className="max-h-60 overflow-y-auto rounded-md border border-line bg-raised p-2 text-xs whitespace-pre-wrap">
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
