import { describe, expect, it } from 'vitest'
import { botReview } from '@/test/transferFixtures'
import { fillLine } from './transfer'

describe('fillLine', () => {
  it('names the empty fields a merge fills', () => {
    expect(fillLine(botReview({ fills: ['description', 'instructions'] }))).toBe(
      'Fills its empty job and instructions from the file.'
    )
  })

  it('names the built-in bot fields it takes as they came, the look once', () => {
    const fills = ['name', 'color', 'face_color', 'shape', 'toolkits', 'instructions']
    expect(fillLine(botReview({ builtin: true, fills }))).toBe(
      "Fills its empty instructions from the file. Takes the file's name, look and tools, " +
        'where its own are still as they came.'
    )
  })

  it('says nothing when the bot keeps every field', () => {
    expect(fillLine(botReview())).toBeNull()
  })
})
