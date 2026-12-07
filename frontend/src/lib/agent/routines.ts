import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import {
  agentErrorMessage,
  agentQueryKeys,
  createRoutine,
  deleteRoutine,
  listRoutines,
  type Routine,
  type RoutineBotRef,
  type RoutineKind,
  type RoutineRun,
  type RoutineRunStatus,
  type RoutineValues,
  runRoutine,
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
export const MIN_EVERY = 5
export const MAX_EVERY = 720

export const RUN_STATUS: Record<RoutineRunStatus, string> = {
  starting: 'Starting',
  started: 'Ran',
  failed: 'Could not start',
  missed: 'Missed',
  skipped: 'Skipped',
}

/** What the routine form edits; `date` is used by a one-time routine only. */
export interface RoutineDraft {
  name: string
  task: string
  kind: RoutineKind
  date: string
  time: string
  days: string
  everyMinutes: number
  until: string
  tradingDays: boolean
  webSearch: boolean
  trading: boolean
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
    kind: 'daily',
    date: istToday(now),
    time: '09:20',
    days: WEEKDAYS,
    everyMinutes: 15,
    until: '15:30',
    tradingDays: true,
    webSearch: true,
    trading: false,
  }
}

export function draftOf(routine: Routine, now: Date = new Date()): RoutineDraft {
  const { schedule, options } = routine
  const [date, time] =
    schedule.kind === 'once' ? schedule.at.split(' ') : [istToday(now), schedule.at]
  return {
    name: routine.name,
    task: routine.task,
    kind: schedule.kind,
    date: date ?? istToday(now),
    time: time ?? '09:20',
    days: schedule.days || WEEKDAYS,
    everyMinutes: schedule.every_minutes ?? 15,
    until: schedule.until ?? '15:30',
    tradingDays: schedule.trading_days,
    webSearch: options.web_search,
    trading: options.trading_enabled,
  }
}

export function valuesOf(draft: RoutineDraft): RoutineValues {
  const interval = draft.kind === 'interval'
  return {
    name: draft.name.trim(),
    task: draft.task.trim(),
    schedule: {
      kind: draft.kind,
      at: draft.kind === 'once' ? `${draft.date} ${draft.time}` : draft.time,
      days: draft.kind === 'once' ? '' : draft.days,
      every_minutes: interval ? draft.everyMinutes : null,
      until: interval ? draft.until : null,
      trading_days: draft.kind !== 'once' && draft.tradingDays,
    },
    options: { web_search: draft.webSearch, trading_enabled: draft.trading },
  }
}

/** Turns weekday `day` (`1` Monday to `7` Sunday) on or off in `days`, kept in order. */
export function toggledDay(days: string, day: string): string {
  const chosen = new Set(days)
  if (chosen.has(day)) chosen.delete(day)
  else chosen.add(day)
  return [...chosen].sort().join('')
}

/** A routine's state when it has no next time: paused, done, or nothing ahead. */
export function idleLabel(routine: Routine): string {
  if (routine.enabled) return 'Nothing ahead'
  return routine.schedule.kind === 'once' && routine.last_run ? 'Done' : 'Paused'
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
    handlers: { onSaved: () => void; onError: (message: string) => void }
  ) => void
  saving: boolean
  runNow: (routine: Routine, onStarted: (run: RoutineRun) => void) => void
  running: number | null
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
  }
}
