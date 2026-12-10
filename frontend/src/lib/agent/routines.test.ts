import { describe, expect, it } from 'vitest'
import type { Routine, RoutineSchedule } from '@/api/agent'
import {
  draftOf,
  idleLabel,
  istToday,
  newDraft,
  runsPerDayLabel,
  toggledDay,
  valuesOf,
} from './routines'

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
    trigger: 'schedule',
    event: null,
    has_address: false,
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
    kind: 'ai',
    ai_runs_per_day: 24,
    ai_runs_today: 0,
    runs_left: null,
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
          last_run: {
            ...ran,
            manual: false,
            source: 'schedule',
            conversation_id: 4,
            outcome: null,
            times: 1,
            first_for: null,
            started_at: null,
            created_at: '',
          },
        })
      )
    ).toBe('Done')
    expect(idleLabel(once('2026-12-07 09:20', { enabled: false }))).toBe('Paused')
    expect(idleLabel(once('', { enabled: false, runs_left: 0 }))).toBe('Done')
    expect(idleLabel(once('2026-12-07 09:20'))).toBe('Nothing ahead')
  })

  it('sends a webhook routine no schedule, and an event routine its event in capitals', () => {
    const draft = { ...newDraft(), name: 'Desk', task: 'Look' }

    expect(valuesOf({ ...draft, trigger: 'webhook' })).toEqual({
      name: 'Desk',
      task: 'Look',
      trigger: 'webhook',
      options: { web_search: true, trading_enabled: false },
      ai_runs_per_day: 24,
    })
    expect(
      valuesOf({ ...draft, trigger: 'event', eventOn: 'order_filled', symbol: ' sbin ' })
    ).toMatchObject({ trigger: 'event', event: { on: 'order_filled', symbol: 'SBIN' } })
  })

  it('reads a stored event routine back into the form, and says what it waits for', () => {
    const stored = once('', {
      trigger: 'event',
      schedule: null,
      event: { on: 'order_rejected', symbol: 'INFY' },
    })

    const draft = draftOf(stored)

    expect([draft.trigger, draft.eventOn, draft.symbol]).toEqual([
      'event',
      'order_rejected',
      'INFY',
    ])
    expect(idleLabel(stored)).toBe('Waiting for the event')
    expect(idleLabel({ ...stored, trigger: 'webhook', event: null })).toBe('Waiting for a call')
  })

  it('lets only a scheduled routine that may offer orders trade on its own', () => {
    const draft = { ...newDraft(), name: 'Open', task: 'Buy', trading: true, tradesAlone: true }
    const may = { web_search: true, trading_enabled: true }

    expect(valuesOf(draft).options).toEqual({ ...may, may_trade: true })
    expect(valuesOf({ ...draft, trading: false }).options).toEqual({
      ...may,
      trading_enabled: false,
    })
    expect(valuesOf({ ...draft, trigger: 'event' }).options).toEqual(may)
    expect(
      draftOf(once('2026-12-09 15:20', { options: { ...may, may_trade: true } }))
    ).toMatchObject({ trading: true, tradesAlone: true })
  })

  it('sends a custom schedule as typed, with the trading-day switch and the daily limit', () => {
    const draft = {
      ...newDraft(),
      kind: 'custom' as const,
      text: ' 0 8 * * MON-FRI ',
      tradingDays: false,
      aiRunsPerDay: 3,
    }

    expect(valuesOf(draft)).toMatchObject({
      schedule: { text: '0 8 * * MON-FRI', trading_days: false },
      ai_runs_per_day: 3,
    })
  })

  it('reads a stored cron routine back as words that keep its repeat', () => {
    const stored = once('', {
      schedule: {
        kind: 'cron',
        at: '',
        days: '',
        every_minutes: 0,
        until: '',
        trading_days: true,
        cron: '*/15 9-15 * * MON-FRI',
        repeat: 4,
      },
      ai_runs_per_day: 50,
    })

    expect(valuesOf(draftOf(stored))).toMatchObject({
      schedule: { text: '*/15 9-15 * * MON-FRI, 4 times', trading_days: true },
      ai_runs_per_day: 50,
    })
  })

  it('keeps the repeat of a schedule saved again by its fields', () => {
    const stored = once('', {
      schedule: {
        kind: 'interval',
        at: '09:15',
        days: '12345',
        every_minutes: 5,
        until: '15:30',
        trading_days: false,
        cron: '',
        repeat: 6,
      },
    })

    expect(valuesOf(draftOf(stored)).schedule).toMatchObject({ every_minutes: 5, repeat: 6 })
  })

  it('says how often a schedule comes due against the daily limit', () => {
    const preview = {
      schedule: once('2026-12-09 15:20').schedule as RoutineSchedule,
      described: '',
      next: [],
      runs_per_day: 1,
    }
    const interval = { ...preview.schedule, kind: 'interval' as const }

    expect(runsPerDayLabel(preview, 24)).toBe('Runs once.')
    expect(runsPerDayLabel({ ...preview, schedule: interval }, 24)).toBe('Comes due once a day.')
    expect(runsPerDayLabel({ ...preview, schedule: interval, runs_per_day: 96 }, 24)).toBe(
      "Comes due up to 96 times a day, so after 24 AI runs a day the rest of that day's are skipped."
    )
  })
})
