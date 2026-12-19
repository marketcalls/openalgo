/**
 * The scalping terminal's look, shared by the page and its parts so the bands,
 * labels and tones read alike. Classes and tone choices only: nothing here
 * decides what the terminal does.
 */

/** A micro label: 12px, spaced capitals at 90% width, text-3. */
export const MICRO =
  'text-xs leading-4 font-medium tracking-[0.06em] uppercase font-stretch-[90%] text-text-3 whitespace-nowrap'

/** A panel hairline, dashed in Analyzer. Add the border side on the element. */
export const RULE = 'border-line [--tw-border-style:var(--rule-style)]'

/** Controls are 44 on a phone, 36 on a tablet and 28 on a desktop. */
export const CONTROL_H = 'h-11 md:h-9 xl:h-7'

/** The same heights for a SelectTrigger, whose own height is set per data-size. */
export const TRIGGER_H =
  'data-[size=default]:h-11 md:data-[size=default]:h-9 xl:data-[size=default]:h-7 xl:text-xs'

/** A short vertical divider between toolbar and settings groups, desktop and tablet. */
export const DIVIDER = 'hidden h-[18px] w-px shrink-0 bg-line md:block'

/** Profit for a gain, loss for a loss, text for a flat zero. */
export function signTone(value: number): string {
  if (value > 0) return 'text-profit'
  if (value < 0) return 'text-loss'
  return 'text-foreground'
}

type StatusVariant =
  | 'status-done'
  | 'status-working'
  | 'status-failed'
  | 'status-off'
  | 'status-unknown'

/**
 * The status pill tone for a broker's order status. The broker's own word is
 * shown as it comes; only the dot takes the tone, and a word not listed keeps
 * an empty ring rather than a guessed tone.
 */
export function orderStatusVariant(status: string | undefined): StatusVariant {
  switch ((status ?? '').toLowerCase()) {
    case 'complete':
      return 'status-done'
    case 'open':
    case 'pending':
    case 'trigger pending':
      return 'status-working'
    case 'rejected':
      return 'status-failed'
    case 'cancelled':
      return 'status-off'
    default:
      return 'status-unknown'
  }
}

/** The pill drawn around a status dot and its word in the toolbar. */
export const PILL = 'h-6 rounded-full border-line bg-raised px-2 py-0 text-xs'
