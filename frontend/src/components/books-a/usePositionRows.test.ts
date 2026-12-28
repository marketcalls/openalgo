/**
 * Who a position is shown under, on random books: the figures are those of the broker or of the
 * strategy book, or there are none. In Live, the P&L of an open position is without the profit of
 * the part that was closed today.
 *
 * They are drawn twice: by the page, and by a plain rule that calls every page "Manual".
 */

import { renderHook } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import {
  contractQuantities,
  isShared,
  knownTotal,
  MANUAL,
  namedHolders,
  strategyHolder,
} from '@/lib/positionStrategies'
import type { BookMode, Position, StrategyLeg } from '@/types/trading'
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

/** What each page has of `held`, taken from the newest orders on its side. */
function newestOf(trades: Trade[], held: number): Map<string, number> {
  const newest = new Map<string, number>()
  let left = held
  for (const { who, quantity } of trades.filter((each) => PAGES.includes(each.who)).reverse()) {
    if (quantity * left <= 0) continue
    const taken = Math.sign(left) * Math.min(Math.abs(left), Math.abs(quantity))
    newest.set(who, (newest.get(who) ?? 0) + taken)
    left -= taken
  }
  return newest
}

/** What the broker lists and what the server answers for it. */
function bookOf(trades: Trade[], ltp: number, mode: BookMode) {
  const today = Math.max(...trades.map((trade) => trade.day))
  const broker = net(trades, today)
  const realized = mode === 'sandbox' || broker.quantity === 0 ? broker.realized : 0
  const position: Position = {
    ...CONTRACT,
    product: 'NRML',
    quantity: broker.quantity,
    average_price: broker.average,
    ltp,
    pnl: broker.quantity * (ltp - broker.average) + realized,
    pnlpercent: 0,
  }
  const owners = new Set(trades.map((trade) => trade.who).filter((who) => who !== OUTSIDE))
  const has = new Map(
    [...owners].map((who) => [
      who,
      net(
        trades.filter((trade) => trade.who === who),
        today
      ),
    ])
  )
  const pages = [...owners].filter((who) => PAGES.includes(who))
  const ofPages = pages.map((who) => has.get(who) as Account)
  const before = trades.filter((trade) => trade.day < today)
  const startsFlat = pages.every(
    (who) =>
      net(
        before.filter((trade) => trade.who === who),
        today
      ).quantity === 0
  )
  const held = ofPages.reduce((total, own) => total + own.quantity, 0)
  const areGone = held === 0 && !ofPages.some((own) => own.tradedToday)
  const newest = newestOf(trades, held)
  const legs = [...has].flatMap(([who, own]): StrategyLeg[] => {
    const manual = PAGES.includes(who)
    if (manual && areGone) return []
    if (own.quantity === 0 && !own.tradedToday && !newest.get(who)) return []
    return [
      {
        ...CONTRACT,
        strategy: who,
        name: who,
        manual,
        quantity: own.quantity,
        newest: manual ? (newest.get(who) ?? 0) : own.quantity,
        average_price: own.average,
        today_realized_pnl: own.realized,
        alone: owners.size === Math.max(pages.length, 1),
        own_figures: manual && (startsFlat || pages.length === 1),
        confirmed: true,
      },
    ]
  })
  const together = net(
    trades.filter((trade) => PAGES.includes(trade.who)),
    today
  )
  const made = together.quantity * (ltp - together.average) + together.realized
  return { position, legs, made }
}

type Book = ReturnType<typeof bookOf>

/** The rows grouped by strategy when every page is "Manual": who, how many, at what, made what. */
function asManual({ position, legs }: Book) {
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
  // Some books end with everything closed, or with what came from the pages closed, now or earlier.
  // In others the strategies trade on the first day only.
  const end = roll(5)
  const isEarlier = end === 2
  const oneDay = [...(isEarlier ? PAGES : []), ...(roll(3) === 0 ? STRATEGIES : [])]
  const kept = trades.filter(({ day, who }) => day === 1 || !oneDay.includes(who))
  for (const strategy of STRATEGIES.filter((who) => oneDay.includes(who))) {
    const { quantity } = net(
      kept.filter(({ who }) => who === strategy),
      1
    )
    if (quantity !== 0) {
      kept.push({ day: 1, who: strategy, quantity: -quantity, price: 200 + roll(100) })
    }
  }
  const open = kept
    .filter(({ who }) => end === 0 || PAGES.includes(who))
    .reduce((total, trade) => total + trade.quantity, 0)
  if (end < 3 && open !== 0) {
    const day = isEarlier ? 1 : trades[trades.length - 1].day
    const who = names[roll(end === 0 ? names.length : 1)]
    kept.push({ day, who, quantity: -open, price: 200 + roll(100) })
  }
  return kept.sort((a, b) => a.day - b.day)
}

function draw({ position, legs }: Book, grouping: GroupingType, strategy: string[] = []) {
  const quantities = contractQuantities([position], 'live')
  const read = { mode: 'live' as const, legs, undecided: [], quantities }
  const strategies = { state: 'ready' as const, ...read }
  const positions = [position]
  const quotes = new Map([
    [`${position.exchange}:${position.symbol}`, { ltp: position.ltp } as never],
  ])
  const filters = { strategy, product: [], direction: [], exchange: [] }
  const { result, unmount } = renderHook(() =>
    usePositionRows({
      positions,
      quotes,
      strategies,
      grouping,
      filters,
      sortColumn: null,
      sortDirection: 'asc',
    })
  )
  unmount()
  return { ...result.current, asks: isShared(position, read) }
}

const isOfPages = ({ holder }: { holder: string | null }) =>
  holder === MANUAL || holder?.startsWith('page:')
const total = (rows: Array<{ pnl: number | null }>) => knownTotal(rows.map((row) => row.pnl))
const held = (rows: Array<{ quantity: number }>) =>
  rows.reduce((sum, row) => sum + Number(row.quantity), 0)
const expectSame = (value: number | null, wanted: number | null) =>
  wanted === null ? expect(value).toBeNull() : expect(value ?? Number.NaN).toBeCloseTo(wanted, 2)

describe('a contract traded by strategies and from pages, on random books', () => {
  const booksOf = (mode: BookMode) =>
    Array.from({ length: 2500 }, (_, seed) => {
      const trades = randomTrades(seed + 1)
      return { trades, book: bookOf(trades, 180 + (seed % 140), mode) }
    })

  it.each([
    'sandbox',
    'live',
  ] as const)('has figures of the broker or of the strategy book, or none, in %s', (mode) => {
    const books = booksOf(mode)
    const kinds = { pagesBeside: 0, afterwards: 0, notKnown: 0, notAlone: 0, left: 0, flat: 0 }
    for (const { trades, book } of books) {
      const { position, legs } = book
      const { shares, left } = asManual(book)
      const before = [...shares, ...left]
      const page = draw(book, 'strategy')

      expect(page.stats.totalPnl).toBeCloseTo(position.pnl, 6)
      expect(held(page.rows)).toBe(position.quantity)
      expect(page.asks).toBe(shares.length > 1)

      const split = page.splitOf(position)
      if (split && split.shares.length > 0) expect(held(namedHolders(split))).toBe(split.quantity)

      const [mine, others] = [page.rows.filter(isOfPages), page.rows.filter((r) => !isOfPages(r))]
      for (const row of others) {
        const own = legs.find((leg) => strategyHolder(leg.name) === row.holder)
        if (!own || (row.quantity === 0 && own.quantity !== 0)) continue
        const average = own.average_price ?? 0
        const node = own.quantity * ((position.ltp ?? 0) - average) + (own.today_realized_pnl ?? 0)
        expect(row.quantity).toBe(own.quantity)
        expectSame(row.pnl, own.alone && page.rows.length === 1 ? position.pnl : node)
        if (own.quantity !== 0 && !own.alone) expect(row.averagePrice).toBeCloseTo(average, 6)
        kinds.notAlone += Number(page.rows.length === 1 && !own.alone)
      }

      expect(mine.length).toBeLessThan(2)
      expect(mine.length).toBe(Number(before.some(isOfPages)))
      if (mine.length === 0) continue
      const [row] = mine
      const manual = before.find(isOfPages)
      const hadStrategy = trades.some(({ who }) => STRATEGIES.includes(who))
      const isRecorded = !trades.some(({ who }) => who === OUTSIDE)
      const known = knownTotal(before.map((share) => share.pnl))
      const isOwn = legs.some((leg) => leg.own_figures) && manual?.pnl !== null
      expect(row.quantity).toBe(manual?.quantity)
      if (!hadStrategy || (others.length === 0 && manual?.pnl === null)) {
        expectSame(row.pnl, position.pnl)
      } else if (row.pnl === null) {
        expect(isOwn && isRecorded).toBe(false)
        expect(row.averagePrice).toBeNull()
        expect(row.noPnl).toMatch(/no recorded order explains|do not add up/)
        if (known !== null) expect(Math.abs(known - position.pnl)).toBeGreaterThan(1)
      } else {
        expectSame(row.pnl, manual?.pnl ?? null)
        if (isOwn || isRecorded) expectSame(row.pnl, book.made)
        if (!isOwn) expectSame(total(page.rows), position.pnl)
        if (row.averagePrice !== null) expectSame(row.averagePrice, manual?.averagePrice ?? null)
      }

      for (const choice of row.choices) {
        const chosen = draw(book, 'none', [choice])
        expect(chosen.rows.map((each) => each.holder)).toEqual([row.holder])
        expectSame(chosen.stats.totalPnl, row.pnl)
      }
      kinds.pagesBeside += Number(others.length > 0 && row.pnl !== null)
      kinds.afterwards += Number(others.length === 0 && hadStrategy && row.pnl !== null)
      kinds.notKnown += Number(row.pnl === null)
      kinds.left += Number(row.quantity === 0 && position.quantity !== 0)
      kinds.flat += Number(position.quantity === 0)
    }
    expect(Math.min(...Object.values(kinds))).toBeGreaterThan(15)
  }, 60_000)

  it('adds up to the P&L of the broker when OpenAlgo placed all of it today', () => {
    const today = booksOf('sandbox').filter(({ trades }) =>
      trades.every(({ day, who }) => day === trades[0].day && who !== OUTSIDE)
    )
    expect(today.length).toBeGreaterThan(200)
    for (const { book } of today) {
      expectSame(total(draw(book, 'strategy').rows), book.position.pnl)
    }
  })
})
