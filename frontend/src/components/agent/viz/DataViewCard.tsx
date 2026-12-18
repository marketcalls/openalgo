/**
 * A `data_view` frame: the view `show_data` chose for a stored tool result,
 * drawn by the dashboard library in its own Card, titled and subtitled.
 *
 * Every view offers its table, the stored rows themselves in the library's
 * sortable Table, beside the chart. Under the card a line names the source.
 */

import { Component, lazy, type ReactNode, Suspense, useState } from 'react'
import {
  type ChosenView,
  columnFormatter,
  type DataTable,
  readDataView,
} from '@/lib/agent/dataView'
import { cardHead, chartMarkup, invalidMarkup, tableMarkup } from '@/lib/agent/dataViewParts'
import { cn } from '@/lib/utils'
import { Unreadable } from './live'
import { Td, Th } from './snapshot/parts'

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
  const [failed, setFailed] = useState<Partial<Record<Side, true>>>({})
  const heading = title || 'Data'
  const head = cardHead(view, heading)
  const charted = view.chart !== null && side === 'chart'
  const markup =
    charted && view.chart
      ? failed.chart
        ? invalidMarkup(head)
        : chartMarkup(view.chart, segmented, head)
      : tableMarkup(view.table, head)
  const rows = <PlainRows table={view.table} />
  const drawn =
    !charted && failed.table ? (
      rows
    ) : (
      <RowsBoundary key={markup} rows={rows}>
        <Suspense fallback={<CardSkeleton />}>
          <DashboardChart
            markup={markup}
            onError={() => setFailed((was) => ({ ...was, [side]: true }))}
          />
        </Suspense>
      </RowsBoundary>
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

interface RowsBoundaryProps {
  rows: ReactNode
  children: ReactNode
}

/**
 * Shows the stored rows in place of a view the library threw on, or whose
 * chunk failed to load (a tab left open across an upgrade asks for a chunk
 * the server no longer has), so a data view never takes the page down.
 */
class RowsBoundary extends Component<RowsBoundaryProps, { failed: boolean }> {
  state = { failed: false }

  static getDerivedStateFromError() {
    return { failed: true }
  }

  componentDidCatch(error: unknown) {
    console.error('[agent viz] data view', error)
  }

  render() {
    return this.state.failed ? this.props.rows : this.props.children
  }
}

/** The stored rows as a plain table, a table per result, for when the library cannot draw them. */
function PlainRows({ table }: { table: DataTable }) {
  const tables = table.parts.length > 0 ? table.parts : [table]
  return (
    <div className="rounded-2xl border border-border bg-card py-3" data-plain-rows="">
      <p className="px-3 pb-2 text-[12px] text-muted-foreground">
        The view could not be drawn, so the stored rows are shown.
      </p>
      {tables.map((part) => (
        <StoredRows
          key={part.name ?? part.columns.map((column) => column.key).join(',')}
          table={part}
        />
      ))}
    </div>
  )
}

function StoredRows({ table }: { table: DataTable }) {
  const formats = table.columns.map((column, index) =>
    column.kind === 'number'
      ? columnFormatter(
          column,
          table.rows.map((row) => row[index])
        )
      : null
  )
  return (
    <div className="max-h-96 overflow-auto px-3">
      <table className="w-full border-collapse">
        <caption className="pb-1 text-left text-xs font-medium text-muted-foreground">
          {table.name ?? 'The rows the tool read'}
        </caption>
        <thead>
          <tr>
            {table.columns.map((column) => (
              <Th key={column.key} numeric={column.kind === 'number'}>
                {column.label}
              </Th>
            ))}
          </tr>
        </thead>
        <tbody>
          {table.rows.map((row, place) => (
            <tr key={`row-${place}`} className="border-t border-border">
              {row.map((cell, index) => {
                const format = formats[index]
                return (
                  <Td
                    key={table.columns[index].key}
                    numeric={table.columns[index].kind === 'number'}
                  >
                    {cell === null
                      ? ''
                      : typeof cell === 'number' && format
                        ? format(cell)
                        : String(cell)}
                  </Td>
                )
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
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
      {onChart && view.notes.map((note) => <Under key={note}>{note}</Under>)}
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
