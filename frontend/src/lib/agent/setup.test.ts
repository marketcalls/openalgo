import { describe, expect, it } from 'vitest'
import type { Bot } from '@/api/agent'
import { offersSetup } from './setup'

function bot(values: Partial<Bot> = {}): Bot {
  return {
    id: 8,
    name: 'Desk',
    description: null,
    instructions: null,
    color: 'blue',
    face_color: null,
    shape: null,
    model_id: null,
    reasoning_effort: null,
    toolkits: null,
    connectors: null,
    may_trade: false,
    paper: false,
    archived: false,
    position: 0,
    created_at: '2026-12-07T09:00:00+00:00',
    updated_at: '2026-12-07T09:00:00+00:00',
    ...values,
  }
}

describe('offersSetup', () => {
  it('offers setup to a bot with no description and no instructions', () => {
    expect(offersSetup(bot())).toBe(true)
    expect(offersSetup(bot({ description: '  ', instructions: '' }))).toBe(true)
  })

  it('offers nothing to a bot already set up, or to the built-in bot', () => {
    expect(offersSetup(bot({ description: 'Options desk' }))).toBe(false)
    expect(offersSetup(bot({ instructions: 'Trade NIFTY.' }))).toBe(false)
    expect(offersSetup(null)).toBe(false)
  })

  it('offers nothing to a bot without its memory tools, which it writes its profile with', () => {
    expect(offersSetup(bot({ toolkits: ['market'] }))).toBe(false)
    expect(offersSetup(bot({ toolkits: ['market', 'memory'] }))).toBe(true)
  })
})
