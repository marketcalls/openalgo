/*
 * The class strings and small rules Order Book, Trade Book and Action Center
 * share. They live apart from BookParts so that file exports components only.
 */

// Panel hairlines turn dashed in Analyzer; row lines inside a table stay solid.
export const RULE = '[--tw-border-style:var(--rule-style)]'

export const MICRO =
  'text-xs leading-4 font-medium tracking-[0.06em] text-text-3 uppercase font-stretch-[90%]'

// The figure a page shows when the server has not sent one (decision 12).
export const MISSING = '--'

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

/** A filter group's micro label, as the source draws it: upper case by CSS. */
export const FILTER_GROUP_LABEL = 'text-text-3 text-xs font-medium tracking-[0.06em] uppercase'

/*
 * From 768 to 1279 a book scrolls sideways with Symbol pinned at the left
 * (decision 59). A pinned cell needs its own ground so figures pass under it.
 */
export const PIN = 'md:max-xl:sticky md:max-xl:z-10'
export const PIN_SYMBOL = `${PIN} md:max-xl:left-0 md:max-xl:shadow-[inset_-1px_0_0_var(--color-line)]`
export const PINNED_CELL = 'md:max-xl:bg-surface md:max-xl:group-hover/row:bg-raised'
export const PINNED_HEAD = 'md:max-xl:bg-raised'

// Band tools on a phone: 44 icon squares whose words stay as their names.
export const PHONE_TOOL =
  'max-md:size-11 max-md:border-transparent max-md:bg-transparent max-md:px-0 max-md:[&_svg:not([class*=size-])]:size-5'

// Band buttons on a tablet are 36 high, as page actions are there.
export const TABLET_TOOL = 'md:max-xl:h-9'

/*
 * The phone width the band lays out for. The band mounts a group in one place
 * per width, so keyboard and screen-reader order follow what is drawn. It is
 * Tailwind's own max-md query, in rem, so it moves with the browser's default
 * font size exactly as the max-md and md classes do.
 */
export const PHONE_QUERY = '(width < 48rem)'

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
