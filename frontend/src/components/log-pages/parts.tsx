import { ArrowLeft } from 'lucide-react'
import type { ReactNode } from 'react'
import { Link } from 'react-router'
import { sideVariant } from '@/components/books-b/bookStyles'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { BELOW_LG_QUERY } from '@/lib/breakpoints'
import { MICRO, MISSING, RULE } from '@/lib/classes'
import { cn } from '@/lib/utils'

/*
 * Parts shared by the logs family: the live and sandbox request logs, the
 * latency, traffic and security monitors, and the health monitor's tables.
 * Each is presentational; the pages keep their requests, timers, handlers and
 * toasts.
 */

/**
 * Below 1024 a log's tables become list rows. The test setup's matchMedia
 * answers false, so tests read the tables.
 */
export const LIST_ROWS = BELOW_LG_QUERY

/** A log table's header cell: 28 high, with the first and last columns 12 in. */
export const HEAD = 'h-7 first:pl-3 last:pr-3'

/** A request log's cell: 4 above and below the line, so a row grows when a cell wraps. */
export const CELL = 'py-1 text-xs leading-4 first:pl-3 last:pr-3'

/** A monitor table's cell: 28 high with no padding above or below; a cell that wraps, such as a long option symbol, grows its row. */
export const MONITOR_CELL = 'h-7 py-0 text-xs leading-4 first:pl-3 last:pr-3'

/** What a cell reads when the server did not send its field. */
export function Missing() {
  return <span className="text-text-3">{MISSING}</span>
}

/** An order's side: buy blue, sell orange, anything else (a basket's MULTI) neutral. */
export function ActionTag({ action }: { action?: string }) {
  if (!action) return <Missing />
  return (
    <Badge variant={sideVariant(action)} className="font-mono">
      {action}
    </Badge>
  )
}

/**
 * A monitor's band under the top bar: the way back, the page's sentence and
 * its actions. The top bar shows the title, so the heading is for screen
 * readers only. On a phone the actions share a row of their own.
 */
export function PageBand({
  heading,
  description,
  back,
  actions,
}: {
  heading: string
  description: string
  back?: { to: string; label: string }
  actions?: ReactNode
}) {
  return (
    <div
      className={cn(
        'flex flex-col gap-3 border-b border-line bg-surface px-3 py-3 md:min-h-12 md:flex-row md:items-center md:gap-4 md:py-2 xl:px-4',
        RULE
      )}
    >
      <h1 className="sr-only">{heading}</h1>
      <div className="flex min-w-0 flex-1 items-center gap-2">
        {back && (
          <Button asChild variant="ghost" size="icon-sm" className="-ml-1 max-md:size-11">
            <Link to={back.to} aria-label={back.label}>
              <ArrowLeft />
            </Link>
          </Button>
        )}
        <p className="min-w-0 text-sm leading-5 text-text-2 md:truncate">{description}</p>
      </div>
      {actions && (
        <div className="grid auto-cols-fr grid-flow-col gap-2 md:flex md:shrink-0 md:items-center">
          {actions}
        </div>
      )}
    </div>
  )
}

/**
 * One figure of a monitor's strip under its label, which is cut short rather
 * than wrapped. While `loading`, a placeholder bar stands in for the figure.
 */
export function StatCell({
  label,
  value,
  tone,
  loading = false,
}: {
  label: string
  value: ReactNode
  tone?: string
  loading?: boolean
}) {
  return (
    <div
      className={cn(
        'flex min-w-0 flex-col gap-1 border-r border-b border-line px-3 py-3 xl:px-4',
        RULE
      )}
    >
      <span className={cn(MICRO, 'truncate')}>{label}</span>
      {loading ? (
        <Skeleton className="my-1 h-4 w-10" />
      ) : (
        <span className={cn('font-mono text-lg leading-6 font-medium text-foreground', tone)}>
          {value}
        </span>
      )}
    </div>
  )
}
