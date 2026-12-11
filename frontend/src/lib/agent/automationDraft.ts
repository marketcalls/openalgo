import type {
  ReportChannel,
  Routine,
  RoutineCheck,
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

/** What each run does: a turn of its bot, its own Python, or a check that wakes the bot. */
export type RunKind = Routine['kind']

export const RUN_KINDS: ReadonlyArray<{ kind: RunKind; label: string; hint: string }> = [
  {
    kind: 'code',
    label: 'Code',
    hint: 'Python runs on its own, no AI. What it prints is sent to you.',
  },
  {
    kind: 'ai',
    label: 'AI',
    hint: 'The bot does the task each run: judgement, news, web research.',
  },
  {
    kind: 'check',
    label: 'Check then AI',
    hint: 'A free check runs first; the bot wakes only when it finds something.',
  },
]

/** What a check runs: Python, or a page whose words it watches. */
export type CheckType = RoutineCheck['type']

/** Seconds a run's Python may take when none is set, and the most the server allows. */
export const TIME_LIMIT = 60
export const MIN_TIME_LIMIT = 5
export const MAX_TIME_LIMIT = 900
/** Order calls one run may make, each leg of a basket counted as one. */
export const ORDER_CALLS = 10
/** How late a scheduled run may start and still trade on its own, or place orders from its code. */
export const ON_TIME_MINUTES = 5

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
  /** The Python of a code routine, or of a check that runs code. */
  code: string
  checkType: CheckType
  /** The page a check watches. */
  url: string
  /** Seconds its Python may run; 0 for {@link TIME_LIMIT}. */
  timeLimit: number
  /** A code routine's one trading switch: its scheduled runs place orders. */
  placesOrders: boolean
  /** The channels its results also go to. */
  sendTo: ReportChannel[]
  /** The chat its results report into: the bot's, its own results chat, or a chat's id. */
  reportTo: 'main' | 'results' | number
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
    code: '',
    checkType: 'url',
    url: '',
    timeLimit: 0,
    placesOrders: false,
    sendTo: [],
    reportTo: 'main',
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
    code: routine.code ?? '',
    checkType: routine.check?.type ?? fresh.checkType,
    url: routine.check?.type === 'url' ? routine.check.url : '',
    timeLimit: routine.time_limit ?? 0,
    placesOrders: routine.kind === 'code' && options.may_trade === true,
    sendTo: options.send_to ?? [],
    reportTo: options.report_to ?? 'main',
    ...(schedule ? scheduleDraft(schedule, now) : {}),
  }
}

/** When the draft's runs start: a check runs on a schedule only. */
export function triggerOf(draft: AutomationDraft): RoutineTrigger {
  return draft.runKind === 'check' ? 'schedule' : draft.trigger
}

/** Whether the draft's runs run Python: a code routine, or a check that runs code. */
export function runsCode(draft: AutomationDraft): boolean {
  return draft.runKind === 'code' || (draft.runKind === 'check' && draft.checkType === 'code')
}

/** Whether the draft's code would place orders: a scheduled code routine with Places orders on. */
export function placesOrders(draft: AutomationDraft): boolean {
  return draft.runKind === 'code' && draft.trigger === 'schedule' && draft.placesOrders
}

/**
 * Whether saving needs the trader to confirm the code first: it would place
 * orders, and the code is new or not yet confirmed as it is.
 */
export function confirmsCode(routine: Routine | null, draft: AutomationDraft): boolean {
  if (!placesOrders(draft)) return false
  return !routine || !routine.code_approved || routine.code !== draft.code
}

/**
 * Whether the draft's runs would trade on their own: a scheduled AI routine
 * that may offer orders. The turn a check wakes never does; its orders wait for you.
 */
export function tradesAlone(draft: AutomationDraft): boolean {
  return (
    draft.runKind === 'ai' && triggerOf(draft) === 'schedule' && draft.trading && draft.tradesAlone
  )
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

function optionsOf(draft: AutomationDraft): RoutineValues['options'] {
  const reporting = { send_to: draft.sendTo, report_to: draft.reportTo }
  if (draft.runKind === 'code') {
    const places = placesOrders(draft)
    return {
      web_search: false,
      trading_enabled: places,
      ...(places ? { may_trade: true } : {}),
      ...reporting,
    }
  }
  return {
    web_search: draft.webSearch,
    trading_enabled: draft.trading,
    ...(tradesAlone(draft) ? { may_trade: true } : {}),
    ...reporting,
  }
}

function kindValues(draft: AutomationDraft): RoutineValues {
  const timeLimit = draft.timeLimit > 0 ? draft.timeLimit : null
  if (draft.runKind === 'code') return { code: draft.code, time_limit: timeLimit }
  if (draft.runKind !== 'check') return {}
  if (draft.checkType === 'url') return { check: { type: 'url', url: draft.url.trim() } }
  return { check: { type: 'code' }, code: draft.code, time_limit: timeLimit }
}

/** Everything the draft saves, as a new routine is made. */
export function valuesOf(draft: AutomationDraft): RoutineValues {
  const values: RoutineValues = {
    name: draft.name.trim(),
    task: draft.task.trim(),
    trigger: triggerOf(draft),
    kind: draft.runKind,
    ...kindValues(draft),
    options: optionsOf(draft),
    ai_runs_per_day: draft.aiRunsPerDay,
  }
  if (values.trigger === 'event') {
    return { ...values, event: { on: draft.eventOn, symbol: draft.symbol.trim().toUpperCase() } }
  }
  if (values.trigger === 'webhook') return values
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
  if (after.code !== before.code) changes.code = after.code
  if (!same(after.check, before.check)) changes.check = after.check
  if (after.time_limit !== before.time_limit) changes.time_limit = after.time_limit
  if (after.ai_runs_per_day !== routine.ai_runs_per_day) {
    changes.ai_runs_per_day = after.ai_runs_per_day
  }
  if (changes.schedule && routine.done) changes.enabled = true
  return changes
}

const NO_CODE = 'Write the code it runs.'

/** What saving the draft does: refuse it, close with nothing to save, ask to confirm its code, or save. */
export type SaveStep =
  | { step: 'refuse'; message: string }
  | { step: 'nothing' }
  | { step: 'confirm'; values: RoutineValues }
  | { step: 'save'; values: RoutineValues }

export function saveStep(routine: Routine | null, draft: AutomationDraft): SaveStep {
  if (runsCode(draft) && !draft.code.trim()) return { step: 'refuse', message: NO_CODE }
  const values = routine ? changesOf(routine, draft) : valuesOf(draft)
  if (Object.keys(values).length === 0) return { step: 'nothing' }
  return { step: confirmsCode(routine, draft) ? 'confirm' : 'save', values }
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
