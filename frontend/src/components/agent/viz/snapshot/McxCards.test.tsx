import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/lib/MarketDataManager', () => import('@/test/marketDataHarness'))

const client = vi.hoisted(() => ({ post: vi.fn(), put: vi.fn() }))
vi.mock('@/api/client', () => ({ webClient: client }))

import { ViewHostContext } from '@/lib/agent/viewScope'
import { feed } from '@/test/marketDataHarness'
import { BUDGET } from '../live'
import { SnapshotCard } from './SnapshotCard'

const AS_OF = 1796998200

const CRUDE = 'CRUDEOIL19DEC26FUT'
const GOLD = 'GOLDM31DEC26FUT'
const SILVER = 'SILVERM31DEC26FUT'
const GAS = 'NATURALGAS24DEC26FUT'

function snapshot(read: string, args: Record<string, unknown>, data: Record<string, unknown>) {
  return { read, args, data, as_of: AS_OF, mode: 'live' }
}

const CRUDE_QUOTE = snapshot(
  'quotes',
  { symbol: CRUDE, exchange: 'MCX' },
  {
    symbol: CRUDE,
    exchange: 'MCX',
    quote: {
      ltp: 6123,
      open: 6090,
      high: 6141,
      low: 6072,
      prev_close: 6087,
      volume: 48213,
      bid: 6122,
      ask: 6124,
      oi: 21840,
    },
  }
)

const GAS_DEPTH = snapshot(
  'depth',
  { symbol: GAS, exchange: 'MCX' },
  {
    symbol: GAS,
    exchange: 'MCX',
    depth: {
      ltp: 285.3,
      prev_close: 281.9,
      bids: [
        { price: 285.3, quantity: 12 },
        { price: 285.2, quantity: 30 },
        { price: 285.1, quantity: 18 },
      ],
      asks: [
        { price: 285.4, quantity: 8 },
        { price: 285.5, quantity: 25 },
      ],
      totalbuyqty: 1250,
      totalsellqty: 980,
    },
  }
)

const MCX_WATCHLIST = snapshot(
  'multi_quotes',
  {
    symbols: [CRUDE, GOLD, SILVER, GAS].map((symbol) => ({ symbol, exchange: 'MCX' })),
  },
  {
    results: [
      {
        symbol: CRUDE,
        exchange: 'MCX',
        data: { ltp: 6123, prev_close: 6087, high: 6141, low: 6072 },
      },
      {
        symbol: GOLD,
        exchange: 'MCX',
        data: { ltp: 76450, prev_close: 76510, high: 76620, low: 76300 },
      },
      {
        symbol: SILVER,
        exchange: 'MCX',
        data: { ltp: 92310, prev_close: 91980, high: 92400, low: 91850 },
      },
      {
        symbol: GAS,
        exchange: 'MCX',
        data: { ltp: 285.3, prev_close: 281.9, high: 286, low: 280.5 },
      },
    ],
  }
)

function renderCard(spec: unknown, conversationId: number | null = 7) {
  const queries = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queries}>
      <ViewHostContext.Provider value={{ conversationId }}>{children}</ViewHostContext.Provider>
    </QueryClientProvider>
  )
  return render(<SnapshotCard spec={spec} />, { wrapper })
}

function row(symbol: string): HTMLElement {
  const item = document.querySelector<HTMLElement>(`li[data-symbol="${symbol}"]`)
  if (!item) throw new Error(`no row for ${symbol}`)
  return item
}

beforeEach(() => {
  feed.reset()
  BUDGET.reset()
  client.post.mockReset()
  client.post.mockImplementation(async (_url: string, body: { args: { symbol: string } }) => ({
    data: {
      status: 'success',
      data: {
        candles: [
          { timestamp: '2026-12-11T18:00:00+05:30', close: 100 },
          { timestamp: '2026-12-11T18:05:00+05:30', close: 101 },
        ],
        reference_close: 99,
      },
      source: `Candles ${body.args.symbol} 5m`,
      as_of: AS_OF,
      cached: false,
    },
  }))
})

describe('MCX snapshot cards', () => {
  it('writes a whole rupee tick price with two decimals, and its change with two', () => {
    renderCard(CRUDE_QUOTE, null)

    expect(screen.getByText(CRUDE)).toBeInTheDocument()
    expect(screen.getByText('MCX')).toBeInTheDocument()
    expect(screen.getByText('6,123.00')).toBeInTheDocument()
    expect(screen.getByText('+36.00 (+0.59%)')).toHaveAttribute('data-tone', 'up')
    expect(screen.getByText('Bid').nextElementSibling).toHaveTextContent('6,122.00')
    expect(screen.getByText('Ask').nextElementSibling).toHaveTextContent('6,124.00')
    expect(screen.getByText('Open interest').nextElementSibling).toHaveTextContent('21,840')
    expect(
      screen.getByRole('img', { name: 'Day range: 6,072.00 to 6,141.00, last 6,123.00' })
    ).toBeInTheDocument()
  })

  it('draws the natural gas book in its tick, with whole quantities', () => {
    const { container } = renderCard(GAS_DEPTH, null)

    expect(container.querySelector('[data-best="bid"]')).toHaveTextContent('12285.30')
    expect(container.querySelector('[data-best="ask"]')).toHaveTextContent('8285.40')
    const bids = within(screen.getByRole('list', { name: 'Bids, best first' }))
    expect(bids.getByText('285.20')).toBeInTheDocument()
    expect(bids.getByText('30')).toBeInTheDocument()
    expect(screen.getByText('Spread').nextElementSibling).toHaveTextContent('0.10')
    expect(screen.getByText('Spread % of mid').nextElementSibling).toHaveTextContent('0.035%')
    expect(screen.getByText('1,250 (56.1%)')).toBeInTheDocument()
    expect(screen.getByText('980 (43.9%)')).toBeInTheDocument()
    expect(screen.getByText('+3.40 (+1.21%)')).toHaveAttribute('data-tone', 'up')
  })

  it('lists the four contracts, each reading its own line on MCX', async () => {
    renderCard(MCX_WATCHLIST)

    expect(within(row(CRUDE)).getByText('6,123.00')).toBeInTheDocument()
    expect(within(row(GOLD)).getByText('76,450.00')).toBeInTheDocument()
    expect(within(row(GOLD)).getByText('-60.00 (-0.08%)')).toHaveAttribute('data-tone', 'down')
    expect(within(row(SILVER)).getByText('92,310.00')).toBeInTheDocument()
    expect(within(row(GAS)).getByText('285.30')).toBeInTheDocument()

    await waitFor(() =>
      expect(screen.getAllByRole('img', { name: /five minute closes/ }).length).toBe(4)
    )
    for (const symbol of [CRUDE, GOLD, SILVER, GAS]) {
      expect(client.post).toHaveBeenCalledWith(
        '/agent/api/view-data',
        expect.objectContaining({
          tool: 'history',
          args: expect.objectContaining({ symbol, exchange: 'MCX', interval: '5m', sessions: 1 }),
        })
      )
    }
  })

  it('signs a fall in its percent as well as its move, on the quote and the depth header', () => {
    const gold = renderCard(
      snapshot(
        'quotes',
        { symbol: GOLD, exchange: 'MCX' },
        { symbol: GOLD, exchange: 'MCX', quote: { ltp: 76322, prev_close: 76510 } }
      ),
      null
    )
    expect(screen.getByText('-188.00 (-0.25%)')).toHaveAttribute('data-tone', 'down')
    gold.unmount()

    const { depth: book, ...rest } = GAS_DEPTH.data as { depth: Record<string, unknown> }
    renderCard({ ...GAS_DEPTH, data: { ...rest, depth: { ...book, prev_close: 289.6 } } }, null)
    expect(screen.getByText('-4.30 (-1.48%)')).toHaveAttribute('data-tone', 'down')
  })

  it('lists a crude oil NRML position with its prices in two decimals', () => {
    renderCard(
      snapshot(
        'positions',
        {},
        {
          count: 1,
          positions: [
            {
              symbol: CRUDE,
              exchange: 'MCX',
              product: 'NRML',
              quantity: 100,
              average_price: 6087,
              ltp: 6123,
              pnl: 3600,
            },
          ],
        }
      ),
      null
    )

    const cells = within(within(screen.getByRole('table')).getAllByRole('row')[1]).getAllByRole(
      'cell'
    )
    expect(cells[0]).toHaveTextContent(CRUDE)
    expect(cells[0]).toHaveTextContent('MCX, NRML')
    expect(cells[1]).toHaveTextContent('100')
    expect(cells[2]).toHaveTextContent('6,087.00')
    expect(cells[3]).toHaveTextContent('6,123.00')
    expect(within(cells[4]).getByText('+3,600.00')).toHaveAttribute('data-tone', 'up')
  })

  it('goes live on MCX with the exact contract symbol', async () => {
    const user = userEvent.setup()
    renderCard(CRUDE_QUOTE, null)

    await user.click(screen.getByRole('button', { name: `Go live with ${CRUDE}` }))

    expect(feed.live()).toEqual([`MCX:${CRUDE}:Quote`])
    expect(screen.getByText('Live Quote')).toBeInTheDocument()
  })

  it('goes live on the natural gas book in Depth mode', async () => {
    const user = userEvent.setup()
    renderCard(GAS_DEPTH, null)

    await user.click(screen.getByRole('button', { name: `Go live with the ${GAS} order book` }))

    expect(feed.live()).toEqual([`MCX:${GAS}:Depth`])
  })

  it('goes live on the MCX watchlist, one subscription per contract', async () => {
    const user = userEvent.setup()
    renderCard(MCX_WATCHLIST, null)

    await user.click(screen.getByRole('button', { name: 'Go live with 4 instruments' }))

    expect(feed.live()).toEqual([
      `MCX:${CRUDE}:Quote`,
      `MCX:${GOLD}:Quote`,
      `MCX:${SILVER}:Quote`,
      `MCX:${GAS}:Quote`,
    ])
  })
})

describe('A bare underlying read as its near month', () => {
  const nearCrude = { from: 'CRUDEOIL', symbol: CRUDE, exchange: 'MCX', expiry: '19-DEC-26' }

  it('names the contract as the near month of what was asked, and goes live on the contract', async () => {
    const user = userEvent.setup()
    renderCard({ ...CRUDE_QUOTE, resolved: [nearCrude] }, null)

    expect(screen.getByText(`CRUDEOIL, near month: ${CRUDE}`)).toBeInTheDocument()
    expect(screen.getByText('6,123.00')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: `Go live with ${CRUDE}` }))
    expect(feed.live()).toEqual([`MCX:${CRUDE}:Quote`])
  })

  it('marks only the resolved row of a watchlist', async () => {
    renderCard({ ...MCX_WATCHLIST, resolved: [nearCrude] }, null)

    expect(within(row(CRUDE)).getByText('MCX, near month of CRUDEOIL')).toBeInTheDocument()
    expect(within(row(GOLD)).getByText('MCX')).toBeInTheDocument()
    expect(within(row(GOLD)).queryByText(/near month/)).toBeNull()
  })

  it('names the depth card the same way', () => {
    const nearGas = { from: 'NATURALGAS', symbol: GAS, exchange: 'MCX' }
    renderCard({ ...GAS_DEPTH, resolved: [nearGas] }, null)

    expect(screen.getByText(`NATURALGAS, near month: ${GAS}`)).toBeInTheDocument()
  })

  it('says the contract expires today on the card and on the watchlist row', () => {
    const expiring = { ...nearCrude, expires_today: true }
    const quote = renderCard({ ...CRUDE_QUOTE, resolved: [expiring] }, null)
    expect(screen.getByText(`CRUDEOIL, near month: ${CRUDE} (expires today)`)).toBeInTheDocument()
    quote.unmount()

    renderCard({ ...MCX_WATCHLIST, resolved: [expiring] }, null)
    expect(
      within(row(CRUDE)).getByText('MCX, near month of CRUDEOIL (expires today)')
    ).toBeInTheDocument()
  })

  it('keeps the contract as the heading when the resolved entry is for another contract', () => {
    renderCard({ ...CRUDE_QUOTE, resolved: [{ ...nearCrude, symbol: GOLD }] }, null)

    expect(screen.getByText(CRUDE)).toBeInTheDocument()
    expect(screen.queryByText(/near month/)).toBeNull()
  })
})
