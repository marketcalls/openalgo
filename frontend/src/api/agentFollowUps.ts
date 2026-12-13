/**
 * Messages sent while a chat answers: sending one, and steering or stopping
 * for the ones that wait.
 *
 * Every call goes through one decision on the server, which steers a message
 * into the running turn only when the turn can take it, so the result says
 * what happened rather than what was asked.
 */

import type { AttachmentPayload } from '@/lib/agent/attachments'
import type { FollowUp } from '@/lib/agent/followUp'
import type { FollowUpHeld, QueuedMessage, QueueMessagePayload } from './agent'
import { webClient } from './client'

const AGENT_API_BASE = '/agent/api'

export interface FollowUpPayload extends QueueMessagePayload {
  follow_up: FollowUp
  attachments?: AttachmentPayload[]
}

export interface FollowUpResult {
  /** The message as it waits, when it does. */
  data: QueuedMessage
  /** Every message waiting in the chat now. */
  queue: QueuedMessage[]
  /** `steer`: the running turn takes it in. `queue`: it waits. */
  action: 'steer' | 'queue'
  held: FollowUpHeld | null
  /** The answer had ended, so the server sent the waiting messages as the next turn. */
  started: boolean
}

/** Send a message while the chat answers, as the trader chose. */
export async function sendFollowUp(
  conversationId: number,
  payload: FollowUpPayload
): Promise<FollowUpResult> {
  const response = await webClient.post<Partial<FollowUpResult>>(
    `${AGENT_API_BASE}/conversations/${conversationId}/queue`,
    payload
  )
  const body = response.data
  return {
    data: body.data as QueuedMessage,
    queue: body.queue ?? [],
    action: body.action === 'steer' ? 'steer' : 'queue',
    held: body.held ?? null,
    started: Boolean(body.started),
  }
}

export interface WaitingResult {
  steered: boolean
  held: FollowUpHeld | null
  started: boolean
  data: QueuedMessage[]
}

/** Steer a waiting message, or it and every one after it, into the running turn as one. */
export async function steerWaiting(
  conversationId: number,
  queuedId: number,
  all: boolean
): Promise<WaitingResult> {
  const response = await webClient.post<Partial<WaitingResult>>(
    `${AGENT_API_BASE}/conversations/${conversationId}/queue/${queuedId}/steer`,
    { all }
  )
  return {
    steered: Boolean(response.data.steered),
    held: response.data.held ?? null,
    started: Boolean(response.data.started),
    data: response.data.data ?? [],
  }
}

/** Stop the running turn and the work it started, then send a waiting message, or all of them. */
export async function restartWithWaiting(
  conversationId: number,
  queuedId: number,
  all: boolean
): Promise<WaitingResult> {
  const response = await webClient.post<Partial<WaitingResult>>(
    `${AGENT_API_BASE}/conversations/${conversationId}/queue/${queuedId}/restart`,
    { all }
  )
  return {
    steered: false,
    held: null,
    started: Boolean(response.data.started),
    data: response.data.data ?? [],
  }
}
