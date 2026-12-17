import { render, screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

const SPEC = {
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
  table: {
    columns: [
      { key: 'symbol', label: 'Symbol', kind: 'text', format: 'number' },
      { key: 'pnl', label: 'P&L', kind: 'number', format: 'money' },
    ],
    rows: [
      ['SBIN', 1234567.5],
      ['TCS', -300],
    ],
    dropped: 0,
  },
  sources: [],
}

async function cardWith(chart: () => unknown) {
  vi.resetModules()
  vi.doMock('./DashboardChart', chart)
  const { DataViewCard } = await import('./DataViewCard')
  return DataViewCard
}

afterEach(() => {
  vi.doUnmock('./DashboardChart')
  vi.restoreAllMocks()
})

describe('a data view the library cannot draw shows its stored rows', () => {
  it('when the chart chunk fails to load', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {})
    const DataViewCard = await cardWith(() => {
      throw new TypeError('Failed to fetch dynamically imported module')
    })
    render(<DataViewCard spec={SPEC} title="P&L by position" />)

    const rows = await screen.findByRole('table', { name: 'The rows the tool read' })
    expect(within(rows).getByText('12,34,567.50')).toBeInTheDocument()
    expect(within(rows).getByText('TCS')).toBeInTheDocument()
  })

  it('when the library throws while drawing, and says so in the console', async () => {
    const logged = vi.spyOn(console, 'error').mockImplementation(() => {})
    const DataViewCard = await cardWith(() => ({
      DashboardChart: () => {
        throw new Error('the library broke')
      },
    }))
    render(<DataViewCard spec={SPEC} title="P&L by position" />)

    expect(await screen.findByRole('table', { name: 'The rows the tool read' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Table' })).toBeInTheDocument()
    expect(logged).toHaveBeenCalledWith('[agent viz] data view', expect.any(Error))
  })
})
