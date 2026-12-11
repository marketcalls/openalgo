/**
 * The questions a trader leaves while a chat answers, and the turns the server
 * starts in the chat on screen.
 *
 * They wait on the server, which sends the oldest as the chat's next turn when
 * the answer ends, whether or not this page is still open. What this hook adds
 * is the page's side: the list, adding and removing, and moving the thread on
 * to the turn the server sent, by reopening the chat once
 * {@link showsNextTurn} says that turn is there. A turn the server starts on
 * its own, as a check-back does, is followed the same way when the
 * `agent_conversations` event says it started. A routine's report the server
 * writes into the chat on screen is read in once that event says so, after the
 * answer on screen ends when one runs.
 *
 * A chat on an engine can also take a question into the answer running now,
 * as the engine's own terminal does: Enter sends it in when nothing else is
 * waiting, and Send now does for the first. One the engine cannot take stays
 * waiting.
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
  steerQueued,
} from '@/api/agent'
import { useSocketContext } from '@/components/socket/SocketProvider'
import { newestShownQuestion, showsNextTurn } from './nextTurn'
import { AGENT_EVENTS, type ConversationsEvent } from './pageEvents'
import type { AgentMessage, AgentTurnOptions } from './useAgentStream'

/** How many times, and how often in ms, the chat is read for the turn the server sent. */
const NEXT_TURN_READS = 40
const NEXT_TURN_READ_MS = 500

const NOTHING_WAITING: QueuedMessage[] = []

export const NOT_TAKEN_NOW = 'This answer cannot take a message now. It sends when the answer ends.'

function pause(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

export interface UseChatQueueOptions {
  conversationId: number | null
  /** Whether the chat on screen is answering. */
  running: boolean
  messages: readonly AgentMessage[]
  /** Put the stored chat on screen, following its answer if one runs. */
  reopen: (id: number, detail: ConversationDetail) => void
  send: (text: string, turn?: AgentTurnOptions) => Promise<void>
  stop: () => Promise<void>
  /** The chat runs on an engine, which can take a question mid-answer. */
  steers: boolean
}

export interface UseChatQueueResult {
  items: QueuedMessage[]
  error: string | null
  /** Leave a question for when the answer ends, with the switches it runs with. */
  queue: (text: string, options: Omit<QueueMessagePayload, 'message'>) => void
  remove: (item: QueuedMessage) => void
  /**
   * Send the first question now: into the answer on an engine, else by
   * stopping the answer, or as the next turn when nothing runs.
   */
  sendNow: (item: QueuedMessage) => void
}

export function useChatQueue({
  conversationId,
  running,
  messages,
  reopen,
  send,
  stop,
  steers,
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
  const latest = useRef({ conversationId, items, messages, reopen, running, steers })
  useEffect(() => {
    latest.current = { conversationId, items, messages, reopen, running, steers }
  })

  const refresh = useCallback(
    (id: number) => queryClient.invalidateQueries({ queryKey: agentQueryKeys.queue(id) }),
    [queryClient]
  )

  // One follow at a time: the queue's next turn also raises the started event.
  const following = useRef(false)
  const followNext = useCallback(
    async (id: number, shownUpTo: number) => {
      if (following.current) return
      following.current = true
      try {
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
      } finally {
        following.current = false
      }
      void refresh(id)
    },
    [refresh]
  )

  const readWritten = useCallback(async (id: number) => {
    const detail = await getConversation(id).catch(() => null)
    const now = latest.current
    if (detail && now.conversationId === id && !now.running) now.reopen(id, detail)
  }, [])

  const reportWaitsIn = useRef<number | null>(null)

  const { socket } = useSocketContext()
  useEffect(() => {
    if (!socket) return
    const changed = (payload?: ConversationsEvent) => {
      const now = latest.current
      if (now.conversationId === null || payload?.conversation_id !== now.conversationId) return
      if (payload.written === 'report') {
        if (now.running) reportWaitsIn.current = now.conversationId
        else void readWritten(now.conversationId)
        return
      }
      if (payload.running !== true || now.running) return
      void followNext(now.conversationId, newestShownQuestion(now.messages))
    }
    socket.on(AGENT_EVENTS.conversations, changed)
    return () => {
      socket.off(AGENT_EVENTS.conversations, changed)
    }
  }, [socket, followNext, readWritten])

  // A turn ending with questions waiting is when the server sends the next.
  // Switching chats also ends the turn on screen; that one is not followed.
  const answeringIn = useRef<number | null>(null)
  useEffect(() => {
    if (running) {
      answeringIn.current = conversationId
      return
    }
    const id = answeringIn.current
    const report = reportWaitsIn.current
    answeringIn.current = null
    reportWaitsIn.current = null
    if (id === null || id !== latest.current.conversationId) return
    if (latest.current.items.length > 0) {
      void followNext(id, newestShownQuestion(latest.current.messages))
    } else if (report === id) {
      void readWritten(id)
    }
  }, [running, conversationId, followNext, readWritten])

  const { mutate: steerItem } = useMutation({
    mutationFn: ({ id, item }: { id: number; item: QueuedMessage; asked: boolean }) =>
      steerQueued(id, item.id),
    onSuccess: (result, { id, asked }) => {
      queryClient.setQueryData(agentQueryKeys.queue(id), result.data)
      if (result.started) void followNext(id, newestShownQuestion(latest.current.messages))
      setError(result.steered || result.started || !asked ? null : NOT_TAKEN_NOW)
    },
    onError: (cause, { id }) => {
      setError(agentErrorMessage(cause, 'Could not send that message'))
      void refresh(id)
    },
  })

  const { mutate: addQueued } = useMutation({
    mutationFn: ({ id, payload }: { id: number; payload: QueueMessagePayload; steer: boolean }) =>
      queueMessage(id, payload),
    onSuccess: (result, { id, steer }) => {
      setError(null)
      queryClient.setQueryData<QueuedMessage[]>(agentQueryKeys.queue(id), (prev) => [
        ...(prev ?? []),
        result.data,
      ])
      // The answer had ended as it arrived, so the server sent it at once.
      if (result.started) void followNext(id, newestShownQuestion(latest.current.messages))
      else if (steer && latest.current.running) steerItem({ id, item: result.data, asked: false })
    },
    onError: (cause) => setError(agentErrorMessage(cause, 'Could not keep that message')),
  })

  const { mutate: dropQueued } = useMutation({
    mutationFn: ({ id, item }: { id: number; item: QueuedMessage }) => deleteQueued(id, item.id),
    onSuccess: (left, { id }) => {
      setError(null)
      queryClient.setQueryData(agentQueryKeys.queue(id), left)
    },
    onError: (_cause, { id }) => void refresh(id),
  })

  const queue = useCallback(
    (text: string, options: Omit<QueueMessagePayload, 'message'>) => {
      if (conversationId === null) return
      const { steers: canSteer, items: waiting } = latest.current
      addQueued({
        id: conversationId,
        payload: { ...options, message: text },
        steer: canSteer && waiting.length === 0,
      })
    },
    [addQueued, conversationId]
  )

  const remove = useCallback(
    (item: QueuedMessage) => {
      if (conversationId !== null) dropQueued({ id: conversationId, item })
    },
    [conversationId, dropQueued]
  )

  const sendNow = useCallback(
    (item: QueuedMessage) => {
      if (conversationId === null) return
      if (running && steers) steerItem({ id: conversationId, item, asked: true })
      else if (running) void stop()
      else dropQueued({ id: conversationId, item }, { onSuccess: () => void send(item.content) })
    },
    [conversationId, dropQueued, running, send, steerItem, steers, stop]
  )

  return { items, error, queue, remove, sendNow }
}
