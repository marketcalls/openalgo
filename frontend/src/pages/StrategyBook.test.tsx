import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { pythonStrategyApi } from '@/api/python-strategy'
import { type StrategyBookResponse, strategyBookApi } from '@/api/strategyBook'
import StrategyBook from './StrategyBook'

const mockUseLivePrice = vi.fn()

vi.mock('@/hooks/useLivePrice', () => ({
  useLivePrice: (...args: unknown[]) => mockUseLivePrice(...args),
}))

vi.mock('@/hooks/useOrderEventRefresh', () => ({
  useOrderEventRefresh: vi.fn(),
}))

vi.mock('@/stores/themeStore', () => ({
  onModeChange: vi.fn(() => () => {}),
}))

vi.mock('@/utils/toast', () => ({
  showToast: {
    success: vi.fn(),
    error: vi.fn(),
    info: vi.fn(),
    warning: vi.fn(),
  },
}))

const mockSnapshot: StrategyBookResponse = {
  status: 'success',
  broker: 'Upstox',
  global_mode: 'sandbox',
  view_mode: 'all',
  strategies: [
    {
      strategy: 'NIFTY_ORB',
      order_tag: 'NIFTY_ORB',
      source: 'python',
      python_id: 'nifty_orb_1',
      file_name: 'nifty_orb.py',
      exchange: 'NFO',
      deployed_on: '2026-12-15T09:15:00+05:30',
      runtime_status: 'running',
      schedule: { start: '09:15', stop: '15:30', days: ['mon', 'tue', 'wed', 'thu', 'fri'] },
      capital: 200000,
      multiplier: 1,
      broker_label: 'Upstox',
      deployment_mode: 'live',
      effective_mode: 'live',
      open_positions: 1,
      total_positions: 1,
      open_orders: 1,
      total_orders: 2,
      total_trades: 1,
      total_value: 7250,
      realized_pnl: 0,
      today_realized_pnl: 0,
      unrealized_pnl: 1250,
      total_pnl: 1250,
      today_total_pnl: 1250,
      roi_percent: 0.63,
      modes_present: ['live'],
      live_open_positions: 1,
      sandbox_open_positions: 0,
      live_open_orders: 1,
      sandbox_open_orders: 0,
    },
    {
      strategy: 'BANKNIFTY_MEANREV',
      order_tag: 'bn_meanrev',
      source: 'python',
      python_id: 'bn_1',
      file_name: 'bn_meanrev.py',
      exchange: 'NFO',
      deployed_on: '2026-12-15T09:15:00+05:30',
      runtime_status: 'scheduled',
      schedule: { start: '09:15', stop: '15:30', days: ['mon', 'tue', 'wed', 'thu', 'fri'] },
      capital: 100000,
      multiplier: 2,
      broker_label: 'OpenAlgo Sandbox',
      deployment_mode: 'default',
      effective_mode: 'sandbox',
      open_positions: 0,
      total_positions: 1,
      open_orders: 0,
      total_orders: 1,
      total_trades: 1,
      total_value: 0,
      realized_pnl: -300,
      today_realized_pnl: -300,
      unrealized_pnl: 0,
      total_pnl: -300,
      today_total_pnl: -300,
      roi_percent: -0.3,
      modes_present: ['sandbox'],
      live_open_positions: 0,
      sandbox_open_positions: 0,
      live_open_orders: 0,
      sandbox_open_orders: 0,
    },
  ],
  positions: [
    {
      strategy: 'NIFTY_ORB',
      mode: 'live',
      symbol: 'NIFTY26DEC24500CE',
      exchange: 'NFO',
      product: 'MIS',
      quantity: 50,
      average_price: 120,
      ltp: 145,
      value: 7250,
      realized_pnl: 0,
      today_realized_pnl: 0,
      unrealized_pnl: 1250,
      total_pnl: 1250,
      today_total_pnl: 1250,
    },
    {
      strategy: 'BANKNIFTY_MEANREV',
      mode: 'sandbox',
      symbol: 'BANKNIFTY26DEC52000PE',
      exchange: 'NFO',
      product: 'MIS',
      quantity: 0,
      average_price: 200,
      ltp: 200,
      value: 0,
      realized_pnl: -300,
      today_realized_pnl: -300,
      unrealized_pnl: 0,
      total_pnl: -300,
      today_total_pnl: -300,
    },
  ],
  orders: [
    {
      strategy: 'NIFTY_ORB',
      mode: 'live',
      orderid: 'ORD-101',
      symbol: 'NIFTY26DEC24500CE',
      exchange: 'NFO',
      action: 'BUY',
      quantity: 50,
      price: 120,
      pricetype: 'LIMIT',
      product: 'MIS',
      order_status: 'open',
      timestamp: '10:01:00',
    },
  ],
  trades: [
    {
      strategy: 'BANKNIFTY_MEANREV',
      mode: 'sandbox',
      orderid: 'ORD-201',
      symbol: 'BANKNIFTY26DEC52000PE',
      exchange: 'NFO',
      product: 'MIS',
      action: 'SELL',
      quantity: 15,
      average_price: 200,
      trade_value: 3000,
      timestamp: '10:05:00',
    },
  ],
  summary: {
    total_strategies: 2,
    live_deployed_count: 1,
    sandbox_deployed_count: 1,
    open_positions: 1,
    open_orders: 1,
    total_orders: 3,
    total_trades: 2,
    realized_pnl: -300,
    unrealized_pnl: 1250,
    total_pnl: 950,
  },
  warnings: [],
}

describe('StrategyBook page', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    mockUseLivePrice.mockImplementation(
      (items: Array<{ symbol: string; exchange: string; ltp?: number }>) => ({
        data: items,
        isLive: false,
        isConnected: false,
        isPaused: false,
        isFallbackMode: false,
        isAnyMarketOpen: false,
        multiQuotes: new Map(),
        refreshMultiQuotes: vi.fn(),
      })
    )
    vi.spyOn(strategyBookApi, 'getData').mockResolvedValue(mockSnapshot)
    vi.spyOn(strategyBookApi, 'setDeployment').mockResolvedValue({
      status: 'success',
      strategy: 'NEW_STRAT',
      deployment_mode: 'sandbox',
      effective_mode: 'sandbox',
    })
    vi.spyOn(strategyBookApi, 'deleteStrategy').mockResolvedValue({
      status: 'success',
      strategy: 'BANKNIFTY_MEANREV',
      message: 'Removed strategy BANKNIFTY_MEANREV from Strategy Book.',
    })
    vi.spyOn(pythonStrategyApi, 'getLogFiles').mockResolvedValue([
      {
        name: 'nifty_orb_1_20261216.log',
        path: 'strategies/logs/nifty_orb_1_20261216.log',
        size_kb: 1.5,
        last_modified: '2026-12-16T09:20:00+05:30',
      },
    ])
    vi.spyOn(pythonStrategyApi, 'getLogContent').mockResolvedValue({
      content: '[09:15:01] NIFTY_ORB started\n[09:16:00] Order placed BUY NIFTY26DEC24500CE',
      lines: 2,
      size_kb: 1.5,
      last_updated: '2026-12-16T09:20:00+05:30',
    })
  })

  it('renders per-strategy deployed cards with legs, broker, ROI, and search filtering', async () => {
    const user = userEvent.setup()
    render(
      <MemoryRouter>
        <StrategyBook />
      </MemoryRouter>
    )

    await waitFor(() => {
      expect(screen.getByText('NIFTY_ORB')).toBeInTheDocument()
    })

    expect(screen.getByText('BANKNIFTY_MEANREV')).toBeInTheDocument()
    expect(screen.getByText('NIFTY26DEC24500CE')).toBeInTheDocument()
    expect(screen.getByText('BANKNIFTY26DEC52000PE')).toBeInTheDocument()
    expect(screen.getByText('Upstox')).toBeInTheDocument()
    expect(screen.getByText('OpenAlgo Sandbox')).toBeInTheDocument()
    expect(screen.getByText('+0.63%')).toBeInTheDocument()

    // Search filters cards to matching strategy
    const search = screen.getByLabelText('Search deployed strategies')
    await user.type(search, 'NIFTY_ORB')
    expect(screen.getByText('NIFTY_ORB')).toBeInTheDocument()
    expect(screen.queryByText('BANKNIFTY_MEANREV')).not.toBeInTheDocument()
  })

  it('switches per-card Orders and Trades tabs', async () => {
    const user = userEvent.setup()
    render(
      <MemoryRouter>
        <StrategyBook />
      </MemoryRouter>
    )

    await waitFor(() => {
      expect(screen.getByText('NIFTY_ORB')).toBeInTheDocument()
    })

    const ordersTabs = screen.getAllByRole('tab', { name: /Orders/ })
    await user.click(ordersTabs[0])
    expect(screen.getByText('ORD-101')).toBeInTheDocument()

    const tradesTabs = screen.getAllByRole('tab', { name: /Trades/ })
    await user.click(tradesTabs[1])
    expect(screen.getByText('ORD-201')).toBeInTheDocument()
  })

  it('removes a flat strategy through the card actions menu', async () => {
    const user = userEvent.setup()
    render(
      <MemoryRouter>
        <StrategyBook />
      </MemoryRouter>
    )

    await waitFor(() => {
      expect(
        screen.getByRole('button', { name: 'Actions for BANKNIFTY_MEANREV' })
      ).toBeInTheDocument()
    })

    await user.click(screen.getByRole('button', { name: 'Actions for BANKNIFTY_MEANREV' }))
    await user.click(screen.getByRole('menuitem', { name: /Remove Strategy/i }))
    await user.click(screen.getByRole('button', { name: 'Remove Strategy' }))

    await waitFor(() => {
      expect(strategyBookApi.deleteStrategy).toHaveBeenCalledWith('BANKNIFTY_MEANREV')
    })
  })

  it('opens Python strategy logs in a popup dialog from the card Logs button', async () => {
    const user = userEvent.setup()
    render(
      <MemoryRouter>
        <StrategyBook />
      </MemoryRouter>
    )

    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'View logs for NIFTY_ORB' })).toBeInTheDocument()
    })

    await user.click(screen.getByRole('button', { name: 'View logs for NIFTY_ORB' }))

    await waitFor(() => {
      expect(screen.getByText('NIFTY_ORB Logs')).toBeInTheDocument()
      expect(screen.getByTestId('strategy-log-viewer')).toHaveTextContent('NIFTY_ORB started')
      expect(pythonStrategyApi.getLogFiles).toHaveBeenCalledWith('nifty_orb_1')
      expect(pythonStrategyApi.getLogContent).toHaveBeenCalledWith(
        'nifty_orb_1',
        'nifty_orb_1_20261216.log'
      )
    })
  })

  it('enables 5s auto-refresh by default and lets the user pause and resume it', async () => {
    const user = userEvent.setup()
    render(
      <MemoryRouter>
        <StrategyBook />
      </MemoryRouter>
    )

    const toggle = await screen.findByRole('button', { name: 'Auto (5s)' })
    expect(toggle).toHaveAttribute('aria-pressed', 'true')

    await user.click(toggle)
    expect(screen.getByRole('button', { name: 'Paused' })).toHaveAttribute('aria-pressed', 'false')
  })

  it('recalculates strategy P&L, ROI %, and WS Live badge from WebSocket ticks', async () => {
    mockUseLivePrice.mockImplementation(
      (items: Array<{ symbol: string; exchange: string; ltp?: number }>) => ({
        data: items.map((item) =>
          item.symbol === 'NIFTY26DEC24500CE' ? { ...item, ltp: 160 } : item
        ),
        isLive: true,
        isConnected: true,
        isPaused: false,
        isFallbackMode: false,
        isAnyMarketOpen: true,
        multiQuotes: new Map(),
        refreshMultiQuotes: vi.fn(),
      })
    )

    render(
      <MemoryRouter>
        <StrategyBook />
      </MemoryRouter>
    )

    // 50 qty * (160 - 120) = 2000 unrealized P&L; 2000 / 200000 = +1.00% ROI
    await waitFor(() => {
      expect(screen.getByText('WS Live')).toBeInTheDocument()
      expect(screen.getByText('+1.00%')).toBeInTheDocument()
    })
  })
})
