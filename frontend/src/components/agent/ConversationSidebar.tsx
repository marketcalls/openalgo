/**
 * The bots and their conversations beside the agent chat.
 *
 * Each bot is a row that opens to its chats, newest first; the built-in bot,
 * which every chat without a bot belongs to, comes first. A bot's chats are
 * fetched when it is opened, so a long history under one bot costs nothing
 * while it is closed.
 *
 * Five decisions here are load bearing, and the obvious implementation of each
 * one is wrong:
 *
 * - **New chat creates nothing.** It resets the local thread and stops. The
 *   stream route opens a conversation when a request names none, so the first
 *   message of a new thread is a single round trip and the row appears with a
 *   title already on it. Pre-creating one here would litter this list with
 *   empty threads every time somebody clicked New chat and changed their mind.
 * - **Leaving a thread abandons the fetch that was opening it.** Every open is
 *   guarded by a token, and New chat and a successful delete both bump it, so a
 *   detail request that resolves after the operator moved on is dropped instead
 *   of replacing the empty thread they just started with the conversation they
 *   just left, or with one that no longer exists.
 * - **Opening a conversation hands its messages up already hydrated.** The
 *   sidebar fetches the detail and converts it with `hydrateMessages`, so the
 *   caller does one thing with the result: `setConversation(id, messages)`.
 *   Usage lives in each row's notices sidecar, so a thread reloaded any other
 *   way loses its token and cost badges and the header total under-reports.
 * - **The list is not the page.** A failed load renders an error inside this
 *   column with a retry, never as a page-level failure: the chat is what the
 *   operator came for and it works perfectly well with no history beside it.
 * - **An answer does not hold the list.** The server writes a chat's answer to
 *   the end whether or not it is on screen, so another chat can be opened or
 *   started mid-answer, and a chat still answering says so and can be
 *   followed again by opening it. `busy` is only for work that leaving would
 *   lose.
 *
 * The top row is one line of controls: collapse the sidebar, a Search pill
 * (Ctrl+K), then icons for the Inbox, Automations and New chat. The pill finds
 * a question or answer in any chat; while it holds a search the list shows
 * what it found, and choosing one opens that chat on that message.
 *
 * The collapsed state is remembered per browser under an `oa-` key, and a
 * viewport too narrow to hold both the list and a readable answer starts
 * collapsed when there is no stored preference.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertCircle, ChevronRight, Loader2, Plus, Trash2 } from 'lucide-react'
import { type ReactNode, useCallback, useEffect, useId, useMemo, useRef, useState } from 'react'
import {
  type AgentSurface,
  type AnyBot,
  agentErrorMessage,
  agentQueryKeys,
  type Bot,
  type BotListing,
  type Conversation,
  deleteConversation,
  getConversation,
  isOwnBot,
  type ListConversationsParams,
  listBots,
  listConversations,
} from '@/api/agent'
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog'
import { Button, buttonVariants } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { builtinOf } from '@/lib/agent/builtinBot'
import { hydrateMessages } from '@/lib/agent/hydrate'
import { STEP_WORDS, useChatStep } from '@/lib/agent/liveStatus'
import type { MemoryBot } from '@/lib/agent/memory'
import { formatRelative } from '@/lib/agent/relativeTime'
import { useSearchShortcut } from '@/lib/agent/searchShortcut'
import type { AgentMessage } from '@/lib/agent/useAgentStream'
import { cn } from '@/lib/utils'
import { ArchivedBots } from './ArchivedBots'
import { BotAvatar } from './BotAvatar'
import { BotRowMenu } from './BotRowMenu'
import { ChatSearch } from './ChatSearch'
import { SidebarTopRail, SidebarTopRow } from './SidebarTopRow'
import { TradingTag } from './TradingTag'
import { WorkingDots } from './WorkingDots'

/** Where the collapsed preference is remembered, namespaced like every oa- key. */
const COLLAPSED_KEY = 'oa-agent-sidebar-collapsed'

/** Below this the list and a readable answer cannot share the viewport. */
const NARROW_VIEWPORT = '(max-width: 767px)'

/** How many placeholder rows the first load shows. */
const SKELETON_ROWS = 5

/**
 * Read the remembered collapsed state.
 *
 * Storage can throw outright in a browser configured to block site data, so
 * every access is guarded: a sidebar that will not render because localStorage
 * is off is a worse failure than one that forgets its width.
 *
 * @returns True to start collapsed.
 */
function readCollapsed(): boolean {
  try {
    const stored = window.localStorage.getItem(COLLAPSED_KEY)
    if (stored === '1') return true
    if (stored === '0') return false
  } catch {
    // No stored preference is readable. Fall through to the viewport default.
  }
  try {
    return window.matchMedia(NARROW_VIEWPORT).matches
  } catch {
    return false
  }
}

/**
 * What to call a conversation in the list.
 *
 * The stream route titles a new conversation from its first message, so a row
 * with no title is one whose first turn never finished writing.
 */
function titleOf(conversation: Conversation): string {
  const title = conversation.title?.trim()
  return title || 'Untitled conversation'
}

/** The full timestamp, for the hover the short label cannot carry. */
function fullStamp(iso: string | null | undefined): string {
  if (!iso) return ''
  const stamp = new Date(iso)
  return Number.isFinite(stamp.getTime()) ? stamp.toLocaleString() : ''
}

export interface ConversationSidebarProps {
  /** The conversation on screen, or null for a thread not yet written to. */
  activeId: number | null
  /** The bot of the chat on screen, or of the new chat about to open; null is the built-in bot. */
  activeBotId?: number | null
  /** Which surfaces to list. Chat by default; a page may pass several. */
  surface?: AgentSurface | readonly AgentSurface[]
  /** True while work runs that leaving the chat would lose. Every disturbing action is disabled. */
  busy?: boolean
  /** True while the chat on screen is answering; the lists refresh as that starts and ends. */
  answering?: boolean
  /** Clear the thread and start fresh with a bot. Must not create a conversation row. */
  onNewChat: (botId: number | null) => void
  /**
   * Load a stored conversation, with its messages already hydrated, and its
   * row; `focus` is the message a search result opened it on.
   */
  onSelect: (
    id: number,
    messages: AgentMessage[],
    conversation: Conversation,
    focus?: number
  ) => void
  /** Bring a message of the conversation on screen into view, for a search result in it. */
  onFocusMessage?: (messageId: number) => void
  /** Open a bot's settings, the built-in bot's too. Absent, bots are not edited here. */
  onEditBot?: (bot: AnyBot) => void
  /** Start a new bot. Absent, bots are not made here. */
  onCreateBot?: () => void
  /** Open a bot's memory, the built-in bot's too. Absent, memory is not shown here. */
  onOpenMemory?: (bot: MemoryBot) => void
  /** Open a bot's journal, the built-in bot's too. Absent, the journal is not shown here. */
  onOpenJournal?: (bot: MemoryBot) => void
  /** Export a bot to a file, the built-in bot's too. Absent, bots are not exported here. */
  onExportBot?: (bot: MemoryBot) => void
  /** Ask to delete a bot. Absent, bots are not deleted here. */
  onDeleteBot?: (bot: Bot) => void
  /** Ask to archive a bot. Absent, bots are not archived here. */
  onArchiveBot?: (bot: Bot) => void
  className?: string
}

/** How many of a bot's chats show before "Show all". */
const CHATS_SHOWN = 6

const NO_CHATS: Conversation[] = []

/** What the list shows when the bots cannot be read: the built-in bot alone. */
const NO_BOTS: BotListing = { bots: [], builtin: builtinOf(undefined), toolkits: [] }

/** A sidebar section: one bot, the built-in bot first. */
interface Section {
  id: number | null
  name: string
  color: string | null
  bot: AnyBot
}

function sectionKey(id: number | null): string {
  return id === null ? 'builtin' : String(id)
}

const CONVERSATIONS_KEY = [...agentQueryKeys.all, 'conversations'] as const

/**
 * Read the chat lists again whenever `edge` changes. A turn starting marks its
 * chat answering, a new chat's first answer gives it a row, and a finished
 * turn renames a new chat and bumps updated_at, so the lists follow those
 * edges rather than a timer.
 */
function useRefreshOn(edge: string): void {
  const queryClient = useQueryClient()
  const lastEdge = useRef(edge)
  useEffect(() => {
    if (lastEdge.current === edge) return
    lastEdge.current = edge
    void queryClient.invalidateQueries({ queryKey: CONVERSATIONS_KEY })
  }, [edge, queryClient])
}

/**
 * The bots and their conversations, newest first under each bot.
 *
 * @param props - See {@link ConversationSidebarProps}.
 */
export function ConversationSidebar({
  activeId,
  activeBotId = null,
  surface = 'chat',
  busy = false,
  answering = false,
  onNewChat,
  onSelect,
  onFocusMessage,
  onEditBot,
  onCreateBot,
  onOpenMemory,
  onOpenJournal,
  onExportBot,
  onDeleteBot,
  onArchiveBot,
  className,
}: ConversationSidebarProps) {
  const queryClient = useQueryClient()
  const [collapsed, setCollapsed] = useState(readCollapsed)
  const [openingId, setOpeningId] = useState<number | null>(null)
  const [openError, setOpenError] = useState<string | null>(null)
  const [deleteError, setDeleteError] = useState<string | null>(null)
  const [pendingDelete, setPendingDelete] = useState<Conversation | null>(null)
  const [query, setQuery] = useState('')
  const activeKey = sectionKey(activeBotId)
  const [opened, setOpened] = useState<ReadonlySet<string>>(() => new Set([activeKey]))
  // The bot of the chat on screen is always open, so its row is never hidden.
  // Adjusted while rendering, as React advises for state that follows a prop.
  const [shownKey, setShownKey] = useState(activeKey)
  if (shownKey !== activeKey) {
    setShownKey(activeKey)
    if (!opened.has(activeKey)) setOpened(new Set([...opened, activeKey]))
  }

  useEffect(() => {
    try {
      window.localStorage.setItem(COLLAPSED_KEY, collapsed ? '1' : '0')
    } catch {
      // Remembering the preference is a convenience, not a requirement.
    }
  }, [collapsed])

  const listing = useQuery({
    queryKey: agentQueryKeys.bots(),
    queryFn: listBots,
    staleTime: 30_000,
  })
  const botListing = listing.data ?? NO_BOTS
  const { bots, builtin } = botListing
  const sections = useMemo<Section[]>(
    () =>
      [builtin, ...bots.filter((bot) => !bot.archived)].map((bot) => ({
        id: bot.id,
        name: bot.name,
        color: bot.color,
        bot,
      })),
    [bots, builtin]
  )

  useRefreshOn(`${answering}:${activeId}:${busy}`)

  // A click while an earlier fetch is still in flight wins, so the thread never
  // ends up showing the conversation the operator moved on from.
  const openToken = useRef(0)

  const handleOpen = useCallback(
    async (id: number, focus?: number) => {
      if (busy || id === activeId) return
      const token = openToken.current + 1
      openToken.current = token
      setOpeningId(id)
      setOpenError(null)
      try {
        const detail = await getConversation(id, focus)
        if (openToken.current !== token) return
        onSelect(
          id,
          hydrateMessages(detail.messages, detail.openRequests),
          detail.conversation,
          focus
        )
      } catch (cause) {
        if (openToken.current !== token) return
        setOpenError(agentErrorMessage(cause, 'Could not open that conversation'))
      } finally {
        if (openToken.current === token) setOpeningId(null)
      }
    },
    [activeId, busy, onSelect]
  )

  // Abandon whatever open is in flight. The fetch checks this token before it
  // hands its messages up, so a conversation the operator has moved on from
  // can no longer arrive late and replace the thread they are looking at.
  const abandonOpen = useCallback(() => {
    openToken.current += 1
    setOpeningId(null)
  }, [])

  // Every route back to an empty thread goes through here, so New chat and a
  // delete of the open conversation cannot differ in what they forget.
  const startFresh = useCallback(
    (botId: number | null) => {
      abandonOpen()
      setOpenError(null)
      onNewChat(botId)
    },
    [abandonOpen, onNewChat]
  )

  const remove = useMutation({
    mutationFn: (id: number) => deleteConversation(id),
    onSuccess: (_ack, id) => {
      setPendingDelete(null)
      setDeleteError(null)
      void queryClient.invalidateQueries({ queryKey: CONVERSATIONS_KEY })
      // A row deleted while it was opening must not still land: that fetch is
      // carrying the messages of a conversation that no longer exists.
      if (openingId === id) abandonOpen()
      // The thread on screen is the one that just stopped existing, so it goes
      // back to the empty state rather than to a conversation id that 404s on
      // the next message.
      if (id === activeId) startFresh(activeBotId)
    },
    onError: (cause) => {
      setDeleteError(agentErrorMessage(cause, 'Could not delete that conversation'))
    },
  })

  const searchBox = useRef<HTMLInputElement | null>(null)
  const focusSearchOnExpand = useRef(false)
  const searchRef = useCallback((node: HTMLInputElement | null) => {
    searchBox.current = node
    if (node && focusSearchOnExpand.current) {
      focusSearchOnExpand.current = false
      node.focus()
    }
  }, [])
  const openSearch = useCallback(() => {
    const box = searchBox.current
    if (box) {
      box.focus()
      box.select()
      return
    }
    focusSearchOnExpand.current = true
    setCollapsed(false)
  }, [])
  const clearSearch = useCallback(() => {
    setQuery('')
    searchBox.current?.focus()
  }, [])
  useSearchShortcut(openSearch)

  const openFromInbox = useCallback((id: number) => void handleOpen(id), [handleOpen])
  const newChat = useCallback(() => startFresh(activeBotId), [activeBotId, startFresh])

  const toggle = useCallback((id: number | null) => {
    const key = sectionKey(id)
    setOpened((current) => {
      const next = new Set(current)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  }, [])

  if (collapsed) {
    return (
      // On a phone the folded column would cost 48 of 390 px, so its two icons
      // sit over the left of the chat header instead (the header leaves room).
      <div
        className={cn(
          'flex w-12 shrink-0 flex-col border-r border-line bg-surface py-2 [--tw-border-style:var(--rule-style)]',
          'max-md:absolute max-md:top-0 max-md:left-0 max-md:z-10 max-md:h-11 max-md:w-auto max-md:flex-row max-md:items-center max-md:border-r-0 max-md:bg-transparent max-md:px-1 max-md:py-0',
          className
        )}
      >
        <SidebarTopRail
          onExpand={() => setCollapsed(false)}
          onSearch={openSearch}
          bots={botListing}
          busy={busy}
          onOpenChat={openFromInbox}
          onNewChat={newChat}
        />
      </div>
    )
  }

  return (
    <aside
      // Open on a phone, the list runs full width above the chat (the page
      // turns its row into a column) rather than over it: picking a chat does
      // not fold the list, so a list drawn over the thread would hide the chat
      // just picked, and one beside it leaves the chat 134 of 390 px.
      className={cn(
        'flex w-64 shrink-0 flex-col border-r border-line bg-surface [--tw-border-style:var(--rule-style)]',
        'max-md:max-h-[45%] max-md:w-full max-md:border-r-0 max-md:border-b',
        className
      )}
      aria-label="Conversations"
    >
      <SidebarTopRow
        query={query}
        onQuery={setQuery}
        onClearSearch={clearSearch}
        searchRef={searchRef}
        onCollapse={() => setCollapsed(true)}
        bots={botListing}
        busy={busy}
        onOpenChat={openFromInbox}
        onNewChat={newChat}
      />

      <ChatSearch
        query={query}
        onClear={() => setQuery('')}
        surface={surface}
        bots={botListing}
        activeId={activeId}
        busy={busy}
        onOpenChat={handleOpen}
        onFocusMessage={onFocusMessage}
      >
        {listing.isPending ? (
          <div className="space-y-1.5 px-0.5 pt-1">
            {Array.from({ length: SKELETON_ROWS }, (_, index) => (
              <Skeleton key={`row-${index}`} className="h-9 w-full" />
            ))}
          </div>
        ) : (
          <>
            {sections.map((section) => (
              <BotSection
                key={sectionKey(section.id)}
                section={section}
                open={opened.has(sectionKey(section.id))}
                onToggle={toggle}
                surface={surface}
                activeId={activeId}
                openingId={openingId}
                busy={busy}
                onOpen={handleOpen}
                onNewChat={startFresh}
                onEditBot={onEditBot}
                onOpenMemory={onOpenMemory}
                onOpenJournal={onOpenJournal}
                onExportBot={onExportBot}
                onDeleteBot={onDeleteBot}
                onArchiveBot={onArchiveBot}
                onDelete={(conversation) => {
                  setDeleteError(null)
                  setPendingDelete(conversation)
                }}
              />
            ))}
            {listing.isError && (
              <p className="flex items-start gap-1.5 px-2 py-1 text-xs leading-relaxed text-loss">
                <AlertCircle className="mt-px h-3.5 w-3.5 shrink-0" aria-hidden />
                <span>{agentErrorMessage(listing.error, 'Could not load your bots')}</span>
              </p>
            )}
            {/* Pinned to the foot of the list, under a hairline, as one row. A
                sticky box stops at the scroller's padding, so the row reaches
                through the 8 px padding below it and no row shows through there. */}
            <div className="sticky -bottom-2 -mx-2 mt-auto -mb-2 flex items-center justify-between gap-1 border-t border-line bg-surface px-2 pt-1.5 pb-2 [--tw-border-style:var(--rule-style)]">
              {onCreateBot && (
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  className="justify-start max-md:h-11 md:pointer-coarse:h-9"
                  onClick={onCreateBot}
                  disabled={busy}
                >
                  <Plus className="h-4 w-4" aria-hidden />
                  New bot
                </Button>
              )}
              <ArchivedBots bots={bots} busy={busy} onDeleteBot={onDeleteBot} />
            </div>
          </>
        )}
      </ChatSearch>

      {(openError || deleteError) && (
        <p className="shrink-0 border-t border-line px-3 py-2 text-xs leading-relaxed text-loss">
          {openError ?? deleteError}
        </p>
      )}

      <DeleteConversationDialog
        conversation={pendingDelete}
        error={deleteError}
        deleting={remove.isPending}
        onCancel={() => setPendingDelete(null)}
        onDelete={(conversation) => remove.mutate(conversation.id)}
      />
    </aside>
  )
}

interface DeleteConversationDialogProps {
  conversation: Conversation | null
  error: string | null
  deleting: boolean
  onCancel: () => void
  onDelete: (conversation: Conversation) => void
}

function DeleteConversationDialog({
  conversation,
  error,
  deleting,
  onCancel,
  onDelete,
}: DeleteConversationDialogProps) {
  return (
    <AlertDialog
      open={conversation !== null}
      onOpenChange={(open) => {
        if (!open) onCancel()
      }}
    >
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>Delete this conversation?</AlertDialogTitle>
          <AlertDialogDescription>
            {conversation ? `"${titleOf(conversation)}" and every message in it go. ` : null}
            This cannot be undone. Audit rows are kept: they are a trade record and they outlive the
            conversation the trade was typed into.
            {conversation?.engine_kind
              ? " The engine keeps its own copy of this chat, in its program's folder on the machine running OpenAlgo."
              : null}
          </AlertDialogDescription>
        </AlertDialogHeader>
        {error && (
          // Inside the dialog, not only under it. This is a modal with a
          // full-screen overlay, so the sidebar's own error line is covered
          // while it is open and a refused delete would read as the Delete
          // button having done nothing at all.
          <p className="flex items-start gap-1.5 text-sm leading-relaxed text-loss">
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden />
            <span>{error}</span>
          </p>
        )}
        <AlertDialogFooter>
          <AlertDialogCancel disabled={deleting}>Cancel</AlertDialogCancel>
          <AlertDialogAction
            className={buttonVariants({ variant: 'destructive' })}
            onClick={(event) => {
              // The dialog closes itself on action; the row is only gone once
              // the server says so, so the close is driven by the mutation.
              event.preventDefault()
              if (conversation) onDelete(conversation)
            }}
            disabled={deleting}
          >
            {deleting ? 'Deleting' : 'Delete'}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  )
}

/** A control that shows on hover, and always on keyboard focus and on touch. */
const ON_HOVER =
  'opacity-0 group-hover:opacity-100 focus-visible:opacity-100 [@media(hover:none)]:opacity-100'

interface BotSectionProps {
  section: Section
  open: boolean
  onToggle: (id: number | null) => void
  surface: AgentSurface | readonly AgentSurface[]
  activeId: number | null
  openingId: number | null
  busy: boolean
  onOpen: (id: number) => void
  onNewChat: (botId: number | null) => void
  onEditBot?: (bot: AnyBot) => void
  onOpenMemory?: (bot: MemoryBot) => void
  onOpenJournal?: (bot: MemoryBot) => void
  onExportBot?: (bot: MemoryBot) => void
  onDeleteBot?: (bot: Bot) => void
  onArchiveBot?: (bot: Bot) => void
  onDelete: (conversation: Conversation) => void
}

/** A bot's mascot in its section, at work while any of its chats is answering. */
function SectionMascot({
  section,
  chats,
}: {
  section: Section
  chats: readonly { running?: boolean }[]
}) {
  return (
    <BotAvatar
      color={section.color}
      faceColor={section.bot.face_color}
      shape={section.bot.shape}
      size={26}
      state={chats.some((chat) => chat.running) ? 'working' : 'idle'}
    />
  )
}

type SectionActionsProps = Pick<
  BotSectionProps,
  | 'section'
  | 'busy'
  | 'onNewChat'
  | 'onEditBot'
  | 'onOpenMemory'
  | 'onOpenJournal'
  | 'onExportBot'
  | 'onDeleteBot'
  | 'onArchiveBot'
> & {
  menuOpen: boolean
  onMenuOpenChange: (open: boolean) => void
}

function SectionActions({
  section,
  busy,
  onNewChat,
  onEditBot,
  onOpenMemory,
  onOpenJournal,
  onExportBot,
  onDeleteBot,
  onArchiveBot,
  menuOpen,
  onMenuOpenChange,
}: SectionActionsProps) {
  const { bot } = section
  const own = isOwnBot(bot) ? bot : null
  const opened = {
    id: section.id,
    name: section.name,
    color: section.color,
    face_color: bot.face_color,
    shape: bot.shape,
  }
  return (
    <>
      <SectionAction
        label={`New chat with ${section.name}`}
        title="New chat"
        disabled={busy}
        onClick={() => onNewChat(section.id)}
      >
        <Plus className="h-3.5 w-3.5" aria-hidden />
      </SectionAction>
      <BotRowMenu
        name={section.name}
        open={menuOpen}
        onOpenChange={onMenuOpenChange}
        className={ON_HOVER}
        busy={busy}
        onEditProfile={onEditBot ? () => onEditBot(bot) : undefined}
        onOpenMemory={onOpenMemory ? () => onOpenMemory(opened) : undefined}
        onOpenJournal={onOpenJournal ? () => onOpenJournal(opened) : undefined}
        onExport={onExportBot ? () => onExportBot(opened) : undefined}
        onArchive={onArchiveBot && own ? () => onArchiveBot(own) : undefined}
        onDelete={onDeleteBot && own ? () => onDeleteBot(own) : undefined}
      />
    </>
  )
}

interface SectionActionProps {
  label: string
  title: string
  disabled?: boolean
  onClick: () => void
  children: ReactNode
}

function SectionAction({ label, title, disabled, onClick, children }: SectionActionProps) {
  return (
    <Button
      type="button"
      variant="ghost"
      size="icon-sm"
      className={cn(
        'size-7 text-text-3 hover:text-foreground max-md:size-11 md:pointer-coarse:size-9',
        ON_HOVER
      )}
      onClick={onClick}
      disabled={disabled}
      aria-label={label}
      title={title}
    >
      {children}
    </Button>
  )
}

type SectionHeaderProps = Omit<SectionActionsProps, 'menuOpen' | 'onMenuOpenChange'> & {
  open: boolean
  listId: string
  fetching: boolean
  chats: readonly { running?: boolean }[]
  onToggle: (id: number | null) => void
}

/** A bot's row: opens its chats, and its "..." menu, which a right-click opens too. */
function SectionHeader({
  section,
  open,
  listId,
  fetching,
  chats,
  onToggle,
  ...actions
}: SectionHeaderProps) {
  const [menuOpen, setMenuOpen] = useState(false)
  const { onOpenMemory, onOpenJournal, onExportBot, onEditBot, onDeleteBot, onArchiveBot } = actions
  const hasMenu =
    Boolean(onOpenMemory || onOpenJournal || onExportBot || onEditBot) ||
    Boolean(isOwnBot(section.bot) && (onDeleteBot || onArchiveBot))
  return (
    <div
      className="group flex items-center gap-0.5 rounded-md pr-1 transition-colors duration-120 hover:bg-raised motion-reduce:transition-none"
      onContextMenu={(event) => {
        if (!hasMenu) return
        event.preventDefault()
        setMenuOpen(true)
      }}
    >
      <button
        type="button"
        onClick={() => onToggle(section.id)}
        aria-expanded={open}
        aria-controls={listId}
        className="flex min-w-0 flex-1 items-center gap-2 rounded-md py-1.5 pl-1.5 text-left focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring pointer-coarse:py-2.5"
      >
        <ChevronRight
          className={cn(
            'h-3 w-3 shrink-0 text-text-3 transition-transform motion-reduce:transition-none',
            open && 'rotate-90'
          )}
          aria-hidden
        />
        <SectionMascot section={section} chats={chats} />
        <span className="truncate text-sm font-medium text-foreground">{section.name}</span>
        {fetching && <Loader2 className="h-3 w-3 shrink-0 animate-spin text-text-3" aria-hidden />}
      </button>
      <SectionActions
        section={section}
        {...actions}
        menuOpen={menuOpen}
        onMenuOpenChange={setMenuOpen}
      />
    </div>
  )
}

function BotSection({
  section,
  open,
  onToggle,
  surface,
  activeId,
  openingId,
  busy,
  onOpen,
  onNewChat,
  onEditBot,
  onOpenMemory,
  onOpenJournal,
  onExportBot,
  onDeleteBot,
  onArchiveBot,
  onDelete,
}: BotSectionProps) {
  const listId = useId()
  const [showAll, setShowAll] = useState(false)
  const params = useMemo<ListConversationsParams>(
    () => ({ surface, bot_id: section.id ?? 'builtin' }),
    [surface, section.id]
  )
  const chats = useQuery({
    queryKey: agentQueryKeys.conversations(params),
    queryFn: () => listConversations(params),
    // The server orders by updated_at descending, so the list arrives newest
    // first and re-sorting here would only be a second opinion about the same
    // column.
    staleTime: 15_000,
    enabled: open,
  })
  const conversations = chats.data ?? NO_CHATS
  const visible = useMemo(() => {
    const all = chats.data ?? NO_CHATS
    if (showAll || all.length <= CHATS_SHOWN) return all
    const first = all.slice(0, CHATS_SHOWN)
    const active = all.find((item) => item.id === activeId)
    return active && !first.includes(active) ? [...first, active] : first
  }, [activeId, chats.data, showAll])

  return (
    <section aria-label={section.name}>
      <SectionHeader
        section={section}
        open={open}
        listId={listId}
        fetching={open && chats.isFetching && !chats.isPending}
        chats={conversations}
        onToggle={onToggle}
        busy={busy}
        onNewChat={onNewChat}
        onEditBot={onEditBot}
        onOpenMemory={onOpenMemory}
        onOpenJournal={onOpenJournal}
        onExportBot={onExportBot}
        onDeleteBot={onDeleteBot}
        onArchiveBot={onArchiveBot}
      />

      {open && (
        <div id={listId} className="pb-1 pl-5">
          {chats.isPending ? (
            <div className="space-y-1.5 pt-1">
              {Array.from({ length: 2 }, (_, index) => (
                <Skeleton key={`row-${index}`} className="h-8 w-full" />
              ))}
            </div>
          ) : chats.isError ? (
            // Inline, and only here: the chat beside works without this list, so
            // a failed history load must not take the page down with it.
            <div className="space-y-1.5 py-1">
              <p className="flex items-start gap-1.5 text-xs leading-relaxed text-loss">
                <AlertCircle className="mt-px h-3.5 w-3.5 shrink-0" aria-hidden />
                <span>{agentErrorMessage(chats.error, 'Could not load these chats')}</span>
              </p>
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="w-full"
                onClick={() => void chats.refetch()}
              >
                Try again
              </Button>
            </div>
          ) : conversations.length === 0 ? (
            <p className="px-2 py-1.5 text-xs text-text-3">No chats yet</p>
          ) : (
            <ul className="space-y-0.5">
              {visible.map((conversation) => (
                <ChatRow
                  key={conversation.id}
                  conversation={conversation}
                  color={section.color}
                  active={conversation.id === activeId}
                  opening={openingId === conversation.id}
                  busy={busy}
                  onOpen={onOpen}
                  onDelete={onDelete}
                />
              ))}
            </ul>
          )}
          {conversations.length > CHATS_SHOWN && (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className="w-full justify-start px-2.5 text-text-3"
              onClick={() => setShowAll((value) => !value)}
            >
              {showAll ? 'Show fewer' : `Show all (${conversations.length})`}
            </Button>
          )}
        </div>
      )}
    </section>
  )
}

interface ChatRowProps {
  conversation: Conversation
  /** The colour of the bot the chat belongs to, for its working dots. */
  color: string | null
  active: boolean
  opening: boolean
  busy: boolean
  onOpen: (id: number) => void
  onDelete: (conversation: Conversation) => void
}

/** While a chat's turn runs: its bot's dots and what the bot is doing, in plain words. */
function RunningLine({
  conversation,
  color,
  active,
}: {
  conversation: Conversation
  color: string | null
  /** The current chat: its pressed ground needs text-2 for the 12 px line to read. */
  active: boolean
}) {
  const step = useChatStep(conversation.id)
  const doing = STEP_WORDS[step ?? 'thinking']
  return (
    <span
      className={cn(
        'flex min-w-0 items-center gap-1.5 text-xs leading-none',
        active ? 'text-text-2' : 'text-text-3'
      )}
      data-testid="chat-row-status"
    >
      <WorkingDots color={color} size={4} />
      <span className="truncate">
        {conversation.queued ? `${doing} · ${conversation.queued} queued` : doing}
      </span>
    </span>
  )
}

function ChatRow({ conversation, color, active, opening, busy, onOpen, onDelete }: ChatRowProps) {
  const label = titleOf(conversation)
  return (
    <li
      className={cn(
        'group relative flex items-center rounded-md transition-colors duration-120 motion-reduce:transition-none',
        // The current chat reads as the rail's current item: pressed ground and an accent rule.
        active ? 'bg-pressed' : 'hover:bg-raised'
      )}
    >
      {active && <span className="absolute inset-y-0 left-0 w-0.5 bg-brand" aria-hidden />}
      <button
        type="button"
        onClick={() => onOpen(conversation.id)}
        disabled={busy}
        aria-current={active ? 'true' : undefined}
        title={`${label}\n${fullStamp(conversation.updated_at)}`}
        className="flex min-w-0 flex-1 flex-col items-start gap-1 rounded-md py-1.5 pr-9 pl-2.5 text-left focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring disabled:cursor-not-allowed disabled:opacity-50 pointer-coarse:py-2.5 max-md:pr-12 md:pointer-coarse:pr-11"
      >
        <span
          className={cn(
            'w-full truncate text-sm leading-tight',
            active ? 'font-medium text-foreground' : 'text-text-2 group-hover:text-foreground'
          )}
        >
          {label}
        </span>
        <span className="flex items-center gap-2">
          {conversation.running ? (
            <RunningLine conversation={conversation} color={color} active={active} />
          ) : (
            // text-3 on the current chat's pressed ground is under 4.5:1 at 12 px.
            <span className={cn('text-xs leading-none', active ? 'text-text-2' : 'text-text-3')}>
              {conversation.queued
                ? `${conversation.queued} queued`
                : formatRelative(conversation.updated_at)}
            </span>
          )}
          <TradingTag conversation={conversation} />
        </span>
      </button>
      <div className="absolute right-1 flex items-center">
        {opening ? (
          <Loader2 className="h-3.5 w-3.5 animate-spin text-text-3" aria-hidden />
        ) : (
          <Button
            type="button"
            variant="ghost"
            size="icon-sm"
            className={cn(
              'size-7 text-text-3 hover:text-loss max-md:size-11 md:pointer-coarse:size-9',
              ON_HOVER
            )}
            onClick={() => onDelete(conversation)}
            disabled={busy}
            aria-label={`Delete ${label}`}
            title="Delete this conversation"
          >
            <Trash2 className="h-3.5 w-3.5" aria-hidden />
          </Button>
        )}
      </div>
    </li>
  )
}
