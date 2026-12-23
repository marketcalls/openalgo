import { beforeEach, describe, expect, it, vi } from 'vitest'
import { renderWithQuery } from '@/test/queryRender'
import { act, fireEvent, screen, userEvent, waitFor } from '@/test/test-utils'

const mocks = vi.hoisted(() => ({
  getPositions: vi.fn(),
  saveSL: vi.fn(),
  closeLeg: vi.fn(),
  closeAll: vi.fn(),
}))

const toasts = vi.hoisted(() => ({
  success: vi.fn(),
  error: vi.fn(),
  warning: vi.fn(),
  info: vi.fn(),
  dismiss: vi.fn(),
}))
vi.mock('sonner', () => ({ toast: toasts }))

const SYMBOL = 'NIFTY29DEC2624000CE'

vi.mock('@/api/trading', () => {
  const nothing = async () => ({ status: 'success', data: [], results: [] })
  return {
    tradingApi: {
      getPositions: mocks.getPositions,
      getOrders: async () => ({ status: 'success', data: { orders: [] } }),
      getTrades: nothing,
      getMultiQuotes: nothing,
    },
  }
})
vi.mock('@/api/scalping', () => {
  const nothing = async () => ({ status: 'success', data: [] })
  return {
    scalpingApi: {
      getTracked: async () => ({
        status: 'success',
        data: [{ symbol: SYMBOL, exchange: 'NFO', product: 'NRML' }],
      }),
      getAllUnderlyings: nothing,
      getExpiry: nothing,
      getStrikes: nothing,
      getSLStates: nothing,
      saveSL: mocks.saveSL,
      closeLeg: mocks.closeLeg,
      closeAll: mocks.closeAll,
    },
  }
})
vi.mock('@/stores/authStore', () => ({
  useAuthStore: (pick: (state: object) => unknown) => pick({ apiKey: 'test-api-key' }),
}))
vi.mock('@/hooks/useOrderEventRefresh', () => ({ useOrderEventRefresh: () => {} }))
vi.mock('@/hooks/useMarketData', () => ({
  useMarketData: () => ({
    data: new Map(),
    isConnected: true,
    isAuthenticated: true,
    isFallbackMode: false,
  }),
}))

import Scalping from './Scalping'

const openPage = (figures: Record<string, string>) => {
  mocks.getPositions.mockResolvedValue({
    status: 'success',
    data: [{ symbol: SYMBOL, exchange: 'NFO', product: 'NRML', pnl: '0.00', ...figures }],
  })
  renderWithQuery(<Scalping />)
}

const openDialog = async (figures: Record<string, string>) => {
  openPage(figures)
  await userEvent.click(await screen.findByRole('button', { name: 'Set' }))
}

const save = async (stop: string) => {
  await userEvent.type(screen.getByLabelText('Stop-loss price'), stop)
  await userEvent.click(screen.getByRole('button', { name: 'Save' }))
}

describe('a stop set from the position row', () => {
  beforeEach(() => {
    mocks.saveSL.mockReset().mockResolvedValue({ status: 'success' })
  })

  it.each([
    { name: 'long', quantity: '3600', side: 'BUY', stop: '95' },
    { name: 'short', quantity: '-3600', side: 'SELL', stop: '105' },
  ])('is saved for a $name whose figures the broker sends as text', async (row) => {
    await openDialog({ quantity: row.quantity, average_price: '100.00', ltp: '99.50' })
    await save(row.stop)
    expect(mocks.saveSL).toHaveBeenCalledExactlyOnceWith(
      expect.objectContaining({
        symbol: SYMBOL,
        side: row.side,
        quantity: 3600,
        entry_price: 100,
        initial_sl: Number(row.stop),
      })
    )
  })

  it.each(['', 'NA', '0.00'])('takes the last price when the average is "%s"', async (average) => {
    await openDialog({ quantity: '3600', average_price: average, ltp: '99.50' })
    await save('95')
    expect(mocks.saveSL).toHaveBeenCalledExactlyOnceWith(
      expect.objectContaining({ entry_price: 99.5 })
    )
  })

  it('waits for a price instead of saving an entry of 0', async () => {
    await openDialog({ quantity: '3600', average_price: 'NA', ltp: '' })
    await userEvent.type(screen.getByLabelText('Stop-loss price'), '95')
    expect(screen.getByText(/No price is known for this leg yet/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
  })
})

describe('a Close without an answer yet', () => {
  const answerTo = (mock: typeof mocks.closeLeg) => {
    let answer = (_response: object) => {}
    mock.mockReset().mockReturnValueOnce(
      new Promise((resolve) => {
        answer = resolve
      })
    )
    return (response: object) => act(async () => answer(response))
  }
  const isOff = (name: RegExp | string) =>
    screen.getByRole('button', { name }).getAttribute('aria-disabled') === 'true'

  beforeEach(() => {
    openPage({ quantity: '3600', average_price: '100.00', ltp: '99.50' })
  })

  it('switches the button of its row off, and Close all stays on for the others', async () => {
    const answer = answerTo(mocks.closeLeg)
    await userEvent.click(await screen.findByRole('button', { name: 'Close' }))
    expect(isOff('Close')).toBe(true)
    expect(isOff(/Close All/)).toBe(false)

    await answer({ status: 'success' })
    await waitFor(() => expect(isOff('Close')).toBe(false))
  })

  it('leaves F6 to the server, which refuses a second one', async () => {
    const answer = answerTo(mocks.closeAll)
    const message = 'Your Close is already under way. Nothing was sent for this one.'
    mocks.closeAll.mockRejectedValueOnce({ response: { status: 409, data: { message } } })
    await screen.findByRole('button', { name: 'Close' })
    fireEvent.keyDown(window, { key: 'F6' })
    expect(isOff(/Close All/)).toBe(true)
    expect(isOff('Close')).toBe(false)

    await act(async () => {
      fireEvent.keyDown(window, { key: 'F6' })
    })
    expect(mocks.closeAll).toHaveBeenCalledTimes(2)
    expect(toasts.error).toHaveBeenCalledWith(message, undefined)
    expect(isOff(/Close All/)).toBe(true)

    await answer({ status: 'success' })
    await waitFor(() => expect(isOff(/Close All/)).toBe(false))
  })

  it.each([
    [true, 0],
    [false, 1],
    [undefined, 1],
  ])('says why nothing was closed unless the server has (%s)', async (is_shown, times) => {
    const message = 'The position book could not be read, so nothing was closed.'
    const refusal = { response: { status: 502, data: { status: 'error', message, is_shown } } }
    mocks.closeAll.mockReset().mockRejectedValue(refusal)
    mocks.closeLeg.mockReset().mockRejectedValue(refusal)
    toasts.error.mockClear()
    await userEvent.click(await screen.findByRole('button', { name: 'Close' }))
    expect(toasts.error).toHaveBeenCalledTimes(times)
    await act(async () => {
      fireEvent.keyDown(window, { key: 'F6' })
    })
    expect(toasts.error).toHaveBeenCalledTimes(times * 2)
  })

  it('says which positions Close all has left out', async () => {
    const message = `Closed 1 scalping position(s). Left out: ${SYMBOL}.`
    mocks.closeAll.mockReset().mockResolvedValue({ status: 'success', message, left_out: [SYMBOL] })
    await screen.findByRole('button', { name: 'Close' })
    await act(async () => {
      fireEvent.keyDown(window, { key: 'F6' })
    })
    expect(toasts.warning).toHaveBeenCalledWith(message, undefined)
  })
})
