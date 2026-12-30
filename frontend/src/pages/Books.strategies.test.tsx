/** Which strategy sent an order, as the Order Book and the Trade Book show and filter by it. */

import { act } from '@testing-library/react'
import type { ComponentType } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { render, screen, userEvent, waitFor, within } from '@/test/test-utils'
import type { Order, OrderOrigin, Trade } from '@/types/trading'

const mocks = vi.hoisted(() => ({
  getOrders: vi.fn(),
  getTrades: vi.fn(),
  getOrderStrategies: vi.fn(),
  cancelAllOrders: vi.fn(),
  isCrypto: false,
  modeChanged: () => {},
}))

vi.mock('@/api/trading', () => ({ tradingApi: mocks }))
vi.mock('@/stores/authStore', () => ({
  useAuthStore: () => ({ apiKey: 'test-api-key', user: { broker: 'zerodha' } }),
}))
vi.mock('@/stores/themeStore', () => ({
  onModeChange: (listener: () => void) => {
    mocks.modeChanged = listener
    return () => {}
  },
}))
vi.mock('@/hooks/useOrderEventRefresh', () => ({ useOrderEventRefresh: () => {} }))
vi.mock('@/hooks/useSupportedExchanges', () => ({
  useSupportedExchanges: () => ({ isCrypto: mocks.isCrypto }),
}))
vi.mock('@/components/trading/GttTab', () => ({ default: () => null }))
vi.mock('@/utils/toast', () => ({
  showToast: { error: vi.fn(), success: vi.fn(), info: vi.fn() },
}))

import OrderBook from './OrderBook'
import TradeBook from './TradeBook'

const order = (orderid: string, symbol: string, fields: Partial<Order> = {}): Order => ({
  symbol,
  exchange: 'NSE',
  action: 'BUY',
  quantity: 1,
  price: 100,
  trigger_price: 0,
  pricetype: 'LIMIT',
  product: 'CNC',
  orderid,
  order_status: 'complete',
  timestamp: '2026-12-30 11:10:44',
  ...fields,
})

const trade = (orderid: string, symbol: string): Trade => ({
  symbol,
  exchange: 'NSE',
  action: 'BUY',
  quantity: 1,
  average_price: 100,
  trade_value: 100,
  product: 'CNC',
  orderid,
  timestamp: '2026-12-30 11:10:44',
})

const sentBy = (orderid: string, name: string, manual = false): OrderOrigin => ({
  orderid,
  strategy: name,
  name,
  manual,
})

const ORIGINS = [
  sentBy('1', 'EMA Cross'),
  sentBy('2', 'Option Seller'),
  sentBy('3', 'Charts', true),
]

const answered = (orders = ORIGINS, mode = 'live', matched = true) => ({
  status: 'success',
  mode,
  matched,
  orders,
})

const ORDERS = [
  order('1', 'SBIN'),
  order('2', 'TCS', { order_status: 'open' }),
  order('3', 'INFY', { action: 'SELL', order_status: 'rejected' }),
  order('4', 'ITC', { order_status: 'open' }),
]
const TRADES = [trade('1', 'SBIN'), trade('2', 'TCS'), trade('3', 'INFY'), trade('4', 'ITC')]

const STATISTICS = {
  total_buy_orders: 91,
  total_sell_orders: 92,
  total_completed_orders: 93,
  total_open_orders: 94,
  total_rejected_orders: 95,
}

function booksAre(orders: Order[], trades: Trade[], mode?: 'live' | 'analyze') {
  mocks.getOrders.mockResolvedValue({
    status: 'success',
    mode,
    data: { orders, statistics: STATISTICS },
  })
  mocks.getTrades.mockResolvedValue({ status: 'success', mode, data: trades })
}

const rowOf = (symbol: string) => screen.getByText(symbol).closest('tr') as HTMLElement
const symbolsShown = () =>
  ['SBIN', 'TCS', 'INFY', 'ITC'].filter((symbol) => screen.queryByText(symbol) !== null)
const textOf = (blob: Blob) =>
  new Promise<string>((resolve) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result))
    reader.readAsText(blob)
  })
const countOf = (label: string) => screen.getByText(label).nextElementSibling?.textContent

async function chooseStrategies(...names: string[]) {
  const user = userEvent.setup()
  await user.click(screen.getByRole('button', { name: /filters/i }))
  const dialog = await screen.findByRole('dialog')
  for (const name of names) await user.click(within(dialog).getByRole('button', { name }))
  await user.click(within(dialog).getByRole('button', { name: 'Done' }))
}

/** Opens a book and waits until every order in it has its strategy, or is called Manual. */
async function open(Book: ComponentType) {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  render(<Book />)
  await screen.findByText('EMA Cross')
  await act(() => vi.advanceTimersByTimeAsync(2100))
}

beforeEach(() => {
  vi.clearAllMocks()
  mocks.isCrypto = false
  booksAre(ORDERS, TRADES)
  mocks.getOrderStrategies.mockResolvedValue(answered())
})

afterEach(() => {
  vi.useRealTimers()
})

describe.each([
  ['Order Book', OrderBook, 'orders'],
  ['Trade Book', TradeBook, 'trades'],
] as const)('%s', (_name, Book, what) => {
  it('names who sent each order and filters by nothing until asked to', async () => {
    await open(Book)

    expect(await within(await screen.findByRole('table')).findByText('EMA Cross')).toBeVisible()
    expect(within(rowOf('SBIN')).getByText('EMA Cross')).toBeInTheDocument()
    expect(within(rowOf('INFY')).getByText('Charts')).toBeInTheDocument()
    expect(within(rowOf('ITC')).getByText('Manual')).toBeInTheDocument()
    expect(symbolsShown()).toEqual(['SBIN', 'TCS', 'INFY', 'ITC'])
    expect(screen.queryByText('Active Filters:')).toBeNull()
    expect(mocks.getOrderStrategies).toHaveBeenCalledWith(
      'live',
      ['1', '2', '3', '4'],
      what === 'trades'
    )
  })

  it('shows the orders of the strategies chosen, and all of them once cleared', async () => {
    await open(Book)

    await chooseStrategies('EMA Cross', 'Manual')
    expect(symbolsShown()).toEqual(['SBIN', 'ITC'])

    await userEvent.click(screen.getByRole('button', { name: /clear/i }))
    expect(symbolsShown()).toEqual(['SBIN', 'TCS', 'INFY', 'ITC'])
  })

  it('asks for the mode the book was read in and forgets the names of the other', async () => {
    render(<Book />)
    await screen.findByText('EMA Cross')

    let answer = (_: unknown) => {}
    mocks.getOrderStrategies.mockReturnValue(
      new Promise((resolve) => {
        answer = resolve
      })
    )
    booksAre(ORDERS, TRADES, 'analyze')
    act(() => mocks.modeChanged())

    await waitFor(() =>
      expect(mocks.getOrderStrategies).toHaveBeenLastCalledWith(
        'sandbox',
        ['1', '2', '3', '4'],
        what === 'trades'
      )
    )
    await waitFor(() => expect(screen.queryByText('EMA Cross')).toBeNull())
    await act(async () => answer(answered([sentBy('1', 'Sandbox one')], 'sandbox')))
    expect(within(rowOf('SBIN')).getByText('Sandbox one')).toBeInTheDocument()
  })

  it('keeps a filter on a strategy whose name changes when another gets the same one', async () => {
    const seventh = { ...sentBy('1', 'Breakout'), strategy: 'OpenAlgo Routine 7' }
    mocks.getOrderStrategies.mockResolvedValue(answered([seventh, sentBy('3', 'Charts', true)]))
    vi.useFakeTimers({ shouldAdvanceTime: true })
    render(<Book />)
    await screen.findByText('Breakout')
    await act(() => vi.advanceTimersByTimeAsync(2100))
    await chooseStrategies('Breakout')
    expect(symbolsShown()).toEqual(['SBIN'])

    mocks.getOrderStrategies.mockResolvedValue(
      answered([
        { ...seventh, name: 'Breakout (OpenAlgo Routine 7)' },
        { ...sentBy('2', 'Breakout (OpenAlgo Routine 8)'), strategy: 'OpenAlgo Routine 8' },
      ])
    )
    await userEvent.click(screen.getByRole('button', { name: /refresh/i }))

    const chipAndRow = await screen.findAllByText('Breakout (OpenAlgo Routine 7)')
    expect(chipAndRow).toHaveLength(2)
    expect(symbolsShown()).toEqual(['SBIN'])
  })

  it('keeps every order and says so when the strategies cannot be read', async () => {
    mocks.getOrderStrategies.mockRejectedValue(new Error('down'))
    render(<Book />)

    expect(
      await screen.findByText(new RegExp(`strategies behind these ${what} could not be read`))
    ).toBeVisible()
    expect(symbolsShown()).toEqual(['SBIN', 'TCS', 'INFY', 'ITC'])
    expect(screen.queryByText('Manual')).toBeNull()
  })

  it('hides no order a filter cannot judge after a failed refresh', async () => {
    await open(Book)
    await chooseStrategies('EMA Cross')

    mocks.getOrderStrategies.mockRejectedValue(new Error('down'))
    booksAre([...ORDERS, order('5', 'WIPRO')], [...TRADES, trade('5', 'WIPRO')])
    await userEvent.click(screen.getByRole('button', { name: /refresh/i }))

    expect(await screen.findByText('WIPRO')).toBeInTheDocument()
    expect(symbolsShown()).toEqual(['SBIN'])
    expect(await screen.findByText(/of every strategy may be shown/)).toBeVisible()
  })

  it('asks once more about a new order before it calls it Manual', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    render(<Book />)
    await screen.findByText('EMA Cross')
    expect(within(rowOf('ITC')).getByText('Reading the strategy')).toBeInTheDocument()
    await act(() => vi.advanceTimersByTimeAsync(2100))
    expect(within(rowOf('ITC')).getByText('Manual')).toBeInTheDocument()
    mocks.getOrderStrategies.mockClear()

    booksAre([...ORDERS, order('5', 'WIPRO')], [...TRADES, trade('5', 'WIPRO')])
    for (const asked of [1, 2]) {
      act(() => mocks.modeChanged())
      await screen.findByText('WIPRO')
      await waitFor(() => expect(mocks.getOrderStrategies).toHaveBeenCalledTimes(asked))
      await act(() => vi.advanceTimersByTimeAsync(300))
      expect(within(rowOf('WIPRO')).getByText('Reading the strategy')).toBeInTheDocument()
    }

    mocks.getOrderStrategies.mockResolvedValue(answered([...ORIGINS, sentBy('5', 'Late one')]))
    await act(() => vi.advanceTimersByTimeAsync(2100))
    expect(within(rowOf('WIPRO')).getByText('Late one')).toBeInTheDocument()

    await act(() => vi.advanceTimersByTimeAsync(10_000))
    expect(mocks.getOrderStrategies).toHaveBeenCalledTimes(3)
  })

  it('takes order ids that come as numbers', async () => {
    const [first] = ORDERS
    booksAre(
      [{ ...first, orderid: 1 as unknown as string }],
      [{ ...TRADES[0], orderid: 1 as unknown as string }]
    )
    render(<Book />)

    expect(await screen.findByText('EMA Cross')).toBeInTheDocument()
    expect(mocks.getOrderStrategies).toHaveBeenCalledWith('live', ['1'], what === 'trades')
  })

  it('has a header for every cell, with products and without', async () => {
    for (const isCrypto of [false, true]) {
      mocks.isCrypto = isCrypto
      const { unmount } = render(<Book />)
      await screen.findByText('EMA Cross')
      expect(rowOf('SBIN').children).toHaveLength(screen.getAllByRole('columnheader').length)
      unmount()
    }
  })

  it('writes the strategy as the last column of the export', async () => {
    const saved: Blob[] = []
    vi.stubGlobal('URL', { ...URL, createObjectURL: (blob: Blob) => saved.push(blob) && 'blob:' })
    URL.revokeObjectURL = () => {}
    await open(Book)
    await userEvent.click(screen.getByRole('button', { name: /export/i }))

    const lines = (await textOf(saved[0])).split('\n').map((line) => line.split(',').at(-1))
    expect(lines[0]).toBe('Strategy')
    expect(lines.slice(1).sort()).toEqual(['Charts', 'EMA Cross', 'Manual', 'Option Seller'])
    vi.unstubAllGlobals()
  })
})

describe('Order Book', () => {
  it('counts the orders of the strategies chosen, and those of the server without a choice', async () => {
    await open(OrderBook)
    expect(countOf('Buy Orders')).toBe('91')

    await chooseStrategies('Charts', 'Manual')
    expect(
      ['Buy Orders', 'Sell Orders', 'Completed', 'Rejected'].map((label) => countOf(label))
    ).toEqual(['1', '1', '0', '1'])
  })

  it('says that Cancel All reaches the orders a filter hides', async () => {
    await open(OrderBook)
    const user = userEvent.setup()

    await user.click(screen.getByRole('button', { name: 'Cancel All' }))
    expect(await screen.findByText(/cancel all 2 open orders\. This action/)).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Keep Orders' }))

    await chooseStrategies('Option Seller')
    await user.click(screen.getByRole('button', { name: 'Cancel All' }))
    expect(
      await screen.findByText(/cancel all 2 open orders, also the 1 your filters hide\./)
    ).toBeVisible()
  })
})

describe('Trade Book', () => {
  it('does not call trades Manual that a broker lists under another number', async () => {
    mocks.getOrderStrategies.mockResolvedValue(answered([], 'live', false))
    render(<TradeBook />)

    expect(await screen.findAllByText(/lists its trades under the exchange/)).toHaveLength(4)
    expect(screen.queryByText('Manual')).toBeNull()
    expect(symbolsShown()).toEqual(['SBIN', 'TCS', 'INFY', 'ITC'])
  })

  it('says that a filter chosen before does nothing for such trades', async () => {
    await open(TradeBook)
    await chooseStrategies('EMA Cross')
    expect(symbolsShown()).toEqual(['SBIN'])

    mocks.getOrderStrategies.mockResolvedValue(answered([], 'live', false))
    await userEvent.click(screen.getByRole('button', { name: /refresh/i }))
    expect(await screen.findByText(/The strategy filter hides nothing here/)).toBeVisible()
    expect(symbolsShown()).toEqual(['SBIN', 'TCS', 'INFY', 'ITC'])
  })
})
