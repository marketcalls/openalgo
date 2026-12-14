/**
 * The sidebar's search box, and in place of the list under it while it holds
 * a search, the questions and answers in past chats that contain it, newest
 * first.
 *
 * Each row names its chat, who wrote the message and when, and shows the
 * line around the match with the match marked. Choosing one clears the search
 * and opens that chat on that message.
 */

import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { AlertCircle, Loader2, Search, X } from 'lucide-react'
import { type ReactNode, useCallback, useEffect, useState } from 'react'
import {
  type AgentSurface,
  agentErrorMessage,
  type BotListing,
  agentQueryKeys,
  type MessageHit,
  SEARCH_MIN_CHARS,
  searchMessages,
} from '@/api/agent'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { formatRelative } from '@/lib/agent/relativeTime'
import { cn } from '@/lib/utils'

/** How long typing must pause before the search runs, in ms. */
const SEARCH_DEBOUNCE_MS = 250

/** How many hits one search shows; a full page says more may match. */
const SEARCH_SHOWN = 40

/** `query` once typing has paused; empty until it first has, so a search starts after the pause too. */
function useSettledQuery(query: string): string {
  const [settled, setSettled] = useState('')
  useEffect(() => {
    const timer = setTimeout(() => setSettled(query), SEARCH_DEBOUNCE_MS)
    return () => clearTimeout(timer)
  }, [query])
  return settled
}

function isSearching(query: string): boolean {
  return query.trim().length >= SEARCH_MIN_CHARS
}

interface ChatSearchProps {
  surface: AgentSurface | readonly AgentSurface[]
  /** For the name of the bot that wrote an answer. */
  bots: BotListing
  /** The conversation on screen, whose messages are scrolled to rather than opened again. */
  activeId: number | null
  busy: boolean
  /** Open a stored conversation far enough back to show `messageId`. */
  onOpenChat: (id: number, messageId: number) => void
  onFocusMessage?: (messageId: number) => void
  /** What the list shows while the box holds no search. */
  children: ReactNode
}

export function ChatSearch({
  surface,
  bots,
  activeId,
  busy,
  onOpenChat,
  onFocusMessage,
  children,
}: ChatSearchProps) {
  const [query, setQuery] = useState('')
  const botName = useCallback(
    (botId: number | null) =>
      (botId === null ? null : bots.bots.find((bot) => bot.id === botId)?.name) ??
      bots.builtin.name,
    [bots]
  )
  const open = useCallback(
    (hit: MessageHit) => {
      setQuery('')
      if (hit.conversation_id === activeId) onFocusMessage?.(hit.message_id)
      else onOpenChat(hit.conversation_id, hit.message_id)
    },
    [activeId, onFocusMessage, onOpenChat]
  )
  return (
    <>
      <SearchBox value={query} onChange={setQuery} />
      <div className="min-h-0 flex-1 space-y-1 overflow-y-auto px-2 pb-2">
        {isSearching(query) ? (
          <MessageSearchResults
            query={query}
            surface={surface}
            botName={botName}
            busy={busy}
            onOpen={open}
          />
        ) : (
          children
        )}
      </div>
    </>
  )
}

function SearchBox({ value, onChange }: { value: string; onChange: (next: string) => void }) {
  return (
    <div className="relative mx-2 mb-1.5 shrink-0">
      <Search
        className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground"
        aria-hidden
      />
      <Input
        type="search"
        value={value}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === 'Escape' && value) {
            event.preventDefault()
            onChange('')
          }
        }}
        placeholder="Search chats"
        aria-label="Search chats"
        className="h-8 px-8 [&::-webkit-search-cancel-button]:hidden"
      />
      {value && (
        <Button
          type="button"
          variant="ghost"
          size="icon-sm"
          className="absolute top-1/2 right-0.5 size-7 -translate-y-1/2 text-muted-foreground"
          onClick={() => onChange('')}
          aria-label="Clear the search"
          title="Clear"
        >
          <X className="h-3.5 w-3.5" aria-hidden />
        </Button>
      )}
    </div>
  )
}

interface MessageSearchResultsProps {
  query: string
  surface: AgentSurface | readonly AgentSurface[]
  /** The name to show for a bot's answer; null is the built-in bot. */
  botName: (botId: number | null) => string
  busy: boolean
  onOpen: (hit: MessageHit) => void
}

export function MessageSearchResults({
  query,
  surface,
  botName,
  busy,
  onOpen,
}: MessageSearchResultsProps) {
  const settled = useSettledQuery(query.trim())
  const params = { q: settled, surface, limit: SEARCH_SHOWN }
  const results = useQuery({
    queryKey: agentQueryKeys.search(params),
    queryFn: ({ signal }) => searchMessages(params, signal),
    enabled: isSearching(settled),
    placeholderData: keepPreviousData,
    staleTime: 10_000,
  })
  const hits = results.data ?? []

  if (results.isError) {
    return (
      <p className="flex items-start gap-1.5 px-2 py-1 text-[11px] leading-relaxed text-destructive">
        <AlertCircle className="mt-px h-3.5 w-3.5 shrink-0" aria-hidden />
        <span>{agentErrorMessage(results.error, 'Could not search your chats')}</span>
      </p>
    )
  }
  if (results.isPending || !isSearching(settled)) {
    return (
      <p className="flex items-center gap-1.5 px-2 py-1 text-[11px] text-muted-foreground">
        <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden />
        Searching
      </p>
    )
  }
  return (
    <section aria-label="Messages found">
      <p className="px-2 pt-1 pb-0.5 text-[11px] text-muted-foreground" aria-live="polite">
        {hits.length === 0
          ? `No messages contain "${settled}"`
          : `Messages, ${hits.length}${hits.length === SEARCH_SHOWN ? ' or more' : ''}`}
      </p>
      <ul className="space-y-0.5">
        {hits.map((hit) => (
          <li key={hit.message_id}>
            <HitRow hit={hit} author={author(hit, botName)} busy={busy} onOpen={onOpen} />
          </li>
        ))}
      </ul>
    </section>
  )
}

function author(hit: MessageHit, botName: (botId: number | null) => string): string {
  return hit.role === 'user' ? 'You' : botName(hit.bot_id)
}

interface HitRowProps {
  hit: MessageHit
  author: string
  busy: boolean
  onOpen: (hit: MessageHit) => void
}

function HitRow({ hit, author, busy, onOpen }: HitRowProps) {
  const title = hit.title?.trim() || 'Untitled conversation'
  const before = hit.snippet.slice(0, hit.match_start)
  const match = hit.snippet.slice(hit.match_start, hit.match_start + hit.match_length)
  const after = hit.snippet.slice(hit.match_start + hit.match_length)
  return (
    <button
      type="button"
      onClick={() => onOpen(hit)}
      disabled={busy}
      className="flex w-full flex-col items-start gap-0.5 rounded-lg px-2.5 py-1.5 text-left transition-colors hover:bg-muted/60 disabled:cursor-not-allowed disabled:opacity-50"
    >
      <span className="flex w-full min-w-0 items-baseline gap-1.5 text-[11px] leading-tight text-muted-foreground">
        <span className="truncate font-medium text-foreground/90">{title}</span>
        <span className="shrink-0">{formatRelative(hit.created_at)}</span>
      </span>
      <span
        className={cn(
          'line-clamp-2 w-full text-xs leading-snug break-words',
          hit.role === 'user' ? 'text-foreground' : 'text-muted-foreground'
        )}
      >
        <span className="font-medium">{author}: </span>
        {before}
        {match && <mark className="rounded-sm bg-primary/20 px-0.5 text-foreground">{match}</mark>}
        {after}
      </span>
    </button>
  )
}
