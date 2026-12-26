import { expect, it, vi } from 'vitest'
import { fireEvent, render, screen, userEvent } from '@/test/test-utils'
import { ModifyOrderDialog } from './ModifyOrderDialog'

vi.mock('@/stores/authStore', () => ({ useAuthStore: () => ({ apiKey: 'demo' }) }))
vi.mock('@/api/client', () => ({
  apiClient: { post: async () => ({ data: { data: { lotsize: 0.001 } } }) },
}))
it('checks the symbol step and preserves the modified quantity', async () => {
  const order = {
    symbol: 'BTCUSDFUT',
    exchange: 'CRYPTO',
    orderid: 'demo',
    quantity: 0.01,
    action: 'BUY',
    product: 'NRML',
    pricetype: 'LIMIT',
    price: 100,
    trigger_price: 0,
    order_status: 'open',
    timestamp: '',
  }
  const submit = vi.fn(async () => true)
  render(<ModifyOrderDialog order={order} onOpenChange={() => {}} onSubmit={submit} />)
  await screen.findByText('Quantity step: 0.001')
  const button = screen.getByRole('button', { name: 'Modify' })
  const input = screen.getByLabelText('Quantity')
  fireEvent.change(input, { target: { value: '0.0025' } })
  expect(button).toBeDisabled()
  fireEvent.change(input, { target: { value: '0.005' } })
  await userEvent.click(button)
  expect(submit).toHaveBeenCalledWith(order, expect.objectContaining({ quantity: 0.005 }))
})
