/*
 * Class strings the portfolio tools share, kept apart from the components so a
 * page can import them without pulling in React.
 */
import { INSET, RULE } from '@/lib/classes'
import { cn } from '@/lib/utils'

/** A hairline that turns dashed in Analyzer. */
export { RULE }

/** The micro label: 12 caps in text-3, as table heads draw it. */
export const MICRO =
  'text-text-3 text-xs leading-4 font-medium tracking-[0.06em] uppercase font-stretch-[90%]'

/** Inset of a panel's content: 12 on touch widths, 16 on desktop. */
export { INSET }

/** A field or select that a trader taps: 44 on phones, 36 from 768. */
export const FIELD = 'h-11 md:h-9'

/** FIELD for a Select trigger: its own size attribute sets a height that a plain h-* cannot beat. */
export const SELECT_FIELD = 'data-[size=default]:h-11 md:data-[size=default]:h-9'

/** The 32px desktop control of a toolbar row (Sector Rotation, the Analyzer header). */
export const SELECT_FIELD_SM = 'data-[size=default]:h-11 md:data-[size=default]:h-8'

/** The one-line sub under a panel title. */
export const NOTE = 'text-text-2 text-xs leading-4'

/** Children laid side by side on hairlines from `xl`, stacked on hairlines below it. */
export const SPLIT_XL =
  'grid border-b border-line max-xl:divide-y xl:divide-x divide-line [--tw-border-style:var(--rule-style)] *:[--tw-border-style:var(--rule-style)]'

/**
 * SPLIT_XL from 1400 (87.5rem): for a pair holding a table of five or six figure columns, which
 * needs more than half of a 1280 or 1366 page beside the expanded rail.
 */
export const SPLIT_WIDE =
  'grid border-b border-line max-[87.5rem]:divide-y min-[87.5rem]:divide-x divide-line [--tw-border-style:var(--rule-style)] *:[--tw-border-style:var(--rule-style)]'

/** A table head cell: micro label, 36 high, inset like the panel at the row ends. */
export const TH = cn(
  MICRO,
  'h-9 px-3 text-left whitespace-nowrap first:pl-3 last:pr-3 xl:first:pl-4 xl:last:pr-4'
)

/** A table body cell: 36 high, inset like the panel at the row ends. */
export const TD = 'h-9 px-3 py-1.5 first:pl-3 last:pr-3 xl:first:pl-4 xl:last:pr-4'

/** A figure in a table cell or a key-value row. */
export const NUM = 'text-right font-mono tabular-nums'

/** The head row of a table: a hairline under it. */
export const THEAD_ROW = cn('border-b border-line', RULE)

/** A body row: a quiet rule between rows, none after the last. */
export const TBODY_ROW = 'border-b border-grid last:border-0'

/**
 * The row a table singles out (the best rule, the plan's own frequency): pressed ground and a
 * 2px accent rule at its left edge.
 */
export const PICKED_ROW = 'bg-pressed [&>td:first-child]:shadow-[inset_2px_0_0_var(--brand)]'

/** Tone for a figure: profit, loss, warning or the quiet text. */
export const TONE = {
  good: 'text-profit',
  bad: 'text-loss',
  warn: 'text-warning',
  quiet: 'text-text-2',
} as const

/** A head cell, left aligned unless it heads a column of figures. */
export const th = (align: 'left' | 'right' | 'center' = 'left') =>
  cn(TH, align === 'right' && 'text-right', align === 'center' && 'text-center')

/** A body cell holding a figure. */
export const tdNum = cn(TD, NUM)

/** A panel's bottom hairline, for panels stacked down a tab or a settings grid. */
export const STACKED = cn('border-b border-line', RULE)

/** A panel's body: the panel inset on every side. */
export const BODY = 'space-y-2 p-3 xl:p-4'

/** Room around a chart inside its panel. */
export const CHART = cn('py-3 xl:py-4', INSET)

/*
 * A strip of tabs that scrolls sideways when they do not fit. The 1px under the tabs keeps the
 * whole 2px underline inside the clip, and the scrollbar stays visible for a pointer. A fade at
 * the right edge shows there is more: it is the strip's last item, sticky at the edge, so at the
 * end of the strip it sits after the last tab rather than over it. The caller sets the display
 * and the hairline under the strip, which a TabsList draws for itself.
 */
export const TAB_STRIP = cn(
  'bg-surface overflow-x-auto px-1 pb-px [scrollbar-width:thin] xl:px-2',
  "after:pointer-events-none after:sticky after:right-0 after:z-[1] after:w-12 after:flex-none after:bg-linear-to-l after:from-surface after:to-transparent after:content-['']"
)
