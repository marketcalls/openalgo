/**
 * Stop-loss orders waiting for their trigger can be modified and cancelled.
 *
 * An SL or SL-M order rests in the exchange's Stop-Loss book until its
 * trigger price is touched. Several brokers report it as "trigger pending"
 * (one spells it "trigger_pending"); the sandbox and Zerodha report it as
 * "open". The table offered Cancel and Modify on "open" alone, so on those
 * brokers only LIMIT orders could be changed, and it painted the status it
 * did not know as "open", which hid why the buttons were gone. Cancel All
 * skipped those orders the same way.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest'
import { installBlobText } from '@/test/axiosAnswer'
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
  total_open_orders: 3,
  total_rejected_orders: 0,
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

  it('counts stop-loss orders in Cancel All', async () => {
    await renderOrderBook([SL_M, SL, LIMIT, DONE])

    await userEvent.click(screen.getByRole('button', { name: 'Cancel All' }))
    expect(await screen.findByText(/This will cancel all 3 open orders/)).toBeInTheDocument()
  })

  it('offers both on a stop-loss order the book reports as open', async () => {
    // The sandbox and Zerodha report an untriggered SL-M order as "open".
    const asOpen = { ...SL_M, order_status: 'open' as Order['order_status'] }
    await renderOrderBook([asOpen])

    const row = rowOf(asOpen.symbol)
    expect(row.getByText('open')).toBeInTheDocument()
    expect(row.getByRole('button', { name: `Cancel order ${asOpen.orderid}` })).toBeInTheDocument()
    expect(
      row.getByRole('button', { name: `Modify order for ${asOpen.symbol}` })
    ).toBeInTheDocument()
  })
})

describe('OrderBook executions', () => {
  it('shows a partial fill, confirmed cancellation and average alongside the original limit price', async () => {
    const partial = order({
      quantity: 100,
      filled_quantity: 40,
      cancelled_quantity: 60,
      average_price: 251.5,
      price: 252,
      order_status: 'cancelled',
    })
    await renderOrderBook([partial])

    const row = rowOf(partial.symbol)
    expect(row.getByText('40 / 100 filled')).toBeVisible()
    expect(row.getByText('60 cancelled')).toBeVisible()
    expect(row.getByText(/Avg.*251\.50/)).toBeVisible()
    expect(row.getByText(/252\.00/)).toBeVisible()
    expect(row.getByText('cancelled')).toBeVisible()
    expect(row.queryByRole('button', { name: /Cancel order/ })).not.toBeInTheDocument()
  })

  it('exports confirmed execution fields and leaves missing fields empty', async () => {
    installBlobText()
    const create = vi.fn((_blob: Blob) => 'blob:orderbook')
    vi.stubGlobal(
      'URL',
      class extends URL {
        static createObjectURL = create
        static revokeObjectURL = vi.fn()
      }
    )
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    try {
      await renderOrderBook([
        order({
          symbol: 'PARTIAL',
          quantity: 100,
          filled_quantity: 40,
          cancelled_quantity: 60,
          average_price: 251.5,
        }),
        order({ symbol: 'UNKNOWN', orderid: '2' }),
        order({ symbol: 'ZERO', orderid: '3', filled_quantity: 0 }),
      ])
      await userEvent.click(screen.getByRole('button', { name: 'Export' }))
      expect(click).toHaveBeenCalledOnce()
      const lines = (await create.mock.calls[0][0].text()).split('\n')
      expect(lines[0]).toMatch(/,Filled Qty,Cancelled Qty,Average Execution Price$/)
      expect(lines.find((line) => line.startsWith('PARTIAL,'))).toMatch(/,40,60,251\.5$/)
      expect(lines.find((line) => line.startsWith('UNKNOWN,'))).toMatch(/,,,$/)
      expect(lines.find((line) => line.startsWith('ZERO,'))).toMatch(/,0,,$/)
    } finally {
      click.mockRestore()
      vi.unstubAllGlobals()
    }
  })

  it('distinguishes a confirmed zero fill from an omitted fill count', async () => {
    const zero = order({ quantity: 100, filled_quantity: 0 })
    const unknown = order({ symbol: 'TCS', orderid: '2', quantity: 100, order_status: 'cancelled' })
    await renderOrderBook([zero, unknown])

    expect(rowOf(zero.symbol).getByText('0 / 100 filled')).toBeVisible()
    const row = rowOf(unknown.symbol)
    expect(row.getByText('100')).toBeVisible()
    expect(row.queryByText(/filled|\d+ cancelled|Avg/)).not.toBeInTheDocument()
  })
})
