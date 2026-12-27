/** Positions by strategy: the column, the grouping, the filter, and what Close says first. */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { PHONE_QUERY } from '@/lib/breakpoints'
import { act, render, screen, userEvent, waitFor, within } from '@/test/test-utils'
import type { Position, PositionStrategies, StrategyLeg } from '@/types/trading'

const mocks = vi.hoisted(() => ({
  getPositions: vi.fn(),
  closePosition: vi.fn(),
  closeAllPositions: vi.fn(),
  getPositionStrategies: vi.fn(),
  settleUndecidedStrategy: vi.fn(),
  isCrypto: false,
  refresh: () => {},
  switchMode: () => {},
}))

vi.mock('@/api/trading', () => ({ tradingApi: mocks }))
vi.mock('@/utils/toast', () => ({ showToast: { success: vi.fn(), error: vi.fn() } }))
vi.mock('@/stores/authStore', () => ({
  useAuthStore: () => ({ apiKey: 'test-api-key', user: { broker: 'zerodha' } }),
}))
vi.mock('@/stores/themeStore', () => ({
  onModeChange: (callback: () => void) => {
    mocks.switchMode = callback
    return () => {}
  },
}))
vi.mock('@/hooks/useLivePrice', () => ({
  useLivePrice: (positions: Position[]) => ({ data: positions, isLive: false, isPaused: false }),
}))
vi.mock('@/hooks/useOrderEventRefresh', () => ({
  useOrderEventRefresh: (refresh: () => void) => {
    mocks.refresh = refresh
  },
}))
vi.mock('@/hooks/usePageVisibility', () => ({
  usePageVisibility: () => ({ isVisible: true, wasHidden: false, timeSinceHidden: 0 }),
}))
vi.mock('@/hooks/useSupportedExchanges', () => ({
  useSupportedExchanges: () => ({ isCrypto: mocks.isCrypto }),
}))

import Positions from './Positions'

const PREFERENCES = 'openalgo_positions_prefs'

const position = (symbol: string, quantity: number, more: Partial<Position> = {}): Position => ({
  symbol,
  exchange: 'NSE',
  product: 'MIS',
  quantity,
  average_price: 800,
  ltp: 820,
  pnl: 3000,
  pnlpercent: 2.5,
  ...more,
})
const SBIN = position('SBIN', 150)
const INFY = position('INFY', -10, { pnl: -500 })
const TCS = position('TCS', 0, { average_price: 0, pnl: 700, pnlpercent: 0 })

const leg = (
  symbol: string,
  strategy: string,
  quantity: number,
  more: Partial<StrategyLeg> = {}
): StrategyLeg => ({
  symbol,
  exchange: 'NSE',
  product: 'MIS',
  strategy,
  name: strategy,
  manual: false,
  quantity,
  average_price: 810,
  today_realized_pnl: 0,
  confirmed: true,
  ...more,
})
// SBIN: EMA Cross 100 and 50 nobody explains. INFY: RSI Dip. TCS: closed by EMA Cross.
const LEGS = [
  leg('SBIN', 'EMA Cross', 100),
  leg('INFY', 'RSI Dip', -10),
  leg('TCS', 'EMA Cross', 0, { today_realized_pnl: 700 }),
]

const answer = (more: Partial<PositionStrategies> = {}): PositionStrategies => ({
  status: 'success',
  mode: 'live',
  legs: LEGS,
  undecided: [],
  ...more,
})
const book = (data: Position[], more = {}) => ({ status: 'success', data, ...more })

/** A promise answered by hand, to land two answers in the order a test needs. */
function deferred<T>() {
  let resolve: (value: T) => void = () => {}
  const promise = new Promise<T>((done) => {
    resolve = done
  })
  return { promise, resolve }
}

/** Runs one of the page's own listeners. What it starts is left running, as in the browser. */
const fire = (listener: () => void) =>
  act(async () => {
    listener()
  })

const row = (symbol: string) => screen.getByText(symbol).closest('tr') as HTMLElement
const rows = (symbol: string) =>
  screen.getAllByText(symbol).map((each) => each.closest('tr') as HTMLElement)
const cells = (element: HTMLElement) =>
  within(element)
    .getAllByRole('cell')
    .map((cell) => cell.textContent)
const save = (prefs: object) => localStorage.setItem(PREFERENCES, JSON.stringify(prefs))
const headline = () => screen.getAllByText('Total P&L')[0].parentElement as HTMLElement

async function open(positions = [SBIN, INFY, TCS], strategies: unknown = answer()) {
  mocks.getPositions.mockResolvedValue(book(positions))
  mocks.getPositionStrategies.mockResolvedValue(strategies)
  render(<Positions />)
  await screen.findAllByText(positions[0].symbol)
  await waitFor(() => expect(screen.queryByText('Reading the strategy')).not.toBeInTheDocument())
}

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.clear()
  mocks.isCrypto = false
  mocks.closePosition.mockResolvedValue({ status: 'success' })
  mocks.closeAllPositions.mockResolvedValue({ status: 'success' })
})

describe('the Strategy column', () => {
  it('names who holds each position and leaves the figures of the broker alone', async () => {
    await open()
    expect(cells(row('SBIN')).slice(3, 5)).toEqual(['EMA Cross + Manual', '150'])
    expect(cells(row('SBIN'))[7]).toBe('₹3,000.00')
    expect(cells(row('INFY'))[3]).toBe('RSI Dip')
    expect(cells(row('TCS'))[3]).toBe('EMA Cross')
    expect(headline()).toHaveTextContent('₹3,200.00')
  })

  it('counts more than two holders, and lists every share by focus and by tap', async () => {
    await open([SBIN], answer({ legs: [...LEGS, leg('SBIN', 'RSI Dip', 80)] }))
    const tag = screen.getByRole('button', { name: '3 holders' })

    act(() => tag.focus())
    const list = await screen.findByRole('tooltip')
    expect(
      within(list)
        .getAllByRole('listitem')
        .map((item) => item.textContent)
    ).toEqual(['EMA Cross 100', 'RSI Dip 80', 'Manual -30'])

    await userEvent.keyboard('{Escape}')
    expect(screen.queryByRole('tooltip')).not.toBeInTheDocument()
    await userEvent.pointer({ keys: '[TouchA]', target: tag })
    expect(await screen.findByRole('tooltip')).toHaveTextContent('RSI Dip 80')
  })

  it('says why a part is not confirmed', async () => {
    const unseen = leg('SBIN', 'RSI Dip', 0, { confirmed: false, average_price: null })
    await open([SBIN], answer({ legs: [unseen] }))
    const tag = screen.getByRole('button', { name: 'Not confirmed' })
    act(() => tag.focus())
    expect(await screen.findByRole('tooltip')).toHaveTextContent(
      'RSI Dip sent an order here and OpenAlgo has not seen whether it filled.'
    )
  })

  it('has no Product column for a crypto broker, and keeps Strategy', async () => {
    mocks.isCrypto = true
    await open([SBIN])
    const headers = screen.getAllByRole('columnheader').map((header) => header.textContent)
    expect(headers.slice(0, 4)).toEqual(['Symbol', 'Exchange', 'Strategy', 'Qty'])
    expect(cells(row('SBIN'))[2]).toBe('EMA Cross + Manual')
  })
})

describe('while the strategies are not known', () => {
  it('shows every position at once, before a slow answer', async () => {
    save({ grouping: 'strategy', filters: { strategy: ['strategy:EMA Cross'] } })
    mocks.getPositions.mockResolvedValue(book([SBIN, INFY]))
    mocks.getPositionStrategies.mockReturnValue(new Promise(() => {}))
    render(<Positions />)

    expect(await screen.findByText('SBIN')).toBeInTheDocument()
    expect(cells(row('INFY'))[7]).toBe('-₹500.00')
    expect(headline()).toHaveTextContent('₹2,500.00')
    expect(screen.getByRole('status')).toHaveTextContent('every position is shown')
  })

  it.each([
    [
      'a refusal',
      () => Promise.reject(Object.assign(new Error('x'), { response: { status: 503 } })),
    ],
    ['an error answer', () => Promise.resolve({ status: 'error', message: 'x' })],
    ['a web page', () => Promise.resolve('<!DOCTYPE html>')],
    ['the other mode', () => Promise.resolve(answer({ mode: 'sandbox' }))],
  ])('keeps the positions after %s, with one line and the missing sign', async (_, reply) => {
    mocks.getPositions.mockResolvedValue(book([SBIN, INFY]))
    mocks.getPositionStrategies.mockImplementation(reply)
    render(<Positions />)

    expect(await screen.findByRole('status')).toHaveTextContent('could not be read')
    expect(cells(row('SBIN')).slice(3, 5)).toEqual(['--', '150'])
    expect(headline()).toHaveTextContent('₹2,500.00')
  })

  it('takes away only the share of a position that changed, until it is read again', async () => {
    save({ grouping: 'strategy' })
    await open([SBIN, INFY])
    const later = deferred<PositionStrategies>()
    mocks.getPositions.mockResolvedValue(book([{ ...SBIN, quantity: 250 }, INFY]))
    mocks.getPositionStrategies.mockReturnValue(later.promise)
    await fire(mocks.refresh)

    await screen.findByText('250')
    expect(cells(row('SBIN')).slice(3, 5)).toEqual(['Reading the strategy', '250'])
    expect(cells(row('INFY'))[3]).toBe('RSI Dip')

    await act(async () => later.resolve(answer({ legs: [leg('SBIN', 'EMA Cross', 250)] })))
    expect(cells(row('SBIN'))[3]).toBe('EMA Cross')
  })
})

describe('which answer counts', () => {
  it('asks for the mode the positions came from', async () => {
    mocks.getPositions.mockResolvedValue(book([SBIN], { mode: 'analyze' }))
    mocks.getPositionStrategies.mockResolvedValue(answer({ mode: 'sandbox' }))
    render(<Positions />)
    expect(await screen.findByText('EMA Cross + Manual')).toBeInTheDocument()
    expect(mocks.getPositionStrategies.mock.calls).toEqual([['sandbox']])
  })

  it('drops the strategies of the other mode when they arrive after a switch', async () => {
    const live = deferred<PositionStrategies>()
    mocks.getPositions.mockResolvedValue(book([SBIN]))
    mocks.getPositionStrategies.mockReturnValueOnce(live.promise)
    render(<Positions />)
    await screen.findByText('SBIN')

    mocks.getPositions.mockResolvedValue(book([SBIN], { mode: 'analyze' }))
    mocks.getPositionStrategies.mockResolvedValue(
      answer({ mode: 'sandbox', legs: [leg('SBIN', 'Practice', 150)] })
    )
    await fire(mocks.switchMode)
    await screen.findByText('Practice')

    await act(async () => live.resolve(answer()))
    expect(cells(row('SBIN'))[3]).toBe('Practice')
  })

  it('keeps the newer of two refreshes, whichever answers last', async () => {
    const slowBook = deferred<object>()
    const slowNames = deferred<PositionStrategies>()
    await open([SBIN])
    mocks.getPositions.mockReturnValueOnce(slowBook.promise)
    await fire(mocks.refresh)
    mocks.getPositions.mockResolvedValue(book([{ ...SBIN, quantity: 300 }]))
    mocks.getPositionStrategies.mockReturnValueOnce(slowNames.promise)
    await fire(mocks.refresh)
    await screen.findByText('300')

    mocks.getPositionStrategies.mockResolvedValue(answer({ legs: [leg('SBIN', 'EMA Cross', 300)] }))
    await fire(mocks.refresh)
    await waitFor(() => expect(cells(row('SBIN'))[3]).toBe('EMA Cross'))

    await act(async () => {
      slowBook.resolve(book([SBIN]))
      slowNames.resolve(answer())
    })
    expect(cells(row('SBIN')).slice(3, 5)).toEqual(['EMA Cross', '300'])
  })
})

describe('grouping by strategy', () => {
  it('draws one row per share, and no total for a group with an unknown part', async () => {
    save({ grouping: 'strategy' })
    await open()

    const [ema, manual] = rows('SBIN')
    expect(cells(ema).slice(3, 9)).toEqual([
      'EMA Cross',
      '100',
      '₹810.00',
      '₹820.00',
      '₹1,000.00',
      '+1.23%',
    ])
    expect(cells(manual).slice(3, 9)).toEqual(['Manual', '50', '--', '₹820.00', '--', '--'])

    const group = (name: string) =>
      screen
        .getAllByText(name)
        .map((each) => each.closest('tr') as HTMLElement)
        .find((each) => each.querySelector('td[colspan]')) as HTMLElement
    expect(cells(group('EMA Cross'))).toEqual(['EMA Cross2', '+₹1,700.00', '+2.10%', ''])
    expect(cells(group('Manual'))).toEqual(['Manual1', '--', '--', ''])
    expect(headline()).toHaveTextContent('₹3,200.00')
  })

  it('counts the contract multiplier in the percent of a group', async () => {
    mocks.isCrypto = true
    save({ grouping: 'strategy' })
    const crypto = { exchange: 'CRYPTO', product: 'NRML' }
    const bitcoin = { ...crypto, average_price: 100, ltp: 110, lot_size: 0.001 }
    await open(
      [position('BTCUSDFUT', 30, bitcoin)],
      answer({ legs: [leg('BTCUSDFUT', 'EMA Cross', 20, { ...crypto, average_price: 100 })] })
    )
    const percents = screen.getAllByText('+10.00%').map((each) => each.closest('tr'))
    expect(percents).toHaveLength(2)
    expect(percents[0]?.querySelector('td[colspan]')).toHaveTextContent('EMA Cross')
  })

  it('leaves the counts and the total of the broker as they are without it', async () => {
    save({ grouping: 'strategy', filters: { direction: ['LONG'] } })
    await open()
    expect(rows('SBIN')).toHaveLength(2)
    expect(screen.queryByText('INFY')).not.toBeInTheDocument()
    expect(headline()).toHaveTextContent('₹3,000.00')
    expect(screen.getByText('Open Positions').parentElement).toHaveTextContent('1')
  })
})

describe('the strategy filter', () => {
  it('shows and totals only the shares of the chosen strategy', async () => {
    await open()
    await userEvent.click(screen.getByRole('button', { name: 'Settings' }))
    const chips = within(screen.getByText('Strategy', { selector: 'label' }).parentElement!)
    expect(chips.getAllByRole('button').map((chip) => chip.textContent)).toEqual([
      'EMA Cross',
      'RSI Dip',
      'Manual',
      'Not confirmed',
    ])
    const chip = chips.getByRole('button', { name: 'EMA Cross' })
    expect(chip).toHaveAttribute('aria-pressed', 'false')
    await userEvent.click(chip)
    expect(chip).toHaveAttribute('aria-pressed', 'true')
    await userEvent.click(screen.getByRole('button', { name: 'Done' }))

    expect(cells(row('SBIN')).slice(3, 5)).toEqual(['EMA Cross', '100'])
    expect(screen.queryByText('INFY')).not.toBeInTheDocument()
    expect(headline()).toHaveTextContent('₹1,700.00')
  })

  it('has no total when a chosen part has none', async () => {
    save({ filters: { strategy: ['manual'] } })
    await open()
    expect(rows('SBIN')).toHaveLength(1)
    expect(headline()).toHaveTextContent('--')
    expect(headline()).toHaveTextContent('A part of it is not known')
  })

  it('takes the direction of the share, not of the position', async () => {
    save({ filters: { strategy: ['strategy:RSI Dip'], direction: ['SHORT'] } })
    await open(
      [SBIN],
      answer({ legs: [leg('SBIN', 'EMA Cross', 200), leg('SBIN', 'RSI Dip', -50)] })
    )
    expect(cells(row('SBIN')).slice(3, 5)).toEqual(['RSI Dip', '-50'])
  })

  it('loads what an older version saved', async () => {
    save({ grouping: 'underlying', filters: { product: ['MIS'], direction: [], exchange: [] } })
    await open()
    expect(screen.getByText('Grouped: Underlying')).toBeInTheDocument()
    expect(row('SBIN')).toBeInTheDocument()
  })

  it('has a way out when a saved strategy matches nothing any more', async () => {
    save({ grouping: 'none', filters: { strategy: ['strategy:Gone'] } })
    mocks.getPositions.mockResolvedValue(book([SBIN]))
    mocks.getPositionStrategies.mockResolvedValue(answer())
    render(<Positions />)
    await userEvent.click(await screen.findByRole('button', { name: 'Clear Filters' }))
    expect(row('SBIN')).toBeInTheDocument()
  })
})

describe('Close on a shared position', () => {
  const closeSbin = () => screen.getAllByRole('button', { name: 'Close SBIN position' })[0]

  it('names the whole quantity and the holders before it closes anything', async () => {
    save({ filters: { strategy: ['strategy:EMA Cross'] } })
    await open()
    await userEvent.click(closeSbin())

    const question = await screen.findByRole('dialog')
    expect(question).toHaveTextContent('full quantity of 150 (NSE, MIS)')
    expect(question).toHaveTextContent('not only the 100 of EMA Cross')
    expect(
      within(question)
        .getAllByRole('listitem')
        .map((item) => item.textContent)
    ).toEqual(['EMA Cross 100', 'Manual 50'])
    expect(mocks.closePosition).not.toHaveBeenCalled()

    await userEvent.click(within(question).getByRole('button', { name: 'Close whole position' }))
    expect(mocks.closePosition.mock.calls).toEqual([['SBIN', 'NSE', 'MIS']])
  })

  it('asks on the whole row too, and Cancel closes nothing and gives the focus back', async () => {
    await open()
    await userEvent.click(closeSbin())
    const question = await screen.findByRole('dialog')
    await userEvent.click(within(question).getByRole('button', { name: 'Cancel' }))
    expect(mocks.closePosition).not.toHaveBeenCalled()
    expect(closeSbin()).toHaveFocus()
  })

  it('closes at once what one strategy holds', async () => {
    await open()
    await userEvent.click(screen.getByRole('button', { name: 'Close INFY position' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(mocks.closePosition.mock.calls).toEqual([['INFY', 'NSE', 'MIS']])
  })

  it('asks when who holds the position could not be read', async () => {
    await open([SBIN], { status: 'error' })
    await userEvent.click(closeSbin())
    expect(await screen.findByRole('dialog')).toHaveTextContent('could not read who holds it')
    expect(mocks.closePosition).not.toHaveBeenCalled()
  })

  it('follows the position while the question is open', async () => {
    await open([SBIN])
    await userEvent.click(closeSbin())
    const question = await screen.findByRole('dialog')

    mocks.getPositions.mockResolvedValue(book([{ ...SBIN, quantity: 170 }]))
    await fire(mocks.refresh)
    await waitFor(() => expect(question).toHaveTextContent('full quantity of 170'))

    mocks.getPositions.mockResolvedValue(book([{ ...SBIN, quantity: 0 }]))
    await fire(mocks.refresh)
    await waitFor(() => expect(question).toHaveTextContent('SBIN is already closed'))
    expect(within(question).queryByRole('button', { name: /whole/ })).not.toBeInTheDocument()
  })
})

describe('Close All', () => {
  it('counts and names every open position, and says how many the filters hide', async () => {
    save({ filters: { strategy: ['strategy:EMA Cross'] } })
    await open()
    await userEvent.click(screen.getByRole('button', { name: 'Close All' }))
    const question = await screen.findByRole('dialog')
    expect(question).toHaveTextContent('all 2 open positions')
    expect(question).toHaveTextContent('Your filters hide all or part of 2 of them.')
    expect(
      within(question)
        .getAllByRole('listitem')
        .map((item) => item.textContent)
    ).toEqual(['SBIN NSE MIS150', 'INFY NSE MIS-10'])
  })

  it('stays available when the filters hide every open position', async () => {
    save({ filters: { exchange: ['MCX'] } })
    mocks.getPositions.mockResolvedValue(book([SBIN]))
    mocks.getPositionStrategies.mockResolvedValue(answer())
    render(<Positions />)
    await screen.findByText('No positions match your filters')
    expect(screen.getByRole('button', { name: 'Close All' })).toBeEnabled()
  })

  it('says nothing about filters when they hide nothing', async () => {
    save({ grouping: 'strategy' })
    await open()
    await userEvent.click(screen.getByRole('button', { name: 'Close All' }))
    expect(await screen.findByRole('dialog')).not.toHaveTextContent('Your filters')
  })
})

describe('a strategy from before Live and Sandbox were kept apart', () => {
  const undecided = [
    {
      strategy: 'run-7',
      name: 'EMA Cross',
      symbol: 'SBIN',
      exchange: 'NSE',
      product: 'MIS',
      quantity: 50,
    },
  ]

  it('is asked about once, and settled by its own tag', async () => {
    await open([SBIN], answer({ legs: [], undecided }))
    expect(
      screen.getByText(
        'EMA Cross held SBIN before OpenAlgo kept Live and Sandbox apart. Which was it?'
      )
    ).toBeInTheDocument()
    act(() => screen.getByRole('button', { name: 'Not confirmed' }).focus())
    expect(await screen.findByRole('tooltip')).toHaveTextContent('Answer the notice above')

    mocks.settleUndecidedStrategy.mockResolvedValue({ status: 'success' })
    mocks.getPositionStrategies.mockResolvedValue(answer())
    await userEvent.click(screen.getByRole('button', { name: 'Sandbox, for EMA Cross' }))
    expect(mocks.settleUndecidedStrategy.mock.calls).toEqual([['run-7', 'sandbox']])
    await waitFor(() => expect(screen.queryByText(/Which was it/)).not.toBeInTheDocument())
  })

  it('stays on the page when the answer could not be saved', async () => {
    await open([SBIN], answer({ undecided }))
    mocks.settleUndecidedStrategy.mockRejectedValue(new Error('Network Error'))
    await userEvent.click(screen.getByRole('button', { name: 'Live, for EMA Cross' }))
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Live, for EMA Cross' })).toBeEnabled()
    )
    expect(screen.getByText(/Which was it/)).toBeInTheDocument()
  })
})

describe('the CSV export', () => {
  it('has a Strategy column and the rows shown, with nothing in place of an unknown figure', async () => {
    let csv = ''
    vi.stubGlobal(
      'Blob',
      class {
        constructor(parts: string[]) {
          csv = parts[0]
        }
      }
    )
    URL.createObjectURL = vi.fn(() => 'blob:x')
    URL.revokeObjectURL = vi.fn()
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    const formula = '=1+1,"x"'
    save({ grouping: 'strategy' })
    await open([SBIN], answer({ legs: [leg('SBIN', formula, 100)] }))
    await userEvent.click(screen.getByRole('button', { name: 'Export' }))
    vi.unstubAllGlobals()

    expect(csv.split('\n')).toEqual([
      'Symbol,Exchange,Product,Strategy,Quantity,Avg Price,LTP,P&L,P&L %',
      expect.stringMatching(/^SBIN,NSE,MIS,"'=1\+1,""x""",100,810,820,1000,1\.23/),
      'SBIN,NSE,MIS,Manual,50,,820,,',
    ])
  })
})

describe('on the phone list', () => {
  const desktopMatchMedia = window.matchMedia
  beforeEach(() => {
    window.matchMedia = vi.fn().mockImplementation((query: string) => ({
      matches: query === PHONE_QUERY,
      media: query,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    }))
  })
  afterEach(() => {
    window.matchMedia = desktopMatchMedia
  })

  it('tags each row, groups by strategy and asks before Close', async () => {
    save({ grouping: 'strategy' })
    await open([SBIN])
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^EMA Cross/, expanded: true })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Manual' })).toBeInTheDocument()

    await userEvent.click(screen.getAllByRole('button', { name: 'Close SBIN position' })[1])
    expect(await screen.findByRole('dialog')).toHaveTextContent('not only the 50 of Manual')
  })
})
