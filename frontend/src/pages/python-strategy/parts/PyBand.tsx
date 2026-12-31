import { ArrowLeft } from 'lucide-react'
import type { ReactNode } from 'react'
import { Link } from 'react-router'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'
import { INSET, RULE } from './styles'

/**
 * The page band under the top bar. The page keeps its own heading in the
 * document for screen readers and tests while the top bar shows the title.
 * Sub-pages lead with the way back; on a phone the way back, the context and
 * the actions each take their own line. Below 1024 the band may wrap, so a page
 * whose actions leave the context no room gives them a row of their own.
 */
export function PyBand({
  title,
  back = false,
  backLabelClassName,
  context,
  contextClassName,
  actions,
  actionsClassName,
}: {
  title: ReactNode
  /** The ghost link back to the strategy list, on every sub-page. */
  back?: boolean
  /** Hides the back link's words where the band is short of room (it keeps its name). */
  backLabelClassName?: string
  context?: ReactNode
  /** Added to the context's row, such as top alignment for a context two lines high. */
  contextClassName?: string
  actions?: ReactNode
  actionsClassName?: string
}) {
  return (
    <div
      className={cn(
        'bg-surface flex flex-wrap items-center gap-x-3 gap-y-2 border-b border-line py-3 md:min-h-14 md:py-2 lg:flex-nowrap',
        INSET,
        RULE
      )}
    >
      <h1 className="sr-only">{title}</h1>
      {back ? (
        <>
          <Button
            variant="ghost"
            asChild
            className="-ml-2 h-11 shrink-0 px-2 max-md:w-full max-md:justify-start md:h-9 xl:h-8"
          >
            <Link to="/python">
              <ArrowLeft className="h-4 w-4" />
              <span className={backLabelClassName}>Back to Python Strategies</span>
            </Link>
          </Button>
          {context ? (
            <span aria-hidden="true" className="bg-line hidden h-5 w-px shrink-0 md:block" />
          ) : null}
        </>
      ) : null}
      {context ? (
        <div
          className={cn(
            'flex w-full min-w-0 items-center gap-2 md:w-auto md:flex-1',
            contextClassName
          )}
        >
          {context}
        </div>
      ) : (
        <div className="hidden flex-1 md:block" />
      )}
      {actions ? (
        <div
          className={cn(
            'flex w-full min-w-0 items-center gap-2 md:ml-auto md:w-auto md:shrink-0',
            actionsClassName
          )}
        >
          {actions}
        </div>
      ) : null}
    </div>
  )
}
