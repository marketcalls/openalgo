import { describe, expect, it } from 'vitest'
import type { Position, StrategyLeg, UndecidedLeg } from '@/types/trading'
import {
  brokerRows,
  compareHolders,
  contractKey,
  contractQuantities,
  holderName,
  isShared,
  keyedPositions,
  knownTotal,
  MANUAL,
  pageHolder,
  shareRows,
  splitContract,
  splitPositions,
  strategyHolder,
  UNCONFIRMED,
} from './positionStrategies'

const SBIN: Position = {
  symbol: 'SBIN',
  exchange: 'NSE',
  product: 'MIS',
  quantity: 150,
  average_price: 811,
  ltp: 820,
  pnl: 1350,
  pnlpercent: 1.11,
}

const leg = (strategy: string, quantity: number, more: Partial<StrategyLeg> = {}): StrategyLeg => ({
  symbol: 'SBIN',
  exchange: 'NSE',
  product: 'MIS',
  strategy,
  name: strategy,
  manual: false,
  quantity,
  average_price: 810,
  today_realized_pnl: 0,
  confirmed: true,
  ...more,
})
const page = (name: string, quantity: number, more: Partial<StrategyLeg> = {}) =>
  leg(`tag of ${name}`, quantity, { name, manual: true, ...more })
const unseen = (strategy: string, more: Partial<StrategyLeg> = {}) =>
  leg(strategy, 0, { confirmed: false, average_price: null, ...more })
const undecided = (strategy: string, quantity: number): UndecidedLeg => ({
  symbol: 'SBIN',
  exchange: 'NSE',
  product: 'MIS',
  strategy,
  name: strategy,
  quantity,
})

const EMA = strategyHolder('EMA Cross')
const RSI = strategyHolder('RSI Dip')
const CHARTS = pageHolder('Charts')
const SCALPING = pageHolder('Scalping')

/** The split, checked to add up to what the broker reports. */
function split(position: Partial<Position>, legs: StrategyLeg[], old: UndecidedLeg[] = []) {
  const result = splitContract([{ ...SBIN, ...position }], legs, old)
  if (result.shares.length > 0) {
    const held = result.shares.reduce((total, share) => total + share.quantity, 0)
    expect(held).toBeCloseTo(result.quantity, 8)
  }
  return result
}

const rowsOf = (positions: Position[], legs: StrategyLeg[], old: UndecidedLeg[] = []) => {
  const quantities = contractQuantities(positions, 'live')
  const splits = splitPositions(positions, { mode: 'live', legs, undecided: old, quantities })
  return shareRows(positions, (each) => splits.get(contractKey(each, 'live')) ?? null)
}

describe('splitting a position between its holders', () => {
  it('gives a position one strategy bought to that strategy, with the figures of the broker', () => {
    const position = { ...SBIN, quantity: 100 }
    expect(split(position, [leg('EMA Cross', 100)]).shares).toMatchObject([
      { holder: EMA, quantity: 100 },
    ])

    const [row, ...others] = rowsOf([position], [leg('EMA Cross', 100, { average_price: 1 })])
    expect(others).toEqual([])
    expect(row).toMatchObject({ holder: EMA, quantity: 100, averagePrice: 811, pnl: 1350 })
    expect(row.pnlPercent).toBe(1.11)
  })

  it('calls a position no strategy holds Manual', () => {
    expect(split({}, []).shares).toMatchObject([{ holder: MANUAL, quantity: 150 }])
    expect(rowsOf([SBIN], [])).toMatchObject([{ holder: MANUAL, averagePrice: 811, pnl: 1350 }])
  })

  it('splits two strategies in the same direction, each at its own price', () => {
    const { shares } = split({}, [
      leg('RSI Dip', 50, { average_price: 800, today_realized_pnl: 25 }),
      leg('EMA Cross', 100),
    ])
    expect(shares).toEqual([
      { holder: EMA, quantity: 100, averagePrice: 810, pnl: 1000 },
      { holder: RSI, quantity: 50, averagePrice: 800, pnl: 1025 },
    ])
  })

  it('splits two strategies in opposite directions', () => {
    const { shares } = split({ quantity: 60 }, [
      leg('EMA Cross', 100),
      leg('RSI Dip', -40, { average_price: 825 }),
    ])
    expect(shares).toEqual([
      { holder: EMA, quantity: 100, averagePrice: 810, pnl: 1000 },
      { holder: RSI, quantity: -40, averagePrice: 825, pnl: 200 },
    ])
  })

  it('leaves the rest to Manual, with no figure when no order explains it', () => {
    const { shares } = split({}, [leg('EMA Cross', 100)])
    expect(shares).toEqual([
      { holder: EMA, quantity: 100, averagePrice: 810, pnl: 1000 },
      { holder: MANUAL, quantity: 50, averagePrice: null, pnl: null },
    ])
  })

  it('names the pages of OpenAlgo orders were placed from, each at its own price', () => {
    const { shares } = split({}, [
      page('Scalping', 20, { average_price: 817 }),
      page('Charts', 30, { average_price: 812 }),
      leg('EMA Cross', 100),
    ])
    expect(shares).toEqual([
      { holder: EMA, quantity: 100, averagePrice: 810, pnl: 1000 },
      { holder: CHARTS, quantity: 30, averagePrice: 812, pnl: 240 },
      { holder: SCALPING, quantity: 20, averagePrice: 817, pnl: 60 },
    ])
  })

  it('leaves to Manual only what the pages do not explain either', () => {
    const { shares } = split({}, [leg('EMA Cross', 100), page('Charts', 30)])
    expect(shares).toEqual([
      { holder: EMA, quantity: 100, averagePrice: 810, pnl: 1000 },
      { holder: CHARTS, quantity: 30, averagePrice: 810, pnl: 300 },
      { holder: MANUAL, quantity: 20, averagePrice: null, pnl: null },
    ])
  })

  it('gives a position from one page to it, with the figures of the broker', () => {
    expect(rowsOf([SBIN], [page('Charts', 150, { average_price: 1 })])).toMatchObject([
      { holder: CHARTS, quantity: 150, averagePrice: 811, pnl: 1350 },
    ])
  })

  it('shows what one page bought and another partly sold', () => {
    const { shares } = split({ quantity: 60 }, [
      page('Charts', 100, { average_price: 800 }),
      page('Scalping', -40, { average_price: 810 }),
    ])
    expect(shares).toEqual([
      { holder: CHARTS, quantity: 100, averagePrice: 800, pnl: 2000 },
      { holder: SCALPING, quantity: -40, averagePrice: 810, pnl: -400 },
    ])
  })

  it('adds up the orders of one page under its name', () => {
    const { shares } = split({ quantity: 50 }, [
      page('GTT', 30, { average_price: 800 }),
      page('GTT', 20, { average_price: 810, strategy: 'GTT Modify' }),
    ])
    expect(shares).toEqual([
      { holder: pageHolder('GTT'), quantity: 50, averagePrice: 804, pnl: 800 },
    ])
  })

  it('makes Manual negative when a part of a strategy was sold elsewhere', () => {
    const { shares } = split({ quantity: 60 }, [leg('EMA Cross', 100)])
    expect(shares).toEqual([
      { holder: EMA, quantity: 100, averagePrice: 810, pnl: 1000 },
      { holder: MANUAL, quantity: -40, averagePrice: null, pnl: null },
    ])
  })

  it('has no other part when the strategies explain the whole position', () => {
    const { shares } = split({}, [leg('EMA Cross', 150), page('Charts', 20)])
    expect(shares.map((share) => share.holder)).toEqual([EMA])
  })

  it('adds up the runs of one deployment under its name', () => {
    const { shares } = split({ quantity: 100 }, [
      leg('run-1', 60, { name: 'EMA Cross', average_price: 800 }),
      leg('run-2', 40, { name: 'EMA Cross', average_price: 810 }),
    ])
    expect(shares).toEqual([{ holder: EMA, quantity: 100, averagePrice: 804, pnl: 1600 }])
  })

  it('keeps a strategy apart from a page or Manual with the same name', () => {
    const { shares } = split({}, [leg('manual', 100), leg('Charts', 10), page('Charts', 30)])
    expect(shares.map((share) => share.holder)).toEqual([
      strategyHolder('Charts'),
      strategyHolder('manual'),
      CHARTS,
      MANUAL,
    ])
  })
})

describe('the pages of OpenAlgo together', () => {
  const PAGES = ['Charts', 'Scalping', 'GTT']
  const NAMES = ['EMA Cross', 'RSI Dip', ...PAGES]
  // Every mix of -50, 0 and 50 for two strategies and three pages, against each quantity.
  const mixes = Array.from({ length: 3 ** NAMES.length }, (_, mix) =>
    NAMES.map((name, place) => ({
      name,
      quantity: ((Math.floor(mix / 3 ** place) % 3) - 1) * 50,
    }))
  )
  const both = (quantity: number, mix: (typeof mixes)[number]) => {
    const legs = (nameOf: (name: string) => string) =>
      mix.map(({ name, quantity }, place) =>
        PAGES.includes(name)
          ? page(nameOf(name), quantity, { average_price: 800 + place, today_realized_pnl: place })
          : leg(name, quantity)
      )
    const [apart, asOne] = [legs((name) => name), legs(() => 'One page')]
    const read = { mode: 'live' as const, undecided: [] }
    const quantities = contractQuantities([{ ...SBIN, quantity }], 'live')
    return {
      apart: split({ quantity }, apart),
      asOne: split({ quantity }, asOne),
      asks: isShared(SBIN, { ...read, legs: apart, quantities }),
      askedAsOne: isShared(SBIN, { ...read, legs: asOne, quantities }),
    }
  }

  it.each([150, 100, 50, 0, -50])('change nothing but the names, at %d in all', (quantity) => {
    for (const mix of mixes) {
      const { apart, asOne, asks, askedAsOne } = both(quantity, mix)
      const strategies = ({ shares }: typeof apart) =>
        shares.filter((share) => share.holder.startsWith('strategy:'))
      expect(strategies(apart)).toEqual(strategies(asOne))
      expect(asks).toBe(askedAsOne)
      expect(asks).toBe(asOne.shares.length > 1 && strategies(asOne).length > 0)
    }
  })

  it('make together what they would as one', () => {
    for (const mix of mixes) {
      const { apart, asOne } = both(150, mix)
      const pnl = (each: typeof apart) =>
        knownTotal([...each.shares, ...each.left].map((share) => share.pnl))
      if (pnl(apart) !== null) expect(pnl(apart)).toBeCloseTo(pnl(asOne) ?? Number.NaN)
    }
  })
})

describe('what is not confirmed', () => {
  it('is the rest of a position with an order whose fill OpenAlgo has not seen', () => {
    const { shares, unconfirmedBy } = split({}, [leg('EMA Cross', 100), unseen('RSI Dip')])
    expect(shares[1]).toEqual({
      holder: UNCONFIRMED,
      quantity: 50,
      averagePrice: null,
      pnl: null,
    })
    expect(unconfirmedBy).toEqual(['RSI Dip'])
  })

  it('is the rest when a strategy may hold it from before the modes were kept apart', () => {
    const { shares, undecidedBy } = split({}, [leg('EMA Cross', 100)], [undecided('RSI Dip', 50)])
    expect(shares.map((share) => share.holder)).toEqual([EMA, UNCONFIRMED])
    expect(undecidedBy).toEqual(['RSI Dip'])
  })

  it('is nothing when the strategies explain the whole position', () => {
    const { shares } = split({}, [leg('EMA Cross', 150), unseen('RSI Dip')], [undecided('Old', 5)])
    expect(shares.map((share) => share.holder)).toEqual([EMA])
  })

  it('includes a leg whose quantity cannot be read', () => {
    const unread = leg('EMA Cross', null as unknown as number)
    expect(split({}, [unread]).shares).toMatchObject([{ holder: UNCONFIRMED, quantity: 150 }])
  })

  it('is what an unseen order from a page may hold, beside the parts the pages do hold', () => {
    const unseenPage = unseen('chart-trading', { name: 'Charts', manual: true })
    const only = split({}, [unseenPage])
    expect(only.shares).toMatchObject([{ holder: UNCONFIRMED, quantity: 150 }])
    expect(only.unconfirmedBy).toEqual(['Charts'])

    const beside = split({}, [page('Scalping', 100), page('Charts', 30), unseenPage])
    expect(beside.shares).toMatchObject([
      { holder: CHARTS, quantity: 30, averagePrice: 810 },
      { holder: SCALPING, quantity: 100, averagePrice: 810 },
      { holder: UNCONFIRMED, quantity: 20, averagePrice: null },
    ])
    expect(split({}, [page('Charts', 150), unseenPage]).shares).toMatchObject([
      { holder: CHARTS, quantity: 150 },
    ])
  })
})

describe('a closed position', () => {
  const closed = { quantity: 0, average_price: 0, pnl: 700 }

  it('names who traded it and has no shares', () => {
    const { shares, left } = split(closed, [
      page('Charts', 0, { today_realized_pnl: 200 }),
      leg('EMA Cross', 0, { today_realized_pnl: 500 }),
    ])
    expect(shares).toEqual([])
    expect(left).toEqual([
      { holder: EMA, quantity: 0, averagePrice: null, pnl: 500 },
      { holder: CHARTS, quantity: 0, averagePrice: null, pnl: 200 },
    ])
  })

  it('names the page it was bought from and the page it was sold from, without a guess', () => {
    const legs = [page('Charts', 100, { average_price: 800 }), page('Scalping', -100)]
    const { shares, left } = split(closed, legs)
    expect(shares).toEqual([])
    expect(left).toEqual([
      { holder: CHARTS, quantity: 0, averagePrice: null, pnl: null },
      { holder: SCALPING, quantity: 0, averagePrice: null, pnl: null },
    ])

    const beside = split({ quantity: 100 }, [leg('EMA Cross', 100), ...legs])
    expect(beside.shares.map((share) => share.holder)).toEqual([EMA])
    expect(beside.left).toEqual(left)
  })

  it('keeps the P&L of the broker when one holder traded it', () => {
    const rows = rowsOf([{ ...SBIN, ...closed }], [leg('EMA Cross', 0, { today_realized_pnl: 1 })])
    expect(rows).toMatchObject([{ holder: EMA, quantity: 0, pnl: 700 }])
  })

  it('keeps the shares of strategies that cancel each other out', () => {
    const { quantity, shares, left } = split({ ...closed, ltp: 820 }, [
      leg('EMA Cross', 100),
      leg('RSI Dip', -100, { average_price: 815 }),
      page('Charts', 0, { today_realized_pnl: 200 }),
    ])
    expect(quantity).toBe(0)
    expect(shares).toEqual([
      { holder: EMA, quantity: 100, averagePrice: 810, pnl: 1000 },
      { holder: RSI, quantity: -100, averagePrice: 815, pnl: -500 },
    ])
    expect(left).toMatchObject([{ holder: CHARTS, quantity: 0, pnl: 200 }])
  })

  it('keeps the shares of a strategy and the pages that cancel it out', () => {
    const { shares } = split(closed, [
      leg('EMA Cross', 100),
      page('Charts', -60, { average_price: 815 }),
      page('Scalping', -40, { average_price: 815 }),
    ])
    expect(shares).toMatchObject([
      { holder: EMA, quantity: 100, pnl: 1000 },
      { holder: CHARTS, quantity: -60, pnl: -300 },
      { holder: SCALPING, quantity: -40, pnl: -200 },
    ])
  })

  it('has no shares when an unexplained order may be what closed it', () => {
    const legs = [leg('EMA Cross', 100), page('Charts', -100), unseen('RSI Dip')]
    const { shares, left } = split(closed, legs)
    expect(shares).toEqual([])
    expect(left).toMatchObject([
      { holder: EMA, pnl: null },
      { holder: CHARTS, pnl: null },
    ])
  })

  it('has no P&L for a strategy whose part was closed elsewhere', () => {
    const own = page('Charts', 0, { today_realized_pnl: 200 })
    expect(split(closed, [leg('EMA Cross', 100), own]).left).toMatchObject([
      { holder: EMA, quantity: 0, pnl: null },
      { holder: CHARTS, quantity: 0, pnl: 200 },
    ])
  })

  it('is Manual with no strategy, and Not confirmed when an order is unexplained', () => {
    expect(split(closed, []).left).toMatchObject([{ holder: MANUAL }])
    expect(split(closed, [unseen('EMA Cross')]).left).toMatchObject([{ holder: UNCONFIRMED }])
  })
})

describe('the name of a holder', () => {
  it.each([
    [strategyHolder('EMA: Cross'), 'EMA: Cross'],
    [strategyHolder('"Charts" (strategy)'), '"Charts" (strategy)'],
    [CHARTS, 'Charts'],
    [MANUAL, 'Manual'],
    [UNCONFIRMED, 'Not confirmed'],
  ])('of %j is %j', (holder, name) => {
    expect(holderName(holder)).toBe(name)
  })
})

describe('a holder that has left an open position', () => {
  it('keeps what it made today apart from the P&L of the one that holds it', () => {
    const rows = rowsOf(
      [{ ...SBIN, quantity: 100, pnl: 1500 }],
      [leg('EMA Cross', 100), page('Charts', 0, { today_realized_pnl: 500 })]
    )
    expect(rows).toMatchObject([
      { holder: EMA, quantity: 100, averagePrice: 810, pnl: 1000 },
      { holder: CHARTS, quantity: 0, averagePrice: null, pnl: 500, pnlPercent: 0 },
    ])
  })

  it('is left out when it made nothing', () => {
    const rows = rowsOf([{ ...SBIN, quantity: 100 }], [leg('EMA Cross', 100), page('Charts', 0)])
    expect(rows).toMatchObject([{ holder: EMA, pnl: 1350 }])
  })
})

describe('figures as they arrive', () => {
  const text = (value: string) => value as unknown as number

  it('reads quantities and prices sent as strings', () => {
    const { shares } = split({ quantity: text('150'), ltp: text('820') }, [
      leg('EMA Cross', text('100'), { average_price: text('810') }),
      page('Charts', text('50'), { average_price: text('814'), today_realized_pnl: text('5') }),
    ])
    expect(shares).toEqual([
      { holder: EMA, quantity: 100, averagePrice: 810, pnl: 1000 },
      { holder: CHARTS, quantity: 50, averagePrice: 814, pnl: 305 },
    ])
  })

  it('reads the string "0" as closed', () => {
    expect(split({ quantity: text('0') }, []).shares).toEqual([])
  })

  it('finds no Manual part in what binary fractions leave behind', () => {
    const { shares } = split({ quantity: 0.3 }, [leg('EMA Cross', 0.1), leg('RSI Dip', 0.2)])
    expect(shares.map((share) => share.quantity)).toEqual([0.1, 0.2])

    const legs = [leg('EMA Cross', 0.1), page('Charts', 0.4), page('Scalping', -0.2)]
    expect(split({ quantity: 0.3 }, legs).shares).toMatchObject([
      { holder: EMA, quantity: 0.1 },
      { holder: CHARTS, quantity: 0.4, averagePrice: 810 },
      { holder: SCALPING, quantity: -0.2, averagePrice: 810 },
    ])
  })

  it('keeps the smallest quantity crypto trades in', () => {
    const { shares } = split({ quantity: 1.00000001 }, [leg('EMA Cross', 1)])
    expect(shares[1]).toMatchObject({ holder: MANUAL, quantity: 0.00000001 })
  })

  it.each([undefined, 0, Number.NaN])('has no P&L for a share with a live price of %s', (ltp) => {
    const { shares } = split({ ltp: ltp as number }, [leg('EMA Cross', 100), page('Charts', 50)])
    expect(shares).toMatchObject([
      { averagePrice: 810, pnl: null },
      { averagePrice: 810, pnl: null },
    ])
  })

  it('has no P&L for a fill whose price the broker did not send', () => {
    const { shares } = split({}, [leg('EMA Cross', 100, { average_price: null })])
    expect(shares[0]).toMatchObject({ quantity: 100, averagePrice: null, pnl: null })
  })

  it('counts the contract multiplier in the open and the realized part', () => {
    const position = { ...SBIN, quantity: 3, ltp: 3100, lot_size: 0.01 }
    const rows = rowsOf(
      [position],
      [leg('EMA Cross', 1, { average_price: 3000, today_realized_pnl: 50 })]
    )
    expect(rows[0].pnl).toBeCloseTo(1.5)
    expect(rows[0].pnlPercent).toBeCloseTo(5)
  })
})

describe('contracts', () => {
  it('adds up a line the broker repeats, and never splits one line against the other', () => {
    const lines = [
      { ...SBIN, quantity: 0, pnl: 40 },
      { ...SBIN, quantity: 100, pnl: 1000 },
      { ...SBIN, quantity: 50, pnl: 300 },
    ]
    const own = rowsOf(lines, [leg('EMA Cross', 150)])
    expect(own.map((row) => [row.holder, row.quantity, row.pnl])).toEqual([
      [EMA, 0, 40],
      [EMA, 100, 1000],
      [EMA, 50, 300],
    ])

    const shared = rowsOf(lines, [leg('EMA Cross', 90)])
    expect(shared.map((row) => [row.holder, row.quantity])).toEqual([
      [EMA, 90],
      [MANUAL, 60],
    ])
    expect(shared[0].position).toBe(lines[1])
    expect(new Set(keyedPositions(own).map(({ key }) => key)).size).toBe(3)
  })

  it('never mixes two products or two exchanges of one symbol', () => {
    const rows = rowsOf(
      [SBIN, { ...SBIN, product: 'CNC' }, { ...SBIN, exchange: 'BSE' }],
      [leg('EMA Cross', 150)]
    )
    expect(rows.map((row) => row.holder)).toEqual([EMA, MANUAL, MANUAL])
  })

  it('matches a live crypto order whatever product it carried', () => {
    const contract = { symbol: 'BTCUSD.P', exchange: 'CRYPTO' }
    const position = { ...SBIN, ...contract, product: 'NRML' as const, quantity: 0.5 }
    const own = leg('EMA Cross', 0.5, { ...contract, product: 'MIS' })
    expect(rowsOf([position], [own])).toMatchObject([{ holder: EMA }])
    expect(contractKey(own, 'sandbox')).not.toBe(contractKey(position, 'sandbox'))
  })

  it('leaves out a contract whose quantity changed since its strategies were read', () => {
    const other = { ...SBIN, symbol: 'INFY' }
    const quantities = contractQuantities([SBIN, other], 'live')
    const splits = splitPositions([{ ...SBIN, quantity: 200 }, other], {
      mode: 'live',
      legs: [leg('EMA Cross', 150)],
      undecided: [],
      quantities,
    })
    expect([...splits.keys()]).toEqual(['NSE:INFY:MIS'])
  })

  it('keeps the lines and figures of the broker when no share is asked for', () => {
    const rows = brokerRows([SBIN], () => null)
    expect(rows).toMatchObject([{ holder: null, quantity: 150, averagePrice: 811, pnl: 1350 }])
  })
})

describe('holders and totals', () => {
  it('orders strategies by name, then the pages by name, then Manual, then Not confirmed', () => {
    const holders = [UNCONFIRMED, MANUAL, SCALPING, RSI, CHARTS, EMA]
    expect(holders.sort(compareHolders)).toEqual([EMA, RSI, CHARTS, SCALPING, MANUAL, UNCONFIRMED])
  })

  it('has no total when a part of it is not known', () => {
    expect(knownTotal([1, -3])).toBe(-2)
    expect(knownTotal([])).toBe(0)
    expect(knownTotal([1, null])).toBeNull()
  })
})

describe('isShared', () => {
  const read = (quantity: number, legs: StrategyLeg[], old: UndecidedLeg[] = []) => ({
    mode: 'live' as const,
    legs,
    undecided: old,
    quantities: contractQuantities([{ ...SBIN, quantity }], 'live'),
  })

  it('is so only when more than one holder has a part', () => {
    expect(isShared(SBIN, read(150, [leg('EMA Cross', 100)]))).toBe(true)
    expect(isShared(SBIN, read(150, [leg('EMA Cross', 100), unseen('RSI Dip')]))).toBe(true)
    expect(isShared(SBIN, read(150, [leg('EMA Cross', 150)]))).toBe(false)
    expect(isShared(SBIN, read(150, [unseen('RSI Dip')]))).toBe(false)
    expect(isShared(SBIN, read(150, [], [undecided('RSI Dip', 40)]))).toBe(false)
    expect(isShared(SBIN, read(150, []))).toBe(false)
  })

  it('counts the pages, Manual and an unseen order of a page as the one trader they are', () => {
    const own = [
      page('Charts', 30),
      page('Scalping', 50),
      unseen('OptionChain', { name: 'Option Chain', manual: true }),
    ]
    expect(isShared(SBIN, read(80, own))).toBe(false)
    expect(isShared(SBIN, read(150, own))).toBe(false)
    expect(isShared(SBIN, read(150, own.slice(0, 2)))).toBe(false)
    expect(isShared(SBIN, read(150, [...own, leg('EMA Cross', 70)]))).toBe(true)
  })

  it('goes by the quantity the strategies were read with, not by one that has changed since', () => {
    const now = { ...SBIN, quantity: 170 }
    expect(isShared(now, read(150, [leg('EMA Cross', 100)]))).toBe(true)
    expect(isShared(now, read(150, [leg('EMA Cross', 150)]))).toBe(false)
  })

  it('is not so for a contract that was not there when they were read', () => {
    const other = { ...SBIN, symbol: 'INFY' }
    expect(isShared(other, read(150, [leg('EMA Cross', 100)]))).toBe(false)
  })
})
