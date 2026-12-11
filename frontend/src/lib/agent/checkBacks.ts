import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import {
  agentErrorMessage,
  agentQueryKeys,
  type CheckBack,
  cancelCheckBack,
  changeCheckBackSendTo,
  listCheckBacks,
  type ReportChannel,
} from '@/api/agent'

const NONE: CheckBack[] = []

export interface UseCheckBacksResult {
  items: CheckBack[]
  error: string | null
  cancel: (item: CheckBack) => void
  sendTo: (item: CheckBack, sendTo: ReportChannel[]) => void
}

/** The check-backs of the chat on screen, kept current by the `agent_check_backs` event. */
export function useCheckBacks(conversationId: number | null): UseCheckBacksResult {
  const queryClient = useQueryClient()
  const [error, setError] = useState<string | null>(null)
  const listing = useQuery({
    queryKey: agentQueryKeys.checkBacks(conversationId ?? 0),
    queryFn: () => listCheckBacks(conversationId ?? 0),
    enabled: conversationId !== null,
  })
  const reread = (item: CheckBack) =>
    queryClient.invalidateQueries({ queryKey: agentQueryKeys.checkBacks(item.conversation_id) })
  const { mutate } = useMutation({
    mutationFn: (item: CheckBack) => cancelCheckBack(item.conversation_id, item.id),
    onMutate: () => setError(null),
    onError: (failure) => setError(agentErrorMessage(failure, 'Could not cancel the check-back')),
    onSettled: (_result, _failure, item) => reread(item),
  })
  const changing = useMutation({
    mutationFn: ({ item, sendTo }: { item: CheckBack; sendTo: ReportChannel[] }) =>
      changeCheckBackSendTo(item.conversation_id, item.id, sendTo),
    onMutate: () => setError(null),
    onError: (failure) =>
      setError(agentErrorMessage(failure, 'Could not change where its answer also goes')),
    onSettled: (_result, _failure, { item }) => reread(item),
  })
  return {
    items: conversationId === null ? NONE : (listing.data ?? NONE),
    error,
    cancel: mutate,
    sendTo: (item, sendTo) => changing.mutate({ item, sendTo }),
  }
}
