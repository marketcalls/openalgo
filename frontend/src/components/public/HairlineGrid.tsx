import type * as React from 'react'
import { cn } from '@/lib/utils'

/**
 * Tiles that meet on hairlines, edge to edge. Every tile draws its own right
 * and bottom rule (TILE in publicStyles); the grid is one pixel wider than its
 * frame, which clips the rule of the last column at the page edge, whatever
 * the column count.
 */
export function HairlineGrid({ className, ...props }: React.ComponentProps<'div'>) {
  return (
    <div className="overflow-hidden">
      <div className={cn('grid w-[calc(100%+1px)]', className)} {...props} />
    </div>
  )
}
