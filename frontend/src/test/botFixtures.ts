import type { Bot, BuiltinBot } from '@/api/agent'

/** The built-in bot as the server lists it on a new install, with `values` changed. */
export function builtinBot(values: Partial<BuiltinBot> = {}): BuiltinBot {
  return {
    id: null,
    name: 'OpenAlgo',
    description: null,
    instructions: null,
    color: 'green',
    face_color: null,
    shape: 'hexagon',
    model_id: null,
    reasoning_effort: null,
    toolkits: null,
    connectors: null,
    skills: [],
    may_trade: true,
    paper: false,
    archived: false,
    position: 0,
    automations_on: true,
    created_at: '2026-01-01T00:00:00',
    updated_at: '2026-01-01T00:00:00',
    ...values,
  }
}

/** One of the trader's bots, with `values` changed. */
export function ownBot(id: number, values: Partial<Bot> = {}): Bot {
  return { ...builtinBot({ may_trade: false, color: 'blue', shape: null }), id, ...values }
}
