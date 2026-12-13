import { describe, expect, it } from 'vitest'
import {
  followUpChoices,
  parseFollowUpDefault,
  resolveFollowUp,
  serverStartedTurn,
  waitsOnTrader,
} from './followUp'

describe('resolveFollowUp', () => {
  it('is an ordinary send while nothing runs', () => {
    expect(
      resolveFollowUp({ running: false, alternate: false, preferred: 'steer', canSteer: true })
    ).toBeNull()
  })

  it('does the default on Enter and the other with the alternate key', () => {
    const steer = { running: true, preferred: 'steer' as const, canSteer: true }
    expect(resolveFollowUp({ ...steer, alternate: false })).toBe('steer')
    expect(resolveFollowUp({ ...steer, alternate: true })).toBe('queue')
    const queue = { running: true, preferred: 'queue' as const, canSteer: true }
    expect(resolveFollowUp({ ...queue, alternate: false })).toBe('queue')
    expect(resolveFollowUp({ ...queue, alternate: true })).toBe('steer')
  })

  it('queues either way when the turn cannot take a message', () => {
    const blocked = { running: true, preferred: 'steer' as const, canSteer: false }
    expect(resolveFollowUp({ ...blocked, alternate: false })).toBe('queue')
    expect(resolveFollowUp({ ...blocked, alternate: true })).toBe('queue')
  })
})

describe('followUpChoices', () => {
  it('lists the default first, then the other, then Stop and send', () => {
    expect(followUpChoices('steer', true)).toEqual(['steer', 'queue', 'restart'])
    expect(followUpChoices('queue', true)).toEqual(['queue', 'steer', 'restart'])
    expect(followUpChoices('steer', false)).toEqual(['queue', 'restart'])
  })
})

describe('parseFollowUpDefault', () => {
  it('reads queue, and steer for anything else', () => {
    expect(parseFollowUpDefault('queue')).toBe('queue')
    expect(parseFollowUpDefault('steer')).toBe('steer')
    expect(parseFollowUpDefault(undefined)).toBe('steer')
    expect(parseFollowUpDefault('restart')).toBe('steer')
  })
})

describe('waitsOnTrader', () => {
  const answer = {
    role: 'assistant',
    streaming: true,
    pending: null,
    questions: [] as unknown[],
    engineRequests: [] as { outcome: { status: string } }[],
  }
  const asked = { ...answer, role: 'user', streaming: false }

  it('is true while the newest answer holds an approval, a question or a parked call', () => {
    expect(waitsOnTrader([asked, answer])).toBe(false)
    expect(waitsOnTrader([asked, { ...answer, pending: { runId: 'r' } }])).toBe(true)
    expect(waitsOnTrader([asked, { ...answer, streaming: false, questions: [{}] }])).toBe(true)
    const parked = { ...answer, engineRequests: [{ outcome: { status: 'pending' } }] }
    expect(waitsOnTrader([asked, parked])).toBe(true)
    const decided = { ...answer, engineRequests: [{ outcome: { status: 'resolved' } }] }
    expect(waitsOnTrader([asked, decided])).toBe(false)
  })

  it('ignores a card on an older answer, and a parked call once its answer ended', () => {
    const old = { ...answer, streaming: false, questions: [{}] }
    expect(waitsOnTrader([asked, old, asked, { ...answer, streaming: false }])).toBe(false)
    const ended = {
      ...answer,
      streaming: false,
      engineRequests: [{ outcome: { status: 'pending' } }],
    }
    expect(waitsOnTrader([asked, ended])).toBe(false)
  })
})

describe('serverStartedTurn', () => {
  const asked = (origin: string | null, sentMidTurn = false) => ({
    role: 'user',
    origin,
    sentMidTurn,
  })
  const answer = { role: 'assistant', origin: null, sentMidTurn: false }

  it("is true while the newest turn is a routine's run or a check-back", () => {
    expect(serverStartedTurn([asked(null), answer, asked('routine'), answer])).toBe(true)
    expect(serverStartedTurn([asked('check_back')])).toBe(true)
  })

  it("is false for the trader's own turn, whatever was steered into it", () => {
    expect(serverStartedTurn([asked('routine'), answer, asked(null), answer])).toBe(false)
    expect(serverStartedTurn([asked(null), asked('routine', true)])).toBe(false)
    expect(serverStartedTurn([])).toBe(false)
  })
})
