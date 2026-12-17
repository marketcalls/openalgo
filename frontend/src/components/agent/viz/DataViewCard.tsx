/**
 * A `data_view` frame: the view `show_data` chose for a stored tool result,
 * drawn by the dashboard library in its own Card, titled and subtitled.
 *
 * Every view offers its table, the stored rows themselves in the library's
 * sortable Table, beside the chart. Under the card a line names the source.
 */

import { lazy, type ReactNode, Suspense, useState } from 'react'
import { type ChosenView, type DataTable, readDataView } from '@/lib/agent/dataView'
import { cardHead, chartMarkup, invalidMarkup, tableMarkup } from '@/lib/agent/dataViewParts'
import { cn } from '@/lib/utils'
import { Unreadable } from './live'

const DashboardChart = lazy(async () => ({
  default: (await import('./DashboardChart')).DashboardChart,
}))

type Side = 'chart' | 'table'

export interface DataViewCardProps {
  spec: unknown
  title?: string
  source?: string
  className?: string
}

export function DataViewCard({ spec, title, source, className }: DataViewCardProps) {
  const view = readDataView(spec)
  if (!view) return <Unreadable label={title || 'Data view'} what="data view" />
  return <DataViewFrame view={view} title={title} source={source} className={className} />
}

function DataViewFrame({
  view,
  title,
  source,
  className,
}: {
  view: ChosenView
  title?: string
  source?: string
  className?: string
}) {
  const [side, setSide] = useState<Side>(view.chart ? 'chart' : 'table')
  const [segmented, setSegmented] = useState(false)
  const [failed, setFailed] = useState<Side | null>(null)
  const heading = title || 'Data'
  const head = cardHead(view, heading)
  const charted = view.chart !== null && side === 'chart'
  const markup =
    failed === side
      ? invalidMarkup(head)
      : charted && view.chart
        ? chartMarkup(view.chart, segmented, head)
        : tableMarkup(view.table, head)
  const drawn = (
    <Suspense fallback={<CardSkeleton />}>
      <DashboardChart key={markup} markup={markup} onError={() => setFailed(side)} />
    </Suspense>
  )
  return (
    <figure className={cn('my-3 min-w-0', className)} aria-label={heading}>
      {view.chart !== null && (
        <fieldset className="m-0 mb-2 flex flex-wrap gap-1 border-0 p-0">
          <legend className="sr-only">Show as</legend>
          <Toggle pressed={side === 'chart'} onClick={() => setSide('chart')}>
            Chart
          </Toggle>
          <Toggle pressed={side === 'table'} onClick={() => setSide('table')}>
            Table
          </Toggle>
          {view.chart.view === 'donut' && side === 'chart' && (
            <Toggle pressed={segmented} onClick={() => setSegmented(!segmented)}>
              One bar
            </Toggle>
          )}
        </fieldset>
      )}
      {charted && view.chart?.view === 'dumbbell' ? (
        // @openuidev/dashboard-library 1.1.1 lays a dumbbell row out with fixed label
        // and value columns, so on a phone its track shrinks to nothing.
        <div className="overflow-x-auto" data-dumbbell-scroll>
          <div className="min-w-md">{drawn}</div>
        </div>
      ) : (
        drawn
      )}
      <ViewNotes view={view} onChart={charted} />
      <Under>{source ? `Snapshot. Source: ${source}` : 'Snapshot'}</Under>
    </figure>
  )
}

/**
 * The library's loading card, drawn before its chunk arrives: a short line and
 * a block under a slow shimmer that stops for reduced motion.
 */
function CardSkeleton() {
  return (
    <output
      className="flex min-h-[200px] flex-col gap-3 rounded-2xl border border-border bg-card px-6 py-5"
      aria-label="Loading the chart"
      data-view-skeleton=""
    >
      <span className="data-view-skel block h-3 w-[38%] rounded-lg" />
      <span className="data-view-skel block min-h-6 flex-1 rounded-lg" />
    </output>
  )
}

/** A line under the library's Card. */
function Under({ children }: { children: ReactNode }) {
  return <p className="mt-1.5 px-1 text-[11px] text-muted-foreground">{children}</p>
}

/** The lines under a view: what its lines are indexed to, why it is a table, what it left out. */
function ViewNotes({ view, onChart }: { view: ChosenView; onChart: boolean }) {
  const indexedAt = onChart && view.chart?.view === 'lines' ? view.chart.indexedAt : null
  return (
    <>
      {indexedAt && <Under>Indexed to 100 at {indexedAt}</Under>}
      {view.reason && <Under>Shown as a table: {view.reason}</Under>}
      {leftOut(view.table, view.reason).map((note) => (
        <Under key={note}>{note}</Under>
      ))}
    </>
  )
}

/**
 * What a table's read left out, a line each, but not what `reason` already says.
 * Results with columns of their own are a table each, so each says it under its name.
 */
function leftOut(table: DataTable, reason: string | null): string[] {
  if (table.parts.length > 0) {
    return table.parts.flatMap((part) =>
      leftOut(part, null).map((note) => `${part.name ?? 'A result'}: ${note}`)
    )
  }
  const notes: string[] = []
  if (table.cut && !reason?.includes(table.cut)) notes.push(sentence(table.cut))
  if (table.hidden) notes.push(sentence(table.hidden))
  if (table.dropped > 0) {
    const rows = table.dropped === 1 ? 'row was' : 'rows were'
    notes.push(`${table.dropped} more ${rows} read than this view holds.`)
  }
  return notes
}

function Toggle({
  pressed,
  onClick,
  children,
}: {
  pressed: boolean
  onClick: () => void
  children: string
}) {
  return (
    <button
      type="button"
      aria-pressed={pressed}
      onClick={onClick}
      className={cn(
        'rounded-md border border-border px-2 py-0.5 text-[11px]',
        pressed ? 'bg-muted font-medium text-foreground' : 'text-muted-foreground'
      )}
    >
      {children}
    </button>
  )
}

/** A phrase from the server as a sentence: capital first, full stop last. */
function sentence(phrase: string): string {
  return `${phrase.charAt(0).toUpperCase()}${phrase.slice(1)}.`
}
