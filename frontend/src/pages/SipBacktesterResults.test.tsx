import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { SipBacktestRequest, SipBacktestResponse } from '@/api/sip'
import { useSipBacktestStore } from '@/stores/sipBacktestStore'
import SipBacktesterResults from './SipBacktesterResults'

// The curve is drawn by the chart engine on a canvas; what is read here is text.
vi.mock('@/components/portfolio/PortfolioLineChart', () => ({ PortfolioLineChart: () => null }))

const REQUEST: SipBacktestRequest = {
  apikey: 'test',
  symbol: 'ICICIBANK',
  exchange: 'NSE',
  start_date: '2021-12-07',
  end_date: '2026-12-07',
  amount: 10000,
  frequency: 'weekly',
}

const RESULT: SipBacktestResponse = {
  status: 'success',
  request: {
    symbol: 'ICICIBANK',
    exchange: 'NSE',
    start_date: '2021-12-07',
    end_date: '2026-12-07',
    amount: 10000,
    frequency: 'weekly',
    day_of_month: 7,
    step_up_percent: 0,
    source: 'api',
  },
  headline: {
    invested: 2610000,
    final_value: 4123456.5,
    gain: 1513456.5,
    multiple: 1.58,
    xirr: 0.1834,
    absolute_return: 0.5799,
    installments: 1261,
    units: 3456.2,
    average_cost: 755.25,
    average_price: 780.5,
    cost_advantage: null,
    charges: 0,
    cash: 1234.5,
    start: '2021-12-07',
    end: '2026-12-04',
    years: 5,
  },
  underwater: {
    sessions_below: 0,
    sessions_total: 1234,
    share_below: 0,
    longest_streak_sessions: 0,
    longest_streak_ended: null,
    worst_shortfall: null,
    ever_underwater: false,
  },
  drawdown: {
    max_drawdown: -0.12,
    trough_date: '2022-06-17',
    recovery_sessions: 40,
    recovered: true,
    curve: [],
  },
  yearly: [],
  monthly_heatmap: { years: [], columns: [], values: [] },
  lumpsum: null,
  frequency_comparison: [],
  curves: { value: [], invested: [] },
  installments: [
    { requested: '2021-12-07', executed: '2021-12-07', amount: 10000 },
    { requested: '2022-01-07', executed: '2022-01-10', amount: 10000 },
  ],
  warnings: [],
}

const renderResults = () =>
  render(
    <MemoryRouter>
      <SipBacktesterResults />
    </MemoryRouter>
  )

beforeEach(() => {
  useSipBacktestStore.setState({ result: RESULT, request: REQUEST })
})

describe('SIP Backtester results', () => {
  it('writes the period day first and the amounts grouped the Indian way', () => {
    renderResults()
    expect(screen.getByText(/from 7 Dec 2021 to 4 Dec 2026/)).toBeInTheDocument()
    expect(screen.getAllByText('₹41,23,457').length).toBeGreaterThan(0)
    expect(screen.getByText('1,261')).toBeInTheDocument()
    expect(screen.getByText('3,456')).toBeInTheDocument()
    expect(screen.getByText('₹1,234.50')).toBeInTheDocument()
  })

  it('writes each installment date day first', () => {
    renderResults()
    fireEvent.click(screen.getByRole('button', { name: 'Detail' }))
    expect(screen.getAllByText('7 Dec 2021')).toHaveLength(2)
    expect(screen.getByText('7 Jan 2022')).toBeInTheDocument()
    expect(screen.getByText('10 Jan 2022')).toBeInTheDocument()
  })
})
