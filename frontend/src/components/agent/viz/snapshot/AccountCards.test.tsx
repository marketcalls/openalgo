import { render, screen, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

vi.mock('@/lib/MarketDataManager', () => import('@/test/marketDataHarness'))

const client = vi.hoisted(() => ({ post: vi.fn(), put: vi.fn() }))
vi.mock('@/api/client', () => ({ webClient: client }))

import { SnapshotCard } from './SnapshotCard'

const AS_OF = 1796964300

function spec(read: string, data: Record<string, unknown>, mode = 'live') {
  return { read, args: {}, data: { ok: true, mode, currency: 'INR', ...data }, as_of: AS_OF, mode }
}

function cell(row: HTMLElement, column: number): HTMLElement {
  return within(row).getAllByRole('cell')[column]
}

function bodyRows(): HTMLElement[] {
  return within(screen.getByRole('table')).getAllByRole('row').slice(1)
}

describe('the funds card', () => {
  it('draws available cash and the margin and P&L figures, signed and coloured', () => {
    render(
      <SnapshotCard
        spec={spec('funds', {
          funds: {
            availablecash: '125000.50',
            collateral: '0.00',
            utiliseddebits: '15234.00',
            m2mrealized: '-1200.75',
            m2munrealized: 3450.25,
          },
        })}
        source="Funds"
      />
    )

    expect(screen.getByText('Available cash').nextElementSibling).toHaveTextContent('₹1,25,000.50')
    expect(screen.getByText('Collateral').nextElementSibling).toHaveTextContent('₹0.00')
    expect(screen.getByText('Used margin').nextElementSibling).toHaveTextContent('₹15,234.00')
    expect(screen.getByText('-₹1,200.75')).toHaveAttribute('data-tone', 'down')
    expect(screen.getByText('+₹3,450.25')).toHaveAttribute('data-tone', 'up')
    expect(screen.queryByText('Analyzer')).toBeNull()
  })

  it('marks Analyzer funds, and says when a figure is missing rather than writing zero', () => {
    render(<SnapshotCard spec={spec('funds', { funds: { availablecash: 5000 } }, 'analyze')} />)

    expect(screen.getByText('Analyzer')).toBeInTheDocument()
    const margin = screen.getByText('Used margin').nextElementSibling as HTMLElement
    expect(margin).toHaveTextContent('--')
    expect(within(margin).getByTitle('The broker did not report this figure.')).toBeInTheDocument()
  })

  it('says the broker returned no figures', () => {
    render(<SnapshotCard spec={spec('funds', { funds: {} })} />)
    expect(screen.getByText('The broker returned no fund figures.')).toBeInTheDocument()
  })
})

describe('the positions card', () => {
  const POSITIONS = spec('positions', {
    count: 2,
    positions: [
      {
        symbol: 'SBIN',
        exchange: 'NSE',
        product: 'MIS',
        quantity: '100',
        average_price: '805.50',
        ltp: 812.4,
        pnl: 690,
      },
      {
        symbol: 'NIFTY30DEC2624000CE',
        exchange: 'NFO',
        product: 'NRML',
        quantity: -75,
        average_price: 120.5,
        ltp: 131.25,
        pnl: '-806.25',
      },
    ],
  })

  it('lists each position with its product, size, prices and P&L in its colour', () => {
    render(<SnapshotCard spec={POSITIONS} />)

    expect(screen.getByText('2 positions')).toBeInTheDocument()
    const [sbin, option] = bodyRows()
    expect(cell(sbin, 0)).toHaveTextContent('SBIN')
    expect(cell(sbin, 0)).toHaveTextContent('NSE, MIS')
    expect(cell(sbin, 1)).toHaveTextContent('100')
    expect(cell(sbin, 2)).toHaveTextContent('805.50')
    expect(cell(sbin, 3)).toHaveTextContent('812.40')
    expect(within(cell(sbin, 4)).getByText('+690.00')).toHaveAttribute('data-tone', 'up')

    expect(cell(option, 1)).toHaveTextContent('-75')
    expect(within(cell(option, 4)).getByText('-806.25')).toHaveAttribute('data-tone', 'down')
    expect(screen.getByRole('columnheader', { name: 'P&L (₹)' })).toBeInTheDocument()
  })

  it('writes prices that end in zero with two decimals', () => {
    render(
      <SnapshotCard
        spec={spec('positions', {
          positions: [
            {
              symbol: 'RELIANCE',
              exchange: 'NSE',
              product: 'CNC',
              quantity: 10,
              average_price: 3071.2,
              ltp: 3080,
              pnl: 88,
            },
          ],
        })}
      />
    )
    const [reliance] = bodyRows()
    expect(cell(reliance, 2)).toHaveTextContent('3,071.20')
    expect(cell(reliance, 3)).toHaveTextContent('3,080.00')
    expect(cell(reliance, 4)).toHaveTextContent('+88.00')
  })

  it('totals the P&L of a book it lists whole', () => {
    render(<SnapshotCard spec={POSITIONS} />)
    expect(screen.getByText('Total P&L').nextElementSibling).toHaveTextContent('-₹116.25')
    expect(screen.getByText('-₹116.25')).toHaveAttribute('data-tone', 'down')
  })

  it('says the book is flat in one line', () => {
    render(<SnapshotCard spec={spec('positions', { count: 0, positions: [] })} />)
    expect(screen.getByText('No open positions.')).toBeInTheDocument()
    expect(screen.queryByRole('table')).toBeNull()
  })

  it('says how many rows the reply left out', () => {
    render(
      <SnapshotCard
        spec={spec('positions', {
          count: 5,
          rows_omitted: 3,
          positions: [
            { symbol: 'SBIN', pnl: 1 },
            { symbol: 'INFY', pnl: 2 },
          ],
        })}
      />
    )
    expect(screen.getByText('Showing 2 of 5.')).toBeInTheDocument()
    expect(screen.queryByText('Total P&L')).toBeNull()
  })
})

describe('the holdings card', () => {
  it('lists each holding with its P&L and P&L percent, and the portfolio totals', () => {
    render(
      <SnapshotCard
        spec={spec('holdings', {
          count: 2,
          holdings: [
            {
              symbol: 'TATAMOTORS',
              exchange: 'NSE',
              product: 'CNC',
              quantity: 50,
              average_price: 680,
              ltp: 712.3,
              pnl: 1615,
              pnlpercent: 4.75,
            },
            {
              symbol: 'IDEA',
              exchange: 'NSE',
              product: 'CNC',
              quantity: 1000,
              pnl: -2300,
              pnlpercent: -18.4,
            },
          ],
          statistics: {
            totalholdingvalue: 45815,
            totalinvvalue: 46500,
            totalprofitandloss: -685,
            totalpnlpercentage: -1.47,
          },
        })}
      />
    )

    expect(screen.getByText('2 holdings')).toBeInTheDocument()
    expect(screen.getByText('Value').nextElementSibling).toHaveTextContent('₹45,815.00')
    expect(screen.getByText('Invested').nextElementSibling).toHaveTextContent('₹46,500.00')
    expect(screen.getByText('-₹685.00')).toHaveAttribute('data-tone', 'down')

    const [tata, idea] = bodyRows()
    expect(cell(tata, 2)).toHaveTextContent('680.00')
    expect(cell(tata, 3)).toHaveTextContent('712.30')
    expect(within(cell(tata, 4)).getByText('+1,615.00')).toHaveAttribute('data-tone', 'up')
    expect(cell(tata, 4)).toHaveTextContent('+4.75%')
    expect(cell(idea, 2)).toHaveTextContent('--')
    expect(cell(idea, 4)).toHaveTextContent('-2,300.00-18.40%')
  })

  it('says an empty portfolio is empty', () => {
    render(<SnapshotCard spec={spec('holdings', { count: 0, holdings: [] })} />)
    expect(screen.getByText('No holdings.')).toBeInTheDocument()
  })
})

describe('the order book card', () => {
  it('lists each order with its side, size, price, status and time', () => {
    render(
      <SnapshotCard
        spec={spec('order_book', {
          count: 3,
          orders: [
            {
              orderid: '2612110001',
              symbol: 'SBIN',
              exchange: 'NSE',
              action: 'BUY',
              quantity: '100',
              price: 805.5,
              pricetype: 'LIMIT',
              order_status: 'complete',
              timestamp: '11-Dec-2026 09:20:15',
            },
            {
              orderid: '2612110002',
              symbol: 'INFY',
              exchange: 'NSE',
              action: 'SELL',
              quantity: 25,
              price: 0,
              pricetype: 'MARKET',
              order_status: 'rejected',
              timestamp: '2026-12-11 10:02:41',
            },
            {
              orderid: '2612110003',
              symbol: 'RELIANCE',
              exchange: 'NSE',
              action: 'BUY',
              quantity: 10,
              price: 1290,
              order_status: 'open',
              timestamp: '2026-12-11 10:10:00',
            },
          ],
        })}
      />
    )

    expect(screen.getByText('3 orders')).toBeInTheDocument()
    const [sbin, infy, reliance] = bodyRows()
    expect(cell(sbin, 0)).toHaveTextContent('NSE, 09:20:15')
    expect(within(cell(sbin, 1)).getByText('BUY')).toHaveClass('text-[#00855d]')
    expect(cell(sbin, 2)).toHaveTextContent('100')
    expect(cell(sbin, 3)).toHaveTextContent('805.50')
    expect(cell(sbin, 4)).toHaveTextContent('Complete')

    expect(within(cell(infy, 1)).getByText('SELL')).toHaveClass('text-[#d42f34]')
    expect(cell(infy, 3)).toHaveTextContent('Market')
    expect(cell(infy, 4)).toHaveTextContent('Rejected')

    expect(cell(reliance, 3)).toHaveTextContent('1,290.00')
    expect(cell(reliance, 4)).toHaveTextContent('Open')
  })

  it('says no orders were placed today', () => {
    render(<SnapshotCard spec={spec('order_book', { count: 0, orders: [] })} />)
    expect(screen.getByText('No orders today.')).toBeInTheDocument()
  })
})
