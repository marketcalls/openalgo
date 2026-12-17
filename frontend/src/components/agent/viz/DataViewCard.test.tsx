import { fireEvent, render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { DataViewCard } from './DataViewCard'
import { VizBlock } from './VizBlock'

const TABLE = {
  columns: [
    { key: 'symbol', label: 'Symbol', kind: 'text', format: 'number' },
    { key: 'pnl', label: 'P&L', kind: 'number', format: 'money' },
  ],
  rows: [
    ['SBIN', 1234567.5],
    ['TCS', -300],
  ],
  dropped: 0,
}

const RANKED = {
  view: 'rank_bars',
  shape: 'ranking',
  asked: 'auto',
  reason: null,
  chart: {
    labels: ['SBIN', 'TCS'],
    values: [1234567.5, -300],
    value_label: 'P&L',
    format: 'money',
  },
  table: TABLE,
  sources: [{ label: 'r1-kqd', tool: 'get_positions', name: 'positions' }],
}

describe('a data view', () => {
  it('opens on its chart and offers the stored rows as a table', () => {
    render(<DataViewCard spec={RANKED} title="P&L by position" source="Data: r1-kqd" />)

    expect(screen.getByRole('button', { name: 'Chart' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.queryByRole('table')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: 'Table' }))

    const table = screen.getByRole('table', { name: 'The rows the tool read' })
    expect(within(table).getByRole('columnheader', { name: 'P&L' })).toBeInTheDocument()
    expect(within(table).getByText('12,34,567.50')).toBeInTheDocument()
    expect(within(table).getByText('-300.00')).toBeInTheDocument()
  })

  it("shows the chooser's notes under its chart", () => {
    const note = 'The 2 lowest by P&L, highest first: the arrow turns them lowest first.'
    render(
      <DataViewCard
        spec={{ ...RANKED, chart: { ...RANKED.chart, notes: [note] } }}
        title="Lowest P&L"
      />
    )

    expect(screen.getByText(note)).toBeInTheDocument()
  })

  it('names plain bars and small multiples on their chip', () => {
    const bars = {
      ...RANKED,
      view: 'bars',
      shape: 'values',
      chart: { ...RANKED.chart, values: [3, 1] },
    }
    render(<DataViewCard spec={bars} title="PE by sector" />)

    expect(screen.getByText('Values')).toBeInTheDocument()
  })

  it('goes back to its chart from the table', () => {
    render(<DataViewCard spec={RANKED} title="P&L by position" />)

    fireEvent.click(screen.getByRole('button', { name: 'Table' }))
    expect(screen.getByRole('button', { name: 'Table' })).toHaveAttribute('aria-pressed', 'true')
    fireEvent.click(screen.getByRole('button', { name: 'Chart' }))

    expect(screen.getByRole('button', { name: 'Chart' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByRole('button', { name: 'Table' })).toHaveAttribute('aria-pressed', 'false')
    expect(screen.queryByRole('table')).toBeNull()
  })

  it('lets a before and after scroll sideways rather than squeeze its track', () => {
    const lows = {
      ...RANKED,
      view: 'dumbbell',
      shape: 'range',
      chart: {
        labels: ['TCS', 'INFY'],
        before: [3311, 1351.65],
        after: [4590.1, 2006.45],
        before_label: 'Low 52 week',
        after_label: 'High 52 week',
        format: 'number',
      },
    }
    const { container, rerender } = render(<DataViewCard spec={lows} title="52-week range" />)

    expect(container.querySelector('[data-dumbbell-scroll]')).not.toBeNull()

    rerender(<DataViewCard spec={RANKED} title="P&L by position" />)

    expect(container.querySelector('[data-dumbbell-scroll]')).toBeNull()
  })

  it('says lines of several instruments are indexed to 100, and from when', () => {
    const lines = {
      ...RANKED,
      view: 'lines',
      shape: 'series',
      chart: {
        labels: ['2026-01-01', '2026-01-02'],
        series: [
          { name: 'SBIN', values: [100, 105] },
          { name: 'TCS', values: [100, 95] },
        ],
        rebased: true,
        indexed_at: '2026-01-01',
        format: 'number',
      },
    }

    render(<DataViewCard spec={lines} title="SBIN and TCS" />)

    expect(screen.getByText('Indexed to 100 at 2026-01-01')).toBeInTheDocument()
  })

  it.each([
    [null, ['The read left 172 rows out.']],
    [
      'the read left 172 rows out, so it is not drawn as a ranking',
      ['Shown as a table: the read left 172 rows out, so it is not drawn as a ranking'],
    ],
    [
      'no column names each row',
      ['The read left 172 rows out.', 'Shown as a table: no column names each row'],
    ],
  ])('says once what a cut read left out, beside the reason %s', (reason, notes) => {
    const cut = {
      ...RANKED,
      view: 'table',
      reason,
      chart: null,
      table: { ...TABLE, cut: 'the read left 172 rows out' },
    }

    render(<DataViewCard spec={cut} title="History" />)

    for (const note of notes) expect(screen.getByText(note)).toBeInTheDocument()
    expect(screen.getAllByText(/172 rows out/)).toHaveLength(1)
  })

  it('names the columns a wide result has past the reader', () => {
    const wide = {
      ...RANKED,
      table: { ...TABLE, hidden: '13 more columns are not shown: M47, M48, and 11 more' },
    }

    render(<DataViewCard spec={wide} title="Wide" />)

    expect(
      screen.getByText('13 more columns are not shown: M47, M48, and 11 more.')
    ).toBeInTheDocument()
  })

  it('gives each result of its own its notes, named by that result', () => {
    const parts = {
      ...RANKED,
      view: 'table',
      chart: null,
      table: {
        columns: [{ key: 'source', label: 'Source', kind: 'text', format: 'number' }],
        rows: [['wide'], ['funds']],
        dropped: 0,
        hidden: null,
        cut: null,
        parts: [
          {
            ...TABLE,
            name: 'wide',
            hidden: '10 more columns are not shown: W47, W48',
            cut: 'the read left 3 results out',
          },
          { ...TABLE, name: 'funds', dropped: 2 },
        ],
      },
    }

    render(<DataViewCard spec={parts} title="Wide and narrow" />)

    expect(screen.getByText('wide: 10 more columns are not shown: W47, W48.')).toBeInTheDocument()
    expect(screen.getByText('wide: The read left 3 results out.')).toBeInTheDocument()
    expect(
      screen.getByText('funds: 2 more rows were read than this view holds.')
    ).toBeInTheDocument()
  })

  it('names each result whose rows sit in a table of their own', () => {
    const parts = {
      ...RANKED,
      view: 'table',
      chart: null,
      table: {
        columns: [{ key: 'source', label: 'Source', kind: 'text', format: 'number' }],
        rows: [['SBIN'], ['get_funds']],
        dropped: 0,
        parts: [
          { ...TABLE, name: 'SBIN' },
          {
            name: 'get_funds',
            columns: [{ key: 'cash', label: 'Cash', kind: 'number', format: 'money' }],
            rows: [[245310.75]],
            dropped: 0,
          },
        ],
      },
    }

    render(<DataViewCard spec={parts} title="Quote and funds" />)

    expect(screen.getByRole('table', { name: 'SBIN' })).toBeInTheDocument()
    expect(screen.getByRole('table', { name: 'get_funds' })).toBeInTheDocument()
  })

  it('offers parts of a whole as one bar on the chart side only', () => {
    const parts = {
      ...RANKED,
      view: 'donut',
      chart: {
        labels: ['Promoters', 'FII', 'Public'],
        values: [50.5, 30, 19.5],
        total: 100,
        value_label: 'Holding',
        format: 'percent',
      },
    }
    render(<DataViewCard spec={parts} title="Who holds RELIANCE" />)

    const oneBar = screen.getByRole('button', { name: 'One bar' })
    expect(oneBar).toHaveAttribute('aria-pressed', 'false')
    fireEvent.click(oneBar)
    expect(screen.getByRole('button', { name: 'One bar' })).toHaveAttribute('aria-pressed', 'true')

    fireEvent.click(screen.getByRole('button', { name: 'Table' }))

    expect(screen.queryByRole('button', { name: 'One bar' })).toBeNull()
  })

  it.each([
    [
      'meter',
      {
        value: 812.5,
        low: 790,
        high: 830.25,
        value_label: 'LTP',
        low_label: 'Day low',
        high_label: 'Day high',
        format: 'number',
      },
      ['812.5', 'Day low', 'Day high'],
    ],
    [
      'compare',
      {
        labels: ['SBIN', 'HDFCBANK'],
        metrics: [{ key: 'ltp', label: 'LTP', format: 'number', values: [812.5, 1650] }],
      },
      ['SBIN', 'HDFCBANK', '812.5', '1,650.0'],
    ],
  ])('draws a %s itself, with its table one toggle away', (view, chart, shown) => {
    render(<DataViewCard spec={{ ...RANKED, view, chart }} title="View" />)

    for (const text of shown) expect(screen.getAllByText(text).length).toBeGreaterThan(0)
    fireEvent.click(screen.getByRole('button', { name: 'Table' }))

    expect(screen.getByRole('table', { name: 'The rows the tool read' })).toBeInTheDocument()
  })

  it('shows a table, and why, when the result fits no chart', () => {
    render(
      <DataViewCard
        spec={{ ...RANKED, view: 'table', chart: null, reason: 'it holds no figure to rank' }}
        title="Positions"
      />
    )

    expect(screen.queryByRole('button', { name: 'Chart' })).toBeNull()
    expect(screen.getByRole('table')).toBeInTheDocument()
    expect(screen.getByText(/it holds no figure to rank/)).toBeInTheDocument()
  })

  it('draws the headline figure itself', () => {
    render(
      <DataViewCard
        spec={{
          ...RANKED,
          view: 'hero',
          chart: { value: 250000, value_label: 'Available cash', format: 'money' },
        }}
        title="Funds"
      />
    )

    expect(screen.getByText('2,50,000.00')).toBeInTheDocument()
    expect(screen.getByText('Available cash')).toBeInTheDocument()
  })

  it('says so when the frame cannot be read', () => {
    render(<DataViewCard spec={{ view: 'rank_bars' }} title="P&L" />)

    expect(screen.getByText(/could not be drawn/)).toBeInTheDocument()
  })

  it('is drawn by the viz block', () => {
    render(
      <VizBlock
        item={{
          kind: 'data_view',
          spec: { ...RANKED, view: 'table', chart: null },
          title: 'P&L',
          source: '',
          at: 0,
        }}
      />
    )

    expect(screen.getByRole('table')).toBeInTheDocument()
  })
})
