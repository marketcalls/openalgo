const WHEN = new Intl.DateTimeFormat('en-IN', {
  timeZone: 'Asia/Kolkata',
  weekday: 'short',
  day: 'numeric',
  month: 'short',
  hour: '2-digit',
  minute: '2-digit',
  hourCycle: 'h23',
})

/** `Mon 7 Dec, 10:30 IST` for a stored UTC time. */
export function istTime(iso: string): string {
  const parts = Object.fromEntries(
    WHEN.formatToParts(new Date(iso)).map((part) => [part.type, part.value])
  )
  return `${parts.weekday} ${parts.day} ${parts.month}, ${parts.hour}:${parts.minute} IST`
}
