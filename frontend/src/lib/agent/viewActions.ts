/**
 * What a button in a view may do: put words in the composer, and nothing else.
 *
 * Security invariant: no action a view runs sends a message, places an order
 * or opens a page. `@ToAssistant` and a button with no action fill the
 * composer; `@FillOrderTicket` fills it with an order request for the trader
 * to read and send; anything else, `@OpenUrl` included, is refused.
 */

import { BuiltinActionType } from '@openuidev/react-lang'

/** The part of an action event this reads. */
export interface ViewActionEvent {
  type: string
  params?: Record<string, unknown>
  humanFriendlyMessage?: string
}

const MAX_TEXT = 500

function clean(value: unknown): string {
  return typeof value === 'string' ? value.replace(/\s+/g, ' ').trim().slice(0, MAX_TEXT) : ''
}

/**
 * The order request `@FillOrderTicket` writes, in the words the instrument
 * card's Buy and Sell use.
 */
export function orderTicketText(params: Record<string, unknown>): string | null {
  const symbol = clean(params.symbol).toUpperCase()
  const exchange = clean(params.exchange).toUpperCase()
  const side = params.action === 'BUY' ? 'Buy' : params.action === 'SELL' ? 'Sell' : ''
  const quantity = typeof params.quantity === 'number' ? params.quantity : Number.NaN
  if (!symbol || !exchange || !side || !Number.isFinite(quantity) || quantity <= 0) return null
  return `${side} ${quantity} of ${symbol} on ${exchange} at market.`
}

/**
 * The text a view's action puts in the composer.
 *
 * @returns The text, or null when the action is refused.
 */
export function composerTextFor(event: ViewActionEvent): string | null {
  if (event.type === BuiltinActionType.ContinueConversation) {
    return clean(event.humanFriendlyMessage) || null
  }
  if (event.type === 'FillOrderTicket') return orderTicketText(event.params ?? {})
  return null
}
