/**
 * Everything a chat surface needs for messages sent while its bot works: the
 * waiting list, what Enter does, and the composer's and the list's handlers.
 *
 * The chat page and the trading panel both use it, so a message sent while
 * the bot works behaves the same on each.
 */

import { useCallback, useEffect, useRef } from 'react'
import type { ConversationDetail, QueuedMessage, ReasoningEffort } from '@/api/agent'
import type { ComposerTurn } from '@/components/agent/Composer'
import { prefillComposer } from './composer'
import {
  type FollowUp,
  type FollowUpDefault,
  parseFollowUpDefault,
  serverStartedTurn,
  waitsOnTrader,
} from './followUp'
import type { AgentMessage } from './useAgentStream'
import { type UseChatQueueResult, useChatQueue } from './useChatQueue'

export interface UseFollowUpsOptions {
  conversationId: number | null
  running: boolean
  messages: readonly AgentMessage[]
  reopen: (id: number, detail: ConversationDetail) => void
  tradingEnabled: boolean
  effort: ReasoningEffort
  /** Where the chat is answered; the trading panel's is `chart`. */
  surface?: 'chat' | 'chart'
  /** The chart beside the trading panel now, sent with each message. */
  getChartContext?: () => Record<string, unknown> | null
  /** The trader's `follow_up_default` setting, as read. */
  followUpDefault: unknown
}

export interface UseFollowUpsResult {
  queue: UseChatQueueResult
  /** The running turn takes a message now. */
  steers: boolean
  /** The newest answer holds a card for the trader, so waiting messages wait for their answer. */
  waitsOnCard: boolean
  followUpDefault: FollowUpDefault
  /** For the composer; undefined until the chat exists. */
  onFollowUp: ((text: string, turn: ComposerTurn, followUp: FollowUp) => void) | undefined
  /** Take a waiting message back into the composer once the server has deleted it. */
  onEdit: (item: QueuedMessage) => void
}

export function useFollowUps({
  conversationId,
  running,
  messages,
  reopen,
  tradingEnabled,
  effort,
  surface = 'chat',
  getChartContext,
  followUpDefault,
}: UseFollowUpsOptions): UseFollowUpsResult {
  const queue = useChatQueue({ conversationId, running, messages, reopen })
  const { followUp, remove } = queue

  const onFollowUp = useCallback(
    (text: string, turn: ComposerTurn, choice: FollowUp) => {
      const chart = getChartContext?.() ?? null
      followUp(
        text,
        {
          ...(turn.webSearch ? {} : { web_search: false as const }),
          trading_enabled: tradingEnabled,
          reasoning_effort: effort === 'off' ? null : effort,
          surface,
          ...(chart ? { chart_context: chart } : {}),
        },
        choice,
        turn.attachments
      )
    },
    [effort, followUp, getChartContext, surface, tradingEnabled]
  )

  const onEdit = useCallback(
    (item: QueuedMessage) => remove(item, () => prefillComposer(item.content)),
    [remove]
  )

  const waitsOnCard = waitsOnTrader(messages)
  return {
    queue,
    steers: running && !waitsOnCard && !serverStartedTurn(messages),
    waitsOnCard,
    followUpDefault: parseFollowUpDefault(followUpDefault),
    onFollowUp: conversationId === null ? undefined : onFollowUp,
    onEdit,
  }
}

/** A message held while a turn runs, sent as the next turn as soon as it ends. */
function useHeldUntilTurnEnds(running: boolean, send: (text: string) => void) {
  const held = useRef<string | null>(null)
  useEffect(() => {
    const text = held.current
    if (running || text === null) return
    held.current = null
    send(text)
  }, [running, send])
  return held
}

/**
 * Send the answer to a question card, once the turn that asked has ended.
 *
 * A card can be answered while the turn that asked is still ending; sent then,
 * the answer would wait in the queue behind the card it answers. It is held
 * here and sent as the next turn as soon as the turn ends.
 */
export function useAnswerAfterTurn(
  running: boolean,
  send: (text: string) => void
): (text: string) => void {
  const held = useHeldUntilTurnEnds(running, send)
  return useCallback(
    (text: string) => {
      if (running) held.current = text
      else send(text)
    },
    [held, running, send]
  )
}

/**
 * Send a connector view's message (`ui/message`) as the trader's next turn,
 * held until the running turn ends. One message waits at a time: another is
 * refused (false) until the waiting one has been sent.
 */
export function useViewMessage(
  running: boolean,
  send: (text: string) => void
): (text: string) => boolean {
  const held = useHeldUntilTurnEnds(running, send)
  return useCallback(
    (text: string) => {
      if (held.current !== null) return false
      if (running) held.current = text
      else send(text)
      return true
    },
    [held, running, send]
  )
}
