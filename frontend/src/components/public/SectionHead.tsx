import type { LucideIcon } from 'lucide-react'
import type { ReactNode } from 'react'
import { cn } from '@/lib/utils'
import { MICRO, TITLE_LARGE } from './publicStyles'

/**
 * The head of a Home section, centred over its cards: a micro label with its
 * icon, the title, then the lede.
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
    <div className="mx-auto mb-8 flex max-w-3xl flex-col items-center gap-3 text-center md:mb-12">
      <span className={cn(MICRO, 'inline-flex items-center gap-1.5')}>
        <Icon aria-hidden="true" className="size-4" />
        {label}
      </span>
      <h2 className={cn(TITLE_LARGE, 'text-foreground')}>{title}</h2>
      <p className="text-sm leading-5 text-text-2 md:text-base md:leading-6">{lede}</p>
    </div>
  )
}
