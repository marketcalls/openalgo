/**
 * Telling when the server has sent a chat's waiting question.
 *
 * When an answer ends with questions waiting, the server sends the oldest as
 * the chat's next turn. The page cannot tell from its own stream ending
 * whether that turn has started yet (Stop ends the stream before the server
 * has wound the answer down), so it reads the stored conversation until it
 * shows a question newer than the ones on screen with that question's answer
 * running or stored.
 */

import type { ChatMessage } from '@/api/agent'
import type { AgentMessage } from './useAgentStream'

const STORED_ID = /^stored-(\d+)$/

/** The row a message on screen is stored as; 0 for one the server has not stored. */
export function storedRow(messageId: string): number {
  const match = STORED_ID.exec(messageId)
  return match ? Number(match[1]) : 0
}

/** The newest stored question on screen, by row id; 0 when there is none. */
export function newestShownQuestion(messages: readonly AgentMessage[]): number {
  let newest = 0
  for (const message of messages) {
    if (message.role === 'user') newest = Math.max(newest, storedRow(message.id))
  }
  return newest
}

/**
 * Whether a stored conversation shows the turn after `shownUpTo`.
 *
 * A newer question with neither a running answer nor a stored one is a turn
 * the server has stored but not started: reading again shortly finds it
 * running.
 *
 * @param messages - The stored rows, oldest first.
 * @param running - The detail's `running`.
 * @param shownUpTo - {@link newestShownQuestion} of the thread on screen.
 */
export function showsNextTurn(
  messages: readonly ChatMessage[],
  running: boolean,
  shownUpTo: number
): boolean {
  let newest = 0
  for (const message of messages) {
    if (message.role === 'user') newest = Math.max(newest, message.id)
  }
  if (newest <= shownUpTo) return false
  return running || messages[messages.length - 1]?.role !== 'user'
}
