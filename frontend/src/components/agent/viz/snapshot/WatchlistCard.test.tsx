import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, within } from '@testing-library/react'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/lib/MarketDataManager', () => import('@/test/marketDataHarness'))

const client = vi.hoisted(() => ({ post: vi.fn(), put: vi.fn() }))
vi.mock('@/api/client', () => ({ webClient: client }))

import { ViewHostContext } from '@/lib/agent/viewScope'
import { feed } from '@/test/marketDataHarness'
import { SnapshotCard } from './SnapshotCard'

const AS_OF = 1796964300

const WATCHLIST = {
  read: 'multi_quotes',
  args: {
    symbols: [
      { symbol: 'SBIN', exchange: 'NSE' },
      { symbol: 'INFY', exchange: 'NSE' },
      { symbol: 'NIFTY', exchange: 'NSE_INDEX' },
    ],
  },
  data: {
    requested: 3,
    results_returned: 3,
    results: [
      {
        symbol: 'SBIN',
        exchange: 'NSE',
        data: {
          ltp: 812.4,
          open: 805,
          high: 815.9,
          low: 801.25,
          prev_close: 803.1,
          volume: 10234567,
        },
      },
      {
        symbol: 'INFY',
        exchange: 'NSE',
        data: { ltp: 1480.2, open: 1500, high: 1503.4, low: 1476.1, prev_close: 1502.65 },
      },
      {
        symbol: 'NIFTY',
        exchange: 'NSE_INDEX',
        data: { ltp: 23873.45, high: 23950, low: 23810.2, prev_close: 23914.45 },
      },
    ],
  },
  as_of: AS_OF,
  mode: 'live',
}

/**
 * Each instrument's closes are chosen so the first-close fallback and the
 * reference close disagree: SBIN ends below its first close but above the
 * reference, INFY ends above its first close but below the reference.
 */
const SERIES: Record<string, { closes: number[]; reference: number | null }> = {
  SBIN: { closes: [815, 810, 812.4], reference: 803.1 },
  INFY: { closes: [1470, 1475, 1480.2], reference: 1502.65 },
  NIFTY: { closes: [23850, 23873.45], reference: null },
}

function history(symbol: string) {
  const { closes, reference } = SERIES[symbol]
  return {
    data: {
      status: 'success',
      data: {
        symbol,
        interval: '5m',
        candles: closes.map((close, index) => ({
          timestamp: `2026-12-11T09:${String(15 + index * 5).padStart(2, '0')}:00+05:30`,
          close,
        })),
        reference_close: reference,
        reference_source: reference === null ? null : 'previous_close',
      },
      source: `Candles ${symbol} 5m`,
      as_of: AS_OF,
      cached: false,
    },
  }
}

function renderCard(spec: unknown, conversationId: number | null = 7) {
  const queries = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queries}>
      <ViewHostContext.Provider value={{ conversationId }}>{children}</ViewHostContext.Provider>
    </QueryClientProvider>
  )
  return render(<SnapshotCard spec={spec} source="Quotes SBIN, INFY, NIFTY" />, { wrapper })
}

function row(symbol: string): HTMLElement {
  const item = document.querySelector<HTMLElement>(`li[data-symbol="${symbol}"]`)
  if (!item) throw new Error(`no row for ${symbol}`)
  return item
}

beforeEach(() => {
  feed.reset()
  client.post.mockReset()
  client.post.mockImplementation(async (_url: string, body: { args: { symbol: string } }) =>
    history(body.args.symbol)
  )
})

describe('the watchlist card', () => {
  it('draws one row per instrument with its price, change and day range', () => {
    renderCard(WATCHLIST)

    expect(screen.getByText('3 instruments')).toBeInTheDocument()
    const sbin = within(row('SBIN'))
    expect(sbin.getByText('812.40')).toBeInTheDocument()
    expect(sbin.getByText('+9.30 (+1.16%)')).toHaveAttribute('data-tone', 'up')
    expect(
      sbin.getByRole('img', { name: 'Day range: 801.25 to 815.90, last 812.40' })
    ).toBeInTheDocument()

    const infy = within(row('INFY'))
    expect(infy.getByText('1,480.20')).toBeInTheDocument()
    expect(infy.getByText('-22.45 (-1.49%)')).toHaveAttribute('data-tone', 'down')
  })

  it('posts one history read per row: five minute candles, the last session up to the snapshot day', async () => {
    renderCard(WATCHLIST)

    await screen.findAllByRole('img', { name: /five minute closes/ })
    expect(client.post).toHaveBeenCalledTimes(3)
    for (const [symbol, exchange] of [
      ['SBIN', 'NSE'],
      ['INFY', 'NSE'],
      ['NIFTY', 'NSE_INDEX'],
    ]) {
      expect(client.post).toHaveBeenCalledWith('/agent/api/view-data', {
        conversation_id: 7,
        tool: 'history',
        args: {
          symbol,
          exchange,
          interval: '5m',
          start_date: '2026-12-04',
          end_date: '2026-12-11',
          sessions: 1,
        },
      })
    }
  })

  it('colours each line against the reference close the read answered', async () => {
    renderCard(WATCHLIST)

    const sbin = await within(row('SBIN')).findByRole('img', {
      name: 'SBIN today: 3 five minute closes',
    })
    expect(sbin).toHaveAttribute('data-tone', 'up')
    const infy = await within(row('INFY')).findByRole('img', {
      name: 'INFY today: 3 five minute closes',
    })
    expect(infy).toHaveAttribute('data-tone', 'down')
    const nifty = await within(row('NIFTY')).findByRole('img', {
      name: 'NIFTY today: 2 five minute closes',
    })
    expect(nifty).toHaveAttribute('data-tone', 'up')
  })

  it('draws no line for a row whose read failed, and keeps the rest', async () => {
    client.post.mockImplementation(async (_url: string, body: { args: { symbol: string } }) => {
      if (body.args.symbol === 'INFY') throw new Error('broker down')
      return history(body.args.symbol)
    })
    renderCard(WATCHLIST)

    await within(row('SBIN')).findByRole('img', { name: /five minute closes/ })
    await within(row('NIFTY')).findByRole('img', { name: /five minute closes/ })
    expect(within(row('INFY')).queryByRole('img', { name: /five minute closes/ })).toBeNull()
    expect(within(row('INFY')).getByText('1,480.20')).toBeInTheDocument()
  })

  it('reads nothing and draws no line before the chat is saved', () => {
    renderCard(WATCHLIST, null)

    expect(within(row('SBIN')).getByText('812.40')).toBeInTheDocument()
    expect(screen.queryByRole('img', { name: /five minute closes/ })).toBeNull()
    expect(client.post).not.toHaveBeenCalled()
  })

  it('names an instrument the broker refused and reads no line for it', async () => {
    renderCard({
      ...WATCHLIST,
      data: {
        results: [
          WATCHLIST.data.results[0],
          { symbol: 'NOPE', exchange: 'NSE', error: 'Symbol not found' },
        ],
      },
    })

    expect(within(row('NOPE')).getByText('No quote: Symbol not found')).toBeInTheDocument()
    await within(row('SBIN')).findByRole('img', { name: /five minute closes/ })
    expect(client.post).toHaveBeenCalledTimes(1)
  })

  it('writes prices that end in zero with two decimals beside ones that do not', () => {
    renderCard(
      {
        ...WATCHLIST,
        data: {
          results: [
            { symbol: 'RELIANCE', exchange: 'NSE', data: { ltp: 3071.2, prev_close: 3060 } },
            { symbol: 'TCS', exchange: 'NSE', data: { ltp: 2921.75, prev_close: 2930 } },
          ],
        },
      },
      null
    )
    expect(within(row('RELIANCE')).getByText('3,071.20')).toBeInTheDocument()
    expect(within(row('RELIANCE')).getByText('+11.20 (+0.37%)')).toBeInTheDocument()
    expect(within(row('TCS')).getByText('2,921.75')).toBeInTheDocument()
    expect(within(row('TCS')).getByText('-8.25 (-0.28%)')).toBeInTheDocument()
  })

  it('says an empty answer is empty', () => {
    renderCard({ ...WATCHLIST, data: { results: [] } })
    expect(screen.getByText('No quotes came back.')).toBeInTheDocument()
  })
})
