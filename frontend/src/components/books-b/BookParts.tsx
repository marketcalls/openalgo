import { ArrowDown, ArrowUp, ChevronsUpDown, CircleAlert, type LucideIcon } from 'lucide-react'
import type { ReactNode } from 'react'
import type { QuotesData } from '@/api/trading'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Spinner } from '@/components/ui/page-loader'
import { Skeleton } from '@/components/ui/skeleton'
import { TableCell, TableHead, TableRow } from '@/components/ui/table'
import { cn } from '@/lib/utils'
import { RULE } from './bookStyles'

/*
 * The parts Order Book, Trade Book and Action Center share. Each page keeps
 * its own data, handlers and words; these only draw.
 */

/** A label in front of a figure that the column header names on wider screens. */
export function PhoneLabel({ children }: { children: string }) {
  return <span className="text-text-2 font-sans text-xs md:hidden">{children} </span>
}

/** The on-state of a Filters button: an accent dot at its top right. */
export function FilterDot() {
  return (
    <span
      aria-hidden="true"
      className="bg-brand absolute top-1 right-1 size-1.5 rounded-full md:-top-0.5 md:-right-0.5"
    />
  )
}

/**
 * One filter toggle. Defined at module scope so it keeps its identity across
 * renders: a component declared inside the page is a new type on each render,
 * and the button would be remounted, losing keyboard focus, on every toggle.
 */
export function FilterChip({
  label,
  active,
  onToggle,
  mono = false,
}: {
  label: string
  active: boolean
  onToggle: () => void
  /** Codes (NSE, CNC) are mono; words (Open, Buy) are not. */
  mono?: boolean
}) {
  return (
    <Button
      variant="outline"
      size="sm"
      aria-pressed={active}
      className={cn(
        'rounded-full px-3 max-md:h-9 max-md:px-3.5 max-md:text-sm',
        mono && 'font-mono',
        active
          ? 'border-brand bg-brand-soft text-brand hover:bg-brand-soft active:bg-brand-soft'
          : 'border-line bg-raised hover:bg-pressed'
      )}
      onClick={onToggle}
    >
      {label}
    </Button>
  )
}

/** The row under the band while a filter is on: the values, then Clear All. */
export function ActiveFiltersRow({
  values,
  mono = false,
  onClear,
  clearLabel,
}: {
  values: string[]
  mono?: boolean
  onClear: () => void
  /** The accessible name the page gives its Clear All button, if it gives one. */
  clearLabel?: string
}) {
  return (
    <div
      className={cn(
        'bg-surface flex min-h-10 flex-wrap items-center gap-2 border-b border-line px-3 py-1.5 xl:px-4',
        RULE
      )}
    >
      <span className="text-text-2 text-xs leading-4">Active Filters:</span>
      {values.map((value) => (
        <Badge key={value} variant="accent" className={cn(mono && 'font-mono')}>
          {value}
        </Badge>
      ))}
      <Button
        variant="danger-outline"
        size="xs"
        className="max-md:h-11 max-md:px-3 max-md:text-sm"
        onClick={onClear}
        aria-label={clearLabel}
      >
        Clear All
      </Button>
    </div>
  )
}

export interface SummaryItem {
  label: string
  value: ReactNode
  /** The one count that asks for attention (Action Center's pending). */
  warn?: boolean
}

/**
 * The counts under the band: label and figure pairs in one 40 high strip,
 * and on a phone a row of cells with the figure under its label. Counts are
 * context, not money, so every figure is in ink.
 */
export function SummaryStrip({ items, columns }: { items: SummaryItem[]; columns: string }) {
  return (
    <dl
      className={cn(
        'bg-raised grid gap-x-3 border-b border-line px-3 py-2 md:flex md:h-10 md:items-center md:gap-8 md:py-0 xl:px-4',
        columns,
        RULE
      )}
    >
      {items.map((item) => (
        <div
          key={item.label}
          className="flex min-w-0 flex-col gap-0.5 md:flex-row md:items-baseline md:gap-2"
        >
          <dt className="text-text-2 text-xs leading-4 break-words">{item.label}</dt>
          <dd
            className={cn(
              'font-mono text-base leading-6 font-medium tabular-nums md:text-sm md:leading-5',
              item.warn ? 'text-warning' : 'text-foreground'
            )}
          >
            {item.value}
          </dd>
        </div>
      ))}
    </dl>
  )
}

/**
 * A sortable column header. The click handler is the page's own; while the
 * book shows a state instead of rows the page passes none and the caret stays
 * as a picture of the order the rows will come in.
 */
export function SortHead({
  label,
  active,
  direction,
  onSort,
  align = 'left',
  className,
}: {
  label: string
  active: boolean
  direction: 'asc' | 'desc'
  onSort?: () => void
  align?: 'left' | 'right'
  className?: string
}) {
  const Caret = !active ? ChevronsUpDown : direction === 'asc' ? ArrowUp : ArrowDown
  return (
    <TableHead
      className={cn(
        onSort && 'hover:text-foreground cursor-pointer transition-colors',
        active && 'text-foreground',
        align === 'right' && 'text-right',
        className
      )}
      onClick={onSort}
    >
      <div className={cn('flex items-center gap-1', align === 'right' && 'justify-end')}>
        {align === 'right' && <Caret aria-hidden="true" className="size-3 shrink-0" />}
        {label}
        {align === 'left' && <Caret aria-hidden="true" className="size-3 shrink-0" />}
      </div>
    </TableHead>
  )
}

/** One full-width row of a table body that shows a state instead of rows. */
export function StateRow({ colSpan, children }: { colSpan: number; children: ReactNode }) {
  return (
    <TableRow className="hover:bg-transparent max-md:block">
      <TableCell colSpan={colSpan} className="p-0 whitespace-normal max-md:block">
        {children}
      </TableCell>
    </TableRow>
  )
}

/** A failed read, in the book's own words: never shown as an empty book or a zero. */
export function BookError({ message }: { message: string }) {
  return (
    <div className="flex flex-col items-center justify-center gap-3 px-6 py-12 text-center">
      <CircleAlert aria-hidden="true" className="text-loss size-6" />
      <p className="text-foreground text-sm leading-5">{message}</p>
    </div>
  )
}

/** An empty book: an icon, the page's own sentence and, when it has one, its button. */
export function BookEmpty({
  icon: Icon,
  title,
  action,
}: {
  icon: LucideIcon
  title: string
  action?: ReactNode
}) {
  return (
    <div className="flex flex-col items-center justify-center px-6 py-10 text-center">
      <Icon aria-hidden="true" className="text-text-3 size-6" />
      <p className="text-foreground pt-3 text-sm leading-5 font-medium">{title}</p>
      {action ? <div className="flex pt-4">{action}</div> : null}
    </div>
  )
}

/** Placeholder rows while the first read is on its way, one block per column. */
export function SkeletonRows({
  rows,
  widths,
  rowClassName,
}: {
  rows: number
  /** One width class per column, in column order. */
  widths: string[]
  rowClassName?: string
}) {
  return (
    <>
      {Array.from({ length: rows }, (_, row) => (
        // react-doctor-disable-next-line react-doctor/no-array-index-as-key -- placeholder rows carry no data and never reorder
        <TableRow
          key={row}
          aria-hidden="true"
          className={cn(
            'hover:bg-transparent max-md:flex max-md:flex-wrap max-md:gap-2 max-md:px-3 max-md:py-3 max-md:[&>td]:p-0! max-md:[&>td:nth-child(n+4)]:hidden',
            rowClassName
          )}
        >
          {widths.map((width, column) => (
            // react-doctor-disable-next-line react-doctor/no-array-index-as-key -- one placeholder per fixed column
            <TableCell key={column}>
              <Skeleton className={cn('h-3', width)} />
            </TableCell>
          ))}
        </TableRow>
      ))}
    </>
  )
}

/**
 * The quote block of Modify Order: eight figures, four across from 640 and
 * two label and figure pairs per line on a phone. Every figure is in ink,
 * because a bid or a day's high is not a profit.
 */
export function MarketData({
  quotes,
  isLoading,
  formatCurrency,
}: {
  quotes: QuotesData | null
  isLoading: boolean
  formatCurrency: (value: number) => string
}) {
  return (
    <div className="rounded-md border border-line p-4">
      <div className="mb-3 flex items-center justify-between">
        <span className="text-sm font-semibold">Market Data</span>
        {isLoading && <Spinner />}
      </div>
      {quotes ? (
        <dl className="grid grid-cols-2 gap-x-6 gap-y-2 text-sm sm:grid-cols-4 sm:gap-y-3">
          {[
            ['LTP', formatCurrency(quotes.ltp)],
            ['Bid', formatCurrency(quotes.bid)],
            ['Ask', formatCurrency(quotes.ask)],
            ['Prev Close', formatCurrency(quotes.prev_close)],
            ['Open', formatCurrency(quotes.open)],
            ['High', formatCurrency(quotes.high)],
            ['Low', formatCurrency(quotes.low)],
            ['Volume', quotes.volume.toLocaleString('en-IN')],
          ].map(([label, value]) => (
            <div
              key={label}
              className="flex items-baseline justify-between gap-2 sm:flex-col sm:justify-start sm:gap-0.5"
            >
              <dt className="text-text-2 text-xs">{label}</dt>
              <dd
                className={cn(
                  'font-mono tabular-nums',
                  label === 'LTP' ? 'font-semibold' : 'font-medium'
                )}
              >
                {value}
              </dd>
            </div>
          ))}
        </dl>
      ) : (
        <div className="text-text-2 text-sm">
          {isLoading ? 'Loading quotes...' : 'Quotes not available'}
        </div>
      )}
    </div>
  )
}
