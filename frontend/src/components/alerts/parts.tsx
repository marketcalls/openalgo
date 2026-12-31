import { ArrowLeft } from 'lucide-react'
import { Link } from 'react-router'
import { RULE } from '@/components/platforms/parts'
import { Button } from '@/components/ui/button'
import { MICRO } from '@/lib/classes'
import { cn } from '@/lib/utils'

/*
 * Parts shared by the alerts family: /alerts, /slack, /discord, /whatsapp and
 * the four /telegram pages. Each is presentational; the pages keep their
 * requests, handlers and toasts.
 */

/**
 * The page's root, which carries data-page-flush: the frame drops its padding
 * so the panels tile on hairlines to its edges, and the height keeps a column
 * rule running to the status strip.
 */
export const PAGE = 'flex min-h-full flex-col'

/** Labels over figures and grid columns. */
export { MICRO }

/**
 * The 56 band of a page reached from another: the way back, then the page's
 * sentence. The top bar shows the title, so the heading is for screen readers
 * only. The back link is 32, and 44 on a phone.
 */
export function BackBand({
  heading,
  description,
  back,
}: {
  heading: string
  description: string
  back: { to: string; label: string }
}) {
  return (
    <div
      className={cn(
        'flex min-h-14 items-center gap-2 border-b border-line bg-surface p-3 xl:px-4',
        RULE
      )}
    >
      <Button asChild variant="ghost" size="icon" className="-ml-1 max-md:size-11">
        <Link to={back.to} aria-label={back.label}>
          <ArrowLeft />
        </Link>
      </Button>
      <h1 className="sr-only">{heading}</h1>
      <p className="text-sm leading-5 text-text-2">{description}</p>
    </div>
  )
}

/** A panel title with its one-line note beside it, or under it on a phone. */
export const PANEL_HEADER = 'flex flex-col gap-0.5 md:flex-row md:items-baseline md:gap-2'
export const PANEL_NOTE = 'md:text-xs md:leading-4'

/** One figure under its label; four make a strip, two by two on a phone. */
export function Figure({ label, value }: { label: string; value: number }) {
  return (
    <div
      className={cn(
        'border-b border-line p-3 max-md:odd:border-r md:not-last:border-r xl:p-4',
        RULE
      )}
    >
      <p className={MICRO}>{label}</p>
      <p className="mt-1 font-mono text-base leading-6 text-foreground">{value}</p>
    </div>
  )
}
