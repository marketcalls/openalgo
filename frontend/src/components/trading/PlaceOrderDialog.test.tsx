/**
 * The order ticket the chart opens while One-Click is off. What is pinned:
 * the Lots box reads the lots the ticket carries (a 150-unit ticket on a
 * 75-lot contract is 2, not 1, and it places 150 either way); a caller's own
 * route takes the confirmed order instead of the bare API post; and the
 * dialog can be portalled into the caller, for a fullscreen pane.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest'
import { tradingApi } from '@/api/trading'
import { render, screen, userEvent, waitFor } from '@/test/test-utils'
import { showToast } from '@/utils/toast'
import { freezeSplitSize, lotsFor, PlaceOrderDialog } from './PlaceOrderDialog'

vi.mock('@/api/trading', async () => {
  const actual = await vi.importActual<typeof import('@/api/trading')>('@/api/trading')
  return {
    ...actual,
    tradingApi: {
      ...actual.tradingApi,
      placeOrder: vi.fn(),
      splitOrder: vi.fn(),
      getFreezeQty: vi.fn(),
    },
  }
})

vi.mock('@/utils/toast', () => ({
  showToast: { error: vi.fn(), success: vi.fn() },
}))

// The key the auth store holds. Null is the state an in-app broker login left
// it in before it re-read the session (issue 2417).
let storedApiKey: string | null = 'test-api-key'

vi.mock('@/stores/authStore', () => ({
  useAuthStore: () => ({ apiKey: storedApiKey }),
}))

vi.mock('@/hooks/useLiveQuote', () => ({
  useLiveQuote: () => ({
    data: {
      ltp: 100,
      close: 99,
      change: 1,
      changePercent: 1.01,
      bidPrice: 99.95,
      askPrice: 100.05,
      bidSize: 10,
      askSize: 10,
      depth: undefined,
    },
    isLive: false,
    isConnected: false,
    isLoading: false,
    isPaused: false,
    isFallbackMode: false,
    dataSource: 'none',
    refresh: async () => {},
  }),
}))

const placeOrder = vi.mocked(tradingApi.placeOrder)
const splitOrder = vi.mocked(tradingApi.splitOrder)
const getFreezeQty = vi.mocked(tradingApi.getFreezeQty)

const nifty = {
  open: true,
  onOpenChange: () => {},
  symbol: 'NIFTY28MAR2420800CE',
  exchange: 'NFO',
  action: 'BUY' as const,
  quantity: 150,
  lotSize: 75,
  tickSize: 0.05,
  product: 'NRML' as const,
  priceType: 'MARKET' as const,
  strategy: 'chart-trading',
}

describe('lotsFor', () => {
  it('reads the lot count out of a quantity in units', () => {
    expect(lotsFor(150, 75)).toBe(2)
    expect(lotsFor(75, 75)).toBe(1)
    expect(lotsFor(1, 1)).toBe(1)
  })

  it('is one lot when nothing was supplied, as the option chain relies on', () => {
    expect(lotsFor(undefined, 75)).toBe(1)
    expect(lotsFor(150, 0)).toBe(1)
  })
})

describe('PlaceOrderDialog', () => {
  beforeEach(() => {
    placeOrder.mockReset()
    splitOrder.mockReset()
    getFreezeQty.mockReset()
    getFreezeQty.mockResolvedValue(0)
    vi.mocked(showToast.error).mockClear()
    storedApiKey = 'test-api-key'
  })

  it('lets the chart route place without a key in the auth store', async () => {
    storedApiKey = null
    const place = vi.fn(async () => ({ orderId: 'ORD-3' }))
    const onSuccess = vi.fn()
    render(<PlaceOrderDialog {...nifty} place={place} onSuccess={onSuccess} />)
    const button = screen.getByRole('button', { name: 'Place BUY Order' })
    expect(button).toBeEnabled()
    await userEvent.click(button)
    await waitFor(() => expect(onSuccess).toHaveBeenCalledWith('ORD-3'))
  })

  it('keeps the API post disabled without a key in the auth store', () => {
    storedApiKey = null
    render(<PlaceOrderDialog {...nifty} />)
    expect(screen.getByRole('button', { name: 'Place BUY Order' })).toBeDisabled()
  })

  it('shows the lots a units quantity stands for, over the same total', () => {
    render(<PlaceOrderDialog {...nifty} />)
    expect(screen.getByRole('spinbutton')).toHaveValue(2)
    expect(screen.getByText('Total qty: 150')).toBeInTheDocument()
  })

  it('sends the confirmed order through the caller route and never the API', async () => {
    const place = vi.fn(async () => ({ orderId: 'ORD-1' }))
    const onSuccess = vi.fn()
    render(<PlaceOrderDialog {...nifty} place={place} onSuccess={onSuccess} />)
    await userEvent.click(screen.getByRole('button', { name: 'Place BUY Order' }))
    await waitFor(() => expect(onSuccess).toHaveBeenCalledWith('ORD-1'))
    expect(place).toHaveBeenCalledWith({
      symbol: 'NIFTY28MAR2420800CE',
      exchange: 'NFO',
      action: 'BUY',
      quantity: 150,
      pricetype: 'MARKET',
      product: 'NRML',
    })
    expect(placeOrder).not.toHaveBeenCalled()
  })

  it('shows the route refusal and keeps the ticket open', async () => {
    const reason = 'caller expects live mode but the OpenAlgo server is in analyzer mode'
    const place = vi.fn(async () => {
      throw new Error(reason)
    })
    const onError = vi.fn()
    const onOpenChange = vi.fn()
    render(
      <PlaceOrderDialog {...nifty} place={place} onError={onError} onOpenChange={onOpenChange} />
    )
    await userEvent.click(screen.getByRole('button', { name: 'Place BUY Order' }))
    await waitFor(() => expect(onError).toHaveBeenCalledWith(reason))
    expect(showToast.error).toHaveBeenCalledWith(reason, 'orders')
    expect(onOpenChange).not.toHaveBeenCalled()
    expect(placeOrder).not.toHaveBeenCalled()
  })

  it('posts through the API with the key and strategy when no route is given', async () => {
    placeOrder.mockResolvedValue({ status: 'success', orderid: 'ORD-2' } as never)
    const onSuccess = vi.fn()
    render(<PlaceOrderDialog {...nifty} onSuccess={onSuccess} />)
    await userEvent.click(screen.getByRole('button', { name: 'Place BUY Order' }))
    await waitFor(() => expect(onSuccess).toHaveBeenCalledWith('ORD-2'))
    expect(placeOrder).toHaveBeenCalledWith(
      expect.objectContaining({
        apikey: 'test-api-key',
        strategy: 'chart-trading',
        quantity: 150,
      })
    )
  })

  it('renders inside the container it is given', () => {
    const host = document.createElement('div')
    host.id = 'fullscreen-pane'
    document.body.appendChild(host)
    try {
      render(<PlaceOrderDialog {...nifty} container={host} />)
      expect(host.querySelector('[role="dialog"]')).not.toBeNull()
    } finally {
      host.remove()
    }
  })
})

describe('freezeSplitSize', () => {
  it('rounds the freeze quantity down to whole lots', () => {
    expect(freezeSplitSize(1800, 65)).toBe(1755)
    expect(freezeSplitSize(1800, 75)).toBe(1800)
    expect(freezeSplitSize(1000, 1)).toBe(1000)
  })

  it('is 0 when no limit is known or the limit is under one lot', () => {
    expect(freezeSplitSize(0, 65)).toBe(0)
    expect(freezeSplitSize(Number.NaN, 65)).toBe(0)
    expect(freezeSplitSize(50, 65)).toBe(0)
  })
})

// Issue 2481: an option chain order above the exchange freeze quantity went to
// the broker whole and was rejected, though the freeze table had the limit.
describe('PlaceOrderDialog freeze split', () => {
  // 88 lots of NIFTY at 65 a lot, against a freeze quantity of 1800.
  const big = { ...nifty, quantity: 88 * 65, lotSize: 65, strategy: 'OptionChain' }

  beforeEach(() => {
    placeOrder.mockReset()
    splitOrder.mockReset()
    getFreezeQty.mockReset()
    vi.mocked(showToast.error).mockClear()
    storedApiKey = 'test-api-key'
  })

  it('splits an order above the freeze quantity into whole-lot pieces', async () => {
    getFreezeQty.mockResolvedValue(1800)
    splitOrder.mockResolvedValue({
      status: 'success',
      results: [
        { order_num: 1, quantity: 1755, status: 'success', orderid: 'A1' },
        { order_num: 2, quantity: 1755, status: 'success', orderid: 'A2' },
        { order_num: 3, quantity: 1755, status: 'success', orderid: 'A3' },
        { order_num: 4, quantity: 455, status: 'success', orderid: 'A4' },
      ],
    })
    const onSuccess = vi.fn()
    const onOpenChange = vi.fn()
    render(<PlaceOrderDialog {...big} onSuccess={onSuccess} onOpenChange={onOpenChange} />)
    await userEvent.click(screen.getByRole('button', { name: 'Place BUY Order' }))
    await waitFor(() => expect(onSuccess).toHaveBeenCalledWith('A1'))
    expect(getFreezeQty).toHaveBeenCalledWith('test-api-key', 'NIFTY28MAR2420800CE', 'NFO')
    expect(splitOrder).toHaveBeenCalledWith(
      expect.objectContaining({
        apikey: 'test-api-key',
        strategy: 'OptionChain',
        symbol: 'NIFTY28MAR2420800CE',
        exchange: 'NFO',
        quantity: 5720,
        splitsize: 1755,
        pricetype: 'MARKET',
        product: 'NRML',
      })
    )
    expect(placeOrder).not.toHaveBeenCalled()
    expect(onOpenChange).toHaveBeenCalledWith(false)
  })

  it('places an order within the freeze quantity as one', async () => {
    getFreezeQty.mockResolvedValue(1800)
    placeOrder.mockResolvedValue({ status: 'success', orderid: 'ONE' } as never)
    const onSuccess = vi.fn()
    render(<PlaceOrderDialog {...big} quantity={27 * 65} onSuccess={onSuccess} />)
    await userEvent.click(screen.getByRole('button', { name: 'Place BUY Order' }))
    await waitFor(() => expect(onSuccess).toHaveBeenCalledWith('ONE'))
    expect(splitOrder).not.toHaveBeenCalled()
  })

  it('places the order whole when the freeze lookup fails', async () => {
    getFreezeQty.mockRejectedValue(new Error('network'))
    placeOrder.mockResolvedValue({ status: 'success', orderid: 'WHOLE' } as never)
    const onSuccess = vi.fn()
    render(<PlaceOrderDialog {...big} onSuccess={onSuccess} />)
    await userEvent.click(screen.getByRole('button', { name: 'Place BUY Order' }))
    await waitFor(() => expect(onSuccess).toHaveBeenCalledWith('WHOLE'))
    expect(splitOrder).not.toHaveBeenCalled()
  })

  it('reports pieces the broker refused and closes so the rest is not sent twice', async () => {
    getFreezeQty.mockResolvedValue(1800)
    splitOrder.mockResolvedValue({
      status: 'success',
      results: [
        { order_num: 1, quantity: 1755, status: 'success', orderid: 'A1' },
        { order_num: 2, quantity: 1755, status: 'error', message: 'Insufficient funds' },
      ],
    })
    const onSuccess = vi.fn()
    const onError = vi.fn()
    const onOpenChange = vi.fn()
    render(
      <PlaceOrderDialog
        {...big}
        quantity={54 * 65}
        onSuccess={onSuccess}
        onError={onError}
        onOpenChange={onOpenChange}
      />
    )
    await userEvent.click(screen.getByRole('button', { name: 'Place BUY Order' }))
    await waitFor(() =>
      expect(onError).toHaveBeenCalledWith(
        '1 of 2 orders were placed. The rest were not: Insufficient funds'
      )
    )
    expect(onSuccess).not.toHaveBeenCalled()
    expect(onOpenChange).toHaveBeenCalledWith(false)
  })

  it('never looks up a freeze quantity for a cash equity order', async () => {
    placeOrder.mockResolvedValue({ status: 'success', orderid: 'EQ' } as never)
    const onSuccess = vi.fn()
    render(
      <PlaceOrderDialog
        {...nifty}
        symbol="SBIN"
        exchange="NSE"
        quantity={100000}
        lotSize={1}
        product="CNC"
        onSuccess={onSuccess}
      />
    )
    await userEvent.click(screen.getByRole('button', { name: 'Place BUY Order' }))
    await waitFor(() => expect(onSuccess).toHaveBeenCalledWith('EQ'))
    expect(getFreezeQty).not.toHaveBeenCalled()
    expect(splitOrder).not.toHaveBeenCalled()
  })
})
