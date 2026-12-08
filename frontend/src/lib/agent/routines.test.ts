import { describe, expect, it } from 'vitest'
import type { Routine } from '@/api/agent'
import { draftOf, idleLabel, istToday, newDraft, toggledDay, valuesOf } from './routines'

/** 23:00 IST on Monday 7 December 2026, still the 7th in India and the 7th in UTC. */
const LATE_EVENING = new Date('2026-12-07T17:30:00Z')
/** 00:30 IST on Tuesday the 8th, still the 7th in UTC. */
const AFTER_MIDNIGHT = new Date('2026-12-07T19:00:00Z')

function once(at: string, values: Partial<Routine> = {}): Routine {
  return {
    id: 1,
    bot_id: null,
    name: 'Expiry look',
    task: 'Check the straddle',
    schedule: {
      kind: 'once',
      at,
      days: '',
      every_minutes: null,
      until: null,
      trading_days: false,
    },
    enabled: true,
    options: { web_search: false, trading_enabled: true },
    failures: 0,
    described: '',
    next_at: null,
    last_run: null,
    created_at: '',
    updated_at: '',
    ...values,
  }
}

describe('routine drafts', () => {
  it("reads today's date in India, not in UTC", () => {
    expect(istToday(LATE_EVENING)).toBe('2026-12-07')
    expect(istToday(AFTER_MIDNIGHT)).toBe('2026-12-08')
  })

  it('sends a one-time routine its date and time, with no days and no trading-day rule', () => {
    const draft = { ...newDraft(LATE_EVENING), kind: 'once' as const, time: '15:20' }

    expect(valuesOf(draft).schedule).toEqual({
      kind: 'once',
      at: '2026-12-07 15:20',
      days: '',
      every_minutes: null,
      until: null,
      trading_days: false,
    })
  })

  it('reads a stored one-time routine back into the form unchanged', () => {
    const stored = once('2026-12-09 15:20')

    const values = valuesOf(draftOf(stored, LATE_EVENING))

    expect(values.schedule).toEqual(stored.schedule)
    expect(values.options).toEqual(stored.options)
  })

  it('sends a repeating routine its step and its last time', () => {
    const draft = { ...newDraft(), kind: 'interval' as const, time: '09:15', everyMinutes: 30 }

    expect(valuesOf(draft).schedule).toMatchObject({
      at: '09:15',
      every_minutes: 30,
      until: '15:30',
      days: '12345',
    })
  })

  it('keeps the chosen weekdays in order', () => {
    expect(toggledDay('135', '2')).toBe('1235')
    expect(toggledDay('1235', '3')).toBe('125')
  })

  it('says a one-time routine that ran is done, and any other one that is off is paused', () => {
    const ran = { id: 1, routine_id: 1, scheduled_for: '', status: 'started' as const }

    expect(
      idleLabel(
        once('2026-12-07 09:20', {
          enabled: false,
          last_run: { ...ran, manual: false, conversation_id: 4, outcome: null, created_at: '' },
        })
      )
    ).toBe('Done')
    expect(idleLabel(once('2026-12-07 09:20', { enabled: false }))).toBe('Paused')
    expect(idleLabel(once('2026-12-07 09:20'))).toBe('Nothing ahead')
  })
})
