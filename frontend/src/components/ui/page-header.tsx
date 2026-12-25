import type * as React from 'react'

import { cn } from '@/lib/utils'

type PageHeaderProps = Omit<React.ComponentProps<'div'>, 'title'> & {
  /** The page's name, rendered as its heading. */
  title: React.ReactNode
  /** One line of inline content under the title, or beside it when compact. */
  description?: React.ReactNode
  /** The page's own actions at the right end: at most one primary, destructive ones in loss. */
  actions?: React.ReactNode
  /** default: a 24px title over a 14px line. compact: one 48px band with a 16px title. */
  size?: 'default' | 'compact'
  /** 1 for the page's own title; 2 when the page already has an h1 above this header. */
  level?: 1 | 2
}

/*
 * The inset lives in --page-pad (12 below 1280px, 16 above) so a page's own padding class
 * still wins at every width; a responsive class would beat it at desktop sizes.
 */
function PageHeader({
  title,
  description,
  actions,
  size = 'default',
  level = 1,
  className,
  ...props
}: PageHeaderProps) {
  const Heading = level === 1 ? 'h1' : 'h2'
  const compact = size === 'compact'
  return (
    <div
      data-slot="page-header"
      data-size={size}
      className={cn(
        'bg-surface flex w-full shrink-0 items-center gap-4 border-b border-line [--tw-border-style:var(--rule-style)]',
        '[--page-pad:12px] xl:[--page-pad:16px]',
        compact ? 'min-h-12 px-(--page-pad)' : 'p-(--page-pad)',
        className
      )}
      {...props}
    >
      <div
        data-slot="page-header-text"
        className={cn(
          'flex min-w-0 flex-1',
          compact ? 'flex-row items-baseline gap-3' : 'flex-col gap-1'
        )}
      >
        <Heading
          data-slot="page-header-title"
          className={cn(
            'text-foreground font-semibold',
            compact
              ? 'shrink-0 text-base leading-6 whitespace-nowrap'
              : 'text-2xl leading-8 tracking-[-0.02em] font-stretch-[112.5%]'
          )}
        >
          {title}
        </Heading>
        {description ? (
          <p
            data-slot="page-header-description"
            className="text-text-2 min-w-0 truncate text-sm leading-5"
          >
            {description}
          </p>
        ) : null}
      </div>
      {actions ? (
        <div data-slot="page-header-actions" className="flex min-h-8 shrink-0 items-center gap-2">
          {actions}
        </div>
      ) : null}
    </div>
  )
}

export { PageHeader }
export type { PageHeaderProps }
