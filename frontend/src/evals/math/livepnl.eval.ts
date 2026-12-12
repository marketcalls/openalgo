import { expect, test, vi } from 'vitest'
import { useLivePrice } from '@/hooks/useLivePrice'
import { renderHook, waitFor } from '@/test/test-utils'
import { mathData, recorder } from './measure'

interface Sequence {
  id: string
  mark: number
  expected: { total: number; open_quantity: number; average_price: number; realized: number }
}

const marketData = new Map<string, { data: { ltp: number }; lastUpdate: number }>()

vi.mock('@/hooks/useMarketData', () => ({
  useMarketData: () => ({
    data: marketData,
    isConnected: true,
    isAuthenticated: true,
    isPaused: false,
    isFallbackMode: false,
    error: null,
  }),
}))

vi.mock('@/hooks/useMarketStatus', () => ({
  useMarketStatus: () => ({ isMarketOpen: () => true, isAnyMarketOpen: () => true }),
}))

vi.mock('@/stores/authStore', () => ({ useAuthStore: () => ({ apiKey: 'eval' }) }))

vi.mock('@/api/trading', () => ({
  tradingApi: { getMultiQuotes: vi.fn(async () => ({ status: 'success', results: [] })) },
}))

const open = mathData<{ sequences: Sequence[] }>('fill_sequences').sequences.filter(
  (sequence) => sequence.expected.open_quantity !== 0
)

/**
 * Each open position as the positions page receives it, marked live at the
 * sequence's mark. A live broker reports realized P&L inside `pnl` and has no
 * `today_realized_pnl`; the sandbox sends that field.
 */
async function livePnl(withTodayRealized: boolean): Promise<Map<string, number>> {
  marketData.clear()
  const items = open.map((sequence) => {
    marketData.set(`NFO:${sequence.id}`, { data: { ltp: sequence.mark }, lastUpdate: Date.now() })
    return {
      symbol: sequence.id,
      exchange: 'NFO',
      quantity: sequence.expected.open_quantity,
      average_price: sequence.expected.average_price,
      ltp: sequence.expected.average_price,
      pnl: sequence.expected.realized,
      ...(withTodayRealized ? { today_realized_pnl: sequence.expected.realized } : {}),
    }
  })
  const { result } = renderHook(() => useLivePrice(items, { enabled: true }))
  await waitFor(() => expect(result.current.data[0]?.ltp).toBe(open[0].mark))
  return new Map(result.current.data.map((item) => [item.symbol, item.pnl ?? Number.NaN]))
}

test('frontend-live-pnl-broker', async ({ task }) => {
  const record = recorder(task.meta)
  const found = await livePnl(false)
  for (const sequence of open) {
    record(
      `total_${sequence.id}`,
      found.get(sequence.id) ?? Number.NaN,
      sequence.expected.total,
      'rupees'
    )
  }
})

test('frontend-live-pnl-sandbox', async ({ task }) => {
  const record = recorder(task.meta)
  const found = await livePnl(true)
  for (const sequence of open) {
    record(
      `total_${sequence.id}`,
      found.get(sequence.id) ?? Number.NaN,
      sequence.expected.total,
      'rupees'
    )
  }
})
