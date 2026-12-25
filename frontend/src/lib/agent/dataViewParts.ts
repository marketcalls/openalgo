/**
 * A data view as the dashboard library's own parts: every view in a titled
 * Card, a headline as a Stat, a reading in its range as a Stat over a low and
 * high, a comparison and the stored rows as the sortable, paged Table.
 */

import {
  Call,
  type CardHead,
  type Cell,
  type ChosenView,
  type Compare,
  type DataChart,
  type DataTable,
  dashboardMarkup,
  type Hero,
  type Lang,
  libraryFormat,
  type Meter,
  write,
} from './dataView'

/** What each view is called under its title. */
const VIEW_NAMES: Record<DataChart['view'], string> = {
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

/** The Card's head: the title, then the kind of view and the period a view over time spans. */
export function cardHead(view: ChosenView, title: string): CardHead {
  const chart = view.chart
  if (!chart) return { title }
  const span =
    chart.view === 'lines' || chart.view === 'stacked_bars' || chart.view === 'small_multiples'
      ? `${chart.labels[0]} to ${chart.labels[chart.labels.length - 1]}`
      : null
  return { title, subtitle: [VIEW_NAMES[chart.view], span].filter(Boolean).join(' · ') }
}

function card(head: CardHead, content: Lang[]): Call {
  return new Call('Card', [head.title, content, 'full', ...(head.subtitle ? [head.subtitle] : [])])
}

function page(cards: Call[]): string {
  const rows = cards.map((one) => new Call('Row', [[one]]))
  return `root = ${write(new Call('Dashboard', [[new Call('Section', ['', rows])]]))}`
}

/** The library's empty Card, which it draws in its "couldn't be drawn" state. */
export function invalidMarkup(head: CardHead): string {
  return page([card(head, [])])
}

function figuresMarkup(chart: Meter | Compare | Hero, head: CardHead): string {
  const shown =
    chart.view === 'compare' ? null : libraryFormat(chart.format, false, chart.currency ?? null)
  switch (chart.view) {
    case 'hero':
      return page([
        card(head, [new Call('Stat', [chart.value, shown, null, null, chart.valueLabel])]),
      ])
    case 'meter':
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
                    libraryFormat(metric.format, false, metric.currency ?? null),
                  ])
              ),
            ],
          ]),
        ]),
      ])
  }
}

/** The chart side of a view: the library's chart, or its figures for a meter, compare or headline. */
export function chartMarkup(chart: DataChart, segmented: boolean, head: CardHead): string {
  return chart.view === 'hero' || chart.view === 'meter' || chart.view === 'compare'
    ? figuresMarkup(chart, head)
    : (dashboardMarkup(chart, segmented, head) ?? invalidMarkup(head))
}

function cellText(value: Cell): string | number | null {
  return typeof value === 'boolean' ? String(value) : value
}

/**
 * The stored rows as the library's Table, a Card per result when results have
 * columns of their own. The Table writes each column at one precision; times
 * stay the text they were stored as, on the Indian clock.
 */
export function tableMarkup(table: DataTable, head: CardHead): string {
  const tables = table.parts.length > 0 ? table.parts : [table]
  return page(
    tables.map((part, index) =>
      card(tables.length > 1 ? { title: part.name ?? `Result ${index + 1}` } : head, [
        new Call('Table', [
          part.columns.map((column, at) => {
            const values = part.rows.map((row) => row[at] ?? null)
            return column.kind === 'number'
              ? new Call('Column', [
                  column.label,
                  values.map((value) => (typeof value === 'number' ? value : null)),
                  'number',
                  libraryFormat(column.format, false, column.currency ?? null),
                ])
              : new Call('Column', [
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
