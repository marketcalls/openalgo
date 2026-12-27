/**
 * What the books share: the cell metrics, the side and status tags, and the
 * symbol cell that charts its row.
 *
 * Written once so the books cannot drift: a quantity right-aligned in one
 * table and centred in the next is the kind of thing nobody files a bug
 * about and everybody notices.
 *
 * The tables are separated rather than collapsed, so every hairline belongs
 * to a cell: the column header's rule travels with the sticky header instead
 * of staying behind when the body scrolls, and it can take the Analyzer's
 * dashed rule like every other boundary between bands.
 */

import type { MouseEvent, ReactNode } from 'react'
import { Badge } from '@/components/ui/badge'
import { Spinner } from '@/components/ui/page-loader'
import type { SearchRow } from '@/lib/trading/terminal'
import { cn } from '@/lib/utils'
import { type StatusTone, statusTone } from './blotter'
import { direction } from './format'

/** The table element of every book. */
export const TABLE = 'w-full border-separate border-spacing-0 text-xs'

/** A column header: a micro label on the panel ground, over the band's rule. */
export const TH =
  'sticky top-0 z-10 h-7 whitespace-nowrap border-b border-line bg-surface px-2 text-left align-middle text-xs font-medium uppercase leading-4 tracking-[0.06em] text-text-3 font-stretch-[90%] [--tw-border-style:var(--rule-style)]'
export const TH_NUM = cn(TH, 'text-right')

/**
 * A body cell. 28 high on a desk; 44 on a touch screen narrower than a
 * landscape tablet, where the portrait dock is drawn for a finger; 36 on a
 * landscape touch tablet, so a row action's hit band (ACTION_TOUCH) stays
 * inside its own row. In a 28 row the band reaches into the next row, whose
 * band paints later and wins, so a tap on the bottom of one order's Cancel
 * would cancel the next order, which has no confirm. The row separator is
 * the grid colour and solid in every look, and the last row keeps its rule,
 * so the book ends on a line rather than fading into the panel.
 */
export const TD =
  'h-7 whitespace-nowrap border-b border-grid px-2 py-0 align-middle text-xs max-md:h-11 max-lg:pointer-coarse:h-11 lg:pointer-coarse:h-9'
export const TD_NUM = cn(TD, 'text-right font-mono tabular-nums')
/** Exchange, product, order type and other codes: mono, quieter than the figures. */
export const TD_CODE = cn(TD, 'font-mono text-text-2')

export const ROW =
  'group cursor-pointer transition-colors duration-120 ease-out hover:bg-raised motion-reduce:transition-none'
/** The charted row, the watchlist's marker: the pressed ground and the accent rule at its left. */
export const ROW_ACTIVE =
  'bg-pressed! [&>td:first-child]:shadow-[inset_2px_0_0_0_var(--color-brand)]'

/**
 * The size of a 24px dock action off a desk, where a finger presses it. A
 * phone draws it at 44 and a portrait tablet at 36; a landscape tablet
 * keeps the drawn 24 and reaches 34 with an invisible band 5 above and 5
 * below (it is measured from inside the 1px border), which TD's 36 row on
 * that screen holds with room to spare, so it never reaches the next row.
 */
export const ACTION_TOUCH =
  'max-md:h-11 max-md:px-3 max-md:text-sm md:max-lg:pointer-coarse:h-9 md:max-lg:pointer-coarse:px-3 md:max-lg:pointer-coarse:text-sm lg:pointer-coarse:relative lg:pointer-coarse:after:absolute lg:pointer-coarse:after:inset-x-0 lg:pointer-coarse:after:-inset-y-1.5'

/**
 * The "--" of a figure the row does not have. text-3 on the panel, text-2 on
 * the charted row, where text-3 on the pressed ground falls under 4.5:1.
 */
export function placeholderClass(active: boolean): string {
  return active ? 'text-text-2' : 'text-text-3'
}

/** Profit and loss on a signed figure: an outcome. */
export function toneClass(value: number): string {
  const d = direction(value)
  if (d === 'up') return 'text-profit'
  if (d === 'down') return 'text-loss'
  return 'text-text-2'
}

/** A net quantity is a side, not an outcome: long in the buy colour, short in the sell colour. */
export function netQtyClass(quantity: number): string {
  const d = direction(quantity)
  if (d === 'up') return 'text-buy'
  if (d === 'down') return 'text-sell'
  return 'text-text-2'
}

/** BUY or SELL as a side tag; anything else as a neutral one, printed as it came. */
export function SideTag({ action }: { action: string }) {
  const variant = action === 'BUY' ? 'buy' : action === 'SELL' ? 'sell' : 'outline'
  return (
    <Badge variant={variant} className="font-mono">
      {action}
    </Badge>
  )
}

/**
 * Whether a click on a row should chart it. A click that landed on a button
 * inside the row (Cancel, Modify, Close) is that button's, not the row's.
 */
export function isRowClick(e: MouseEvent<HTMLElement>): boolean {
  return !(e.target as HTMLElement).closest('button, a, input, [role="dialog"]')
}

export function isActiveRow(
  activeSymbol: string | null | undefined,
  row: { symbol: string; exchange: string }
): boolean {
  return activeSymbol === `${row.exchange}:${row.symbol}`
}

/**
 * The symbol, as a real button that loads the row into the focused pane.
 * Pointer users get the whole row through isRowClick; this is the same
 * action for the keyboard, and it is where the charted state is announced.
 */
export function SymbolCell({
  symbol,
  exchange,
  active,
  onPick,
  children,
}: {
  symbol: string
  exchange: string
  active: boolean
  onPick(row: SearchRow): void
  children?: ReactNode
}) {
  return (
    <td className={cn(TD, 'font-mono font-medium text-foreground')}>
      <button
        type="button"
        onClick={() => onPick({ symbol, exchange })}
        aria-label={`Chart ${symbol} on ${exchange}`}
        aria-current={active ? true : undefined}
        className="rounded-sm text-left focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-ring"
      >
        {symbol}
      </button>
      {children}
    </td>
  )
}

/**
 * The status pill for each order-status tone. Exported so any book that
 * prints an order status reads it as `STATUS_VARIANT[statusTone(status)]`
 * and words the broker sends ("trigger pending", "open pending") take the
 * same tone everywhere.
 */
export const STATUS_VARIANT = {
  working: 'status-working',
  done: 'status-done',
  failed: 'status-failed',
  off: 'status-off',
  unknown: 'status-unknown',
} as const satisfies Record<StatusTone, string>

/**
 * A status in the broker's own words, beside a dot that carries the tone.
 * Recognised ones take a tone; the rest are printed as they came beside an
 * empty ring, so a status this file has never heard of is still a status on
 * screen and not a blank cell. Working is text-2 in every look, never the
 * accent, which would read as the current thing.
 */
export function StatusBadge({ status }: { status: string }) {
  return (
    <Badge variant={STATUS_VARIANT[statusTone(status)]} className="capitalize">
      {status || 'unknown'}
    </Badge>
  )
}

/**
 * The row a book shows while it has none: the book's own words, under a
 * spinner while it loads. No glyph beside them: the engine's set has no
 * inbox, and every glyph on the terminal is the engine's.
 */
export function EmptyRows({
  colSpan,
  loading,
  children,
}: {
  colSpan: number
  loading?: boolean
  children: ReactNode
}) {
  return (
    <tr>
      <td colSpan={colSpan} className="px-2 py-8 text-center">
        <div className="flex flex-col items-center gap-2">
          {loading && <Spinner size={24} className="text-text-3" />}
          <span className="text-sm font-medium text-foreground">{children}</span>
        </div>
      </td>
    </tr>
  )
}
