/**
 * The quantity box of the modify ticket. The browser refuses to submit a form
 * whose number is off its step, so a fraction of a coin needs a box that takes
 * one, or not even the price of its order can be changed.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest'
import { useThemeStore } from '@/stores/themeStore'
import { render, screen, userEvent, waitFor } from '@/test/test-utils'
import type { DockOrder } from './blotter'
import { ModifyOrderDialog } from './ModifyOrderDialog'

const order: DockOrder = {
  orderid: 'O1',
  symbol: 'CLUSDFUT',
  exchange: 'CRYPTO',
  action: 'BUY',
  product: 'NRML',
  pricetype: 'LIMIT',
  order_status: 'open',
  quantity: 0.05,
  price: 60,
  trigger_price: 0,
  timestamp: '',
} as DockOrder

function open(changes: Partial<DockOrder> = {}) {
  const onSubmit = vi.fn(async () => true)
  render(
    <ModifyOrderDialog
      order={{ ...order, ...changes }}
      onOpenChange={vi.fn()}
      onSubmit={onSubmit}
    />
  )
  return { onSubmit, quantity: screen.getByLabelText<HTMLInputElement>('Quantity') }
}

describe('ModifyOrderDialog', () => {
  beforeEach(() => useThemeStore.setState({ appMode: 'analyzer' }))

  it('takes a fraction of a coin in analyzer mode', async () => {
    const { onSubmit, quantity } = open()
    expect(quantity.validity.valid).toBe(true)
    await userEvent.clear(quantity)
    await userEvent.type(quantity, '0.03')
    expect(quantity.validity.valid).toBe(true)
    await userEvent.click(screen.getByRole('button', { name: 'Modify' }))
    await waitFor(() => expect(onSubmit).toHaveBeenCalled())
    expect(onSubmit).toHaveBeenCalledWith(
      expect.objectContaining({ orderid: 'O1' }),
      expect.objectContaining({ quantity: 0.03, price: 60 })
    )
  })

  it('asks for whole quantities on an Indian order and in live mode, as before', () => {
    const indian = open({ exchange: 'NFO', quantity: 75 })
    expect([indian.quantity.step, indian.quantity.min]).toEqual(['1', '1'])
  })

  it('leaves the live ticket as it was', () => {
    useThemeStore.setState({ appMode: 'live' })
    const { quantity } = open()
    expect([quantity.step, quantity.min]).toEqual(['1', '1'])
  })
})
