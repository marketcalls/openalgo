import { beforeEach, describe, expect, it, vi } from 'vitest'
import { render, screen, userEvent, within } from '@/test/test-utils'
import type { OptionChainResponse, OptionData, OptionStrike } from '@/types/option-chain'
import { LOCALSTORAGE_KEY } from '@/types/option-chain'
import OptionChain from './OptionChain'

/**
 * The PCR card of the option chain page, worked from the chain it is served.
 * Calls 12,00,000 + 30,00,000 = 42,00,000 and puts 24,00,000 + 15,00,000 =
 * 39,00,000 give 0.9286, written 0.93.
 */

const useOptionChainLive = vi.fn()

vi.mock('@/hooks/useOptionChainLive', () => ({
  useOptionChainLive: (...a: unknown[]) => useOptionChainLive(...a),
}))
vi.mock('@/hooks/useSupportedExchanges', () => {
  const exchanges = [{ value: 'NFO', label: 'NFO' }]
  const value = {
    toolsFnoExchanges: exchanges,
    defaultToolsFnoExchange: 'NFO',
    defaultUnderlyings: { NFO: ['NIFTY'] },
  }
  return { useSupportedExchanges: () => value }
})
vi.mock('@/api/oi-profile', () => ({
  oiProfileApi: {
    getUnderlyings: vi.fn().mockResolvedValue({ status: 'success', underlyings: ['NIFTY'] }),
    getExpiries: vi.fn().mockResolvedValue({ status: 'success', expiries: ['29-DEC-26'] }),
  },
}))
vi.mock('@/components/trading', () => ({ PlaceOrderDialog: () => null }))
vi.mock('@/utils/toast', () => ({
  showToast: { error: vi.fn(), success: vi.fn(), warning: vi.fn(), info: vi.fn() },
}))

function leg(symbol: string, oi: number): OptionData {
  return {
    symbol,
    label: '',
    ltp: 100,
    bid: 99.95,
    ask: 100.05,
    bid_qty: 75,
    ask_qty: 75,
    open: 100,
    high: 100,
    low: 100,
    prev_close: 100,
    volume: 1_000,
    oi,
    lotsize: 75,
    tick_size: 0.05,
  }
}

function strike(at: number, callOi: number, putOi: number): OptionStrike {
  return {
    strike: at,
    ce: leg(`NIFTY29DEC26${at}CE`, callOi),
    pe: leg(`NIFTY29DEC26${at}PE`, putOi),
  }
}

function served(chain: OptionStrike[]): OptionChainResponse {
  return {
    status: 'success',
    underlying: 'NIFTY',
    underlying_symbol: 'NIFTY',
    underlying_exchange: 'NSE_INDEX',
    underlying_ltp: 25752.8,
    underlying_prev_close: 25700,
    expiry_date: '29DEC26',
    atm_strike: 25750,
    chain,
  }
}

function serve(chain: OptionStrike[]): void {
  useOptionChainLive.mockReturnValue({
    data: served(chain),
    isLoading: false,
    isConnected: true,
    isStreaming: false,
    isPaused: false,
    error: null,
    lastUpdate: new Date(),
    streamingSymbols: 0,
    refetch: vi.fn(),
  })
}

beforeEach(() => {
  useOptionChainLive.mockReset()
})

describe('Option chain PCR', () => {
  it('is put OI over call OI', () => {
    serve([strike(25700, 1_200_000, 2_400_000), strike(25750, 3_000_000, 1_500_000)])

    render(<OptionChain />)

    expect(screen.getByText('PCR: 0.93')).toBeInTheDocument()
  })

  it('reads as a dash with no call OI, not as a ratio of 0', () => {
    serve([strike(25700, 0, 2_400_000), strike(25750, 0, 1_500_000)])

    render(<OptionChain />)

    expect(screen.getByText('PCR: -')).toBeInTheDocument()
    expect(screen.queryByText('PCR: 0.00')).not.toBeInTheDocument()
  })
})

describe('Option chain strike count', () => {
  beforeEach(() => {
    localStorage.removeItem(LOCALSTORAGE_KEY)
    serve([strike(25750, 100, 100)])
  })

  it('requests the maximum preset and restores it after a reload', async () => {
    const user = userEvent.setup()
    const page = render(<OptionChain />)
    await user.click(screen.getByRole('button', { name: /Strike count, 10 per side/ }))
    await user.click(screen.getByRole('button', { name: '100' }))
    expect(useOptionChainLive.mock.lastCall?.[5]).toBe(100)
    page.unmount()
    render(<OptionChain />)
    expect(useOptionChainLive.mock.lastCall?.[5]).toBe(100)
  })

  it('only commits valid custom counts and supports Enter in the phone sheet', async () => {
    const user = userEvent.setup()
    render(<OptionChain />)
    await user.click(screen.getByRole('button', { name: 'Chain settings' }))
    const sheet = within(screen.getByRole('dialog', { name: 'Chain settings' }))
    await user.click(sheet.getByRole('button', { name: /Strike count/ }))
    const input = screen.getByRole('textbox', { name: 'Custom strike count' })
    for (const value of ['0', '101', '3.5', '1e2', '-1']) {
      await user.clear(input)
      await user.type(input, value)
      expect(screen.getByRole('button', { name: 'Apply' })).toBeDisabled()
      expect(input).toHaveAttribute('aria-invalid', 'true')
    }
    expect(useOptionChainLive.mock.calls.every((call) => call[5] === 10)).toBe(true)
    await user.clear(input)
    await user.type(input, '37{Enter}')
    expect(useOptionChainLive.mock.lastCall?.[5]).toBe(37)
    expect(sheet.getByRole('button', { name: /37 per side/ })).toBeInTheDocument()
  })
})
