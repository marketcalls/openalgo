import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import {
  agentErrorMessage,
  agentQueryKeys,
  createRoutine,
  deleteRoutine,
  listRoutines,
  previewSchedule,
  type Routine,
  type RoutineBotRef,
  type RoutineEventName,
  type RoutineRun,
  type RoutineRunSource,
  type RoutineRunStatus,
  type RoutineSchedule,
  type RoutineScheduleWords,
  type RoutineTrigger,
  type RoutineValues,
  replaceRoutineAddress,
  runRoutine,
  type SchedulePreview,
  updateRoutine,
} from '@/api/agent'

export const WEEKDAYS = '12345'
/** The ISO weekday digit of each day the form offers, Monday first. */
export const DAYS = [
  { day: '1', name: 'Mon' },
  { day: '2', name: 'Tue' },
  { day: '3', name: 'Wed' },
  { day: '4', name: 'Thu' },
  { day: '5', name: 'Fri' },
  { day: '6', name: 'Sat' },
  { day: '7', name: 'Sun' },
] as const
export const MIN_EVERY = 1
export const MAX_EVERY = 720
export const MAX_AI_RUNS_PER_DAY = 1440
export const AI_RUNS_PER_DAY = 24
/** The longest schedule in words the server reads. */
export const SCHEDULE_TEXT_CHARS = 200
const PREVIEW_DELAY_MS = 400

export const RUN_STATUS: Record<RoutineRunStatus, string> = {
  waiting: 'Waiting to start',
  starting: 'Starting',
  started: 'Ran',
  failed: 'Could not start',
  missed: 'Missed',
  skipped: 'Skipped',
}

/** How a run came, after its time; nothing for a scheduled one. */
export const RUN_SOURCE: Record<RoutineRunSource, string> = {
  schedule: '',
  manual: ', by hand',
  webhook: ', by its webhook',
  event: ', by an event',
}

/** The events an event routine can wait for, as the form offers them. */
export const EVENTS: { on: RoutineEventName; label: string }[] = [
  { on: 'order_rejected', label: 'An order of yours is rejected' },
  { on: 'order_filled', label: 'An order of yours fills' },
  { on: 'order_cancelled', label: 'An order of yours is cancelled' },
  { on: 'order_placed', label: 'An order of yours is placed' },
  { on: 'position_closed', label: 'An order to close a position is placed' },
]

/** How the form asks when: three kinds by fields, or `custom` in words or cron. */
export type DraftKind = 'daily' | 'interval' | 'once' | 'custom'

/** What the routine form edits; `date` is used by a one-time routine only. */
export interface RoutineDraft {
  name: string
  task: string
  trigger: RoutineTrigger
  kind: DraftKind
  date: string
  time: string
  days: string
  everyMinutes: number
  until: string
  tradingDays: boolean
  /** A `custom` schedule as typed. */
  text: string
  /** A stored schedule's repeat, kept when it is saved again; 0 for none. */
  repeat: number
  aiRunsPerDay: number
  eventOn: RoutineEventName
  symbol: string
  webSearch: boolean
  trading: boolean
  tradesAlone: boolean
}

const IST_DAY = new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Kolkata' })

/** Today's date in IST as `YYYY-MM-DD`. */
export function istToday(now: Date = new Date()): string {
  return IST_DAY.format(now)
}

export function newDraft(now: Date = new Date()): RoutineDraft {
  return {
    name: '',
    task: '',
    trigger: 'schedule',
    kind: 'daily',
    date: istToday(now),
    time: '09:20',
    days: WEEKDAYS,
    everyMinutes: 15,
    until: '15:30',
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

export function draftOf(routine: Routine, now: Date = new Date()): RoutineDraft {
  const fresh = newDraft(now)
  const { schedule, event, options } = routine
  const draft: RoutineDraft = {
    ...fresh,
    name: routine.name,
    task: routine.task,
    trigger: routine.trigger,
    eventOn: event?.on ?? fresh.eventOn,
    symbol: event?.symbol ?? '',
    webSearch: options.web_search,
    trading: options.trading_enabled,
    tradesAlone: options.may_trade === true,
    aiRunsPerDay: routine.ai_runs_per_day,
  }
  if (!schedule) return draft
  const repeat = schedule.repeat ?? 0
  if (schedule.kind === 'cron') {
    const cron = schedule.cron ?? ''
    return {
      ...draft,
      kind: 'custom',
      text: repeat > 0 ? `${cron}, ${repeat} times` : cron,
      tradingDays: schedule.trading_days,
    }
  }
  const [date, time] =
    schedule.kind === 'once' ? schedule.at.split(' ') : [istToday(now), schedule.at]
  return {
    ...draft,
    kind: schedule.kind,
    date: date ?? fresh.date,
    time: time ?? fresh.time,
    days: schedule.days || WEEKDAYS,
    everyMinutes: schedule.every_minutes ?? fresh.everyMinutes,
    until: schedule.until ?? fresh.until,
    tradingDays: schedule.trading_days,
    repeat,
  }
}

/** Whether the draft's runs would trade on its own: a scheduled routine that may offer orders. */
export function tradesAlone(draft: RoutineDraft): boolean {
  return draft.trigger === 'schedule' && draft.trading && draft.tradesAlone
}

/** The schedule the draft would save: its fields, or its words with the trading-day switch. */
export function scheduleOf(draft: RoutineDraft): Partial<RoutineSchedule> | RoutineScheduleWords {
  if (draft.kind === 'custom') {
    return { text: draft.text.trim(), trading_days: draft.tradingDays }
  }
  const interval = draft.kind === 'interval'
  return {
    kind: draft.kind,
    at: draft.kind === 'once' ? `${draft.date} ${draft.time}` : draft.time,
    days: draft.kind === 'once' ? '' : draft.days,
    every_minutes: interval ? draft.everyMinutes : null,
    until: interval ? draft.until : null,
    trading_days: draft.kind !== 'once' && draft.tradingDays,
    ...(draft.repeat > 0 && draft.kind !== 'once' ? { repeat: draft.repeat } : {}),
  }
}

export function valuesOf(draft: RoutineDraft): RoutineValues {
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

/** Turns weekday `day` (`1` Monday to `7` Sunday) on or off in `days`, kept in order. */
export function toggledDay(days: string, day: string): string {
  const chosen = new Set(days)
  if (chosen.has(day)) chosen.delete(day)
  else chosen.add(day)
  return [...chosen].sort().join('')
}

/** A routine's state when it has no next time: paused, done, waiting for its trigger, or nothing ahead. */
export function idleLabel(routine: Routine): string {
  if (!routine.enabled) {
    const ranOnce = routine.schedule?.kind === 'once' && routine.last_run !== null
    return ranOnce || routine.runs_left === 0 ? 'Done' : 'Paused'
  }
  if (routine.trigger === 'webhook') return 'Waiting for a call'
  if (routine.trigger === 'event') return 'Waiting for the event'
  return 'Nothing ahead'
}

/** Whether the routine reached its daily limit on AI runs today. */
export function reachedLimit(routine: Routine): boolean {
  return routine.ai_runs_today !== null && routine.ai_runs_today >= routine.ai_runs_per_day
}

/** How often a previewed schedule runs, against the draft's daily limit on AI runs. */
export function runsPerDayLabel(preview: SchedulePreview, limit: number): string {
  if (preview.schedule.kind === 'once') return 'Runs once.'
  const most = preview.runs_per_day
  const runs = most === 1 ? 'once a day' : `up to ${most} times a day`
  if (most <= limit) return `Comes due ${runs}.`
  return `Comes due ${runs}, so after ${limit} AI runs a day the rest of that day's are skipped.`
}

function useSettled<T>(value: T, delayMs: number): T {
  const [settled, setSettled] = useState(value)
  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), delayMs)
    return () => clearTimeout(timer)
  }, [value, delayMs])
  return settled
}

export type SchedulePreviewState =
  | { state: 'idle' }
  | { state: 'shown'; preview: SchedulePreview }
  | { state: 'refused'; message: string }

/** The server's reading of a schedule being typed, once the typing pauses; idle for null. */
export function useSchedulePreview(
  schedule: Partial<RoutineSchedule> | RoutineScheduleWords | null
): SchedulePreviewState {
  const key = useSettled(schedule === null ? '' : JSON.stringify(schedule), PREVIEW_DELAY_MS)
  const preview = useQuery({
    queryKey: agentQueryKeys.schedulePreview(key),
    queryFn: () => previewSchedule(JSON.parse(key)),
    enabled: key !== '',
    retry: false,
    staleTime: 30_000,
    placeholderData: keepPreviousData,
  })
  if (key === '') return { state: 'idle' }
  if (preview.isError) {
    return { state: 'refused', message: agentErrorMessage(preview.error, 'Could not read it') }
  }
  return preview.data ? { state: 'shown', preview: preview.data } : { state: 'idle' }
}

const NONE: Routine[] = []

function routinesQuery(bot: RoutineBotRef) {
  return { queryKey: agentQueryKeys.botRoutines(bot), queryFn: () => listRoutines(bot) }
}

/** How many of a bot's routines are on; null until they are read. */
export function useRoutinesOn(bot: RoutineBotRef): number | null {
  const { data } = useQuery(routinesQuery(bot))
  return data ? data.filter((routine) => routine.enabled).length : null
}

export interface UseRoutinesResult {
  items: Routine[]
  loading: boolean
  error: string | null
  setEnabled: (routine: Routine, enabled: boolean) => void
  remove: (routine: Routine, onDone: () => void) => void
  save: (
    routine: Routine | null,
    values: RoutineValues,
    handlers: { onSaved: (saved: Routine) => void; onError: (message: string) => void }
  ) => void
  saving: boolean
  runNow: (routine: Routine, onStarted: (run: RoutineRun) => void) => void
  running: number | null
  replaceAddress: (routine: Routine, onReplaced: (address: string) => void) => void
  replacing: number | null
}

/** A bot's routines, kept current by the `agent_routines` event. */
export function useRoutines(bot: RoutineBotRef): UseRoutinesResult {
  const client = useQueryClient()
  const [error, setError] = useState<string | null>(null)
  const listing = useQuery(routinesQuery(bot))
  const refresh = () => client.invalidateQueries({ queryKey: agentQueryKeys.routines() })
  const failed = (fallback: string) => (failure: unknown) =>
    setError(agentErrorMessage(failure, fallback))

  const toggle = useMutation({
    mutationFn: ({ routine, enabled }: { routine: Routine; enabled: boolean }) =>
      updateRoutine(routine.id, { enabled }),
    onMutate: () => setError(null),
    onError: failed('Could not change the routine'),
    onSettled: refresh,
  })
  const drop = useMutation({
    mutationFn: (routine: Routine) => deleteRoutine(routine.id),
    onMutate: () => setError(null),
    onError: failed('Could not delete the routine'),
    onSettled: refresh,
  })
  const store = useMutation({
    mutationFn: ({ routine, values }: { routine: Routine | null; values: RoutineValues }) =>
      routine ? updateRoutine(routine.id, values) : createRoutine(bot, values),
    onSettled: refresh,
  })
  const start = useMutation({
    mutationFn: (routine: Routine) => runRoutine(routine.id),
    onMutate: () => setError(null),
    onError: failed('Could not start the run'),
    onSettled: refresh,
  })
  const readdress = useMutation({
    mutationFn: (routine: Routine) => replaceRoutineAddress(routine.id),
    onMutate: () => setError(null),
    onError: failed('Could not replace the address'),
    onSettled: refresh,
  })

  return {
    items: listing.data ?? NONE,
    loading: listing.isPending,
    error:
      error ??
      (listing.isError ? agentErrorMessage(listing.error, 'Could not load routines') : null),
    setEnabled: (routine, enabled) => toggle.mutate({ routine, enabled }),
    remove: (routine, onDone) => drop.mutate(routine, { onSuccess: onDone }),
    save: (routine, values, { onSaved, onError }) =>
      store.mutate(
        { routine, values },
        {
          onSuccess: onSaved,
          onError: (failure) => onError(agentErrorMessage(failure, 'Could not save the routine')),
        }
      ),
    saving: store.isPending,
    runNow: (routine, onStarted) => start.mutate(routine, { onSuccess: onStarted }),
    running: start.isPending ? (start.variables?.id ?? null) : null,
    replaceAddress: (routine, onReplaced) => readdress.mutate(routine, { onSuccess: onReplaced }),
    replacing: readdress.isPending ? (readdress.variables?.id ?? null) : null,
  }
}
