/**
 * When each message in a chat was written, in Indian Standard Time.
 *
 * A thread shows a time line above its first message, on a new day and after a
 * quiet spell, and every message gives its exact time on hover or long press.
 */

import { useMemo } from 'react'

const IST = 'Asia/Kolkata'

/** A quiet spell this long between two messages starts a new time line. */
export const STAMP_GAP_MS = 15 * 60 * 1000

const DAY_MS = 24 * 60 * 60 * 1000

const dayFormat = new Intl.DateTimeFormat('en-CA', {
  timeZone: IST,
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
})
const clockFormat = new Intl.DateTimeFormat('en-US', {
  timeZone: IST,
  hour: 'numeric',
  minute: '2-digit',
})
const dateFormat = new Intl.DateTimeFormat('en-GB', {
  timeZone: IST,
  weekday: 'short',
  day: 'numeric',
  month: 'short',
})
const datedFormat = new Intl.DateTimeFormat('en-GB', {
  timeZone: IST,
  day: 'numeric',
  month: 'short',
  year: 'numeric',
})
const exactClockFormat = new Intl.DateTimeFormat('en-US', {
  timeZone: IST,
  hour: 'numeric',
  minute: '2-digit',
  second: '2-digit',
})

/** Browsers put a narrow no-break space before AM and PM; Node a plain one. */
function clock(format: Intl.DateTimeFormat, ms: number): string {
  return format.format(ms).replace(/\u202f/g, ' ')
}

/** The IST calendar day `ms` falls on, as `YYYY-MM-DD`. */
export function istDay(ms: number): string {
  return dayFormat.format(ms)
}

/** The time line's words: `Today 3:19 PM`, `Yesterday 9:05 AM`, `Tue 8 Dec 3:19 PM`. */
export function stampLabel(ms: number, now: number = Date.now()): string {
  const time = clock(clockFormat, ms)
  const day = istDay(ms)
  if (day === istDay(now)) return `Today ${time}`
  if (day === istDay(now - DAY_MS)) return `Yesterday ${time}`
  if (day.slice(0, 4) === istDay(now).slice(0, 4)) return `${dateFormat.format(ms)} ${time}`
  return `${datedFormat.format(ms)} ${time}`
}

/** The exact time, to the second: `13 Dec 2026, 3:19:42 PM IST`. */
export function exactTime(ms: number): string {
  return `${datedFormat.format(ms)}, ${clock(exactClockFormat, ms)} IST`
}

/** When a stored message was written, from the server's UTC time with its offset. */
export function writtenAt(createdAt: unknown): number | null {
  if (typeof createdAt !== 'string' || !createdAt) return null
  const ms = Date.parse(createdAt)
  return Number.isFinite(ms) ? ms : null
}

/**
 * The messages a time line goes above: the first with a time, the first of
 * each new IST day, and the first after {@link STAMP_GAP_MS} of quiet.
 *
 * @returns Their ids, in thread order.
 */
export function stampedIds(
  messages: readonly { id: string; at: number | null }[],
  gapMs: number = STAMP_GAP_MS
): Set<string> {
  const stamped = new Set<string>()
  let previous: number | null = null
  for (const message of messages) {
    if (message.at === null) continue
    if (
      previous === null ||
      istDay(previous) !== istDay(message.at) ||
      message.at - previous >= gapMs
    ) {
      stamped.add(message.id)
    }
    previous = message.at
  }
  return stamped
}

type Written = { id: string; at: number | null }

function marksOf(messages: readonly Written[]): string {
  return messages.map(({ id, at }) => `${at ?? ''} ${id}`).join('\n')
}

function fromMarks(marks: string): Written[] {
  if (!marks) return []
  return marks.split('\n').map((line) => {
    const space = line.indexOf(' ')
    const at = line.slice(0, space)
    return { id: line.slice(space + 1), at: at === '' ? null : Number(at) }
  })
}

/**
 * The ids to stamp, as {@link stampedIds} gives them. The same set while an
 * answer streams: it is worked out again only when a message comes, goes or
 * changes its time.
 */
export function useStampedIds(messages: readonly Written[]): Set<string> {
  const marks = marksOf(messages)
  return useMemo(() => stampedIds(fromMarks(marks)), [marks])
}
