/**
 * The scalping terminal's look, shared by the page and its parts so the bands,
 * labels and controls read alike. Classes only: nothing here decides what the
 * terminal does.
 */

/** A micro label: 12px, spaced capitals at 90% width, text-3. */
export const MICRO =
  'text-xs leading-4 font-medium tracking-[0.06em] uppercase font-stretch-[90%] text-text-3 whitespace-nowrap'

/** A panel hairline, dashed in Analyzer. Add the border side on the element. */
export { RULE_LINE as RULE } from '@/lib/classes'

/** Controls are 44 on a phone, 36 on a tablet and 28 on a desktop. */
export const CONTROL_H = 'h-11 md:h-9 xl:h-7'

/** The same heights for a SelectTrigger, whose own height is set per data-size. */
export const TRIGGER_H =
  'data-[size=default]:h-11 md:data-[size=default]:h-9 xl:data-[size=default]:h-7 xl:text-xs'

/** A short vertical divider between toolbar and settings groups, desktop and tablet. */
export const DIVIDER = 'hidden h-[18px] w-px shrink-0 bg-line md:block'

/**
 * A button that is off while its request is under way. It uses aria-disabled:
 * some browsers send no key press at all while a disabled button has the focus,
 * and F6 and F7 must always work.
 */
export const OFF = 'aria-disabled:pointer-events-none aria-disabled:opacity-50'

/** The pill drawn around a status dot and its word in the toolbar. */
export const PILL = 'h-6 rounded-full border-line bg-raised px-2 py-0 text-xs'
