import { asNumber, nonZero } from '@/components/agent/viz/spec'
import { keyedRows } from '@/lib/rowKeys'
import type { BookMode, Position, StrategyLeg, UndecidedLeg } from '@/types/trading'

/*
 * A broker reports one net position per contract. The strategy book says what each strategy bought
 * and sold in it. This puts the two together: the broker's quantity is always the whole, and a
 * figure that would be a guess is null.
 */

export const MANUAL = 'manual'
export const UNCONFIRMED = 'unconfirmed'
const STRATEGY = 'strategy:'

/** A strategy as a filter or a group keeps it, apart from Manual even when it is called "manual". */
export const strategyHolder = (name: string) => `${STRATEGY}${name}`

const NAMES: Record<string, string> = { [MANUAL]: 'Manual', [UNCONFIRMED]: 'Not confirmed' }
const RESERVED = Object.values(NAMES).map((name) => name.toLowerCase())

/** What a person reads for a holder. A strategy called "Manual" says that it is a strategy. */
export function holderName(holder: string): string {
  if (!holder.startsWith(STRATEGY)) return NAMES[holder]
  const name = holder.slice(STRATEGY.length)
  return RESERVED.includes(name.trim().toLowerCase()) ? `"${name}" (strategy)` : name
}

export const strategyLabel = (name: string) => holderName(strategyHolder(name))

/** Strategies by name, then Manual, then Not confirmed. */
export function compareHolders(a: string, b: string): number {
  const rank = (holder: string) => [MANUAL, UNCONFIRMED].indexOf(holder)
  return rank(a) - rank(b) || a.localeCompare(b)
}

/** One holder's part of a contract. */
export interface Share {
  holder: string
  /** Signed. 0 for a holder that traded the contract today and holds none of it now. */
  quantity: number
  averagePrice: number | null
  pnl: number | null
}

export interface ContractSplit {
  /** The broker's line the shares are priced from. */
  line: Position
  /** The broker's quantity, which the shares add up to. */
  quantity: number
  /** Who holds a part of it now. Empty when the position is closed and no holders cancel out. */
  shares: Share[]
  /** Who traded a closed position, or has booked a P&L today in an open one and left it. */
  left: Share[]
  /** Strategies with an order here whose fill OpenAlgo has not seen. */
  unconfirmedBy: string[]
  /** Strategies that held this contract before Live and Sandbox were kept apart. */
  undecidedBy: string[]
}

/** The strategies' side, and the quantities the broker reported when it was asked for. */
export interface ReadStrategies {
  mode: BookMode
  legs: StrategyLeg[]
  undecided: UndecidedLeg[]
  quantities: Map<string, number>
}

type Contract = Pick<StrategyLeg, 'symbol' | 'exchange' | 'product'>

export function contractKey({ symbol, exchange, product }: Contract, mode: BookMode): string {
  // Delta Exchange and CoinDCX take an order's product but report every futures position as NRML.
  const reported = exchange === 'CRYPTO' && mode === 'live' ? '' : product
  return `${exchange}:${symbol}:${reported}`
}

/** Clears what binary fractions leave behind (0.1 + 0.2), at the eight decimals crypto trades in. */
const tidy = (quantity: number) => Number(quantity.toFixed(8))

const sum = (values: number[]) => values.reduce((total, value) => total + value, 0)

/** A total, or null when any part of it is not known. */
export function knownTotal(values: Array<number | null>): number | null {
  let total = 0
  for (const value of values) {
    if (value === null) return null
    total += value
  }
  return total
}

function groupBy<T>(items: readonly T[], keyOf: (item: T) => string): Map<string, T[]> {
  const groups = new Map<string, T[]>()
  for (const item of items) {
    const group = groups.get(keyOf(item))
    if (group) group.push(item)
    else groups.set(keyOf(item), [item])
  }
  return groups
}

const heldBy = (legs: StrategyLeg[]) => tidy(sum(legs.map((leg) => asNumber(leg.quantity) ?? 0)))

const uniqueNames = (legs: Array<{ name: string }>) => [
  ...new Set(legs.map((leg) => strategyLabel(leg.name))),
]

/** One holder's legs as one share, at the live price of the broker's line. */
function shareOf(holder: string, legs: StrategyLeg[], line: Position): Share {
  const quantity = heldBy(legs)
  const open = legs
    .map((leg) => ({
      quantity: asNumber(leg.quantity) ?? 0,
      price: nonZero(leg.average_price) ?? null,
    }))
    .filter((leg) => leg.quantity !== 0)
  const cost = knownTotal(open.map((leg) => leg.price && leg.price * leg.quantity))
  const realized = knownTotal(legs.map((leg) => asNumber(leg.today_realized_pnl)))
  const oneWay = open.every((leg) => leg.quantity > 0 === quantity > 0)
  // Legs that cancel out have made what they made, whatever the price is now.
  const value = quantity === 0 ? 0 : (nonZero(line.ltp) ?? null)

  return {
    holder,
    quantity,
    averagePrice: quantity !== 0 && cost !== null && oneWay ? cost / quantity : null,
    pnl:
      cost === null || value === null || realized === null
        ? null
        : (quantity * value - cost + realized) * (nonZero(line.lot_size) ?? 1),
  }
}

const unknownShare = (holder: string, quantity: number): Share => ({
  holder,
  quantity,
  averagePrice: null,
  pnl: null,
})

/**
 * Who holds what in one contract.
 *
 * @param lines - The broker's lines for the contract. A broker may repeat one; they add up.
 * @param legs - What the strategy book has for it, orders placed by hand included.
 * @param undecided - Its open legs from before Live and Sandbox were kept apart.
 */
export function splitContract(
  lines: Position[],
  legs: StrategyLeg[],
  undecided: UndecidedLeg[]
): ContractSplit {
  const line = lines.find((each) => asNumber(each.quantity)) ?? lines[0]
  const quantity = tidy(sum(lines.map((each) => asNumber(each.quantity) ?? 0)))
  const closed = lines.every((each) => !asNumber(each.quantity))

  const known = (leg: StrategyLeg) => leg.confirmed && asNumber(leg.quantity) !== null
  const byHand = legs.filter((leg) => leg.manual && known(leg))
  const strategies = legs.filter((leg) => !leg.manual && known(leg))
  const unconfirmedBy = uniqueNames(legs.filter((leg) => !leg.manual && !known(leg)))
  const undecidedBy = uniqueNames(undecided)
  const unexplained = unconfirmedBy.length + undecidedBy.length > 0 ? UNCONFIRMED : MANUAL

  const holders = [...groupBy(strategies, (leg) => strategyHolder(leg.name))].map(([holder, own]) =>
    shareOf(holder, own, line)
  )
  const manual = byHand.length > 0 ? shareOf(MANUAL, byHand, line) : null
  const split = { line, quantity, unconfirmedBy, undecidedBy }

  const shares = holders.filter((share) => share.quantity !== 0)
  const rest = tidy(quantity - sum(shares.map((share) => share.quantity)))
  const byHandIsRest = unexplained === MANUAL && manual?.quantity === rest
  const cancelOut = shares.length > 0 && (rest === 0 || byHandIsRest)

  if (closed && !cancelOut) {
    const traded = [...holders, ...(manual ? [manual] : [])].map((share) =>
      // It still holds a part in the book, so it was closed elsewhere at a price nobody recorded.
      share.quantity === 0 ? share : unknownShare(share.holder, 0)
    )
    if (traded.length === 0) traded.push(unknownShare(unexplained, 0))
    return { ...split, shares: [], left: traded.sort((a, b) => compareHolders(a.holder, b.holder)) }
  }

  if (rest !== 0 || shares.length === 0) {
    shares.push(byHandIsRest && manual ? manual : unknownShare(unexplained, rest))
  }
  return {
    ...split,
    shares: shares.sort((a, b) => compareHolders(a.holder, b.holder)),
    left: [...holders, ...(manual ? [manual] : [])].filter(
      (share) => share.quantity === 0 && share.pnl !== 0
    ),
  }
}

/** The broker's quantity per contract. */
export function contractQuantities(positions: Position[], mode: BookMode): Map<string, number> {
  return new Map(
    [...groupBy(positions, (position) => contractKey(position, mode))].map(([key, lines]) => [
      key,
      tidy(sum(lines.map((line) => asNumber(line.quantity) ?? 0))),
    ])
  )
}

/**
 * The split of every position, by contract. A contract whose quantity has changed since the
 * strategies were read is left out, because its shares would be the old ones against a new whole.
 */
export function splitPositions(
  positions: Position[],
  { mode, legs, undecided, quantities }: ReadStrategies
): Map<string, ContractSplit> {
  const legsOf = groupBy(legs, (leg) => contractKey(leg, mode))
  const undecidedOf = groupBy(undecided, (leg) => contractKey(leg, mode))
  const now = contractQuantities(positions, mode)
  const splits = new Map<string, ContractSplit>()
  for (const [key, lines] of groupBy(positions, (position) => contractKey(position, mode))) {
    if (now.get(key) !== quantities.get(key)) continue
    splits.set(key, splitContract(lines, legsOf.get(key) ?? [], undecidedOf.get(key) ?? []))
  }
  return splits
}

/** One row of the book: the broker's whole position, or one holder's part of it. */
export interface PositionRow {
  /** The broker's line. Close acts on the whole of its contract. */
  position: Position
  /** Null until the strategies of this contract are read. */
  split: ContractSplit | null
  /** Whose part the row is, or null for the whole position. */
  holder: string | null
  quantity: Position['quantity']
  averagePrice: number | null
  pnl: number | null
  pnlPercent: number | null
}

function brokerPnlPercent(position: Position): number {
  if (position.pnlpercent !== undefined && position.pnlpercent !== null) {
    return Number(position.pnlpercent) || 0
  }
  const investment = Math.abs(
    (Number(position.average_price) || 0) * (Number(position.quantity) || 0)
  )
  // A closed position no longer says what it cost, so its percentage reads 0 as brokers show it.
  return investment > 0 ? ((Number(position.pnl) || 0) / investment) * 100 : 0
}

function sharePercent(quantity: number, cost: number, pnl: number | null): number | null {
  if (pnl === null) return null
  if (quantity === 0) return 0
  return cost === 0 ? null : (pnl / cost) * 100
}

function wholeRow(
  position: Position,
  split: ContractSplit | null,
  holder: string | null
): PositionRow {
  return {
    position,
    split,
    holder,
    quantity: position.quantity,
    averagePrice: position.average_price,
    pnl: position.pnl,
    pnlPercent: brokerPnlPercent(position),
  }
}

/** One row per line the broker reports, with its own figures. */
export function brokerRows(
  positions: Position[],
  splitOf: (position: Position) => ContractSplit | null
): PositionRow[] {
  return positions.map((position) => wholeRow(position, splitOf(position), null))
}

/**
 * One row per share. A contract only one holder has traded keeps the broker's own lines and
 * figures, and one whose strategies are not read yet stays whole, with no holder.
 */
export function shareRows(
  positions: Position[],
  splitOf: (position: Position) => ContractSplit | null
): PositionRow[] {
  const drawn = new Set<ContractSplit>()
  return positions.flatMap((position): PositionRow[] => {
    const split = splitOf(position)
    if (!split) return [wholeRow(position, null, null)]
    const parts = [...split.shares, ...split.left]
    if (parts.length === 1) return [wholeRow(position, split, parts[0].holder)]
    if (drawn.has(split)) return []
    drawn.add(split)
    return parts.map(({ holder, quantity, averagePrice, pnl }) => {
      const cost = Math.abs((averagePrice ?? 0) * quantity) * (nonZero(position.lot_size) ?? 1)
      return {
        position: split.line,
        split,
        holder,
        quantity,
        averagePrice,
        pnl,
        pnlPercent: sharePercent(quantity, cost, pnl),
      }
    })
  })
}

/** Rows with a key each: the broker's line, and whose part of it the row is. */
export function keyedPositions(rows: PositionRow[]) {
  return keyedRows(rows, ({ position, holder }) => {
    const line = `${position.exchange}:${position.symbol}:${position.product}`
    return holder === null ? line : `${line}|${holder}`
  })
}

/** The holders a position's tag names: who holds it, or who traded it when it is closed. */
export function namedHolders(split: ContractSplit): Share[] {
  return split.shares.length > 0 ? split.shares : split.left
}

/** Why a part of a position is nobody's for certain. */
export function whyNotConfirmed({ unconfirmedBy, undecidedBy }: ContractSplit): string {
  const reasons = []
  if (unconfirmedBy.length > 0) {
    reasons.push(
      `${unconfirmedBy.join(', ')} sent an order here and OpenAlgo has not seen whether it filled. This part may come from it or from an order placed by hand.`
    )
  }
  if (undecidedBy.length > 0) {
    reasons.push(
      `This part may be what ${undecidedBy.join(', ')} held before OpenAlgo kept Live and Sandbox apart. Answer the notice above the positions to settle it.`
    )
  }
  return reasons.join(' ')
}

/** The name of a Close button, which tells the shares of one position apart. */
export function closeLabel({ position, split, holder }: PositionRow, isCrypto: boolean): string {
  const { symbol, exchange, product } = position
  if (!holder || split?.shares.length === 1) return `Close ${symbol} position`
  const contract = isCrypto ? exchange : `${exchange}, ${product}`
  return `Close ${symbol} position (${contract}), ${holderName(holder)} share`
}

/**
 * Whether more than one holder had a part of a position when the strategies were read, so that Close
 * ends another's part too. It still says so while a changed quantity waits to be split again.
 */
export function isShared(position: Position, read: ReadStrategies): boolean {
  const key = contractKey(position, read.mode)
  const isOfIt = (leg: Contract) => contractKey(leg, read.mode) === key
  const asRead = { ...position, quantity: read.quantities.get(key) ?? 0 }
  const split = splitContract([asRead], read.legs.filter(isOfIt), read.undecided.filter(isOfIt))
  return split.shares.length > 1
}
