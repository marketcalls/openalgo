import type {
  ReportChannel,
  Routine,
  RoutineBotRef,
  RoutineCalendarDay,
  RoutineOrderCall,
  RoutineRun,
  RoutineRunKind,
  RoutineScope,
  SendPlaces,
} from '@/api/agent'
import { formatDateTimeIst } from '@/lib/trading/format'
import {
  EVENTS,
  FAILURES_BEFORE_SPACING,
  LATE_LIMIT_HOURS,
  RUN_SOURCE,
  RUN_STATUS,
  reachedLimit,
} from './routines'

/** The Automations page of a bot, or of every bot for `all`. */
export function automationsPath(scope: RoutineScope): string {
  return `/agent/automations/${scope}`
}

/** The search parameter of an Automations page address that opens one routine's card. */
const ROUTINE_PARAM = 'routine'

/** The Automations page of a routine's bot, with that routine's card open. */
export function routinePath(bot: RoutineBotRef, routine: number): string {
  return `${automationsPath(bot)}?${ROUTINE_PARAM}=${routine}`
}

/** The routine whose card an address asks to open, or null. */
export function routineOfAddress(params: URLSearchParams): number | null {
  const raw = params.get(ROUTINE_PARAM) ?? ''
  return /^\d+$/.test(raw) ? Number(raw) : null
}

/** Whose automations an address names: `all` when it names none, `builtin`, a bot's id, or null. */
export function botOfAddress(raw: string | undefined): RoutineScope | null {
  if (raw === undefined || raw === 'all') return 'all'
  if (raw === 'builtin') return 'builtin'
  return /^\d+$/.test(raw) ? Number(raw) : null
}

/** The bot a routine belongs to, as routine routes name it. */
export function botOfRoutine(routine: Pick<Routine, 'bot_id'>): RoutineBotRef {
  return routine.bot_id ?? 'builtin'
}

/** Routines grouped by their bot, the bots in `order` first and any other after, each group in list order. */
export function groupByBot(
  routines: readonly Routine[],
  order: readonly RoutineBotRef[]
): { bot: RoutineBotRef; routines: Routine[] }[] {
  const groups = new Map<RoutineBotRef, Routine[]>()
  for (const routine of routines) {
    const bot = botOfRoutine(routine)
    groups.set(bot, [...(groups.get(bot) ?? []), routine])
  }
  const rank = (bot: RoutineBotRef) => {
    const at = order.indexOf(bot)
    return at === -1 ? order.length : at
  }
  return [...groups.entries()]
    .sort(([first], [second]) => rank(first) - rank(second))
    .map(([bot, listed]) => ({ bot, routines: listed }))
}

/** "1 automation", "3 automations". */
export function automationCount(count: number): string {
  return `${count} automation${count === 1 ? '' : 's'}`
}

/**
 * Paused: switched off. Done: a one-time routine off after its time. Waiting: a one-time routine
 * on after its time whose run has yet to start. Needs you: it keeps failing to start.
 */
export type AutomationState = 'on' | 'paused' | 'waiting' | 'done' | 'needs-you'

export const STATE_WORD: Record<AutomationState, string> = {
  on: 'On',
  paused: 'Paused',
  waiting: 'Waiting to start',
  done: 'Done',
  'needs-you': 'Needs you',
}

export function stateOf(routine: Routine): AutomationState {
  if (routine.done) return 'done'
  if (!routine.enabled) return 'paused'
  if (routine.waiting) return 'waiting'
  return routine.failures >= FAILURES_BEFORE_SPACING ? 'needs-you' : 'on'
}

/** Why a waiting one-time routine has not run, and how long it keeps trying. */
export const WAITING_LINE = `Its time has come but its run has not started yet, as when every stream is busy. It keeps trying until ${LATE_LIMIT_HOURS} hours after its time, then is recorded as missed. Pause it to stop it.`

/** Why it needs you, in one sentence; null when it does not. */
export function problemOf(routine: Routine): string | null {
  if (stateOf(routine) !== 'needs-you') return null
  return `It could not start ${routine.failures} times in a row, so it now waits longer between tries. Run it now to try again.`
}

const RANK: Record<AutomationState, number> = {
  'needs-you': 0,
  waiting: 1,
  on: 2,
  paused: 3,
  done: 4,
}

/** Needs you first, then waiting, on, paused and done; within each, the soonest next run, then by name. */
export function ordered(routines: readonly Routine[]): Routine[] {
  return [...routines].sort(
    (left, right) =>
      RANK[stateOf(left)] - RANK[stateOf(right)] ||
      (left.next_at ?? '￿').localeCompare(right.next_at ?? '￿') ||
      left.name.localeCompare(right.name)
  )
}

const WEEKDAY_NAMES = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'] as const
const IST_OFFSET_MS = 330 * 60 * 1000

/** `Wed 09 Dec 2026, 09:20` on the Indian clock, whatever the device's zone. */
export function istWhen(iso: string): string {
  const ms = Date.parse(iso)
  const weekday = WEEKDAY_NAMES[new Date(ms + IST_OFFSET_MS).getUTCDay()]
  return `${weekday} ${formatDateTimeIst(ms)}`
}

/** `09:20` on the Indian clock. */
export function istClock(iso: string): string {
  return formatDateTimeIst(Date.parse(iso)).slice(-5)
}

/** Minutes since midnight on the Indian clock. */
export function istMinutes(iso: string): number {
  const ist = new Date(Date.parse(iso) + IST_OFFSET_MS)
  return ist.getUTCHours() * 60 + ist.getUTCMinutes()
}

const lowerFirst = (text: string) => text.charAt(0).toLowerCase() + text.slice(1)

function runsLeft(left: number): string {
  return left === 1 ? 'its last run' : `${left} runs left`
}

/** What it waits for when nothing is scheduled: a call or its event. */
export function waitsFor(routine: Routine): string | null {
  if (routine.trigger === 'webhook') return 'It runs each time its address is called.'
  if (routine.trigger === 'event') {
    const label = EVENTS.find(({ on }) => on === routine.event?.on)?.label ?? 'Its event happens'
    const only = routine.event?.symbol ? `, for ${routine.event.symbol} only` : ''
    return `It runs each time ${lowerFirst(label)}${only}.`
  }
  return null
}

/** The grey line under a routine's rule: its state, its next run and its runs left. */
export function statusLine(routine: Routine): string {
  const state = stateOf(routine)
  const parts: string[] = [STATE_WORD[state]]
  if (state === 'on' || state === 'needs-you') {
    if (routine.next_at) parts.push(`next ${istWhen(routine.next_at)}`)
    else if (routine.trigger === 'schedule') parts.push('nothing ahead')
    else if (routine.last_run) parts.push(`last ${istWhen(routine.last_run.scheduled_for)}`)
    if (routine.runs_left !== null) parts.push(runsLeft(routine.runs_left))
  }
  if (reachedLimit(routine)) parts.push('reached its AI run limit today')
  return parts.filter(Boolean).join(' · ')
}

/** One run in words: what happened, when, and what brought it. */
export function runLine(run: RoutineRun): string {
  const status =
    run.times > 1 ? `${RUN_STATUS[run.status]} ${run.times} times in a row` : RUN_STATUS[run.status]
  return `${status}, ${istWhen(run.scheduled_for)}${RUN_SOURCE[run.source]}`
}

/** What each "Also send to" channel is called. */
export const CHANNEL_LABELS: Record<ReportChannel, string> = {
  telegram: 'Telegram',
  whatsapp: 'WhatsApp',
  slack: 'Slack',
  discord: 'Discord',
}

const PLACE_WORDS = { direct: 'direct message', webhook: 'alert channel' }

/** `Slack (direct message)`: a channel and, for Slack or Discord, where it reaches the trader. */
export function channelWords(channel: ReportChannel, places: SendPlaces = {}): string {
  const place = places[channel]
  return place ? `${CHANNEL_LABELS[channel]} (${PLACE_WORDS[place]})` : CHANNEL_LABELS[channel]
}

/** Why a routine's results do not reach a Slack or Discord it chose, and what to do; null when they may. */
export function unplacedLine({ options }: Pick<Routine, 'options'>): string | null {
  const labels = (options.send_to ?? [])
    .filter((channel) => channel === 'slack' || channel === 'discord')
    .filter((channel) => !options.send_places?.[channel])
    .map((channel) => CHANNEL_LABELS[channel])
  if (labels.length === 0) return null
  const named = labels.join(' and ')
  return `Nothing is sent to ${named}: it is not on record whether that is your direct message or the alert channel. Turn ${named} off in Also send to, save, then turn it on again.`
}

/** The channels, in the order they are offered. */
export const REPORT_CHANNELS: readonly ReportChannel[] = [
  'telegram',
  'whatsapp',
  'slack',
  'discord',
]

const REPORT_WORDS: Record<NonNullable<RoutineRun['report']>, string | null> = {
  quiet: 'Checked, nothing new',
  held: 'Report waits for its chat to be free',
  posted: 'Reported in the chat',
  asked: 'Reported in the chat, with a question for you',
  none: null,
}

/** How a run reported, and how each "Also send to" channel took it; empty for a run that has not. */
export function reportLines(run: RoutineRun): { text: string; failed: boolean }[] {
  const said = run.report ? REPORT_WORDS[run.report] : null
  const lines = said ? [{ text: said, failed: false }] : []
  for (const channel of REPORT_CHANNELS) {
    const outcome = run.sent?.[channel]
    if (outcome === undefined) continue
    const label = CHANNEL_LABELS[channel]
    lines.push(
      outcome === 'delivered'
        ? { text: `Sent to ${label}`, failed: false }
        : { text: `Not sent to ${label}: ${outcome}`, failed: true }
    )
  }
  return lines
}

/** The chat a routine's results report into when it names one, rather than its bot's or its own. */
export function reportChatOf(routine: Routine): number | null {
  const chat = routine.options.report_to
  return typeof chat === 'number' && !routine.reports_apart ? chat : null
}

function reportsInto(routine: Routine, chatTitle: string | null): string {
  const chat = reportChatOf(routine)
  if (chat !== null)
    return chatTitle ? `Reports to the chat "${chatTitle}"` : `Reports to Chat #${chat}`
  if (routine.reports_apart || routine.options.report_to === 'results') {
    return 'Reports to its results chat'
  }
  return "Reports to the bot's chat"
}

/** Where a routine's results go, in words; `chatTitle` names the chat it reports into, when known. */
export function reportWords(routine: Routine, chatTitle: string | null = null): string[] {
  const chosen = routine.options.send_to ?? []
  return [
    reportsInto(routine, chatTitle),
    chosen.length > 0
      ? `Also sends to ${chosen.map((channel) => channelWords(channel, routine.options.send_places)).join(', ')}`
      : 'Sends nowhere else',
  ]
}

/** A run that went wrong. */
export function runFailed(run: RoutineRun): boolean {
  return run.status === 'failed' || run.status === 'missed'
}

/** A routine's AI runs today against its limit: `3 of 24 AI runs today`. */
export function aiRunsLine(routine: Routine): string {
  const used = routine.ai_runs_today === null ? '--' : String(routine.ai_runs_today)
  return `${used} of ${routine.ai_runs_per_day} AI runs today`
}

/** What the next times are called: a paused routine's are what it would do if turned on. */
export function nextTimesLabel(routine: Routine): string {
  return routine.enabled ? 'Next runs' : 'Next runs if turned on'
}

/** Why a routine's daily limit on AI runs holds it back. */
export type LimitReason = 'comes-due' | 'reached'

export interface LimitWarning {
  routine: Routine
  reason: LimitReason
  message: string
}

/** Whether a routine's schedule comes due more often in a day than its limit lets it start AI runs. */
export function comesDuePastLimit(routine: Routine): boolean {
  return routine.runs_per_day !== null && routine.runs_per_day > routine.ai_runs_per_day
}

/** How often a schedule comes due against its limit, and that the runs past it are skipped. */
export function comesDueLine(runsPerDay: number, limit: number): string {
  return `comes due up to ${runsPerDay} times a day, more than its limit of ${limit} AI runs a day, so runs past the limit are skipped.`
}

/** Routines held back by their daily limit on AI runs. */
export function limitWarnings(routines: readonly Routine[]): LimitWarning[] {
  const warnings: LimitWarning[] = []
  for (const routine of routines) {
    if (!routine.enabled || routine.kind !== 'ai') continue
    const limit = routine.ai_runs_per_day
    const reached = reachedLimit(routine)
    if (routine.runs_per_day !== null && comesDuePastLimit(routine)) {
      const today = reached ? ' It reached the limit today.' : ''
      warnings.push({
        routine,
        reason: 'comes-due',
        message: `${routine.name} ${comesDueLine(routine.runs_per_day, limit)}${today}`,
      })
    } else if (reached) {
      warnings.push({
        routine,
        reason: 'reached',
        message: `${routine.name} reached its limit of ${limit} AI runs today, so its other runs today are skipped. It runs again tomorrow.`,
      })
    }
  }
  return warnings
}

const UNDONE_FIELD: Record<string, string> = {
  name: 'name',
  task: 'instructions',
  schedule: 'schedule',
  event: 'event',
  enabled: 'switch',
  options: 'settings',
  ai_runs_per_day: 'AI run limit',
  code: 'code',
  check_spec: 'check',
  time_limit: 'time limit',
}

/** What undo puts back, in words: `its schedule and name`. */
export function undoneFields(fields: readonly string[]): string {
  const words = fields.flatMap((field) => UNDONE_FIELD[field] ?? [])
  if (words.length === 0) return 'its last change'
  const listed =
    words.length === 1 ? words[0] : `${words.slice(0, -1).join(', ')} and ${words.at(-1)}`
  return `its ${listed}`
}

/** How often a schedule comes due on a day it runs, before it is saved. */
export function runsPerDayLine(runsPerDay: number, once: boolean): string {
  if (once) return 'Runs once.'
  return runsPerDay === 1 ? 'Comes due once a day.' : `Comes due up to ${runsPerDay} times a day.`
}

/** Whether the schedule comes due more often in a day than the limit lets it start AI runs. */
export function overLimit(runsPerDay: number, once: boolean, limit: number): boolean {
  return !once && runsPerDay > limit
}

/** `YYYY-MM-DD` plus `days`, as dates with no zone. */
export function addDays(date: string, days: number): string {
  const moment = new Date(`${date}T00:00:00Z`)
  moment.setUTCDate(moment.getUTCDate() + days)
  return moment.toISOString().slice(0, 10)
}

/** The Monday of the week `date` is in. */
export function mondayOf(date: string): string {
  const weekday = new Date(`${date}T00:00:00Z`).getUTCDay()
  return addDays(date, -((weekday + 6) % 7))
}

/** `Mon 7` for a calendar column. */
export function dayLabel(date: string): { weekday: string; day: number } {
  const moment = new Date(`${date}T00:00:00Z`)
  return { weekday: WEEKDAY_NAMES[moment.getUTCDay()] ?? '', day: moment.getUTCDate() }
}

/** `Mon 14 Dec`, the day a calendar entry falls on. */
export function dayName(date: string): string {
  const { weekday, day } = dayLabel(date)
  const month = new Date(`${date}T00:00:00Z`).toLocaleString('en-GB', {
    month: 'short',
    timeZone: 'UTC',
  })
  return `${weekday} ${day} ${month}`
}

/** The most days after today a calendar week may start on, as the server allows. */
export const FURTHEST_DAYS = 366

/** Whether the week after the one from `start` is still one the calendar can show. */
export function hasNextWeek(start: string, today: string): boolean {
  return addDays(start, 7) <= addDays(today, FURTHEST_DAYS)
}

/** `7 to 13 Dec 2026`, or across months `28 Dec 2026 to 3 Jan 2027`. */
export function rangeLabel(first: string, last: string): string {
  const read = (date: string) => {
    const moment = new Date(`${date}T00:00:00Z`)
    const month = moment.toLocaleString('en-GB', { month: 'short', timeZone: 'UTC' })
    return { day: moment.getUTCDate(), month, year: moment.getUTCFullYear() }
  }
  const from = read(first)
  const to = read(last)
  if (first === last) return `${from.day} ${from.month} ${from.year}`
  if (from.month === to.month && from.year === to.year) {
    return `${from.day} to ${to.day} ${to.month} ${to.year}`
  }
  return `${from.day} ${from.month} ${from.year} to ${to.day} ${to.month} ${to.year}`
}

/** Most marks a routine-day gets before its times are drawn as one band from first to last. */
export const MARKS_PER_DAY = 12

/** A calendar day's routine-days, each with the lane it is drawn in beside the others. */
export function lanes(days: readonly RoutineCalendarDay[]) {
  const ids = [...new Set(days.map((day) => day.routine_id))]
  return days.map((day) => ({ day, lane: ids.indexOf(day.routine_id), lanes: ids.length }))
}

/** The hours a calendar shows: the trading session at least, widened to every time in view. */
export function hourSpan(days: readonly RoutineCalendarDay[]): { first: number; last: number } {
  let first = 9
  let last = 16
  for (const day of days) {
    for (const iso of [...day.times, day.last, day.skipped_from, day.skipped_until]) {
      if (iso === null) continue
      const minutes = istMinutes(iso)
      first = Math.min(first, Math.floor(minutes / 60))
      last = Math.max(last, Math.floor(minutes / 60) + 1)
    }
  }
  return { first, last: Math.min(last, 24) }
}

/** The bot's tool that saves a routine's code, approved only with the whole code shown. */
export const ROUTINE_CODE_TOOL = 'routine_code'

/** The bot's tool that resumes a routine placing orders on its own, only once the trader approves. */
export const ROUTINE_RESUME_TOOL = 'routine_resume'

/** The bot's tool that deletes a routine, any bot's, only once the trader approves. */
export const ROUTINE_DELETE_TOOL = 'routine_delete'

/** What a routine's runs are, in a word or three. */
export const KIND_WORD: Record<RoutineRunKind, string> = {
  ai: 'AI',
  code: 'Code',
  check: 'Check then AI',
}

/** Whether a routine's scheduled runs trade on their own: an AI routine allowed to, that may offer orders. */
export function tradesOnItsOwn(routine: Routine): boolean {
  return (
    routine.kind === 'ai' &&
    routine.trigger === 'schedule' &&
    routine.options.may_trade === true &&
    routine.options.trading_enabled
  )
}

/** Whether a code routine's scheduled runs place orders: on, and its code as confirmed. */
export function placesOrders(routine: Routine): boolean {
  return routine.kind === 'code' && routine.options.may_trade === true && routine.code_approved
}

/** What a check routine checks, in words. */
export function checkLine(routine: Routine): string | null {
  const { check } = routine
  if (!check) return null
  return check.type === 'url' ? `Watches ${check.url}` : 'Its code checks first'
}

/** One order call a code run made: `placeorder BUY 1 SBIN: done, order 123`. */
export function orderLine(order: RoutineOrderCall): string {
  const what = [order.action, order.quantity, order.symbol].filter(Boolean).join(' ')
  const parts = [`${`${order.call} ${what}`.trim()}: ${order.result}`]
  if (order.orderid) parts.push(`order ${order.orderid}`)
  if (order.pending_order_id)
    parts.push(`waiting in the Action Center as ${order.pending_order_id}`)
  if (order.sandbox) parts.push('in the Sandbox')
  const line = parts.join(', ')
  return order.message ? `${line}. ${order.message}` : line
}

/** A run's order calls in words, each with a key that stays its own when two say the same. */
export function orderLines(
  orders: readonly RoutineOrderCall[]
): { key: string; line: string; refused: boolean }[] {
  const seen = new Map<string, number>()
  return orders.map((order) => {
    const line = orderLine(order)
    const before = seen.get(line) ?? 0
    seen.set(line, before + 1)
    return { key: `${line}#${before}`, line, refused: order.result === 'refused' }
  })
}

/** How long a run's code took: `0.4 s`, `12 s`. */
export function durationLabel(ms: number): string {
  const seconds = ms / 1000
  return seconds < 10 ? `${seconds.toFixed(1)} s` : `${Math.round(seconds)} s`
}

/** A routine's rule in the list: what runs, when, and whether it trades on its own. */
export function ruleLine(routine: Routine): string {
  if (routine.kind === 'code') {
    const line = `Code, ${lowerFirst(routine.described)}`
    return placesOrders(routine) ? `${line}. Places orders` : line
  }
  if (routine.kind === 'check') return `Check then AI, ${lowerFirst(routine.described)}`
  return tradesOnItsOwn(routine) ? `${routine.described}. Trades on its own` : routine.described
}
