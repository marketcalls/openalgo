/**
 * Reading a `data_view` frame, and writing its chart for the dashboard library.
 *
 * `show_data` chose the view on the server from a stored tool result, so the
 * spec carries the figures as they were stored: this module only checks that
 * each part is the shape its view needs, formats the table side, and writes
 * the chart as OpenUI Lang for `@openuidev/dashboard-library`. Every string is
 * written with `JSON.stringify`, the escaping the language's lexer reads, so a
 * label from a connector's answer stays a string.
 */

import { asRecord, asText } from '@/components/agent/viz/spec'
import { formatIndian } from '@/lib/trading/format'

export const DATA_VIEW_VIZ = 'data_view'

export type FigureFormat = 'number' | 'count' | 'money' | 'percent'
export type Cell = string | number | boolean | null

export interface DataColumn {
  key: string
  label: string
  kind: 'text' | 'number' | 'time'
  format: FigureFormat
}

export interface DataTable {
  columns: DataColumn[]
  rows: Cell[][]
  /** Rows the result held that the view does not carry. */
  dropped: number
  /** What the read itself left out, in words, when its answer says it left rows out. */
  cut: string | null
  /** The columns past the reader's cap that are not shown, in words. */
  hidden: string | null
  /** The result a part's rows came from, for one of several results' own tables. */
  name: string | null
  /** One table per source, when the sources do not share their columns. */
  parts: DataTable[]
}

interface Labelled {
  labels: string[]
  format: FigureFormat
}

export interface Bars extends Labelled {
  view: 'rank_bars' | 'diverging_bars'
  values: number[]
  valueLabel: string
}

export interface Donut extends Labelled {
  view: 'donut'
  values: number[]
  total: number
  valueLabel: string
}

export interface Series {
  name: string
  values: (number | null)[]
}

export interface Stacked extends Labelled {
  view: 'stacked_bars'
  series: Series[]
}

export interface Lines extends Labelled {
  view: 'lines'
  series: Series[]
  /** Several instruments' lines, each indexed to 100 at the first shared time. */
  rebased: boolean
  /** The time the lines are indexed to 100 at, when they are. */
  indexedAt: string | null
}

export interface Dumbbell extends Labelled {
  view: 'dumbbell'
  before: number[]
  after: number[]
  beforeLabel: string
  afterLabel: string
}

export interface Meter {
  view: 'meter'
  value: number
  low: number
  high: number
  valueLabel: string
  lowLabel: string
  highLabel: string
  format: FigureFormat
}

export interface Compare {
  view: 'compare'
  labels: string[]
  metrics: { key: string; label: string; format: FigureFormat; values: (number | null)[] }[]
}

export interface Hero {
  view: 'hero'
  value: number
  valueLabel: string
  format: FigureFormat
}

export type DataChart = Bars | Donut | Stacked | Lines | Dumbbell | Meter | Compare | Hero

export interface DataSource {
  label: string
  tool: string
  name: string
}

export interface ChosenView {
  /** The view drawn: a chart's, or `table`. */
  view: string
  /** The shape the model asked for. */
  asked: string
  /** Why the result is a table instead, when it is one. */
  reason: string | null
  chart: DataChart | null
  table: DataTable
  sources: DataSource[]
}

const FORMATS: readonly FigureFormat[] = ['number', 'count', 'money', 'percent']
const KINDS: readonly DataColumn['kind'][] = ['text', 'number', 'time']

function format(value: unknown): FigureFormat {
  return FORMATS.includes(value as FigureFormat) ? (value as FigureFormat) : 'number'
}

function strings(value: unknown): string[] | null {
  if (!Array.isArray(value)) return null
  return value.every((item) => typeof item === 'string') ? (value as string[]) : null
}

function numbers(value: unknown, length?: number): number[] | null {
  if (!Array.isArray(value)) return null
  if (length !== undefined && value.length !== length) return null
  return value.every((item) => typeof item === 'number' && Number.isFinite(item))
    ? (value as number[])
    : null
}

function gappy(value: unknown, length: number): (number | null)[] | null {
  if (!Array.isArray(value) || value.length !== length) return null
  return value.every((item) => item === null || (typeof item === 'number' && Number.isFinite(item)))
    ? (value as (number | null)[])
    : null
}

function finite(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

function text(value: unknown, fallback = ''): string {
  return asText(value) ?? fallback
}

function series(value: unknown, length: number): Series[] | null {
  if (!Array.isArray(value) || value.length === 0) return null
  const read: Series[] = []
  for (const item of value) {
    const record = asRecord(item)
    const values = gappy(record?.values, length)
    if (!record || !values) return null
    read.push({ name: text(record.name, 'Series'), values })
  }
  return read
}

function readChart(view: string, value: unknown): DataChart | null {
  const chart = asRecord(value)
  if (!chart) return null
  const labels = strings(chart.labels)
  const shown = format(chart.format)
  switch (view) {
    case 'rank_bars':
    case 'diverging_bars': {
      const values = labels && numbers(chart.values, labels.length)
      if (!labels || !values || labels.length === 0) return null
      return { view, labels, values, valueLabel: text(chart.value_label), format: shown }
    }
    case 'donut': {
      const values = labels && numbers(chart.values, labels.length)
      const total = finite(chart.total)
      if (!labels || !values || total === null || labels.length === 0) return null
      return { view, labels, values, total, valueLabel: text(chart.value_label), format: shown }
    }
    case 'stacked_bars':
    case 'lines': {
      const lines = labels && series(chart.series, labels.length)
      if (!labels || !lines || labels.length < 2) return null
      if (view === 'stacked_bars') return { view, labels, series: lines, format: shown }
      const rebased = chart.rebased === true
      const indexedAt = rebased ? asText(chart.indexed_at) : null
      return { view, labels, series: lines, rebased, indexedAt, format: shown }
    }
    case 'dumbbell': {
      const before = labels && numbers(chart.before, labels.length)
      const after = labels && numbers(chart.after, labels.length)
      if (!labels || !before || !after || labels.length === 0) return null
      return {
        view,
        labels,
        before,
        after,
        beforeLabel: text(chart.before_label, 'Before'),
        afterLabel: text(chart.after_label, 'After'),
        format: shown,
      }
    }
    case 'meter': {
      const [reading, low, high] = [finite(chart.value), finite(chart.low), finite(chart.high)]
      if (reading === null || low === null || high === null || !(low <= reading && reading <= high))
        return null
      return {
        view,
        value: reading,
        low,
        high,
        valueLabel: text(chart.value_label, 'Value'),
        lowLabel: text(chart.low_label, 'Low'),
        highLabel: text(chart.high_label, 'High'),
        format: shown,
      }
    }
    case 'compare': {
      if (!labels || labels.length < 2 || !Array.isArray(chart.metrics)) return null
      const metrics: Compare['metrics'] = []
      for (const item of chart.metrics) {
        const metric = asRecord(item)
        const values = gappy(metric?.values, labels.length)
        if (!metric || !values) return null
        metrics.push({
          key: text(metric.key),
          label: text(metric.label, text(metric.key)),
          format: format(metric.format),
          values,
        })
      }
      return metrics.length > 0 ? { view, labels, metrics } : null
    }
    case 'hero': {
      const reading = finite(chart.value)
      if (reading === null) return null
      return { view, value: reading, valueLabel: text(chart.value_label), format: shown }
    }
    default:
      return null
  }
}

function cell(value: unknown): Cell {
  if (value === null || typeof value === 'string' || typeof value === 'boolean') return value
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

function readTable(value: unknown, depth = 0): DataTable | null {
  const table = asRecord(value)
  if (!table || !Array.isArray(table.columns) || !Array.isArray(table.rows)) return null
  const columns: DataColumn[] = []
  for (const item of table.columns) {
    const column = asRecord(item)
    const key = asText(column?.key)
    if (!column || key === null) return null
    const kind = KINDS.includes(column.kind as DataColumn['kind'])
      ? (column.kind as DataColumn['kind'])
      : 'text'
    columns.push({ key, label: text(column.label, key), kind, format: format(column.format) })
  }
  const rows: Cell[][] = []
  for (const row of table.rows) {
    if (!Array.isArray(row) || row.length !== columns.length) return null
    rows.push(row.map(cell))
  }
  const parts =
    depth === 0 && Array.isArray(table.parts)
      ? table.parts.map((part) => readTable(part, 1)).filter((part) => part !== null)
      : []
  const dropped = finite(table.dropped)
  return {
    columns,
    rows,
    dropped: dropped !== null && dropped > 0 ? dropped : 0,
    cut: asText(table.cut),
    hidden: asText(table.hidden),
    name: asText(table.name),
    parts,
  }
}

/**
 * The frame's spec as a view, or `null` when its table cannot be read.
 *
 * A chart that cannot be read leaves the view as its table, which every frame
 * carries, so a damaged chart part still shows the stored rows.
 */
export function readDataView(spec: unknown): ChosenView | null {
  const record = asRecord(spec)
  const table = readTable(record?.table)
  if (!record || !table) return null
  const asked = text(record.view, 'table')
  const chart = asked === 'table' ? null : readChart(asked, record.chart)
  const sources = Array.isArray(record.sources)
    ? record.sources
        .map(asRecord)
        .filter((source) => source !== null)
        .map((source) => ({
          label: text(source.label),
          tool: text(source.tool),
          name: text(source.name),
        }))
    : []
  return {
    view: chart ? asked : 'table',
    asked: text(record.asked, asked),
    reason: asText(record.reason),
    chart,
    table,
    sources,
  }
}

const MAX_DECIMALS = 4

function decimalsOf(value: number): number {
  const written = String(value)
  if (written.includes('e')) return MAX_DECIMALS
  const point = written.indexOf('.')
  return point < 0 ? 0 : Math.min(written.length - point - 1, MAX_DECIMALS)
}

/**
 * How every figure of one column is written: Indian grouping, and one count of
 * decimals for the whole column, the most any of its stored values has (two
 * for a percentage, none for a count of whole things).
 */
export function columnFormatter(
  column: Pick<DataColumn, 'format'>,
  values: readonly Cell[]
): (value: number) => string {
  const figures = values.filter((value): value is number => typeof value === 'number')
  const most = figures.reduce((count, value) => Math.max(count, decimalsOf(value)), 0)
  const decimals =
    column.format === 'percent'
      ? 2
      : column.format === 'money'
        ? Math.max(2, most)
        : column.format === 'count' && most === 0
          ? 0
          : most
  const suffix = column.format === 'percent' ? '%' : ''
  return (value) => `${formatIndian(value, decimals)}${suffix}`
}

/** One figure, written with the decimals it was stored with. */
export function figureText(value: number, shown: FigureFormat): string {
  return columnFormatter({ format: shown }, [value])(value)
}

type Lang = string | number | boolean | null | Lang[] | { [key: string]: Lang } | Call

class Call {
  readonly name: string
  readonly args: Lang[]

  constructor(name: string, args: Lang[]) {
    this.name = name
    this.args = args
  }
}

function plainNumber(value: number): string {
  const written = String(value)
  if (!written.includes('e')) return written
  return value.toLocaleString('en-US', { useGrouping: false, maximumFractionDigits: 20 })
}

function write(value: Lang): string {
  if (value instanceof Call) return `${value.name}(${value.args.map(write).join(', ')})`
  if (value === null) return 'null'
  if (typeof value === 'boolean') return String(value)
  if (typeof value === 'number') return Number.isFinite(value) ? plainNumber(value) : 'null'
  if (typeof value === 'string') return JSON.stringify(value)
  if (Array.isArray(value)) return `[${value.map(write).join(', ')}]`
  return `{${Object.entries(value)
    .map(([key, item]) => `${JSON.stringify(key)}: ${write(item)}`)
    .join(', ')}}`
}

/** The library's format for one of ours: Indian digits come from the build's locale switch. */
function libraryFormat(shown: FigureFormat, rebased = false): Lang {
  if (rebased) return { type: 'number', decimals: 1 }
  switch (shown) {
    case 'percent':
      return { type: 'percent', decimals: 2 }
    case 'count':
      return { type: 'number', decimals: 0 }
    default:
      return { type: 'number', decimals: 2 }
  }
}

/** The two words a diverging bar's sides are named by. */
export const DIVERGING_SIDES = ['Up', 'Down'] as const

/** The library Card's head: what is plotted, and its period or kind. */
export interface CardHead {
  title: string
  subtitle?: string
}

const NO_HEAD: CardHead = { title: '' }

/**
 * The OpenUI Lang the dashboard library draws `chart` from.
 *
 * The chart sits in a one-card dashboard: the library's styles are mounted by
 * its `Dashboard` root, so a chart drawn without it is unstyled.
 *
 * @param chart - The view's chart.
 * @param segmented - For parts of a whole: the segmented bar instead of the donut.
 * @param head - The Card's title and subtitle.
 */
export function dashboardMarkup(
  chart: DataChart,
  segmented = false,
  head: CardHead = NO_HEAD
): string {
  let root: Call
  switch (chart.view) {
    case 'rank_bars':
      root = new Call('Leaderboard', [chart.labels, chart.values, libraryFormat(chart.format)])
      break
    case 'diverging_bars':
      root = new Call('Bars', [
        chart.labels,
        [new Call('Series', [chart.valueLabel || 'Change', chart.values])],
        libraryFormat(chart.format),
        'horizontal',
        false,
        'up',
        [],
        [...DIVERGING_SIDES],
      ])
      break
    case 'donut':
      root = new Call(segmented ? 'SegmentedBar' : 'Donut', [
        chart.labels,
        chart.values,
        libraryFormat(chart.format),
      ])
      break
    case 'stacked_bars':
    case 'lines':
      root = new Call('TimeSeries', [
        chart.labels,
        chart.series.map((line) => new Call('Series', [line.name, line.values])),
        chart.view === 'lines' ? 'line' : 'bar',
        libraryFormat(chart.format, chart.view === 'lines' && chart.rebased),
        chart.view === 'stacked_bars',
      ])
      break
    case 'dumbbell':
      root = new Call('Dumbbell', [
        chart.labels,
        chart.before,
        chart.after,
        libraryFormat(chart.format),
        chart.beforeLabel,
        chart.afterLabel,
        'neutral',
      ])
      break
    default:
      return figuresMarkup(chart, head)
  }
  return page([card(head, [root])])
}

function card(head: CardHead, content: Lang[]): Call {
  return new Call('Card', [head.title, content, 'full', ...(head.subtitle ? [head.subtitle] : [])])
}

function page(cards: Call[]): string {
  const rows = cards.map((one) => new Call('Row', [[one]]))
  return `root = ${write(new Call('Dashboard', [[new Call('Section', ['', rows])]]))}`
}

/** A headline as a Stat, a reading in its range as a Stat over its low and high, a comparison as a Table. */
function figuresMarkup(chart: Meter | Compare | Hero, head: CardHead): string {
  switch (chart.view) {
    case 'hero':
      return page([
        card(head, [
          new Call('Stat', [
            chart.value,
            libraryFormat(chart.format),
            null,
            null,
            chart.valueLabel,
          ]),
        ]),
      ])
    case 'meter': {
      const shown = libraryFormat(chart.format)
      return page([
        card(head, [
          new Call('Stat', [chart.value, shown, null, null, chart.valueLabel]),
          new Call('KeyValues', [
            [
              new Call('KeyValue', [chart.lowLabel, chart.low, shown]),
              new Call('KeyValue', [chart.highLabel, chart.high, shown]),
            ],
          ]),
        ]),
      ])
    }
    case 'compare':
      return page([
        card(head, [
          new Call('Table', [
            [
              new Call('Column', ['Instrument', chart.labels, 'primary']),
              ...chart.metrics.map(
                (metric) =>
                  new Call('Column', [
                    metric.label,
                    metric.values,
                    'number',
                    libraryFormat(metric.format),
                  ])
              ),
            ],
          ]),
        ]),
      ])
  }
}

function cellText(value: Cell): Lang {
  if (value === null || typeof value === 'number' || typeof value === 'string') return value
  return String(value)
}

/**
 * The stored rows as the library's sortable, paged Table, a Card per result
 * when results have columns of their own. Times stay the text they were stored
 * as, on the Indian clock.
 */
export function tableMarkup(table: DataTable, head: CardHead = NO_HEAD): string {
  const tables = table.parts.length > 0 ? table.parts : [table]
  return page(
    tables.map((part, index) =>
      card(tables.length > 1 ? { title: part.name ?? `Result ${index + 1}` } : head, [
        new Call('Table', [
          part.columns.map((column, at) => {
            const values = part.rows.map((row) => row[at] ?? null)
            if (column.kind === 'number') {
              return new Call('Column', [
                column.label,
                values.map((value) => (typeof value === 'number' ? value : null)),
                'number',
                libraryFormat(column.format),
              ])
            }
            return new Call('Column', [
              column.label,
              values.map(cellText),
              at === 0 ? 'primary' : 'text',
            ])
          }),
        ]),
      ])
    )
  )
}
