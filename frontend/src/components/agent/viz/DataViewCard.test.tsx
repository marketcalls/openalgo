import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { beforeAll, describe, expect, it, vi } from 'vitest'
import * as dataView from '@/lib/agent/dataView'
import * as dataViewParts from '@/lib/agent/dataViewParts'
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
  it('shows the library skeleton while the chart chunk loads', () => {
    render(<DataViewCard spec={RANKED} title="P&L by position" />)

    const skeleton = screen.getByRole('status', { name: 'Loading the chart' })
    expect(skeleton.querySelectorAll('.data-view-skel')).toHaveLength(2)
  })

  describe('once the library has loaded', () => {
    beforeAll(async () => {
      await import('./DashboardChart')
    }, 120_000)

    it('opens on its chart and offers the stored rows in the library Table', async () => {
      const { container } = render(
        <DataViewCard spec={RANKED} title="P&L by position" source="Data: r1-kqd" />
      )

      expect(screen.getByRole('button', { name: 'Chart' })).toHaveAttribute('aria-pressed', 'true')
      await waitFor(() => expect(container.querySelector('.openui-dashboard-card')).not.toBeNull())
      expect(screen.queryByRole('table')).toBeNull()

      fireEvent.click(screen.getByRole('button', { name: 'Table' }))

      const table = await screen.findByRole('table')
      expect(within(table).getByRole('columnheader', { name: /P&L/ })).toBeInTheDocument()
      expect(within(table).getByText('12,34,567.5')).toBeInTheDocument()
      expect(within(table).getByText('-300.0')).toBeInTheDocument()
    })

    it('has exactly one visible title, the library Card head, and a Sources line under it', async () => {
      const { container } = render(
        <DataViewCard spec={RANKED} title="P&L by position" source="Data: r1-kqd" />
      )

      await waitFor(() => expect(container.querySelector('.openui-dashboard-card')).not.toBeNull())
      expect(screen.getAllByText('P&L by position')).toHaveLength(1)
      expect(container.querySelector('.openui-dashboard-card-title')?.textContent).toBe(
        'P&L by position'
      )
      expect(container.querySelector('.openui-dashboard-card-subtitle')?.textContent).toBe(
        'Ranking'
      )
      expect(screen.getByText('Snapshot. Source: Data: r1-kqd')).toBeInTheDocument()
    })

    it('sorts and pages the stored rows through the library Table', async () => {
      const rows = Array.from({ length: 12 }, (_, at) => [
        `S${String(at).padStart(2, '0')}`,
        at * 10,
      ])
      const long = { ...RANKED, view: 'table', chart: null, table: { ...TABLE, rows } }
      render(<DataViewCard spec={long} title="Positions" />)

      const table = await screen.findByRole('table')
      expect(within(table).getAllByRole('row')).toHaveLength(11)
      expect(screen.getByRole('navigation', { name: /^Rows 1.10 of 12$/ })).toBeInTheDocument()

      fireEvent.click(within(table).getByRole('button', { name: /P&L/ }))

      await waitFor(() =>
        expect(within(table).getByRole('columnheader', { name: /P&L/ })).toHaveAttribute(
          'aria-sort',
          'descending'
        )
      )
      expect(within(table).getAllByRole('row')[1]).toHaveTextContent('S11')

      fireEvent.click(screen.getByRole('button', { name: 'Next page' }))

      await waitFor(() => expect(within(table).getAllByRole('row')).toHaveLength(3))
      expect(within(table).getAllByRole('row')[2]).toHaveTextContent('S00')
    })

    it("shows the library's invalid card when it cannot draw the chart, with the rows one toggle away", async () => {
      const broken = vi
        .spyOn(dataView, 'dashboardMarkup')
        .mockReturnValue('root = Dashboard([Section("", [Row([Card("P&L", [Nope(1)], "full")])])])')
      render(<DataViewCard spec={RANKED} title="P&L by position" />)

      expect(await screen.findByText('This card couldn’t be drawn')).toBeInTheDocument()

      fireEvent.click(screen.getByRole('button', { name: 'Table' }))

      expect(await screen.findByRole('table')).toBeInTheDocument()
      broken.mockRestore()
    })

    it('shows the stored rows when the library cannot draw a table-only view', async () => {
      const broken = vi
        .spyOn(dataViewParts, 'tableMarkup')
        .mockReturnValue('root = Dashboard([Section("", [Row([Card("P&L", [Nope(1)], "full")])])])')
      render(<DataViewCard spec={{ ...RANKED, view: 'table', chart: null }} title="Positions" />)

      const rows = await screen.findByRole('table', { name: 'The rows the tool read' })
      expect(within(rows).getByText('12,34,567.50')).toBeInTheDocument()
      expect(
        screen.getByText(/could not be drawn, so the stored rows are shown/)
      ).toBeInTheDocument()
      broken.mockRestore()
    })

    it('goes back to its chart from the table', async () => {
      render(<DataViewCard spec={RANKED} title="P&L by position" />)

      fireEvent.click(screen.getByRole('button', { name: 'Table' }))
      expect(await screen.findByRole('table')).toBeInTheDocument()
      fireEvent.click(screen.getByRole('button', { name: 'Chart' }))

      expect(screen.getByRole('button', { name: 'Chart' })).toHaveAttribute('aria-pressed', 'true')
      expect(screen.getByRole('button', { name: 'Table' })).toHaveAttribute('aria-pressed', 'false')
      await waitFor(() => expect(screen.queryByRole('table')).toBeNull())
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

    it('names each result whose rows sit in a table of their own', async () => {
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

      const { container } = render(<DataViewCard spec={parts} title="Quote and funds" />)

      expect(await screen.findAllByRole('table')).toHaveLength(2)
      expect(
        [...container.querySelectorAll('.openui-dashboard-card-title')].map(
          (head) => head.textContent
        )
      ).toEqual(['SBIN', 'get_funds'])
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
      expect(screen.getByRole('button', { name: 'One bar' })).toHaveAttribute(
        'aria-pressed',
        'true'
      )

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
    ])('draws a %s with the library, with its table one toggle away', async (view, chart, shown) => {
      const { container } = render(<DataViewCard spec={{ ...RANKED, view, chart }} title="View" />)

      await waitFor(() => expect(container.querySelector('.openui-dashboard-card')).not.toBeNull())
      for (const text of shown) expect(container.textContent).toContain(text)
      fireEvent.click(screen.getByRole('button', { name: 'Table' }))

      expect(await screen.findByText('12,34,567.5')).toBeInTheDocument()
    })

    it('shows a table, and why, when the result fits no chart', async () => {
      render(
        <DataViewCard
          spec={{ ...RANKED, view: 'table', chart: null, reason: 'it holds no figure to rank' }}
          title="Positions"
        />
      )

      expect(screen.queryByRole('button', { name: 'Chart' })).toBeNull()
      expect(await screen.findByRole('table')).toBeInTheDocument()
      expect(screen.getByText(/it holds no figure to rank/)).toBeInTheDocument()
    })

    it('draws the headline figure as the library Stat', async () => {
      const { container } = render(
        <DataViewCard
          spec={{
            ...RANKED,
            view: 'hero',
            chart: { value: 250000, value_label: 'Available cash', format: 'money' },
          }}
          title="Funds"
        />
      )

      await waitFor(() => expect(container.querySelector('.openui-dashboard-stat')).not.toBeNull())
      expect(container.textContent).toContain('2,50,000')
      expect(container.textContent).toMatch(/available cash/i)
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

    it.each([
      ['plain bars', 'bars', { ...RANKED.chart, values: [3, 1] }, 'Values'],
      [
        'small multiples',
        'small_multiples',
        {
          labels: ['2026-12-01', '2026-12-02'],
          series: Array.from({ length: 9 }, (_, at) => ({ name: `S${at}`, values: [1, 2] })),
          format: 'number',
          type: 'line',
        },
        'Over time · 2026-12-01 to 2026-12-02',
      ],
    ])('names %s in the library Card head', async (_what, view, chart, named) => {
      const { container } = render(<DataViewCard spec={{ ...RANKED, view, chart }} title="View" />)

      await waitFor(() => expect(container.querySelector('.openui-dashboard-card')).not.toBeNull())
      expect(container.textContent).toContain(named)
    })

    it('writes money in rupees in the headline Stat and the Table when the read says so', async () => {
      const table = {
        ...TABLE,
        columns: [TABLE.columns[0], { ...TABLE.columns[1], currency: 'INR' }],
      }
      const { container } = render(
        <DataViewCard
          spec={{
            ...RANKED,
            view: 'hero',
            chart: {
              value: 250000,
              value_label: 'Available cash',
              format: 'money',
              currency: 'INR',
            },
            table,
          }}
          title="Funds"
        />
      )

      await waitFor(() => expect(container.querySelector('.openui-dashboard-stat')).not.toBeNull())
      expect(container.textContent).toContain('₹2,50,000')
      fireEvent.click(screen.getByRole('button', { name: 'Table' }))

      expect(await screen.findByText(/₹12,34,567/)).toBeInTheDocument()
    })

    it('says so when the frame cannot be read', () => {
      render(<DataViewCard spec={{ view: 'rank_bars' }} title="P&L" />)

      expect(screen.getByText(/could not be drawn/)).toBeInTheDocument()
    })

    it('is drawn by the viz block', async () => {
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

      expect(await screen.findByRole('table')).toBeInTheDocument()
    })
  })
})
