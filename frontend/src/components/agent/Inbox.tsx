/**
 * The inbox: a sidebar row with the unread count, opening a list of what the
 * bots did with nobody watching. A line opens its chat.
 */

import { Inbox as InboxIcon, X } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router'
import type { BotListing, InboxLine } from '@/api/agent'
import { isConnectorPage } from '@/components/agent/config/mcpConnectors'
import { sectionPath } from '@/components/agent/config/sections'
import { Button } from '@/components/ui/button'
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from '@/components/ui/sheet'
import { senderOf, type UseInboxResult, useInbox } from '@/lib/agent/inbox'
import { formatRelative } from '@/lib/agent/relativeTime'
import { cn } from '@/lib/utils'

const KIND_LABELS: Record<InboxLine['kind'], string | null> = {
  result: null,
  approval: 'Waits on you',
  failed: 'Could not start',
}

const ENGINES_PAGE = sectionPath('engines')

/** The OpenAlgo page a line links to and what the link says, for the pages a line may name. */
function pageLink(link: string | null | undefined): { to: string; text: string } | null {
  if (link === ENGINES_PAGE) return { to: link, text: 'Open the engine settings' }
  if (isConnectorPage(link)) return { to: link, text: "Open the connector's page" }
  return null
}

interface InboxButtonProps {
  bots: BotListing
  busy?: boolean
  onOpenChat: (conversationId: number) => void
}

export function InboxButton({ bots, busy, onOpenChat }: InboxButtonProps) {
  const [open, setOpen] = useState(false)
  const inbox = useInbox()
  const { unread } = inbox.view
  return (
    <>
      <div className="shrink-0 px-2 pb-1">
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="w-full justify-start text-muted-foreground"
          onClick={() => setOpen(true)}
          aria-label={unread > 0 ? `Inbox, ${unread} unread` : 'Inbox'}
        >
          <InboxIcon className="h-4 w-4" aria-hidden />
          Inbox
          {unread > 0 && (
            <span className="ml-auto rounded-full bg-primary px-1.5 text-[11px] font-medium text-primary-foreground">
              {unread}
            </span>
          )}
        </Button>
      </div>
      <Sheet open={open} onOpenChange={setOpen}>
        <SheetContent side="left" className="flex w-full flex-col gap-0 p-0 sm:max-w-md">
          <SheetHeader className="border-b border-border px-5 py-4">
            <SheetTitle>Inbox</SheetTitle>
            <SheetDescription className="text-xs">
              What your bots did with nobody watching: routine runs, watches and check-backs.
            </SheetDescription>
          </SheetHeader>
          <InboxList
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

interface InboxListProps {
  inbox: UseInboxResult
  bots: BotListing
  busy?: boolean
  onOpenChat: (conversationId: number) => void
  /** A line's link to another OpenAlgo page was followed. */
  onLeave?: () => void
}

export function InboxList({ inbox, bots, busy, onOpenChat, onLeave }: InboxListProps) {
  const { rows, unread } = inbox.view
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      {unread > 0 && (
        <div className="flex shrink-0 justify-end border-b border-border px-3 py-1.5">
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="h-7 text-xs"
            onClick={() => inbox.markRead({})}
          >
            Mark all read
          </Button>
        </div>
      )}
      {inbox.error ? (
        <p role="alert" className="px-5 py-2 text-xs text-destructive">
          {inbox.error}
        </p>
      ) : null}
      {rows.length === 0 ? (
        <div className="px-5 py-8 text-center">
          <p className="text-sm font-medium">Nothing here yet.</p>
          <p className="mt-1 text-xs text-muted-foreground">
            When a routine runs, a watch fires or a check-back comes due, what the bot did shows up
            here.
          </p>
        </div>
      ) : (
        <ol className="min-h-0 flex-1 overflow-y-auto">
          {rows.map((line) => (
            <InboxRow
              key={line.id}
              line={line}
              sender={senderOf(line, bots)}
              busy={busy}
              onOpen={(conversationId) => {
                if (line.read_at === null) inbox.markRead({ id: line.id })
                onOpenChat(conversationId)
              }}
              onFollow={() => {
                if (line.read_at === null) inbox.markRead({ id: line.id })
                onLeave?.()
              }}
              onClear={() => inbox.clear(line)}
            />
          ))}
        </ol>
      )}
    </div>
  )
}

interface InboxRowProps {
  line: InboxLine
  sender: string
  busy?: boolean
  onOpen: (conversationId: number) => void
  onFollow: () => void
  onClear: () => void
}

function InboxRow({ line, sender, busy, onOpen, onFollow, onClear }: InboxRowProps) {
  const label = KIND_LABELS[line.kind]
  const page = pageLink(line.link)
  const unread = line.read_at === null
  const chat = line.conversation_id
  const body = (
    <>
      <span className="flex items-center gap-1.5 text-xs">
        <span
          className={cn(
            'h-1.5 w-1.5 shrink-0 rounded-full',
            unread ? 'bg-primary' : 'bg-transparent'
          )}
          aria-hidden
        />
        <span className={cn('truncate', unread && 'font-semibold')}>{sender}</span>
        {label && (
          <span
            className={cn(
              'shrink-0 rounded px-1 text-[10px] font-medium',
              line.kind === 'failed'
                ? 'bg-destructive/10 text-destructive'
                : 'bg-amber-500/15 text-amber-700 dark:text-amber-400'
            )}
          >
            {label}
          </span>
        )}
        <span className="ml-auto shrink-0 text-[11px] text-muted-foreground">
          {formatRelative(line.created_at)}
        </span>
      </span>
      <span className="mt-0.5 block truncate pl-3 text-xs font-medium">{line.subject}</span>
      <span className="mt-0.5 line-clamp-2 block pl-3 text-xs text-muted-foreground">
        {line.text}
      </span>
    </>
  )
  return (
    <li className="group relative border-b border-border">
      {chat === null ? (
        <div className="px-4 py-2.5 pr-10">{body}</div>
      ) : (
        <button
          type="button"
          className="block w-full px-4 py-2.5 pr-10 text-left hover:bg-muted/50 disabled:opacity-60"
          onClick={() => onOpen(chat)}
          disabled={busy}
          aria-label={`${unread ? 'Unread: ' : ''}${sender}, ${line.subject}`}
        >
          {body}
        </button>
      )}
      {page ? (
        <Link
          to={page.to}
          onClick={onFollow}
          className="mx-4 -mt-1 mb-2.5 ml-7 inline-block text-xs font-medium underline underline-offset-4"
        >
          {page.text}
        </Link>
      ) : null}
      <Button
        type="button"
        variant="ghost"
        size="icon-sm"
        className="absolute top-2 right-2 size-7 text-muted-foreground"
        onClick={onClear}
        aria-label={`Clear: ${line.subject}`}
        title="Clear"
      >
        <X className="h-3.5 w-3.5" aria-hidden />
      </Button>
    </li>
  )
}
