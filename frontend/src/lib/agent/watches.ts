import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import {
  agentErrorMessage,
  agentQueryKeys,
  cancelWatch,
  changeWatchSendTo,
  listWatches,
  type ReportChannel,
  type Watch,
} from '@/api/agent'
import { toggledChannel } from '@/lib/agent/alsoSend'
import { istTime } from '@/lib/agent/istTime'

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

/** The words before a watch's note in the strip, for each kind and whether it ended unmet. */
export function watchLead(watch: Watch, botName: string): string {
  if (watch.status === 'paused') {
    const what = watch.orderid === null ? watchCondition(watch) : `order ${watch.orderid}`
    return `Paused, not checked until resumed on the Automations page: ${what}: `
  }
  const ended = watch.status === 'expired'
  if (watch.orderid !== null) {
    return ended
      ? `Order ${watch.orderid} was still open at ${istTime(watch.expires_at)}: `
      : `${botName} watches order ${watch.orderid} (${watch.symbol}): `
  }
  if (ended) {
    return `${watch.symbol} never got to ${priceText(watch.level)} by ${istTime(watch.expires_at)}: `
  }
  const seen = watch.last_price === null ? '' : `, last ${priceText(watch.last_price)}`
  return `${botName} watches for ${watchCondition(watch)}${seen}: `
}

export interface UseWatchesResult {
  items: Watch[]
  error: string | null
  cancel: (item: Watch) => void
  /** Tick or untick one channel its answer also goes to, on top of the changes still on their way. */
  sendTo: (item: Watch, channel: ReportChannel, on: boolean) => void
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
  const reread = (item: Watch) =>
    queryClient.invalidateQueries({ queryKey: agentQueryKeys.watches(item.conversation_id) })
  const { mutate } = useMutation({
    mutationFn: (item: Watch) => cancelWatch(item.conversation_id, item.id),
    onMutate: () => setError(null),
    onError: (failure) => setError(agentErrorMessage(failure, 'Could not stop the watch')),
    onSettled: (_result, _failure, item) => reread(item),
  })
  const changing = useMutation({
    scope: { id: `watch-send-to-${conversationId ?? 0}` },
    mutationFn: ({ item, sendTo }: { item: Watch; sendTo: ReportChannel[] }) =>
      changeWatchSendTo(item.conversation_id, item.id, sendTo),
    onMutate: async ({ item, sendTo }) => {
      setError(null)
      const key = agentQueryKeys.watches(item.conversation_id)
      await queryClient.cancelQueries({ queryKey: key })
      queryClient.setQueryData<Watch[]>(key, (rows) =>
        rows?.map((row) => (row.id === item.id ? { ...row, send_to: sendTo } : row))
      )
    },
    onError: (failure) =>
      setError(agentErrorMessage(failure, 'Could not change where its answer also goes')),
    onSettled: (_result, _failure, { item }) => reread(item),
  })
  const sendTo = (item: Watch, channel: ReportChannel, on: boolean) => {
    const shown = queryClient
      .getQueryData<Watch[]>(agentQueryKeys.watches(item.conversation_id))
      ?.find((row) => row.id === item.id)
    changing.mutate({ item, sendTo: toggledChannel((shown ?? item).send_to, channel, on) })
  }
  return {
    items: conversationId === null ? NONE : (listing.data ?? NONE),
    error,
    cancel: mutate,
    sendTo,
  }
}
