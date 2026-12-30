/*
 * The class strings and small rules Order Book, Trade Book and Action Center
 * share. They live apart from BookParts so that file exports components only.
 */

// Panel hairlines turn dashed in Analyzer; row lines inside a table stay solid.
export { MICRO, MISSING, RULE } from '@/lib/classes'

/** Side, not outcome: buy blue, sell orange, anything else (MULTI, Multiple) neutral. */
export function sideVariant(action: unknown): 'buy' | 'sell' | 'secondary' {
  const side = String(action ?? '').toUpperCase()
  if (side === 'BUY') return 'buy'
  if (side === 'SELL') return 'sell'
  return 'secondary'
}

/*
 * Below 768 a book row is the same tr laid out as wrapping lines: no second
 * copy of the symbol, which a getByText in the tests would trip on. The row's
 * ::before and ::after are zero-height full-width flex items that end a line,
 * and each cell takes its place with an order class.
 */
export const REFLOW_ROW =
  'max-md:flex max-md:flex-wrap max-md:items-center max-md:gap-x-2 max-md:gap-y-1 max-md:px-3 max-md:py-2.5 max-md:[&>td]:p-0! max-md:before:basis-full max-md:after:basis-full'

/**
 * A placeholder row below 768, on wrapping lines as a book row is, with only
 * its first three blocks.
 */
export const SKELETON_REFLOW_ROW =
  'max-md:flex max-md:flex-wrap max-md:gap-2 max-md:px-3 max-md:py-3 max-md:[&>td]:p-0! max-md:[&>td:nth-child(n+4)]:hidden'

/**
 * Below 768 the header row is a sort bar: the sortable labels only. Each
 * header cell fills the bar, so its tap target is 44 high above the hairline.
 */
export const SORT_BAR_ROW =
  'hover:bg-transparent max-md:flex max-md:h-[45px] max-md:items-stretch max-md:gap-x-4 max-md:overflow-x-auto max-md:px-3 max-md:[&>th]:flex max-md:[&>th]:h-auto max-md:[&>th]:items-center max-md:[&>th]:p-0!'

/**
 * A header cell the phone sort bar leaves out. It is hidden from sight only,
 * so every column keeps its header for assistive technology.
 */
export const SORT_BAR_HIDE = 'max-md:sr-only'

/** A filter group's micro label: upper case by CSS, so the copy keeps its own casing. */
export const FILTER_GROUP_LABEL = 'text-text-3 text-xs font-medium tracking-[0.06em] uppercase'

/*
 * From 768 to 1679 a book may scroll sideways with Symbol pinned at the left,
 * so each row keeps its name in view. A pinned cell needs its own ground so
 * figures pass under it.
 */
export const PIN = 'md:max-[105rem]:sticky md:max-[105rem]:z-10'
export const PIN_SYMBOL = `${PIN} md:max-[105rem]:left-0 md:max-[105rem]:shadow-[inset_-1px_0_0_var(--color-line)]`
export const PINNED_CELL = 'md:max-[105rem]:bg-surface md:max-[105rem]:group-hover/row:bg-raised'
export const PINNED_HEAD = 'md:max-[105rem]:bg-raised'

// Band tools on a phone: 44 icon squares, named by their screen-reader-only words.
export const PHONE_TOOL =
  'max-md:size-11 max-md:border-transparent max-md:bg-transparent max-md:px-0 max-md:[&_svg:not([class*=size-])]:size-5'

// Band buttons on a tablet are 36 high, as page actions are there.
export const TABLET_TOOL = 'md:max-xl:h-9'

/**
 * The status pill's tone per status. Open and trigger pending are both
 * working; the warning dot tells a stop waiting for its trigger apart.
 */
export const ORDER_STATUS_TONE: Record<
  string,
  'status-done' | 'status-failed' | 'status-off' | 'status-working' | 'status-warning'
> = {
  complete: 'status-done',
  rejected: 'status-failed',
  cancelled: 'status-off',
  open: 'status-working',
  'trigger pending': 'status-warning',
}
