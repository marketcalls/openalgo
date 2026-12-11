import { describe, expect, it } from 'vitest'
import { skillsSettingsPath, tokenCost } from './skills'

describe('tokenCost', () => {
  it('reads as an estimate in Indian grouping', () => {
    expect(tokenCost(1)).toBe('about 1 token')
    expect(tokenCost(123456)).toBe('about 1,23,456 tokens')
  })
})

describe('skillsSettingsPath', () => {
  it("links a created bot's Skills settings, and the built-in bot's", () => {
    expect(skillsSettingsPath(3)).toBe('/agent?bot=3&settings=skills')
    expect(skillsSettingsPath(null)).toBe('/agent?settings=skills')
  })
})
