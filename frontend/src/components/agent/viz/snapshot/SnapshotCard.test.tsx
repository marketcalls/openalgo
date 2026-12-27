import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/lib/MarketDataManager', () => import('@/test/marketDataHarness'))

const client = vi.hoisted(() => ({ post: vi.fn(), put: vi.fn() }))
vi.mock('@/api/client', () => ({ webClient: client }))

import { feed } from '@/test/marketDataHarness'
import { BUDGET } from '../live'
import { SnapshotCard } from './SnapshotCard'

const AS_OF = 1796964300

const SBIN_QUOTE = {
  read: 'quotes',
  args: { symbol: 'SBIN', exchange: 'NSE' },
  data: {
    symbol: 'SBIN',
    exchange: 'NSE',
    quote: {
      ltp: 812.4,
      open: 805,
      high: 815.9,
      low: 801.25,
      prev_close: 803.1,
      volume: 10234567,
      bid: 812.35,
      ask: 812.45,
      oi: 0,
    },
  },
  as_of: AS_OF,
  mode: 'live',
}

const SBIN_DEPTH = {
  read: 'depth',
  args: { symbol: 'SBIN', exchange: 'NSE' },
  data: {
    symbol: 'SBIN',
    exchange: 'NSE',
    depth: {
      ltp: 812.4,
      prev_close: 803.1,
      bids: [
        { price: 812.35, quantity: 1500 },
        { price: 812.3, quantity: 4200 },
        { price: 812.25, quantity: 900 },
        { price: 0, quantity: 0 },
      ],
      asks: [
        { price: 812.45, quantity: 2300 },
        { price: 812.5, quantity: 800 },
      ],
      totalbuyqty: 412000,
      totalsellqty: 388500,
    },
  },
  as_of: AS_OF,
  mode: 'live',
}

beforeEach(() => {
  feed.reset()
  BUDGET.reset()
  client.post.mockReset()
})

describe('the quote card', () => {
  it('draws the last price, the change against the previous close and the session', () => {
    render(<SnapshotCard spec={SBIN_QUOTE} source="Quote SBIN" />)

    expect(screen.getByText('SBIN')).toBeInTheDocument()
    expect(screen.getByText('NSE')).toBeInTheDocument()
    expect(screen.getByText('812.40')).toBeInTheDocument()
    const chip = screen.getByText('+9.30 (+1.16%)')
    expect(chip).toHaveAttribute('data-tone', 'up')
    for (const [label, value] of [
      ['Open', '805.00'],
      ['High', '815.90'],
      ['Low', '801.25'],
      ['Prev close', '803.10'],
      ['Bid', '812.35'],
      ['Ask', '812.45'],
      ['Volume', '1.02 Cr'],
    ]) {
      expect(screen.getByText(label).nextElementSibling).toHaveTextContent(value)
    }
    expect(
      screen.getByRole('img', { name: 'Day range: 801.25 to 815.90, last 812.40' })
    ).toBeInTheDocument()
    expect(
      screen.getByText('Snapshot 11 Dec 2026, 10:15 IST. Source: Quote SBIN')
    ).toBeInTheDocument()
  })

  it('shows open interest only when there is some', () => {
    expect(render(<SnapshotCard spec={SBIN_QUOTE} />).queryByText('Open interest')).toBeNull()

    render(
      <SnapshotCard
        spec={{
          ...SBIN_QUOTE,
          args: {},
          data: {
            symbol: 'NIFTY30DEC26FUT',
            exchange: 'NFO',
            quote: { ltp: 24010, prev_close: 24100, oi: 12345600 },
          },
        }}
      />
    )
    expect(screen.getByText('Open interest').nextElementSibling).toHaveTextContent('1.23 Cr')
  })

  it('colours a fall red and says it in its sign', () => {
    render(
      <SnapshotCard
        spec={{
          ...SBIN_QUOTE,
          data: { symbol: 'INFY', exchange: 'NSE', quote: { ltp: 1480.2, prev_close: 1502.65 } },
        }}
      />
    )
    expect(screen.getByText('-22.45 (-1.49%)')).toHaveAttribute('data-tone', 'down')
  })

  it('writes every price with at least two decimals, so a price ending in zero keeps it', () => {
    render(
      <SnapshotCard
        spec={{
          ...SBIN_QUOTE,
          data: {
            symbol: 'RELIANCE',
            exchange: 'NSE',
            quote: { ltp: 3071.2, open: 3050, high: 3080.5, low: 2921.75, prev_close: 3060 },
          },
        }}
      />
    )
    expect(screen.getByText('3,071.20')).toBeInTheDocument()
    expect(screen.getByText('Open').nextElementSibling).toHaveTextContent('3,050.00')
    expect(screen.getByText('High').nextElementSibling).toHaveTextContent('3,080.50')
    expect(screen.getByText('Low').nextElementSibling).toHaveTextContent('2,921.75')
    expect(screen.getByText('+11.20 (+0.37%)')).toHaveAttribute('data-tone', 'up')
  })

  it("writes a currency pair's prices and change in its four decimal tick", () => {
    render(
      <SnapshotCard
        spec={{
          ...SBIN_QUOTE,
          data: {
            symbol: 'USDINR30DEC26FUT',
            exchange: 'CDS',
            quote: { ltp: 83.2525, prev_close: 83.21, high: 83.3, low: 83.2 },
          },
        }}
      />
    )
    expect(screen.getByText('83.2525')).toBeInTheDocument()
    expect(screen.getByText('High').nextElementSibling).toHaveTextContent('83.3000')
    expect(screen.getByText('+0.0425 (+0.05%)')).toHaveAttribute('data-tone', 'up')
  })

  it('marks an Analyzer read', () => {
    render(<SnapshotCard spec={{ ...SBIN_QUOTE, mode: 'analyze' }} />)
    expect(screen.getByText('Analyzer')).toBeInTheDocument()
  })

  it('says no quote came back rather than drawing blanks', () => {
    render(<SnapshotCard spec={{ ...SBIN_QUOTE, data: { symbol: 'SBIN', exchange: 'NSE' } }} />)
    expect(screen.getByText('No quote came back for SBIN on NSE.')).toBeInTheDocument()
  })
})

describe('the depth card', () => {
  it('draws both sides, best first, with the best bid and ask marked', () => {
    const { container } = render(<SnapshotCard spec={SBIN_DEPTH} />)

    const bids = screen.getByRole('list', { name: 'Bids, best first' })
    const asks = screen.getByRole('list', { name: 'Asks, best first' })
    expect(within(bids).getAllByRole('listitem')).toHaveLength(3)
    expect(within(asks).getAllByRole('listitem')).toHaveLength(2)

    const bestBid = container.querySelector('[data-best="bid"]')
    const bestAsk = container.querySelector('[data-best="ask"]')
    expect(bestBid).toHaveTextContent('1,500812.35')
    expect(bestAsk).toHaveTextContent('2,300812.45')
    expect(container.querySelectorAll('[data-best]')).toHaveLength(2)
  })

  it('sizes each level by its quantity against the largest in the book', () => {
    render(<SnapshotCard spec={SBIN_DEPTH} />)
    const level = within(screen.getByRole('list', { name: 'Bids, best first' }))
      .getByText('4,200')
      .closest('li')
    const bar = level?.querySelector('[aria-hidden]') as HTMLElement
    expect(bar.style.width).toBe('100%')
    const best = screen
      .getByText('2,300')
      .closest('li')
      ?.querySelector('[aria-hidden]') as HTMLElement
    expect(Number.parseFloat(best.style.width)).toBeCloseTo((2300 / 4200) * 100, 3)
  })

  it('works out the spread, its share of the mid, and the bid against ask imbalance', () => {
    render(<SnapshotCard spec={SBIN_DEPTH} />)

    expect(screen.getByText('Best bid').nextElementSibling).toHaveTextContent('812.35')
    expect(screen.getByText('Best ask').nextElementSibling).toHaveTextContent('812.45')
    expect(screen.getByText('Spread').nextElementSibling).toHaveTextContent('0.10')
    expect(screen.getByText('Spread % of mid').nextElementSibling).toHaveTextContent('0.012%')
    expect(
      screen.getByRole('img', {
        name: 'Total bid quantity 4,12,000 against ask quantity 3,88,500: 51.5% bids, 48.5% asks',
      })
    ).toBeInTheDocument()
    expect(screen.getByText('4,12,000 (51.5%)')).toBeInTheDocument()
    expect(screen.getByText('3,88,500 (48.5%)')).toBeInTheDocument()
  })

  it('says an instrument with no book has none', () => {
    render(
      <SnapshotCard
        spec={{
          ...SBIN_DEPTH,
          data: { symbol: 'NIFTY', exchange: 'NSE_INDEX', depth: { ltp: 23873.45 } },
        }}
      />
    )
    expect(screen.getByText('No order book came back for NIFTY on NSE_INDEX.')).toBeInTheDocument()
    expect(screen.queryByText('Best bid')).toBeNull()
  })
})

describe('Go live', () => {
  it('swaps a quote for the realtime card in Quote mode, in place', async () => {
    const user = userEvent.setup()
    render(<SnapshotCard spec={SBIN_QUOTE} source="Quote SBIN" />)
    expect(feed.opened).toEqual([])

    await user.click(screen.getByRole('button', { name: 'Go live with SBIN' }))

    expect(screen.getByText('Live Quote')).toBeInTheDocument()
    expect(feed.live()).toEqual(['NSE:SBIN:Quote'])
    expect(screen.queryByRole('button', { name: /Go live/ })).toBeNull()
    expect(screen.getByText('812.40')).toBeInTheDocument()
  })

  it('swaps a depth ladder for the realtime card in Depth mode', async () => {
    const user = userEvent.setup()
    render(<SnapshotCard spec={SBIN_DEPTH} />)

    await user.click(screen.getByRole('button', { name: 'Go live with the SBIN order book' }))

    expect(screen.getByText('Live Depth')).toBeInTheDocument()
    expect(feed.live()).toEqual(['NSE:SBIN:Depth'])
  })

  it('swaps a watchlist for the realtime card in Quote mode, one subscription per instrument', async () => {
    const user = userEvent.setup()
    render(
      <SnapshotCard
        spec={{
          read: 'multi_quotes',
          args: { symbols: [{ symbol: 'SBIN', exchange: 'NSE' }] },
          data: {
            results: [
              { symbol: 'SBIN', exchange: 'NSE', data: { ltp: 812.4, prev_close: 803.1 } },
              { symbol: 'NIFTY', exchange: 'NSE_INDEX', data: { ltp: 23873.45 } },
            ],
          },
          as_of: AS_OF,
          mode: 'live',
        }}
      />
    )

    await user.click(screen.getByRole('button', { name: 'Go live with 2 instruments' }))

    expect(screen.getByText('Live Quote')).toBeInTheDocument()
    expect(feed.live()).toEqual(['NSE:SBIN:Quote', 'NSE_INDEX:NIFTY:Quote'])
  })

  it('is not offered on an account card', () => {
    render(
      <SnapshotCard
        spec={{ read: 'funds', data: { funds: { availablecash: 1000 } }, as_of: AS_OF }}
      />
    )
    expect(screen.queryByRole('button', { name: /Go live/ })).toBeNull()
  })
})

describe('a malformed frame', () => {
  it('draws one short sentence, never a crash', () => {
    for (const spec of [
      null,
      42,
      { read: 'quotes' },
      { read: 'sankey', data: {} },
      { read: 'quotes', data: {} },
      { read: 'depth', data: { depth: 'none' } },
      { read: 'multi_quotes', data: { results: 'none' } },
      { read: 'positions', data: { positions: 'none' } },
      { read: 'holdings', data: { holdings: { SBIN: 1 } } },
      { read: 'order_book', data: {} },
      { read: 'funds', data: { funds: [] } },
    ]) {
      const { unmount } = render(<SnapshotCard spec={spec} title="SBIN" />)
      expect(screen.getByText(/could not be drawn/)).toBeInTheDocument()
      unmount()
    }
  })
})
