import { RULE } from '@/components/platforms/parts'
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
export const MICRO =
  'text-xs leading-4 font-medium tracking-[0.06em] text-text-3 uppercase font-stretch-[90%]'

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
