import type {
  Routine,
  RoutineEventName,
  RoutineSchedule,
  RoutineScheduleWords,
  RoutineTrigger,
  RoutineValues,
} from '@/api/agent'
import { AI_RUNS_PER_DAY, istToday, WEEKDAYS } from './routines'

/** How the editor asks when: a preset by its fields, or `custom` in words or cron. */
export type Preset = 'interval' | 'daily' | 'weekly' | 'monthly' | 'yearly' | 'once' | 'custom'

export const PRESETS: ReadonlyArray<{ preset: Preset; label: string }> = [
  { preset: 'interval', label: 'Every N minutes' },
  { preset: 'daily', label: 'Daily' },
  { preset: 'weekly', label: 'Weekly' },
  { preset: 'monthly', label: 'Monthly' },
  { preset: 'yearly', label: 'Yearly' },
  { preset: 'once', label: 'One time' },
  { preset: 'custom', label: 'Custom' },
]

/** What each run does. A turn of its bot is the only kind so far. */
export type RunKind = Routine['kind']

export const EVERY_DAY = '1234567'
/** A cron line's day of the month for the month's last day, whatever its length. */
export const LAST_DAY = 'L'
/** Days of the month every month has; a later one skips the months without it. */
export const SHORTEST_MONTH = 28
export const MONTHS = [
  'Jan',
  'Feb',
  'Mar',
  'Apr',
  'May',
  'Jun',
  'Jul',
  'Aug',
  'Sep',
  'Oct',
  'Nov',
  'Dec',
] as const

/** What the automation editor edits. `date` is for a one-time schedule only. */
export interface AutomationDraft {
  name: string
  task: string
  trigger: RoutineTrigger
  runKind: RunKind
  preset: Preset
  date: string
  /** `HH:MM` IST: the time of day, or where an every-N-minutes window starts. */
  time: string
  /** `HH:MM` IST where an every-N-minutes window ends. */
  until: string
  everyMinutes: number
  /** ISO weekday digits for every N minutes and weekly. */
  days: string
  /** `1` to `31`, or {@link LAST_DAY}. */
  monthDay: string
  /** `1` January to `12` December, for yearly. */
  month: number
  tradingDays: boolean
  /** A custom schedule as typed. */
  text: string
  /** Runs before it stops; 0 for no end. */
  repeat: number
  aiRunsPerDay: number
  eventOn: RoutineEventName
  symbol: string
  webSearch: boolean
  trading: boolean
  tradesAlone: boolean
}

export function newDraft(now: Date = new Date()): AutomationDraft {
  return {
    name: '',
    task: '',
    trigger: 'schedule',
    runKind: 'ai',
    preset: 'weekly',
    date: istToday(now),
    time: '09:20',
    until: '15:30',
    everyMinutes: 15,
    days: WEEKDAYS,
    monthDay: '1',
    month: 1,
    tradingDays: true,
    text: '',
    repeat: 0,
    aiRunsPerDay: AI_RUNS_PER_DAY,
    eventOn: 'order_rejected',
    symbol: '',
    webSearch: true,
    trading: false,
    tradesAlone: false,
  }
}

const MONTHLY = /^(\d{1,2}) (\d{1,2}) (\d{1,2}|L) \* \*$/
const YEARLY = /^(\d{1,2}) (\d{1,2}) (\d{1,2}|L) (\d{1,2}|[A-Z]{3}) \*$/

const pad = (value: number | string) => String(value).padStart(2, '0')

function monthNumber(field: string): number | null {
  const named = MONTHS.findIndex((name) => name.toUpperCase() === field)
  const month = named >= 0 ? named + 1 : Number(field)
  return Number.isInteger(month) && month >= 1 && month <= 12 ? month : null
}

/** A cron line the monthly or yearly preset wrote, read back into its fields; null for any other. */
function cronPreset(line: string): Partial<AutomationDraft> | null {
  const monthly = MONTHLY.exec(line)
  const yearly = monthly ? null : YEARLY.exec(line)
  const parts = monthly ?? yearly
  if (!parts) return null
  const [, minute, hour, day] = parts
  if (Number(minute) > 59 || Number(hour) > 23) return null
  if (day !== LAST_DAY && (Number(day) < 1 || Number(day) > 31)) return null
  const time = `${pad(hour ?? '')}:${pad(minute ?? '')}`
  if (monthly) return { preset: 'monthly', time, monthDay: String(Number(day) || LAST_DAY) }
  const month = monthNumber(yearly?.[4] ?? '')
  if (month === null) return null
  return { preset: 'yearly', time, month, monthDay: String(Number(day) || LAST_DAY) }
}

function scheduleDraft(schedule: RoutineSchedule, now: Date): Partial<AutomationDraft> {
  const shared = { tradingDays: schedule.trading_days, repeat: schedule.repeat ?? 0 }
  if (schedule.kind === 'cron') {
    const line = schedule.cron ?? ''
    return { ...shared, ...(cronPreset(line) ?? { preset: 'custom', text: line }) }
  }
  if (schedule.kind === 'once') {
    const [date, time] = schedule.at.split(' ')
    return { ...shared, preset: 'once', date: date ?? istToday(now), time: time ?? '09:20' }
  }
  const days = schedule.days || EVERY_DAY
  if (schedule.kind === 'interval') {
    return {
      ...shared,
      preset: 'interval',
      time: schedule.at,
      until: schedule.until || '15:30',
      everyMinutes: schedule.every_minutes || 15,
      days,
    }
  }
  return { ...shared, preset: days === EVERY_DAY ? 'daily' : 'weekly', time: schedule.at, days }
}

/** A stored routine in the editor's fields; a schedule no preset wrote opens as custom. */
export function draftOf(routine: Routine, now: Date = new Date()): AutomationDraft {
  const fresh = newDraft(now)
  const { event, options, schedule } = routine
  return {
    ...fresh,
    name: routine.name,
    task: routine.task,
    trigger: routine.trigger,
    runKind: routine.kind,
    eventOn: event?.on ?? fresh.eventOn,
    symbol: event?.symbol ?? '',
    webSearch: options.web_search,
    trading: options.trading_enabled,
    tradesAlone: options.may_trade === true,
    aiRunsPerDay: routine.ai_runs_per_day,
    ...(schedule ? scheduleDraft(schedule, now) : {}),
  }
}

/** Whether the draft's runs would trade on their own: a scheduled routine that may offer orders. */
export function tradesAlone(draft: AutomationDraft): boolean {
  return draft.trigger === 'schedule' && draft.trading && draft.tradesAlone
}

function cronOf(draft: AutomationDraft, month: string): string {
  const [hour, minute] = draft.time.split(':').map(Number)
  return `${minute ?? 0} ${hour ?? 0} ${draft.monthDay} ${month} *`
}

/** The schedule the draft would save: its preset's fields, or its words. */
export function scheduleOf(
  draft: AutomationDraft
): Partial<RoutineSchedule> | RoutineScheduleWords {
  const repeat = draft.repeat > 0 ? { repeat: draft.repeat } : {}
  const trading_days = draft.tradingDays
  switch (draft.preset) {
    case 'once':
      return { kind: 'once', at: `${draft.date} ${draft.time}` }
    case 'custom':
      return { text: draft.text.trim(), trading_days, ...repeat }
    case 'monthly':
      return { kind: 'cron', cron: cronOf(draft, '*'), trading_days, ...repeat }
    case 'yearly':
      return { kind: 'cron', cron: cronOf(draft, String(draft.month)), trading_days, ...repeat }
    case 'interval':
      return {
        kind: 'interval',
        at: draft.time,
        until: draft.until,
        every_minutes: draft.everyMinutes,
        days: draft.days,
        trading_days,
        ...repeat,
      }
    default:
      return {
        kind: 'daily',
        at: draft.time,
        days: draft.preset === 'daily' ? EVERY_DAY : draft.days,
        trading_days,
        ...repeat,
      }
  }
}

/** Everything the draft saves, as a new routine is made. */
export function valuesOf(draft: AutomationDraft): RoutineValues {
  const values: RoutineValues = {
    name: draft.name.trim(),
    task: draft.task.trim(),
    trigger: draft.trigger,
    options: {
      web_search: draft.webSearch,
      trading_enabled: draft.trading,
      ...(tradesAlone(draft) ? { may_trade: true } : {}),
    },
    ai_runs_per_day: draft.aiRunsPerDay,
  }
  if (draft.trigger === 'event') {
    return { ...values, event: { on: draft.eventOn, symbol: draft.symbol.trim().toUpperCase() } }
  }
  if (draft.trigger === 'webhook') return values
  return { ...values, schedule: scheduleOf(draft) }
}

const same = (left: unknown, right: unknown) => JSON.stringify(left) === JSON.stringify(right)

/**
 * Only what the draft changed in `routine`. A schedule left alone is not
 * sent, so renaming a routine or editing its task keeps its schedule exactly
 * as stored, and a one-time routine that is done turns on again when it gets
 * a new time.
 */
export function changesOf(routine: Routine, draft: AutomationDraft): RoutineValues {
  const before = valuesOf(draftOf(routine))
  const after = valuesOf(draft)
  const changes: RoutineValues = {}
  if (after.name !== routine.name) changes.name = after.name
  if (after.task !== routine.task) changes.task = after.task
  if (!same(after.schedule, before.schedule)) changes.schedule = after.schedule
  if (!same(after.event, before.event)) changes.event = after.event
  if (!same(after.options, before.options)) changes.options = after.options
  if (after.ai_runs_per_day !== routine.ai_runs_per_day) {
    changes.ai_runs_per_day = after.ai_runs_per_day
  }
  if (changes.schedule && routine.done) changes.enabled = true
  return changes
}

/** Turns weekday `day` (`1` Monday to `7` Sunday) on or off in `days`, kept in order. */
export function toggledDay(days: string, day: string): string {
  const chosen = new Set(days)
  if (chosen.has(day)) chosen.delete(day)
  else chosen.add(day)
  return [...chosen].sort().join('')
}

/** Whether the preset repeats, so it takes the trading-day switch and a repeat count. */
export function recurs(preset: Preset): boolean {
  return preset !== 'once'
}

/** A monthly day some months lack: those months are skipped. */
export function skipsShortMonths(draft: AutomationDraft): boolean {
  return (
    draft.preset === 'monthly' &&
    draft.monthDay !== LAST_DAY &&
    Number(draft.monthDay) > SHORTEST_MONTH
  )
}
