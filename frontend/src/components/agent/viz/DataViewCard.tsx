/**
 * A `data_view` frame: the view `show_data` chose for a stored tool result.
 *
 * Every view offers its table, the stored rows themselves, beside the chart.
 * A frame whose chart cannot be read or drawn shows that table, so a reader
 * always sees the figures the tool read.
 */

import { lazy, Suspense, useState } from 'react'
import {
  type ChosenView,
  type Compare,
  columnFormatter,
  type DataTable,
  dashboardMarkup,
  figureText,
  type Hero,
  type Meter,
  readDataView,
} from '@/lib/agent/dataView'
import { cn } from '@/lib/utils'
import { Unreadable } from './live'
import { MiniRange, Note, SnapshotFrame, Td, Th } from './snapshot/parts'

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
  const [failed, setFailed] = useState(false)
  const charted = view.chart !== null && !failed
  const heading = title || 'Data'
  return (
    <SnapshotFrame
      label={heading}
      heading={heading}
      chips={view.view === 'table' ? [] : [VIEW_NAMES[view.view] ?? view.view]}
      analyze={false}
      source={source}
      className={className}
    >
      {charted && (
        <fieldset className="m-0 flex flex-wrap gap-1 border-0 px-3 pt-0 pb-2">
          <legend className="sr-only">Show as</legend>
          <Toggle pressed={side === 'chart'} onClick={() => setSide('chart')}>
            Chart
          </Toggle>
          <Toggle pressed={side === 'table'} onClick={() => setSide('table')}>
            Table
          </Toggle>
          {view.chart?.view === 'donut' && side === 'chart' && (
            <Toggle pressed={segmented} onClick={() => setSegmented(!segmented)}>
              One bar
            </Toggle>
          )}
        </fieldset>
      )}
      {charted && side === 'chart' ? (
        <ChartSide view={view} segmented={segmented} onError={() => setFailed(true)} />
      ) : (
        <TableSide table={view.table} />
      )}
      <ViewNotes view={view} onChart={charted && side === 'chart'} failed={failed} />
    </SnapshotFrame>
  )
}

/** The lines under a view: what its lines are indexed to, why it is a table, what it left out. */
function ViewNotes({
  view,
  onChart,
  failed,
}: {
  view: ChosenView
  onChart: boolean
  failed: boolean
}) {
  const indexedAt = onChart && view.chart?.view === 'lines' ? view.chart.indexedAt : null
  return (
    <>
      {indexedAt && <Note>Indexed to 100 at {indexedAt}</Note>}
      {onChart && view.notes.map((note) => <Note key={note}>{note}</Note>)}
      {view.reason && <Note>Shown as a table: {view.reason}</Note>}
      {leftOut(view.table, view.reason).map((note) => (
        <Note key={note}>{note}</Note>
      ))}
      {failed && <Note>The chart could not be drawn, so the stored rows are shown.</Note>}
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
  bars: 'Values',
  diverging_bars: 'Change',
  donut: 'Parts of a whole',
  stacked_bars: 'Parts over time',
  lines: 'Over time',
  small_multiples: 'Over time',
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

function ChartSide({
  view,
  segmented,
  onError,
}: {
  view: ChosenView
  segmented: boolean
  onError: () => void
}) {
  const chart = view.chart
  if (chart === null) return null
  if (chart.view === 'hero') return <HeroFigure chart={chart} />
  if (chart.view === 'meter') return <MeterView chart={chart} />
  if (chart.view === 'compare') return <CompareView chart={chart} />
  const markup = dashboardMarkup(chart, segmented)
  if (markup === null) return null
  const drawn = (
    <Suspense fallback={<div className="h-48" aria-hidden />}>
      <DashboardChart markup={markup} onError={onError} />
    </Suspense>
  )
  if (chart.view !== 'dumbbell') return drawn
  // @openuidev/dashboard-library 1.1.1 lays a dumbbell row out with fixed label
  // and value columns, so on a phone its track shrinks to nothing.
  return (
    <div className="overflow-x-auto" data-dumbbell-scroll>
      <div className="min-w-md">{drawn}</div>
    </div>
  )
}

function HeroFigure({ chart }: { chart: Hero }) {
  return (
    <div className="px-3 pb-3">
      <p className="font-mono text-[28px] leading-9 font-semibold tabular-nums text-foreground">
        {figureText(chart.value, chart.format)}
      </p>
      {chart.valueLabel && <p className="text-[12px] text-muted-foreground">{chart.valueLabel}</p>}
    </div>
  )
}

function MeterView({ chart }: { chart: Meter }) {
  const format = (value: number) => figureText(value, chart.format)
  return (
    <div className="space-y-1.5 px-3 pb-3">
      <p className="text-[12px] text-muted-foreground">
        {chart.valueLabel}{' '}
        <span className="font-mono font-semibold tabular-nums text-foreground">
          {format(chart.value)}
        </span>
      </p>
      <MiniRange low={chart.low} high={chart.high} value={chart.value} format={format} />
      <p className="flex justify-between text-[10px] text-muted-foreground">
        <span>{chart.lowLabel}</span>
        <span>{chart.highLabel}</span>
      </p>
    </div>
  )
}

function CompareView({ chart }: { chart: Compare }) {
  return (
    <div className="overflow-x-auto px-3 pb-3">
      <table className="w-full border-collapse">
        <caption className="sr-only">Instruments side by side</caption>
        <thead>
          <tr>
            <Th>Measure</Th>
            {chart.labels.map((label) => (
              <Th key={label} numeric>
                {label}
              </Th>
            ))}
          </tr>
        </thead>
        <tbody>
          {chart.metrics.map((metric) => {
            const format = columnFormatter(metric, metric.values)
            return (
              <tr key={metric.key} className="border-t border-border">
                <Td>{metric.label}</Td>
                {metric.values.map((value, index) => (
                  <Td key={chart.labels[index]} numeric>
                    {value === null ? '' : format(value)}
                  </Td>
                ))}
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

function TableSide({ table }: { table: DataTable }) {
  const tables = table.parts.length > 0 ? table.parts : [table]
  return (
    <>
      {tables.map((part, index) => (
        <StoredRows key={part.columns.map((column) => column.key).join(',') + index} table={part} />
      ))}
    </>
  )
}

/** A phrase from the server as a sentence: capital first, full stop last. */
function sentence(phrase: string): string {
  return `${phrase.charAt(0).toUpperCase()}${phrase.slice(1)}.`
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
    <div className="max-h-96 overflow-auto px-3 pb-3">
      <table className="w-full border-collapse">
        {table.name ? (
          <caption className="pb-1 text-left text-xs font-medium text-muted-foreground">
            {table.name}
          </caption>
        ) : (
          <caption className="sr-only">The rows the tool read</caption>
        )}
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
          {numbered(table.rows).map(({ id, row }) => (
            <tr key={id} className="border-t border-border">
              {row.map((cell, index) => {
                const format = formats[index]
                const shown =
                  cell === null
                    ? ''
                    : typeof cell === 'number' && format
                      ? format(cell)
                      : String(cell)
                return (
                  <Td
                    key={table.columns[index].key}
                    numeric={table.columns[index].kind === 'number'}
                  >
                    {shown}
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

/** The stored rows in the order they were read, each with the place it holds. */
function numbered(rows: DataTable['rows']): { id: string; row: DataTable['rows'][number] }[] {
  return rows.map((row, place) => ({ id: `row-${place}`, row }))
}
