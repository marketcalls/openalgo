import type { JournalCall, JournalOutcome, JournalSpend } from '@/api/agent'

const TIME = new Intl.DateTimeFormat('en-IN', {
  timeZone: 'Asia/Kolkata',
  hour: '2-digit',
  minute: '2-digit',
  hourCycle: 'h23',
})

const DAY = new Intl.DateTimeFormat('en-IN', {
  timeZone: 'UTC',
  weekday: 'short',
  day: 'numeric',
  month: 'short',
  year: 'numeric',
})

/** An ISO instant as its IST time of day, `HH:MM`. */
export function journalTime(at: string): string {
  return TIME.format(new Date(at))
}

/** A `YYYY-MM-DD` day as the trader reads it, such as `Fri, 4 Dec, 2026`. */
export function journalDay(day: string): string {
  return DAY.format(new Date(`${day}T00:00:00Z`))
}

export const OUTCOME_LABELS: Record<JournalOutcome, string> = {
  done: 'Done',
  failed: 'Failed',
  blocked: 'Blocked by a risk limit',
  approved: 'You approved',
  declined: 'You declined',
}

/** `Paper` or `Live`, or null when the call does not say. */
export function callMode(call: Pick<JournalCall, 'paper'>): string | null {
  if (call.paper === null) return null
  return call.paper ? 'Paper' : 'Live'
}

const KIND_LABELS: Record<JournalSpend['kind'], string> = {
  turn: 'Answers',
  compaction: 'Summaries of long chats',
  memory: 'Noticing what to remember',
  safety_test: 'Engine safety tests',
}

export function spendKind(row: Pick<JournalSpend, 'kind'>): string {
  return KIND_LABELS[row.kind] ?? row.kind
}
