import { describe, expect, it } from 'vitest'
import { proseAfterStep } from './proseAfterStep'

describe('the first prose after a tool call', () => {
  it('starts a paragraph where the two would run together', () => {
    expect(proseAfterStep('on guesses.', "I've drawn")).toBe("\n\nI've drawn")
  })

  it('is kept as it came where either side has a space, or nothing came before', () => {
    expect(proseAfterStep('on guesses.', " I've")).toBe(" I've")
    expect(proseAfterStep('on guesses.\n', "I've")).toBe("I've")
    expect(proseAfterStep('', "I've")).toBe("I've")
  })
})
