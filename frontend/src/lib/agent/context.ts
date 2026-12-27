/**
 * How full the model's context is, read off the newest answer.
 *
 * Every turn, an API model's or an engine's, records what its last model call
 * read and wrote, which is what the conversation fills of the model's window. A summary written
 * after that answer makes the reading stale, so none is offered until the next
 * answer measures again.
 */

import type { AgentMessage } from './useAgentStream'

/** From this share of a known window the context ring turns to a warning. */
export const CONTEXT_WARNING_PERCENT = 50
/** From this share the ring turns to danger: the server condenses at this point too. */
export const CONTEXT_DANGER_PERCENT = 80

export interface ContextReading {
  tokens: number
  /** The model's window, as the model kind reported it or the catalogue knows it; null when neither does. */
  window: number | null
  /** Null when the window is not known: the tokens are honest, a share would not be. */
  percent: number | null
}

/**
 * The newest answer's context reading, or null when there is none to show.
 *
 * An answer that measured nothing (one still streaming, one that failed) is
 * passed over for the one before it. `modelWindow` is the window of the model
 * picked for the next turn, when the catalogue knows it: after a switch to
 * another model the tokens are read against its window.
 */
export function contextReading(
  messages: readonly AgentMessage[],
  modelWindow: number | null = null
): ContextReading | null {
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    const message = messages[index]
    if (message.role === 'compaction') return null
    if (message.role !== 'assistant') continue
    const tokens = message.usage?.context_tokens
    if (typeof tokens !== 'number' || !(tokens > 0)) continue
    const measured = message.usage?.context_window
    const window = positive(modelWindow) ?? positive(measured)
    if (window === null) return { tokens, window: null, percent: null }
    return { tokens, window, percent: Math.min(999, Math.round((tokens / window) * 100)) }
  }
  return null
}

function positive(value: number | null | undefined): number | null {
  return typeof value === 'number' && value > 0 ? value : null
}
