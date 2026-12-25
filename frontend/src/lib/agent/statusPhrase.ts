import { useEffect, useState } from 'react'
import { type LiveStatus, STEP_WORDS } from './liveStatus'

/** Said in turn while the bot thinks and has said nothing of its own; the first is plain. */
export const THINKING_PHRASES = [
  'Thinking',
  'Thinking it through',
  'Mulling it over',
  'Working on it',
] as const

const HOLD_MS = 4000
const HOLD_SPREAD_MS = 2001

/** The phrases a status can show, in turn: the server's words, else the page's for its step. */
export function statusPhrases(status: LiveStatus | null): readonly string[] {
  if (status?.phrase) return [status.phrase]
  const step = status?.step ?? 'thinking'
  return step === 'thinking' ? THINKING_PHRASES : [STEP_WORDS[step]]
}

/** FNV-1a, for a hold that differs between phrases but not between renders. */
function hash(text: string): number {
  let value = 0x811c9dc5
  for (let index = 0; index < text.length; index += 1) {
    value ^= text.charCodeAt(index)
    value = Math.imul(value, 0x01000193)
  }
  return value >>> 0
}

/** How long the phrase at `index` stays, between four and six seconds. */
export function phraseHoldMs(seed: string, index: number): number {
  return HOLD_MS + (hash(`${seed}|${index}`) % HOLD_SPREAD_MS)
}

/**
 * The phrase to show now: the first at once, then each of the others for four
 * to six seconds. A new set of phrases starts again from its first.
 */
export function useRotatingPhrase(phrases: readonly string[], seed: string): string {
  const key = phrases.join('\n')
  const [shown, setShown] = useState({ key, index: 0 })
  const index = shown.key === key ? shown.index : 0

  useEffect(() => {
    if (phrases.length < 2) return
    const timer = setTimeout(
      () => setShown({ key, index: (index + 1) % phrases.length }),
      phraseHoldMs(seed, index)
    )
    return () => clearTimeout(timer)
  }, [key, index, phrases.length, seed])

  return phrases[index] ?? phrases[0] ?? ''
}
