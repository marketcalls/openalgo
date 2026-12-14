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
