import type { LucideIcon } from 'lucide-react'
import type { ReactNode } from 'react'
import { cn } from '@/lib/utils'
import { GUTTER, MICRO, RULE, TITLE_LARGE } from './publicStyles'

/**
 * The head of a Home section: a micro label with its icon and the title at the
 * left, the lede at the right from tablets up, over a hairline.
 */
export function SectionHead({
  icon: Icon,
  label,
  title,
  lede,
}: {
  icon: LucideIcon
  label: string
  title: ReactNode
  lede: ReactNode
}) {
  return (
    <div
      className={cn(
        'grid gap-3 border-b border-line pt-8 pb-6 md:grid-cols-2 md:items-end md:gap-6 md:pt-10 md:pb-8 lg:grid-cols-[minmax(0,1fr)_28rem] xl:grid-cols-2 xl:gap-12 xl:pt-12',
        GUTTER,
        RULE
      )}
    >
      <div className="flex flex-col gap-3">
        <span className={cn(MICRO, 'inline-flex items-center gap-1.5')}>
          <Icon aria-hidden="true" className="size-4" />
          {label}
        </span>
        <h2 className={cn(TITLE_LARGE, 'text-foreground')}>{title}</h2>
      </div>
      <p className="max-w-[45rem] text-sm leading-5 text-text-2 md:text-base md:leading-6">
        {lede}
      </p>
    </div>
  )
}
