/**
 * OpenAlgo's pages are one holder in every figure; their names only say where a part came from.
 *
 * Random books are drawn twice: by the page, and by a plain rule that calls every page "Manual".
 */

import { renderHook } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import {
  contractQuantities,
  isShared,
  knownTotal,
  MANUAL,
  strategyHolder,
} from '@/lib/positionStrategies'
import type { Position, StrategyLeg } from '@/types/trading'
import type { GroupingType } from './PositionSettingsDialog'
import { usePositionRows } from './usePositionRows'

const CONTRACT = { symbol: 'NIFTY29DEC2624000CE', exchange: 'NFO', product: 'NRML' }
const STRATEGIES = ['EMA Cross', 'RSI Dip']
const PAGES = ['Charts', 'GTT', 'Option Chain', 'Scalping']
const OUTSIDE = 'the app of the broker'

interface Trade {
  day: number
  who: string
  quantity: number
  price: number
}
interface Account {
  quantity: number
  average: number
  realized: number
  tradedToday: boolean
}

/** What a list of trades leaves, with the profit of the last day apart, as a broker counts it. */
function net(trades: Trade[], today: number): Account {
  const account = { quantity: 0, average: 0, realized: 0, tradedToday: false }
  for (const { day, quantity, price } of trades) {
    const before = account.quantity
    const after = before + quantity
    if (before * quantity >= 0) {
      account.average = (account.average * before + price * quantity) / after
    } else {
      const closed = Math.sign(before) * Math.min(Math.abs(before), Math.abs(quantity))
      if (day === today) account.realized += closed * (price - account.average)
      if (before * after < 0) account.average = price
    }
    account.quantity = after
    account.tradedToday ||= day === today
  }
  if (account.quantity === 0) account.average = 0
  return account
}

function bookOf(trades: Trade[], ltp: number) {
  const today = Math.max(...trades.map((trade) => trade.day))
  const broker = net(trades, today)
  const position: Position = {
    ...CONTRACT,
    product: 'NRML',
    quantity: broker.quantity,
    average_price: broker.average,
    ltp,
    pnl: broker.quantity * (ltp - broker.average) + broker.realized,
    pnlpercent: 0,
  }
  const legs = [...STRATEGIES, ...PAGES].flatMap((who): StrategyLeg[] => {
    const own = net(
      trades.filter((trade) => trade.who === who),
      today
    )
    if (own.quantity === 0 && !own.tradedToday) return []
    return [
      {
        ...CONTRACT,
        strategy: who,
        name: who,
        manual: PAGES.includes(who),
        quantity: own.quantity,
        average_price: own.average,
        today_realized_pnl: own.realized,
        confirmed: true,
      },
    ]
  })
  return { position, legs }
}

/** The rows grouped by strategy when every page is "Manual": who, how many, at what, made what. */
function asManual({ position, legs }: ReturnType<typeof bookOf>) {
  const figure = (holder: string, own: StrategyLeg[]) => {
    const quantity = own.reduce((total, leg) => total + leg.quantity, 0)
    const cost = own.reduce((total, leg) => total + leg.quantity * (leg.average_price ?? 0), 0)
    const made = own.reduce((total, leg) => total + (leg.today_realized_pnl ?? 0), 0)
    const oneWay = own.every((leg) => leg.quantity * quantity >= 0)
    return {
      holder,
      quantity,
      averagePrice: quantity !== 0 && oneWay ? cost / quantity : null,
      pnl: (quantity === 0 ? 0 : quantity * (position.ltp ?? 0)) - cost + made,
    }
  }
  const nothingKnown = (holder: string, quantity: number) => ({
    holder,
    quantity,
    averagePrice: null,
    pnl: null,
  })
  const strategies = legs
    .filter((leg) => !leg.manual)
    .map((leg) => figure(strategyHolder(leg.name), [leg]))
  const byHand = legs.filter((leg) => leg.manual)
  const manual = byHand.length > 0 ? figure(MANUAL, byHand) : null

  const held = strategies.filter((share) => share.quantity !== 0)
  const rest = position.quantity - held.reduce((total, share) => total + share.quantity, 0)
  const isManuals = manual?.quantity === rest
  if (position.quantity === 0 && !(held.length > 0 && (rest === 0 || isManuals))) {
    const traded = [...strategies, ...(manual ? [manual] : [])].map((share) =>
      share.quantity === 0 ? share : nothingKnown(share.holder, 0)
    )
    return { shares: [], left: traded.length > 0 ? traded : [nothingKnown(MANUAL, 0)] }
  }
  const shares: Array<ReturnType<typeof nothingKnown> | ReturnType<typeof figure>> = [...held]
  if (rest !== 0 || held.length === 0) {
    shares.push(isManuals && manual ? manual : nothingKnown(MANUAL, rest))
  }
  const hasManual = shares.some((share) => share.holder === MANUAL)
  const left = [...strategies, ...(manual && !hasManual ? [manual] : [])].filter(
    (share) => share.quantity === 0 && share.pnl !== 0
  )
  return { shares, left }
}

/** Small numbers from a fixed seed, so a failure can be run again. */
function dice(seed: number) {
  let state = seed
  return (sides: number) => {
    state = (Math.imul(state, 1103515245) + 12345) & 0x7fffffff
    return (state >> 8) % sides
  }
}

function randomTrades(seed: number): Trade[] {
  const roll = dice(seed)
  const days = 1 + roll(3)
  const withStrategies = roll(2) === 0
  const withOutside = roll(3) === 0
  const names = [
    ...PAGES.slice(0, 1 + roll(PAGES.length)),
    ...(withStrategies ? STRATEGIES : []),
    ...(withOutside ? [OUTSIDE] : []),
  ]
  const trades = Array.from({ length: 1 + roll(9) }, () => ({
    day: 1 + roll(days),
    who: names[roll(names.length)],
    quantity: (roll(2) === 0 ? 1 : -1) * 50 * (1 + roll(3)),
    price: 200 + roll(100),
  })).sort((a, b) => a.day - b.day)
  // Some books end with everything closed, or with everything that came from the pages closed.
  const end = roll(5)
  const closed = trades.filter(({ who }) => end === 0 || PAGES.includes(who))
  const open = closed.reduce((total, trade) => total + trade.quantity, 0)
  if (end < 2 && open !== 0) {
    const last = {
      day: trades[trades.length - 1].day,
      who: names[roll(end === 0 ? names.length : 1)],
    }
    trades.push({ ...last, quantity: -open, price: 200 + roll(100) })
  }
  return trades
}

function draw(
  { position, legs }: ReturnType<typeof bookOf>,
  grouping: GroupingType,
  strategy: string[] = []
) {
  const quantities = contractQuantities([position], 'live')
  const read = { mode: 'live' as const, legs, undecided: [], quantities }
  const strategies = { state: 'ready' as const, ...read }
  const positions = [position]
  const quotes = new Map([
    [`${position.exchange}:${position.symbol}`, { ltp: position.ltp } as never],
  ])
  const filters = { strategy, product: [], direction: [], exchange: [] }
  return {
    ...renderHook(() =>
      usePositionRows({
        positions,
        quotes,
        strategies,
        grouping,
        filters,
        sortColumn: null,
        sortDirection: 'asc',
      })
    ).result.current,
    asks: isShared(position, read),
  }
}

const isOfPages = ({ holder }: { holder: string | null }) =>
  holder === MANUAL || holder?.startsWith('page:')
const total = (rows: Array<{ pnl: number | null }>) => knownTotal(rows.map((row) => row.pnl))
const held = (rows: Array<{ quantity: number }>) =>
  rows.reduce((sum, row) => sum + Number(row.quantity), 0)
const expectSame = (value: number | null, wanted: number | null) =>
  wanted === null ? expect(value).toBeNull() : expect(value ?? Number.NaN).toBeCloseTo(wanted, 2)

describe('a contract traded from several pages, on random books', () => {
  const books = Array.from({ length: 1500 }, (_, seed) => {
    const trades = randomTrades(seed + 1)
    return { trades, book: bookOf(trades, 180 + (seed % 140)) }
  })

  it('has the figures it had when every page was Manual', () => {
    const kinds = { apart: 0, oneOfSeveral: 0, hidden: 0, flat: 0 }
    for (const { book } of books) {
      const { position } = book
      const { shares, left } = asManual(book)
      const before = [...shares, ...left]
      const isWhole = before.length === 1
      const page = draw(book, 'strategy')

      expect(page.stats.totalPnl).toBeCloseTo(position.pnl, 6)
      expectSame(knownTotal(page.groups.map((group) => group.totalPnl)), total(page.rows))
      expectSame(total(page.rows), isWhole ? position.pnl : total(before))
      expect(held(page.rows)).toBe(position.quantity)
      expect(page.asks).toBe(shares.length > 1)

      const strategies = page.rows.filter((row) => !isOfPages(row))
      const strategiesBefore = before.filter((share) => !isOfPages(share))
      expect(strategies.map(({ holder }) => holder)).toEqual(
        strategiesBefore.map(({ holder }) => holder)
      )
      strategies.forEach((row, place) => {
        if (isWhole) return
        expect(row.quantity).toBe(strategiesBefore[place].quantity)
        expectSame(row.averagePrice, strategiesBefore[place].averagePrice)
        expectSame(row.pnl, strategiesBefore[place].pnl)
      })

      const rows = page.rows.filter(isOfPages)
      const manual = before.find(isOfPages)
      expect(rows.length > 0).toBe(manual !== undefined)
      if (!manual) continue
      expect(held(rows)).toBe(manual.quantity)
      expectSame(total(rows), isWhole ? position.pnl : manual.pnl)
      expect(new Set(rows.map((row) => Math.sign(row.quantity))).size).toBe(1)
      if (rows.length === 1 && !isWhole) expectSame(rows[0].averagePrice, manual.averagePrice)

      const chosen = draw(book, 'none', [...new Set(rows.flatMap((row) => row.choices))])
      expect(chosen.rows).toHaveLength(rows.length)
      expectSame(chosen.stats.totalPnl, isWhole ? position.pnl : manual.pnl)

      kinds.apart += Number(rows.length > 1)
      kinds.oneOfSeveral += Number(rows.length === 1 && rows[0].choices.length > 1)
      kinds.hidden += Number(left.includes(manual) && position.quantity !== 0)
      kinds.flat += Number(position.quantity === 0)
    }
    expect(Math.min(...Object.values(kinds))).toBeGreaterThan(50)
  })

  it('adds up to the P&L of the broker when OpenAlgo placed all of it today', () => {
    const today = books.filter(({ trades }) =>
      trades.every(({ day, who }) => day === trades[0].day && who !== OUTSIDE)
    )
    expect(today.length).toBeGreaterThan(200)
    for (const { book } of today) {
      expectSame(total(draw(book, 'strategy').rows), book.position.pnl)
    }
  })
})
