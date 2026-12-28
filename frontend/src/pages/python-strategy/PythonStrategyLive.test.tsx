import { Route, Routes } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { pythonStrategyApi } from '@/api/python-strategy'
import { act, render, screen, userEvent, waitFor, within } from '@/test/test-utils'
import type { PythonStrategy, StrategyBook, StrategyBookLeg } from '@/types/python-strategy'
import PythonStrategyLive, { markLeg } from './PythonStrategyLive'

vi.mock('@/api/python-strategy', () => ({
  pythonStrategyApi: { getStrategy: vi.fn(), getStrategyBook: vi.fn() },
}))
const prices = vi.hoisted(() => ({ ltp: null as number | null }))
vi.mock('@/hooks/useLivePrice', () => ({
  useLivePrice: (items: { ltp: number | null }[]) => ({
    data: items.map((item) => ({ ...item, ltp: prices.ltp ?? item.ltp })),
  }),
}))
const events = vi.hoisted(() => ({ order: () => {} }))
vi.mock('@/hooks/useOrderEventRefresh', () => ({
  useOrderEventRefresh: (refresh: () => void) => {
    events.order = refresh
  },
}))

const api = vi.mocked(pythonStrategyApi)

const leg = (over: Partial<StrategyBookLeg> = {}): StrategyBookLeg => ({
  symbol: 'NIFTY29DEC2625400CE',
  exchange: 'NFO',
  product: 'NRML',
  quantity: -75,
  average_price: 100,
  ltp: 90,
  multiplier: 1,
  unrealized: 750,
  today_realized: 0,
  closed_at_broker: false,
  broker_quantity: null,
  working_exits: [{ orderid: '7', kind: 'stop', trigger_price: 132, price: 0, quantity: 75 }],
  ...over,
})

const book = (over: Partial<StrategyBook> = {}): StrategyBook => ({
  shares_name: false,
  today_realized: -200,
  unrealized: 750,
  today_total: 550,
  open_legs: 1,
  unpriced_legs: 0,
  unmatched_legs: 0,
  mode: 'live',
  undecided_legs: 0,
  legs: [leg()],
  orders: [],
  trades: [],
  ...over,
})

function renderPage(answer: StrategyBook | Error) {
  api.getStrategy.mockResolvedValue({ id: 's1', name: 'Bot', status: 'running' } as PythonStrategy)
  if (answer instanceof Error) api.getStrategyBook.mockRejectedValue(answer)
  else api.getStrategyBook.mockResolvedValue(answer)
  window.history.pushState(null, '', '/python/s1/live')
  return render(
    <Routes>
      <Route path="/python/:strategyId/live" element={<PythonStrategyLive />} />
    </Routes>
  )
}

beforeEach(() => {
  api.getStrategy.mockReset()
  api.getStrategyBook.mockReset()
  prices.ltp = null
})

describe('PythonStrategyLive', () => {
  it('names the mode its figures are of, and a record that counts in both', async () => {
    renderPage(book({ mode: 'sandbox', undecided_legs: 1 }))
    expect(await screen.findByText(/^Sandbox/)).toBeInTheDocument()
    expect(screen.getByText(/counted in both until you say on the Positions page/)).toBeVisible()
  })

  it('shows the P&L, the leg and its stop at the broker', async () => {
    renderPage(book())
    expect(await screen.findByText('+550.00')).toBeInTheDocument()
    const row = screen.getByText('NIFTY29DEC2625400CE').closest('tr') as HTMLElement
    expect(within(row).getByText('SELL')).toBeInTheDocument()
    expect(within(row).getByText('132.00')).toBeInTheDocument()
    expect(within(row).getByText('+750.00')).toBeInTheDocument()
  })

  it('moves the totals with the live price, not only the leg', async () => {
    prices.ltp = 110
    renderPage(book())
    expect(await screen.findByText('-950.00')).toBeInTheDocument()
    expect(screen.getAllByText('-750.00')).toHaveLength(2)
  })

  it('says when an open leg has no stop at the broker, or one for part of it', async () => {
    renderPage(
      book({
        legs: [
          leg({ working_exits: [] }),
          leg({
            symbol: 'NIFTY29DEC2625400PE',
            working_exits: [
              { orderid: '8', kind: 'stop', trigger_price: 140, price: 0, quantity: 50 },
            ],
          }),
        ],
      })
    )
    expect(await screen.findByText('None from this strategy')).toBeInTheDocument()
    expect(screen.getByText('for 50')).toBeInTheDocument()
  })

  it('names a leg the account does not hold and counts nothing for it', async () => {
    prices.ltp = 40
    renderPage(book({ legs: [leg({ closed_at_broker: true, ltp: null, unrealized: 0 })] }))
    expect(await screen.findByText(/this position is not in the account/)).toBeInTheDocument()
    expect(screen.getByText('not in account')).toBeInTheDocument()
    expect(screen.getAllByText('-200.00')).toHaveLength(2)
  })

  it('names a leg whose record claims more than the broker holds', async () => {
    renderPage(book({ legs: [leg({ broker_quantity: -50 })] }))
    expect(await screen.findByText(/more than the -50 the broker holds/)).toBeInTheDocument()
  })

  it('reads once for a burst of order events, five seconds after the last read', async () => {
    renderPage(book())
    await screen.findByText('+550.00')
    vi.useFakeTimers()
    try {
      const before = api.getStrategyBook.mock.calls.length
      for (let i = 0; i < 5; i++) events.order()
      await vi.advanceTimersByTimeAsync(1_600)
      expect(api.getStrategyBook).toHaveBeenCalledTimes(before)
      await vi.advanceTimersByTimeAsync(3_900)
      expect(api.getStrategyBook).toHaveBeenCalledTimes(before + 1)
    } finally {
      vi.useRealTimers()
    }
  })

  it('does not read again while a read is still waiting for the broker', async () => {
    renderPage(book())
    await screen.findByText('+550.00')
    vi.useFakeTimers()
    try {
      api.getStrategyBook.mockReturnValue(new Promise(() => {}))
      const before = api.getStrategyBook.mock.calls.length
      events.order()
      await vi.advanceTimersByTimeAsync(5_000)
      events.order()
      await vi.advanceTimersByTimeAsync(6_000)
      expect(api.getStrategyBook).toHaveBeenCalledTimes(before + 1)
    } finally {
      vi.useRealTimers()
    }
  })

  it('leaves five seconds between an event read and the next regular one', async () => {
    vi.useFakeTimers()
    try {
      renderPage(book())
      await vi.advanceTimersByTimeAsync(7_000)
      events.order()
      await vi.advanceTimersByTimeAsync(2_500)
      expect(api.getStrategyBook).toHaveBeenCalledTimes(2)
      await vi.advanceTimersByTimeAsync(4_000)
      expect(api.getStrategyBook).toHaveBeenCalledTimes(2)
      await vi.advanceTimersByTimeAsync(7_000)
      expect(api.getStrategyBook).toHaveBeenCalledTimes(3)
    } finally {
      vi.useRealTimers()
    }
  })

  it('drops an answer that was asked for before the trader left the page and came back', async () => {
    const answers: ((value: StrategyBook) => void)[] = []
    renderPage(book())
    await screen.findByText('+550.00')
    api.getStrategyBook.mockImplementation(() => new Promise((resolve) => answers.push(resolve)))
    const open = (id: string) =>
      act(() => {
        window.history.pushState(null, '', `/python/${id}/live`)
        window.dispatchEvent(new PopStateEvent('popstate'))
      })
    open('s2')
    open('s3')
    open('s2')
    await waitFor(() => expect(answers).toHaveLength(3))
    await act(async () => answers[0](book({ today_total: 111 })))
    expect(screen.queryByText('+111.00')).not.toBeInTheDocument()
    expect(screen.queryByText('+550.00')).not.toBeInTheDocument()
    await act(async () => answers[2](book({ legs: [leg({ symbol: 'NEWEST' })] })))
    expect(screen.getByText('NEWEST')).toBeInTheDocument()
  })

  it('leaves a leg of unknown contract size out and says so', async () => {
    renderPage(book({ legs: [leg({ multiplier: 0, ltp: null, unrealized: 0 })] }))
    expect(await screen.findByText(/not counted: 1/)).toBeInTheDocument()
  })

  it('values a contract by its multiplier', () => {
    expect(markLeg(leg({ multiplier: 0.01 }), 90).unrealized).toBeCloseTo(7.5)
  })

  it('warns that a shared name mixes two strategies', async () => {
    renderPage(book({ shares_name: true }))
    expect(
      await screen.findByText(/on the Strategies page, has this same name/)
    ).toBeInTheDocument()
  })

  it('says why nothing is shown when the book cannot be read', async () => {
    renderPage(new Error('Check that you are logged in to your broker.'))
    expect(
      await screen.findByText('Check that you are logged in to your broker.')
    ).toBeInTheDocument()
  })

  it('lists the orders and trades of this strategy', async () => {
    const order = {
      symbol: 'NIFTY29DEC2625400CE',
      exchange: 'NFO',
      product: 'NRML' as const,
      action: 'SELL' as const,
      quantity: 75,
      orderid: '42',
      timestamp: '10:05:01',
    }
    renderPage(
      book({
        orders: [
          { ...order, price: 0, trigger_price: 0, pricetype: 'MARKET', order_status: 'complete' },
        ],
        trades: [{ ...order, average_price: 100, trade_value: 7500 }],
      })
    )
    await userEvent.click(await screen.findByRole('tab', { name: 'Orders (1)' }))
    expect(screen.getByText('complete')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('tab', { name: 'Trades (1)' }))
    expect(screen.getByText('42')).toBeInTheDocument()
  })
})

describe('markLeg', () => {
  it('leaves a closed leg and a leg without a price alone', () => {
    const flat = leg({ quantity: 0, unrealized: 0 })
    expect(markLeg(flat, 50)).toBe(flat)
    const open = leg()
    expect(markLeg(open, 0)).toBe(open)
    expect(markLeg(open, 80).unrealized).toBe(1500)
  })
})
