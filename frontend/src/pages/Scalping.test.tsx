import { beforeEach, describe, expect, it, vi } from 'vitest'
import { renderWithQuery } from '@/test/queryRender'
import { screen, userEvent } from '@/test/test-utils'

const mocks = vi.hoisted(() => ({ getPositions: vi.fn(), saveSL: vi.fn() }))

const SYMBOL = 'NIFTY29DEC2624000CE'

vi.mock('@/api/trading', () => {
  const nothing = async () => ({ status: 'success', data: [], results: [] })
  return {
    tradingApi: {
      getPositions: mocks.getPositions,
      getOrders: async () => ({ status: 'success', data: { orders: [] } }),
      getTrades: nothing,
      getMultiQuotes: nothing,
    },
  }
})
vi.mock('@/api/scalping', () => {
  const nothing = async () => ({ status: 'success', data: [] })
  return {
    scalpingApi: {
      getTracked: async () => ({
        status: 'success',
        data: [{ symbol: SYMBOL, exchange: 'NFO', product: 'NRML' }],
      }),
      getAllUnderlyings: nothing,
      getExpiry: nothing,
      getStrikes: nothing,
      getSLStates: nothing,
      saveSL: mocks.saveSL,
    },
  }
})
vi.mock('@/stores/authStore', () => ({
  useAuthStore: (pick: (state: object) => unknown) => pick({ apiKey: 'test-api-key' }),
}))
vi.mock('@/hooks/useOrderEventRefresh', () => ({ useOrderEventRefresh: () => {} }))
vi.mock('@/hooks/useMarketData', () => ({
  useMarketData: () => ({
    data: new Map(),
    isConnected: true,
    isAuthenticated: true,
    isFallbackMode: false,
  }),
}))

import Scalping from './Scalping'

const openDialog = async (figures: Record<string, string>) => {
  mocks.getPositions.mockResolvedValue({
    status: 'success',
    data: [{ symbol: SYMBOL, exchange: 'NFO', product: 'NRML', pnl: '0.00', ...figures }],
  })
  renderWithQuery(<Scalping />)
  await userEvent.click(await screen.findByRole('button', { name: 'Set' }))
}

const save = async (stop: string) => {
  await userEvent.type(screen.getByLabelText('Stop-loss price'), stop)
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
}

describe('a stop set from the position row', () => {
  beforeEach(() => {
    mocks.saveSL.mockReset().mockResolvedValue({ status: 'success' })
  })

  it.each([
    { name: 'long', quantity: '3600', side: 'BUY', stop: '95' },
    { name: 'short', quantity: '-3600', side: 'SELL', stop: '105' },
  ])('is saved for a $name whose figures the broker sends as text', async (row) => {
    await openDialog({ quantity: row.quantity, average_price: '100.00', ltp: '99.50' })
    await save(row.stop)
    expect(mocks.saveSL).toHaveBeenCalledExactlyOnceWith(
      expect.objectContaining({
        symbol: SYMBOL,
        side: row.side,
        quantity: 3600,
        entry_price: 100,
        initial_sl: Number(row.stop),
      })
    )
  })

  it.each(['', 'NA', '0.00'])('takes the last price when the average is "%s"', async (average) => {
    await openDialog({ quantity: '3600', average_price: average, ltp: '99.50' })
    await save('95')
    expect(mocks.saveSL).toHaveBeenCalledExactlyOnceWith(
      expect.objectContaining({ entry_price: 99.5 })
    )
  })

  it('waits for a price instead of saving an entry of 0', async () => {
    await openDialog({ quantity: '3600', average_price: 'NA', ltp: '' })
    await userEvent.type(screen.getByLabelText('Stop-loss price'), '95')
    expect(screen.getByText(/No price is known for this leg yet/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
  })
})
