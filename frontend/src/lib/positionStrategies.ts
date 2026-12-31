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
const PAGE = 'page:'
const IN_ORDER = [STRATEGY, PAGE, MANUAL, UNCONFIRMED]

/** A strategy as a filter or a group keeps it, apart from Manual even when it is called "manual". */
export const strategyHolder = (name: string) => `${STRATEGY}${name}`

/** The page of OpenAlgo an order was placed from, as a filter or a group keeps it. */
export const pageHolder = (name: string) => `${PAGE}${name}`

const NAMES: Record<string, string> = { [MANUAL]: 'Manual', [UNCONFIRMED]: 'Not confirmed' }

/** What a person reads for a holder. */
export const holderName = (holder: string) => NAMES[holder] ?? holder.slice(holder.indexOf(':') + 1)

/** Strategies by name, then OpenAlgo's pages by name, then Manual, then Not confirmed. */
export function compareHolders(a: string, b: string): number {
  const rank = (holder: string) => IN_ORDER.findIndex((kind) => holder.startsWith(kind))
  return rank(a) - rank(b) || a.localeCompare(b)
}

const isStrategy = ({ holder }: Share) => holder.startsWith(STRATEGY)

export interface Part {
  holder: string
  /** Signed. 0 for a holder that traded the contract today and holds none of it now. */
  quantity: number
}

interface Figures {
  averagePrice: number | null
  pnl: number | null
  /** Why there is no average price or P&L. */
  noAverage?: string
  noPnl?: string
}

/** One holder's part of a contract. */
export interface Share extends Part, Figures {
  /** Set when `holder` names several together: each of them, with what it holds of its own. */
  parts?: Part[]
}

const NOT_EXPLAINED = 'Not known: no recorded order explains all of it'
const NOT_ADDING_UP =
  'Not known: the recorded orders do not add up to the P&L of the position. A part of it may have been closed earlier, or outside OpenAlgo.'
const NO_COST = 'Not known: OpenAlgo has not seen the price of every order in it'
const NO_LTP = 'The last price is not known'
const NO_SIZE = 'The size of this contract is not known'
const BOTH_WAYS = 'Its orders both bought and sold, so it has no single average price'
const NOTHING_HELD = 'Nothing of it is held now'

/** The holders a filter finds a share by. */
export const choicesOf = (share: Share) => (share.parts ?? [share]).map(({ holder }) => holder)

export interface ContractSplit {
  /** The broker's line the shares are priced from. */
  line: Position
  /** The broker's quantity, which the shares add up to. */
  quantity: number
  /** Who holds a part of it now. Empty when the position is closed and no holders cancel out. */
  shares: Share[]
  /** Who traded a closed position, or has booked a P&L today in an open one and left it. */
  left: Share[]
  /** Whose order here OpenAlgo has not seen fill: strategies and its own pages. */
  unconfirmedBy: string[]
  /** Strategies that held this contract before Live and Sandbox were kept apart. */
  undecidedBy: string[]
  /** Whether the broker's figures are those of the one holder there is. */
  isOneHolders: boolean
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

const heldBy = (legs: StrategyLeg[], by: 'quantity' | 'newest' = 'quantity') =>
  tidy(sum(legs.map((leg) => asNumber(leg[by]) ?? 0)))

const quantityOf = (parts: Part[]) => tidy(sum(parts.map((part) => part.quantity)))

const uniqueNames = (legs: Array<{ name: string }>) => [...new Set(legs.map((leg) => leg.name))]

/** What one of a position's quantity stands for: 1 unless its line says so, null when not known. */
export const contractSize = ({ lot_size }: Position): number | null =>
  lot_size === null ? null : (nonZero(lot_size) ?? 1)

/** One holder's legs as one share, at the live price of the broker's line. */
function shareOf(holder: string, legs: StrategyLeg[], line: Position): Share {
  const quantity = heldBy(legs)
  const parts = legs.map((leg) => ({
    quantity: asNumber(leg.quantity) ?? 0,
    newest: asNumber(leg.newest) ?? 0,
    price: nonZero(leg.average_price) ?? null,
  }))
  const open = parts.filter((leg) => leg.quantity !== 0)
  const cost = knownTotal(open.map((leg) => leg.price && leg.price * leg.quantity))
  const realized = knownTotal(legs.map((leg) => asNumber(leg.today_realized_pnl)))
  const oneWay = parts.every(
    (leg) => leg.quantity * quantity >= 0 && tidy(leg.newest - leg.quantity) === 0
  )
  // Legs that cancel out have made what they made, whatever the price is now.
  const value = quantity === 0 ? 0 : (nonZero(line.ltp) ?? null)
  const size = contractSize(line)
  const share: Share = { holder, quantity, averagePrice: null, pnl: null }

  if (quantity === 0) share.noAverage = NOTHING_HELD
  else if (cost === null) share.noAverage = NO_COST
  else if (!oneWay) share.noAverage = BOTH_WAYS
  else share.averagePrice = cost / quantity

  if (cost === null || realized === null) share.noPnl = NO_COST
  else if (value === null) share.noPnl = NO_LTP
  else {
    const points = quantity * value - cost + realized
    if (size === null && points !== 0) share.noPnl = NO_SIZE
    else share.pnl = points * (size ?? 1)
  }
  return share
}

const unknown = (why: string): Figures => ({
  averagePrice: null,
  pnl: null,
  noAverage: why,
  noPnl: why,
})

/** A holder that has nothing left. What it made is not known when others closed its part. */
const asLeft = (share: Share): Share =>
  share.quantity === 0 ? share : { holder: share.holder, quantity: 0, ...unknown(NOT_EXPLAINED) }

/** A broker rounds its average price, so its P&L is off by a little for each unit. */
const isRounding = (difference: number, units: number, made: number) =>
  Math.abs(difference) <= 0.01 + 0.01 * units + 0.001 * made

/**
 * The figures of what is no strategy's where the book may still have the profit of a part that was
 * closed on an earlier day: the book's own, shown only when they and the strategies' add up to the
 * broker's P&L.
 */
function figuresOfPages(pages: Share, strategies: Share[], lines: Position[]): Figures {
  const all = [...strategies, pages].map((share) => share.pnl)
  const booked = knownTotal(all)
  if (booked === null) {
    return unknown([pages, ...strategies].find((share) => share.noPnl)?.noPnl ?? NOT_EXPLAINED)
  }
  const reported = sum(lines.map((line) => asNumber(line.pnl) ?? 0))
  const units = sum(
    lines.map((line) => Math.abs((asNumber(line.quantity) ?? 0) * (contractSize(line) ?? 1)))
  )
  const made = sum(all.map((pnl) => Math.abs(pnl ?? 0)))
  return isRounding(reported - booked, units, made) ? pages : unknown(NOT_ADDING_UP)
}

/**
 * What is no strategy's, under the pages it is from: those that hold a part of it by their newest
 * orders, and `unexplained` for what they do not add up to, or those that traded what is closed.
 */
function namesOf(quantity: number, legs: StrategyLeg[], unexplained: string) {
  const elsewhere = { holder: unexplained, quantity: tidy(quantity - heldBy(legs)) }
  const parts = [...groupBy(legs, (leg) => pageHolder(leg.name))]
    .map(([holder, own]) => ({ holder, quantity: heldBy(own, 'newest') }))
    .sort((a, b) => compareHolders(a.holder, b.holder))
  const named =
    quantity === 0
      ? parts.map(({ holder }) => ({ holder, quantity: 0 }))
      : [...parts, elsewhere].filter((part) => part.quantity * quantity > 0)
  if (named.length < 2) return { quantity, holder: named[0]?.holder ?? unexplained }
  const names = named.map(({ holder }) => holderName(holder)).join(' + ')
  return { quantity, holder: pageHolder(names), parts: named }
}

/**
 * Who holds what in one contract.
 *
 * @param lines - The broker's lines for the contract. A broker may repeat one; they add up.
 * @param legs - What the strategy book has for it, orders from OpenAlgo's own pages included.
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
  const unseen = legs.filter((leg) => !known(leg))
  const unconfirmedBy = uniqueNames(unseen)
  const undecidedBy = uniqueNames(undecided)
  const mayBeAStrategys = undecidedBy.length > 0 || unseen.some((leg) => !leg.manual)
  const unexplained = unconfirmedBy.length + undecidedBy.length > 0 ? UNCONFIRMED : MANUAL

  const ofStrategies = legs.filter((leg) => !leg.manual && known(leg))
  const strategies = [...groupBy(ofStrategies, (leg) => strategyHolder(leg.name))]
    .map(([holder, own]) => shareOf(holder, own, line))
    .sort((a, b) => compareHolders(a.holder, b.holder))
  const holding = strategies.filter((share) => share.quantity !== 0)
  const rest = tidy(quantity - quantityOf(holding))

  // What is no strategy's is one holder: a trader buys from one page and sells from another.
  const fromPages = legs.filter((leg) => leg.manual && known(leg))
  const pages = shareOf(MANUAL, fromPages, line)
  const isExplained = pages.quantity === rest && (rest === 0 || !mayBeAStrategys)
  const hasOwnFigures = isExplained && fromPages.some((leg) => leg.own_figures)
  const isOver = closed && (holding.length === 0 || (rest !== 0 && !isExplained))
  const others = isOver ? strategies.map(asLeft) : strategies

  const isHolder = !isOver && (rest !== 0 || holding.length === 0)
  const hasLeft = isOver
    ? fromPages.length > 0 || strategies.length === 0
    : !isHolder && isExplained && pages.pnl !== 0
  const checked = isExplained ? figuresOfPages(pages, others, lines) : unknown(NOT_EXPLAINED)
  const byHand: Share = {
    ...(hasOwnFigures ? pages : checked),
    ...namesOf(isHolder ? rest : 0, isHolder && mayBeAStrategys ? [] : fromPages, unexplained),
  }
  const shares = isOver ? [] : isHolder ? [...holding, byHand] : holding
  const left = others.filter((share) => share.quantity === 0 && (isOver || share.pnl !== 0))
  if (hasLeft) left.push(byHand)
  return {
    line,
    quantity,
    shares,
    left,
    unconfirmedBy,
    undecidedBy,
    isOneHolders:
      shares.length + left.length === 1 &&
      (((isHolder || hasLeft) && !isExplained) ||
        [...ofStrategies, ...fromPages].every((leg) => leg.alone)),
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
export interface PositionRow extends Figures {
  /** The broker's line. Close acts on the whole of its contract. */
  position: Position
  /** Null until the strategies of this contract are read. */
  split: ContractSplit | null
  /** Whose part the row is, or null for the whole position. */
  holder: string | null
  /** The holders a filter finds the row by: more than one when it is several pages' together. */
  choices: string[]
  quantity: Position['quantity']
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
  share: Share | null
): PositionRow {
  return {
    position,
    split,
    holder: share?.holder ?? null,
    choices: share ? choicesOf(share) : [],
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
 * One row per share. A contract that is one holder's keeps the broker's own lines and figures, and
 * one whose strategies are not read yet stays whole, with no holder.
 */
export function shareRows(
  positions: Position[],
  splitOf: (position: Position) => ContractSplit | null
): PositionRow[] {
  const drawn = new Set<ContractSplit>()
  return positions.flatMap((position): PositionRow[] => {
    const split = splitOf(position)
    if (!split) return [wholeRow(position, null, null)]
    const shares = [...split.shares, ...split.left]
    if (split.isOneHolders) return [wholeRow(position, split, shares[0])]
    if (drawn.has(split)) return []
    drawn.add(split)
    return shares.map((share) => {
      const { parts: _, ...own } = share
      const { quantity, averagePrice, pnl } = own
      const cost = Math.abs((averagePrice ?? 0) * quantity) * (contractSize(position) ?? 1)
      return {
        ...own,
        position: split.line,
        split,
        choices: choicesOf(share),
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

/**
 * The holders of a position as a list shows them: who holds it, or who traded it when it is closed.
 * Pages that hold a share together are listed each with its part, and as one when a part of theirs
 * was sold elsewhere, because it is not known whose.
 */
export function namedHolders({ shares, left }: ContractSplit): Part[] {
  return (shares.length > 0 ? shares : left).flatMap((share) => {
    const parts = share.parts ?? [share]
    return quantityOf(parts) === share.quantity ? parts : [share]
  })
}

/** Why rows have no P&L together, or no percent of it. */
export const whyNoTotal = (rows: PositionRow[]) =>
  rows.find((row) => row.noPnl)?.noPnl ??
  rows.find((row) => row.quantity !== 0 && row.noAverage)?.noAverage

/** Why a part of a position is nobody's for certain. */
export function whyNotConfirmed({ unconfirmedBy, undecidedBy }: ContractSplit): string {
  const reasons = []
  if (unconfirmedBy.length > 0) {
    reasons.push(
      `${unconfirmedBy.join(', ')} sent an order here and OpenAlgo has not seen whether it filled. This part may come from that order or from another one, in OpenAlgo or in the broker's own app.`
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
 * ends another's part too. It still says so while a changed quantity waits to be split again. What
 * is no strategy's is the trader's own, from however many pages, and counts as one.
 */
export function isShared(position: Position, read: ReadStrategies): boolean {
  const key = contractKey(position, read.mode)
  const isOfIt = (leg: Contract) => contractKey(leg, read.mode) === key
  const asRead = { ...position, quantity: read.quantities.get(key) ?? 0 }
  const split = splitContract([asRead], read.legs.filter(isOfIt), read.undecided.filter(isOfIt))
  const strategies = split.shares.filter(isStrategy).length
  return strategies > 1 || (strategies === 1 && split.shares.length > 1)
}
