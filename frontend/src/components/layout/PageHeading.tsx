import { useLocation } from 'react-router'
import { cn } from '@/lib/utils'
import { pageHeading } from './navPlace'

/** The page title, with its parent in text-3 before it from 768 up. */
export function PageHeading({ className }: { className?: string }) {
  const { pathname } = useLocation()
  const { title, parent } = pageHeading(pathname)

  return (
    <div className={cn('flex min-w-0 items-baseline gap-2', className)}>
      {parent && (
        <>
          <span className="hidden shrink-0 text-sm whitespace-nowrap text-text-3 md:inline">
            {parent}
          </span>
          <span aria-hidden="true" className="hidden text-sm text-text-3 md:inline">
            /
          </span>
        </>
      )}
      <span className="truncate text-lg leading-7 font-semibold text-foreground">{title}</span>
    </div>
  )
}
