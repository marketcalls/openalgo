/*
 * Class strings and small helpers the four trading books share. Kept apart
 * from the components so a component file exports components only.
 */

// Panel hairlines turn dashed in Analyzer; row lines inside a list stay solid.
export { MICRO, MISSING, RULE } from '@/lib/classes'

/*
 * Below 1280 a book table can be wider than the screen: its symbol and action
 * columns stay pinned and the rest scroll between them. From there to 1536 it
 * fits until its figures are long, beside the open rail first, so the columns
 * stay pinned but draw no hairline. A pinned cell needs its own ground, so the
 * scrolled cells pass beneath it.
 */
const PIN = 'max-2xl:sticky max-2xl:z-10'
export const PIN_START = `${PIN} max-2xl:left-0 max-xl:shadow-[inset_-1px_0_0_0_var(--color-line)]`
export const PIN_END = `${PIN} max-2xl:right-0 max-xl:shadow-[inset_1px_0_0_0_var(--color-line)]`
/** The ground of a pinned header cell. */
export const PIN_HEAD = 'max-2xl:bg-raised'
/** The ground of a pinned body cell, which follows its row's hover. */
export const PIN_BODY =
  'max-2xl:bg-surface max-2xl:transition-colors max-2xl:[tr:hover>&]:bg-raised'
/**
 * The ground of a pinned cell in a group row. The row is a translucent raised
 * tint over the surface, so the cell lays the same tint over an opaque surface
 * and the scrolled totals pass beneath it unseen.
 */
export const PIN_GROUP =
  'max-2xl:bg-surface max-2xl:bg-linear-to-r max-2xl:from-raised/60 max-2xl:to-raised/60 max-2xl:[tr:hover>&]:bg-raised max-2xl:[tr:hover>&]:bg-none'
/** The ground of a pinned footer cell. */
export const PIN_FOOT = 'max-2xl:bg-raised'

/**
 * Profit above zero, loss below, ink at zero: the tone of a money figure, shared
 * with the scalping terminal and the straddle simulator so a sign reads alike.
 */
export function signTone(value: number): string {
  if (value > 0) return 'text-profit'
  if (value < 0) return 'text-loss'
  return 'text-foreground'
}

/** A band button: 44 on a phone, 36 on a tablet, 32 on desktop. */
export const BAND_BUTTON = 'h-11 md:h-9 xl:h-8'

// Book table rows: 36 on desktop and 44 on tablet, where a row's buttons are
// 36 targets; the outer columns sit 12 in, 16 from 1280.
export const BOOK_TABLE =
  '[&_tbody_td]:h-11 [&_tbody_td]:py-1 xl:[&_tbody_td]:h-9 [&_tr>*:first-child]:pl-3 [&_tr>*:last-child]:pr-3 xl:[&_tr>*:first-child]:pl-4 xl:[&_tr>*:last-child]:pr-4'
