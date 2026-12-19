import { ArrowLeft } from 'lucide-react'
import type * as React from 'react'
import { Link } from 'react-router'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardAction, CardHeader, CardTitle } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import { TableCell, TableRow } from '@/components/ui/table'
import { cn } from '@/lib/utils'

/*
 * The parts the seven admin pages share (Paper AdminBand, AdminSummaryStrip and
 * the SectionPanel they sit in). Layout only: every page keeps its own data,
 * requests and handlers.
 */

/** A hairline that turns dashed in Analyzer. */
export const RULE = '[--tw-border-style:var(--rule-style)]'

/** The micro label: 12 caps in text-3, as table heads draw it. */
export const MICRO =
  'text-text-3 text-xs leading-4 font-medium tracking-[0.06em] uppercase font-stretch-[90%]'

/** A page action: 44 on phones, 36 on tablets, 32 on desktop. */
export const BAND_BUTTON = 'h-11 px-[15px] md:h-9 xl:h-8 xl:px-[11px]'

/** An icon action inside a row: a 44 target on phones, drawn at 24 from 768. */
export const ROW_ICON = "size-11 md:size-6 [&_svg:not([class*='size-'])]:size-4"

/** Table cells inset 12 on touch widths and 16 on desktop, as the panels are. */
export const TABLE_INSET =
  '[&_td:first-child]:pl-3 [&_th:first-child]:pl-3 [&_td:last-child]:pr-3 [&_th:last-child]:pr-3 xl:[&_td:first-child]:pl-4 xl:[&_th:first-child]:pl-4 xl:[&_td:last-child]:pr-4 xl:[&_th:last-child]:pr-4'

type AdminPageProps = React.ComponentProps<'div'> & {
  /** The page's heading. The top bar shows the title, so here it is for assistive technology. */
  title: string
}

/**
 * The page body edge to edge (the frame drops its padding for a data-page-flush root), so
 * the bands and panels meet the rail and the status strip on hairlines, as the boards draw
 * them. From 768 it fills the height between the top bar and the status strip (the space the
 * frame leaves, --frame-h), so a summary strip sits at the foot even under a short list.
 */
export function AdminPage({ title, className, children, ...props }: AdminPageProps) {
  return (
    <div
      data-page-flush
      data-slot="admin-page"
      className={cn('flex min-w-0 flex-col md:min-h-[calc(100dvh-var(--frame-h))]', className)}
      {...props}
    >
      <h1 className="sr-only">{title}</h1>
      {children}
    </div>
  )
}

type AdminBandProps = {
  /** The way back to the hub, at the band's start. */
  back?: React.ReactNode
  description?: React.ReactNode
  actions?: React.ReactNode
  className?: string
}

/** The band under the top bar: the page's sub line at the left, its actions at the right. */
export function AdminBand({ back, description, actions, className }: AdminBandProps) {
  return (
    <div
      data-slot="admin-band"
      className={cn(
        'bg-surface flex min-h-14 flex-wrap items-center gap-x-4 gap-y-3 border-b border-line px-3 py-3 xl:px-4',
        RULE,
        className
      )}
    >
      {back || description ? (
        <div className={cn('flex min-w-0 items-center gap-2', description && 'flex-1 basis-72')}>
          {back}
          {description ? (
            <div className="text-text-2 min-w-0 flex-1 text-xs leading-4 md:text-sm md:leading-5">
              {description}
            </div>
          ) : null}
        </div>
      ) : null}
      {actions ? (
        // Beside a sub line the actions take their own full-width row on phones; beside the
        // back button alone they stay on its row.
        <div
          className={cn(
            'flex items-center gap-2',
            description
              ? 'w-full *:flex-1 md:ml-auto md:w-auto md:*:flex-none'
              : 'ml-auto *:flex-none'
          )}
        >
          {actions}
        </div>
      ) : null}
    </div>
  )
}

/** The labelled "Back" button the newer admin pages carry. */
export function BackToAdmin() {
  return (
    <Button asChild variant="ghost" size="sm" className="h-11 md:h-7">
      <Link to="/admin">
        <ArrowLeft aria-hidden="true" /> Back
      </Link>
    </Button>
  )
}

/** The arrow back to the hub on the pages that draw it without a word. */
export function BackArrow() {
  return (
    <Button asChild variant="ghost" size="icon-sm" className="size-11 md:size-7">
      <Link to="/admin" aria-label="Back">
        <ArrowLeft aria-hidden="true" />
      </Link>
    </Button>
  )
}

type AdminPanelProps = Omit<React.ComponentProps<typeof Card>, 'title'> & {
  title: React.ReactNode
  /** A short fact beside the title, such as a count. */
  meta?: React.ReactNode
  actions?: React.ReactNode
  /** On phones the actions take their own full-width row under the title. */
  stackActions?: boolean
}

/** A section on hairlines: a 40 header with its title, then the body. */
export function AdminPanel({
  title,
  meta,
  actions,
  stackActions = false,
  className,
  children,
  ...props
}: AdminPanelProps) {
  return (
    <Card className={cn('bg-surface min-w-0 border-0', className)} {...props}>
      <CardHeader className="gap-x-3">
        <div className="flex min-w-0 flex-wrap items-baseline gap-x-2 gap-y-0.5 self-center">
          <CardTitle>{title}</CardTitle>
          {meta ? <span className="text-text-2 text-xs leading-4">{meta}</span> : null}
        </div>
        {actions ? (
          <CardAction
            className={cn(
              'gap-2',
              stackActions &&
                'max-md:col-span-2 max-md:col-start-1 max-md:row-span-1 max-md:row-start-2 max-md:justify-self-stretch'
            )}
          >
            {actions}
          </CardAction>
        ) : null}
      </CardHeader>
      {children}
    </Card>
  )
}

/** The one-line description a panel carries under its header. */
export function PanelNote({ className, ...props }: React.ComponentProps<'p'>) {
  return (
    <p className={cn('text-text-2 px-(--card-pad) py-2 text-xs leading-4', className)} {...props} />
  )
}

type SummaryItem = { label: string; value: React.ReactNode }

/**
 * The counts. On phones they sit under the band as three cells; from 768 they
 * are the strip at the foot, held above the status strip while the list scrolls.
 */
export function AdminSummaryStrip({ items, loading }: { items: SummaryItem[]; loading?: boolean }) {
  return (
    <dl
      data-slot="admin-summary-strip"
      className={cn(
        'bg-surface z-10 flex border-b border-line md:sticky md:bottom-7 md:order-last md:border-t md:border-b-0',
        RULE
      )}
    >
      {items.map((item) => (
        <div
          key={item.label}
          className={cn(
            'flex min-w-0 flex-1 flex-col justify-between gap-1 border-r border-line px-3 py-2 last:border-r-0 md:h-10 md:flex-none md:flex-row md:items-center md:justify-start md:gap-3 md:py-0 md:last:border-r xl:px-4',
            RULE
          )}
        >
          <dt className={MICRO}>{item.label}</dt>
          <dd className="text-foreground font-mono text-sm leading-5 font-medium">
            {loading ? <Skeleton className="h-4 w-6" /> : item.value}
          </dd>
        </div>
      ))}
    </dl>
  )
}

/** An exchange code as sent: a neutral mono tag, filled or outlined. */
export function ExchangeTag({
  code,
  outline = false,
  className,
}: {
  code: string
  outline?: boolean
  className?: string
}) {
  return (
    <Badge variant={outline ? 'outline' : 'secondary'} className={cn('font-mono', className)}>
      {code}
    </Badge>
  )
}

/** Placeholder rows in the loaded table's shape while the first answer is out. */
export function SkeletonRows({
  rows,
  widths,
  className,
}: {
  rows: number
  /** One Tailwind width per column. */
  widths: string[]
  className?: string
}) {
  return (
    <>
      {Array.from({ length: rows }, (_, row) => (
        <TableRow key={row} aria-hidden="true" className={cn('hover:bg-transparent', className)}>
          {widths.map((width, column) => (
            <TableCell key={column}>
              <Skeleton className={cn('h-3.5', width)} />
            </TableCell>
          ))}
        </TableRow>
      ))}
    </>
  )
}
