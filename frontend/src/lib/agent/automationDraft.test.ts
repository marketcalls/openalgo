import { describe, expect, it } from 'vitest'
import type { RoutineSchedule } from '@/api/agent'
import { routine } from '@/test/automationFixtures'
import {
  changesOf,
  confirmsCode,
  draftOf,
  newDraft,
  placesOrders,
  scheduleOf,
  skipsShortMonths,
  toggledDay,
  tradesAlone,
  valuesOf,
} from './automationDraft'
import { istToday } from './routines'

/** 23:00 IST on Monday 7 December 2026, still the 7th in India and the 7th in UTC. */
const LATE_EVENING = new Date('2026-12-07T17:30:00Z')
/** 00:30 IST on Tuesday the 8th, still the 7th in UTC. */
const AFTER_MIDNIGHT = new Date('2026-12-07T19:00:00Z')

function stored(schedule: Partial<RoutineSchedule>) {
  return routine(1, {
    schedule: {
      kind: 'cron',
      at: '',
      days: '',
      every_minutes: 0,
      until: '',
      trading_days: false,
      cron: '',
      repeat: 0,
      ...schedule,
    },
  })
}

describe('automation drafts', () => {
  it("reads today's date in India, not in UTC", () => {
    expect(istToday(LATE_EVENING)).toBe('2026-12-07')
    expect(istToday(AFTER_MIDNIGHT)).toBe('2026-12-08')
  })

  it('sends every preset as the schedule the server stores', () => {
    const draft = { ...newDraft(LATE_EVENING), time: '09:20', tradingDays: true }

    expect(scheduleOf({ ...draft, preset: 'daily' })).toEqual({
      kind: 'daily',
      at: '09:20',
      days: '1234567',
      trading_days: true,
    })
    expect(scheduleOf({ ...draft, preset: 'weekly', days: '135' })).toMatchObject({
      kind: 'daily',
      days: '135',
    })
    expect(
      scheduleOf({ ...draft, preset: 'interval', everyMinutes: 5, until: '15:30', repeat: 6 })
    ).toEqual({
      kind: 'interval',
      at: '09:20',
      until: '15:30',
      every_minutes: 5,
      days: '12345',
      trading_days: true,
      repeat: 6,
    })
    expect(scheduleOf({ ...draft, preset: 'monthly', monthDay: 'L' })).toMatchObject({
      kind: 'cron',
      cron: '20 9 L * *',
    })
    expect(scheduleOf({ ...draft, preset: 'yearly', month: 3, monthDay: '15' })).toMatchObject({
      kind: 'cron',
      cron: '20 9 15 3 *',
    })
    expect(scheduleOf({ ...draft, preset: 'once', date: '2026-12-09' })).toEqual({
      kind: 'once',
      at: '2026-12-09 09:20',
    })
    expect(scheduleOf({ ...draft, preset: 'custom', text: ' every 15m ', repeat: 3 })).toEqual({
      text: 'every 15m',
      trading_days: true,
      repeat: 3,
    })
  })

  it('reads each stored schedule back into the preset that wrote it', () => {
    expect(draftOf(stored({ cron: '20 9 L * *' }))).toMatchObject({
      preset: 'monthly',
      time: '09:20',
      monthDay: 'L',
    })
    expect(draftOf(stored({ cron: '30 15 15 MAR *' }))).toMatchObject({
      preset: 'yearly',
      time: '15:30',
      month: 3,
      monthDay: '15',
    })
    expect(draftOf(stored({ kind: 'daily', at: '09:20', days: '1234567' }))).toMatchObject({
      preset: 'daily',
    })
    expect(draftOf(stored({ kind: 'daily', at: '09:20', days: '135' }))).toMatchObject({
      preset: 'weekly',
      days: '135',
    })
    expect(draftOf(stored({ kind: 'once', at: '2026-12-09 15:20' }))).toMatchObject({
      preset: 'once',
      date: '2026-12-09',
      time: '15:20',
    })
  })

  it('opens a cron line no preset wrote as custom, keeping its repeat apart', () => {
    const draft = draftOf(stored({ cron: '*/15 9-15 * * MON-FRI', trading_days: true, repeat: 4 }))

    expect(draft).toMatchObject({ preset: 'custom', text: '*/15 9-15 * * MON-FRI', repeat: 4 })
    expect(valuesOf(draft).schedule).toEqual({
      text: '*/15 9-15 * * MON-FRI',
      trading_days: true,
      repeat: 4,
    })
  })

  it('sends only the name when only the name changed, so the schedule stays as stored', () => {
    const cron = stored({ cron: '*/15 9-15 * * MON-FRI', trading_days: true, repeat: 4 })

    expect(changesOf(cron, { ...draftOf(cron), name: 'Tape' })).toEqual({ name: 'Tape' })
    expect(changesOf(cron, { ...draftOf(cron), task: 'Read the tape' })).toEqual({
      task: 'Read the tape',
    })
    expect(changesOf(cron, draftOf(cron))).toEqual({})
  })

  it('turns a done one-time routine back on when it gets a new time', () => {
    const done = routine(1, {
      done: true,
      enabled: false,
      schedule: {
        kind: 'once',
        at: '2026-12-07 09:00',
        days: '',
        every_minutes: 0,
        until: '',
        trading_days: false,
      },
    })

    expect(changesOf(done, { ...draftOf(done), date: '2026-12-09' })).toEqual({
      schedule: { kind: 'once', at: '2026-12-09 09:00' },
      enabled: true,
    })
    expect(changesOf(done, { ...draftOf(done), name: 'Expiry' })).toEqual({ name: 'Expiry' })
  })

  it('sends a webhook routine no schedule, and an event routine its event in capitals', () => {
    const draft = { ...newDraft(), name: 'Alerts', task: 'Read it', symbol: ' sbin ' }

    expect(valuesOf({ ...draft, trigger: 'webhook' })).not.toHaveProperty('schedule')
    expect(valuesOf({ ...draft, trigger: 'event', eventOn: 'order_filled' })).toMatchObject({
      event: { on: 'order_filled', symbol: 'SBIN' },
    })
  })

  it('lets only a scheduled routine that may offer orders trade on its own', () => {
    const draft = { ...newDraft(), trading: true, tradesAlone: true }

    expect(valuesOf(draft).options).toEqual({
      web_search: true,
      trading_enabled: true,
      may_trade: true,
      send_to: [],
      report_to: 'main',
    })
    expect(valuesOf({ ...draft, trigger: 'event' }).options).not.toHaveProperty('may_trade')
    expect(valuesOf({ ...draft, trading: false }).options).not.toHaveProperty('may_trade')
  })

  it('never lets the turn a check wakes trade on its own', () => {
    const check = { ...newDraft(), runKind: 'check' as const, trading: true, tradesAlone: true }

    expect(tradesAlone(check)).toBe(false)
    expect(valuesOf(check).options).toEqual({
      web_search: true,
      trading_enabled: true,
      send_to: [],
      report_to: 'main',
    })
  })

  it('sends where results go, and keeps it when nothing else changes', () => {
    const stored = routine(4, {
      options: {
        web_search: true,
        trading_enabled: false,
        send_to: ['telegram', 'slack'],
        report_to: 'results',
      },
    })
    const draft = draftOf(stored)

    expect(draft).toMatchObject({ sendTo: ['telegram', 'slack'], reportTo: 'results' })
    expect(changesOf(stored, draft)).toEqual({})
    expect(changesOf(stored, { ...draft, sendTo: ['slack'] }).options).toMatchObject({
      send_to: ['slack'],
      report_to: 'results',
    })
  })

  it('keeps the chosen weekdays in order', () => {
    expect(toggledDay('135', '2')).toBe('1235')
    expect(toggledDay('135', '3')).toBe('15')
  })

  it('says a monthly day some months lack skips them, but not the last day', () => {
    const monthly = { ...newDraft(), preset: 'monthly' as const }

    expect(skipsShortMonths({ ...monthly, monthDay: '31' })).toBe(true)
    expect(skipsShortMonths({ ...monthly, monthDay: '28' })).toBe(false)
    expect(skipsShortMonths({ ...monthly, monthDay: 'L' })).toBe(false)
  })

  describe('kinds', () => {
    const code = 'print("hello")\n'
    const scripted = { ...newDraft(), name: 'Positions', runKind: 'code' as const, code }

    it('sends a code routine its code and no web search or orders unless it places them', () => {
      expect(valuesOf(scripted)).toMatchObject({
        kind: 'code',
        code,
        time_limit: null,
        options: { web_search: false, trading_enabled: false },
      })
      expect(valuesOf({ ...scripted, timeLimit: 120 }).time_limit).toBe(120)
      expect(valuesOf({ ...scripted, placesOrders: true }).options).toEqual({
        web_search: false,
        trading_enabled: true,
        may_trade: true,
        send_to: [],
        report_to: 'main',
      })
    })

    it('lets only scheduled code place orders', () => {
      expect(placesOrders({ ...scripted, placesOrders: true })).toBe(true)
      expect(placesOrders({ ...scripted, placesOrders: true, trigger: 'webhook' })).toBe(false)
      expect(placesOrders({ ...newDraft(), placesOrders: true })).toBe(false)
    })

    it('runs a check on a schedule, with the page it watches and no code', () => {
      const watching = {
        ...newDraft(),
        runKind: 'check' as const,
        trigger: 'webhook' as const,
        checkType: 'url' as const,
        url: ' https://example.com/notices ',
        code: 'left over',
      }

      const values = valuesOf(watching)

      expect(values).toMatchObject({
        kind: 'check',
        trigger: 'schedule',
        check: { type: 'url', url: 'https://example.com/notices' },
      })
      expect(values).not.toHaveProperty('code')
      expect(values.schedule).toBeDefined()
      expect(valuesOf({ ...watching, checkType: 'code', code })).toMatchObject({
        check: { type: 'code' },
        code,
      })
    })

    it('reads a stored routine of each kind back unchanged', () => {
      const approved = routine(2, {
        kind: 'code',
        code,
        time_limit: 30,
        code_approved: true,
        options: { web_search: false, trading_enabled: true, may_trade: true },
      })
      const watcher = routine(3, { kind: 'check', check: { type: 'url', url: 'https://a.in/x' } })

      expect(changesOf(approved, draftOf(approved))).toEqual({})
      expect(changesOf(watcher, draftOf(watcher))).toEqual({})
      expect(draftOf(approved)).toMatchObject({
        runKind: 'code',
        placesOrders: true,
        timeLimit: 30,
      })
      expect(draftOf(watcher)).toMatchObject({ checkType: 'url', url: 'https://a.in/x' })
    })

    it('sends only the new code or address of a stored routine', () => {
      const scriptedRoutine = routine(2, { kind: 'code', code })
      const watcher = routine(3, { kind: 'check', check: { type: 'url', url: 'https://a.in/x' } })

      expect(changesOf(scriptedRoutine, { ...draftOf(scriptedRoutine), code: 'print(2)' })).toEqual(
        { code: 'print(2)' }
      )
      expect(changesOf(watcher, { ...draftOf(watcher), url: 'https://a.in/y' })).toEqual({
        check: { type: 'url', url: 'https://a.in/y' },
      })
    })

    it('asks to confirm the code when it would place orders with code not yet confirmed', () => {
      const trading = { ...scripted, placesOrders: true }
      const approved = routine(2, {
        kind: 'code',
        code,
        code_approved: true,
        options: { web_search: false, trading_enabled: true, may_trade: true },
      })

      expect(confirmsCode(null, trading)).toBe(true)
      expect(confirmsCode(null, scripted)).toBe(false)
      expect(confirmsCode(approved, draftOf(approved))).toBe(false)
      expect(confirmsCode(approved, { ...draftOf(approved), code: 'print(2)' })).toBe(true)
      expect(confirmsCode({ ...approved, code_approved: false }, draftOf(approved))).toBe(true)
    })
  })
})
