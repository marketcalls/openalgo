import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import {
  agentErrorMessage,
  agentQueryKeys,
  answerInboxItem,
  type BotListing,
  dismissInboxItem,
  getInbox,
  type InboxAnswer,
  type InboxItem,
  type InboxView,
  type StoppedChannel,
} from '@/api/agent'
import { notifyIfHidden } from '@/lib/trading/alertNotify'

const EMPTY: InboxView = { rows: [], count: 0 }

/** The address that opens the Agent page with its Inbox open. */
export const INBOX_PATH = '/agent/inbox'

/** What the Inbox button says to a screen reader: how many items wait. */
export function inboxLabel(count: number): string {
  return count > 0 ? `Inbox, ${count} waiting on you` : 'Inbox'
}

/** The count on the Inbox icon: none at zero, 9+ above nine. */
export function inboxBadge(count: number): string | null {
  if (count <= 0) return null
  return count > 9 ? '9+' : String(count)
}

export interface UseInboxResult {
  view: InboxView
  /** Whether the list has been read at least once. */
  ready: boolean
  /** Why the list could not be read; null when it was. */
  listError: string | null
  retry: () => void
  /** Why the last answer or dismissal failed. */
  error: string | null
  /** The item whose answer or dismissal is on its way. */
  sending: number | null
  /** Answer an item; resolves true once the server took the answer. */
  answer: (item: InboxItem, answer: InboxAnswer) => Promise<boolean>
  dismiss: (item: InboxItem) => Promise<boolean>
}

/** What waits on the trader, kept current by the `agent_inbox` event. */
export function useInbox(): UseInboxResult {
  const queryClient = useQueryClient()
  const [error, setError] = useState<string | null>(null)
  const listing = useQuery({ queryKey: agentQueryKeys.inbox(), queryFn: getInbox })
  const refresh = () => queryClient.invalidateQueries({ queryKey: agentQueryKeys.inbox() })
  const answered = useMutation({
    mutationFn: ({ item, answer }: { item: InboxItem; answer: InboxAnswer }) =>
      answerInboxItem(item.id, answer),
    onMutate: () => setError(null),
    onError: (failure) => setError(agentErrorMessage(failure, 'Could not send the answer')),
    onSettled: refresh,
  })
  const dismissed = useMutation({
    mutationFn: (item: InboxItem) => dismissInboxItem(item.id),
    onMutate: () => setError(null),
    onError: (failure) => setError(agentErrorMessage(failure, 'Could not dismiss it')),
    onSettled: refresh,
  })
  const settle = async (work: () => Promise<unknown>): Promise<boolean> => {
    try {
      await work()
      return true
    } catch {
      return false
    }
  }
  const sending = answered.isPending
    ? (answered.variables?.item.id ?? null)
    : dismissed.isPending
      ? (dismissed.variables?.id ?? null)
      : null
  return {
    view: listing.data ?? EMPTY,
    ready: listing.data !== undefined,
    listError: listing.isError
      ? agentErrorMessage(listing.error, 'Could not read the inbox')
      : null,
    retry: () => void listing.refetch(),
    error,
    sending,
    answer: (item, answer) => settle(() => answered.mutateAsync({ item, answer })),
    dismiss: (item) => settle(() => dismissed.mutateAsync(item)),
  }
}

/** The title of a browser notification for an item, by what it asks. */
const NOTICE_TITLES: Record<InboxItem['kind'], string> = {
  approval: 'A bot waits on your approval',
  question: 'A bot asks you',
  sign_in: 'A run waits on a sign-in',
  failed: 'A routine could not run',
  engine: 'An engine needs you',
  offer: 'Skills are now turned on per bot',
  channel: 'An alert channel stopped',
}

/**
 * Tells the trader of each new item while the tab is hidden, if they allowed
 * notifications. Only items that need them: a routine's results never notify.
 * What the first read of the list finds was there before; only later items notify.
 */
export function useInboxNotices(view: InboxView, ready: boolean): void {
  const seen = useRef<Set<number> | null>(null)
  useEffect(() => {
    if (!ready) return
    const ids = new Set(view.rows.map((item) => item.id))
    if (seen.current !== null) {
      for (const item of view.rows) {
        if (seen.current.has(item.id) || item.origin === 'chat') continue
        notifyIfHidden({
          title: NOTICE_TITLES[item.kind],
          body: item.subject ? `${item.subject}: ${item.text}` : item.text,
          tag: `agent-inbox-${item.id}`,
        })
      }
    }
    seen.current = ids
  }, [view.rows, ready])
}

/** Who an engine's item is from: no bot, but the engines' safety test. */
export const ENGINE_SENDER = 'Engine safety test'

const CHANNEL_SENDERS: Record<StoppedChannel, string> = { whatsapp: 'WhatsApp' }

/** The name of the bot an item came from; the built-in bot's for none. */
export function senderOf(item: InboxItem, bots: BotListing): string {
  if (item.origin === 'engine') return ENGINE_SENDER
  if (item.origin === 'channel' && item.card.channel) return CHANNEL_SENDERS[item.card.channel]
  if (item.bot_id === null) return bots.builtin.name
  return bots.bots.find((bot) => bot.id === item.bot_id)?.name ?? 'A bot'
}

/** The item to open after one is answered: the one after it, else the one before, else none. */
export function nextAfter(rows: readonly InboxItem[], answered: number): InboxItem | null {
  const at = rows.findIndex((item) => item.id === answered)
  const rest = rows.filter((item) => item.id !== answered)
  if (rest.length === 0) return null
  return rest[Math.min(Math.max(at, 0), rest.length - 1)]
}
