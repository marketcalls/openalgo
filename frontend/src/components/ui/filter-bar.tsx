import type * as React from 'react'

import { cn } from '@/lib/utils'

type FilterBarProps = React.ComponentProps<'div'> & {
  /** The page's own buttons at the right end; the bar adds none of its own. */
  actions?: React.ReactNode
}

/*
 * The band is the control height plus 12 (6 above and below), so 28px controls make a 40px
 * band and 32px controls a 44px one. Rows wrap rather than run controls under the actions.
 * Pass role="search" or role="group" with an aria-label when the bar needs a landmark or name.
 */
function FilterBar({ children, actions, className, ...props }: FilterBarProps) {
  return (
    <div
      data-slot="filter-bar"
      className={cn(
        // The bottom hairline is a panel rule, so it turns dashed in Analyzer.
        'flex w-full min-w-0 flex-col border-b border-line bg-surface [--tw-border-style:var(--rule-style)]',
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
    </div>
  )
}

export { FilterBar }
export type { FilterBarProps }
