/**
 * The questions and answers in past chats that hold what the sidebar's search
 * box asks for, newest first.
 *
 * Each row names its chat, who wrote the message and when, and shows the
 * line around the match with the match marked. Choosing one opens that chat
 * on that message.
 */

import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { AlertCircle, Loader2 } from 'lucide-react'
import { useEffect, useState } from 'react'
import {
  type AgentSurface,
  agentErrorMessage,
  agentQueryKeys,
  type MessageHit,
  SEARCH_MIN_CHARS,
  searchMessages,
} from '@/api/agent'
import { formatRelative } from '@/lib/agent/relativeTime'
import { cn } from '@/lib/utils'

/** How long typing must pause before the search runs, in ms. */
export const SEARCH_DEBOUNCE_MS = 250

/** How many hits one search shows; a full page says more may match. */
export const SEARCH_SHOWN = 40

/** `query` once typing has paused; empty until it first has, so a search starts after the pause too. */
function useSettledQuery(query: string): string {
  const [settled, setSettled] = useState('')
  useEffect(() => {
    const timer = setTimeout(() => setSettled(query), SEARCH_DEBOUNCE_MS)
    return () => clearTimeout(timer)
  }, [query])
  return settled
}

/** Whether the sidebar shows search results rather than its bots for `query`. */
export function isSearching(query: string): boolean {
  return query.trim().length >= SEARCH_MIN_CHARS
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
