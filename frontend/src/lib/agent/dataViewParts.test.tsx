import { library, ThemeProvider } from '@openuidev/dashboard-library'
import { Renderer } from '@openuidev/react-lang'
import { render, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { type DataChart, readDataView } from './dataView'
import { cardHead, chartMarkup, invalidMarkup, tableMarkup } from './dataViewParts'

function draw(markup: string) {
  const errors: unknown[] = []
  const drawn = render(
    <ThemeProvider mode="light">
      <Renderer response={markup} library={library} onError={(found) => errors.push(...found)} />
    </ThemeProvider>
  )
  return { ...drawn, errors }
}

const RANKED: DataChart = {
  view: 'rank_bars',
  labels: ['A', 'B'],
  values: [3, 1.5],
  valueLabel: 'P&L',
  format: 'money',
}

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

const HEAD = { title: 'Funds', subtitle: 'Headline' }

describe('a data view is drawn in the library Card, Stat, KeyValues and Table', () => {
  it('titles and subtitles the Card, so the library draws its head', () => {
    const markup = chartMarkup(RANKED, false, {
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
    const markup = chartMarkup(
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
    const markup = chartMarkup(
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
    const markup = chartMarkup(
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

  it('names a view over time by its span', () => {
    const view = readDataView({
      view: 'lines',
      chart: {
        labels: ['2026-12-01', '2026-12-02', '2026-12-03'],
        series: [{ name: 'SBIN', values: [1, 2, 3] }],
        format: 'number',
      },
      table: TABLE,
    })
    if (!view) throw new Error('unread')

    expect(cardHead(view, 'SBIN')).toEqual({
      title: 'SBIN',
      subtitle: 'Over time · 2026-12-01 to 2026-12-03',
    })
  })

  it("draws a Card the library cannot fill in its own couldn't be drawn state", () => {
    const { container, errors } = draw(invalidMarkup({ title: 'P&L' }))

    expect(errors).toEqual([])
    expect(container.textContent).toContain('This card couldn’t be drawn')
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
