import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import {
  agentErrorMessage,
  agentQueryKeys,
  cancelWatch,
  listWatches,
  type Watch,
} from '@/api/agent'

const NONE: Watch[] = []

const PRICE = new Intl.NumberFormat('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })

/** `24,450.00`, grouped the Indian way. */
export function priceText(value: number): string {
  return PRICE.format(value)
}

/** `NIFTY at or above 24,450.00`. */
export function watchCondition(watch: Watch): string {
  return `${watch.symbol} at or ${watch.condition} ${priceText(watch.level)}`
}

export interface UseWatchesResult {
  items: Watch[]
  error: string | null
  cancel: (item: Watch) => void
}

/** The price watches of the chat on screen, kept current by the `agent_watches` event. */
export function useWatches(conversationId: number | null): UseWatchesResult {
  const queryClient = useQueryClient()
  const [error, setError] = useState<string | null>(null)
  const listing = useQuery({
    queryKey: agentQueryKeys.watches(conversationId ?? 0),
    queryFn: () => listWatches(conversationId ?? 0),
    enabled: conversationId !== null,
  })
  const { mutate } = useMutation({
    mutationFn: (item: Watch) => cancelWatch(item.conversation_id, item.id),
    onMutate: () => setError(null),
    onError: (failure) => setError(agentErrorMessage(failure, 'Could not stop the watch')),
    onSettled: (_result, _failure, item) =>
      queryClient.invalidateQueries({ queryKey: agentQueryKeys.watches(item.conversation_id) }),
  })
  return {
    items: conversationId === null ? NONE : (listing.data ?? NONE),
    error,
    cancel: mutate,
  }
}
