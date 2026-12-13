import { describe, expect, it } from 'vitest'
import { takeNames } from './transfer'

describe('takeNames', () => {
  it('names the fields a merge may take from the file', () => {
    expect(takeNames(['description', 'instructions'])).toBe('job and instructions')
    expect(takeNames(['instructions'])).toBe('instructions')
  })
})
