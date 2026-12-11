import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import {
  agentErrorMessage,
  agentQueryKeys,
  createRoutine,
  deleteRoutine,
  getConversation,
  listReportChannels,
  listRoutineRuns,
  listRoutines,
  previewSchedule,
  type ReportChannel,
  type Routine,
  type RoutineBotRef,
  type RoutineEventName,
  type RoutineRun,
  type RoutineRunSource,
  type RoutineRunStatus,
  type RoutineSchedule,
  type RoutineScheduleWords,
  type RoutineScope,
  type RoutineValues,
  replaceRoutineAddress,
  routineCalendar,
  runRoutine,
  type SchedulePreview,
  undoRoutineChange,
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
export const MAX_REPEAT = 1000
/** The longest schedule in words the server reads. */
export const SCHEDULE_TEXT_CHARS = 200
/** Runs in a row that could not start before the clock spaces out the next tries. */
export const FAILURES_BEFORE_SPACING = 3
/** How long after its time the clock still starts a run before recording it missed. */
export const LATE_LIMIT_HOURS = 12
const PREVIEW_DELAY_MS = 400

export const RUN_STATUS: Record<RoutineRunStatus, string> = {
  waiting: 'Waiting to start',
  starting: 'Starting',
  started: 'Ran',
  ran: 'Ran',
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

const IST_DAY = new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Kolkata' })

/** Today's date in IST as `YYYY-MM-DD`. */
export function istToday(now: Date = new Date()): string {
  return IST_DAY.format(now)
}

/** Whether the routine reached its daily limit on AI runs today. */
export function reachedLimit(routine: Routine): boolean {
  return routine.ai_runs_today !== null && routine.ai_runs_today >= routine.ai_runs_per_day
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

type ScheduleAsked = Partial<RoutineSchedule> | RoutineScheduleWords

function usePreviewOf(key: string): SchedulePreviewState {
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

/** The server's reading of a schedule being typed, once the typing pauses; idle for null. */
export function useSchedulePreview(schedule: ScheduleAsked | null): SchedulePreviewState {
  return usePreviewOf(
    useSettled(schedule === null ? '' : JSON.stringify(schedule), PREVIEW_DELAY_MS)
  )
}

const NONE: Routine[] = []
const NO_RUNS: RoutineRun[] = []

function routinesQuery(scope: RoutineScope) {
  return { queryKey: agentQueryKeys.botRoutines(scope), queryFn: () => listRoutines(scope) }
}

/** How many automations each bot has, by bot; null until they are read. */
export function useRoutineCounts(enabled: boolean): ReadonlyMap<RoutineBotRef, number> | null {
  const { data } = useQuery({ ...routinesQuery('all'), enabled })
  if (!data) return null
  const counts = new Map<RoutineBotRef, number>()
  for (const routine of data) {
    const bot = routine.bot_id ?? 'builtin'
    counts.set(bot, (counts.get(bot) ?? 0) + 1)
  }
  return counts
}

/** How many of a bot's routines are on; null until they are read. */
export function useRoutinesOn(bot: RoutineBotRef): number | null {
  const { data } = useQuery(routinesQuery(bot))
  return data ? data.filter((routine) => routine.enabled).length : null
}

/** A routine's newest runs, newest first. */
export function useRoutineRuns(id: number) {
  const runs = useQuery({
    queryKey: agentQueryKeys.routineRuns(id),
    queryFn: () => listRoutineRuns(id),
  })
  return {
    runs: runs.data ?? NO_RUNS,
    loading: runs.isPending,
    error: runs.isError ? agentErrorMessage(runs.error, 'Could not read its runs') : null,
  }
}

const NO_CHANNELS: ReportChannel[] = []

export interface ReportChannelsResult {
  /** The channels set up now; empty until they are read. */
  channels: ReportChannel[]
  loading: boolean
  /** Why they could not be read; null when they were. */
  error: string | null
  retry: () => void
}

/** The channels set up now, which a routine's "Also send to" may choose. */
export function useReportChannels(): ReportChannelsResult {
  const channels = useQuery({
    queryKey: agentQueryKeys.reportChannels(),
    queryFn: listReportChannels,
  })
  return {
    channels: channels.data ?? NO_CHANNELS,
    loading: channels.isPending,
    error: channels.isError
      ? agentErrorMessage(channels.error, 'Could not read which alert channels are set up')
      : null,
    retry: () => void channels.refetch(),
  }
}

/** The title of chat `id`; null for none, while it is read, or when it cannot be. */
export function useChatTitle(id: number | null): string | null {
  const chat = useQuery({
    queryKey: agentQueryKeys.conversation(id ?? 0),
    queryFn: () => getConversation(id ?? 0),
    enabled: id !== null,
    retry: false,
    staleTime: 60_000,
  })
  return id === null ? null : (chat.data?.conversation.title ?? null)
}

/** Where a bot's scheduled routines, or every bot's, fall on `days` IST days from `start`. */
export function useRoutineCalendar(scope: RoutineScope, start: string, days: number) {
  const calendar = useQuery({
    queryKey: agentQueryKeys.routineCalendar(scope, start, days),
    queryFn: () => routineCalendar(scope, start, days),
    placeholderData: keepPreviousData,
  })
  return {
    days: calendar.data ?? [],
    loading: calendar.isPending,
    error: calendar.isError
      ? agentErrorMessage(calendar.error, 'Could not read the calendar')
      : null,
    retry: () => void calendar.refetch(),
  }
}

interface SaveHandlers {
  onSaved: (saved: Routine) => void
  onError: (message: string) => void
}

/** What a save writes: changes to a routine, or a new one for a bot. */
export type SaveTarget = { routine: Routine } | { bot: RoutineBotRef }

export interface UseRoutinesResult {
  items: Routine[]
  loading: boolean
  /** Why the list could not be read; null when it was. */
  listError: string | null
  retry: () => void
  /** Why the server refused an action on a routine, by its id, until the next try. */
  refusals: Readonly<Record<number, string>>
  /** The routine's switch as asked while the change is on its way, else as stored. */
  switchOf: (routine: Routine) => boolean
  /** Whether a change to the routine's switch is on its way. */
  switching: (routine: Routine) => boolean
  setEnabled: (routine: Routine, enabled: boolean) => void
  remove: (routine: Routine, onDone?: () => void) => void
  save: (target: SaveTarget, values: RoutineValues, handlers: SaveHandlers) => void
  saving: boolean
  undo: (routine: Routine) => void
  undoing: number | null
  runNow: (routine: Routine, onStarted: (run: RoutineRun) => void) => void
  running: number | null
  replaceAddress: (routine: Routine, onReplaced: (address: string) => void) => void
  replacing: number | null
}

/** A bot's routines, or every bot's, kept current by the `agent_routines` event. */
export function useRoutines(scope: RoutineScope): UseRoutinesResult {
  const client = useQueryClient()
  const [refusals, setRefusals] = useState<Readonly<Record<number, string>>>({})
  const [asked, setAsked] = useState<Readonly<Record<number, boolean>>>({})
  const listing = useQuery(routinesQuery(scope))
  const refresh = () => client.invalidateQueries({ queryKey: agentQueryKeys.routines() })
  const clear = (routine: Routine) => setRefusals(({ [routine.id]: _gone, ...rest }) => rest)
  const refused = (fallback: string) => (failure: unknown, routine: Routine) =>
    setRefusals((current) => ({
      ...current,
      [routine.id]: agentErrorMessage(failure, fallback),
    }))

  const toggle = useMutation({
    mutationFn: ({ routine, enabled }: { routine: Routine; enabled: boolean }) =>
      updateRoutine(routine.id, { enabled }),
    onMutate: ({ routine, enabled }) => {
      clear(routine)
      setAsked((current) => ({ ...current, [routine.id]: enabled }))
    },
    onError: (failure, { routine }) => refused('Could not change it')(failure, routine),
    onSettled: (_saved, _failure, { routine }) =>
      refresh().finally(() => setAsked(({ [routine.id]: _done, ...rest }) => rest)),
  })
  const drop = useMutation({
    mutationFn: (routine: Routine) => deleteRoutine(routine.id),
    onMutate: clear,
    onError: refused('Could not delete it'),
    onSettled: refresh,
  })
  const store = useMutation({
    mutationFn: ({ target, values }: { target: SaveTarget; values: RoutineValues }) =>
      'routine' in target
        ? updateRoutine(target.routine.id, values)
        : createRoutine(target.bot, values),
    onSettled: refresh,
  })
  const restore = useMutation({
    mutationFn: (routine: Routine) => undoRoutineChange(routine.id),
    onMutate: clear,
    onError: refused('Could not undo it'),
    onSettled: refresh,
  })
  const start = useMutation({
    mutationFn: (routine: Routine) => runRoutine(routine.id),
    onMutate: clear,
    onError: refused('Could not start the run'),
    onSettled: refresh,
  })
  const readdress = useMutation({
    mutationFn: (routine: Routine) => replaceRoutineAddress(routine.id),
    onMutate: clear,
    onError: refused('Could not replace the address'),
    onSettled: refresh,
  })

  return {
    items: listing.data ?? NONE,
    loading: listing.isPending,
    listError: listing.isError
      ? agentErrorMessage(listing.error, 'Could not read the automations')
      : null,
    retry: () => void listing.refetch(),
    refusals,
    switchOf: (routine) => asked[routine.id] ?? routine.enabled,
    switching: (routine) => routine.id in asked,
    setEnabled: (routine, enabled) => {
      if (!(routine.id in asked)) toggle.mutate({ routine, enabled })
    },
    remove: (routine, onDone) => drop.mutate(routine, { onSuccess: onDone }),
    save: (target, values, { onSaved, onError }) =>
      store.mutate(
        { target, values },
        {
          onSuccess: onSaved,
          onError: (failure) => onError(agentErrorMessage(failure, 'Could not save it')),
        }
      ),
    saving: store.isPending,
    undo: (routine) => restore.mutate(routine),
    undoing: restore.isPending ? (restore.variables?.id ?? null) : null,
    runNow: (routine, onStarted) => start.mutate(routine, { onSuccess: onStarted }),
    running: start.isPending ? (start.variables?.id ?? null) : null,
    replaceAddress: (routine, onReplaced) => readdress.mutate(routine, { onSuccess: onReplaced }),
    replacing: readdress.isPending ? (readdress.variables?.id ?? null) : null,
  }
}
