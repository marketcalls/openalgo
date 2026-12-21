import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { DockOrder, DockPosition } from './blotter'
import {
  cancelDockOrder,
  closeAllDockPositions,
  closeDockPosition,
  type OrderActionContext,
} from './orderActions'

const fake = vi.hoisted(() => ({
  api: { cancelOrder: vi.fn(), closePosition: vi.fn(), closeAllPositions: vi.fn() },
  toast: { success: vi.fn(), warning: vi.fn(), error: vi.fn() },
}))
vi.mock('@/api/trading', () => ({ tradingApi: fake.api }))
vi.mock('@/utils/toast', () => ({ showToast: fake.toast }))

const order = { orderid: '42', symbol: 'SBIN', exchange: 'NSE' } as DockOrder
const position = { symbol: 'SBIN', exchange: 'NSE', product: 'MIS', quantity: 10 } as DockPosition
const ctx = (over: Partial<OrderActionContext> = {}): OrderActionContext => ({
  appMode: 'live',
  refuse: vi.fn(() => false),
  refresh: vi.fn(),
  ...over,
})

beforeEach(() => {
  vi.clearAllMocks()
  fake.api.cancelOrder.mockResolvedValue({ status: 'success' })
  fake.api.closePosition.mockResolvedValue({ status: 'success' })
  fake.api.closeAllPositions.mockResolvedValue({ status: 'success' })
})

describe('the dock order actions', () => {
  it('cancel sends the order id and reports success', async () => {
    const c = ctx()
    expect(await cancelDockOrder(order, c)).toBe(true)
    expect(fake.api.cancelOrder).toHaveBeenCalledWith('42')
    expect(c.refresh).toHaveBeenCalled()
  })

  it('close sends symbol, exchange and product to the square-off route', async () => {
    expect(await closeDockPosition(position, ctx())).toBe(true)
    expect(fake.api.closePosition).toHaveBeenCalledWith('SBIN', 'NSE', 'MIS')
  })

  it('sends nothing while trading is locked', async () => {
    const c = ctx({ refuse: vi.fn(() => true) })
    expect(await cancelDockOrder(order, c)).toBe(false)
    expect(await closeDockPosition(position, c)).toBe(false)
    expect(fake.api.cancelOrder).not.toHaveBeenCalled()
    expect(fake.api.closePosition).not.toHaveBeenCalled()
  })

  it('leaves analyzer outcomes to the global analyzer toast', async () => {
    fake.api.closePosition.mockResolvedValue({ status: 'error', message: 'No position' })
    expect(await closeDockPosition(position, ctx({ appMode: 'analyzer' }))).toBe(false)
    expect(fake.toast.error).not.toHaveBeenCalled()
    expect(await closeDockPosition(position, ctx({ appMode: 'live' }))).toBe(false)
    expect(fake.toast.error).toHaveBeenCalledWith('No position', 'orders')
  })

  it('warns in plain English on partial close and returns false so reverse stays closed', async () => {
    fake.api.closePosition.mockResolvedValue({
      status: 'partial',
      orderid: 'C1',
      orderids: ['C1'],
      unsent_quantity: 195,
      uncertain_quantity: 1755,
    })
    const bigPos = { ...position, quantity: 3705 }
    expect(await closeDockPosition(bigPos, ctx())).toBe(false)
    expect(fake.toast.warning).toHaveBeenCalledWith(
      expect.stringContaining('Check the Order Book before placing again.'),
      'orders'
    )
    expect(fake.toast.warning.mock.calls[0][0]).not.toMatch(/207|HTTP/i)
    expect(fake.toast.error).not.toHaveBeenCalled()
  })

  it('warns cleanly when close all returns a partial sliced outcome', async () => {
    fake.api.closeAllPositions.mockResolvedValue({
      status: 'partial',
      orderids: ['A1'],
      unsent_quantity: 130,
    })
    await closeAllDockPositions(ctx())
    expect(fake.toast.warning).toHaveBeenCalledWith(
      expect.stringContaining('130 qty was not sent'),
      'orders'
    )
  })
})
