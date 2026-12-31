/**
 * How the device sign-in pages say things about a device.
 *
 * A device's name is its own words, never a verified fact, so it is always
 * shown in quotes. Dates are shown in IST, the platform's clock.
 */

const IST_DAY = new Intl.DateTimeFormat('en-IN', {
  timeZone: 'Asia/Kolkata',
  day: 'numeric',
  month: 'short',
  year: 'numeric',
})

/** What the device calls itself, in quotes. */
export function quotedName(name: string): string {
  return `“${name}”`
}

/** `28 Nov 2026` (IST), or '' for a missing or unreadable time. */
export function formatDay(iso: string | null | undefined): string {
  if (!iso) return ''
  const date = new Date(iso)
  return Number.isNaN(date.getTime()) ? '' : IST_DAY.format(date)
}

/** `5 minutes ago`, `3 hours ago`, `2 days ago`, or `just now`. */
export function timeAgo(iso: string | null | undefined, now = Date.now()): string {
  if (!iso) return ''
  const then = new Date(iso).getTime()
  if (Number.isNaN(then)) return ''
  const seconds = Math.max(0, Math.round((now - then) / 1000))
  const unit = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'} ago`
  if (seconds < 60) return 'just now'
  if (seconds < 3600) return unit(Math.floor(seconds / 60), 'minute')
  if (seconds < 86_400) return unit(Math.floor(seconds / 3600), 'hour')
  return unit(Math.floor(seconds / 86_400), 'day')
}

/** How the device was last used. */
export function viaPhrase(via: string | null | undefined): string {
  if (via === 'api') return 'the API'
  if (via === 'ws') return 'the live feed'
  if (via === 'refresh') return 'a sign-in refresh'
  return 'the app'
}

const REASONS: Record<string, string> = {
  signed_out: 'Signed out by you',
  device_signed_out: 'Signed out on the device',
  password_changed: 'Password changed',
  reuse_detected: 'Used from two places',
  lapsed: 'Lapsed: not used for 30 days',
  trading_period_ended: 'Trading period ended',
}

/** Why a device was signed out, in words. */
export function endedReason(reason: string | null | undefined): string {
  return (reason && REASONS[reason]) || 'Signed out'
}
