/**
 * The questions a trader leaves while a chat answers.
 *
 * They wait on the server, which sends the oldest as the chat's next turn when
 * the answer ends, whether or not this page is still open. What this hook adds
 * is the page's side: the list, adding and removing, and moving the thread on
 * to the turn the server sent, by reopening the chat once
 * {@link showsNextTurn} says that turn is there.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useRef, useState } from 'react'
import {
  agentErrorMessage,
  agentQueryKeys,
  type ConversationDetail,
  deleteQueued,
  getConversation,
  listQueued,
  type QueuedMessage,
  type QueueMessagePayload,
  queueMessage,
} from '@/api/agent'
import { newestShownQuestion, showsNextTurn } from './nextTurn'
import type { AgentMessage, AgentTurnOptions } from './useAgentStream'

/** How many times, and how often in ms, the chat is read for the turn the server sent. */
const NEXT_TURN_READS = 40
const NEXT_TURN_READ_MS = 500

const NOTHING_WAITING: QueuedMessage[] = []

function pause(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

export interface UseChatQueueOptions {
  conversationId: number | null
  /** Whether the chat on screen is answering. */
  running: boolean
  messages: readonly AgentMessage[]
  /** The switches a waiting question carries, read when it is left. */
  turnOptions: () => Omit<QueueMessagePayload, 'message'>
  /** Put the stored chat on screen, following its answer if one runs. */
  reopen: (id: number, detail: ConversationDetail) => void
  send: (text: string, turn?: AgentTurnOptions) => Promise<void>
  stop: () => Promise<void>
}

export interface UseChatQueueResult {
  items: QueuedMessage[]
  error: string | null
  /** Leave a question for when the answer ends. */
  queue: (text: string) => void
  remove: (item: QueuedMessage) => void
  /** Send the first question now: stop the answer, or send it if nothing runs. */
  sendNow: (item: QueuedMessage) => void
}

export function useChatQueue({
  conversationId,
  running,
  messages,
  turnOptions,
  reopen,
  send,
  stop,
}: UseChatQueueOptions): UseChatQueueResult {
  const queryClient = useQueryClient()
  const [error, setError] = useState<string | null>(null)

  const listing = useQuery({
    queryKey: agentQueryKeys.queue(conversationId ?? 0),
    queryFn: () => listQueued(conversationId ?? 0),
    enabled: conversationId !== null,
  })
  const items = conversationId === null ? NOTHING_WAITING : (listing.data ?? NOTHING_WAITING)

  // Read when a turn ends rather than captured when it started, so a question
  // left mid-answer counts.
  const latest = useRef({ conversationId, items, messages, reopen })
  useEffect(() => {
    latest.current = { conversationId, items, messages, reopen }
  })

  const refresh = useCallback(
    (id: number) => queryClient.invalidateQueries({ queryKey: agentQueryKeys.queue(id) }),
    [queryClient]
  )

  const followNext = useCallback(
    async (id: number, shownUpTo: number) => {
      for (let read = 0; read < NEXT_TURN_READS; read += 1) {
        if (read > 0) await pause(NEXT_TURN_READ_MS)
        if (latest.current.conversationId !== id) return
        const detail = await getConversation(id).catch(() => null)
        if (latest.current.conversationId !== id) return
        if (
          detail &&
          showsNextTurn(detail.messages, Boolean(detail.conversation.running), shownUpTo)
        ) {
          latest.current.reopen(id, detail)
          break
        }
      }
      void refresh(id)
    },
    [refresh]
  )

  // A turn ending with questions waiting is when the server sends the next.
  // Switching chats also ends the turn on screen; that one is not followed.
  const answeringIn = useRef<number | null>(null)
  useEffect(() => {
    if (running) {
      answeringIn.current = conversationId
      return
    }
    const id = answeringIn.current
    answeringIn.current = null
    if (id === null || id !== latest.current.conversationId) return
    if (latest.current.items.length === 0) return
    void followNext(id, newestShownQuestion(latest.current.messages))
  }, [running, conversationId, followNext])

  const add = useMutation({
    mutationFn: ({ id, payload }: { id: number; payload: QueueMessagePayload }) =>
      queueMessage(id, payload),
    onSuccess: (result, { id }) => {
      setError(null)
      queryClient.setQueryData<QueuedMessage[]>(agentQueryKeys.queue(id), (prev) => [
        ...(prev ?? []),
        result.data,
      ])
      // The answer had ended as it arrived, so the server sent it at once.
      if (result.started) void followNext(id, newestShownQuestion(latest.current.messages))
    },
    onError: (cause) => setError(agentErrorMessage(cause, 'Could not keep that message')),
  })

  const drop = useMutation({
    mutationFn: ({ id, item }: { id: number; item: QueuedMessage }) => deleteQueued(id, item.id),
    onSuccess: (left, { id }) => {
      setError(null)
      queryClient.setQueryData(agentQueryKeys.queue(id), left)
    },
    onError: (_cause, { id }) => void refresh(id),
  })

  const queue = useCallback(
    (text: string) => {
      if (conversationId === null) return
      add.mutate({ id: conversationId, payload: { ...turnOptions(), message: text } })
    },
    [add, conversationId, turnOptions]
  )

  const remove = useCallback(
    (item: QueuedMessage) => {
      if (conversationId !== null) drop.mutate({ id: conversationId, item })
    },
    [conversationId, drop]
  )

  const sendNow = useCallback(
    (item: QueuedMessage) => {
      if (conversationId === null) return
      if (running) {
        void stop()
        return
      }
      drop.mutate(
        { id: conversationId, item },
        { onSuccess: () => void send(item.content) }
      )
    },
    [conversationId, drop, running, send, stop]
  )

  return { items, error, queue, remove, sendNow }
}
