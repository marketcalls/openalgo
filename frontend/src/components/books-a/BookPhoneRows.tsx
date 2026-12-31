import { ArrowUpDown, ChevronDown, ChevronRight } from 'lucide-react'
import type { ReactNode } from 'react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { Skeleton } from '@/components/ui/skeleton'
import { cn } from '@/lib/utils'
import { MICRO, RULE } from './bookStyles'

/*
 * The phone rendering of the Positions and Investor Summary tables: one
 * two-line row per position with its actions on a third line, so nothing
 * sits off screen behind a sideways scroll. The pages decide what each row
 * holds and what its buttons do.
 */

/**
 * A labelled figure on a phone row: "Qty 250", "LTP 1,543.25". It keeps its
 * label and value together; `wrap` lets a long code (an order id, a
 * reference) break inside itself instead of running past the edge. The
 * strategy pages draw their phone rows with it too.
 */
export function RowFigure({
  label,
  value,
  className,
  wrap = false,
}: {
  label: string
  value: ReactNode
  className?: string
  wrap?: boolean
}) {
  return (
    <span className={wrap ? 'min-w-0 [overflow-wrap:anywhere]' : 'whitespace-nowrap'}>
      {label} <span className={cn('text-foreground font-mono', className)}>{value}</span>
    </span>
  )
}

/**
 * One book row: symbol and tags over the labelled figures, the amounts at the
 * right. The amounts carry no visible label; the table's column
 * names still reach a screen reader through amountLabel and percentLabel.
 */
export function BookPhoneRow({
  symbol,
  tags,
  owner,
  amount,
  amountLabel,
  figures,
  percent,
  percentLabel,
  note,
  actions,
}: {
  symbol: ReactNode
  tags: string[]
  /** Whose position the row is, after the tags. */
  owner?: ReactNode
  amount: ReactNode
  /** The table's name for the amount column, read before the figure. */
  amountLabel?: string
  figures: ReactNode
  percent: ReactNode
  /** The table's name for the percent column, read before the figure. */
  percentLabel?: string
  note?: string
  actions?: ReactNode
}) {
  return (
    <div className="border-grid flex flex-col gap-1 border-b px-3 py-3">
      <div className="flex items-start justify-between gap-3">
        <div className="flex min-w-0 flex-wrap items-center gap-1.5 text-sm leading-5 font-medium">
          {symbol}
          {tags.map((tag) => (
            <Badge key={tag} variant="secondary" className="font-mono">
              {tag}
            </Badge>
          ))}
          {owner}
        </div>
        <div className="shrink-0 text-right font-mono text-sm leading-5">
          {amountLabel ? <span className="sr-only">{amountLabel} </span> : null}
          {amount}
        </div>
      </div>
      <div className="flex items-baseline justify-between gap-3">
        <div className="text-text-2 flex min-w-0 flex-wrap gap-x-3 gap-y-0.5 text-xs leading-4">
          {figures}
        </div>
        <div className="shrink-0 text-right font-mono text-xs leading-4">
          {percentLabel ? <span className="sr-only">{percentLabel} </span> : null}
          {percent}
        </div>
      </div>
      {note ? <p className="text-text-2 text-xs leading-4">{note}</p> : null}
      {actions ? <div className="mt-1 flex justify-end gap-2">{actions}</div> : null}
    </div>
  )
}

/** A group heading in the phone list: the whole row folds its positions away. */
export function BookPhoneGroup({
  name,
  count,
  collapsed,
  onToggle,
  amount,
  percent,
}: {
  name: string
  count: number
  collapsed: boolean
  onToggle: () => void
  amount: ReactNode
  percent: ReactNode
}) {
  return (
    <button
      type="button"
      aria-expanded={!collapsed}
      onClick={onToggle}
      className={cn(
        'bg-raised/60 hover:bg-raised flex min-h-11 w-full items-center gap-2 border-b border-line px-3 text-left focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-ring',
        RULE
      )}
    >
      {collapsed ? (
        <ChevronRight aria-hidden="true" className="text-text-3 size-4 shrink-0" />
      ) : (
        <ChevronDown aria-hidden="true" className="text-text-3 size-4 shrink-0" />
      )}
      <span className="min-w-0 text-sm font-medium [overflow-wrap:anywhere]">{name}</span>
      <Badge variant="count">{count}</Badge>
      <span className="ml-auto flex shrink-0 items-baseline gap-2 font-mono">
        <span className="text-sm">{amount}</span>
        <span className="text-xs">{percent}</span>
      </span>
    </button>
  )
}

/** The list's total, at its end. */
export function BookPhoneFooter({ children }: { children: ReactNode }) {
  return (
    <div
      className={cn(
        'bg-raised flex min-h-11 items-center justify-between gap-3 border-b border-line px-3 text-sm',
        RULE
      )}
    >
      {children}
    </div>
  )
}

/** Three placeholder rows while the book loads. */
export function BookPhoneSkeleton() {
  return (
    <div aria-hidden="true">
      {[0, 1, 2].map((row) => (
        <div key={row} className="border-grid flex flex-col gap-2 border-b px-3 py-4">
          <div className="flex justify-between gap-6">
            <Skeleton className="h-4 w-32" />
            <Skeleton className="h-4 w-20" />
          </div>
          <div className="flex justify-between gap-6">
            <Skeleton className="h-3 w-56" />
            <Skeleton className="h-3 w-12" />
          </div>
        </div>
      ))}
    </div>
  )
}

/**
 * The phone list's header: the first column's name, and a Sort menu with the
 * columns the desktop table sorts by. Choosing a column does
 * what a click on its table header does.
 */
export function BookPhoneSortHeader<T extends string | number | null>({
  label,
  options,
  current,
  onSort,
}: {
  label: string
  options: Array<{ column: T; label: string }>
  current: T
  onSort: (column: T) => void
}) {
  return (
    <div
      className={cn(
        // No right inset: the button's own 12 puts Sort in line with the row figures.
        'bg-raised flex h-11 items-center justify-between border-b border-line pl-3',
        RULE
      )}
    >
      <span className={MICRO}>{label}</span>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button variant="ghost" className="h-11 px-3">
            <ArrowUpDown />
            Sort
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="min-w-40">
          {options.map((option) => (
            <DropdownMenuCheckboxItem
              key={String(option.column)}
              checked={current === option.column}
              onSelect={() => onSort(option.column)}
              className="min-h-11"
            >
              {option.label}
            </DropdownMenuCheckboxItem>
          ))}
        </DropdownMenuContent>
      </DropdownMenu>
    </div>
  )
}
