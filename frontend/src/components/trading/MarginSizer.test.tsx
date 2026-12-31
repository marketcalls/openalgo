import { expect, it, vi } from 'vitest'
import { fireEvent, render, screen, userEvent } from '@/test/test-utils'
import { MarginSizer } from './MarginSizer'

vi.mock('@/api/client', () => ({ webClient: { get: async () => ({ data: { leverage: 2 } }) } }))
vi.mock('@/api/trading', () => ({
  tradingApi: {
    getFunds: async () => ({
      status: 'success',
      data: { availablecash: 100000, futures_available_usdt: 100 },
    }),
  },
}))
it('only applies a futures wallet allocation on request', async () => {
  const apply = vi.fn()
  render(<MarginSizer apiKey="demo" step={0.001} price={10000} futures apply={apply} />)
  await userEvent.click(screen.getByText('Load balance'))
  expect(await screen.findByText('Use quantity 0.005')).toBeInTheDocument()
  fireEvent.change(screen.getByRole('slider'), { target: { value: '55' } })
  expect(screen.getByLabelText('Allocation percent')).toHaveValue(55)
  expect(apply).not.toHaveBeenCalled()
  await userEvent.click(screen.getByText('Use quantity 0.011'))
  expect(apply).toHaveBeenCalledWith(0.011)
})
