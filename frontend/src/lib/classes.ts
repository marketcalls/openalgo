/*
 * The hairline, micro label and panel inset classes, and the mark for a value
 * the server did not send, defined once so pages that use them draw alike. A
 * family's own style module may re-export them beside its classes.
 */

/**
 * A hairline that turns dashed in Analyzer. It sets --tw-border-style rather
 * than border-style, so a page's own border-dashed still wins. Add the border
 * side and colour on the element.
 */
export const RULE = '[--tw-border-style:var(--rule-style)]'

/** The same hairline in the line colour. Add the border side on the element. */
export const RULE_LINE = 'border-line [--tw-border-style:var(--rule-style)]'

/**
 * The micro label over figures, fields and columns: 12px medium capitals,
 * spaced 0.06em at 90% width, in text-3. Uppercase is styling only, so the
 * words keep their own casing.
 */
export const MICRO =
  'text-xs leading-4 font-medium tracking-[0.06em] text-text-3 uppercase font-stretch-[90%]'

/** The side inset of a band, a panel header or a row: 12px below 1280, 16px from there. */
export const INSET = 'px-3 xl:px-4'

/** What a figure reads when the server did not send it. */
export const MISSING = '--'
