import { describe, expect, it } from 'vitest'
import type { ReportChannel, SendPlaces } from '@/api/agent'
import { routine, routineRun } from '@/test/automationFixtures'
import { alsoSentLine } from './alsoSend'
import {
  addDays,
  automationsPath,
  botOfAddress,
  botOfRoutine,
  dayName,
  hasNextWeek,
  hourSpan,
  istClock,
  istWhen,
  limitWarnings,
  mondayOf,
  ordered,
  rangeLabel,
  reportLines,
  reportWords,
  routineOfAddress,
  routinePath,
  ruleLine,
  stateOf,
  statusLine,
  undoneFields,
  unplacedLine,
} from './automations'

describe('automations', () => {
  it('reads a stored time on the Indian clock whatever the device zone', () => {
    expect(istWhen('2026-12-08T03:50:00+00:00')).toBe('Tue 08 Dec 2026, 09:20')
    expect(istClock('2026-12-07T18:45:00+00:00')).toBe('00:15')
  })

  it('says done for a one-time routine off after its time, and puts it last', () => {
    const done = routine(1, { name: 'Expiry', done: true, enabled: false, next_at: null })
    const paused = routine(2, { name: 'Close', enabled: false, next_at: null })
    const failing = routine(3, { name: 'Tape', failures: 3 })
    const on = routine(4, { name: 'Open' })
    const waiting = routine(5, { name: 'Plan', waiting: true, next_at: null })

    expect([done, paused, failing, on, waiting].map(stateOf)).toEqual([
      'done',
      'paused',
      'needs-you',
      'on',
      'waiting',
    ])
    expect(ordered([done, paused, failing, on, waiting]).map(({ name }) => name)).toEqual([
      'Tape',
      'Plan',
      'Open',
      'Close',
      'Expiry',
    ])
    expect(statusLine(waiting)).toBe('Waiting to start')
  })

  it('says when it runs next, how many runs are left and that it reached its limit', () => {
    expect(statusLine(routine(1, { runs_left: 2 }))).toBe(
      'On · next Tue 08 Dec 2026, 09:20 · 2 runs left'
    )
    expect(statusLine(routine(1, { ai_runs_today: 24 }))).toContain(
      'reached its AI run limit today'
    )
    expect(statusLine(routine(1, { trigger: 'webhook', schedule: null, next_at: null }))).toBe(
      'On · last Mon 07 Dec 2026, 09:20'
    )
    expect(
      statusLine(routine(1, { trigger: 'webhook', schedule: null, next_at: null, last_run: null }))
    ).toBe('On')
    expect(statusLine(routine(1, { enabled: false, next_at: null }))).toBe('Paused')
  })

  it('names the day a calendar entry falls on', () => {
    expect(dayName('2026-12-14')).toBe('Mon 14 Dec')
  })

  it('pages the calendar no further than the server shows a week from', () => {
    expect(hasNextWeek('2026-12-07', '2026-12-08')).toBe(true)
    expect(hasNextWeek('2027-11-29', '2026-12-08')).toBe(true)
    expect(hasNextWeek('2027-12-06', '2026-12-08')).toBe(false)
  })

  it('warns of a routine that comes due more often than its limit, and offers no raise', () => {
    const busy = routine(1, { name: 'Tape', runs_per_day: 376, ai_runs_per_day: 24 })
    const capped = routine(2, { name: 'Open', ai_runs_today: 24, ai_runs_per_day: 24 })
    const both = routine(3, { name: 'Scan', runs_per_day: 376, ai_runs_today: 24 })
    const paused = routine(4, { runs_per_day: 376, enabled: false })

    const warnings = limitWarnings([busy, capped, both, paused])

    expect(warnings.map(({ routine: { id }, reason }) => [id, reason])).toEqual([
      [1, 'comes-due'],
      [2, 'reached'],
      [3, 'comes-due'],
    ])
    expect(warnings[0]?.message).toBe(
      'Tape comes due up to 376 times a day, more than its limit of 24 AI runs a day, so runs past the limit are skipped.'
    )
    expect(warnings[1]?.message).toBe(
      'Open reached its limit of 24 AI runs today, so its other runs today are skipped. It runs again tomorrow.'
    )
    expect(warnings[2]?.message).toMatch(
      /runs past the limit are skipped\. It reached the limit today\.$/
    )
    expect(warnings.every((warning) => !('raiseTo' in warning))).toBe(true)
  })

  it('counts weeks from Monday and names a week across months', () => {
    expect(mondayOf('2026-12-10')).toBe('2026-12-07')
    expect(mondayOf('2026-12-07')).toBe('2026-12-07')
    expect(addDays('2026-12-28', 6)).toBe('2027-01-03')
    expect(rangeLabel('2026-12-07', '2026-12-13')).toBe('7 to 13 Dec 2026')
    expect(rangeLabel('2026-12-28', '2027-01-03')).toBe('28 Dec 2026 to 3 Jan 2027')
  })

  it('shows the trading session at least, widened to every time in view', () => {
    expect(hourSpan([])).toEqual({ first: 9, last: 16 })
    expect(
      hourSpan([
        {
          routine_id: 1,
          date: '2026-12-08',
          times: ['2026-12-08T01:30:00+00:00'],
          count: 2,
          last: '2026-12-08T15:00:00+00:00',
          skipped: 3,
          skipped_from: '2026-12-08T15:30:00+00:00',
          skipped_until: '2026-12-08T16:30:00+00:00',
        },
      ])
    ).toEqual({ first: 7, last: 23 })
  })

  it('reads whose automations an address names, every bot when it names none', () => {
    expect(botOfAddress(undefined)).toBe('all')
    expect(botOfAddress('all')).toBe('all')
    expect(botOfAddress('builtin')).toBe('builtin')
    expect(botOfAddress('7')).toBe(7)
    expect(botOfAddress('seven')).toBeNull()
    expect(automationsPath('all')).toBe('/agent/automations/all')
    expect(automationsPath(7)).toBe('/agent/automations/7')
    expect(botOfRoutine(routine(1, { bot_id: null }))).toBe('builtin')
    expect(botOfRoutine(routine(1, { bot_id: 7 }))).toBe(7)
  })

  it("addresses one routine's card, and reads that address back", () => {
    expect(routinePath('builtin', 5)).toBe('/agent/automations/builtin?routine=5')
    expect(routinePath(7, 6)).toBe('/agent/automations/7?routine=6')
    expect(routineOfAddress(new URLSearchParams('routine=6'))).toBe(6)
    expect(routineOfAddress(new URLSearchParams('routine=six'))).toBeNull()
    expect(routineOfAddress(new URLSearchParams(''))).toBeNull()
  })

  it('names what runs in the list, and a code routine that places orders', () => {
    const trading = { web_search: false, trading_enabled: true, may_trade: true }
    const code = routine(1, { kind: 'code', code: 'print(1)', described: 'Weekdays at 09:20 IST' })

    expect(ruleLine(code)).toBe('Code, weekdays at 09:20 IST')
    expect(ruleLine({ ...code, code_approved: true, options: trading })).toBe(
      'Code, weekdays at 09:20 IST. Places orders'
    )
    expect(ruleLine({ ...code, options: trading })).toBe('Code, weekdays at 09:20 IST')
    expect(ruleLine({ ...code, kind: 'check' })).toBe('Check then AI, weekdays at 09:20 IST')
    expect(ruleLine(routine(2, { described: 'Daily', options: trading }))).toBe(
      'Daily. Trades on its own'
    )
    expect(
      ruleLine(routine(3, { described: 'Daily', options: { ...trading, trading_enabled: false } }))
    ).toBe('Daily')
  })

  it('names a code or check change that undo puts back', () => {
    expect(undoneFields(['code', 'check_spec', 'approved_code'])).toBe('its code and check')
  })

  it('says how a run reported and how each channel took it, a quiet run as nothing new', () => {
    expect(reportLines(routineRun({ report: 'quiet' }))).toEqual([
      { text: 'Checked, nothing new', failed: false },
    ])
    expect(
      reportLines(
        routineRun({
          report: 'posted',
          sent: { telegram: 'delivered', slack: 'Slack refused the message.' },
        })
      )
    ).toEqual([
      { text: 'Reported in the chat', failed: false },
      { text: 'Sent to Telegram', failed: false },
      { text: 'Not sent to Slack: Slack refused the message.', failed: true },
    ])
    expect(reportLines(routineRun({ report: 'none' }))).toEqual([])
  })

  it('says where results go: its results chat when it reports apart, and the channels', () => {
    expect(reportWords(routine(1))).toEqual(["Reports to the bot's chat", 'Sends nowhere else'])
    expect(
      reportWords(
        routine(2, {
          reports_apart: true,
          options: { web_search: true, trading_enabled: false, send_to: ['whatsapp', 'discord'] },
        })
      )
    ).toEqual(['Reports to its results chat', 'Also sends to WhatsApp, Discord'])
  })

  it('says whether Slack and Discord are the direct message or the alert channel', () => {
    const options = {
      web_search: true,
      trading_enabled: false,
      send_to: ['telegram', 'slack', 'discord'] satisfies ReportChannel[],
      send_places: { slack: 'direct', discord: 'webhook' } satisfies SendPlaces,
    }
    expect(reportWords(routine(3, { options }))[1]).toBe(
      'Also sends to Telegram, Slack (direct message), Discord (alert channel)'
    )
    expect(alsoSentLine(options.send_to, options.send_places)).toBe(
      'Also sent to Telegram, Slack (direct message) and Discord (alert channel).'
    )
  })

  it('says that nothing is sent to a Slack or Discord whose place is not on record', () => {
    const send_to: ReportChannel[] = ['telegram', 'slack', 'discord']
    const options = { web_search: true, trading_enabled: false, send_to }

    expect(
      unplacedLine({ options: { ...options, send_places: { discord: 'webhook' } } })
    ).toContain('Nothing is sent to Slack:')
    expect(unplacedLine({ options })).toContain('Nothing is sent to Slack and Discord:')
    expect(
      unplacedLine({
        options: { ...options, send_places: { slack: 'direct', discord: 'webhook' } },
      })
    ).toBeNull()
    expect(unplacedLine({ options: { ...options, send_to: ['telegram'] } })).toBeNull()
  })
})
