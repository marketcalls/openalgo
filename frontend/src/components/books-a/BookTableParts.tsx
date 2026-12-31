import { ChevronDown, ChevronRight, ChevronsUpDown } from 'lucide-react'
import type { ReactNode } from 'react'
import { Badge } from '@/components/ui/badge'
import { TableCell, TableHead, TableRow } from '@/components/ui/table'
import { cn } from '@/lib/utils'
import { PIN_END, PIN_GROUP } from './bookStyles'

/**
 * A column header that sorts on click. Declared at module scope, not inside
 * the page: a component declared there is a new type on every render, so
 * React would remount the header on each one.
 */
export function SortableHeader<T>({
  column,
  label,
  className,
  onSort,
}: {
  column: T
  label: string
  className?: string
  onSort: (column: T) => void
}) {
  return (
    <TableHead
      className={cn('hover:text-foreground cursor-pointer select-none', className)}
      onClick={() => onSort(column)}
    >
      <div
        className={cn(
          'flex w-full items-center gap-1',
          className?.includes('text-right') && 'flex-row-reverse justify-start'
        )}
      >
        {label}
        <ChevronsUpDown aria-hidden="true" className="size-3 opacity-70" />
      </div>
    </TableHead>
  )
}

/**
 * A group's heading row in the table: a click folds its rows away. Its totals
 * sit under the P&L and P&L % columns.
 */
export function GroupHeaderRow({
  name,
  count,
  collapsed,
  onToggle,
  leadSpan,
  amount,
  percent,
}: {
  name: string
  count: number
  collapsed: boolean
  onToggle: () => void
  /** The columns before P&L, which the name spans. */
  leadSpan: number
  amount: ReactNode
  percent: ReactNode
}) {
  return (
    <TableRow className="bg-raised/60 hover:bg-raised cursor-pointer" onClick={onToggle}>
      <TableCell colSpan={leadSpan}>
        <div className="flex items-center gap-2 font-medium">
          {collapsed ? (
            <ChevronRight className="text-text-3 size-4" />
          ) : (
            <ChevronDown className="text-text-3 size-4" />
          )}
          <span>{name}</span>
          <Badge variant="count">{count}</Badge>
        </div>
      </TableCell>
      <TableCell className="text-right font-mono">{amount}</TableCell>
      <TableCell className="text-right font-mono">{percent}</TableCell>
      {/* Pinned with the Action column, so the totals pass beneath it. */}
      <TableCell className={cn(PIN_END, PIN_GROUP)} />
    </TableRow>
  )
}
