import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import path from 'node:path'
import { library, ThemeProvider } from '@openuidev/dashboard-library'
import { Renderer } from '@openuidev/react-lang'
import { render, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import {
  DASHBOARD_FORMAT_MODULE,
  INDIAN_NUMBERS,
  indianNumbers,
  US_NUMBERS,
} from '../../../vite/dashboardNumbers'
import {
  columnFormatter,
  type DataChart,
  dashboardMarkup,
  readDataView,
  tableMarkup,
} from './dataView'

const FORMAT_FILE = path.join(
  path.dirname(createRequire(import.meta.url).resolve('@openuidev/dashboard-library')),
  'shared',
  'format.mjs'
)

describe('the dashboard library writes Indian figures', () => {
  it('finds exactly one number locale in the installed format module', () => {
    const code = readFileSync(FORMAT_FILE, 'utf-8')
    expect(DASHBOARD_FORMAT_MODULE.test(FORMAT_FILE)).toBe(true)

    const changed = indianNumbers(code, FORMAT_FILE)

    expect(changed?.split(INDIAN_NUMBERS)).toHaveLength(2)
    expect(changed).not.toContain(US_NUMBERS)
  })

  it.each([
    ['none', 'const f = new Intl.NumberFormat(locale, options)'],
    ['two', `${US_NUMBERS}, a); ${US_NUMBERS}, b)`],
  ])('refuses a format module with %s', (_count, code) => {
    expect(() => indianNumbers(code, FORMAT_FILE)).toThrow(/not 1/)
  })

  it('leaves every other module alone', () => {
    expect(indianNumbers(`${US_NUMBERS})`, '/x/node_modules/other/format.mjs')).toBeNull()
  })

  it('draws lakh and crore in the test run as in the build', () => {
    const { container } = draw(
      dashboardMarkup({
        view: 'rank_bars',
        labels: ['SBIN', 'TCS'],
        values: [12345678.5, 800.25],
        valueLabel: 'Value',
        format: 'number',
      })
    )

    expect(container.textContent).toContain('1,23,45,678.50')
  })
})

function draw(markup: string) {
  const errors: unknown[] = []
  const drawn = render(
    <ThemeProvider mode="light">
      <Renderer response={markup} library={library} onError={(found) => errors.push(...found)} />
    </ThemeProvider>
  )
  return { ...drawn, errors }
}

const CHARTS: DataChart[] = [
  { view: 'rank_bars', labels: ['A', 'B'], values: [3, 1.5], valueLabel: 'P&L', format: 'money' },
  {
    view: 'diverging_bars',
    labels: ['A', 'B "quoted"'],
    values: [2.5, -1.25],
    valueLabel: 'Change',
    format: 'percent',
  },
  {
    view: 'donut',
    labels: ['Cash', 'Other'],
    values: [60, 40],
    total: 100,
    valueLabel: 'Funds',
    format: 'money',
  },
  {
    view: 'stacked_bars',
    labels: ['Jan', 'Feb'],
    series: [
      { name: 'Equity', values: [1, 2] },
      { name: 'F&O', values: [3, null] },
    ],
    format: 'number',
  },
  {
    view: 'lines',
    labels: ['Jan', 'Feb'],
    series: [
      { name: 'SBIN', values: [100, 105.5] },
      { name: 'TCS', values: [100, 1e-7] },
    ],
    rebased: true,
    indexedAt: 'Jan',
    format: 'number',
  },
  {
    view: 'dumbbell',
    labels: ['A'],
    before: [1],
    after: [3],
    beforeLabel: 'Open',
    afterLabel: 'Close',
    format: 'number',
  },
]

describe('every library view draws without an error', () => {
  it.each(CHARTS.map((chart) => [chart.view, chart] as const))('%s', (_view, chart) => {
    for (const segmented of [false, true]) {
      const markup = dashboardMarkup(chart, segmented)
      expect(markup).toMatch(/^root = Dashboard\(/)
      expect(markup).not.toMatch(/\de-\d/)

      const { errors, unmount } = draw(markup)

      expect(errors).toEqual([])
      unmount()
    }
  })

  it('writes a label as a string, whatever it holds', () => {
    const markup = dashboardMarkup({
      view: 'rank_bars',
      labels: ['") , Stat(1) //', 'B\nC'],
      values: [1, 2],
      valueLabel: '',
      format: 'number',
    })
    const { errors, container } = draw(markup)

    expect(errors).toEqual([])
    expect(container.textContent).toContain('") , Stat(1) //')
  })
})

const HEAD = { title: 'Funds', subtitle: 'Headline' }

describe('a data view is drawn in the library Card, Stat, KeyValues and Table', () => {
  it('titles and subtitles the Card, so the library draws its head', () => {
    const markup = dashboardMarkup(CHARTS[0], false, {
      title: 'P&L by position',
      subtitle: 'Ranking',
    })
    const { container, errors } = draw(markup)

    expect(errors).toEqual([])
    expect(markup).toContain('Card("P&L by position", [Leaderboard(')
    expect(markup).toContain('"full", "Ranking")')
    expect(container.querySelector('.openui-dashboard-card-title')?.textContent).toBe(
      'P&L by position'
    )
    expect(container.querySelector('.openui-dashboard-card-subtitle')?.textContent).toBe('Ranking')
  })

  it('draws a headline as a Stat', () => {
    const markup = dashboardMarkup(
      { view: 'hero', value: 250000, valueLabel: 'Available cash', format: 'money' },
      false,
      HEAD
    )
    const { container, errors } = draw(markup)

    expect(errors).toEqual([])
    expect(markup).toContain('[Stat(250000, ')
    expect(container.querySelector('.openui-dashboard-stat')).not.toBeNull()
    expect(container.textContent).toContain('2,50,000')
    expect(container.textContent).toMatch(/available cash/i)
  })

  it('draws a reading in its range as a Stat over its low and high', () => {
    const markup = dashboardMarkup(
      {
        view: 'meter',
        value: 812.5,
        low: 790,
        high: 830.25,
        valueLabel: 'LTP',
        lowLabel: 'Day low',
        highLabel: 'Day high',
        format: 'number',
      },
      false,
      HEAD
    )
    const { container, errors } = draw(markup)

    expect(errors).toEqual([])
    expect(markup).toMatch(/\[Stat\(812\.5, .*\), KeyValues\(\[KeyValue\("Day low", 790, /)
    for (const text of ['812.5', 'Day low', '790', 'Day high', '830.25']) {
      expect(container.textContent).toContain(text)
    }
  })

  it('draws a comparison as a Table with a Column per measure', () => {
    const markup = dashboardMarkup(
      {
        view: 'compare',
        labels: ['SBIN', 'HDFCBANK'],
        metrics: [
          { key: 'ltp', label: 'LTP', format: 'number', values: [812.5, 1650] },
          { key: 'chg', label: 'Change %', format: 'percent', values: [1.2, null] },
        ],
      },
      false,
      HEAD
    )
    const { container, errors } = draw(markup)

    expect(errors).toEqual([])
    expect(markup).toContain(
      'Table([Column("Instrument", ["SBIN", "HDFCBANK"], "primary"), Column("LTP", [812.5, 1650], "number", '
    )
    expect(within(container).getByRole('table')).toBeInTheDocument()
    expect(container.textContent).toContain('1,650.0')
  })

  it('draws the stored rows as the library Table, a Column per field, one precision each', () => {
    const table = readDataView({ view: 'table', table: TABLE })?.table
    if (!table) throw new Error('unread')
    const markup = tableMarkup(table, { title: 'Positions' })
    const { container, errors } = draw(markup)

    expect(errors).toEqual([])
    expect(markup).toContain(
      'Table([Column("Symbol", ["SBIN", "TCS"], "primary"), Column("P&L", [1250.5, -300], "number", '
    )
    const grid = within(container).getByRole('table')
    expect(within(grid).getByText('1,250.5')).toBeInTheDocument()
    expect(within(grid).getByText('-300.0')).toBeInTheDocument()
  })
})

const TABLE = {
  columns: [
    { key: 'symbol', label: 'Symbol', kind: 'text', format: 'number' },
    { key: 'pnl', label: 'P&L', kind: 'number', format: 'money' },
  ],
  rows: [
    ['SBIN', 1250.5],
    ['TCS', -300],
  ],
  dropped: 0,
}

describe('reading a data view frame', () => {
  it('reads a chart and its table', () => {
    const view = readDataView({
      view: 'rank_bars',
      asked: 'auto',
      reason: null,
      chart: {
        labels: ['SBIN', 'TCS'],
        values: [1250.5, -300],
        value_label: 'P&L',
        format: 'money',
      },
      table: TABLE,
      sources: [{ label: 'r1-kqd', tool: 'get_positions', name: 'positions' }],
    })

    expect(view?.view).toBe('rank_bars')
    expect(view?.chart).toMatchObject({ labels: ['SBIN', 'TCS'], values: [1250.5, -300] })
    expect(view?.sources[0].label).toBe('r1-kqd')
  })

  it.each([
    ['a value that is text', { labels: ['A'], values: ['1'] }],
    ['fewer values than labels', { labels: ['A', 'B'], values: [1] }],
    ['a value that is not finite', { labels: ['A'], values: [Number.NaN] }],
    ['no chart', null],
  ])('shows the table for a chart with %s', (_why, chart) => {
    const view = readDataView({ view: 'rank_bars', chart, table: TABLE })

    expect(view?.view).toBe('table')
    expect(view?.chart).toBeNull()
    expect(view?.table.rows).toHaveLength(2)
  })

  it('refuses a frame whose table it cannot read', () => {
    expect(
      readDataView({ view: 'table', table: { columns: [{ key: 'a' }], rows: [[1, 2]] } })
    ).toBeNull()
    expect(readDataView('nothing')).toBeNull()
  })

  it('keeps a meter whose value lies inside its range only', () => {
    const chart = { value: 5, low: 1, high: 10 }
    expect(readDataView({ view: 'meter', chart, table: TABLE })?.view).toBe('meter')
    expect(
      readDataView({ view: 'meter', chart: { ...chart, value: 11 }, table: TABLE })?.view
    ).toBe('table')
  })
})

describe('figures in a column', () => {
  it('groups in lakh and crore with the decimals the column was stored with', () => {
    const format = columnFormatter({ format: 'number' }, [12345678.5, 2.25])

    expect(format(12345678.5)).toBe('1,23,45,678.50')
    expect(format(2.25)).toBe('2.25')
  })

  it('writes money with two decimals and a percentage with its sign', () => {
    expect(columnFormatter({ format: 'money' }, [1250])(1250)).toBe('1,250.00')
    expect(columnFormatter({ format: 'percent' }, [1.5])(1.5)).toBe('1.50%')
  })
})
