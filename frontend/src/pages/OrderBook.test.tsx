/**
 * Stop-loss orders waiting for their trigger can be modified and cancelled.
 *
 * An SL or SL-M order rests in the exchange's Stop-Loss book until its
 * trigger price is touched, reported as "trigger pending" (the sandbox and
 * several brokers; one spells it "trigger_pending"). The table offered Cancel
 * and Modify on "open" alone, so only LIMIT orders could be changed, and it
 * painted the unknown status as "open", which hid why the buttons were gone.
 * Cancel All and the Open card skipped those orders the same way.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest'
import { render, screen, userEvent, within } from '@/test/test-utils'
import type { Order, OrderStats } from '@/types/trading'

const mocks = vi.hoisted(() => ({
  getOrders: vi.fn(),
  getQuotes: vi.fn(),
  modifyOrder: vi.fn(),
  cancelOrder: vi.fn(),
}))

vi.mock('@/api/trading', () => ({
  tradingApi: {
    getOrders: mocks.getOrders,
    getQuotes: mocks.getQuotes,
    modifyOrder: mocks.modifyOrder,
    cancelOrder: mocks.cancelOrder,
    cancelAllOrders: vi.fn(),
  },
}))

vi.mock('@/stores/authStore', () => ({
  useAuthStore: () => ({ apiKey: 'test-api-key', user: { broker: 'zerodha' } }),
}))

vi.mock('@/stores/themeStore', () => ({ onModeChange: () => () => {} }))
vi.mock('@/hooks/useOrderEventRefresh', () => ({ useOrderEventRefresh: () => {} }))
vi.mock('@/hooks/useSupportedExchanges', () => ({
  useSupportedExchanges: () => ({ isCrypto: false }),
}))
vi.mock('@/components/trading/GttTab', () => ({ default: () => null }))
vi.mock('@/utils/toast', () => ({
  showToast: { error: vi.fn(), success: vi.fn(), info: vi.fn() },
}))

import OrderBook from './OrderBook'

function order(fields: Partial<Order>): Order {
  return {
    symbol: 'SBIN',
    exchange: 'NSE',
    action: 'SELL',
    quantity: 1,
    price: 0,
    trigger_price: 0,
    pricetype: 'LIMIT',
    product: 'CNC',
    orderid: '1',
    order_status: 'open',
    timestamp: '2026-12-01 11:10:44',
    ...fields,
  } as Order
}

const SL_M = order({
  symbol: 'NIFTY29DEC26FUT',
  exchange: 'NFO',
  quantity: 65,
  trigger_price: 25664.9,
  pricetype: 'SL-M',
  product: 'NRML',
  orderid: '26120140244658',
  order_status: 'trigger pending',
})

const SL = order({
  symbol: 'BANKNIFTY29DEC26FUT',
  exchange: 'NFO',
  quantity: 30,
  price: 57010,
  trigger_price: 57000,
  pricetype: 'SL',
  product: 'NRML',
  orderid: '26120140244700',
  // One broker reports the status with an underscore.
  order_status: 'trigger_pending' as Order['order_status'],
})

const LIMIT = order({ price: 1141.55, orderid: '26120140196425', order_status: 'open' })

const DONE = order({
  symbol: 'TCS',
  price: 2570.4,
  orderid: '26120140196820',
  order_status: 'complete',
})

const STATS: OrderStats = {
  total_buy_orders: 0,
  total_sell_orders: 4,
  total_completed_orders: 1,
  total_open_orders: 1,
  total_rejected_orders: 0,
  total_trigger_pending_orders: 2,
}

async function renderOrderBook(orders: Order[], statistics: OrderStats = STATS) {
  mocks.getOrders.mockResolvedValue({ status: 'success', data: { orders, statistics } })
  render(<OrderBook />)
  await screen.findByText(orders[0].symbol)
}

function rowOf(symbol: string) {
  const row = screen.getByText(symbol).closest('tr')
  if (!row) throw new Error(`no row for ${symbol}`)
  return within(row)
}

function openCardFigure() {
  const label = screen.getByText('Open', { selector: '[data-slot="card-description"]' })
  const header = label.closest('[data-slot="card-header"]')
  if (!header) throw new Error('no Open card')
  return header.querySelector('[data-slot="card-title"]')
}

describe('OrderBook stop-loss orders', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mocks.getQuotes.mockResolvedValue({ status: 'error' })
  })

  it('offers Cancel and Modify on an SL-M order waiting for its trigger', async () => {
    await renderOrderBook([SL_M, LIMIT, DONE])

    const row = rowOf(SL_M.symbol)
    expect(row.getByRole('button', { name: `Cancel order ${SL_M.orderid}` })).toBeInTheDocument()
    expect(row.getByRole('button', { name: `Modify order for ${SL_M.symbol}` })).toBeInTheDocument()
  })

  it('offers them on an SL order whose status is spelt with an underscore', async () => {
    await renderOrderBook([SL, LIMIT])

    const row = rowOf(SL.symbol)
    expect(row.getByRole('button', { name: `Cancel order ${SL.orderid}` })).toBeInTheDocument()
    expect(row.getByRole('button', { name: `Modify order for ${SL.symbol}` })).toBeInTheDocument()
    expect(row.getByText('trigger pending')).toBeInTheDocument()
  })

  it('shows the status as trigger pending, not as open', async () => {
    await renderOrderBook([SL_M, LIMIT])

    expect(rowOf(SL_M.symbol).getByText('trigger pending')).toBeInTheDocument()
    expect(rowOf(SL_M.symbol).queryByText('open')).not.toBeInTheDocument()
    expect(rowOf(LIMIT.symbol).getByText('open')).toBeInTheDocument()
  })

  it('still offers nothing on a completed order', async () => {
    await renderOrderBook([SL_M, DONE])

    const row = rowOf(DONE.symbol)
    expect(row.queryByRole('button', { name: /Cancel order/ })).not.toBeInTheDocument()
    expect(row.queryByRole('button', { name: /Modify order/ })).not.toBeInTheDocument()
  })

  it('modifies the trigger price of an SL-M order', async () => {
    mocks.modifyOrder.mockResolvedValue({ status: 'success' })
    await renderOrderBook([SL_M])

    await userEvent.click(
      rowOf(SL_M.symbol).getByRole('button', { name: `Modify order for ${SL_M.symbol}` })
    )
    const trigger = await screen.findByLabelText('Trigger Price')
    expect(screen.queryByLabelText('Price')).not.toBeInTheDocument()
    await userEvent.clear(trigger)
    await userEvent.type(trigger, '25600')
    await userEvent.click(screen.getByRole('button', { name: 'Modify Order' }))

    expect(mocks.modifyOrder).toHaveBeenCalledWith(SL_M.orderid, {
      symbol: SL_M.symbol,
      exchange: SL_M.exchange,
      action: SL_M.action,
      product: SL_M.product,
      pricetype: 'SL-M',
      quantity: 65,
      trigger_price: 25600,
    })
  })

  it('cancels an SL-M order', async () => {
    mocks.cancelOrder.mockResolvedValue({ status: 'success' })
    await renderOrderBook([SL_M])

    await userEvent.click(
      rowOf(SL_M.symbol).getByRole('button', { name: `Cancel order ${SL_M.orderid}` })
    )
    expect(mocks.cancelOrder).toHaveBeenCalledWith(SL_M.orderid)
  })

  it('counts stop-loss orders in Cancel All and the Open card', async () => {
    await renderOrderBook([SL_M, SL, LIMIT, DONE])

    expect(openCardFigure()).toHaveTextContent('3')

    await userEvent.click(screen.getByRole('button', { name: 'Cancel All' }))
    expect(await screen.findByText(/This will cancel all 3 open orders/)).toBeInTheDocument()
  })

  it('keeps a broker that already counts them as open at its own figure', async () => {
    const { total_trigger_pending_orders: _, ...brokerStats } = STATS
    await renderOrderBook([SL_M, LIMIT], { ...brokerStats, total_open_orders: 2 })

    expect(openCardFigure()).toHaveTextContent('2')
  })
})
