import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import {
  agentErrorMessage,
  agentQueryKeys,
  type BotListing,
  clearInboxLine,
  getInbox,
  type InboxLine,
  type InboxReadTarget,
  type InboxView,
  markInboxRead,
} from '@/api/agent'

const EMPTY: InboxView = { rows: [], unread: 0 }

export interface UseInboxResult {
  view: InboxView
  error: string | null
  markRead: (target: InboxReadTarget) => void
  clear: (line: InboxLine) => void
}

/** The trader's inbox, kept current by the `agent_inbox` event. */
export function useInbox(): UseInboxResult {
  const queryClient = useQueryClient()
  const [error, setError] = useState<string | null>(null)
  const listing = useQuery({ queryKey: agentQueryKeys.inbox(), queryFn: getInbox })
  const refresh = () => queryClient.invalidateQueries({ queryKey: agentQueryKeys.inbox() })
  const read = useMutation({
    mutationFn: markInboxRead,
    onError: (failure) => setError(agentErrorMessage(failure, 'Could not mark the inbox read')),
    onSettled: refresh,
  })
  const cleared = useMutation({
    mutationFn: (line: InboxLine) => clearInboxLine(line.id),
    onMutate: () => setError(null),
    onError: (failure) => setError(agentErrorMessage(failure, 'Could not clear the line')),
    onSettled: refresh,
  })
  return {
    view: listing.data ?? EMPTY,
    error:
      error ??
      (listing.isError ? agentErrorMessage(listing.error, 'Could not read the inbox') : null),
    markRead: read.mutate,
    clear: cleared.mutate,
  }
}

/** Marks read the lines of the chat on screen, so a line the trader is looking at never counts. */
export function useReadOpenChat(conversationId: number | null): void {
  const { view, markRead } = useInbox()
  const unread =
    conversationId !== null &&
    view.rows.some((line) => line.conversation_id === conversationId && line.read_at === null)
  useEffect(() => {
    if (unread && conversationId !== null) markRead({ conversation_id: conversationId })
  }, [unread, conversationId, markRead])
}

/** The name of the bot a line came from; the built-in bot's for none. */
export function senderOf(line: InboxLine, bots: BotListing): string {
  if (line.bot_id === null) return bots.builtin.name
  return bots.bots.find((bot) => bot.id === line.bot_id)?.name ?? 'A bot'
}
