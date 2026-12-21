/**
 * Arbitrage calendar-spread order dialog: per-leg freeze-qty slice preview and
 * plain-English partial/uncertain basket handling.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest'
import { arbitrageApi } from '@/api/arbitrage'
import { tradingApi } from '@/api/trading'
import type { MarketDataManager, SymbolData } from '@/lib/MarketDataManager'
import { fireEvent, render, screen, waitFor } from '@/test/test-utils'
import { showToast } from '@/utils/toast'
import Arbitrage from './Arbitrage'

const hoisted = vi.hoisted(() => ({
  manager: null as unknown as MarketDataManager,
}))

vi.mock('@/contexts/MarketDataContext', () => ({
  useMarketDataContextOptional: () => ({ manager: hoisted.manager }),
}))

vi.mock('@/api/arbitrage', () => ({
  arbitrageApi: {
    getUniverse: vi.fn(),
  },
}))

vi.mock('@/api/trading', async () => {
  const actual = await vi.importActual<typeof import('@/api/trading')>('@/api/trading')
  return {
    ...actual,
    tradingApi: {
      ...actual.tradingApi,
      placeBasketOrder: vi.fn(),
    },
  }
})

vi.mock('@/stores/authStore', () => ({
  useAuthStore: () => ({ apiKey: 'test-api-key' }),
}))

vi.mock('@/utils/toast', () => ({
  showToast: { success: vi.fn(), warning: vi.fn(), error: vi.fn(), info: vi.fn() },
}))

const PAIR = {
  id: 'NFO:NIFTY:near-next',
  underlying: 'NIFTY',
  exchange: 'NFO',
  type: 'near-next' as const,
  near: {
    symbol: 'NIFTY29DEC26FUT',
    exchange: 'NFO',
    expiry: '29DEC26',
    lotsize: 65,
    tick_size: 0.05,
    freeze_qty: 1800,
  },
  far: {
    symbol: 'NIFTY28JAN27FUT',
    exchange: 'NFO',
    expiry: '28JAN27',
    lotsize: 65,
    tick_size: 0.05,
    freeze_qty: 1800,
  },
}

function makeFakeManager() {
  const now = Date.now()
  const cached = new Map<string, SymbolData>([
    [
      'NFO:NIFTY29DEC26FUT',
      {
        symbol: 'NIFTY29DEC26FUT',
        exchange: 'NFO',
        lastUpdate: now,
        data: { ltp: 24000, bid_price: 23999, ask_price: 24001 },
      } as SymbolData,
    ],
    [
      'NFO:NIFTY28JAN27FUT',
      {
        symbol: 'NIFTY28JAN27FUT',
        exchange: 'NFO',
        lastUpdate: now,
        data: { ltp: 24150, bid_price: 24149, ask_price: 24151 },
      } as SymbolData,
    ],
  ])
  return {
    setAutoReconnect: vi.fn(),
    connect: vi.fn(),
    addStateListener: vi.fn(() => () => {}),
    subscribe: vi.fn(() => () => {}),
    getCachedData: vi.fn((symbol: string, exchange: string) => cached.get(`${exchange}:${symbol}`)),
  } as unknown as MarketDataManager
}

describe('Arbitrage spread dialog slicing', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    hoisted.manager = makeFakeManager()
    vi.mocked(arbitrageApi.getUniverse).mockResolvedValue({
      status: 'success',
      data: {
        pairs: [PAIR],
        symbols: [
          { symbol: PAIR.near.symbol, exchange: 'NFO' },
          { symbol: PAIR.far.symbol, exchange: 'NFO' },
        ],
        counts: { underlyings: 1, pairs: 1, symbols: 2 },
        generated_at: new Date().toISOString(),
      },
    })
  })

  it('previews per-leg slices above freeze_qty and warns cleanly on partial spread reply', async () => {
    vi.mocked(tradingApi.placeBasketOrder).mockResolvedValue({
      status: 'partial',
      orderids: ['A1'],
      uncertain_quantity: 1755,
      unsent_quantity: 195,
      results: [
        { symbol: PAIR.near.symbol, status: 'success', orderid: 'A1' },
        {
          symbol: PAIR.far.symbol,
          status: 'partial',
          uncertain_quantity: 1755,
          unsent_quantity: 195,
        },
      ],
    })

    render(<Arbitrage />)

    const tradeButton = await screen.findByRole('button', { name: 'Trade' }, { timeout: 3000 })
    fireEvent.click(tradeButton)

    const lotsInput = screen.getByDisplayValue('1')
    expect(screen.queryByText(/2 slices, max 1755/)).not.toBeInTheDocument()

    fireEvent.change(lotsInput, { target: { value: '30' } })
    expect(screen.getAllByText('(2 slices, max 1755)')).toHaveLength(2)

    fireEvent.click(screen.getByRole('button', { name: /Place spread order/i }))

    await waitFor(() => expect(showToast.warning).toHaveBeenCalled())
    const msg = vi.mocked(showToast.warning).mock.calls[0][0]
    expect(msg).toContain('1755 qty had no reply from the broker')
    expect(msg).toContain('Check the Order Book before placing again.')
    expect(msg).not.toMatch(/207|HTTP/i)
    expect(showToast.error).not.toHaveBeenCalled()
  })
})
