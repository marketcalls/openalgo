/** Positions by strategy: the column, the grouping, the filter, and what Close says first. */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { PHONE_QUERY } from '@/lib/breakpoints'
import { act, cleanup, render, screen, userEvent, waitFor, within } from '@/test/test-utils'
import type { Position, PositionStrategies, StrategyLeg } from '@/types/trading'

const mocks = vi.hoisted(() => ({
  getPositions: vi.fn(),
  closePosition: vi.fn(),
  closeAllPositions: vi.fn(),
  getPositionStrategies: vi.fn(),
  settleUndecidedStrategy: vi.fn(),
  toastWarning: vi.fn(),
  quotes: new Map<string, { ltp: number }>(),
  isCrypto: false,
  refresh: () => {},
}))

vi.mock('@/api/trading', () => ({ tradingApi: mocks }))
vi.mock('@/utils/toast', () => ({
  showToast: { success: vi.fn(), error: vi.fn() },
  toast: { warning: mocks.toastWarning },
}))
vi.mock('@/stores/authStore', () => ({
  useAuthStore: () => ({ apiKey: 'test-api-key', user: { broker: 'zerodha' } }),
}))
vi.mock('@/hooks/useLivePrice', () => ({
  useLivePrice: (positions: Position[]) => ({
    data: positions,
    isLive: false,
    isPaused: false,
    multiQuotes: mocks.quotes,
  }),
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

import { useThemeStore } from '@/stores/themeStore'
import Positions from './Positions'

const PREFERENCES = 'openalgo_positions_prefs'
/** A figure that is not known: the missing sign, and the words a screen reader reads for it. */
const UNKNOWN = '--Not known: no recorded order explains all of it'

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
  newest: quantity,
  average_price: 810,
  today_realized_pnl: 0,
  alone: true,
  own_figures: false,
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

/** What the server answers for an order placed from one of OpenAlgo's own pages. */
const page = (symbol: string, name: string, quantity: number, more: Partial<StrategyLeg> = {}) =>
  leg(symbol, `tag of ${name}`, quantity, { name, manual: true, ...more })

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

const theme = () => useThemeStore.getState()
const switchMode = () => theme().setAppMode(theme().appMode === 'live' ? 'analyzer' : 'live')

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

const closeAll = () => screen.getByRole('button', { name: 'Close All' })
const askAll = async () => {
  await userEvent.click(closeAll())
  return screen.findByRole('dialog')
}
const listed = (question: HTMLElement) =>
  within(question)
    .queryAllByRole('listitem')
    .map((item) => item.textContent)

/** Refreshes every 200 ms with SBIN at one of these quantities, as while an order fills. */
async function fill(quantities: number[], ...others: Position[]) {
  for (const quantity of quantities) {
    await act(() => new Promise((done) => setTimeout(done, 200)))
    mocks.getPositions.mockResolvedValue(book([{ ...SBIN, quantity }, ...others]))
    await fire(mocks.refresh)
  }
}

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.clear()
  useThemeStore.setState({ appMode: 'live' })
  mocks.isCrypto = false
  mocks.quotes = new Map()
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
    expect(cells(row('SBIN')).slice(3, 5)).toEqual(['--The strategies could not be read', '150'])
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
    await fire(switchMode)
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
    expect(cells(manual).slice(3, 9)).toEqual([
      'Manual',
      '50',
      UNKNOWN,
      '₹820.00',
      UNKNOWN,
      UNKNOWN,
    ])

    const group = (name: string) =>
      screen
        .getAllByText(name)
        .map((each) => each.closest('tr') as HTMLElement)
        .find((each) => each.querySelector('td[colspan]')) as HTMLElement
    expect(cells(group('EMA Cross'))).toEqual(['EMA Cross2', '+₹1,700.00', '+2.10%', ''])
    expect(cells(group('Manual'))).toEqual(['Manual1', UNKNOWN, UNKNOWN, ''])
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
  const closeSbin = () => screen.getAllByRole('button', { name: /^Close SBIN position/ })[0]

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
    expect(mocks.closePosition.mock.calls).toEqual([['SBIN', 'NSE', 'MIS', 'live']])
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
    expect(mocks.closePosition.mock.calls).toEqual([['INFY', 'NSE', 'MIS', 'live']])
  })

  it.each([
    ['could not be read', () => Promise.resolve({ status: 'error' })],
    ['is not read yet', () => new Promise(() => {})],
    [
      'is not confirmed',
      () => Promise.resolve(answer({ legs: [leg('SBIN', 'RSI Dip', 0, { confirmed: false })] })),
    ],
  ])('closes at once when who holds the position %s', async (_, reply) => {
    mocks.getPositions.mockResolvedValue(book([SBIN]))
    mocks.getPositionStrategies.mockImplementation(reply)
    render(<Positions />)
    await screen.findByText('SBIN')
    await userEvent.click(closeSbin())
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(mocks.closePosition.mock.calls).toEqual([['SBIN', 'NSE', 'MIS', 'live']])
  })

  it('says why a part of it is not confirmed', async () => {
    const unseen = leg('SBIN', 'RSI Dip', 0, { confirmed: false, average_price: null })
    await open([SBIN], answer({ legs: [leg('SBIN', 'EMA Cross', 100), unseen] }))
    await userEvent.click(closeSbin())
    const question = await screen.findByRole('dialog')
    expect(listed(question)).toEqual(['EMA Cross 100', 'Not confirmed 50'])
    expect(question).toHaveTextContent('RSI Dip sent an order here')
  })

  it('still asks when the quantity has just changed, and names the holders once read', async () => {
    await open([SBIN])
    const names = deferred<PositionStrategies>()
    mocks.getPositions.mockResolvedValue(book([{ ...SBIN, quantity: 170 }]))
    mocks.getPositionStrategies.mockReturnValue(names.promise)
    await fire(mocks.refresh)
    await userEvent.click(closeSbin())
    const question = await screen.findByRole('dialog')
    expect(question).toHaveTextContent('full quantity of 170')
    expect(question).toHaveTextContent('OpenAlgo is reading who holds it')
    await act(async () => names.resolve(answer()))
    expect(listed(question)).toEqual(['EMA Cross 100', 'Manual 70'])
  })

  it.each([
    ['a position that is gone', book([INFY]), 'SBIN is already closed'],
    ['a position that is flat', book([{ ...SBIN, quantity: 0 }]), 'SBIN is already closed'],
    [
      'the other mode',
      book([{ ...SBIN, quantity: 9000 }], { mode: 'analyze' }),
      'OpenAlgo changed to Sandbox while you were asked about Live',
    ],
    [
      'the same quantity in the other mode',
      book([SBIN], { mode: 'analyze' }),
      'changed to Sandbox',
    ],
  ])('is withdrawn, with the reason, by %s', async (_, next, reason) => {
    await open([SBIN])
    await userEvent.click(closeSbin())
    expect(await screen.findByRole('dialog')).toHaveTextContent('SBIN position in Live?')

    mocks.getPositions.mockResolvedValue(next)
    await fire(mocks.refresh)
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(mocks.toastWarning).toHaveBeenCalledTimes(1)
    expect(mocks.toastWarning).toHaveBeenCalledWith(expect.stringContaining(reason))
    expect(mocks.closePosition).not.toHaveBeenCalled()

    mocks.getPositions.mockResolvedValue(book([SBIN]))
    await fire(mocks.refresh)
    await screen.findByText('SBIN')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('can be answered while the quantity changes every 200 ms, and follows it', async () => {
    await open([SBIN])
    await userEvent.click(closeSbin())
    const question = await screen.findByRole('dialog')
    const confirm = within(question).getByRole('button', { name: 'Close whole position' })
    act(() => confirm.focus())
    await fill([151, 152, 153])
    const mouse = userEvent.setup()
    await mouse.pointer({ keys: '[MouseLeft>]', target: confirm })
    await fill([154])

    expect(question).toHaveTextContent('full quantity of 154')
    expect(listed(question)).toEqual(['EMA Cross 100', 'Manual 54'])
    expect(within(question).getByRole('status')).toHaveTextContent('SBIN is now 151.')
    expect(confirm).toHaveFocus()
    await mouse.pointer({ keys: '[/MouseLeft]', target: confirm })
    expect(mocks.closePosition.mock.calls).toEqual([['SBIN', 'NSE', 'MIS', 'live']])
    expect(mocks.toastWarning).not.toHaveBeenCalled()
  })

  it('stays after a refresh that failed, says so, and still closes', async () => {
    await open([SBIN])
    await userEvent.click(closeSbin())
    const question = await screen.findByRole('dialog')
    mocks.getPositions.mockResolvedValue({ status: 'error', message: 'Broker down' })
    await fire(mocks.refresh)
    expect(question).toHaveTextContent(
      /could not be refreshed since \d\d:\d\d:\d\d.*closes whatever is open of it in Live/
    )
    await userEvent.click(within(question).getByRole('button', { name: 'Close whole position' }))
    expect(mocks.closePosition.mock.calls).toEqual([['SBIN', 'NSE', 'MIS', 'live']])
    expect(mocks.toastWarning).not.toHaveBeenCalled()
  })

  it('is not taken for closed when two lines of the broker cancel out', async () => {
    const legs = [leg('SBIN', 'EMA Cross', 100), leg('SBIN', 'RSI Dip', -100)]
    await open([position('SBIN', 60), position('SBIN', -60)], answer({ legs }))
    await userEvent.click(closeSbin())
    const question = await screen.findByRole('dialog')
    await userEvent.click(within(question).getByRole('button', { name: 'Close whole position' }))
    expect(mocks.closePosition).toHaveBeenCalledTimes(1)
  })

  it('names Sandbox when the positions are of the Sandbox', async () => {
    mocks.getPositions.mockResolvedValue(book([SBIN], { mode: 'analyze' }))
    mocks.getPositionStrategies.mockResolvedValue(answer({ mode: 'sandbox' }))
    render(<Positions />)
    await screen.findByText('EMA Cross + Manual')
    await userEvent.click(closeSbin())
    expect(await screen.findByRole('dialog')).toHaveTextContent(
      'Close the whole SBIN position in Sandbox?'
    )
  })

  it('gives the Close of each share a name of its own', async () => {
    save({ grouping: 'strategy' })
    await open([SBIN, { ...SBIN, product: 'CNC' }, INFY])
    const names = screen
      .getAllByRole('button', { name: /^Close .* position/ })
      .map((button) => button.getAttribute('aria-label'))
    expect(new Set(names).size).toBe(names.length)
    expect(names).toContain('Close SBIN position (NSE, MIS), EMA Cross share')
    expect(names).toContain('Close INFY position')
  })
})

describe('when a question before Close goes away', () => {
  const askOne = async () => {
    await userEvent.click(screen.getByRole('button', { name: 'Close SBIN position' }))
    return screen.findByRole('dialog')
  }
  const cancel = (question: HTMLElement) =>
    userEvent.click(within(question).getByRole('button', { name: 'Cancel' }))
  const heading = () => screen.getByRole('heading', { level: 1, name: 'Positions' })

  it('the focus goes to the heading when the position is closed', async () => {
    await open([SBIN, INFY])
    await askOne()
    mocks.getPositions.mockResolvedValue(book([INFY]))
    await fire(mocks.refresh)
    await waitFor(() => expect(heading()).toHaveFocus())
  })

  it('the focus goes to the heading when the mode has changed', async () => {
    await open([SBIN, INFY])
    await askOne()
    mocks.getPositions.mockReturnValue(new Promise(() => {}))
    await fire(switchMode)
    await waitFor(() => expect(heading()).toHaveFocus())
  })

  it('the focus goes to the heading after Cancel when the refresh has failed', async () => {
    await open([SBIN])
    const question = await askOne()
    mocks.getPositions.mockResolvedValue({ status: 'error', message: 'Broker down' })
    await fire(mocks.refresh)
    await cancel(question)
    await waitFor(() => expect(heading()).toHaveFocus())
  })

  describe.each([
    ['Close All', askAll, 'Close All', closeAll],
    [
      'Close',
      askOne,
      'Close whole position',
      () => screen.getByRole('button', { name: 'Close SBIN position' }),
    ],
  ])('and %s was confirmed', (_, ask, confirm, opener) => {
    const confirmed = async () => {
      await open([SBIN])
      const question = await ask()
      mocks.getPositions.mockReturnValue(new Promise(() => {}))
      await userEvent.click(within(question).getByRole('button', { name: confirm }))
      await waitFor(() => expect(opener()).toHaveFocus())
      mocks.getPositions.mockResolvedValue(book([]))
    }

    it('the focus goes to the heading once the button goes with the position', async () => {
      await confirmed()
      await fire(mocks.refresh)
      expect(closeAll()).toBeDisabled()
      expect(heading()).toHaveFocus()
    })

    it('the focus stays where the person has moved it meanwhile', async () => {
      await confirmed()
      const elsewhere = screen.getByRole('button', { name: 'Export' })
      act(() => elsewhere.focus())
      await fire(mocks.refresh)
      expect(closeAll()).toBeDisabled()
      expect(elsewhere).toHaveFocus()
    })
  })

  it('the focus goes back to Close All, or to the heading when nothing is open now', async () => {
    await open([SBIN])
    await cancel(await askAll())
    await waitFor(() => expect(closeAll()).toHaveFocus())

    const question = await askAll()
    mocks.getPositions.mockResolvedValue(book([]))
    await fire(mocks.refresh)
    await cancel(question)
    await waitFor(() => expect(heading()).toHaveFocus())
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

  it('names the mode, and closes once', async () => {
    await open()
    const question = await askAll()
    expect(question).toHaveTextContent('Close All Positions in Live?')
    await userEvent.click(within(question).getByRole('button', { name: 'Close All' }))
    expect(mocks.closeAllPositions.mock.calls).toEqual([['live']])
  })

  it('is withdrawn, with the reason, by the other mode', async () => {
    await open([SBIN, INFY])
    await askAll()
    mocks.getPositions.mockResolvedValue(book([SBIN, INFY], { mode: 'analyze' }))
    await fire(mocks.refresh)
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(mocks.toastWarning.mock.calls).toEqual([[expect.stringContaining('changed to Sandbox')]])
    expect(mocks.closeAllPositions).not.toHaveBeenCalled()
  })

  it('can be answered while a quantity changes every 200 ms, and follows it', async () => {
    await open([SBIN, INFY])
    const question = await askAll()
    const confirm = within(question).getByRole('button', { name: 'Close All' })
    act(() => confirm.focus())
    await fill([151, 152, 153], INFY)
    const mouse = userEvent.setup()
    await mouse.pointer({ keys: '[MouseLeft>]', target: confirm })
    await fill([154], INFY, position('RELIANCE', 5))

    expect(question).toHaveTextContent('all 3 open positions')
    expect(listed(question)).toEqual(['SBIN NSE MIS154', 'INFY NSE MIS-10', 'RELIANCE NSE MIS5'])
    expect(confirm).toHaveFocus()
    await mouse.pointer({ keys: '[/MouseLeft]', target: confirm })
    expect(mocks.closeAllPositions.mock.calls).toEqual([['live']])
    expect(mocks.toastWarning).not.toHaveBeenCalled()
  })

  it('keeps its buttons in place while it grows', async () => {
    const height = vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockReturnValue(200)
    await open([SBIN])
    const question = await askAll()
    height.mockReturnValue(400)
    await fill([151], INFY)
    expect(listed(question)).toHaveLength(2)
    expect(question.style.top).toBe('calc(50% + 100px)')
    height.mockRestore()
  })

  it('says that nothing is open when the last position goes, and can still be pressed', async () => {
    await open([SBIN])
    const question = await askAll()
    mocks.getPositions.mockResolvedValue(book([]))
    await fire(mocks.refresh)
    expect(question).toHaveTextContent('No position is open in Live now.')
    expect(listed(question)).toEqual([])
    await userEvent.click(within(question).getByRole('button', { name: 'Close All' }))
    expect(mocks.closeAllPositions.mock.calls).toEqual([['live']])
  })

  it('stays after a refresh that failed, says so, and still closes', async () => {
    await open([SBIN, INFY])
    const question = await askAll()
    mocks.getPositions.mockResolvedValue({ status: 'error', message: 'Broker down' })
    await fire(mocks.refresh)
    expect(question).toHaveTextContent(
      /could not be refreshed since \d\d:\d\d:\d\d.*Close All closes whatever is open in Live/
    )
    expect(question).not.toHaveTextContent('open positions')
    await waitFor(() =>
      expect(within(question).getByRole('status')).toHaveTextContent('could not be refreshed')
    )
    await userEvent.click(within(question).getByRole('button', { name: 'Close All' }))
    expect(mocks.closeAllPositions.mock.calls).toEqual([['live']])
    expect(mocks.toastWarning).not.toHaveBeenCalled()
  })

  it('is offered after a refresh that failed, and off only when nothing is known to be open', async () => {
    await open([SBIN])
    mocks.getPositions.mockResolvedValue({ status: 'error', message: 'Broker down' })
    await fire(mocks.refresh)
    await screen.findByText('Broker down')
    expect(closeAll()).toBeEnabled()

    mocks.getPositions.mockResolvedValue(book([TCS]))
    await fire(mocks.refresh)
    expect(closeAll()).toBeDisabled()
  })

  it('says nothing about filters when they hide nothing', async () => {
    save({ grouping: 'strategy' })
    await open()
    await userEvent.click(screen.getByRole('button', { name: 'Close All' }))
    expect(await screen.findByRole('dialog')).not.toHaveTextContent('Your filters')
  })
})

describe('after a switch of mode', () => {
  it('takes the old positions away at once, and Close All goes to the new mode', async () => {
    await open()
    mocks.getPositions.mockReturnValue(new Promise(() => {}))
    await fire(switchMode)
    expect(screen.queryByText('SBIN')).not.toBeInTheDocument()
    expect(screen.queryByText('No positions match your filters')).not.toBeInTheDocument()

    const question = await askAll()
    expect(question).toHaveTextContent(
      'Close All Positions in Sandbox?The positions in Sandbox are not read yet.'
    )
    expect(listed(question)).toEqual([])
    await userEvent.click(within(question).getByRole('button', { name: 'Close All' }))
    expect(mocks.closeAllPositions.mock.calls).toEqual([['sandbox']])
  })

  it.each([
    ['refused', () => Promise.reject(new Error('x'))],
    ['answered with an error', () => Promise.resolve({ status: 'error', message: 'Broker down' })],
  ])('shows no old position when the refresh is %s, and Close All says so', async (_, reply) => {
    await open()
    mocks.getPositions.mockImplementation(reply)
    await fire(switchMode)
    await waitFor(() => expect(headline()).toHaveTextContent('--'))
    expect(screen.queryByRole('button', { name: /^Close SBIN/ })).not.toBeInTheDocument()

    const question = await askAll()
    expect(question).toHaveTextContent(
      /could not be refreshed since .* whatever is open in Sandbox/
    )
    expect(listed(question)).toEqual([])
    await userEvent.click(within(question).getByRole('button', { name: 'Close All' }))
    expect(mocks.closeAllPositions.mock.calls).toEqual([['sandbox']])
  })

  it('shows the positions of a slow refresh when a later one has failed', async () => {
    await open([SBIN])
    const slow = deferred<object>()
    mocks.getPositions.mockReturnValueOnce(slow.promise)
    await fire(mocks.refresh)
    mocks.getPositions.mockResolvedValueOnce({ status: 'error', message: 'Broker down' })
    await fire(mocks.refresh)
    await screen.findByText('Broker down')
    await act(async () => slow.resolve(book([SBIN, INFY])))
    expect(screen.getByText('INFY')).toBeInTheDocument()
    expect(screen.queryByText('Broker down')).not.toBeInTheDocument()
  })

  it('drops a refresh asked before the switch, and waits for the one after it', async () => {
    await open()
    const before = deferred<object>()
    const after = deferred<object>()
    mocks.getPositions.mockReturnValueOnce(before.promise)
    await fire(mocks.refresh)
    mocks.getPositions.mockReturnValueOnce(after.promise)
    await fire(switchMode)

    await act(async () => before.resolve(book([SBIN])))
    expect(screen.queryByText('SBIN')).not.toBeInTheDocument()
    expect(screen.queryByText('No positions match your filters')).not.toBeInTheDocument()

    await act(async () => after.resolve(book([INFY], { mode: 'analyze' })))
    expect(screen.getByText('INFY')).toBeInTheDocument()
  })

  it('withdraws an open question for the switch, not for a position that is gone', async () => {
    await open([SBIN])
    await userEvent.click(screen.getByRole('button', { name: /^Close SBIN/ }))
    await screen.findByRole('dialog')
    mocks.getPositions.mockReturnValue(new Promise(() => {}))
    await fire(switchMode)
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(mocks.toastWarning.mock.calls).toEqual([[expect.stringContaining('changed to Sandbox')]])
  })
})

describe('a close the server refuses because it is in the other mode', () => {
  const said = 'OpenAlgo is now in Live mode. Nothing was closed.'
  const refusal = {
    response: {
      status: 409,
      data: { status: 'error', code: 'mode_changed', mode: 'live', message: said },
    },
  }
  const RELIANCE = position('RELIANCE', 9000)
  const closeOne = () =>
    userEvent.click(screen.getByRole('button', { name: 'Close INFY position' }))
  const answerQuestion = async (opener: RegExp, confirm: string) => {
    await userEvent.click(screen.getByRole('button', { name: opener }))
    const question = await screen.findByRole('dialog')
    await userEvent.click(within(question).getByRole('button', { name: confirm }))
  }

  /** The page and the header show Sandbox, and the server has gone to Live since. */
  async function openInSandbox() {
    useThemeStore.setState({ appMode: 'analyzer' })
    mocks.getPositions.mockResolvedValue(book([SBIN, INFY], { mode: 'analyze' }))
    mocks.getPositionStrategies.mockImplementation((mode) => Promise.resolve(answer({ mode })))
    render(<Positions />)
    await screen.findByText('EMA Cross + Manual')
    mocks.closePosition.mockRejectedValue(refusal)
    mocks.closeAllPositions.mockRejectedValue(refusal)
  }

  it.each([
    ['Close without a question', closeOne],
    ['Close with a question', () => answerQuestion(/^Close SBIN/, 'Close whole position')],
    ['Close All', () => answerQuestion(/^Close All/, 'Close All')],
  ])('after %s, says so and shows the mode the server is in', async (_, close) => {
    await openInSandbox()
    const live = deferred<object>()
    mocks.getPositions.mockClear()
    mocks.getPositions.mockReturnValue(live.promise)
    await close()

    const sent = [...mocks.closePosition.mock.calls, ...mocks.closeAllPositions.mock.calls]
    expect(sent.map((call) => call.at(-1))).toEqual(['sandbox'])
    await waitFor(() => expect(mocks.toastWarning.mock.calls).toEqual([[said]]))
    expect(theme().appMode).toBe('live')
    expect(screen.queryByText('SBIN')).not.toBeInTheDocument()
    expect(closeAll()).toBeEnabled()

    await act(async () => live.resolve(book([RELIANCE])))
    expect(screen.getByText('RELIANCE')).toBeInTheDocument()
    expect(mocks.getPositions).toHaveBeenCalledTimes(1)
  })

  it('reads the positions again when the header was in that mode already', async () => {
    await openInSandbox()
    useThemeStore.setState({ appMode: 'live' })
    mocks.getPositions.mockClear()
    mocks.getPositions.mockResolvedValue(book([RELIANCE]))
    await closeOne()
    expect(await screen.findByText('RELIANCE')).toBeInTheDocument()
    expect(screen.queryByText('INFY')).not.toBeInTheDocument()
    expect(mocks.getPositions).toHaveBeenCalledTimes(1)
  })

  it('keeps the rows and the mode after any other refusal', async () => {
    await openInSandbox()
    mocks.closePosition.mockRejectedValue({
      response: { status: 409, data: { status: 'error', message: 'Busy' } },
    })
    await closeOne()
    expect(theme().appMode).toBe('analyzer')
    expect(screen.getByText('INFY')).toBeInTheDocument()
    expect(mocks.toastWarning).not.toHaveBeenCalled()
  })
})

describe('strategies that cancel each other out', () => {
  const FLAT = { ...SBIN, quantity: 0, average_price: 0, pnl: 500, pnlpercent: 0 }
  const legs = [leg('SBIN', 'EMA Cross', 100), leg('SBIN', 'RSI Dip', -100)]

  it('show their shares at the live price, with nothing to close', async () => {
    mocks.quotes = new Map([['NSE:SBIN', { ltp: 815 }]])
    save({ filters: { strategy: ['strategy:EMA Cross'] } })
    await open([FLAT], answer({ legs }))
    expect(cells(row('SBIN')).slice(3, 8)).toEqual([
      'EMA Cross',
      '100',
      '₹810.00',
      '₹815.00',
      '₹500.00',
    ])
    expect(screen.queryByRole('button', { name: /^Close SBIN/ })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Close All' })).toBeDisabled()
  })

  it('have no P&L without a live price, as the broker keeps an old one on a closed line', async () => {
    save({ filters: { strategy: ['strategy:EMA Cross'] } })
    await open([FLAT], answer({ legs }))
    expect(cells(row('SBIN')).slice(3, 6)).toEqual(['EMA Cross', '100', '₹810.00'])
    expect(cells(row('SBIN'))[7]).toBe('--The last price is not known')
  })

  it('are named on the row of the broker, whose figures stay', async () => {
    mocks.quotes = new Map([['NSE:SBIN', { ltp: 815 }]])
    await open([FLAT], answer({ legs }))
    expect(cells(row('SBIN')).slice(3, 8)).toEqual([
      'EMA Cross + RSI Dip',
      '0',
      '₹0.00',
      '₹820.00',
      '₹500.00',
    ])
  })

  it('are not counted among the positions the filters hide from Close All', async () => {
    save({ filters: { strategy: ['strategy:EMA Cross'] } })
    await open([FLAT, INFY], answer({ legs: [...legs, leg('INFY', 'EMA Cross', -10)] }))
    await userEvent.click(screen.getByRole('button', { name: 'Close All' }))
    expect(await screen.findByRole('dialog')).not.toHaveTextContent('Your filters')
  })
})

describe('what a strategy filter leaves out', () => {
  const unseen = (symbol: string) =>
    leg(symbol, 'EMA Cross', 0, { confirmed: false, average_price: null })
  const note = () => screen.queryByText(/Your Strategy filter hides/)

  it('counts the positions that are not confirmed, in whole or in part', async () => {
    save({ filters: { strategy: ['strategy:EMA Cross'] } })
    await open(
      [INFY, SBIN, position('RELIANCE', 5)],
      answer({ legs: [unseen('SBIN'), leg('INFY', 'EMA Cross', -4), unseen('INFY')] })
    )
    expect(rows('INFY')).toHaveLength(1)
    expect(screen.queryByText('SBIN')).not.toBeInTheDocument()
    expect(note()).toHaveTextContent(
      'Your Strategy filter hides 2 positions that are not confirmed, in whole or in part. The total leaves that out.'
    )
  })

  it('counts a contract once when the broker repeats its line', async () => {
    save({ filters: { strategy: ['strategy:EMA Cross'] } })
    mocks.getPositions.mockResolvedValue(book([SBIN, SBIN]))
    mocks.getPositionStrategies.mockResolvedValue(answer({ legs: [unseen('SBIN')] }))
    render(<Positions />)
    await screen.findByText('No positions match your filters')
    expect(note()).toHaveTextContent('hides 1 position that is not confirmed')
  })

  it('says so when it leaves nothing on the page', async () => {
    save({ filters: { strategy: ['strategy:EMA Cross'] } })
    mocks.getPositions.mockResolvedValue(book([SBIN]))
    mocks.getPositionStrategies.mockResolvedValue(answer({ legs: [unseen('SBIN')] }))
    render(<Positions />)
    await screen.findByText('No positions match your filters')
    expect(note()).toHaveTextContent('hides 1 position that is not confirmed')
  })

  it.each([
    ['Not confirmed is chosen too', { strategy: ['strategy:EMA Cross', 'unconfirmed'] }],
    ['no strategy is chosen', { strategy: [] }],
    ['another filter hides it as well', { strategy: ['strategy:EMA Cross'], product: ['CNC'] }],
  ])('says nothing when %s', async (_, filters) => {
    save({ filters })
    mocks.getPositions.mockResolvedValue(book([SBIN, { ...INFY, product: 'CNC' }]))
    mocks.getPositionStrategies.mockResolvedValue(
      answer({ legs: [unseen('SBIN'), leg('INFY', 'EMA Cross', -10, { product: 'CNC' })] })
    )
    render(<Positions />)
    await screen.findByText('EMA Cross', { selector: 'td *' })
    expect(note()).not.toBeInTheDocument()
  })
})

describe('orders placed from the pages of OpenAlgo', () => {
  it('go by the name of the page, and Manual is only what no order explains', async () => {
    await open([SBIN, INFY], answer({ legs: [page('SBIN', 'Charts', 150)] }))
    expect(cells(row('SBIN'))[3]).toBe('Charts')
    expect(cells(row('INFY'))[3]).toBe('Manual')
  })

  it('are one holder in the groups, the filter and the question, and each is named', async () => {
    const legs = [
      page('SBIN', 'Scalping', 20),
      page('SBIN', 'Charts', 30),
      leg('SBIN', '"Charts" (strategy)', 90),
    ]
    save({ grouping: 'strategy' })
    await open([SBIN], answer({ legs }))
    const all = ['"Charts" (strategy)', 'Charts', 'Scalping', 'Manual']
    const pages = 'Charts + Scalping + Manual'
    expect(rows('SBIN').map((each) => cells(each)[3])).toEqual([all[0], pages])

    await userEvent.click(
      screen.getByRole('button', { name: `Close SBIN position (NSE, MIS), ${pages} share` })
    )
    const question = await screen.findByRole('dialog')
    expect(question).toHaveTextContent(`not only the 60 of ${pages}`)
    expect(listed(question)).toEqual([
      '"Charts" (strategy) 90',
      'Charts 30',
      'Scalping 20',
      'Manual 10',
    ])
    await userEvent.click(within(question).getByRole('button', { name: 'Cancel' }))

    await userEvent.click(screen.getByRole('button', { name: 'Settings' }))
    const chips = within(screen.getByText('Strategy', { selector: 'label' }).parentElement!)
    expect(chips.getAllByRole('button').map((chip) => chip.textContent)).toEqual([
      ...all,
      'Not confirmed',
    ])
    await userEvent.click(chips.getByRole('button', { name: 'Charts' }))
    await userEvent.click(screen.getByRole('button', { name: 'Done' }))
    expect(rows('SBIN').map((each) => cells(each).slice(3, 5))).toEqual([[pages, '60']])
  })

  it('go by the newest orders: the filter finds the page that bought what is held', async () => {
    const legs = [
      page('SBIN', 'Option Chain', 150, { newest: 0 }),
      page('SBIN', 'Scalping', 0, { newest: 150 }),
    ]
    save({ filters: { strategy: ['page:Scalping'] } })
    await open([SBIN], answer({ legs }))
    expect(cells(row('SBIN')).slice(3, 5)).toEqual(['Scalping', '150'])
    expect(headline()).toHaveTextContent('₹3,000.00')
  })

  it('have no figure beside a strategy when it would include the profit of an earlier day', async () => {
    const held = position('SBIN', 150, { average_price: 250, ltp: 255, pnl: 750 })
    const legs = [
      leg('SBIN', 'EMA Cross', 50, { average_price: 250, alone: false }),
      page('SBIN', 'Option Chain', 200, { average_price: 225, newest: 100 }),
      page('SBIN', 'Scalping', -100, { average_price: 300, newest: 0 }),
    ]
    save({ grouping: 'strategy' })
    await open([held], answer({ legs }))
    const reason =
      '--Not known: the recorded orders do not add up to the P&L of the position. A part of it may have been closed earlier, or outside OpenAlgo.'
    expect(rows('SBIN').map((each) => cells(each).slice(3, 9))).toEqual([
      ['EMA Cross', '50', '₹250.00', '₹255.00', '₹250.00', '+2.00%'],
      ['Option Chain', '100', reason, '₹255.00', reason, reason],
    ])
    expect(headline()).toHaveTextContent('₹750.00')
  })

  it('leave a strategy its own figures after they closed their part on an earlier day', async () => {
    const held = position('SBIN', 100, { average_price: 250, ltp: 260, pnl: 1000 })
    const legs = [leg('SBIN', 'EMA Cross', 100, { average_price: 200, alone: false })]
    save({ grouping: 'strategy' })
    await open([held], answer({ legs }))
    expect(cells(row('SBIN')).slice(3, 8)).toEqual([
      'EMA Cross',
      '100',
      '₹200.00',
      '₹260.00',
      '₹6,000.00',
    ])
  })

  it('have their own figures beside a strategy that closed its part today in Live', async () => {
    const held = position('SBIN', 100, { average_price: 205, ltp: 210, pnl: 500 })
    const legs = [
      leg('SBIN', 'EMA Cross', 0, { average_price: 0, today_realized_pnl: 500, alone: false }),
      page('SBIN', 'Charts', 100, { average_price: 205, alone: false, own_figures: true }),
    ]
    save({ grouping: 'strategy' })
    await open([held], answer({ legs }))
    expect(rows('SBIN').map((each) => cells(each).slice(3, 8))).toEqual([
      ['EMA Cross', '0', '--Nothing of it is held now', '₹210.00', '₹500.00'],
      ['Charts', '100', '₹205.00', '₹210.00', '₹500.00'],
    ])
    expect(headline()).toHaveTextContent('₹500.00')
  })

  it('say that the last price is missing when that is why there is no figure', async () => {
    const legs = [
      leg('SBIN', 'EMA Cross', 100),
      page('SBIN', 'Charts', 90, { newest: 50 }),
      page('SBIN', 'Scalping', -40, { newest: 0 }),
    ]
    save({ grouping: 'strategy' })
    await open([{ ...SBIN, ltp: 0 }], answer({ legs }))
    expect(cells(rows('SBIN')[1])[7]).toBe('--The last price is not known')
    expect(screen.queryByText(/no recorded order explains/)).not.toBeInTheDocument()
  })

  it('keep the figures of the broker in every view when they cancelled out on an earlier day', async () => {
    const held = position('SBIN', 100, { average_price: 250, ltp: 255, pnl: 500, pnlpercent: 2 })
    const legs = [
      page('SBIN', 'Option Chain', 200, { average_price: 225, newest: 100 }),
      page('SBIN', 'Scalping', -100, { average_price: 300, newest: 0 }),
    ]
    const shown = ['Option Chain', '100', '₹250.00', '₹255.00', '₹500.00', '+2.00%']
    for (const prefs of [
      {},
      { grouping: 'strategy' },
      { filters: { strategy: ['page:Option Chain'] } },
    ]) {
      save(prefs)
      await open([held], answer({ legs }))
      expect(rows('SBIN').map((each) => cells(each).slice(3, 9))).toEqual([shown])
      expect(headline()).toHaveTextContent('₹500.00')
      cleanup()
    }
  })

  it('are one row with the known P&L when the whole position was closed today', async () => {
    const legs = [
      page('TCS', 'Charts', 100, { average_price: 800 }),
      page('TCS', 'Scalping', -100, { average_price: 807 }),
    ]
    for (const prefs of [
      {},
      { grouping: 'strategy' },
      { filters: { strategy: ['page:Scalping'] } },
    ]) {
      save(prefs)
      await open([TCS], answer({ legs }))
      expect(rows('TCS').map((each) => cells(each)[3])).toEqual(['Charts + Scalping'])
      expect(cells(row('TCS'))[7]).toBe('₹700.00')
      expect(screen.queryByText(/no recorded order explains/)).not.toBeInTheDocument()
      cleanup()
    }
  })

  it('show one net quantity, never a part one page bought beside a part another sold', async () => {
    const legs = [
      leg('SBIN', 'EMA Cross', 40),
      page('SBIN', 'Charts', 100),
      page('SBIN', 'GTT', 50),
      page('SBIN', 'Scalping', -40, { newest: 0 }),
    ]
    save({ grouping: 'strategy' })
    await open([{ ...SBIN, pnl: 1500 }], answer({ legs }))
    const group = 'Charts + GTT'
    expect(rows('SBIN').map((each) => cells(each).slice(3, 5))).toEqual([
      ['EMA Cross', '40'],
      [group, '110'],
    ])
    expect(cells(rows('SBIN')[1])[5]).toBe(
      '--Its orders both bought and sold, so it has no single average price'
    )
    expect(screen.getAllByText(group).some((each) => each.closest('td[colspan]'))).toBe(true)

    act(() => within(rows('SBIN')[1]).getByRole('button', { name: group }).focus())
    const list = await screen.findByRole('tooltip')
    expect(
      within(list)
        .getAllByRole('listitem')
        .map((item) => item.textContent)
    ).toEqual(['EMA Cross 40', `${group} 110`])
  })

  it('give their one net quantity in the tooltip when they hold all of it', async () => {
    const legs = [
      page('SBIN', 'Charts', 100),
      page('SBIN', 'GTT', 90),
      page('SBIN', 'Scalping', -40, { newest: 0 }),
    ]
    await open([SBIN], answer({ legs }))
    act(() => within(row('SBIN')).getByRole('button', { name: 'Charts + GTT' }).focus())
    const list = await screen.findByRole('tooltip')
    expect(within(list).getByRole('listitem')).toHaveTextContent('Charts + GTT 150')
  })

  it('are closed at once when no strategy has a part, however many pages they came from', async () => {
    const legs = [page('SBIN', 'Charts', 30), page('SBIN', 'Scalping', 20)]
    await open([SBIN], answer({ legs }))
    expect(cells(row('SBIN'))[3]).toBe('3 holders')
    await userEvent.click(screen.getByRole('button', { name: 'Close SBIN position' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(mocks.closePosition.mock.calls).toEqual([['SBIN', 'NSE', 'MIS', 'live']])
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
    await open([SBIN], answer({ legs: [leg('SBIN', formula, 100), page('SBIN', 'Charts', 20)] }))
    await userEvent.click(screen.getByRole('button', { name: 'Export' }))
    vi.unstubAllGlobals()

    expect(csv.split('\n')).toEqual([
      'Symbol,Exchange,Product,Strategy,Quantity,Avg Price,LTP,P&L,P&L %',
      expect.stringMatching(/^SBIN,NSE,MIS,"'=1\+1,""x""",100,810,820,1000,1\.23/),
      'SBIN,NSE,MIS,Charts + Manual,50,,820,,',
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

    await userEvent.click(
      screen.getByRole('button', { name: 'Close SBIN position (NSE, MIS), Manual share' })
    )
    expect(await screen.findByRole('dialog')).toHaveTextContent('not only the 50 of Manual')
  })
})
