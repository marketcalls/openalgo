/**
 * What a button in a view may do: put words in the composer, and nothing else.
 *
 * Security invariant: no action a view's markup runs sends a message, places
 * an order or opens a page. `@ToAssistant` and a button with no action fill
 * the composer, with the values of the Form they sit in; `@FillOrderTicket`
 * fills it with an order request for the trader to read and send; anything
 * else, `@OpenUrl` included, is refused. The one page a view opens is one its
 * `WebSources` cites, when the trader clicks it.
 */

import { BuiltinActionType } from '@openuidev/react-lang'

/** The part of an action event this reads. */
export interface ViewActionEvent {
  type: string
  params?: Record<string, unknown>
  humanFriendlyMessage?: string
  formState?: Record<string, unknown>
  formName?: string
}

const MAX_TEXT = 500
const MAX_FORM_VALUES = 20

function clean(value: unknown): string {
  return typeof value === 'string' ? value.replace(/\s+/g, ' ').trim().slice(0, MAX_TEXT) : ''
}

function scalarText(value: unknown): string | null {
  if (typeof value === 'string') return clean(value)
  if (typeof value === 'number' && Number.isFinite(value)) return String(value)
  if (typeof value === 'boolean') return value ? 'yes' : 'no'
  return null
}

/**
 * The values a Form's button carries, as `name: value` pairs.
 *
 * @param state - The event's form state: each `$variable` by its name.
 */
export function formValuesText(state: Record<string, unknown> | undefined): string {
  const pairs: string[] = []
  for (const [name, value] of Object.entries(state ?? {})) {
    if (!name.startsWith('$')) continue
    const items = Array.isArray(value) ? value.map(scalarText) : [scalarText(value)]
    if (items.some((item) => item === null)) continue
    pairs.push(`${name.slice(1)}: ${items.join(', ')}`)
  }
  return pairs.slice(0, MAX_FORM_VALUES).join('; ').slice(0, MAX_TEXT)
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
  return `${side} ${quantity} ${quantity === 1 ? 'unit' : 'units'} of ${symbol} on ${exchange} at market.`
}

/**
 * The text a view's action puts in the composer.
 *
 * @returns The text, or null when the action is refused.
 */
export function composerTextFor(event: ViewActionEvent): string | null {
  if (event.type === BuiltinActionType.ContinueConversation) {
    const message = clean(event.humanFriendlyMessage)
    if (!message) return null
    const values = event.formName ? formValuesText(event.formState) : ''
    return values ? `${message} (${values})` : message
  }
  if (event.type === 'FillOrderTicket') return orderTicketText(event.params ?? {})
  return null
}
