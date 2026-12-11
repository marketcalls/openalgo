/**
 * A thread on screen kept in step with what the server stored, wherever the
 * trader answered: the Agent chat, the Trading page's panel, the Inbox or a
 * chat app.
 *
 * A request answered somewhere else (an approval in the Inbox, a question in
 * a chat app) leaves its card here waiting, and the turn its answer started
 * runs on the server with nobody following it. When the Inbox says an item of
 * the conversation on screen has settled while its card still waits here, the
 * conversation is read again: the card then shows its answer, and a turn still
 * running is followed.
 */

import { useQuery } from '@tanstack/react-query'
import { useEffect, useEffectEvent, useRef } from 'react'
import { agentQueryKeys, type ConversationDetail, getConversation, getInbox } from '@/api/agent'
import { hydrateMessages } from './hydrate'
import type { AgentMessage, UseAgentStreamResult } from './useAgentStream'

/** The address that opens a conversation of the Trading page's panel. */
export const PANEL_CHAT_PARAM = 'agent_chat'

/** Where a stored conversation is answered: the Trading page for its panel's, the Agent chat otherwise. */
export function conversationPlace(id: number, surface: string | null | undefined): string {
  return surface === 'chart' ? `/trading?${PANEL_CHAT_PARAM}=${id}` : `/agent/c/${id}`
}

/** The panel conversation an address asks the Trading page to open, or null. */
export function readPanelChat(params: URLSearchParams): number | null {
  const id = Number(params.get(PANEL_CHAT_PARAM))
  return Number.isInteger(id) && id > 0 ? id : null
}

/** Whether the thread shows something waiting on the trader: a paused call, or the last answer's questions. */
export function showsWaiting(messages: readonly AgentMessage[]): boolean {
  if (messages.some((message) => message.pending !== null)) return true
  const last = messages[messages.length - 1]
  return last?.role === 'assistant' && last.questions.length > 0
}

/** Put a stored conversation in a `useAgentStream` thread, following its turn if one runs. */
export function showStored(
  stream: Pick<UseAgentStreamResult, 'setConversation' | 'rejoin'>,
  id: number,
  detail: ConversationDetail
): void {
  stream.setConversation(id, hydrateMessages(detail.messages, detail.openRequests))
  if (detail.conversation.running) void stream.rejoin()
}

export interface AnsweredElsewhereOptions {
  conversationId: number | null
  messages: readonly AgentMessage[]
  running: boolean
  /** Put the conversation, as stored now, on screen. */
  reopen: (id: number, detail: ConversationDetail) => void
}

/** Read the conversation on screen again once one of its items settles somewhere else. */
export function useAnsweredElsewhere({
  conversationId,
  messages,
  running,
  reopen,
}: AnsweredElsewhereOptions): void {
  const inbox = useQuery({
    queryKey: agentQueryKeys.inbox(),
    queryFn: getInbox,
    enabled: conversationId !== null,
  })
  const rows = inbox.data?.rows
  const seen = useRef<{ id: number | null; open: ReadonlySet<number> }>({
    id: null,
    open: new Set(),
  })
  const shown = useRef({ id: conversationId, running })
  useEffect(() => {
    shown.current = { id: conversationId, running }
  })

  const settledElsewhere = useEffectEvent((id: number) => {
    if (running || !showsWaiting(messages)) return
    void getConversation(id)
      .then((detail) => {
        if (shown.current.id === id && !shown.current.running) reopen(id, detail)
      })
      .catch(() => undefined)
  })

  useEffect(() => {
    if (!rows || conversationId === null) return
    const open = new Set(
      rows.filter((row) => row.conversation_id === conversationId).map((row) => row.id)
    )
    const before = seen.current
    seen.current = { id: conversationId, open }
    if (before.id !== conversationId) return
    if ([...before.open].some((id) => !open.has(id))) settledElsewhere(conversationId)
  }, [rows, conversationId])
}

/**
 * Open the stored conversation `id` once, as an address asked for it; `opened`
 * is told when it is on screen or could not be read, with the reason.
 */
export function useOpenStored(
  id: number | null,
  reopen: (id: number, detail: ConversationDetail) => void,
  opened: (failure: string | null) => void
): void {
  const open = useEffectEvent((wanted: number) => {
    void getConversation(wanted)
      .then((detail) => {
        reopen(wanted, detail)
        opened(null)
      })
      .catch(() => opened('Could not open that conversation. It may have been deleted.'))
  })
  useEffect(() => {
    if (id !== null) open(id)
  }, [id])
}
