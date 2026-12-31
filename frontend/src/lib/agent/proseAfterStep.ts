/** What separates the prose before a tool call from the prose after it. */
export const PARAGRAPH_BREAK = '\n\n'

/**
 * The first prose after a tool call, as the answer reads it: after a paragraph
 * break where neither side has a space, so it never reads "guesses.I've drawn".
 * The stored answer is joined the same way.
 *
 * @param before - The answer so far.
 * @param delta - The first characters after the call.
 */
export function proseAfterStep(before: string, delta: string): string {
  if (before && delta && !/\s$/.test(before) && !/^\s/.test(delta)) return PARAGRAPH_BREAK + delta
  return delta
}
