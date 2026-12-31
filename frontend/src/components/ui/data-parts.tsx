import type { ReactNode } from 'react'
import { Badge } from '@/components/ui/badge'
import { Skeleton } from '@/components/ui/skeleton'
import { TableCell, TableRow } from '@/components/ui/table'
import { cn } from '@/lib/utils'

/**
 * A code as the server sent it, such as an exchange or a product: a neutral
 * mono tag, on the raised ground or outlined.
 */
export function CodeTag({
  children,
  outline = false,
  className,
}: {
  children: ReactNode
  outline?: boolean
  className?: string
}) {
  return (
    <Badge variant={outline ? 'outline' : 'secondary'} className={cn('font-mono', className)}>
      {children}
    </Badge>
  )
}

/**
 * Placeholder rows in the loaded table's shape while the first read is on its
 * way, one block per column. Hidden from assistive technology, since they
 * carry no data.
 */
export function SkeletonRows({
  rows,
  widths,
  rowClassName,
  blockClassName = 'h-3.5',
}: {
  rows: number
  /** One width class per column, in column order. */
  widths: string[]
  /** Layered on each row, for a table that lays its rows out again on a phone. */
  rowClassName?: string
  /** The block's height, near the loaded text's. */
  blockClassName?: string
}) {
  return (
    <>
      {Array.from({ length: rows }, (_, row) => (
        // react-doctor-disable-next-line react-doctor/no-array-index-as-key -- placeholder rows carry no data and never reorder
        <TableRow key={row} aria-hidden="true" className={cn('hover:bg-transparent', rowClassName)}>
          {widths.map((width, column) => (
            // react-doctor-disable-next-line react-doctor/no-array-index-as-key -- one placeholder per fixed column
            <TableCell key={column}>
              <Skeleton className={cn(blockClassName, width)} />
            </TableCell>
          ))}
        </TableRow>
      ))}
    </>
  )
}
