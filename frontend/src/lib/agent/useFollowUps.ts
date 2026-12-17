/**
 * Everything a chat surface needs for messages sent while its bot works: the
 * waiting list, what Enter does, and the composer's and the list's handlers.
 *
 * The chat page and the trading panel both use it, so a message sent while
 * the bot works behaves the same on each.
 */

import { useCallback, useEffect, useMemo, useRef } from 'react'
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

type From = 'card' | 'view'

interface Held {
  text: string
  conversationId: number | null
  from: From
}

/** The two ways a chat sends the trader's next turn for them. */
export interface NextTurns {
  /** A question card's answer; it replaces a card answer still waiting in this chat. */
  answer: (text: string) => void
  /** A connector view's message (`ui/message`); false while another waits in this chat. */
  fromView: (text: string) => boolean
}

/**
 * The trader's next turns from question cards and connector views.
 *
 * A card can be answered, or a view can send a message, while a turn is still
 * running; sent then, the chat would refuse it. Each is held here for the chat
 * it came from and sent as its own turn once that chat is open and idle, oldest
 * first. It is never sent into another chat.
 */
export function useNextTurns(
  running: boolean,
  conversationId: number | null,
  send: (text: string) => void
): NextTurns {
  const held = useRef<Held[]>([])
  useEffect(() => {
    if (running) return
    const next = held.current.findIndex((item) => item.conversationId === conversationId)
    if (next < 0) return
    const [due] = held.current.splice(next, 1)
    send(due.text)
  }, [running, conversationId, send])

  const hold = useCallback(
    (text: string, from: From) => {
      const queue = [
        ...held.current.filter(
          (item) => !(item.conversationId === conversationId && item.from === from)
        ),
        { text, conversationId, from },
      ]
      if (running) {
        held.current = queue
        return
      }
      const [due] = queue.splice(
        queue.findIndex((item) => item.conversationId === conversationId),
        1
      )
      held.current = queue
      send(due.text)
    },
    [running, conversationId, send]
  )
  const answer = useCallback((text: string) => hold(text, 'card'), [hold])
  const fromView = useCallback(
    (text: string) => {
      const waiting = held.current.some(
        (item) => item.from === 'view' && item.conversationId === conversationId
      )
      if (waiting) return false
      hold(text, 'view')
      return true
    },
    [hold, conversationId]
  )
  return useMemo(() => ({ answer, fromView }), [answer, fromView])
}
