import { describe, expect, it } from 'vitest'
import { BOT_NAMES, freshName } from './botNames'

describe('freshName', () => {
  it('gives the first name no bot has, ignoring case and spaces', () => {
    expect(freshName([])).toBe(BOT_NAMES[0])
    expect(freshName([` ${BOT_NAMES[0].toUpperCase()} `])).toBe(BOT_NAMES[1])
  })

  it('numbers the names once every one is taken', () => {
    expect(freshName(['Ada', 'Bo'], ['Ada', 'Bo'])).toBe('Ada 2')
    expect(freshName(['Ada', 'Bo', 'Ada 2'], ['Ada', 'Bo'])).toBe('Bo 2')
  })

  it('has no name twice', () => {
    expect(new Set(BOT_NAMES.map((name) => name.toLowerCase())).size).toBe(BOT_NAMES.length)
  })
})
