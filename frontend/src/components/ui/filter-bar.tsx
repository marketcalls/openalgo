import type * as React from 'react'

import { cn } from '@/lib/utils'

type FilterBarProps = React.ComponentProps<'div'> & {
  /** The page's own buttons at the right end, only those the page has today. */
  actions?: React.ReactNode
  /** A second row for the filters now applied: the page's own words, tags and Clear All. */
  activeFilters?: React.ReactNode
  /** canvas for a toolbar band, surface inside a panel. */
  ground?: 'surface' | 'canvas'
  /** Draw the bottom hairline; turn it off when the band above or below already draws one. */
  hairline?: boolean
}

/*
 * The band is the control height plus 12 (6 above and below), so 28px controls make a 40px
 * band and 32px controls a 44px one. Rows wrap rather than run controls under the actions.
 * Pass role="search" or role="group" with an aria-label when the bar needs a landmark or name.
 */
function FilterBar({
  children,
  actions,
  activeFilters,
  ground = 'surface',
  hairline = true,
  className,
  ...props
}: FilterBarProps) {
  return (
    <div
      data-slot="filter-bar"
      data-ground={ground}
      className={cn(
        'flex w-full min-w-0 flex-col',
        ground === 'canvas' ? 'bg-canvas' : 'bg-surface',
        hairline && 'border-b border-line [--tw-border-style:var(--rule-style)]',
        className
      )}
      {...props}
    >
      <div
        data-slot="filter-bar-row"
        className="flex min-h-10 flex-wrap items-center justify-between gap-x-4 gap-y-2 px-3 py-1.5 xl:pl-4"
      >
        {children ? (
          <div
            data-slot="filter-bar-filters"
            className="flex min-w-0 flex-wrap items-center gap-x-4 gap-y-2"
          >
            {children}
          </div>
        ) : null}
        {actions ? (
          <div
            data-slot="filter-bar-actions"
            className="ml-auto flex shrink-0 flex-wrap items-center gap-2"
          >
            {actions}
          </div>
        ) : null}
      </div>
      {activeFilters ? (
        <div
          data-slot="filter-bar-active"
          className="border-grid text-text-2 flex min-h-9 flex-wrap items-center gap-2 border-t px-3 py-1.5 text-xs leading-4 xl:pl-4"
        >
          {activeFilters}
        </div>
      ) : null}
    </div>
  )
}

export { FilterBar }
export type { FilterBarProps }
