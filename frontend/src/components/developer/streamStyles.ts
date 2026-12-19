/*
 * Class strings and tone maps the developer pages share: the WebSocket
 * console, the order stream and the chart test. They live apart from the
 * components so those files export components only.
 */

// Panel hairlines turn dashed in Analyzer; row lines inside a table stay solid.
export const RULE = '[--tw-border-style:var(--rule-style)]'

/**
 * Tailwind's md. Where a phone draws a band's parts in another order than the
 * desktop row, the page renders them in the order drawn at each width, so the
 * keyboard and a screen reader meet them as they are seen.
 */
export const MD_UP = '(min-width: 48rem)'

/**
 * A larger touch target for the shared 16 x 28 Switch below 768, drawn by an
 * invisible ::after over the control itself (44 x 44).
 */
export const SWITCH_TOUCH =
  'relative max-md:after:absolute max-md:after:-inset-x-2 max-md:after:-inset-y-3.5'

export const MICRO =
  'text-xs leading-4 font-medium tracking-[0.06em] text-text-3 uppercase font-stretch-[90%]'

/** A panel header: title at the left, actions at the right, on the panel's hairline. */
export const PANEL_HEAD = `flex h-9 shrink-0 items-center gap-2 border-b border-line px-4 ${RULE} max-xl:px-3`

/**
 * A plate around a status pill. The dot carries the tone (Badge's status
 * variants), so the word stays in text colour in every look.
 */
export const PILL_PLATE = 'rounded-full bg-raised px-2 py-0.5'

export type StatusTone =
  | 'status-done'
  | 'status-working'
  | 'status-failed'
  | 'status-off'
  | 'status-unknown'

/**
 * Order status as the stream sends it, lower case. Open and trigger pending
 * are both still working; a status the map does not know keeps an empty ring
 * rather than a guessed tone.
 */
const ORDER_STATUS_TONE: Record<string, StatusTone> = {
  complete: 'status-done',
  rejected: 'status-failed',
  cancelled: 'status-off',
  open: 'status-working',
  'trigger pending': 'status-working',
}

export function orderStatusTone(status: string): StatusTone {
  return ORDER_STATUS_TONE[status] ?? 'status-unknown'
}

/** Side, not outcome: buy blue, sell orange, anything else neutral. */
export function sideVariant(action: string): 'buy' | 'sell' | 'secondary' {
  if (action === 'BUY') return 'buy'
  if (action === 'SELL') return 'sell'
  return 'secondary'
}

export type ConsoleTone = 'info' | 'success' | 'error' | 'data' | 'warn'

/** No green where nothing was made: a success line reads in text colour. */
export const CONSOLE_TONE: Record<ConsoleTone, string> = {
  success: 'text-foreground',
  error: 'text-loss',
  warn: 'text-warning',
  data: 'text-info',
  info: 'text-text-2',
}
