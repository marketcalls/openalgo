const MINUTE = 60
const HOUR = 60 * MINUTE
const DAY = 24 * HOUR
const WEEK = 7 * DAY

/**
 * How long ago something happened, in the shortest honest form.
 *
 * @param iso - An explicit-offset UTC timestamp, as every agent route emits.
 * @returns A short relative label, or an empty string for an unreadable value.
 */
export function formatRelative(iso: string | null | undefined): string {
  if (!iso) return ''
  const then = new Date(iso).getTime()
  if (!Number.isFinite(then)) return ''
  // Negative when the server clock is a little ahead, which reads as just now.
  const seconds = Math.round((Date.now() - then) / 1000)
  if (seconds < MINUTE) return 'just now'
  if (seconds < HOUR) return `${Math.round(seconds / MINUTE)}m ago`
  if (seconds < DAY) return `${Math.round(seconds / HOUR)}h ago`
  if (seconds < WEEK) return `${Math.round(seconds / DAY)}d ago`
  return new Date(then).toLocaleDateString()
}
