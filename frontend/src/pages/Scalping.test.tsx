/**
 * Scalping terminal freeze-qty slicing UX: no 20-lot client cap on entries,
 * live slice preview when quantity crosses freeze_qty, and plain-English
 * partial/uncertain handling on entries and square-offs.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest'
import { scalpingApi } from '@/api/scalping'
import { renderWithQuery } from '@/test/queryRender'
import { screen, userEvent, waitFor, within } from '@/test/test-utils'
import { showToast } from '@/utils/toast'
import Scalping from './Scalping'

const CE = 'NIFTY30SEP2624000CE'

const hoisted = vi.hoisted(() => ({
  setSL: vi.fn(),
  feed: new Map<string, { data: { ltp: number } }>(),
}))

vi.mock('@/api/scalping', () => ({
  scalpingApi: {
    getAllUnderlyings: vi.fn(async () => ({ status: 'success', data: ['NIFTY'] })),
    getExpiry: vi.fn(async () => ({ status: 'success', data: ['30SEP26'] })),
    getStrikes: vi.fn(async () => ({
      status: 'success',
      underlying: 'NIFTY',
      expiry_date: '30SEP26',
      atm_strike: 24000,
      freeze_qty: 1800,
      fo_exchange: 'NFO',
      chain: [
        {
          strike: 24000,
          ce: { symbol: 'NIFTY30SEP2624000CE', label: 'ATM', lotsize: 65, tick_size: 0.05 },
          pe: { symbol: 'NIFTY30SEP2624000PE', label: 'ATM', lotsize: 65, tick_size: 0.05 },
        },
      ],
    })),
    getTracked: vi.fn(async () => ({ status: 'success', data: [] })),
    getSLStates: vi.fn(async () => ({ status: 'success', data: [] })),
    search: vi.fn(async () => ({ status: 'success', data: [] })),
    futures: vi.fn(async () => ({ status: 'success', data: [] })),
    placeOrder: vi.fn(),
    closeLeg: vi.fn(),
    closeAll: vi.fn(),
    cancelAll: vi.fn(),
  },
}))

vi.mock('@/api/trading', async () => {
  const actual = await vi.importActual<typeof import('@/api/trading')>('@/api/trading')
  return {
    ...actual,
    tradingApi: {
      ...actual.tradingApi,
      getPositions: vi.fn(async () => ({ status: 'success', data: [] })),
      getOrders: vi.fn(async () => ({ status: 'success', data: { orders: [] } })),
      getTrades: vi.fn(async () => ({ status: 'success', data: [] })),
      getMultiQuotes: vi.fn(async () => ({ status: 'error' })),
    },
  }
})

vi.mock('@/hooks/useMarketData', () => ({
  useMarketData: () => ({
    data: hoisted.feed,
    isConnected: true,
    isAuthenticated: true,
    isFallbackMode: false,
  }),
}))

vi.mock('@/hooks/useOrderEventRefresh', () => ({ useOrderEventRefresh: () => {} }))

vi.mock('@/hooks/useTrailingSL', async () => {
  const actual =
    await vi.importActual<typeof import('@/hooks/useTrailingSL')>('@/hooks/useTrailingSL')
  return {
    ...actual,
    useTrailingSL: () => ({ slMap: {}, setSL: hoisted.setSL, clearSL: vi.fn() }),
  }
})

vi.mock('@/stores/authStore', () => ({
  useAuthStore: (select: (s: { apiKey: string }) => unknown) => select({ apiKey: 'test-key' }),
}))

vi.mock('@/stores/themeStore', () => ({
  useThemeStore: (select: (s: { appMode: string }) => unknown) => select({ appMode: 'live' }),
}))

vi.mock('@/utils/toast', () => ({
  showToast: { error: vi.fn(), success: vi.fn(), warning: vi.fn(), info: vi.fn() },
}))

const placeOrder = vi.mocked(scalpingApi.placeOrder)
const closeAll = vi.mocked(scalpingApi.closeAll)

async function openTerminal() {
  renderWithQuery(<Scalping />)
  await waitFor(() => expect(scalpingApi.getStrikes).toHaveBeenCalled())
  return screen.findByRole('button', { name: /Buy Call/ })
}

async function stepLots(times: number) {
  const plus = screen.getByRole('button', { name: '+' })
  for (let i = 0; i < times; i++) await userEvent.click(plus)
}

describe('Scalping: sliced entries and exits', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    localStorage.setItem('scalping.armed', '1')
    hoisted.feed.clear()
    hoisted.feed.set(`NFO:${CE}`, { data: { ltp: 100 } })
  })

  it('steps past 20 lots and previews slices when above freeze_qty', async () => {
    await openTerminal()

    await stepLots(29)

    expect(screen.getByText('Qty (In Lot: 30, 2 slices, max 1755)')).toBeInTheDocument()
  })

  it('sends entries above 20 lots whole to the server for slicing', async () => {
    placeOrder.mockResolvedValue({ status: 'success', orderid: 'S1', orderids: ['S1', 'S2'] })
    const buy = await openTerminal()
    await stepLots(29)

    await userEvent.click(buy)

    await waitFor(() => expect(placeOrder).toHaveBeenCalled())
    expect(placeOrder).toHaveBeenCalledWith(
      expect.objectContaining({ symbol: CE, action: 'BUY', lots: 30, quantity: 30 * 65 })
    )
  })

  it('attaches stop only for placed quantity and warns in plain English on partial entry', async () => {
    placeOrder.mockResolvedValue({
      status: 'partial',
      orderid: 'S1',
      orderids: ['S1'],
      unsent_quantity: 130,
      uncertain_quantity: 0,
    })
    const buy = await openTerminal()
    await stepLots(2) // 3 lots = 195
    const stop = screen.getByTitle('Auto stop-loss on every entry')
    await userEvent.click(within(stop).getByRole('checkbox'))
    await userEvent.type(within(stop).getByRole('spinbutton'), '10')

    await userEvent.click(buy)

    await waitFor(() => expect(hoisted.setSL).toHaveBeenCalled())
    expect(placeOrder).toHaveBeenCalledWith(expect.objectContaining({ quantity: 195 }))
    expect(hoisted.setSL).toHaveBeenCalledWith(
      expect.objectContaining({ symbol: CE, side: 'BUY', quantity: 65 })
    )
    const msg = vi.mocked(showToast.warning).mock.calls[0]?.[0]
    expect(msg).toContain('1 slice placed (65 qty)')
    expect(msg).toContain('130 qty was not sent')
    expect(msg).toContain('Check the Order Book')
    expect(msg).not.toMatch(/207|HTTP/i)
  })

  it('attaches no stop when an entry fails outright', async () => {
    placeOrder.mockResolvedValue({ status: 'error', message: 'Margin shortfall' })
    const buy = await openTerminal()
    const stop = screen.getByTitle('Auto stop-loss on every entry')
    await userEvent.click(within(stop).getByRole('checkbox'))
    await userEvent.type(within(stop).getByRole('spinbutton'), '10')

    await userEvent.click(buy)

    await waitFor(() => expect(showToast.error).toHaveBeenCalledWith('Margin shortfall', 'orders'))
    expect(hoisted.setSL).not.toHaveBeenCalled()
  })

  it('warns in plain English when Close All returns a partial uncertain outcome', async () => {
    closeAll.mockResolvedValue({
      status: 'partial',
      orderids: ['C1'],
      uncertain_quantity: 1755,
      unsent_quantity: 195,
    })
    await openTerminal()

    await userEvent.click(screen.getByRole('button', { name: /Close All/i }))

    await waitFor(() => expect(showToast.warning).toHaveBeenCalled())
    const msg = vi.mocked(showToast.warning).mock.calls[0][0]
    expect(msg).toContain('1755 qty had no reply from the broker')
    expect(msg).toContain('Check the Order Book before placing again.')
    expect(msg).not.toMatch(/207|HTTP/i)
  })
})
