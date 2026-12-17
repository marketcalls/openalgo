/**
 * A `data_view` frame: the view `show_data` chose for a stored tool result,
 * drawn by the dashboard library in its own Card, titled and subtitled.
 *
 * Every view offers its table, the stored rows themselves in the library's
 * sortable Table, beside the chart. Under the card a line names the source.
 */

import { lazy, Suspense, useState } from 'react'
import {
  type CardHead,
  type ChosenView,
  type DataTable,
  dashboardMarkup,
  readDataView,
  tableMarkup,
} from '@/lib/agent/dataView'
import { cn } from '@/lib/utils'
import { Unreadable } from './live'
import { Note } from './snapshot/parts'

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

/** The card's subtitle: what kind of view it is, and the period a view over time spans. */
function subtitleOf(view: ChosenView): string | undefined {
  const chart = view.chart
  const kind = chart ? VIEW_NAMES[chart.view] : undefined
  const period =
    chart && (chart.view === 'lines' || chart.view === 'stacked_bars')
      ? `${chart.labels[0]} to ${chart.labels[chart.labels.length - 1]}`
      : undefined
  const words = [kind, period].filter(Boolean).join(' · ')
  return words || undefined
}

/** The library's empty Card, which it draws in its "could not be drawn" state. */
function invalidMarkup(head: CardHead): string {
  return `root = Dashboard([Section("", [Row([Card(${JSON.stringify(head.title)}, [], "full")])])])`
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
  const head: CardHead = { title: heading, subtitle: subtitleOf(view) }
  const charted = view.chart !== null && side === 'chart'
  const markup =
    failed === side
      ? invalidMarkup(head)
      : charted && view.chart
        ? dashboardMarkup(view.chart, segmented, head)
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
      <p className="mt-1.5 px-1 text-[11px] text-muted-foreground" data-view-source="">
        {source ? `Snapshot. Source: ${source}` : 'Snapshot'}
      </p>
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

/** The lines under a view: what its lines are indexed to, why it is a table, what it left out. */
function ViewNotes({ view, onChart }: { view: ChosenView; onChart: boolean }) {
  const indexedAt = onChart && view.chart?.view === 'lines' ? view.chart.indexedAt : null
  return (
    <>
      {indexedAt && <Note>Indexed to 100 at {indexedAt}</Note>}
      {view.reason && <Note>Shown as a table: {view.reason}</Note>}
      {leftOut(view.table, view.reason).map((note) => (
        <Note key={note}>{note}</Note>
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

const VIEW_NAMES: Record<string, string> = {
  rank_bars: 'Ranking',
  diverging_bars: 'Change',
  donut: 'Parts of a whole',
  stacked_bars: 'Parts over time',
  lines: 'Over time',
  dumbbell: 'Before and after',
  meter: 'In its range',
  compare: 'Side by side',
  hero: 'Headline',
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
