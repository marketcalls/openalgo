import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import {
  agentErrorMessage,
  agentQueryKeys,
  type CheckBack,
  cancelCheckBack,
  listCheckBacks,
} from '@/api/agent'

const WHEN = new Intl.DateTimeFormat('en-IN', {
  timeZone: 'Asia/Kolkata',
  weekday: 'short',
  day: 'numeric',
  month: 'short',
  hour: '2-digit',
  minute: '2-digit',
  hourCycle: 'h23',
})

const OPENING = '[Check back] '

/** `Mon 7 Dec, 10:30 IST` for a stored UTC time. */
export function checkBackTime(iso: string): string {
  const parts = Object.fromEntries(
    WHEN.formatToParts(new Date(iso)).map((part) => [part.type, part.value])
  )
  return `${parts.weekday} ${parts.day} ${parts.month}, ${parts.hour}:${parts.minute} IST`
}

/** A check-back's opening message as the thread shows it, without the marker the model reads. */
export function checkBackLine(content: string): string {
  return content.startsWith(OPENING) ? content.slice(OPENING.length) : content
}

const NONE: CheckBack[] = []

export interface UseCheckBacksResult {
  items: CheckBack[]
  error: string | null
  cancel: (item: CheckBack) => void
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
  const { mutate } = useMutation({
    mutationFn: (item: CheckBack) => cancelCheckBack(item.conversation_id, item.id),
    onMutate: () => setError(null),
    onError: (failure) => setError(agentErrorMessage(failure, 'Could not cancel the check-back')),
    onSettled: (_result, _failure, item) =>
      queryClient.invalidateQueries({ queryKey: agentQueryKeys.checkBacks(item.conversation_id) }),
  })
  return {
    items: conversationId === null ? NONE : (listing.data ?? NONE),
    error,
    cancel: mutate,
  }
}
