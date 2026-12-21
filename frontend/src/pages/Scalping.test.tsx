import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { scalpingApi } from '@/api/scalping'
import { fireEvent, render, screen, userEvent, waitFor } from '@/test/test-utils'
import Scalping from './Scalping'

vi.mock('@/api/scalping', () => ({
  scalpingApi: {
    getAllUnderlyings: vi.fn(),
    getExpiry: vi.fn(),
    getStrikes: vi.fn(),
    search: vi.fn(),
    futures: vi.fn(),
    placeOrder: vi.fn(),
    closeLeg: vi.fn(),
    closeAll: vi.fn(),
    cancelAll: vi.fn(),
    getTracked: vi.fn(),
    resetTracked: vi.fn(),
    getSLStates: vi.fn(),
    saveSL: vi.fn(),
    deleteSL: vi.fn(),
  },
}))

vi.mock('@/api/trading', async () => {
  const actual = await vi.importActual<typeof import('@/api/trading')>('@/api/trading')
  return {
    ...actual,
    tradingApi: {
      ...actual.tradingApi,
      getPositions: vi.fn().mockResolvedValue({ status: 'success', data: [] }),
      getOrders: vi.fn().mockResolvedValue({ status: 'success', data: { orders: [] } }),
      getTrades: vi.fn().mockResolvedValue({ status: 'success', data: [] }),
      getMultiQuotes: vi.fn().mockResolvedValue({ status: 'success', results: [] }),
    },
  }
})

vi.mock('@/hooks/useMarketData', () => ({
  useMarketData: () => ({
    data: new Map(),
    isConnected: true,
    isAuthenticated: true,
    isFallbackMode: false,
  }),
}))

vi.mock('@/hooks/useOrderEventRefresh', () => ({
  useOrderEventRefresh: () => {},
}))

vi.mock('@/hooks/useTrailingSL', () => ({
  useTrailingSL: () => ({ slMap: new Map(), setSL: vi.fn(), clearSL: vi.fn() }),
  findLegSL: () => undefined,
}))

vi.mock('@/hooks/useMediaQuery', () => ({
  useMediaQuery: () => false,
}))

vi.mock('@/stores/authStore', () => ({
  useAuthStore: (selector: (s: { apiKey: string }) => unknown) =>
    selector({ apiKey: 'test-api-key' }),
}))

vi.mock('@/stores/themeStore', () => ({
  useThemeStore: (selector: (s: { appMode: 'live' | 'analyzer' }) => unknown) =>
    selector({ appMode: 'analyzer' }),
}))

vi.mock('@/utils/toast', () => ({
  showToast: { error: vi.fn(), success: vi.fn(), info: vi.fn() },
}))

const mockScalpingApi = vi.mocked(scalpingApi)

function renderScalping() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  })
  return render(
    <QueryClientProvider client={queryClient}>
      <Scalping />
    </QueryClientProvider>
  )
}

describe('Scalping derivative lot entry', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    mockScalpingApi.getAllUnderlyings.mockResolvedValue({ status: 'success', data: ['NIFTY'] })
    mockScalpingApi.getExpiry.mockResolvedValue({ status: 'success', data: ['29DEC26'] })
    mockScalpingApi.getStrikes.mockResolvedValue({
      status: 'success',
      underlying: 'NIFTY',
      underlying_symbol: 'NIFTY',
      underlying_exchange: 'NSE_INDEX',
      fo_exchange: 'NFO',
      expiry: '29DEC26',
      atm_strike: 25000,
      chain: [
        {
          strike: 25000,
          ce: { symbol: 'NIFTY29DEC2625000CE', lotsize: 65, tick_size: 0.05 },
          pe: { symbol: 'NIFTY29DEC2625000PE', lotsize: 65, tick_size: 0.05 },
        },
      ],
    })
    mockScalpingApi.getTracked.mockResolvedValue({ status: 'success', data: [] })
    mockScalpingApi.placeOrder.mockResolvedValue({ status: 'success', orderid: 'ORD-1' })
  })

  it('allows clearing and typing a multi-digit lot count and sends lots * lotsize', async () => {
    const user = userEvent.setup()
    renderScalping()

    await waitFor(() => expect(mockScalpingApi.getStrikes).toHaveBeenCalled())
    await user.click(screen.getByRole('switch', { name: 'One-Click' }))

    const lotsInput = screen.getByRole('spinbutton', { name: 'Lots' }) as HTMLInputElement
    expect(lotsInput.value).toBe('1')

    await user.clear(lotsInput)
    expect(lotsInput.value).toBe('')

    await user.type(lotsInput, '15')
    expect(lotsInput.value).toBe('15')
    expect(screen.getByText('Qty (In Lot: 15)')).toBeInTheDocument()

    fireEvent.keyDown(lotsInput, { key: 'ArrowUp' })
    expect(mockScalpingApi.placeOrder).not.toHaveBeenCalled()

    await user.click(screen.getByRole('button', { name: /Buy Call/ }))

    await waitFor(() =>
      expect(mockScalpingApi.placeOrder).toHaveBeenCalledWith(
        expect.objectContaining({
          symbol: 'NIFTY29DEC2625000CE',
          exchange: 'NFO',
          action: 'BUY',
          lots: 15,
          quantity: 975,
        })
      )
    )
  })

  it('clamps typed lots to MAX_LOTS and normalizes empty or zero input to 1 on blur', async () => {
    const user = userEvent.setup()
    renderScalping()

    await waitFor(() => expect(mockScalpingApi.getStrikes).toHaveBeenCalled())
    const lotsInput = screen.getByRole('spinbutton', { name: 'Lots' }) as HTMLInputElement

    await user.clear(lotsInput)
    await user.type(lotsInput, '25')
    expect(lotsInput.value).toBe('20')
    expect(screen.getByText('Qty (In Lot: 20)')).toBeInTheDocument()

    await user.clear(lotsInput)
    expect(lotsInput.value).toBe('')
    fireEvent.blur(lotsInput)
    expect(lotsInput.value).toBe('1')

    await user.clear(lotsInput)
    await user.type(lotsInput, '0')
    expect(lotsInput.value).toBe('0')
    fireEvent.blur(lotsInput)
    expect(lotsInput.value).toBe('1')
  })

  it('normalizes a cleared lot box to 1 lot when submitting before blur', async () => {
    const user = userEvent.setup()
    renderScalping()

    await waitFor(() => expect(mockScalpingApi.getStrikes).toHaveBeenCalled())
    await user.click(screen.getByRole('switch', { name: 'One-Click' }))

    const lotsInput = screen.getByRole('spinbutton', { name: 'Lots' }) as HTMLInputElement
    fireEvent.change(lotsInput, { target: { value: '10' } })
    expect(lotsInput.value).toBe('10')

    fireEvent.change(lotsInput, { target: { value: '' } })
    expect(lotsInput.value).toBe('')

    fireEvent.click(screen.getByRole('button', { name: /Buy Call/ }))

    await waitFor(() =>
      expect(mockScalpingApi.placeOrder).toHaveBeenCalledWith(
        expect.objectContaining({
          lots: 1,
          quantity: 65,
        })
      )
    )
    expect(lotsInput.value).toBe('1')
  })
})
