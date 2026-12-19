/*
 * Class strings and small helpers the four trading books share. Kept apart
 * from the components so a component file exports components only.
 */

// Panel hairlines turn dashed in Analyzer; row lines inside a list stay solid.
export const RULE = '[--tw-border-style:var(--rule-style)]'

export const MICRO =
  'text-xs leading-4 font-medium tracking-[0.06em] text-text-3 uppercase font-stretch-[90%]'

// The figure a page shows when the server has not sent one (decision 12).
export const MISSING = '--'

/*
 * Below 1024 a book table is wider than the screen: its symbol and action
 * columns stay pinned and the rest scroll between them (decision 59). A
 * pinned cell needs its own ground, so the scrolled cells pass beneath it.
 */
const PIN = 'max-lg:sticky max-lg:z-10'
export const PIN_START = `${PIN} max-lg:left-0 max-lg:shadow-[inset_-1px_0_0_0_var(--color-line)]`
export const PIN_END = `${PIN} max-lg:right-0 max-lg:shadow-[inset_1px_0_0_0_var(--color-line)]`
/** The ground of a pinned header cell. */
export const PIN_HEAD = 'max-lg:bg-raised'
/** The ground of a pinned body cell, which follows its row's hover. */
export const PIN_BODY = 'max-lg:bg-surface max-lg:[tr:hover>&]:bg-raised'
/**
 * The ground of a pinned cell in a group row. The row is a translucent raised
 * tint over the surface, so the cell lays the same tint over an opaque surface
 * and the scrolled totals pass beneath it unseen.
 */
export const PIN_GROUP =
  'max-lg:bg-surface max-lg:bg-linear-to-r max-lg:from-raised/60 max-lg:to-raised/60 max-lg:[tr:hover>&]:bg-raised max-lg:[tr:hover>&]:bg-none'
/** The ground of a pinned footer cell. */
export const PIN_FOOT = 'max-lg:bg-raised'

/**
 * Profit above zero, loss below, ink at zero: the tone of a money figure, shared
 * with the scalping terminal and the straddle simulator so a sign reads alike.
 */
export function signTone(value: number): string {
  if (value > 0) return 'text-profit'
  if (value < 0) return 'text-loss'
  return 'text-foreground'
}

// Book table rows: 36 on desktop and 44 on tablet, where a row's buttons are
// 36 targets; the outer columns sit 12 in, 16 from 1280.
export const BOOK_TABLE =
  '[&_tbody_td]:h-11 [&_tbody_td]:py-1 xl:[&_tbody_td]:h-9 [&_tr>*:first-child]:pl-3 [&_tr>*:last-child]:pr-3 xl:[&_tr>*:first-child]:pl-4 xl:[&_tr>*:last-child]:pr-4'
