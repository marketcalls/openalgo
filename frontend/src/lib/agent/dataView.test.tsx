import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import path from 'node:path'
import { library, ThemeProvider } from '@openuidev/dashboard-library'
import { Renderer } from '@openuidev/react-lang'
import { render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import {
  DASHBOARD_FORMAT_MODULE,
  INDIAN_NUMBERS,
  indianNumbers,
  US_NUMBERS,
} from '../../../vite/dashboardNumbers'
import { columnFormatter, type DataChart, dashboardMarkup, readDataView } from './dataView'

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
      }) ?? ''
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

      const { errors, unmount } = draw(markup ?? '')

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
    const { errors, container } = draw(markup ?? '')

    expect(errors).toEqual([])
    expect(container.textContent).toContain('") , Stat(1) //')
  })

  it('leaves the views it does not draw to the card', () => {
    expect(dashboardMarkup({ view: 'hero', value: 1, valueLabel: '', format: 'number' })).toBeNull()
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
