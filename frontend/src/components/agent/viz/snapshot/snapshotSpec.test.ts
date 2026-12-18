import { describe, expect, it, vi } from 'vitest'

vi.mock('@/lib/MarketDataManager', () => import('@/test/marketDataHarness'))

import { spreadPercentText } from './DepthCard'
import { istTimestamp, liveQuotesSpec, MAX_LIVE_INSTRUMENTS } from './goLive'
import { intradayArgs, intradaySeries } from './intraday'
import {
  orderTime,
  readDepthData,
  readFunds,
  readOrders,
  readPositions,
  readSnapshot,
  readWatchlist,
  type Snapshot,
  withIds,
} from './snapshotSpec'

const AS_OF = 1796964300

function snapshot(read: string, data: unknown, extra: Record<string, unknown> = {}): Snapshot {
  const parsed = readSnapshot({ read, args: {}, data, as_of: AS_OF, mode: 'live', ...extra })
  if (!parsed) throw new Error('fixture did not parse')
  return parsed
}

describe('readSnapshot', () => {
  it('reads the read, its arguments, the moment and the account', () => {
    const parsed = readSnapshot({
      read: 'quotes',
      args: { symbol: 'SBIN', exchange: 'NSE' },
      data: { symbol: 'SBIN' },
      as_of: AS_OF,
      mode: 'analyze',
    })
    expect(parsed).toEqual({
      read: 'quotes',
      args: { symbol: 'SBIN', exchange: 'NSE' },
      data: { symbol: 'SBIN' },
      takenAt: AS_OF * 1000,
      analyze: true,
      nearMonths: [],
    })
  })

  it('reads the near months the server resolved bare underlyings to', () => {
    const parsed = readSnapshot({
      read: 'quotes',
      data: { symbol: 'CRUDEOIL19DEC26FUT' },
      resolved: [{ from: 'CRUDEOIL', symbol: 'CRUDEOIL19DEC26FUT', exchange: 'MCX' }],
    })
    expect(parsed?.nearMonths).toEqual([
      {
        from: 'CRUDEOIL',
        symbol: 'CRUDEOIL19DEC26FUT',
        exchange: 'MCX',
        expiry: undefined,
        expiresToday: false,
      },
    ])
  })

  it('takes an as_of in milliseconds as it is, and calls analyzer the Analyzer too', () => {
    const parsed = readSnapshot({ read: 'funds', data: {}, as_of: AS_OF * 1000, mode: 'analyzer' })
    expect(parsed?.takenAt).toBe(AS_OF * 1000)
    expect(parsed?.analyze).toBe(true)
  })

  it('reads nothing from a frame that names no read it draws or carries no answer', () => {
    for (const spec of [
      null,
      'quotes',
      [],
      {},
      { read: 'history', data: {} },
      { read: 'quotes' },
      { read: 'quotes', data: [1, 2] },
      { read: 'quotes', data: 'SBIN' },
    ]) {
      expect(readSnapshot(spec)).toBeNull()
    }
  })

  it('leaves a missing or unreadable as_of out, and reads a missing mode as live', () => {
    const parsed = readSnapshot({ read: 'funds', data: {}, as_of: 'soon' })
    expect(parsed?.takenAt).toBeUndefined()
    expect(parsed?.analyze).toBe(false)
  })
})

describe('the market reads', () => {
  it('reads a watchlist row with no quote, and one the broker refused', () => {
    const data = readWatchlist(
      snapshot('multi_quotes', {
        results: [
          { symbol: 'sbin', exchange: 'nse', data: { ltp: '812.4', prev_close: 803.1, volume: 0 } },
          { symbol: 'NOPE', exchange: 'NSE', error: 'Symbol not found' },
          { exchange: 'NSE', data: { ltp: 1 } },
          'garbage',
        ],
        results_omitted: 2,
      })
    )
    expect(data?.rows).toEqual([
      {
        id: 'NSE:SBIN',
        symbol: 'SBIN',
        exchange: 'NSE',
        quote: expect.objectContaining({ ltp: 812.4, prevClose: 803.1, volume: undefined }),
        error: undefined,
      },
      { id: 'NSE:NOPE', symbol: 'NOPE', exchange: 'NSE', quote: null, error: 'Symbol not found' },
    ])
    expect(data?.omitted).toBe(2)
  })

  it('drops the padding rows of a book and takes the instrument from the arguments', () => {
    const data = readDepthData(
      readSnapshot({
        read: 'depth',
        args: { symbol: 'SBIN', exchange: 'NSE' },
        data: {
          depth: {
            bids: [
              { price: 812.35, quantity: 1500 },
              { price: 0, quantity: 0 },
            ],
            asks: [],
            totalbuyqty: 412000,
            totalsellqty: 0,
          },
        },
      }) as Snapshot
    )
    expect(data).toMatchObject({
      symbol: 'SBIN',
      exchange: 'NSE',
      bids: [{ price: 812.35, quantity: 1500 }],
      asks: [],
      totalBuy: 412000,
      totalSell: undefined,
    })
  })

  it('writes a spread with enough decimals to be more than zero', () => {
    expect(spreadPercentText(0.1, 812.4)).toBe('0.012%')
    expect(spreadPercentText(2.5, 100)).toBe('2.50%')
  })
})

describe('row ids', () => {
  it('builds each id from what the row is, counting repeats', () => {
    expect(
      withIds([{ s: 'A' }, { s: 'B' }, { s: 'A' }], (row) => row.s).map((row) => row.id)
    ).toEqual(['A', 'B', 'A#2'])
  })

  it('keys a position by instrument and product, and an order by its id', () => {
    const positions = readPositions(
      snapshot('positions', {
        positions: [
          { symbol: 'SBIN', exchange: 'NSE', product: 'MIS' },
          { symbol: 'SBIN', exchange: 'NSE', product: 'CNC' },
        ],
      })
    )
    expect(positions?.rows.map((row) => row.id)).toEqual(['NSE:SBIN:MIS', 'NSE:SBIN:CNC'])
    const orders = readOrders(
      snapshot('order_book', {
        orders: [
          { orderid: '2612110001', symbol: 'SBIN', exchange: 'NSE' },
          { symbol: 'INFY', exchange: 'NSE', action: 'BUY', timestamp: '2026-12-11 10:02:41' },
        ],
      })
    )
    expect(orders?.rows.map((row) => row.id)).toEqual(['2612110001', 'NSE:INFY:BUY:10:02:41'])
  })
})

describe('the account reads', () => {
  it('reads funds the broker sent as numeric strings, and a real zero as zero', () => {
    expect(
      readFunds(
        snapshot('funds', {
          funds: { availablecash: '125000.50', collateral: 0, m2mrealized: '-1200.75' },
          currency: 'INR',
        })
      )
    ).toEqual({
      currency: 'INR',
      availableCash: 125000.5,
      collateral: 0,
      usedMargin: undefined,
      realised: -1200.75,
      unrealised: undefined,
    })
  })

  it('says how many rows of a book it does not list', () => {
    const rows = Array.from({ length: 60 }, (_, index) => ({ symbol: `S${index}`, pnl: index }))
    const book = readPositions(
      snapshot('positions', { positions: rows, count: 64, rows_omitted: 4 })
    )
    expect(book?.rows).toHaveLength(50)
    expect(book?.total).toBe(64)
    expect(book?.omitted).toBe(14)
  })

  it('reads no book from an answer whose list is not a list', () => {
    expect(readPositions(snapshot('positions', { positions: 'none' }))).toBeNull()
    expect(readPositions(snapshot('positions', {}))).toBeNull()
  })

  it("takes an order's time of day from any layout the broker writes", () => {
    expect(orderTime('11-Dec-2026 09:20:15')).toBe('09:20:15')
    expect(orderTime('2026-12-11 14:05:00')).toBe('14:05:00')
    expect(orderTime(AS_OF)).toBe('10:15:00')
    expect(orderTime('yesterday')).toBe('yesterday')
    expect(orderTime(null)).toBeUndefined()
  })
})

describe('intradaySeries', () => {
  it('keeps the latest session of a history answer and its reference close', () => {
    const series = intradaySeries({
      candles: [
        { timestamp: '2026-12-10T15:25:00+05:30', close: 790 },
        { timestamp: '2026-12-11T09:15:00+05:30', close: 805 },
        { timestamp: '2026-12-11T09:20:00+05:30', close: 'x' },
        { timestamp: '2026-12-11T09:25:00+05:30', close: 812.4 },
      ],
      reference_close: 803.1,
      reference_source: 'previous_close',
    })
    expect(series).toEqual({ closes: [805, 812.4], reference: 803.1 })
  })

  it('reads epoch timestamps on the Indian clock, and a missing reference as none', () => {
    const series = intradaySeries({
      candles: [
        { timestamp: 1796874300, close: 1 },
        { timestamp: 1796960700, close: 2 },
        { timestamp: 1796964300, close: 3 },
      ],
    })
    expect(series).toEqual({ closes: [2, 3], reference: null })
  })

  it('draws no line from fewer than two closes or from no candles', () => {
    expect(intradaySeries({ candles: [{ timestamp: '2026-12-11T09:15:00', close: 1 }] })).toBeNull()
    expect(intradaySeries({ candles: 'none' })).toBeNull()
    expect(intradaySeries(null)).toBeNull()
  })

  it('asks for the last session that traded in the week up to the snapshot day', () => {
    expect(intradayArgs('SBIN', 'NSE', AS_OF * 1000)).toEqual({
      symbol: 'SBIN',
      exchange: 'NSE',
      interval: '5m',
      start_date: '2026-12-04',
      end_date: '2026-12-11',
      sessions: 1,
    })
  })

  it('takes the snapshot day on the Indian clock, past midnight in UTC terms', () => {
    const tenPastMidnightIst = Date.UTC(2026, 11, 11, 18, 40)
    expect(intradayArgs('CRUDEOIL19DEC26FUT', 'MCX', tenPastMidnightIst)).toMatchObject({
      start_date: '2026-12-05',
      end_date: '2026-12-12',
    })
  })
})

describe('liveQuotesSpec', () => {
  it('streams a quote in Quote mode, seeded with the snapshot', () => {
    const spec = liveQuotesSpec(
      snapshot('quotes', {
        symbol: 'NIFTY',
        exchange: 'NSE_INDEX',
        quote: { ltp: 23873.45, prev_close: 23914.45 },
      })
    )
    expect(spec).toMatchObject({
      mode: 'Quote',
      account_mode: 'live',
      as_of: '2026-12-11T10:15:00+05:30',
      timezone: 'Asia/Kolkata',
      instruments: [
        {
          symbol: 'NIFTY',
          exchange: 'NSE_INDEX',
          calendar_exchange: 'NSE',
          is_index: true,
          is_derivative: false,
          seed: { ltp: 23873.45, prev_close: 23914.45 },
        },
      ],
      subscribe: [{ symbol: 'NIFTY', exchange: 'NSE_INDEX' }],
      market: { known: false, exchanges: [] },
    })
  })

  it('streams a book in Depth mode, with its ladder and the best of each side as the touch', () => {
    const spec = liveQuotesSpec(
      snapshot(
        'depth',
        {
          symbol: 'NIFTY30DEC26FUT',
          exchange: 'NFO',
          depth: {
            ltp: 24010,
            bids: [{ price: 24009.5, quantity: 75 }],
            asks: [{ price: 24010.5, quantity: 150 }],
            totalbuyqty: 90000,
            totalsellqty: 120000,
          },
        },
        { mode: 'analyze' }
      )
    )
    expect(spec).toMatchObject({
      mode: 'Depth',
      account_mode: 'analyze',
      instruments: [
        {
          is_derivative: true,
          seed: { ltp: 24010, bid: 24009.5, ask: 24010.5 },
          depth: {
            bids: [{ price: 24009.5, quantity: 75 }],
            asks: [{ price: 24010.5, quantity: 150 }],
            total_buy_quantity: 90000,
            total_sell_quantity: 120000,
          },
        },
      ],
    })
  })

  it('streams at most a live card of a watchlist, names the rest, and leaves out refusals', () => {
    const results = Array.from({ length: MAX_LIVE_INSTRUMENTS + 2 }, (_, index) => ({
      symbol: `S${index}`,
      exchange: 'NSE',
      data: { ltp: 100 + index },
    }))
    results.push({ symbol: 'NOPE', exchange: 'NSE', error: 'Symbol not found' } as never)
    const spec = liveQuotesSpec(snapshot('multi_quotes', { results }))
    expect((spec?.instruments as unknown[]).length).toBe(MAX_LIVE_INSTRUMENTS)
    expect(spec?.refused).toEqual([{ symbol: 'NOPE', exchange: 'NSE', reason: 'Symbol not found' }])
    expect(spec?.notices).toEqual([
      'A live card streams at most 12 instruments, so 2 more from the snapshot are not on it.',
    ])
  })

  it('has nothing to stream for an account read or a watchlist with no quote', () => {
    expect(liveQuotesSpec(snapshot('funds', { funds: {} }))).toBeNull()
    expect(
      liveQuotesSpec(
        snapshot('multi_quotes', { results: [{ symbol: 'X', exchange: 'NSE', error: 'no' }] })
      )
    ).toBeNull()
  })

  it('writes a moment on the Indian clock with its offset', () => {
    expect(istTimestamp(AS_OF * 1000)).toBe('2026-12-11T10:15:00+05:30')
  })
})
